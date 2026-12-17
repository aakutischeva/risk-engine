"""Session identity, role-based authorization and CSRF protection."""

import hmac
import secrets

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.database.connection import get_session
from app.infra.database.models import UserRecord


async def current_user(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> UserRecord:
    uid = request.session.get("uid")
    if not isinstance(uid, str):
        raise HTTPException(status_code=401, detail="Authentication required")
    user = await db.get(UserRecord, uid)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


async def require_admin(user: UserRecord = Depends(current_user)) -> UserRecord:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator privileges required")
    return user



async def require_investigator(
    user: UserRecord = Depends(current_user),
) -> UserRecord:
    """Allow active administrators and fraud analysts."""
    if user.role not in {"admin", "analyst"}:
        raise HTTPException(
            status_code=403,
            detail="Investigator privileges required",
        )
    return user


def api_csrf(request: Request) -> None:
    """Require CSRF header for cookie-authenticated state-changing JSON API calls."""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        check_csrf(request, request.headers.get("X-CSRF-Token"))


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def check_csrf(request: Request, submitted: str | None) -> None:
    expected = request.session.get("csrf")
    if not isinstance(expected, str) or not isinstance(submitted, str) or not hmac.compare_digest(expected, submitted):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
