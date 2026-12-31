"""Phase 2A tests: PolicyVersion model, Complaint snapshot columns, and Alembic migration 0003.

All tests operate strictly on isolated temporary SQLite databases (and temp copies).
Live hackfusion.db and demo.db are never opened for writes or migrated.
"""
import shutil
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

import database
from models import Complaint, PolicyVersion, now
from tests.migration_fixtures import create_synthetic_baseline_db

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

BASE_16_TABLES = {
    "audit_log",
    "civic_patterns",
    "complaint_links",
    "complaints",
    "evidence",
    "evidence_claims",
    "feedback",
    "notifications",
    "otp_codes",
    "otp_tokens",
    "reports",
    "rewards",
    "settings",
    "status_history",
    "truth_assessments",
    "users",
}


def _alembic_cfg(db_file: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")
    return cfg


def _fk_engine(db_file: Path):
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    return eng


def _table_rows(db_file: Path, table: str) -> list[tuple]:
    con = sqlite3.connect(str(db_file))
    try:
        return con.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
    finally:
        con.close()


def _rows_for_cols(db_file: Path, table: str, cols: list[str]) -> list[tuple]:
    quoted = ", ".join(f'"{c}"' for c in cols)
    con = sqlite3.connect(str(db_file))
    try:
        return con.execute(f'SELECT {quoted} FROM "{table}" ORDER BY id').fetchall()
    finally:
        con.close()


def _complaint_rows_without_new_cols(db_file: Path, cols: list[str]) -> list[tuple]:
    quoted = ", ".join(f'"{c}"' for c in cols)
    con = sqlite3.connect(str(db_file))
    try:
        return con.execute(f"SELECT {quoted} FROM complaints ORDER BY id").fetchall()
    finally:
        con.close()


def _column_names(db_file: Path, table: str) -> list[str]:
    con = sqlite3.connect(str(db_file))
    try:
        return [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
    finally:
        con.close()


def _fk_map(db_file: Path) -> dict[str, set[tuple[str, str, str, str]]]:
    con = sqlite3.connect(str(db_file))
    try:
        tables = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name != 'alembic_version' ORDER BY name"
            )
        ]
        out: dict[str, set[tuple[str, str, str, str]]] = {}
        for t in tables:
            fks = {(r[3], r[2], r[4], r[6]) for r in con.execute(f'PRAGMA foreign_key_list("{t}")')}
            if fks:
                out[t] = fks
        return out
    finally:
        con.close()


def _indexes(db_file: Path, table: str) -> set[str]:
    con = sqlite3.connect(str(db_file))
    try:
        return {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=? AND name NOT LIKE 'sqlite_autoindex_%'",
                (table,),
            )
        }
    finally:
        con.close()


def test_fresh_db_upgrade_head_creates_policy_versions_and_complaint_columns(tmp_path):
    db_file = tmp_path / "fresh_p2a.db"
    cfg = _alembic_cfg(db_file)
    command.upgrade(cfg, "head")

    eng = _fk_engine(db_file)
    try:
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        assert BASE_16_TABLES.issubset(tables)
        assert "policy_versions" in tables

        pv_cols = {c["name"] for c in insp.get_columns("policy_versions")}
        assert pv_cols == {
            "id",
            "version_number",
            "name",
            "description",
            "policy_document",
            "status",
            "effective_from",
            "created_at",
            "updated_at",
            "created_by",
            "reviewed_by",
            "reviewed_at",
            "published_at",
            "rollback_reason",
        }
        assert {"ix_policy_versions_id", "ix_policy_versions_version_number", "ix_policy_versions_status"}.issubset(
            _indexes(db_file, "policy_versions")
        )

        comp_cols = {c["name"]: c["nullable"] for c in insp.get_columns("complaints")}
        assert comp_cols["policy_version_id"] is True
        assert comp_cols["policy_snapshot"] is True
        assert "ix_complaints_policy_version_id" in _indexes(db_file, "complaints")
        assert ("policy_version_id", "policy_versions", "id", "NO ACTION") in _fk_map(db_file)["complaints"]

        Session = sessionmaker(bind=eng)
        s = Session()
        try:
            # Invalid status rejected by CheckConstraint.
            s.add(PolicyVersion(
                version_number=1,
                name="Bad status",
                policy_document={"categories": {}},
                status="bogus",
                created_by="ADMIN",
            ))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

            # Valid draft + unique version_number enforced.
            pv = PolicyVersion(
                version_number=1,
                name="Baseline v1",
                description="Initial policy snapshot",
                policy_document={"categories": {"water": {"sla_hours": 48}}},
                status="draft",
                created_by="ADMIN",
            )
            s.add(pv)
            s.commit()
            pv_id = pv.id

            s.add(PolicyVersion(
                version_number=1,
                name="Duplicate v1",
                policy_document={"categories": {}},
                status="draft",
                created_by="ADMIN",
            ))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

            # Complaint.policy_version_id FK enforced and snapshot round-trips.
            s.add(Complaint(
                title="Bad policy ref",
                description="References nonexistent policy version",
                area="Ward 1",
                policy_version_id=99999,
            ))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

            c_ok = Complaint(
                title="Good policy ref",
                description="Water leak referencing policy v1",
                area="Ward 1",
                policy_version_id=pv_id,
                policy_snapshot={"version_number": 1, "department": "Water Supply", "sla_hours": 48},
            )
            c_null = Complaint(
                title="Null policy ref",
                description="Legacy-compatible complaint with no policy ref",
                area="Ward 1",
            )
            s.add_all([c_ok, c_null])
            s.commit()

            loaded_ok = s.get(Complaint, c_ok.id)
            loaded_null = s.get(Complaint, c_null.id)
            assert loaded_ok.policy_version_id == pv_id
            assert loaded_ok.policy_snapshot == {"version_number": 1, "department": "Water Supply", "sla_hours": 48}
            assert loaded_null.policy_version_id is None
            assert loaded_null.policy_snapshot is None
        finally:
            s.close()
    finally:
        eng.dispose()


def test_published_policy_version_immutability_enforced(tmp_path):
    db_file = tmp_path / "immutable_p2a.db"
    cfg = _alembic_cfg(db_file)
    command.upgrade(cfg, "head")

    eng = _fk_engine(db_file)
    Session = sessionmaker(bind=eng)
    try:
        s = Session()
        try:
            draft = PolicyVersion(
                version_number=1,
                name="Editable draft",
                policy_document={"categories": {"water": {"sla_hours": 48}}},
                status="draft",
                created_by="ADMIN",
            )
            pub = PolicyVersion(
                version_number=2,
                name="Published v2",
                policy_document={"categories": {"water": {"sla_hours": 24}}},
                status="published",
                effective_from=now(),
                published_at=now(),
                created_by="ADMIN",
                reviewed_by="ADMIN",
                reviewed_at=now(),
            )
            s.add_all([draft, pub])
            s.commit()

            # Drafts can be edited and deleted freely.
            draft.name = "Updated draft"
            s.commit()
            s.delete(draft)
            s.commit()

            # Published content fields cannot be altered.
            pub.name = "Tampered name"
            with pytest.raises(ValueError, match="immutable"):
                s.commit()
            s.rollback()

            pub.policy_document = {"categories": {"water": {"sla_hours": 999}}}
            with pytest.raises(ValueError, match="immutable"):
                s.commit()
            s.rollback()

            # Published versions cannot be deleted.
            s.delete(pub)
            with pytest.raises(ValueError, match="cannot be deleted"):
                s.commit()
            s.rollback()

            # Published -> superseded status transition IS permitted without modifying content.
            pub.status = "superseded"
            s.commit()
            assert s.get(PolicyVersion, pub.id).status == "superseded"
        finally:
            s.close()
    finally:
        eng.dispose()


@pytest.mark.parametrize("profile", ["standard", "linked"], ids=["demo_copy", "hackfusion_copy"])
def test_existing_db_copy_upgrade_preserves_all_records_and_null_policy_fields(tmp_path, profile):
    db_copy = tmp_path / f"synthetic_{profile}.db"
    create_synthetic_baseline_db(db_copy, profile=profile, drop_alembic_version=True)

    orig_complaint_cols = _column_names(db_copy, "complaints")
    orig_evidence_cols = _column_names(db_copy, "evidence")
    before_complaints = _complaint_rows_without_new_cols(db_copy, orig_complaint_cols)
    before_other = {t: _table_rows(db_copy, t) for t in sorted(BASE_16_TABLES - {"complaints", "evidence"})}
    before_evidence = _rows_for_cols(db_copy, "evidence", orig_evidence_cols)
    before_fks = _fk_map(db_copy)
    before_comp_idxs = _indexes(db_copy, "complaints")

    cfg = _alembic_cfg(db_copy)
    command.stamp(cfg, "0001_baseline")
    command.upgrade(cfg, "head")

    # Every original row in all 16 tables preserved verbatim.
    assert _complaint_rows_without_new_cols(db_copy, orig_complaint_cols) == before_complaints
    assert _rows_for_cols(db_copy, "evidence", orig_evidence_cols) == before_evidence
    for t, rows in before_other.items():
        assert _table_rows(db_copy, t) == rows, f"Data changed in {t}"

    # Existing complaints have NULL policy_version_id and policy_snapshot.
    con = sqlite3.connect(str(db_copy))
    try:
        non_null = con.execute(
            "SELECT COUNT(*) FROM complaints WHERE policy_version_id IS NOT NULL OR policy_snapshot IS NOT NULL"
        ).fetchone()[0]
        assert non_null == 0
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        con.close()

    # All prior FKs & indexes preserved; zero _alembic_tmp_ references.
    after_fks = _fk_map(db_copy)
    for table, expected in before_fks.items():
        assert expected.issubset(after_fks.get(table, set())), f"Lost FK on {table}"
    for table, fks in after_fks.items():
        assert all("_alembic_tmp_" not in target for _, target, _, _ in fks), f"Temp FK left on {table}"

    after_comp_idxs = _indexes(db_copy, "complaints")
    assert before_comp_idxs.issubset(after_comp_idxs)
    assert {"ix_complaints_duplicate_of", "ix_complaints_recurrence_of", "ix_complaints_policy_version_id"}.issubset(
        after_comp_idxs
    )
    assert ("policy_version_id", "policy_versions", "id", "NO ACTION") in after_fks["complaints"]


def test_migration_0003_downgrade_and_reupgrade_round_trip(tmp_path):
    db_file = tmp_path / "roundtrip_p2a.db"
    cfg = _alembic_cfg(db_file)
    command.upgrade(cfg, "head")

    con = sqlite3.connect(str(db_file))
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(
            "INSERT INTO complaints (id, title, description, status) VALUES (1, 'Keep me', 'Existing complaint', 'Pending Verification')"
        )
        con.commit()
    finally:
        con.close()

    command.downgrade(cfg, "0002_complaint_self_fks_and_indexes")
    eng_down = _fk_engine(db_file)
    try:
        insp = inspect(eng_down)
        assert "policy_versions" not in insp.get_table_names()
        cols_down = {c["name"] for c in insp.get_columns("complaints")}
        assert "policy_version_id" not in cols_down
        assert "policy_snapshot" not in cols_down
        # Phase 1A self-FKs and indexes remain intact after downgrading 0003.
        assert ("duplicate_of", "complaints", "id", "NO ACTION") in _fk_map(db_file)["complaints"]
        assert ("recurrence_of", "complaints", "id", "NO ACTION") in _fk_map(db_file)["complaints"]
        assert {"ix_complaints_duplicate_of", "ix_complaints_recurrence_of"}.issubset(_indexes(db_file, "complaints"))
    finally:
        eng_down.dispose()

    command.upgrade(cfg, "head")
    eng_up = _fk_engine(db_file)
    try:
        insp = inspect(eng_up)
        assert "policy_versions" in insp.get_table_names()
        with eng_up.connect() as conn:
            row = conn.execute(
                text("SELECT id, title, policy_version_id, policy_snapshot FROM complaints WHERE id=1")
            ).fetchone()
            assert row == (1, "Keep me", None, None)
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    finally:
        eng_up.dispose()


def test_init_db_backward_compatibility_adds_policy_columns_without_data_loss(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy_p2a.db"
    create_synthetic_baseline_db(db_file, profile="standard", drop_alembic_version=True)
    orig_cols = _column_names(db_file, "complaints")
    before_rows = _complaint_rows_without_new_cols(db_file, orig_cols)

    eng = _fk_engine(db_file)
    monkeypatch.setattr(database, "engine", eng)
    try:
        database.init_db()
        database.init_db()  # idempotent
        insp = inspect(eng)
        assert "policy_versions" in insp.get_table_names()
        cols = {c["name"] for c in insp.get_columns("complaints")}
        assert {"policy_version_id", "policy_snapshot"}.issubset(cols)
        assert _complaint_rows_without_new_cols(db_file, orig_cols) == before_rows
    finally:
        eng.dispose()
