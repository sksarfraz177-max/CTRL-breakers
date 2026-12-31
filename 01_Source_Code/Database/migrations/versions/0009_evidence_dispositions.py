"""Add append-only evidence_dispositions table for Phase 5 human review of flagged evidence.

Revision ID: 0009_evidence_dispositions
Revises: 0008_preventive_actions
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009_evidence_dispositions"
down_revision: Union[str, Sequence[str], None] = "0008_preventive_actions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0009: {violations}")


def upgrade() -> None:
    op.create_table(
        "evidence_dispositions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("evidence_id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("disposition", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("flags_snapshot", sa.JSON(), nullable=True),
        sa.Column("actor", sa.String(length=30), nullable=False),
        sa.Column("actor_role", sa.String(length=20), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "disposition IN ('cleared_as_benign', 'escalated_suspicious', 'needs_reinspection')",
            name="disposition",
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_evidence_dispositions_id", "evidence_dispositions", ["id"], unique=False)
    op.create_index("ix_evidence_dispositions_evidence_id", "evidence_dispositions", ["evidence_id"], unique=False)
    op.create_index("ix_evidence_dispositions_complaint_id", "evidence_dispositions", ["complaint_id"], unique=False)
    op.create_index("ix_evidence_dispositions_disposition", "evidence_dispositions", ["disposition"], unique=False)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    op.drop_index("ix_evidence_dispositions_disposition", table_name="evidence_dispositions")
    op.drop_index("ix_evidence_dispositions_complaint_id", table_name="evidence_dispositions")
    op.drop_index("ix_evidence_dispositions_evidence_id", table_name="evidence_dispositions")
    op.drop_index("ix_evidence_dispositions_id", table_name="evidence_dispositions")
    op.drop_table("evidence_dispositions")
    _check_sqlite_fk_integrity()
