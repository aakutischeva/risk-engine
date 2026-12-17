"""Pydantic schemas for fraud alert request/response contracts."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import AlertStatus, RiskLevel


class AlertResponse(BaseModel):
    """Fraud alert resource returned by the API."""

    alert_id: str
    transaction_id: str
    risk_level: RiskLevel
    fraud_score: float
    rules_triggered: list[str]
    status: AlertStatus
    created_at: datetime
    resolved_at: datetime | None = None
    assigned_to_user_id: str | None = None
    notes: str | None = None

    model_config = {"from_attributes": True}


class AlertUpdateRequest(BaseModel):
    """Payload for updating the lifecycle status of a fraud alert."""

    status: AlertStatus = Field(..., description="New status to transition the alert into.")
    notes: str | None = Field(
        default=None,
        max_length=1024,
        description="Optional analyst notes recorded with the status transition.",
    )


class AlertListResponse(BaseModel):
    """Paginated list of alert resources."""

    total: int
    items: list[AlertResponse]


class AlertAssignRequest(BaseModel):
    """Assign or unassign an investigation."""

    assignee_id: str | None = Field(
        ...,
        description="User ID of the assignee, or null to unassign.",
    )
    notes: str | None = Field(default=None, max_length=1024)


class AlertNoteRequest(BaseModel):
    """Add an analyst comment."""

    notes: str = Field(..., min_length=1, max_length=1024)


class AlertHistoryResponse(BaseModel):
    """One event in the investigation audit trail."""

    event_id: str
    alert_id: str
    actor_user_id: str | None
    actor_username: str
    action: str
    old_status: str | None
    new_status: str | None
    old_assignee_id: str | None
    new_assignee_id: str | None
    notes: str | None
    created_at: datetime

    model_config = {"from_attributes": True}
