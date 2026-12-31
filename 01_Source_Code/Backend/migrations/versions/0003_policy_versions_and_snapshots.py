"""Add policy_versions table and nullable policy reference/snapshot columns on complaints.

Revision ID: 0003_policy_versions_and_snapshots
Revises: 0002_complaint_self_fks_and_indexes
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_policy_versions_and_snapshots"
down_revision: Union[str, Sequence[str], None] = "0002_complaint_self_fks_and_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FK_COMPLAINT_POLICY = "fk_complaints_policy_version_id_policy_versions"
IX_COMPLAINT_POLICY = "ix_complaints_policy_version_id"


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0003: {violations}")


def upgrade() -> None:
    op.create_table(
        "policy_versions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("policy_document", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("effective_from", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=30), nullable=False),
        sa.Column("reviewed_by", sa.String(length=30), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("rollback_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft', 'in_review', 'published', 'superseded', 'archived')",
            name="status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_number"),
    )
    op.create_index("ix_policy_versions_id", "policy_versions", ["id"], unique=False)
    op.create_index("ix_policy_versions_version_number", "policy_versions", ["version_number"], unique=True)
    op.create_index("ix_policy_versions_status", "policy_versions", ["status"], unique=False)

    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("complaints", recreate="always") as batch_op:
            batch_op.add_column(sa.Column("policy_version_id", sa.Integer(), nullable=True))
            batch_op.add_column(sa.Column("policy_snapshot", sa.JSON(), nullable=True))
            batch_op.create_foreign_key(
                FK_COMPLAINT_POLICY,
                "policy_versions",
                ["policy_version_id"],
                ["id"],
                ondelete="NO ACTION",
            )
            batch_op.create_index(IX_COMPLAINT_POLICY, ["policy_version_id"], unique=False)
        _check_sqlite_fk_integrity()
    else:
        op.add_column("complaints", sa.Column("policy_version_id", sa.Integer(), nullable=True))
        op.add_column("complaints", sa.Column("policy_snapshot", sa.JSON(), nullable=True))
        op.create_foreign_key(
            FK_COMPLAINT_POLICY,
            "complaints",
            "policy_versions",
            ["policy_version_id"],
            ["id"],
            ondelete="NO ACTION",
        )
        op.create_index(IX_COMPLAINT_POLICY, "complaints", ["policy_version_id"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("complaints", recreate="always") as batch_op:
            batch_op.drop_index(IX_COMPLAINT_POLICY)
            batch_op.drop_constraint(FK_COMPLAINT_POLICY, type_="foreignkey")
            batch_op.drop_column("policy_snapshot")
            batch_op.drop_column("policy_version_id")
        _check_sqlite_fk_integrity()
    else:
        op.drop_index(IX_COMPLAINT_POLICY, table_name="complaints")
        op.drop_constraint(FK_COMPLAINT_POLICY, "complaints", type_="foreignkey")
        op.drop_column("complaints", "policy_snapshot")
        op.drop_column("complaints", "policy_version_id")

    op.drop_index("ix_policy_versions_status", table_name="policy_versions")
    op.drop_index("ix_policy_versions_version_number", table_name="policy_versions")
    op.drop_index("ix_policy_versions_id", table_name="policy_versions")
    op.drop_table("policy_versions")
