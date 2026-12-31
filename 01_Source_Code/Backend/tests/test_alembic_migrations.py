"""Phase 1A tests: Alembic migration foundation on isolated temporary SQLite databases.

Never connects to, modifies, or migrates the live hackfusion.db or demo.db files.
"""
import shutil
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import create_synthetic_baseline_db

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

EXPECTED_TABLES = {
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


def _sqlite_table_snapshot(db_file: Path) -> dict[str, list[tuple]]:
    con = sqlite3.connect(str(db_file))
    try:
        tables = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name != 'alembic_version' ORDER BY name"
            )
        ]
        return {t: con.execute(f'SELECT * FROM "{t}" ORDER BY 1').fetchall() for t in tables}
    finally:
        con.close()


def _sqlite_fk_map(db_file: Path) -> dict[str, set[tuple[str, str, str, str]]]:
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


def _sqlite_index_names(db_file: Path, table: str) -> set[str]:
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


def _fk_enabled_engine(db_file: Path):
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _enable(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA foreign_keys=ON")
        finally:
            cur.close()

    return eng


def test_fresh_database_upgrade_head_creates_schema_fks_and_indexes(tmp_path):
    db_file = tmp_path / "fresh.db"
    cfg = _alembic_cfg(db_file)
    command.upgrade(cfg, "head")

    eng = _fk_enabled_engine(db_file)
    try:
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        assert EXPECTED_TABLES.issubset(tables)
        assert "alembic_version" in tables

        fks = _sqlite_fk_map(db_file)
        assert ("officer_id", "users", "id", "NO ACTION") in fks["complaints"]
        assert ("duplicate_of", "complaints", "id", "NO ACTION") in fks["complaints"]
        assert ("recurrence_of", "complaints", "id", "NO ACTION") in fks["complaints"]

        idxs = _sqlite_index_names(db_file, "complaints")
        assert {"ix_complaints_duplicate_of", "ix_complaints_recurrence_of"}.issubset(idxs)
        assert {"ix_complaints_category", "ix_complaints_department", "ix_complaints_officer_id", "ix_complaints_status", "ix_complaints_visible"}.issubset(idxs)

        with eng.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            # Verify invalid self-referencing duplicate_of and recurrence_of are rejected.
            conn.execute(text(
                "INSERT INTO complaints (id, title, description, status) VALUES (1, 'Valid', 'Valid complaint desc', 'Submitted')"
            ))
            conn.commit()
            with pytest.raises(IntegrityError):
                conn.execute(text(
                    "INSERT INTO complaints (id, title, description, status, duplicate_of) "
                    "VALUES (2, 'Bad dup', 'Invalid duplicate ref', 'Submitted', 99999)"
                ))
            conn.rollback()
            with pytest.raises(IntegrityError):
                conn.execute(text(
                    "INSERT INTO complaints (id, title, description, status, recurrence_of) "
                    "VALUES (3, 'Bad rec', 'Invalid recurrence ref', 'Submitted', 88888)"
                ))
            conn.rollback()
            # Valid self-references succeed.
            conn.execute(text(
                "INSERT INTO complaints (id, title, description, status, duplicate_of, recurrence_of) "
                "VALUES (4, 'Good refs', 'Valid self refs', 'Submitted', 1, 1)"
            ))
            conn.commit()
    finally:
        eng.dispose()


def test_demo_copy_stamp_baseline_upgrade_preserves_all_data_and_fks(tmp_path):
    db_copy = tmp_path / "synthetic_legacy_baseline.db"
    create_synthetic_baseline_db(db_copy, profile="standard", drop_alembic_version=True)

    before_rows = _sqlite_table_snapshot(db_copy)
    before_fks = _sqlite_fk_map(db_copy)
    before_idxs = _sqlite_index_names(db_copy, "complaints")

    cfg = _alembic_cfg(db_copy)
    command.stamp(cfg, "0001_baseline")
    command.upgrade(cfg, "0002_complaint_self_fks_and_indexes")

    after_rows = _sqlite_table_snapshot(db_copy)
    after_fks = _sqlite_fk_map(db_copy)
    after_idxs = _sqlite_index_names(db_copy, "complaints")

    # Every table and every row preserved verbatim.
    assert set(before_rows) == set(after_rows) == EXPECTED_TABLES
    for table in sorted(EXPECTED_TABLES):
        assert after_rows[table] == before_rows[table], f"Row mismatch in table {table}"

    # All pre-existing FKs preserved across every table (no _alembic_tmp_ references).
    for table, expected in before_fks.items():
        assert expected.issubset(after_fks.get(table, set())), f"FK lost on {table}"
    for table, fks in after_fks.items():
        assert all("_alembic_tmp_" not in ref_tbl for _, ref_tbl, _, _ in fks), f"Temp FK left on {table}"

    # New self-referencing FKs & indexes added; all old indexes preserved.
    assert ("duplicate_of", "complaints", "id", "NO ACTION") in after_fks["complaints"]
    assert ("recurrence_of", "complaints", "id", "NO ACTION") in after_fks["complaints"]
    assert before_idxs.issubset(after_idxs)
    assert {"ix_complaints_duplicate_of", "ix_complaints_recurrence_of"}.issubset(after_idxs)

    # Confirm PRAGMA foreign_keys enforcement rejects bad self-references on migrated copy.
    eng = _fk_enabled_engine(db_copy)
    try:
        with eng.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            with pytest.raises(IntegrityError):
                conn.execute(text(
                    "INSERT INTO complaints (title, description, status, duplicate_of) "
                    "VALUES ('Invalid', 'Bad dup FK', 'Submitted', 999999)"
                ))
            conn.rollback()
            with pytest.raises(IntegrityError):
                conn.execute(text(
                    "INSERT INTO complaints (title, description, status, recurrence_of) "
                    "VALUES ('Invalid', 'Bad rec FK', 'Submitted', 888888)"
                ))
            conn.rollback()
    finally:
        eng.dispose()


def test_orphan_preflight_aborts_safely_without_data_loss(tmp_path):
    db_file = tmp_path / "orphan.db"
    cfg = _alembic_cfg(db_file)
    command.upgrade(cfg, "0001_baseline")

    con = sqlite3.connect(str(db_file))
    try:
        con.execute(
            "INSERT INTO complaints (id, title, description, status, duplicate_of, recurrence_of) "
            "VALUES (1, 'Orphan row', 'Bad self-references', 'Submitted', 9999, 8888)"
        )
        con.commit()
    finally:
        con.close()

    before_rows = _sqlite_table_snapshot(db_file)
    with pytest.raises(RuntimeError, match="orphan self-references"):
        command.upgrade(cfg, "head")

    # Data preserved verbatim; revision stays at 0001_baseline; new indexes not added.
    assert _sqlite_table_snapshot(db_file) == before_rows
    con = sqlite3.connect(str(db_file))
    try:
        ver = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert ver == "0001_baseline"
    finally:
        con.close()
    assert "ix_complaints_duplicate_of" not in _sqlite_index_names(db_file, "complaints")
    assert "ix_complaints_recurrence_of" not in _sqlite_index_names(db_file, "complaints")


def test_downgrade_and_upgrade_round_trip(tmp_path):
    db_file = tmp_path / "roundtrip.db"
    cfg = _alembic_cfg(db_file)
    command.upgrade(cfg, "0002_complaint_self_fks_and_indexes")

    con = sqlite3.connect(str(db_file))
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(
            "INSERT INTO complaints (id, title, description, status) VALUES (1, 'Root', 'Root complaint text', 'Resolved')"
        )
        con.execute(
            "INSERT INTO complaints (id, title, description, status, recurrence_of) "
            "VALUES (2, 'Child', 'Recurring complaint text', 'Submitted', 1)"
        )
        con.commit()
    finally:
        con.close()

    before_rows = _sqlite_table_snapshot(db_file)

    # Downgrade to baseline removes only the two self-FKs and indexes while keeping data.
    command.downgrade(cfg, "0001_baseline")
    assert _sqlite_table_snapshot(db_file) == before_rows
    down_fks = _sqlite_fk_map(db_file)["complaints"]
    assert ("officer_id", "users", "id", "NO ACTION") in down_fks
    assert ("duplicate_of", "complaints", "id", "NO ACTION") not in down_fks
    assert ("recurrence_of", "complaints", "id", "NO ACTION") not in down_fks
    down_idxs = _sqlite_index_names(db_file, "complaints")
    assert "ix_complaints_duplicate_of" not in down_idxs
    assert "ix_complaints_recurrence_of" not in down_idxs

    # Re-upgrade to 0002 restores self-FKs, indexes, and preserves all rows.
    command.upgrade(cfg, "0002_complaint_self_fks_and_indexes")
    assert _sqlite_table_snapshot(db_file) == before_rows
    up_fks = _sqlite_fk_map(db_file)["complaints"]
    assert ("duplicate_of", "complaints", "id", "NO ACTION") in up_fks
    assert ("recurrence_of", "complaints", "id", "NO ACTION") in up_fks
    up_idxs = _sqlite_index_names(db_file, "complaints")
    assert {"ix_complaints_duplicate_of", "ix_complaints_recurrence_of"}.issubset(up_idxs)
