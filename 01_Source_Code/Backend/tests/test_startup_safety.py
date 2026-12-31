"""Phase 2E.1 startup safety tests for `database.verify_production_schema` and `startup_db`.

Uses strictly isolated temporary SQLite databases (never touches live hackfusion.db or demo.db).
"""
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import database  # noqa: E402
import models  # noqa: F401, E402
from tests.migration_fixtures import create_synthetic_baseline_db  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_alembic(db_path: Path, *args: str) -> None:
    url = f"sqlite:///{db_path.as_posix()}"
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"db_url={url}", *args],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"alembic {args} failed: {res.stdout}\n{res.stderr}"


def _make_engine(db_path: Path):
    return create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )


def test_fresh_development_database_initializes_via_startup_db(tmp_path, monkeypatch):
    db_path = tmp_path / "fresh_dev.db"
    eng = _make_engine(db_path)
    try:
        monkeypatch.setenv("ENV", "development")
        monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
        monkeypatch.setattr(database, "engine", eng)
        database.startup_db()
        tables = set(inspect(eng).get_table_names())
        assert "policy_versions" in tables
        assert "complaints" in tables
        cols = {c["name"] for c in inspect(eng).get_columns("complaints")}
        assert "policy_version_id" in cols and "policy_snapshot" in cols
    finally:
        eng.dispose()


def test_migrated_production_database_passes_startup_db_read_only(tmp_path, monkeypatch):
    db_path = tmp_path / "prod_migrated.db"
    _run_alembic(db_path, "upgrade", "head")
    before_hash = _sha256(db_path)
    eng = _make_engine(db_path)
    try:
        monkeypatch.setenv("ENV", "production")
        monkeypatch.setattr(database, "engine", eng)
        database.startup_db()  # must succeed without throwing or modifying schema
    finally:
        eng.dispose()
    assert _sha256(db_path) == before_hash


def test_unmigrated_legacy_database_fails_fast_without_mutation(tmp_path, monkeypatch):
    copy_path = tmp_path / "legacy_demo_copy.db"
    create_synthetic_baseline_db(copy_path, profile="standard", drop_alembic_version=True)
    before_hash = _sha256(copy_path)
    eng = _make_engine(copy_path)
    try:
        monkeypatch.setenv("ENV", "production")
        monkeypatch.setattr(database, "engine", eng)
        with pytest.raises(RuntimeError) as exc:
            database.startup_db()
        msg = str(exc.value)
        assert "alembic_version" in msg
        assert "policy_versions" in msg
        assert "complaints.policy_version_id" in msg
        assert "complaints.policy_snapshot" in msg
        assert "MIGRATION_PROCEDURE.md" in msg
    finally:
        eng.dispose()
    # Strictly read-only: legacy copy must remain byte-for-byte untouched.
    assert _sha256(copy_path) == before_hash


def test_outdated_alembic_revision_rejected(tmp_path, monkeypatch):
    db_path = tmp_path / "outdated.db"
    _run_alembic(db_path, "upgrade", "0002_complaint_self_fks_and_indexes")
    eng = _make_engine(db_path)
    try:
        monkeypatch.setenv("ENV", "production")
        monkeypatch.setattr(database, "engine", eng)
        with pytest.raises(RuntimeError) as exc:
            database.startup_db()
        msg = str(exc.value)
        assert "0002_complaint_self_fks_and_indexes" in msg
        expected_head = next(iter(database._expected_alembic_heads()))
        assert expected_head in msg
    finally:
        eng.dispose()


def test_missing_policy_versions_table_even_when_stamped_head_fails(tmp_path, monkeypatch):
    db_path = tmp_path / "missing_pv.db"
    _run_alembic(db_path, "upgrade", "head")
    eng = _make_engine(db_path)
    try:
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE policy_versions"))
        with pytest.raises(RuntimeError) as exc:
            database.verify_production_schema(eng)
        assert "policy_versions" in str(exc.value)
    finally:
        eng.dispose()


def test_missing_complaint_policy_columns_even_when_stamped_head_fails(tmp_path):
    db_path = tmp_path / "missing_cols.db"
    _run_alembic(db_path, "upgrade", "0002_complaint_self_fks_and_indexes")
    eng = _make_engine(db_path)
    try:
        # Simulate broken DB: policy_versions exists and alembic_version claims head,
        # but complaints is missing policy_version_id & policy_snapshot.
        with eng.begin() as conn:
            conn.execute(text(
                "CREATE TABLE policy_versions ("
                "id INTEGER PRIMARY KEY, version_number INTEGER UNIQUE NOT NULL, name VARCHAR(120) NOT NULL, "
                "description TEXT, policy_document JSON NOT NULL, status VARCHAR(20) NOT NULL, "
                "effective_from DATETIME, created_at DATETIME, updated_at DATETIME, created_by VARCHAR(30) NOT NULL, "
                "reviewed_by VARCHAR(30), reviewed_at DATETIME, published_at DATETIME, rollback_reason TEXT)"
            ))
            conn.execute(text("UPDATE alembic_version SET version_num='0003_policy_versions_and_snapshots'"))
        with pytest.raises(RuntimeError) as exc:
            database.verify_production_schema(eng)
        msg = str(exc.value)
        assert "complaints.policy_version_id" in msg
        assert "complaints.policy_snapshot" in msg
    finally:
        eng.dispose()
