"""Case Management integration tests on isolated PostgreSQL."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.domain.enums import AlertStatus
from app.infra.database.models import (
    AlertHistoryRecord,
    AlertRecord,
    UserRecord,
)
from app.services.case_management_service import (
    CaseConflictError,
    CaseManagementService,
)

# Reuse the existing safety-checked test database fixture.
from tests.integration.test_postgres_isolated import session_factory


async def create_test_case(session_factory):
    alert_id = str(uuid4())
    actor_id = str(uuid4())
    assignee_id = str(uuid4())

    async with session_factory() as session:
        session.add_all([
            UserRecord(
                user_id=actor_id,
                username="actor_" + uuid4().hex[:12],
                password_hash="test-only",
                role="admin",
                is_active=True,
            ),
            UserRecord(
                user_id=assignee_id,
                username="analyst_" + uuid4().hex[:12],
                password_hash="test-only",
                role="admin",
                is_active=True,
            ),
            AlertRecord(
                alert_id=alert_id,
                transaction_id="test_" + uuid4().hex,
                risk_level="HIGH",
                fraud_score=75.0,
                rules_triggered=["HighAmountRule"],
                status=AlertStatus.OPEN.value,
            ),
        ])
        await session.commit()

    return alert_id, actor_id, assignee_id


@pytest.mark.asyncio
async def test_assignment_is_persisted(session_factory):
    alert_id, actor_id, assignee_id = await create_test_case(
        session_factory
    )

    async with session_factory() as session:
        actor = await session.get(UserRecord, actor_id)

        await CaseManagementService(session).assign(
            alert_id,
            assignee_id,
            actor,
            "Assigned for review",
        )
        await session.commit()

    async with session_factory() as session:
        alert = await session.get(AlertRecord, alert_id)
        assert alert.assigned_to_user_id == assignee_id

        history = await CaseManagementService(
            session
        ).get_history(alert_id)

        assert len(history) == 1
        assert history[0].action == "ASSIGNED"
        assert history[0].actor_user_id == actor_id
        assert history[0].notes == "Assigned for review"


@pytest.mark.asyncio
async def test_status_changes_are_audited(session_factory):
    alert_id, actor_id, _ = await create_test_case(
        session_factory
    )

    async with session_factory() as session:
        actor = await session.get(UserRecord, actor_id)
        service = CaseManagementService(session)

        await service.change_status(
            alert_id,
            AlertStatus.ACKNOWLEDGED,
            actor,
        )

        await service.change_status(
            alert_id,
            AlertStatus.RESOLVED,
            actor,
            "Suspicious activity confirmed",
        )

        await session.commit()

    async with session_factory() as session:
        alert = await session.get(AlertRecord, alert_id)

        assert alert.status == AlertStatus.RESOLVED.value
        assert alert.resolved_at is not None

        history = await CaseManagementService(
            session
        ).get_history(alert_id)

        assert len(history) == 2
        assert all(
            event.action == "STATUS_CHANGED"
            for event in history
        )

        assert history[0].old_status == "OPEN"
        assert history[0].new_status == "ACKNOWLEDGED"
        assert history[1].old_status == "ACKNOWLEDGED"
        assert history[1].new_status == "RESOLVED"


@pytest.mark.asyncio
async def test_rollback_reverts_assignment_and_history(
    session_factory,
):
    alert_id, actor_id, assignee_id = await create_test_case(
        session_factory
    )

    async with session_factory() as session:
        actor = await session.get(UserRecord, actor_id)

        await CaseManagementService(session).assign(
            alert_id,
            assignee_id,
            actor,
        )

        # Simulate a failure before transaction commit.
        await session.rollback()

    async with session_factory() as session:
        alert = await session.get(AlertRecord, alert_id)

        assert alert.assigned_to_user_id is None

        history = await CaseManagementService(
            session
        ).get_history(alert_id)

        assert history == []


@pytest.mark.asyncio
async def test_invalid_transition_does_not_write_history(
    session_factory,
):
    alert_id, actor_id, _ = await create_test_case(
        session_factory
    )

    async with session_factory() as session:
        actor = await session.get(UserRecord, actor_id)

        with pytest.raises(CaseConflictError):
            await CaseManagementService(session).change_status(
                alert_id,
                AlertStatus.RESOLVED,
                actor,
                "Invalid direct resolution",
            )

        await session.rollback()

    async with session_factory() as session:
        alert = await session.get(AlertRecord, alert_id)

        assert alert.status == AlertStatus.OPEN.value

        events = (
            await session.scalars(
                select(AlertHistoryRecord).where(
                    AlertHistoryRecord.alert_id == alert_id
                )
            )
        ).all()

        assert len(events) == 0
