"""Add nullable unique idempotency_key on complaints for reliable offline retry submission.

Revision ID: 0007_wave2_offline_idempotency
Revises: 0006_wave1_extensions
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_wave2_offline_idempotency"
down_revision: Union[str, Sequence[str], None] = "0006_wave1_extensions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0007: {violations}")


def upgrade() -> None:
    with op.batch_alter_table("complaints") as batch_op:
        batch_op.add_column(sa.Column("idempotency_key", sa.String(length=80), nullable=True))
        batch_op.create_index("ix_complaints_idempotency_key", ["idempotency_key"], unique=True)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    with op.batch_alter_table("complaints") as batch_op:
        batch_op.drop_index("ix_complaints_idempotency_key")
        batch_op.drop_column("idempotency_key")
    _check_sqlite_fk_integrity()
