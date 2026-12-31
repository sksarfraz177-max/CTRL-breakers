"""Add nullable Login ID, password_hash, email, and address columns to citizen_accounts.

Revision ID: 0014_citizen_login_credentials
Revises: 0013_citizen_accounts
Create Date: 2026-12-30

Backward-compatible & additive: existing OTP-only citizen accounts keep NULL
login_id and password_hash without inventing passwords.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0014_citizen_login_credentials"
down_revision: Union[str, Sequence[str], None] = "0013_citizen_accounts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0014: {violations}")


def upgrade() -> None:
    with op.batch_alter_table("citizen_accounts") as batch_op:
        batch_op.add_column(sa.Column("login_id", sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column("password_hash", sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column("email", sa.String(length=160), nullable=True))
        batch_op.add_column(sa.Column("address", sa.Text(), nullable=True))
        batch_op.create_index("ix_citizen_accounts_login_id", ["login_id"], unique=True)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    with op.batch_alter_table("citizen_accounts") as batch_op:
        batch_op.drop_index("ix_citizen_accounts_login_id")
        batch_op.drop_column("address")
        batch_op.drop_column("email")
        batch_op.drop_column("password_hash")
        batch_op.drop_column("login_id")
    _check_sqlite_fk_integrity()
