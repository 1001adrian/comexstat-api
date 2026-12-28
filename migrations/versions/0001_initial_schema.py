"""Initial schema: users and trade records.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-28

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=512), nullable=False),
        sa.Column("can_write", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_table(
        "trade_records",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("flow", sa.String(length=6), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("ncm_code", sa.String(length=8), nullable=False),
        sa.Column("country_code", sa.String(length=3), nullable=False),
        sa.Column("state_code", sa.String(length=2), nullable=False),
        sa.Column("fob_value_usd_cents", sa.BigInteger(), nullable=False),
        sa.Column("net_weight_kg", sa.BigInteger(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "flow",
            "year",
            "month",
            "ncm_code",
            "country_code",
            "state_code",
            name="uq_trade_record_dimensions",
        ),
    )
    op.create_index("ix_trade_records_flow", "trade_records", ["flow"], unique=False)
    op.create_index("ix_trade_records_year", "trade_records", ["year"], unique=False)
    op.create_index("ix_trade_records_ncm_code", "trade_records", ["ncm_code"], unique=False)
    op.create_index(
        "ix_trade_records_country_code", "trade_records", ["country_code"], unique=False
    )
    op.create_index("ix_trade_records_state_code", "trade_records", ["state_code"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_trade_records_state_code", table_name="trade_records")
    op.drop_index("ix_trade_records_country_code", table_name="trade_records")
    op.drop_index("ix_trade_records_ncm_code", table_name="trade_records")
    op.drop_index("ix_trade_records_year", table_name="trade_records")
    op.drop_index("ix_trade_records_flow", table_name="trade_records")
    op.drop_table("trade_records")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
