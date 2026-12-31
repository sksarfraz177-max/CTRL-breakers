"""Add followup_actions table for Phase 3C Proactive AI Follow-up Agent.

Revision ID: 0005_followup_actions
Revises: 0004_department_coordination
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_followup_actions"
down_revision: Union[str, Sequence[str], None] = "0004_department_coordination"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0005: {violations}")


def upgrade() -> None:
    op.create_table(
        "followup_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("dedup_key", sa.String(length=160), nullable=False),
        sa.Column("trigger_type", sa.String(length=40), nullable=False),
        sa.Column("audience", sa.String(length=20), nullable=False),
        sa.Column("language", sa.String(length=5), nullable=False),
        sa.Column("message_text", sa.Text(), nullable=False),
        sa.Column("reason_key", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("delivery_status", sa.String(length=30), nullable=False),
        sa.Column("delivery_channel", sa.String(length=30), nullable=True),
        sa.Column("officer_response", sa.Text(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=30), nullable=False),
        sa.Column("reviewed_by", sa.String(length=30), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("audience IN ('citizen', 'officer', 'department')", name="audience"),
        sa.CheckConstraint("language IN ('en', 'hi', 'mr')", name="language"),
        sa.CheckConstraint(
            "status IN ('draft', 'in_review', 'approved', 'dismissed', 'recorded_internal')",
            name="status",
        ),
        sa.CheckConstraint(
            "delivery_status IN ('not_sent', 'pending_channel', 'sent_confirmed', 'delivered_confirmed')",
            name="delivery_status",
        ),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["task_id"], ["department_tasks.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedup_key"),
    )
    op.create_index("ix_followup_actions_id", "followup_actions", ["id"], unique=False)
    op.create_index("ix_followup_actions_complaint_id", "followup_actions", ["complaint_id"], unique=False)
    op.create_index("ix_followup_actions_task_id", "followup_actions", ["task_id"], unique=False)
    op.create_index("ix_followup_actions_dedup_key", "followup_actions", ["dedup_key"], unique=True)
    op.create_index("ix_followup_actions_trigger_type", "followup_actions", ["trigger_type"], unique=False)
    op.create_index("ix_followup_actions_status", "followup_actions", ["status"], unique=False)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    op.drop_index("ix_followup_actions_status", table_name="followup_actions")
    op.drop_index("ix_followup_actions_trigger_type", table_name="followup_actions")
    op.drop_index("ix_followup_actions_dedup_key", table_name="followup_actions")
    op.drop_index("ix_followup_actions_task_id", table_name="followup_actions")
    op.drop_index("ix_followup_actions_complaint_id", table_name="followup_actions")
    op.drop_index("ix_followup_actions_id", table_name="followup_actions")
    op.drop_table("followup_actions")
    _check_sqlite_fk_integrity()
