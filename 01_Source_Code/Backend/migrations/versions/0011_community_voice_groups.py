"""Add grievance_groups and grievance_group_members tables for Community Voice Intelligence.

Revision ID: 0011_community_voice_groups
Revises: 0010_complaint_gps_metadata
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0011_community_voice_groups"
down_revision: Union[str, Sequence[str], None] = "0010_complaint_gps_metadata"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0011: {violations}")


def upgrade() -> None:
    op.create_table(
        "grievance_groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("group_code", sa.String(length=30), nullable=False),
        sa.Column("primary_complaint_id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("subcategory", sa.String(length=100), nullable=True),
        sa.Column("department", sa.String(length=100), nullable=True),
        sa.Column("area_label", sa.String(length=160), nullable=True),
        sa.Column("landmark_label", sa.String(length=160), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("confidence_level", sa.String(length=20), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("explanation", sa.JSON(), nullable=True),
        sa.Column("first_reported_at", sa.DateTime(), nullable=True),
        sa.Column("latest_reported_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=30), nullable=False),
        sa.Column("reviewed_by", sa.String(length=30), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('pending_review', 'confirmed', 'rejected')", name="status"),
        sa.CheckConstraint("confidence_level IN ('high', 'medium', 'low')", name="confidence_level"),
        sa.ForeignKeyConstraint(["primary_complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_code", name="uq_grievance_groups_group_code"),
    )
    op.create_index("ix_grievance_groups_id", "grievance_groups", ["id"], unique=False)
    op.create_index("ix_grievance_groups_group_code", "grievance_groups", ["group_code"], unique=True)
    op.create_index("ix_grievance_groups_primary_complaint_id", "grievance_groups", ["primary_complaint_id"], unique=False)
    op.create_index("ix_grievance_groups_category", "grievance_groups", ["category"], unique=False)
    op.create_index("ix_grievance_groups_department", "grievance_groups", ["department"], unique=False)
    op.create_index("ix_grievance_groups_status", "grievance_groups", ["status"], unique=False)

    op.create_table(
        "grievance_group_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("match_status", sa.String(length=20), nullable=False),
        sa.Column("match_score", sa.Float(), nullable=False),
        sa.Column("confidence_level", sa.String(length=20), nullable=False),
        sa.Column("match_reasons", sa.JSON(), nullable=True),
        sa.Column("distance_m", sa.Float(), nullable=True),
        sa.Column("hours_apart", sa.Float(), nullable=True),
        sa.Column("reviewed_by", sa.String(length=30), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("match_status IN ('primary', 'suggested', 'confirmed', 'rejected')", name="match_status"),
        sa.ForeignKeyConstraint(["group_id"], ["grievance_groups.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_id", "complaint_id", name="uq_grievance_group_member_pair"),
    )
    op.create_index("ix_grievance_group_members_id", "grievance_group_members", ["id"], unique=False)
    op.create_index("ix_grievance_group_members_group_id", "grievance_group_members", ["group_id"], unique=False)
    op.create_index("ix_grievance_group_members_complaint_id", "grievance_group_members", ["complaint_id"], unique=False)
    op.create_index("ix_grievance_group_members_match_status", "grievance_group_members", ["match_status"], unique=False)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    op.drop_index("ix_grievance_group_members_match_status", table_name="grievance_group_members")
    op.drop_index("ix_grievance_group_members_complaint_id", table_name="grievance_group_members")
    op.drop_index("ix_grievance_group_members_group_id", table_name="grievance_group_members")
    op.drop_index("ix_grievance_group_members_id", table_name="grievance_group_members")
    op.drop_table("grievance_group_members")

    op.drop_index("ix_grievance_groups_status", table_name="grievance_groups")
    op.drop_index("ix_grievance_groups_department", table_name="grievance_groups")
    op.drop_index("ix_grievance_groups_category", table_name="grievance_groups")
    op.drop_index("ix_grievance_groups_primary_complaint_id", table_name="grievance_groups")
    op.drop_index("ix_grievance_groups_group_code", table_name="grievance_groups")
    op.drop_index("ix_grievance_groups_id", table_name="grievance_groups")
    op.drop_table("grievance_groups")
    _check_sqlite_fk_integrity()
