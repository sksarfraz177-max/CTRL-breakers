"""Phase 3E regression tests:
1. Safe relative evidence path resolution & path-traversal rejection.
2. Dynamic GET /api/meta reflecting enabled custom policy categories and excluding disabled ones.
3. Fully localized HI/MR follow-up templates (zero English department/status/SLA tokens).
4. Non-duplicated Street/Landmark extraction for 'near Baner Road'.
5. Dedicated demo_presentation.db copy integrity & public photo HTTP 200 verification.
"""
import atexit
import os
import shutil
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
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import User  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import evidence, followup_agent, policy_conflicts, understanding  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_resolve_evidence_file_supports_relative_and_blocks_traversal(tmp_path, monkeypatch):
    root = tmp_path / "uploads"
    sub = root / "GRV-1008"
    sub.mkdir(parents=True)
    (sub / "abc.jpg").write_bytes(b"staff")
    (sub / "abc.public.jpg").write_bytes(b"public")
    (sub / "abc.orig").write_bytes(b"orig")
    outside = tmp_path / "secret.jpg"
    outside.write_bytes(b"secret")

    monkeypatch.setattr(evidence, "ROOT", root)
    assert evidence.resolve_evidence_file("GRV-1008/abc", ".jpg") == (sub / "abc.jpg").resolve()
    assert evidence.resolve_evidence_file("GRV-1008/abc", ".public.jpg") == (sub / "abc.public.jpg").resolve()

    for bad_prefix, bad_suffix in (
        ("../secret", ".jpg"),
        ("GRV-1008/../../secret", ".jpg"),
        (str(tmp_path / "secret"), ".jpg"),
        ("GRV-1008/abc", ".orig"),
        ("GRV-1008/missing", ".jpg"),
    ):
        with pytest.raises(HTTPException) as exc:
            evidence.resolve_evidence_file(bad_prefix, bad_suffix)
        assert exc.value.status_code == 404


def test_meta_reflects_active_policy_custom_and_disabled_categories(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/meta.db", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    Session = sessionmaker(bind=eng)
    prev = database.get_db in app.dependency_overrides
    old_fn = app.dependency_overrides.get(database.get_db)
    _hits.clear()
    try:
        database.Base.metadata.create_all(bind=eng)
        def _override():
            s = Session()
            try:
                yield s
            finally:
                s.close()
        app.dependency_overrides[database.get_db] = _override
        db = Session()
        db.add(User(login_id="M_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1")))
        db.commit()
        db.close()

        with TestClient(app) as client:
            # Baseline before any versioned policy
            base_meta = client.get("/api/meta").json()
            assert "water" in base_meta["categories"] and "parks" not in base_meta["categories"]

            tok = client.post("/api/auth/login", json={"login_id": "M_ADM", "password": "AdminPass!1"}).json()["token"]
            hdr = {"Authorization": f"Bearer {tok}"}
            doc = policy_conflicts.baseline_policy_document()
            doc["categories"]["health"]["enabled"] = False
            doc["categories"]["parks"] = {
                "department": "Parks & Gardens",
                "sla_hours": 72,
                "enabled": True,
                "generic_keywords": ["park"],
                "subcategories": {"bench": {"keywords": ["broken bench"], "enabled": True}},
                "escalation_tiers": [],
            }
            p = client.post("/api/admin/policies", headers=hdr, json={"name": "Meta Policy", "policy_document": doc}).json()
            client.post(f"/api/admin/policies/{p['id']}/submit-review", headers=hdr)
            assert client.post(f"/api/admin/policies/{p['id']}/publish", headers=hdr, json={}).status_code == 200

            dyn_meta = client.get("/api/meta").json()
            assert "parks" in dyn_meta["categories"]
            assert dyn_meta["categories"]["parks"]["department"] == "Parks & Gardens"
            assert "health" not in dyn_meta["categories"]
    finally:
        _hits.clear()
        if prev:
            app.dependency_overrides[database.get_db] = old_fn
        else:
            app.dependency_overrides.pop(database.get_db, None)
        eng.dispose()


def test_followup_templates_fully_localized_in_hi_and_mr():
    hi = followup_agent.generate_message(
        trigger_type="overdue_sla", language="hi", complaint_ref="GRV-1009",
        category="water", status="In Progress", department="Water Supply", sla_note="+444.3h overdue",
    )
    mr = followup_agent.generate_message(
        trigger_type="overdue_sla", language="mr", complaint_ref="GRV-1009",
        category="water", status="In Progress", department="Water Supply", sla_note="+444.3h overdue",
    )
    for forbidden in ("(water)", "In Progress", "Water Supply", "overdue"):
        assert forbidden not in hi, f"English token leaked into HI: {forbidden} in {hi}"
        assert forbidden not in mr, f"English token leaked into MR: {forbidden} in {mr}"
    assert "जल आपूर्ति विभाग" in hi and "444.3 घंटे विलंबित" in hi
    assert "पाणीपुरवठा विभाग" in mr and "444.3 तास विलंबित" in mr


def test_location_extraction_does_not_duplicate_landmark_and_street():
    loc = understanding.extract_location("Water pipe leaking badly near Baner Road")
    assert loc["landmark"] == "Baner Road"
    assert loc["street"] is None


def test_demo_presentation_db_public_photos_return_200(tmp_path, monkeypatch):
    demo_db = BACKEND_DIR / "demo_presentation.db"
    demo_up = BACKEND_DIR / "demo_uploads_presentation"
    assert demo_db.is_file() and demo_up.is_dir()

    copy_db = tmp_path / "demo_pres_copy.db"
    shutil.copy2(demo_db, copy_db)
    from alembic import command as alembic_command
    from alembic.config import Config as AlembicConfig
    acfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    acfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    acfg.set_main_option("sqlalchemy.url", f"sqlite:///{copy_db.as_posix()}")
    alembic_command.upgrade(acfg, "head")
    eng = create_engine(f"sqlite:///{copy_db.as_posix()}", connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=eng)
    prev = database.get_db in app.dependency_overrides
    old_fn = app.dependency_overrides.get(database.get_db)
    monkeypatch.setattr(evidence, "ROOT", demo_up)
    try:
        def _override():
            s = Session()
            try:
                yield s
            finally:
                s.close()
        app.dependency_overrides[database.get_db] = _override
        with TestClient(app) as client:
            for pid in (8, 9):
                r = client.get(f"/api/public/photos/{pid}")
                assert r.status_code == 200, f"Photo {pid} failed: {r.status_code} {r.text}"
                assert r.headers["content-type"].startswith("image/jpeg")
    finally:
        if prev:
            app.dependency_overrides[database.get_db] = old_fn
        else:
            app.dependency_overrides.pop(database.get_db, None)
        eng.dispose()
