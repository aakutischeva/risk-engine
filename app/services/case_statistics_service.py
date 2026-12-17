"""Aggregated statistics for fraud case investigations."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.database.models import (
    AlertHistoryRecord,
    AlertRecord,
    UserRecord,
)


ACTIVE = ("OPEN", "ACKNOWLEDGED")
CLOSED = ("RESOLVED", "FALSE_POSITIVE")


def format_duration(seconds):
    if seconds is None:
        return "—"

    minutes = max(0, round(float(seconds) / 60))

    if minutes < 60:
        return f"{minutes} мин"

    hours, remainder = divmod(minutes, 60)
    return f"{hours} ч {remainder} мин"


async def get_case_statistics(
    session: AsyncSession,
    investigators: list[UserRecord],
) -> dict:
    """Calculate global case metrics and investigator activity."""

    # Общие показатели Case Management.
    summary = (
        await session.execute(
            select(
                func.count(AlertRecord.alert_id).label("total"),
                func.count(AlertRecord.alert_id)
                .filter(AlertRecord.status.in_(ACTIVE))
                .label("active"),
                func.count(AlertRecord.alert_id)
                .filter(AlertRecord.status == "RESOLVED")
                .label("resolved"),
                func.count(AlertRecord.alert_id)
                .filter(AlertRecord.status == "FALSE_POSITIVE")
                .label("false_positive"),
                func.avg(
                    func.extract(
                        "epoch",
                        AlertRecord.resolved_at - AlertRecord.created_at,
                    )
                )
                .filter(
                    AlertRecord.status.in_(CLOSED),
                    AlertRecord.resolved_at.is_not(None),
                )
                .label("avg_close_seconds"),
            )
        )
    ).one()

    # Текущие активные расследования, назначенные сотрудникам.
    assignment_rows = (
        await session.execute(
            select(
                AlertRecord.assigned_to_user_id,
                func.count(AlertRecord.alert_id).label("assigned"),
            )
            .where(
                AlertRecord.status.in_(ACTIVE),
                AlertRecord.assigned_to_user_id.is_not(None),
            )
            .group_by(AlertRecord.assigned_to_user_id)
        )
    ).all()

    assignments = {
        user_id: int(count)
        for user_id, count in assignment_rows
    }

    # Фактически выполненные действия и закрытия.
    history_rows = (
        await session.execute(
            select(
                AlertHistoryRecord.actor_user_id,
                func.count(AlertHistoryRecord.event_id)
                .label("actions"),
                func.count(AlertHistoryRecord.event_id)
                .filter(
                    AlertHistoryRecord.action == "STATUS_CHANGED",
                    AlertHistoryRecord.new_status.in_(CLOSED),
                )
                .label("closed"),
            )
            .group_by(AlertHistoryRecord.actor_user_id)
        )
    ).all()

    history_stats = {
        user_id: {
            "actions": int(actions),
            "closed": int(closed),
        }
        for user_id, actions, closed in history_rows
    }

    team = []

    for user in investigators:
        activity = history_stats.get(
            user.user_id,
            {"actions": 0, "closed": 0},
        )

        team.append({
            "username": user.username,
            "role": user.role,
            "assigned": assignments.get(user.user_id, 0),
            "closed": activity["closed"],
            "actions": activity["actions"],
        })

    return {
        "total": int(summary.total),
        "active": int(summary.active),
        "resolved": int(summary.resolved),
        "false_positive": int(summary.false_positive),
        "avg_close_label": format_duration(
            summary.avg_close_seconds
        ),
        "team": team,
    }
