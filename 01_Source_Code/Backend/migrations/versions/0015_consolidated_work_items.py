"""Add consolidated work item tables for Community Voice coordinated resolution workflow.

Revision ID: 0015_consolidated_work_items
Revises: 0014_citizen_login_credentials
Create Date: 2026-12-31
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0015_consolidated_work_items"
down_revision: Union[str, Sequence[str], None] = "0014_citizen_login_credentials"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0015: {violations}")


def upgrade() -> None:
    op.create_table(
        "consolidated_work_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_item_code", sa.String(length=30), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("subcategory", sa.String(length=100), nullable=True),
        sa.Column("department", sa.String(length=100), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("location_label", sa.String(length=200), nullable=True),
        sa.Column("priority_level", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("assigned_officer_id", sa.Integer(), nullable=True),
        sa.Column("verifier_id", sa.Integer(), nullable=True),
        sa.Column("quality", sa.Integer(), nullable=True),
        sa.Column("resolution_summary", sa.Text(), nullable=True),
        sa.Column("last_verifier_note", sa.Text(), nullable=True),
        sa.Column("last_admin_note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=30), nullable=False),
        sa.Column("assigned_at", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "status IN ('Pending Assignment', 'Assigned', 'In Progress', "
            "'Resolution Submitted', 'Resolution Under Verification', "
            "'Pending Admin Approval', 'Resolved', 'Cancelled')",
            name="status",
        ),
        sa.CheckConstraint("priority_level IN ('critical', 'high', 'medium', 'low')", name="priority_level"),
        sa.ForeignKeyConstraint(["group_id"], ["grievance_groups.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["assigned_officer_id"], ["users.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["verifier_id"], ["users.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("work_item_code", name="uq_cwi_work_item_code"),
        sa.UniqueConstraint("group_id", name="uq_cwi_group_id"),
    )
    op.create_index("ix_consolidated_work_items_id", "consolidated_work_items", ["id"], unique=False)
    op.create_index("ix_consolidated_work_items_work_item_code", "consolidated_work_items", ["work_item_code"], unique=True)
    op.create_index("ix_consolidated_work_items_group_id", "consolidated_work_items", ["group_id"], unique=True)
    op.create_index("ix_consolidated_work_items_category", "consolidated_work_items", ["category"], unique=False)
    op.create_index("ix_consolidated_work_items_department", "consolidated_work_items", ["department"], unique=False)
    op.create_index("ix_consolidated_work_items_status", "consolidated_work_items", ["status"], unique=False)
    op.create_index("ix_consolidated_work_items_assigned_officer_id", "consolidated_work_items", ["assigned_officer_id"], unique=False)

    op.create_table(
        "consolidated_work_item_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_item_id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("exclusion_reason", sa.Text(), nullable=True),
        sa.Column("excluded_by", sa.String(length=30), nullable=True),
        sa.Column("excluded_at", sa.DateTime(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('active', 'excluded', 'resolved_with_group')", name="status"),
        sa.ForeignKeyConstraint(["work_item_id"], ["consolidated_work_items.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("work_item_id", "complaint_id", name="uq_cwi_member_pair"),
    )
    op.create_index("ix_consolidated_work_item_members_id", "consolidated_work_item_members", ["id"], unique=False)
    op.create_index("ix_consolidated_work_item_members_work_item_id", "consolidated_work_item_members", ["work_item_id"], unique=False)
    op.create_index("ix_consolidated_work_item_members_complaint_id", "consolidated_work_item_members", ["complaint_id"], unique=False)
    op.create_index("ix_consolidated_work_item_members_status", "consolidated_work_item_members", ["status"], unique=False)

    op.create_table(
        "consolidated_work_item_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_item_id", sa.Integer(), nullable=False),
        sa.Column("previous_status", sa.String(length=40), nullable=True),
        sa.Column("new_status", sa.String(length=40), nullable=True),
        sa.Column("actor", sa.String(length=30), nullable=False),
        sa.Column("actor_role", sa.String(length=20), nullable=False),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["work_item_id"], ["consolidated_work_items.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_consolidated_work_item_history_id", "consolidated_work_item_history", ["id"], unique=False)
    op.create_index("ix_consolidated_work_item_history_work_item_id", "consolidated_work_item_history", ["work_item_id"], unique=False)
    op.create_index("ix_consolidated_work_item_history_action", "consolidated_work_item_history", ["action"], unique=False)

    op.create_table(
        "consolidated_work_item_reports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_item_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("result", sa.String(length=60), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("kind IN ('progress', 'resolution', 'review', 'decision')", name="kind"),
        sa.ForeignKeyConstraint(["work_item_id"], ["consolidated_work_items.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_consolidated_work_item_reports_id", "consolidated_work_item_reports", ["id"], unique=False)
    op.create_index("ix_consolidated_work_item_reports_work_item_id", "consolidated_work_item_reports", ["work_item_id"], unique=False)

    op.create_table(
        "consolidated_work_item_evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_item_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("path", sa.String(length=300), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("dhash", sa.String(length=16), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("accuracy", sa.Float(), nullable=True),
        sa.Column("location_text", sa.String(length=300), nullable=True),
        sa.Column("captured_at", sa.DateTime(), nullable=True),
        sa.Column("received_at", sa.DateTime(), nullable=True),
        sa.Column("flags", sa.JSON(), nullable=True),
        sa.Column("exif_meta", sa.JSON(), nullable=True),
        sa.CheckConstraint("kind IN ('before', 'after', 'inspection')", name="kind"),
        sa.ForeignKeyConstraint(["work_item_id"], ["consolidated_work_items.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sha256", name="uq_cwi_evidence_sha256"),
    )
    op.create_index("ix_consolidated_work_item_evidence_id", "consolidated_work_item_evidence", ["id"], unique=False)
    op.create_index("ix_consolidated_work_item_evidence_work_item_id", "consolidated_work_item_evidence", ["work_item_id"], unique=False)
    op.create_index("ix_consolidated_work_item_evidence_sha256", "consolidated_work_item_evidence", ["sha256"], unique=True)
    op.create_index("ix_consolidated_work_item_evidence_dhash", "consolidated_work_item_evidence", ["dhash"], unique=False)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    op.drop_index("ix_consolidated_work_item_evidence_dhash", table_name="consolidated_work_item_evidence")
    op.drop_index("ix_consolidated_work_item_evidence_sha256", table_name="consolidated_work_item_evidence")
    op.drop_index("ix_consolidated_work_item_evidence_work_item_id", table_name="consolidated_work_item_evidence")
    op.drop_index("ix_consolidated_work_item_evidence_id", table_name="consolidated_work_item_evidence")
    op.drop_table("consolidated_work_item_evidence")

    op.drop_index("ix_consolidated_work_item_reports_work_item_id", table_name="consolidated_work_item_reports")
    op.drop_index("ix_consolidated_work_item_reports_id", table_name="consolidated_work_item_reports")
    op.drop_table("consolidated_work_item_reports")

    op.drop_index("ix_consolidated_work_item_history_action", table_name="consolidated_work_item_history")
    op.drop_index("ix_consolidated_work_item_history_work_item_id", table_name="consolidated_work_item_history")
    op.drop_index("ix_consolidated_work_item_history_id", table_name="consolidated_work_item_history")
    op.drop_table("consolidated_work_item_history")

    op.drop_index("ix_consolidated_work_item_members_status", table_name="consolidated_work_item_members")
    op.drop_index("ix_consolidated_work_item_members_complaint_id", table_name="consolidated_work_item_members")
    op.drop_index("ix_consolidated_work_item_members_work_item_id", table_name="consolidated_work_item_members")
    op.drop_index("ix_consolidated_work_item_members_id", table_name="consolidated_work_item_members")
    op.drop_table("consolidated_work_item_members")

    op.drop_index("ix_consolidated_work_items_assigned_officer_id", table_name="consolidated_work_items")
    op.drop_index("ix_consolidated_work_items_status", table_name="consolidated_work_items")
    op.drop_index("ix_consolidated_work_items_department", table_name="consolidated_work_items")
    op.drop_index("ix_consolidated_work_items_category", table_name="consolidated_work_items")
    op.drop_index("ix_consolidated_work_items_group_id", table_name="consolidated_work_items")
    op.drop_index("ix_consolidated_work_items_work_item_code", table_name="consolidated_work_items")
    op.drop_index("ix_consolidated_work_items_id", table_name="consolidated_work_items")
    op.drop_table("consolidated_work_items")
    _check_sqlite_fk_integrity()
