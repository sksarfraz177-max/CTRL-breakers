"""Add citizen_accounts table and nullable complaints.citizen_id FK.

Revision ID: 0013_citizen_accounts
Revises: 0012_civic_severity_intelligence
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0013_citizen_accounts"
down_revision: Union[str, Sequence[str], None] = "0012_civic_severity_intelligence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0013: {violations}")


def upgrade() -> None:
    op.create_table(
        "citizen_accounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("citizen_code", sa.String(length=30), nullable=False),
        sa.Column("phone", sa.String(length=15), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("citizen_code", name="uq_citizen_accounts_citizen_code"),
        sa.UniqueConstraint("phone", name="uq_citizen_accounts_phone"),
    )
    op.create_index("ix_citizen_accounts_id", "citizen_accounts", ["id"], unique=False)
    op.create_index("ix_citizen_accounts_citizen_code", "citizen_accounts", ["citizen_code"], unique=True)
    op.create_index("ix_citizen_accounts_phone", "citizen_accounts", ["phone"], unique=True)

    with op.batch_alter_table("complaints") as batch_op:
        batch_op.add_column(sa.Column("citizen_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_complaints_citizen_id_citizen_accounts",
            "citizen_accounts",
            ["citizen_id"],
            ["id"],
            ondelete="NO ACTION",
        )
        batch_op.create_index("ix_complaints_citizen_id", ["citizen_id"], unique=False)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    with op.batch_alter_table("complaints") as batch_op:
        batch_op.drop_index("ix_complaints_citizen_id")
        batch_op.drop_constraint("fk_complaints_citizen_id_citizen_accounts", type_="foreignkey")
        batch_op.drop_column("citizen_id")

    op.drop_index("ix_citizen_accounts_phone", table_name="citizen_accounts")
    op.drop_index("ix_citizen_accounts_citizen_code", table_name="citizen_accounts")
    op.drop_index("ix_citizen_accounts_id", table_name="citizen_accounts")
    op.drop_table("citizen_accounts")
    _check_sqlite_fk_integrity()
