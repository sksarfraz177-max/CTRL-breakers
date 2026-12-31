"""Task 5 – Phase 2 tests: GET /api/health and safe, deterministic demo seeder."""
import atexit
import json
import os
import shutil
import subprocess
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
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
import seed_demo_scenario  # noqa: E402
from main import app  # noqa: E402
from models import (  # noqa: E402
    CivicPattern,
    Complaint,
    ComplaintLink,
    Evidence,
    Feedback,
    Report,
    StatusHistory,
    TruthAssessment,
    User,
)
from routers.complaints import public_view  # noqa: E402
from services import truth_service  # noqa: E402


def test_health_endpoint_returns_minimal_payload():
    with TestClient(app) as client:
        r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_seeder_refuses_real_db_and_missing_demo_flag(tmp_path):
    # Refuses real hackfusion.db path.
    with pytest.raises(SystemExit):
        seed_demo_scenario.seed_demo(seed_demo_scenario.REAL_DB_PATH, tmp_path / "demo_up", reset=True)
    # Refuses real uploads/ directory.
    with pytest.raises(SystemExit):
        seed_demo_scenario.seed_demo(tmp_path / "demo_x.db", seed_demo_scenario.REAL_UPLOAD_DIR, reset=True)
    # Refuses CLI invocation without --demo.
    proc = subprocess.run(
        [sys.executable, str(seed_demo_scenario.BACKEND_DIR / "seed_demo_scenario.py")],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0


def test_seeder_is_deterministic_valid_and_enforces_privacy(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    demo_db = tmp_path / "isolated_demo.db"
    demo_up = tmp_path / "isolated_demo_uploads"

    s1 = seed_demo_scenario.seed_demo(demo_db, demo_up, reset=True)
    s2 = seed_demo_scenario.seed_demo(demo_db, demo_up, reset=True)
    assert {k: v for k, v in s1.items() if k != "credentials"} == {k: v for k, v in s2.items() if k != "credentials"}
    assert len(s1["credentials"]) == 4
    assert all(isinstance(pw, str) and len(pw) >= 8 for _lid, _role, _dept, pw in s1["credentials"])
    assert len(s2["credentials"]) == 4
    assert s1["users"] == 4
    assert s1["complaints"] == 9
    assert s1["patterns"] >= 1
    assert s1["truth_snapshots"] >= 5
    assert s1["evidence"] >= 8

    eng = create_engine(f"sqlite:///{demo_db.as_posix()}", connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        roles = {u.login_id: u.role for u in db.query(User).all()}
        assert roles == {"ADMIN": "admin", "VER001": "verifier", "OFF001": "officer", "OFF002": "officer"}

        # Sensitive complaint GRV-1007 stays blocked and excluded from Civic Memory & public feed.
        sens = db.get(Complaint, 7)
        assert sens.sensitive is True and sens.human_reviewed is False
        assert truth_service.assess_complaint(db, sens)["assessment_status"] == "blocked_human_review"
        assert db.query(ComplaintLink).filter((ComplaintLink.complaint_id == 7) | (ComplaintLink.related_complaint_id == 7)).count() == 0

        # Admin truth summary excludes GRV-1007.
        asum = truth_service.admin_summary(db)
        assert "GRV-1007" not in [x["ref"] for x in asum["contradictory_refs"]]
        assert asum["counts"].get("contradictory_needs_review", 0) >= 1

        # Public view contains only published eligible complaints (GRV-1008, GRV-1009) and zero private fields.
        pub_rows = db.query(Complaint).filter(Complaint.visible.is_(True)).all()
        assert {c.id for c in pub_rows} == {8, 9}
        for pc in pub_rows:
            pv = public_view(db, pc)
            for forbidden in ("phone", "address", "latitude", "longitude", "street", "landmark", "ward", "assessment_status"):
                assert forbidden not in pv

        # TruthAssessment snapshots contain zero PII, raw text, GPS, paths, or hashes.
        snaps = db.query(TruthAssessment).all()
        all_ev = db.query(Evidence).all()
        blob = json.dumps([t.snapshot for t in snaps])
        for secret_val in ("9000000006", "9000000007", "alleged bribe", "19.1545", "77.3145", all_ev[0].sha256, all_ev[0].path):
            assert secret_val not in blob

        # Cross-language EN/MR recurrence link exists.
        assert db.query(ComplaintLink).filter_by(complaint_id=9, related_complaint_id=8, link_type="recurrence").count() == 1
        assert db.query(StatusHistory).count() > 0
        assert db.query(Report).count() > 0
        assert db.query(Feedback).count() == 2
        assert db.query(CivicPattern).count() >= 1

        # Synthetic evidence files exist on disk inside demo_up (not real uploads/).
        for ev in all_ev:
            assert Path(ev.path).resolve().is_relative_to(demo_up.resolve())
            assert Path(f"{ev.path}.orig").exists()
            assert Path(f"{ev.path}.jpg").exists()
            assert Path(f"{ev.path}.public.jpg").exists()
    finally:
        db.close()
        eng.dispose()


def test_officer_leaderboard_privacy_and_admin_full_view(tmp_path, monkeypatch):
    from database import get_db
    from security import hash_password

    db_file = tmp_path / "lb_privacy.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=eng)
    orig_engine = database.engine
    database.engine = eng
    try:
        database.init_db()
        db = Session()
        try:
            db.add_all([
                User(login_id="LB_ADM", name="Admin", role="admin", password_hash=hash_password("Pass!12345")),
                User(login_id="LB_W1", name="Water One", role="officer", department="Water Supply", password_hash=hash_password("Pass!12345")),
                User(login_id="LB_R1", name="Road Solo", role="officer", department="Public Works", password_hash=hash_password("Pass!12345")),
                User(login_id="LB_S1", name="San One", role="officer", department="Sanitation", password_hash=hash_password("Pass!12345")),
                User(login_id="LB_S2", name="San Two", role="officer", department="Sanitation", password_hash=hash_password("Pass!12345")),
            ])
            db.commit()
        finally:
            db.close()

        def _override_db():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = _override_db
        with TestClient(app) as client:
            tok_adm = client.post("/api/auth/login", json={"login_id": "LB_ADM", "password": "Pass!12345"}).json()["token"]
            tok_w1 = client.post("/api/auth/login", json={"login_id": "LB_W1", "password": "Pass!12345"}).json()["token"]

            r_adm = client.get("/api/staff/leaderboard?period=month", headers={"Authorization": f"Bearer {tok_adm}"})
            assert r_adm.status_code == 200
            adm_rows = r_adm.json()
            assert isinstance(adm_rows, list)
            assert {r["login_id"] for r in adm_rows} == {"LB_W1", "LB_R1", "LB_S1", "LB_S2"}

            r_off = client.get("/api/staff/leaderboard?period=month", headers={"Authorization": f"Bearer {tok_w1}"})
            assert r_off.status_code == 200
            body = r_off.json()
            assert body["scope"] == "officer"
            assert body["mine"]["login_id"] == "LB_W1"
            dept_names = {d["department"] for d in body["departments"]}
            # Own department included; multi-officer peer department aggregated; solo peer dept hidden.
            assert dept_names == {"Water Supply", "Sanitation"}
            assert "Public Works" not in dept_names
            blob = json.dumps(body)
            for peer in ("LB_R1", "Road Solo", "LB_S1", "San One", "LB_S2", "San Two"):
                assert peer not in blob
    finally:
        app.dependency_overrides.clear()
        database.engine = orig_engine
        eng.dispose()

