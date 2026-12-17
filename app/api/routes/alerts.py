"""Authenticated fraud investigation API."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import AlertStatus, RiskLevel
from app.domain.schemas.alert import (
    AlertAssignRequest,
    AlertHistoryResponse,
    AlertListResponse,
    AlertNoteRequest,
    AlertResponse,
    AlertUpdateRequest,
)
from app.infra.database.connection import get_session
from app.infra.database.models import UserRecord
from app.services.alert_service import AlertService
from app.services.case_management_service import (
    CaseManagementService,
    CaseNotFoundError,
    CaseConflictError,
    InvalidAssigneeError,
)
from app.core.auth import api_csrf, require_investigator


router = APIRouter(
    prefix="/alerts",
    tags=["Alerts"],
    dependencies=[Depends(require_investigator)],
)


def case_error(exc: Exception) -> HTTPException:
    if isinstance(exc, CaseNotFoundError):
        return HTTPException(404, "Investigation not found")
    if isinstance(exc, CaseConflictError):
        return HTTPException(409, str(exc))
    if isinstance(exc, InvalidAssigneeError):
        return HTTPException(422, str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(422, str(exc))
    return HTTPException(500, "Unexpected investigation error")


@router.get("", response_model=AlertListResponse)
async def list_alerts(
    status_filter: AlertStatus | None = Query(None, alias="status"),
    risk_level: RiskLevel | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    return await AlertService(session=session).list_alerts(
        status=status_filter,
        risk_level=risk_level,
        limit=limit,
        offset=offset,
    )


@router.get("/{alert_id}", response_model=AlertResponse)
async def get_alert(
    alert_id: str,
    session: AsyncSession = Depends(get_session),
):
    result = await AlertService(session=session).get_by_id(alert_id)
    if result is None:
        raise HTTPException(404, "Investigation not found")
    return result


@router.patch("/{alert_id}", response_model=AlertResponse, dependencies=[Depends(api_csrf)])
async def update_alert_status(
    alert_id: str,
    request: AlertUpdateRequest,
    actor: UserRecord = Depends(require_investigator),
    session: AsyncSession = Depends(get_session),
):
    service = CaseManagementService(session)
    try:
        return await service.change_status(
            alert_id, request.status, actor, request.notes
        )
    except (CaseNotFoundError, CaseConflictError, ValueError) as exc:
        raise case_error(exc) from exc


@router.post("/{alert_id}/assign", response_model=AlertResponse, dependencies=[Depends(api_csrf)])
async def assign_alert(
    alert_id: str,
    request: AlertAssignRequest,
    actor: UserRecord = Depends(require_investigator),
    session: AsyncSession = Depends(get_session),
):
    service = CaseManagementService(session)
    try:
        return await service.assign(
            alert_id, request.assignee_id, actor, request.notes
        )
    except (
        CaseNotFoundError,
        CaseConflictError,
        InvalidAssigneeError,
        ValueError,
    ) as exc:
        raise case_error(exc) from exc


@router.post("/{alert_id}/notes", response_model=AlertResponse, dependencies=[Depends(api_csrf)])
async def add_alert_note(
    alert_id: str,
    request: AlertNoteRequest,
    actor: UserRecord = Depends(require_investigator),
    session: AsyncSession = Depends(get_session),
):
    service = CaseManagementService(session)
    try:
        return await service.add_note(
            alert_id, actor, request.notes
        )
    except (CaseNotFoundError, CaseConflictError, ValueError) as exc:
        raise case_error(exc) from exc


@router.get(
    "/{alert_id}/history",
    response_model=list[AlertHistoryResponse],
)
async def get_alert_history(
    alert_id: str,
    session: AsyncSession = Depends(get_session),
):
    service = CaseManagementService(session)
    try:
        return await service.get_history(alert_id)
    except CaseNotFoundError as exc:
        raise case_error(exc) from exc
