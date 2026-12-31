"""Add preventive_actions table for Phase 4 audited root-cause preventive decisions.

Revision ID: 0008_preventive_actions
Revises: 0007_wave2_offline_idempotency
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008_preventive_actions"
down_revision: Union[str, Sequence[str], None] = "0007_wave2_offline_idempotency"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0008: {violations}")


def upgrade() -> None:
    op.create_table(
        "preventive_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("pattern_key", sa.String(length=240), nullable=False),
        sa.Column("locality_label", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("subcategory", sa.String(length=100), nullable=False),
        sa.Column("possible_cause_key", sa.String(length=100), nullable=False),
        sa.Column("preventive_action_key", sa.String(length=100), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=True),
        sa.Column("report_count_at_decision", sa.Integer(), nullable=False),
        sa.Column("uncertainty_note", sa.String(length=200), nullable=False),
        sa.Column("decided_by", sa.String(length=30), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("decision IN ('approved', 'dismissed')", name="decision"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_preventive_actions_id", "preventive_actions", ["id"], unique=False)
    op.create_index("ix_preventive_actions_pattern_key", "preventive_actions", ["pattern_key"], unique=False)
    op.create_index("ix_preventive_actions_category", "preventive_actions", ["category"], unique=False)
    op.create_index("ix_preventive_actions_decision", "preventive_actions", ["decision"], unique=False)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    op.drop_index("ix_preventive_actions_decision", table_name="preventive_actions")
    op.drop_index("ix_preventive_actions_category", table_name="preventive_actions")
    op.drop_index("ix_preventive_actions_pattern_key", table_name="preventive_actions")
    op.drop_index("ix_preventive_actions_id", table_name="preventive_actions")
    op.drop_table("preventive_actions")
    _check_sqlite_fk_integrity()
