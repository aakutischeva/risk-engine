"""Case Management business logic for fraud investigations."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import AlertStatus
from app.infra.database.models import (
    AlertHistoryRecord,
    AlertRecord,
    UserRecord,
)


class CaseNotFoundError(Exception):
    pass


class CaseConflictError(Exception):
    pass


class InvalidAssigneeError(Exception):
    pass


ALLOWED_TRANSITIONS = {
    AlertStatus.OPEN: {AlertStatus.ACKNOWLEDGED},
    AlertStatus.ACKNOWLEDGED: {
        AlertStatus.RESOLVED,
        AlertStatus.FALSE_POSITIVE,
    },
    AlertStatus.RESOLVED: set(),
    AlertStatus.FALSE_POSITIVE: set(),
}


class CaseManagementService:
    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _check_actor(actor: UserRecord):
        if not actor.is_active or actor.role not in {"admin", "analyst"}:
            raise PermissionError(
                "Only active administrators may manage cases"
            )

    @staticmethod
    def _clean_notes(notes: str | None) -> str | None:
        if notes is None:
            return None

        cleaned = notes.strip()

        if len(cleaned) > 1024:
            raise ValueError("Notes exceed 1024 characters")

        return cleaned or None

    async def _lock_case(self, alert_id: str) -> AlertRecord:
        result = await self.session.execute(
            select(AlertRecord)
            .where(AlertRecord.alert_id == alert_id)
            .with_for_update()
        )

        alert = result.scalar_one_or_none()

        if alert is None:
            raise CaseNotFoundError(alert_id)

        return alert

    def _record_event(
        self,
        *,
        alert: AlertRecord,
        actor: UserRecord,
        action: str,
        old_status: str | None = None,
        new_status: str | None = None,
        old_assignee_id: str | None = None,
        new_assignee_id: str | None = None,
        notes: str | None = None,
    ):
        event = AlertHistoryRecord(
            event_id=str(uuid4()),
            alert_id=alert.alert_id,
            actor_user_id=actor.user_id,
            actor_username=actor.username,
            action=action,
            old_status=old_status,
            new_status=new_status,
            old_assignee_id=old_assignee_id,
            new_assignee_id=new_assignee_id,
            notes=notes,
        )

        self.session.add(event)

    async def assign(
        self,
        alert_id: str,
        assignee_id: str | None,
        actor: UserRecord,
        notes: str | None = None,
    ) -> AlertRecord:
        self._check_actor(actor)
        notes = self._clean_notes(notes)

        alert = await self._lock_case(alert_id)

        if AlertStatus(alert.status) in {
            AlertStatus.RESOLVED,
            AlertStatus.FALSE_POSITIVE,
        }:
            raise CaseConflictError(
                "Cannot reassign a closed investigation"
            )

        if assignee_id is not None:
            assignee = await self.session.get(
                UserRecord, assignee_id
            )

            if (
                assignee is None
                or not assignee.is_active
                or assignee.role not in {"admin", "analyst"}
            ):
                raise InvalidAssigneeError(
                    "Assignee must be an active administrator"
                )

        old_assignee = alert.assigned_to_user_id

        if old_assignee == assignee_id:
            raise CaseConflictError(
                "The investigation already has this assignee"
            )

        alert.assigned_to_user_id = assignee_id

        self._record_event(
            alert=alert,
            actor=actor,
            action="ASSIGNED" if assignee_id else "UNASSIGNED",
            old_status=alert.status,
            new_status=alert.status,
            old_assignee_id=old_assignee,
            new_assignee_id=assignee_id,
            notes=notes,
        )

        await self.session.flush()
        return alert

    async def change_status(
        self,
        alert_id: str,
        new_status: AlertStatus,
        actor: UserRecord,
        notes: str | None = None,
    ) -> AlertRecord:
        self._check_actor(actor)
        notes = self._clean_notes(notes)

        alert = await self._lock_case(alert_id)
        old_status = AlertStatus(alert.status)

        if new_status not in ALLOWED_TRANSITIONS[old_status]:
            raise CaseConflictError(
                f"Invalid transition: "
                f"{old_status.value} -> {new_status.value}"
            )

        if new_status in {
            AlertStatus.RESOLVED,
            AlertStatus.FALSE_POSITIVE,
        } and not notes:
            raise ValueError(
                "A resolution note is required"
            )

        alert.status = new_status.value

        if notes:
            alert.notes = notes

        if new_status in {
            AlertStatus.RESOLVED,
            AlertStatus.FALSE_POSITIVE,
        }:
            alert.resolved_at = (
                datetime.now(UTC).replace(tzinfo=None)
            )

        self._record_event(
            alert=alert,
            actor=actor,
            action="STATUS_CHANGED",
            old_status=old_status.value,
            new_status=new_status.value,
            notes=notes,
        )

        await self.session.flush()
        return alert

    async def add_note(
        self,
        alert_id: str,
        actor: UserRecord,
        notes: str,
    ) -> AlertRecord:
        self._check_actor(actor)
        notes = self._clean_notes(notes)

        if not notes:
            raise ValueError("Note cannot be empty")

        alert = await self._lock_case(alert_id)

        if AlertStatus(alert.status) in {
            AlertStatus.RESOLVED,
            AlertStatus.FALSE_POSITIVE,
        }:
            raise CaseConflictError(
                "Cannot add notes to a closed investigation"
            )

        alert.notes = notes

        self._record_event(
            alert=alert,
            actor=actor,
            action="NOTE_ADDED",
            old_status=alert.status,
            new_status=alert.status,
            notes=notes,
        )

        await self.session.flush()
        return alert

    async def get_history(
        self,
        alert_id: str,
    ) -> list[AlertHistoryRecord]:
        alert = await self.session.get(
            AlertRecord, alert_id
        )

        if alert is None:
            raise CaseNotFoundError(alert_id)

        result = await self.session.execute(
            select(AlertHistoryRecord)
            .where(AlertHistoryRecord.alert_id == alert_id)
            .order_by(
                AlertHistoryRecord.created_at,
                AlertHistoryRecord.event_id,
            )
        )

        return list(result.scalars().all())
