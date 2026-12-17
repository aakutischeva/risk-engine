"""Unit tests for fraud investigation workflows."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.domain.enums import AlertStatus
from app.services.case_management_service import (
    CaseManagementService,
    CaseConflictError,
)


def make_actor(role="admin", active=True):
    return SimpleNamespace(
        user_id="admin-1",
        username="test_admin",
        role=role,
        is_active=active,
    )


def make_service(status=AlertStatus.OPEN.value):
    alert = SimpleNamespace(
        alert_id="alert-1",
        status=status,
        assigned_to_user_id=None,
        notes=None,
        resolved_at=None,
    )

    session = SimpleNamespace(
        add=Mock(),
        flush=AsyncMock(),
        get=AsyncMock(),
    )

    service = CaseManagementService(session)
    service._lock_case = AsyncMock(return_value=alert)

    return service, session, alert


@pytest.mark.asyncio
async def test_assign_administrator_records_history():
    service, session, alert = make_service()

    session.get.return_value = SimpleNamespace(
        user_id="admin-2",
        role="admin",
        is_active=True,
    )

    await service.assign(
        "alert-1",
        "admin-2",
        make_actor(),
        "Assigned for investigation",
    )

    assert alert.assigned_to_user_id == "admin-2"

    event = session.add.call_args.args[0]
    assert event.action == "ASSIGNED"
    assert event.actor_username == "test_admin"
    assert event.new_assignee_id == "admin-2"

    session.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_valid_status_transition_records_history():
    service, session, alert = make_service()

    await service.change_status(
        "alert-1",
        AlertStatus.ACKNOWLEDGED,
        make_actor(),
    )

    assert alert.status == AlertStatus.ACKNOWLEDGED.value

    event = session.add.call_args.args[0]
    assert event.action == "STATUS_CHANGED"
    assert event.old_status == AlertStatus.OPEN.value
    assert event.new_status == AlertStatus.ACKNOWLEDGED.value


@pytest.mark.asyncio
async def test_invalid_transition_does_not_change_case():
    service, session, alert = make_service()

    with pytest.raises(CaseConflictError):
        await service.change_status(
            "alert-1",
            AlertStatus.RESOLVED,
            make_actor(),
            "Invalid direct resolution",
        )

    assert alert.status == AlertStatus.OPEN.value
    session.add.assert_not_called()
    session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_regular_user_cannot_manage_case():
    service, session, alert = make_service()

    with pytest.raises(PermissionError):
        await service.add_note(
            "alert-1",
            make_actor(role="user"),
            "Unauthorized change",
        )

    assert alert.notes is None
    service._lock_case.assert_not_awaited()
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_closed_case_rejects_new_comments():
    service, session, _ = make_service(
        AlertStatus.RESOLVED.value
    )

    with pytest.raises(CaseConflictError):
        await service.add_note(
            "alert-1",
            make_actor(),
            "Late comment",
        )

    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_resolution_requires_note():
    service, session, alert = make_service(
        AlertStatus.ACKNOWLEDGED.value
    )

    with pytest.raises(ValueError):
        await service.change_status(
            "alert-1",
            AlertStatus.RESOLVED,
            make_actor(),
        )

    assert alert.resolved_at is None
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_analyst_can_add_note_to_open_case():
    service, session, alert = make_service()

    await service.add_note(
        "alert-1",
        make_actor(role="analyst"),
        "Reviewed by antifraud analyst",
    )

    assert alert.notes == "Reviewed by antifraud analyst"

    event = session.add.call_args.args[0]
    assert event.action == "NOTE_ADDED"
    assert event.actor_username == "test_admin"
    session.flush.assert_awaited_once()
