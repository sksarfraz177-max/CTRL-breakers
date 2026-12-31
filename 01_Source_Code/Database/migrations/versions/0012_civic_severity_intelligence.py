"""Add append-only priority_assessments table for Civic Severity Intelligence (CSI).

Revision ID: 0012_civic_severity_intelligence
Revises: 0011_community_voice_groups
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0012_civic_severity_intelligence"
down_revision: Union[str, Sequence[str], None] = "0011_community_voice_groups"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0012: {violations}")


def upgrade() -> None:
    op.create_table(
        "priority_assessments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("priority_level", sa.String(length=20), nullable=False),
        sa.Column("previous_priority", sa.String(length=20), nullable=True),
        sa.Column("severity_score", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column("trigger", sa.String(length=40), nullable=False),
        sa.Column("factors", sa.JSON(), nullable=True),
        sa.Column("reasons", sa.JSON(), nullable=True),
        sa.Column("unknown_fields", sa.JSON(), nullable=True),
        sa.Column("override_reason", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(length=30), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("priority_level IN ('critical', 'high', 'medium', 'low')", name="priority_level"),
        sa.CheckConstraint("source IN ('auto_engine', 'admin_override')", name="source"),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_priority_assessments_id", "priority_assessments", ["id"], unique=False)
    op.create_index("ix_priority_assessments_complaint_id", "priority_assessments", ["complaint_id"], unique=False)
    op.create_index("ix_priority_assessments_priority_level", "priority_assessments", ["priority_level"], unique=False)
    op.create_index("ix_priority_assessments_source", "priority_assessments", ["source"], unique=False)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    op.drop_index("ix_priority_assessments_source", table_name="priority_assessments")
    op.drop_index("ix_priority_assessments_priority_level", table_name="priority_assessments")
    op.drop_index("ix_priority_assessments_complaint_id", table_name="priority_assessments")
    op.drop_index("ix_priority_assessments_id", table_name="priority_assessments")
    op.drop_table("priority_assessments")
    _check_sqlite_fk_integrity()
