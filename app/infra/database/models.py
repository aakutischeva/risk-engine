"""SQLAlchemy ORM models for the Risk Engine persistence layer."""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    JSON,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class TransactionRecord(Base):
    """Persisted transaction with its full risk assessment snapshot.

    The ``risk_details`` column stores the serialised :class:`RiskAssessment`
    so that historical scoring results are preserved even if rule logic changes
    in future deployments.
    """

    __tablename__ = "transactions"

    transaction_id = Column(String(64), primary_key=True, index=True)
    amount = Column(Float, nullable=False)
    payer_key = Column(String(256), nullable=False, index=True)
    receiver_key = Column(String(256), nullable=False)
    transaction_type = Column(String(16), nullable=False)
    fraud_score = Column(Float, nullable=False)
    risk_level = Column(String(16), nullable=False, index=True)
    risk_details = Column(JSON, nullable=False)
    metadata_ = Column("metadata", JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    __table_args__ = (
        Index("ix_transactions_payer_created", "payer_key", "created_at"),
        Index("ix_transactions_risk_created", "risk_level", "created_at"),
    )


class AlertRecord(Base):
    """Fraud alert generated for HIGH and CRITICAL transactions.

    Each alert tracks the rules that fired and its lifecycle status
    (OPEN → ACKNOWLEDGED → RESOLVED or FALSE_POSITIVE).
    """

    __tablename__ = "alerts"

    alert_id = Column(String(64), primary_key=True, index=True)
    transaction_id = Column(String(64), nullable=False, index=True)
    risk_level = Column(String(16), nullable=False, index=True)
    fraud_score = Column(Float, nullable=False)
    rules_triggered = Column(JSON, nullable=False)
    status = Column(String(32), nullable=False, default="OPEN", index=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    resolved_at = Column(DateTime, nullable=True)

    assigned_to_user_id = Column(
        String(36),
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )



class AlertHistoryRecord(Base):
    """Audit history of fraud alert investigations."""

    __tablename__ = "alert_history"

    event_id = Column(String(36), primary_key=True)

    alert_id = Column(
        String(64),
        ForeignKey("alerts.alert_id"),
        nullable=False,
    )

    actor_user_id = Column(
        String(36),
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )

    actor_username = Column(String(64), nullable=False)

    action = Column(String(32), nullable=False)

    old_status = Column(String(32), nullable=True)
    new_status = Column(String(32), nullable=True)

    old_assignee_id = Column(String(36), nullable=True)
    new_assignee_id = Column(String(36), nullable=True)

    notes = Column(Text, nullable=True)

    created_at = Column(
        DateTime,
        nullable=False,
        default=_utcnow,
    )

    __table_args__ = (
        Index(
            "ix_alert_history_alert_created",
            "alert_id",
            "created_at",
        ),
    )


class OutboxEvent(Base):
    """Event written atomically with a transaction, awaiting RabbitMQ delivery."""

    __tablename__ = "outbox_events"

    event_id = Column(String(64), primary_key=True)
    event_type = Column(String(100), nullable=False)
    aggregate_id = Column(String(64), nullable=False)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    published_at = Column(DateTime, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("event_type", "aggregate_id", name="uq_outbox_event_type_aggregate"),
        Index("ix_outbox_pending", "published_at", "created_at"),
    )


class UserRecord(Base):
    """Application user with role-based access."""

    __tablename__ = "users"

    user_id = Column(String(36), primary_key=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    payer_key = Column(String(256), unique=True, nullable=True)
    role = Column(String(16), nullable=False, default="user")
    is_active = Column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at = Column(DateTime, nullable=False, default=_utcnow)
