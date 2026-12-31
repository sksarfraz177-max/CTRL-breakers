"""Add Wave 1 extension schema: SLA cycles, escalation events, evidence dHash and EXIF metadata.

Revision ID: 0006_wave1_extensions
Revises: 0005_followup_actions
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_wave1_extensions"
down_revision: Union[str, Sequence[str], None] = "0005_followup_actions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0006: {violations}")


def upgrade() -> None:
    with op.batch_alter_table("complaints") as batch_op:
        batch_op.add_column(sa.Column("active_cycle_number", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("cycle_sla_due", sa.DateTime(), nullable=True))

    with op.batch_alter_table("evidence") as batch_op:
        batch_op.add_column(sa.Column("dhash", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("exif_meta", sa.JSON(), nullable=True))
        batch_op.create_index("ix_evidence_dhash", ["dhash"], unique=False)

    op.create_table(
        "sla_cycles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("cycle_number", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.DateTime(), nullable=False),
        sa.Column("sla_due", sa.DateTime(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column("reopen_reason", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.CheckConstraint("source IN ('initial', 'reopen')", name="source"),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("complaint_id", "cycle_number", name="uq_sla_cycles_complaint_cycle"),
    )
    op.create_index("ix_sla_cycles_id", "sla_cycles", ["id"], unique=False)
    op.create_index("ix_sla_cycles_complaint_id", "sla_cycles", ["complaint_id"], unique=False)

    op.create_table(
        "escalation_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("cycle_number", sa.Integer(), nullable=False),
        sa.Column("dedup_key", sa.String(length=160), nullable=False),
        sa.Column("trigger_type", sa.String(length=40), nullable=False),
        sa.Column("tier_index", sa.Integer(), nullable=True),
        sa.Column("after_pct", sa.Integer(), nullable=True),
        sa.Column("target_role", sa.String(length=30), nullable=False),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("policy_version_id", sa.Integer(), nullable=True),
        sa.Column("previous_owner_id", sa.Integer(), nullable=True),
        sa.Column("deadline_at", sa.DateTime(), nullable=True),
        sa.Column("case_age_hours", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("missing_role", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.String(length=30), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("acknowledged_by", sa.String(length=30), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "trigger_type IN ('sla_tier', 'repeat_reopen', 'senior_deadline_missed')",
            name="trigger_type",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'acknowledged', 'intervention_required')",
            name="status",
        ),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["policy_version_id"], ["policy_versions.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["previous_owner_id"], ["users.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedup_key"),
    )
    op.create_index("ix_escalation_events_id", "escalation_events", ["id"], unique=False)
    op.create_index("ix_escalation_events_complaint_id", "escalation_events", ["complaint_id"], unique=False)
    op.create_index("ix_escalation_events_dedup_key", "escalation_events", ["dedup_key"], unique=True)
    op.create_index("ix_escalation_events_trigger_type", "escalation_events", ["trigger_type"], unique=False)
    op.create_index("ix_escalation_events_status", "escalation_events", ["status"], unique=False)

    # Backfill active_cycle_number safely for pre-existing rows (leaves sla_due untouched).
    op.execute(sa.text("UPDATE complaints SET active_cycle_number = 1 WHERE active_cycle_number IS NULL"))
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    op.drop_index("ix_escalation_events_status", table_name="escalation_events")
    op.drop_index("ix_escalation_events_trigger_type", table_name="escalation_events")
    op.drop_index("ix_escalation_events_dedup_key", table_name="escalation_events")
    op.drop_index("ix_escalation_events_complaint_id", table_name="escalation_events")
    op.drop_index("ix_escalation_events_id", table_name="escalation_events")
    op.drop_table("escalation_events")

    op.drop_index("ix_sla_cycles_complaint_id", table_name="sla_cycles")
    op.drop_index("ix_sla_cycles_id", table_name="sla_cycles")
    op.drop_table("sla_cycles")

    with op.batch_alter_table("evidence") as batch_op:
        batch_op.drop_index("ix_evidence_dhash")
        batch_op.drop_column("exif_meta")
        batch_op.drop_column("dhash")

    with op.batch_alter_table("complaints") as batch_op:
        batch_op.drop_column("cycle_sla_due")
        batch_op.drop_column("active_cycle_number")

    _check_sqlite_fk_integrity()
