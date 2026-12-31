"""Phase 1 tests: TruthAssessment additive schema, FK enforcement, append-only snapshots, legacy migration, and rate-limit key window."""
import atexit
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

_import_tmp = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from sqlalchemy import create_engine, event, inspect  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
import security  # noqa: E402
from models import Complaint, TruthAssessment  # noqa: E402


def _make_engine(db_file: Path):
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    return eng


def test_truth_assessment_table_columns_fk_and_append_only(tmp_path, monkeypatch):
    eng = _make_engine(tmp_path / "phase1_truth.db")
    monkeypatch.setattr(database, "engine", eng)
    try:
        database.init_db()
        assert "truth_assessments" in set(inspect(eng).get_table_names())
        cols = {c["name"] for c in inspect(eng).get_columns("truth_assessments")}
        assert {
            "id",
            "complaint_id",
            "cycle_number",
            "trigger",
            "assessment_status",
            "basis_level",
            "contradiction_codes",
            "recommended_action_key",
            "snapshot",
            "created_at",
        }.issubset(cols)
        # Ensure no raw PII / text / GPS columns exist on TruthAssessment.
        assert cols.isdisjoint({"description", "phone", "address", "latitude", "longitude"})

        Session = sessionmaker(bind=eng)
        s = Session()
        try:
            # Foreign key enforced on complaint_id.
            s.add(TruthAssessment(
                complaint_id=99999,
                cycle_number=1,
                trigger="submit",
                assessment_status="insufficient_evidence",
                basis_level="low",
            ))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

            # NOT NULL enforced on required fields (commit Complaint first so rollback keeps it).
            c = Complaint(title="Pipe leak", description="Water pipe leaking", area="Ward 4", status="In Progress")
            s.add(c)
            s.commit()
            cid = c.id
            s.add(TruthAssessment(
                complaint_id=cid,
                cycle_number=1,
                trigger=None,
                assessment_status="insufficient_evidence",
                basis_level="low",
            ))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

            # Append-only: multiple snapshots allowed for the same (complaint_id, cycle_number).
            s.add(TruthAssessment(
                complaint_id=cid,
                cycle_number=1,
                trigger="submit",
                assessment_status="supported_pending_verification",
                basis_level="medium",
                contradiction_codes=[],
                recommended_action_key="action_await_verifier_review",
                snapshot={"basis_type": "qualitative_rule_based_uncalibrated"},
            ))
            s.add(TruthAssessment(
                complaint_id=cid,
                cycle_number=1,
                trigger="review",
                assessment_status="supported_verified",
                basis_level="medium",
                contradiction_codes=[],
                recommended_action_key="action_await_citizen_feedback",
                snapshot={"basis_type": "qualitative_rule_based_uncalibrated"},
            ))
            s.commit()
            assert s.query(TruthAssessment).filter_by(complaint_id=cid).count() == 2
        finally:
            s.close()
    finally:
        eng.dispose()


def test_truth_assessment_legacy_migration_is_idempotent_and_preserves_rows(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy_t4.db"
    conn = sqlite3.connect(str(db_file))
    try:
        conn.execute(
            "CREATE TABLE complaints ("
            "id INTEGER PRIMARY KEY, title VARCHAR(200) NOT NULL, description TEXT NOT NULL, "
            "language VARCHAR(20), category VARCHAR(100), subcategory VARCHAR(100), "
            "department VARCHAR(100), status VARCHAR(50), created_at DATETIME, "
            "phone VARCHAR(15), tracking_code VARCHAR(64), area VARCHAR(120), "
            "street VARCHAR(160), landmark VARCHAR(160), ward VARCHAR(40), address TEXT, "
            "latitude FLOAT, longitude FLOAT, urgency VARCHAR(20), sensitive BOOLEAN, "
            "human_reviewed BOOLEAN, duplicate_of INTEGER, recurrence_of INTEGER, relation_type VARCHAR(30), "
            "verification_result VARCHAR(60), officer_id INTEGER, sla_due DATETIME, resolved_at DATETIME, "
            "quality INTEGER, reopen_count INTEGER, visible BOOLEAN, public_note TEXT, public_photos BOOLEAN, ai_trace JSON)"
        )
        conn.execute(
            "INSERT INTO complaints (id, title, description, area, status, visible) "
            "VALUES (1, 'Legacy leak', 'Original water leak', 'Shivaji Nagar', 'Resolved', 1)"
        )
        conn.commit()
    finally:
        conn.close()

    eng = _make_engine(db_file)
    monkeypatch.setattr(database, "engine", eng)
    try:
        database.init_db()
        database.init_db()
        assert "truth_assessments" in set(inspect(eng).get_table_names())
        with eng.connect() as c:
            row = c.exec_driver_sql(
                "SELECT id, title, description, area, status, visible FROM complaints WHERE id=1"
            ).fetchone()
            assert row == (1, "Legacy leak", "Original water leak", "Shivaji Nagar", "Resolved", 1)
    finally:
        eng.dispose()


def test_truth_rate_limit_prefix_registered():
    assert security._key_window("truth:42") == 600.0
    assert security._key_window("memory:42") == 600.0
    assert security._key_window("memory_rebuild:1") == 600.0
