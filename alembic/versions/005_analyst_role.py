"""Allow analyst role for antifraud investigations."""

from alembic import op
import sqlalchemy as sa


revision = "005"
down_revision = "004_case_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_users_role",
        "users",
        type_="check",
    )

    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('admin', 'analyst', 'user')",
    )


def downgrade() -> None:
    connection = op.get_bind()

    analyst_count = connection.execute(
        sa.text(
            "SELECT COUNT(*) FROM users "
            "WHERE role = 'analyst'"
        )
    ).scalar_one()

    if analyst_count:
        raise RuntimeError(
            "Cannot downgrade while analyst users exist."
        )

    op.drop_constraint(
        "ck_users_role",
        "users",
        type_="check",
    )

    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('admin', 'user')",
    )
