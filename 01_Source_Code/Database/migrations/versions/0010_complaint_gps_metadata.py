"""Add nullable device-reported GPS accuracy and capture timestamp columns to complaints.

Revision ID: 0010_complaint_gps_metadata
Revises: 0009_evidence_dispositions
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0010_complaint_gps_metadata"
down_revision: Union[str, Sequence[str], None] = "0009_evidence_dispositions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0010: {violations}")


def upgrade() -> None:
    with op.batch_alter_table("complaints") as batch_op:
        batch_op.add_column(sa.Column("gps_accuracy", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("gps_captured_at", sa.DateTime(), nullable=True))
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    with op.batch_alter_table("complaints") as batch_op:
        batch_op.drop_column("gps_captured_at")
        batch_op.drop_column("gps_accuracy")
    _check_sqlite_fk_integrity()
