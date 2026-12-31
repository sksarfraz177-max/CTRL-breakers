"""Add self-referencing FKs and indexes for complaints.duplicate_of and recurrence_of.

Revision ID: 0002_complaint_self_fks_and_indexes
Revises: 0001_baseline
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_complaint_self_fks_and_indexes"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FK_DUPLICATE = "fk_complaints_duplicate_of_complaints"
FK_RECURRENCE = "fk_complaints_recurrence_of_complaints"
IX_DUPLICATE = "ix_complaints_duplicate_of"
IX_RECURRENCE = "ix_complaints_recurrence_of"


def _assert_no_orphans() -> None:
    bind = op.get_bind()
    dup_orphans = bind.execute(sa.text(
        "SELECT id, duplicate_of FROM complaints "
        "WHERE duplicate_of IS NOT NULL AND duplicate_of NOT IN (SELECT id FROM complaints)"
    )).fetchall()
    rec_orphans = bind.execute(sa.text(
        "SELECT id, recurrence_of FROM complaints "
        "WHERE recurrence_of IS NOT NULL AND recurrence_of NOT IN (SELECT id FROM complaints)"
    )).fetchall()
    if dup_orphans or rec_orphans:
        raise RuntimeError(
            "Aborting migration 0002: orphan self-references found "
            f"(duplicate_of={dup_orphans}, recurrence_of={rec_orphans}). "
            "Clean or resolve orphan references before retrying."
        )


def _check_sqlite_fk_integrity() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    violations = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"SQLite foreign_key_check failed after migration 0002: {violations}")


def upgrade() -> None:
    _assert_no_orphans()
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("complaints", recreate="always") as batch_op:
            batch_op.create_foreign_key(
                FK_DUPLICATE,
                "complaints",
                ["duplicate_of"],
                ["id"],
                ondelete="NO ACTION",
            )
            batch_op.create_foreign_key(
                FK_RECURRENCE,
                "complaints",
                ["recurrence_of"],
                ["id"],
                ondelete="NO ACTION",
            )
            batch_op.create_index(IX_DUPLICATE, ["duplicate_of"], unique=False)
            batch_op.create_index(IX_RECURRENCE, ["recurrence_of"], unique=False)
        _check_sqlite_fk_integrity()
    else:
        op.create_foreign_key(
            FK_DUPLICATE,
            "complaints",
            "complaints",
            ["duplicate_of"],
            ["id"],
            ondelete="NO ACTION",
        )
        op.create_foreign_key(
            FK_RECURRENCE,
            "complaints",
            "complaints",
            ["recurrence_of"],
            ["id"],
            ondelete="NO ACTION",
        )
        op.create_index(IX_DUPLICATE, "complaints", ["duplicate_of"], unique=False)
        op.create_index(IX_RECURRENCE, "complaints", ["recurrence_of"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("complaints", recreate="always") as batch_op:
            batch_op.drop_index(IX_RECURRENCE)
            batch_op.drop_index(IX_DUPLICATE)
            batch_op.drop_constraint(FK_RECURRENCE, type_="foreignkey")
            batch_op.drop_constraint(FK_DUPLICATE, type_="foreignkey")
        _check_sqlite_fk_integrity()
    else:
        op.drop_index(IX_RECURRENCE, table_name="complaints")
        op.drop_index(IX_DUPLICATE, table_name="complaints")
        op.drop_constraint(FK_RECURRENCE, "complaints", type_="foreignkey")
        op.drop_constraint(FK_DUPLICATE, "complaints", type_="foreignkey")
