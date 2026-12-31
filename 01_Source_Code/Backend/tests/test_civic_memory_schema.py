"""Phase 2 tests: Civic Memory data models, constraints, FK enforcement, and legacy migration."""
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
from models import CivicPattern, Complaint, ComplaintLink  # noqa: E402


def _make_engine(db_file: Path):
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    return eng


def test_civic_memory_tables_constraints_and_foreign_keys(tmp_path, monkeypatch):
    eng = _make_engine(tmp_path / "phase2.db")
    monkeypatch.setattr(database, "engine", eng)
    try:
        database.init_db()
        tables = set(inspect(eng).get_table_names())
        assert {"civic_patterns", "complaint_links"}.issubset(tables)
        cols = {c["name"] for c in inspect(eng).get_columns("complaints")}
        assert {"recurrence_of", "relation_type"}.issubset(cols)

        Session = sessionmaker(bind=eng)
        s = Session()
        try:
            # Unique constraint on CivicPattern(location_key, category, subcategory)
            s.add(CivicPattern(location_key="ward:4|street:mg road", category="water", subcategory="leakage"))
            s.commit()
            s.add(CivicPattern(location_key="ward:4|street:mg road", category="water", subcategory="leakage"))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

            # Nullable avg_quality and avg_feedback remain None (never fabricated).
            pat = s.query(CivicPattern).first()
            assert pat.avg_quality is None
            assert pat.avg_feedback is None
            assert pat.estimate_type == "historical_heuristic"

            # Foreign keys enforced on ComplaintLink.
            s.add(ComplaintLink(complaint_id=9999, related_complaint_id=8888, link_type="recurrence", match_score=0.9))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

            # Valid ComplaintLink + unique constraint on triple.
            c1 = Complaint(title="Leak 1", description="Pipe leak", area="Ward 4", status="Resolved")
            c2 = Complaint(title="Leak 2", description="Pipe leak again", area="Ward 4", status="Pending Verification")
            s.add_all([c1, c2])
            s.flush()
            s.add(ComplaintLink(complaint_id=c2.id, related_complaint_id=c1.id, link_type="recurrence", match_score=0.85, match_reasons=["same_category"]))
            s.commit()
            s.add(ComplaintLink(complaint_id=c2.id, related_complaint_id=c1.id, link_type="recurrence", match_score=0.90))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()
        finally:
            s.close()
    finally:
        eng.dispose()


def test_legacy_db_additive_migration_for_civic_memory_is_idempotent(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy_t3.db"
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
            "human_reviewed BOOLEAN, duplicate_of INTEGER, verification_result VARCHAR(60), "
            "officer_id INTEGER, sla_due DATETIME, resolved_at DATETIME, quality INTEGER, "
            "reopen_count INTEGER, visible BOOLEAN, public_note TEXT, public_photos BOOLEAN, ai_trace JSON)"
        )
        conn.execute(
            "INSERT INTO complaints (id, title, description, area, street, ward, status, visible) "
            "VALUES (1, 'Old leak', 'Legacy pipe leak', 'Shivaji Nagar', 'MG Road', 'Ward 4', 'Resolved', 0)"
        )
        conn.commit()
    finally:
        conn.close()

    eng = _make_engine(db_file)
    monkeypatch.setattr(database, "engine", eng)
    try:
        # Run init_db() twice to confirm idempotency.
        database.init_db()
        database.init_db()
        tables = set(inspect(eng).get_table_names())
        assert {"civic_patterns", "complaint_links"}.issubset(tables)
        cols = {c["name"] for c in inspect(eng).get_columns("complaints")}
        assert {"recurrence_of", "relation_type"}.issubset(cols)
        with eng.connect() as c:
            row = c.exec_driver_sql(
                "SELECT title, area, street, ward, status, recurrence_of, relation_type FROM complaints WHERE id=1"
            ).fetchone()
            assert row == ("Old leak", "Shivaji Nagar", "MG Road", "Ward 4", "Resolved", None, None)
    finally:
        eng.dispose()
