"""Browser-facing Risk Engine user and administrator interfaces."""

import re
import secrets
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from loguru import logger
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.dashboard import get_stats
from app.core.auth import require_investigator
from app.core.auth import check_csrf, csrf_token, current_user, require_admin
from app.core.security import verify_password
from app.domain.schemas.transaction import TransactionSubmit
from app.infra.cache.redis_client import get_redis
from app.infra.database.connection import get_session
from app.infra.database.models import AlertRecord, TransactionRecord, UserRecord
from app.services.transaction_service import TransactionService

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory="app/templates")


def go(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


@router.get("/")
async def home() -> RedirectResponse:
    return go("/login")


@router.get("/login")
async def login_page(request: Request):
    return templates.TemplateResponse(
        request, "login.html", {"csrf": csrf_token(request), "error": None}
    )


@router.post("/login")
async def login(request: Request, db: AsyncSession = Depends(get_session)):
    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))
    username = str(form.get("username", "")).strip().lower()[:64]
    password = str(form.get("password", ""))
    username_valid = re.fullmatch(r"[a-z0-9._-]{3,64}", username) is not None
    user = (
        await db.scalar(select(UserRecord).where(UserRecord.username == username))
        if username_valid else None
    )
    ok = False
    if user and user.is_active and len(password) <= 256:
        try:
            ok = verify_password(password, user.password_hash)
        except (ValueError, TypeError):
            ok = False
    if not ok:
        logger.warning("AUTH_LOGIN_FAILED username={}", username if username_valid else "<invalid>")
        return templates.TemplateResponse(
            request, "login.html",
            {"csrf": csrf_token(request), "error": "Неверные учётные данные"},
            status_code=401,
        )
    request.session.clear()
    request.session["uid"] = user.user_id
    request.session["csrf"] = secrets.token_urlsafe(32)
    logger.info("AUTH_LOGIN_SUCCESS username={} role={}", user.username, user.role)
    return go({
        "admin": "/admin",
        "analyst": "/admin/cases",
        "user": "/user",
    }.get(user.role, "/login"))


@router.post("/logout")
async def logout(request: Request):
    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))
    request.session.clear()
    return go("/login")


@router.get("/user")
async def user_page(
    request: Request,
    user: UserRecord = Depends(current_user),
    db: AsyncSession = Depends(get_session),
):
    if user.role != "user" or not user.payer_key:
        raise HTTPException(status_code=403, detail="User account required")
    rows = (await db.scalars(
        select(TransactionRecord)
        .where(TransactionRecord.payer_key == user.payer_key)
        .order_by(TransactionRecord.created_at.desc())
        .limit(30)
    )).all()
    return templates.TemplateResponse(request, "user.html", {
        "user": user, "rows": rows, "csrf": csrf_token(request),
        "result": request.query_params.get("result"),
    })


@router.post("/user/transactions")
async def create_transaction(
    request: Request,
    user: UserRecord = Depends(current_user),
    db: AsyncSession = Depends(get_session),
):
    if user.role != "user" or not user.payer_key:
        raise HTTPException(status_code=403, detail="User account required")
    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))
    try:
        payload = TransactionSubmit(
            transaction_id="ui_" + uuid4().hex,
            amount=form.get("amount"),
            payer_key=user.payer_key,  # Never trust a payer_key from a form.
            receiver_key=str(form.get("receiver_key", "")).strip(),
        )
    except (ValueError, ValidationError):
        return go("/user?result=invalid")
    service = TransactionService(session=db, redis=await get_redis())
    scored = await service.submit(payload)
    logger.info("UI_TRANSACTION_SUBMITTED user={} transaction_id={}", user.username, scored.transaction_id)
    return go("/user?result=created")


@router.get("/admin")
async def admin_page(
    request: Request,
    admin: UserRecord = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
):
    stats = await get_stats(db)
    users = (await db.scalars(
        select(UserRecord).order_by(UserRecord.username).limit(100)
    )).all()
    alerts = (await db.scalars(
        select(AlertRecord).order_by(AlertRecord.created_at.desc()).limit(20)
    )).all()
    return templates.TemplateResponse(request, "admin.html", {
        "admin": admin, "users": users, "alerts": alerts,
        "stats": stats, "csrf": csrf_token(request),
    })


@router.post("/admin/users/{user_id}/toggle")
async def toggle_user(
    user_id: str,
    request: Request,
    admin: UserRecord = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
):
    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))
    if user_id == admin.user_id:
        raise HTTPException(status_code=403, detail="Cannot disable your own account")
    target = await db.get(UserRecord, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    target.is_active = not target.is_active
    logger.warning("ADMIN_USER_STATUS_CHANGED actor={} target={} active={}",
                   admin.username, target.username, target.is_active)
    return go("/admin")


# Case Management: administrator investigation queue


from app.services.case_statistics_service import get_case_statistics
@router.get("/admin/cases")
async def admin_cases_queue(
    request: Request,
    admin: UserRecord = Depends(require_investigator),
    db: AsyncSession = Depends(get_session),
    status: str = Query(default="", max_length=32),
    risk_level: str = Query(default="", max_length=16),
    assignee: str = Query(default="", max_length=64),
    q: str = Query(default="", max_length=128),
    page: int = Query(default=1, ge=1, le=10000),
):
    """Paginated investigation queue with server-side filtering."""

    allowed_statuses = {
        "", "OPEN", "ACKNOWLEDGED", "RESOLVED", "FALSE_POSITIVE"
    }
    allowed_risks = {"", "HIGH", "CRITICAL"}

    if status not in allowed_statuses:
        raise HTTPException(status_code=422, detail="Invalid status")

    if risk_level not in allowed_risks:
        raise HTTPException(status_code=422, detail="Invalid risk level")

    investigators = (
        await db.scalars(
            select(UserRecord)
            .where(UserRecord.role.in_(("admin", "analyst")))
            .order_by(UserRecord.username)
        )
    ).all()

    investigator_ids = {user.user_id for user in investigators}

    if assignee and assignee != "unassigned":
        if assignee not in investigator_ids:
            raise HTTPException(
                status_code=422,
                detail="Invalid assignee",
            )

    conditions = []

    if status:
        conditions.append(AlertRecord.status == status)

    if risk_level:
        conditions.append(AlertRecord.risk_level == risk_level)

    if assignee == "unassigned":
        conditions.append(AlertRecord.assigned_to_user_id.is_(None))
    elif assignee:
        conditions.append(AlertRecord.assigned_to_user_id == assignee)

    search = q.strip()

    if search:
        escaped = (
            search.replace("\\\\", "\\\\\\\\")
            .replace("%", "\\\\%")
            .replace("_", "\\\\_")
        )
        pattern = f"%{escaped}%"

        conditions.append(
            or_(
                AlertRecord.alert_id.ilike(pattern, escape="\\"),
                AlertRecord.transaction_id.ilike(pattern, escape="\\"),
            )
        )

    page_size = 20

    total = int(
        await db.scalar(
            select(func.count(AlertRecord.alert_id))
            .where(*conditions)
        ) or 0
    )

    total_pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, total_pages)

    alerts = (
        await db.scalars(
            select(AlertRecord)
            .where(*conditions)
            .order_by(
                AlertRecord.created_at.desc(),
                AlertRecord.alert_id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    assignees = {
        user.user_id: user.username
        for user in investigators
    }

    missing_ids = {
        alert.assigned_to_user_id
        for alert in alerts
        if alert.assigned_to_user_id
    } - set(assignees)

    if missing_ids:
        missing_users = (
            await db.scalars(
                select(UserRecord)
                .where(UserRecord.user_id.in_(missing_ids))
            )
        ).all()

        assignees.update({
            user.user_id: user.username
            for user in missing_users
        })

    filters = {
        "status": status,
        "risk_level": risk_level,
        "assignee": assignee,
        "q": search,
    }

    case_stats = await get_case_statistics(
        db, investigators
    )

    return templates.TemplateResponse(
        request,
        "cases.html",
        {
            "admin": admin,
            "alerts": alerts,
            "assignees": assignees,
            "investigators": investigators,
            "case_stats": case_stats,
            "filters": filters,
            "filter_query": filters,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "status_names": {
                "OPEN": "Открыто",
                "ACKNOWLEDGED": "Принято в работу",
                "RESOLVED": "Завершено",
                "FALSE_POSITIVE": "Ложное срабатывание",
            },
        },
    )


@router.get("/admin/cases/{alert_id}")
async def admin_case_detail(
    alert_id: str,
    request: Request,
    admin: UserRecord = Depends(require_investigator),
    db: AsyncSession = Depends(get_session),
):
    from app.infra.database.models import AlertHistoryRecord, TransactionRecord
    from app.services.case_management_service import CaseManagementService

    alert = await db.get(AlertRecord, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Investigation not found")

    tx = await db.get(TransactionRecord, alert.transaction_id)
    history = await CaseManagementService(db).get_history(alert_id)

    referenced_ids = {
        uid
        for event in history
        for uid in (event.old_assignee_id, event.new_assignee_id)
        if uid
    }

    if alert.assigned_to_user_id:
        referenced_ids.add(alert.assigned_to_user_id)

    assignee_names = {}

    if referenced_ids:
        referenced_users = (
            await db.scalars(
                select(UserRecord).where(
                    UserRecord.user_id.in_(referenced_ids)
                )
            )
        ).all()

        assignee_names = {
            user.user_id: user.username
            for user in referenced_users
        }

    admin_users = (
        await db.scalars(
            select(UserRecord)
            .where(UserRecord.role.in_(("admin", "analyst")), UserRecord.is_active.is_(True))
            .order_by(UserRecord.username)
        )
    ).all()

    assignee = (
        await db.get(UserRecord, alert.assigned_to_user_id)
        if alert.assigned_to_user_id else None
    )

    status_options = {
        "OPEN": ["ACKNOWLEDGED"],
        "ACKNOWLEDGED": ["RESOLVED", "FALSE_POSITIVE"],
    }.get(alert.status, [])

    rules = (
        tx.risk_details.get("rules_evaluated", [])
        if tx is not None and isinstance(tx.risk_details, dict)
        else []
    )

    return templates.TemplateResponse(
        request,
        "case_detail.html",
        {
            "admin": admin,
            "alert": alert,
            "tx": tx,
            "history": history,
            "rules": rules,
            "admin_users": admin_users,
            "assignee_name": assignee.username if assignee else "Не назначен",
            "status_options": status_options,
            "csrf": csrf_token(request),
            "assignee_names": assignee_names,
            "status_labels": {
                "OPEN": "Открыто",
                "ACKNOWLEDGED": "Принято в работу",
                "RESOLVED": "Завершено",
                "FALSE_POSITIVE": "Ложное срабатывание",
            },
        },
    )


@router.post("/admin/cases/{alert_id}/action")
async def admin_case_action(
    alert_id: str,
    request: Request,
    admin: UserRecord = Depends(require_investigator),
    db: AsyncSession = Depends(get_session),
):
    from app.domain.enums import AlertStatus
    from app.services.case_management_service import (
        CaseManagementService,
        CaseNotFoundError,
        CaseConflictError,
        InvalidAssigneeError,
    )

    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))

    action = str(form.get("action", "")).strip()
    notes = str(form.get("notes", "")).strip()
    service = CaseManagementService(db)

    try:
        if action == "assign":
            assignee_id = str(form.get("assignee_id", "")).strip() or None
            await service.assign(alert_id, assignee_id, admin, notes)

        elif action == "status":
            try:
                new_status = AlertStatus(str(form.get("status", "")))
            except ValueError as exc:
                raise HTTPException(
                    status_code=422,
                    detail="Invalid investigation status",
                ) from exc

            await service.change_status(
                alert_id, new_status, admin, notes
            )

        elif action == "note":
            await service.add_note(alert_id, admin, notes)

        else:
            raise HTTPException(
                status_code=400,
                detail="Unknown investigation action",
            )

    except CaseNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail="Investigation not found"
        ) from exc

    except CaseConflictError:
        return go(f"/admin/cases/{alert_id}?error=conflict")

    except InvalidAssigneeError:
        return go(f"/admin/cases/{alert_id}?error=invalid_assignee")

    except ValueError as exc:
        code = (
            "resolution_note_required"
            if str(exc) == "A resolution note is required"
            else "invalid_input"
        )
        return go(f"/admin/cases/{alert_id}?error={code}")

    return go(f"/admin/cases/{alert_id}?result=updated")


@router.get("/_internal/ui/bootstrap")
async def ui_bootstrap(request: Request):
    """Provide a session-bound CSRF token to the frontend service."""
    from fastapi.responses import JSONResponse

    return JSONResponse(
        {"csrf": csrf_token(request)},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/_internal/ui/operator")
async def operator_ui_data(
    request: Request,
    user: UserRecord = Depends(current_user),
    db: AsyncSession = Depends(get_session),
):
    """Return data for the separate operator frontend."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse

    if user.role != "user" or not user.payer_key:
        raise HTTPException(
            status_code=403,
            detail="User account required",
        )

    rows = (await db.scalars(
        select(TransactionRecord)
        .where(TransactionRecord.payer_key == user.payer_key)
        .order_by(TransactionRecord.created_at.desc())
        .limit(30)
    )).all()

    transactions = [
        {
            "transaction_id": row.transaction_id,
            "amount": row.amount,
            "receiver_key": row.receiver_key,
            "fraud_score": row.fraud_score,
            "risk_level": row.risk_level,
            "created_at": row.created_at,
        }
        for row in rows
    ]

    return JSONResponse(
        content=jsonable_encoder({
            "user": {
                "user_id": user.user_id,
                "username": user.username,
                "role": user.role,
                "payer_key": user.payer_key,
            },
            "rows": transactions,
            "csrf": csrf_token(request),
        }),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/_internal/ui/admin")
async def admin_ui_data(
    request: Request,
    admin: UserRecord = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
):
    """Provide authorized administrator dashboard data."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse

    stats = await get_stats(db)

    users = (await db.scalars(
        select(UserRecord)
        .order_by(UserRecord.username)
        .limit(100)
    )).all()

    alerts = (await db.scalars(
        select(AlertRecord)
        .order_by(AlertRecord.created_at.desc())
        .limit(20)
    )).all()

    data = {
        "admin": {
            "user_id": admin.user_id,
            "username": admin.username,
            "role": admin.role,
        },
        "stats": stats,
        "users": [
            {
                "user_id": u.user_id,
                "username": u.username,
                "role": u.role,
                "payer_key": u.payer_key,
                "is_active": u.is_active,
            }
            for u in users
        ],
        "alerts": [
            {
                "alert_id": a.alert_id,
                "transaction_id": a.transaction_id,
                "risk_level": a.risk_level,
                "fraud_score": a.fraud_score,
                "status": a.status,
            }
            for a in alerts
        ],
        "csrf": csrf_token(request),
    }

    return JSONResponse(
        content=jsonable_encoder(data),
        headers={"Cache-Control": "no-store"},
    )


# Internal data endpoints for the separate Case Management frontend.
# Existing handlers remain the source of business logic and authorization.

def _case_ui_value(obj, field):
    return obj[field] if isinstance(obj, dict) else getattr(obj, field)


@router.get("/_internal/ui/cases")
async def cases_ui_data(
    request: Request,
    admin: UserRecord = Depends(require_investigator),
    db: AsyncSession = Depends(get_session),
    status: str = Query(default="", max_length=32),
    risk_level: str = Query(default="", max_length=16),
    assignee: str = Query(default="", max_length=64),
    q: str = Query(default="", max_length=128),
    page: int = Query(default=1, ge=1, le=10000),
):
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse

    rendered = await admin_cases_queue(
        request=request,
        admin=admin,
        db=db,
        status=status,
        risk_level=risk_level,
        assignee=assignee,
        q=q,
        page=page,
    )

    c = rendered.context
    stats = c["case_stats"]

    data = {
        "admin": {
            "user_id": admin.user_id,
            "username": admin.username,
            "role": admin.role,
        },
        "alerts": [
            {
                "alert_id": a.alert_id,
                "transaction_id": a.transaction_id,
                "created_at": str(a.created_at),
                "risk_level": a.risk_level,
                "fraud_score": a.fraud_score,
                "status": a.status,
                "assigned_to_user_id": a.assigned_to_user_id,
            }
            for a in c["alerts"]
        ],
        "assignees": c["assignees"],
        "investigators": [
            {
                "user_id": u.user_id,
                "username": u.username,
                "role": u.role,
            }
            for u in c["investigators"]
        ],
        "case_stats": {
            "total": _case_ui_value(stats, "total"),
            "active": _case_ui_value(stats, "active"),
            "resolved": _case_ui_value(stats, "resolved"),
            "false_positive": _case_ui_value(stats, "false_positive"),
            "avg_close_label": _case_ui_value(stats, "avg_close_label"),
            "team": [
                {
                    key: _case_ui_value(member, key)
                    for key in ("username", "role", "assigned", "closed", "actions")
                }
                for member in _case_ui_value(stats, "team")
            ],
        },
        "filters": c["filters"],
        "filter_query": c["filter_query"],
        "total": c["total"],
        "page": c["page"],
        "page_size": c["page_size"],
        "total_pages": c["total_pages"],
        "status_names": c["status_names"],
    }

    return JSONResponse(
        jsonable_encoder(data),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/_internal/ui/cases/{alert_id}")
async def case_detail_ui_data(
    alert_id: str,
    request: Request,
    admin: UserRecord = Depends(require_investigator),
    db: AsyncSession = Depends(get_session),
):
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse

    rendered = await admin_case_detail(
        alert_id=alert_id,
        request=request,
        admin=admin,
        db=db,
    )

    c = rendered.context
    alert = c["alert"]
    tx = c["tx"]

    data = {
        "admin": {
            "user_id": admin.user_id,
            "username": admin.username,
            "role": admin.role,
        },
        "alert": {
            key: getattr(alert, key)
            for key in (
                "alert_id", "transaction_id", "status",
                "risk_level", "fraud_score",
                "assigned_to_user_id",
            )
        },
        "tx": (
            {
                key: getattr(tx, key)
                for key in (
                    "amount", "payer_key", "receiver_key",
                    "transaction_type",
                )
            }
            if tx is not None else None
        ),
        "history": [
            {
                key: getattr(event, key)
                for key in (
                    "action", "actor_username", "created_at",
                    "old_status", "new_status", "notes",
                    "old_assignee_id", "new_assignee_id",
                )
            }
            for event in c["history"]
        ],
        "rules": c["rules"],
        "admin_users": [
            {
                "user_id": u.user_id,
                "username": u.username,
            }
            for u in c["admin_users"]
        ],
        "assignee_name": c["assignee_name"],
        "status_options": c["status_options"],
        "csrf": c["csrf"],
        "assignee_names": c["assignee_names"],
        "status_labels": c["status_labels"],
    }

    data["alert"]["created_at"] = str(alert.created_at)
    data["alert"]["resolved_at"] = (
        str(alert.resolved_at) if alert.resolved_at else None
    )

    return JSONResponse(
        jsonable_encoder(data),
        headers={"Cache-Control": "no-store"},
    )
