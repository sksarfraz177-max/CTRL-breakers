"""Baseline migration matching existing 16-table HackFusion 4.0 schema.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_baseline"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(length=30), nullable=True),
        sa.Column("action", sa.String(length=60), nullable=True),
        sa.Column("target", sa.String(length=60), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_log_action", "audit_log", ["action"], unique=False)

    op.create_table(
        "civic_patterns",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("location_key", sa.String(length=200), nullable=False),
        sa.Column("area_label", sa.String(length=160), nullable=True),
        sa.Column("ward", sa.String(length=40), nullable=True),
        sa.Column("street", sa.String(length=160), nullable=True),
        sa.Column("landmark", sa.String(length=160), nullable=True),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("subcategory", sa.String(length=100), nullable=False),
        sa.Column("department", sa.String(length=100), nullable=True),
        sa.Column("complaint_count", sa.Integer(), nullable=False),
        sa.Column("open_count", sa.Integer(), nullable=False),
        sa.Column("resolved_count", sa.Integer(), nullable=False),
        sa.Column("recurred_after_resolution_count", sa.Integer(), nullable=False),
        sa.Column("reopen_count", sa.Integer(), nullable=False),
        sa.Column("sla_breach_count", sa.Integer(), nullable=False),
        sa.Column("avg_quality", sa.Float(), nullable=True),
        sa.Column("avg_feedback", sa.Float(), nullable=True),
        sa.Column("risk_level", sa.String(length=20), nullable=False),
        sa.Column("risk_score", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("estimate_type", sa.String(length=40), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("last_resolved_at", sa.DateTime(), nullable=True),
        sa.Column("recommended_action_key", sa.String(length=80), nullable=True),
        sa.Column("evidence_refs", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("location_key", "category", "subcategory", name="uq_civic_pattern_loc_cat_sub"),
    )
    op.create_index("ix_civic_patterns_category", "civic_patterns", ["category"], unique=False)
    op.create_index("ix_civic_patterns_department", "civic_patterns", ["department"], unique=False)
    op.create_index("ix_civic_patterns_id", "civic_patterns", ["id"], unique=False)
    op.create_index("ix_civic_patterns_location_key", "civic_patterns", ["location_key"], unique=False)
    op.create_index("ix_civic_patterns_risk_level", "civic_patterns", ["risk_level"], unique=False)
    op.create_index("ix_civic_patterns_subcategory", "civic_patterns", ["subcategory"], unique=False)

    op.create_table(
        "evidence_claims",
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("sha256"),
    )

    op.create_table(
        "otp_codes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("phone", sa.String(length=15), nullable=True),
        sa.Column("code_hash", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=True),
        sa.Column("used", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_otp_codes_phone", "otp_codes", ["phone"], unique=False)

    op.create_table(
        "otp_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("jti_hash", sa.String(length=64), nullable=False),
        sa.Column("phone", sa.String(length=15), nullable=False),
        sa.Column("purpose", sa.String(length=20), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("consumed", sa.Boolean(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_otp_tokens_jti_hash", "otp_tokens", ["jti_hash"], unique=True)
    op.create_index("ix_otp_tokens_phone", "otp_tokens", ["phone"], unique=False)

    op.create_table(
        "settings",
        sa.Column("key", sa.String(length=40), nullable=False),
        sa.Column("value", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("key"),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("login_id", sa.String(length=30), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("department", sa.String(length=100), nullable=True),
        sa.Column("password_hash", sa.String(length=200), nullable=False),
        sa.Column("language", sa.String(length=5), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.Column("reset_requested", sa.Boolean(), nullable=True),
        sa.Column("token_version", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("login_id"),
    )

    op.create_table(
        "complaints",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=20), nullable=True),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column("subcategory", sa.String(length=100), nullable=True),
        sa.Column("department", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("phone", sa.String(length=15), nullable=True),
        sa.Column("tracking_code", sa.String(length=64), nullable=True),
        sa.Column("area", sa.String(length=120), nullable=True),
        sa.Column("street", sa.String(length=160), nullable=True),
        sa.Column("landmark", sa.String(length=160), nullable=True),
        sa.Column("ward", sa.String(length=40), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("urgency", sa.String(length=20), nullable=True),
        sa.Column("sensitive", sa.Boolean(), nullable=True),
        sa.Column("human_reviewed", sa.Boolean(), nullable=True),
        sa.Column("duplicate_of", sa.Integer(), nullable=True),
        sa.Column("recurrence_of", sa.Integer(), nullable=True),
        sa.Column("relation_type", sa.String(length=30), nullable=True),
        sa.Column("verification_result", sa.String(length=60), nullable=True),
        sa.Column("officer_id", sa.Integer(), nullable=True),
        sa.Column("sla_due", sa.DateTime(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("quality", sa.Integer(), nullable=True),
        sa.Column("reopen_count", sa.Integer(), nullable=True),
        sa.Column("visible", sa.Boolean(), nullable=True),
        sa.Column("public_note", sa.Text(), nullable=True),
        sa.Column("public_photos", sa.Boolean(), nullable=True),
        sa.Column("ai_trace", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["officer_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_complaints_category", "complaints", ["category"], unique=False)
    op.create_index("ix_complaints_department", "complaints", ["department"], unique=False)
    op.create_index("ix_complaints_id", "complaints", ["id"], unique=False)
    op.create_index("ix_complaints_officer_id", "complaints", ["officer_id"], unique=False)
    op.create_index("ix_complaints_phone", "complaints", ["phone"], unique=False)
    op.create_index("ix_complaints_status", "complaints", ["status"], unique=False)
    op.create_index("ix_complaints_visible", "complaints", ["visible"], unique=False)

    op.create_table(
        "complaint_links",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("related_complaint_id", sa.Integer(), nullable=False),
        sa.Column("link_type", sa.String(length=30), nullable=False),
        sa.Column("match_score", sa.Float(), nullable=False),
        sa.Column("match_reasons", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"]),
        sa.ForeignKeyConstraint(["related_complaint_id"], ["complaints.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("complaint_id", "related_complaint_id", "link_type", name="uq_complaint_link_triple"),
    )
    op.create_index("ix_complaint_links_complaint_id", "complaint_links", ["complaint_id"], unique=False)
    op.create_index("ix_complaint_links_id", "complaint_links", ["id"], unique=False)
    op.create_index("ix_complaint_links_link_type", "complaint_links", ["link_type"], unique=False)
    op.create_index("ix_complaint_links_related_complaint_id", "complaint_links", ["related_complaint_id"], unique=False)

    op.create_table(
        "evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=20), nullable=True),
        sa.Column("path", sa.String(length=300), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("accuracy", sa.Float(), nullable=True),
        sa.Column("location_text", sa.String(length=300), nullable=True),
        sa.Column("captured_at", sa.DateTime(), nullable=True),
        sa.Column("received_at", sa.DateTime(), nullable=True),
        sa.Column("flags", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_evidence_complaint_id", "evidence", ["complaint_id"], unique=False)
    op.create_index("ix_evidence_sha256", "evidence", ["sha256"], unique=False)

    op.create_table(
        "feedback",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=True),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("complaint_id"),
    )

    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("key", sa.String(length=40), nullable=True),
        sa.Column("ref", sa.String(length=40), nullable=True),
        sa.Column("read", sa.Boolean(), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"], unique=False)

    op.create_table(
        "reports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=20), nullable=True),
        sa.Column("result", sa.String(length=60), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_reports_complaint_id", "reports", ["complaint_id"], unique=False)

    op.create_table(
        "rewards",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("month", sa.String(length=7), nullable=True),
        sa.Column("officer_id", sa.Integer(), nullable=True),
        sa.Column("amount", sa.Integer(), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["officer_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("month"),
    )

    op.create_table(
        "status_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=True),
        sa.Column("previous", sa.String(length=50), nullable=True),
        sa.Column("new", sa.String(length=50), nullable=True),
        sa.Column("actor", sa.String(length=30), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_status_history_complaint_id", "status_history", ["complaint_id"], unique=False)

    op.create_table(
        "truth_assessments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("cycle_number", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=30), nullable=False),
        sa.Column("assessment_status", sa.String(length=40), nullable=False),
        sa.Column("basis_level", sa.String(length=20), nullable=False),
        sa.Column("contradiction_codes", sa.JSON(), nullable=True),
        sa.Column("recommended_action_key", sa.String(length=80), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_truth_assessments_assessment_status", "truth_assessments", ["assessment_status"], unique=False)
    op.create_index("ix_truth_assessments_complaint_id", "truth_assessments", ["complaint_id"], unique=False)
    op.create_index("ix_truth_assessments_id", "truth_assessments", ["id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_truth_assessments_id", table_name="truth_assessments")
    op.drop_index("ix_truth_assessments_complaint_id", table_name="truth_assessments")
    op.drop_index("ix_truth_assessments_assessment_status", table_name="truth_assessments")
    op.drop_table("truth_assessments")

    op.drop_index("ix_status_history_complaint_id", table_name="status_history")
    op.drop_table("status_history")

    op.drop_table("rewards")

    op.drop_index("ix_reports_complaint_id", table_name="reports")
    op.drop_table("reports")

    op.drop_index("ix_notifications_user_id", table_name="notifications")
    op.drop_table("notifications")

    op.drop_table("feedback")

    op.drop_index("ix_evidence_sha256", table_name="evidence")
    op.drop_index("ix_evidence_complaint_id", table_name="evidence")
    op.drop_table("evidence")

    op.drop_index("ix_complaint_links_related_complaint_id", table_name="complaint_links")
    op.drop_index("ix_complaint_links_link_type", table_name="complaint_links")
    op.drop_index("ix_complaint_links_id", table_name="complaint_links")
    op.drop_index("ix_complaint_links_complaint_id", table_name="complaint_links")
    op.drop_table("complaint_links")

    op.drop_index("ix_complaints_visible", table_name="complaints")
    op.drop_index("ix_complaints_status", table_name="complaints")
    op.drop_index("ix_complaints_phone", table_name="complaints")
    op.drop_index("ix_complaints_officer_id", table_name="complaints")
    op.drop_index("ix_complaints_id", table_name="complaints")
    op.drop_index("ix_complaints_department", table_name="complaints")
    op.drop_index("ix_complaints_category", table_name="complaints")
    op.drop_table("complaints")

    op.drop_table("users")
    op.drop_table("settings")

    op.drop_index("ix_otp_tokens_phone", table_name="otp_tokens")
    op.drop_index("ix_otp_tokens_jti_hash", table_name="otp_tokens")
    op.drop_table("otp_tokens")

    op.drop_index("ix_otp_codes_phone", table_name="otp_codes")
    op.drop_table("otp_codes")

    op.drop_table("evidence_claims")

    op.drop_index("ix_civic_patterns_subcategory", table_name="civic_patterns")
    op.drop_index("ix_civic_patterns_risk_level", table_name="civic_patterns")
    op.drop_index("ix_civic_patterns_location_key", table_name="civic_patterns")
    op.drop_index("ix_civic_patterns_id", table_name="civic_patterns")
    op.drop_index("ix_civic_patterns_department", table_name="civic_patterns")
    op.drop_index("ix_civic_patterns_category", table_name="civic_patterns")
    op.drop_table("civic_patterns")

    op.drop_index("ix_audit_log_action", table_name="audit_log")
    op.drop_table("audit_log")
