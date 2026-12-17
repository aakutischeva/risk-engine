"""Case Management web security and routing tests."""

import base64
import json
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from itsdangerous import TimestampSigner

from app.infra.database.connection import get_session
from app.infra.database.models import (
    AlertRecord,
    TransactionRecord,
    UserRecord,
)
from app.main import app


CSRF = "case-test-csrf-token"


class FakeSession:
    """Isolated database replacement for HTTP tests."""

    async def get(self, model, key):
        if model is UserRecord:
            if key not in {"test-admin", "test-analyst", "test-user"}:
                return None

            return UserRecord(
                user_id=key,
                username=key,
                password_hash="test-only",
                role={"test-admin": "admin", "test-analyst": "analyst", "test-user": "user"}[key],
                is_active=True,
            )

        if model is AlertRecord and key == "test-alert":
            return SimpleNamespace(
                alert_id="test-alert",
                transaction_id="test-tx",
                risk_level="HIGH",
                fraud_score=75.0,
                status="OPEN",
                assigned_to_user_id=None,
                created_at=datetime.now(UTC),
                resolved_at=None,
            )

        if model is TransactionRecord:
            return None

        return None

    async def scalar(self, statement):
        return 0

    async def scalars(self, statement):
        return SimpleNamespace(all=lambda: [])

    async def execute(self, statement):
        return SimpleNamespace(
            one=lambda: SimpleNamespace(
                total=0,
                active=0,
                resolved=0,
                false_positive=0,
                avg_close_seconds=None,
            ),
            all=lambda: [],
            scalars=lambda: SimpleNamespace(all=lambda: []),
        )


@pytest.fixture(autouse=True)
def isolate_database():
    previous = app.dependency_overrides.get(get_session)

    async def fake_session():
        yield FakeSession()

    app.dependency_overrides[get_session] = fake_session

    yield

    if previous is None:
        app.dependency_overrides.pop(get_session, None)
    else:
        app.dependency_overrides[get_session] = previous


def signed_cookie(role):
    uid = {"admin": "test-admin", "analyst": "test-analyst", "user": "test-user"}[role]

    payload = base64.b64encode(
        json.dumps({"uid": uid, "csrf": CSRF}).encode()
    )

    return TimestampSigner(
        os.environ["RISK_ENGINE_SESSION_SECRET"]
    ).sign(payload).decode()


async def request(method, path, role=None, **kwargs):
    cookies = {}

    if role:
        cookies["risk_engine_session"] = signed_cookie(role)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        follow_redirects=False,
        cookies=cookies,
    ) as client:
        return await client.request(method, path, **kwargs)


@pytest.mark.asyncio
async def test_anonymous_cannot_open_queue():
    response = await request("GET", "/admin/cases")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_regular_user_cannot_open_queue():
    response = await request(
        "GET", "/admin/cases", role="user"
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_can_open_queue():
    response = await request(
        "GET", "/admin/cases", role="admin"
    )
    assert response.status_code == 200
    assert "Очередь расследований" in response.text


@pytest.mark.asyncio
async def test_admin_can_open_case_detail():
    response = await request(
        "GET",
        "/admin/cases/test-alert",
        role="admin",
    )
    assert response.status_code == 200
    assert "Карточка расследования" in response.text
    assert "test-tx" in response.text


@pytest.mark.asyncio
async def test_action_without_csrf_is_denied():
    response = await request(
        "POST",
        "/admin/cases/test-alert/action",
        role="admin",
        data={"action": "note", "notes": "Test"},
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_valid_comment_calls_service():
    with patch(
        "app.services.case_management_service."
        "CaseManagementService.add_note",
        new_callable=AsyncMock,
    ) as add_note:
        response = await request(
            "POST",
            "/admin/cases/test-alert/action",
            role="admin",
            data={
                "csrf": CSRF,
                "action": "note",
                "notes": "Reviewed by analyst",
            },
        )

    assert response.status_code in {302, 303, 307}
    add_note.assert_awaited_once()


@pytest.mark.asyncio
async def test_regular_user_cannot_modify_case():
    response = await request(
        "POST",
        "/admin/cases/test-alert/action",
        role="user",
        data={
            "csrf": CSRF,
            "action": "note",
            "notes": "Unauthorized",
        },
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_analyst_can_open_queue():
    response = await request(
        "GET", "/admin/cases", role="analyst"
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_analyst_can_open_case_detail():
    response = await request(
        "GET", "/admin/cases/test-alert", role="analyst"
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_analyst_can_add_comment():
    with patch(
        "app.services.case_management_service."
        "CaseManagementService.add_note",
        new_callable=AsyncMock,
    ) as add_note:
        response = await request(
            "POST",
            "/admin/cases/test-alert/action",
            role="analyst",
            data={
                "csrf": CSRF,
                "action": "note",
                "notes": "Analyst investigation test",
            },
        )

    assert response.status_code in {302, 303, 307}
    add_note.assert_awaited_once()


@pytest.mark.asyncio
async def test_analyst_cannot_open_admin_panel():
    response = await request(
        "GET", "/admin", role="analyst"
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_analyst_cannot_access_admin_transaction_api():
    response = await request(
        "GET", "/transactions", role="analyst"
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_analyst_can_read_investigation_history():
    with patch(
        "app.services.case_management_service."
        "CaseManagementService.get_history",
        new_callable=AsyncMock,
        return_value=[],
    ):
        response = await request(
            "GET",
            "/alerts/test-alert/history",
            role="analyst",
        )

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_analyst_login_redirects_to_investigations():
    analyst = UserRecord(
        user_id="test-analyst",
        username="case_analyst",
        password_hash="test-only",
        role="analyst",
        is_active=True,
    )

    with patch.object(
        FakeSession,
        "scalar",
        new_callable=AsyncMock,
        create=True,
        return_value=analyst,
    ) as lookup, patch(
        "app.api.routes.web.verify_password",
        return_value=True,
    ):
        response = await request(
            "POST",
            "/login",
            role="analyst",
            data={
                "csrf": CSRF,
                "username": "case_analyst",
                "password": "test-password",
            },
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/admin/cases"
    lookup.assert_awaited_once()


@pytest.mark.asyncio
async def test_case_queue_filters_and_pagination():
    from sqlalchemy.dialects import postgresql

    with (
        patch.object(
            FakeSession,
            "scalar",
            new_callable=AsyncMock,
            return_value=45,
        ) as count_query,
        patch.object(
            FakeSession,
            "scalars",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(all=lambda: []),
        ) as list_queries,
    ):
        response = await request(
            "GET",
            "/admin/cases",
            role="analyst",
            params={
                "status": "OPEN",
                "risk_level": "HIGH",
                "assignee": "unassigned",
                "q": "demo",
                "page": 2,
            },
        )

    assert response.status_code == 200
    assert "Найдено: 45" in response.text
    assert "Страница 2 из 3" in response.text

    count_sql = str(
        count_query.await_args.args[0].compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "alerts.status = 'OPEN'" in count_sql
    assert "alerts.risk_level = 'HIGH'" in count_sql
    assert "alerts.assigned_to_user_id IS NULL" in count_sql
    assert "ILIKE" in count_sql

    list_sql = str(
        list_queries.await_args_list[-1].args[0].compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "LIMIT 20" in list_sql
    assert "OFFSET 20" in list_sql


@pytest.mark.asyncio
async def test_case_queue_rejects_invalid_filters():
    for params in (
        {"status": "INVALID"},
        {"risk_level": "LOW"},
        {"assignee": "unknown-user"},
        {"page": 0},
    ):
        response = await request(
            "GET",
            "/admin/cases",
            role="analyst",
            params=params,
        )
        assert response.status_code == 422


@pytest.mark.asyncio
async def test_case_queue_rejects_regular_user():
    response = await request(
        "GET",
        "/admin/cases",
        role="user",
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_case_queue_displays_statistics():
    response = await request(
        "GET",
        "/admin/cases",
        role="analyst",
    )

    assert response.status_code == 200
    assert "Всего расследований" in response.text
    assert "Среднее время закрытия" in response.text
    assert "Работа сотрудников" in response.text


@pytest.mark.asyncio
async def test_case_queue_displays_statistics():
    response = await request(
        "GET",
        "/admin/cases",
        role="analyst",
    )

    assert response.status_code == 200
    assert "Всего расследований" in response.text
    assert "Среднее время закрытия" in response.text
    assert "Работа сотрудников" in response.text
