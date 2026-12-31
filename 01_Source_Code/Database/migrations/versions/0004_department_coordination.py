"""Add normalized multi-department coordination tables (tasks, dependencies, history).

Revision ID: 0004_department_coordination
Revises: 0003_policy_versions_and_snapshots
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_department_coordination"
down_revision: Union[str, Sequence[str], None] = "0003_policy_versions_and_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed during migration 0004: {violations}")


def upgrade() -> None:
    op.create_table(
        "department_tasks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("department", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("assigned_officer_id", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("sla_due", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=30), nullable=False),
        sa.CheckConstraint("role IN ('lead', 'supporting')", name="role"),
        sa.CheckConstraint(
            "status IN ('pending', 'assigned', 'in_progress', 'blocked', 'completed', 'cancelled')",
            name="status",
        ),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["assigned_officer_id"], ["users.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("complaint_id", "department", name="uq_department_tasks_complaint_department"),
    )
    op.create_index("ix_department_tasks_id", "department_tasks", ["id"], unique=False)
    op.create_index("ix_department_tasks_complaint_id", "department_tasks", ["complaint_id"], unique=False)
    op.create_index("ix_department_tasks_department", "department_tasks", ["department"], unique=False)
    op.create_index("ix_department_tasks_status", "department_tasks", ["status"], unique=False)
    op.create_index("ix_department_tasks_assigned_officer_id", "department_tasks", ["assigned_officer_id"], unique=False)

    op.create_table(
        "department_task_dependencies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("depends_on_task_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=30), nullable=False),
        sa.CheckConstraint("task_id != depends_on_task_id", name="not_self"),
        sa.ForeignKeyConstraint(["task_id"], ["department_tasks.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["depends_on_task_id"], ["department_tasks.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", "depends_on_task_id", name="uq_dept_task_deps_pair"),
    )
    op.create_index("ix_department_task_dependencies_id", "department_task_dependencies", ["id"], unique=False)
    op.create_index("ix_department_task_dependencies_task_id", "department_task_dependencies", ["task_id"], unique=False)
    op.create_index("ix_department_task_dependencies_depends_on_task_id", "department_task_dependencies", ["depends_on_task_id"], unique=False)

    op.create_table(
        "department_task_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("complaint_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("previous_status", sa.String(length=30), nullable=True),
        sa.Column("new_status", sa.String(length=30), nullable=True),
        sa.Column("previous_officer_id", sa.Integer(), nullable=True),
        sa.Column("new_officer_id", sa.Integer(), nullable=True),
        sa.Column("actor", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["task_id"], ["department_tasks.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["complaint_id"], ["complaints.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["previous_officer_id"], ["users.id"], ondelete="NO ACTION"),
        sa.ForeignKeyConstraint(["new_officer_id"], ["users.id"], ondelete="NO ACTION"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_department_task_history_id", "department_task_history", ["id"], unique=False)
    op.create_index("ix_department_task_history_task_id", "department_task_history", ["task_id"], unique=False)
    op.create_index("ix_department_task_history_complaint_id", "department_task_history", ["complaint_id"], unique=False)
    op.create_index("ix_department_task_history_action", "department_task_history", ["action"], unique=False)
    _check_sqlite_fk_integrity()


def downgrade() -> None:
    op.drop_index("ix_department_task_history_action", table_name="department_task_history")
    op.drop_index("ix_department_task_history_complaint_id", table_name="department_task_history")
    op.drop_index("ix_department_task_history_task_id", table_name="department_task_history")
    op.drop_index("ix_department_task_history_id", table_name="department_task_history")
    op.drop_table("department_task_history")

    op.drop_index("ix_department_task_dependencies_depends_on_task_id", table_name="department_task_dependencies")
    op.drop_index("ix_department_task_dependencies_task_id", table_name="department_task_dependencies")
    op.drop_index("ix_department_task_dependencies_id", table_name="department_task_dependencies")
    op.drop_table("department_task_dependencies")

    op.drop_index("ix_department_tasks_assigned_officer_id", table_name="department_tasks")
    op.drop_index("ix_department_tasks_status", table_name="department_tasks")
    op.drop_index("ix_department_tasks_department", table_name="department_tasks")
    op.drop_index("ix_department_tasks_complaint_id", table_name="department_tasks")
    op.drop_index("ix_department_tasks_id", table_name="department_tasks")
    op.drop_table("department_tasks")
    _check_sqlite_fk_integrity()
