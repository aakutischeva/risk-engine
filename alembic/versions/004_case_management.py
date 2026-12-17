"""Add case assignment and investigation audit history."""

from alembic import op
import sqlalchemy as sa

revision = "004_case_management"
down_revision = '003'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "alerts",
        sa.Column("assigned_to_user_id", sa.String(36), nullable=True),
    )
    op.create_foreign_key(
        "fk_alerts_assignee_users",
        "alerts", "users",
        ["assigned_to_user_id"], ["user_id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_alerts_assigned_to_user_id",
        "alerts", ["assigned_to_user_id"],
    )

    op.create_table(
        "alert_history",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column(
            "alert_id", sa.String(64),
            sa.ForeignKey("alerts.alert_id"),
            nullable=False,
        ),
        sa.Column(
            "actor_user_id", sa.String(36),
            sa.ForeignKey("users.user_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor_username", sa.String(64), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("old_status", sa.String(32), nullable=True),
        sa.Column("new_status", sa.String(32), nullable=True),
        sa.Column("old_assignee_id", sa.String(36), nullable=True),
        sa.Column("new_assignee_id", sa.String(36), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index(
        "ix_alert_history_alert_created",
        "alert_history", ["alert_id", "created_at"],
    )


def downgrade():
    op.drop_index(
        "ix_alert_history_alert_created",
        table_name="alert_history",
    )
    op.drop_table("alert_history")
    op.drop_index(
        "ix_alerts_assigned_to_user_id",
        table_name="alerts",
    )
    op.drop_constraint(
        "fk_alerts_assignee_users",
        "alerts",
        type_="foreignkey",
    )
    op.drop_column("alerts", "assigned_to_user_id")
