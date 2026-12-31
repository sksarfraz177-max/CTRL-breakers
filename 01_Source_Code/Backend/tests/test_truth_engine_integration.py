"""Phase 4 integration tests: Resolution Truth Engine API, RBAC, independence, snapshots, and atomicity."""
import atexit
import io
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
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
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402
from sqlalchemy.orm import Session as OrmSession, sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Audit, Complaint, Evidence, Feedback, OtpToken, TruthAssessment, User  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import evidence, truth_service  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


def _jpg(color: str) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (640, 480), color).save(b, "JPEG")
    return b.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{tmp_path}/t4_int.db", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    had_prev = database.get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(database.get_db)
    monkeypatch.setattr(evidence, "ROOT", tmp_path / "uploads")
    _hits.clear()
    try:
        database.Base.metadata.create_all(bind=eng)
        app.dependency_overrides[database.get_db] = override_get_db
        db = TestingSession()
        try:
            db.add_all([
                User(login_id="T4_ADM", name="Admin", role="admin", password_hash=hash_password("password123")),
                User(login_id="T4_VER", name="Verifier", role="verifier", password_hash=hash_password("password123")),
                User(login_id="T4_OFF1", name="Water Off 1", role="officer", department="Water Supply", password_hash=hash_password("password123")),
                User(login_id="T4_OFF2", name="Water Off 2", role="officer", department="Water Supply", password_hash=hash_password("password123")),
            ])
            db.commit()
            ids = {u.login_id: u.id for u in db.query(User).all()}
        finally:
            db.close()
        with TestClient(app) as client:
            toks = {}
            for k, lid in (("adm", "T4_ADM"), ("ver", "T4_VER"), ("off1", "T4_OFF1"), ("off2", "T4_OFF2")):
                t = client.post("/api/auth/login", json={"login_id": lid, "password": "password123"}).json()["token"]
                toks[k] = {"Authorization": f"Bearer {t}"}
            yield client, toks, ids, TestingSession
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        eng.dispose()


def _submit(client: TestClient, phone: str, body: dict):
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    tok = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"}).json()["otp_token"]
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={"latitude": 18.559, "longitude": 73.786, "gps_accuracy": 15.0, "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(), **body, "otp_token": tok})
    assert r.status_code == 200, r.text
    return r.json()


def _otp_for(client: TestClient, phone: str, purpose: str) -> str:
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    return client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": purpose}).json()["otp_token"]


def test_full_lifecycle_snapshots_pre_reopen_preservation_privacy_and_rbac(env, monkeypatch):
    client, toks, ids, TestingSession = env
    gps = {"latitude": 19.15, "longitude": 77.31, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}

    # 1. Complaint #1 assigned to OFF1, clean before+after, submitted, reviewed (approve), feedback (1 star), reopened.
    c1 = _submit(client, "9876543210", {
        "title": "Water pipe leak Gate 2",
        "description": "Main water pipe leaking badly near Gate 2 on MG Road",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
        "address": "Secret House 99",
        "latitude": 19.15,
        "longitude": 77.31,
    })
    ref1 = c1["ref"]
    db = TestingSession()
    c_row = db.get(Complaint, int(ref1.removeprefix("GRV-")) - 1000)
    c_row.sensitive = True
    c_row.human_reviewed = True
    c_row.status = "Pending Verification"
    db.commit()
    db.close()
    assert client.post(f"/api/verifier/{ref1}/inspect", json={"result": "genuine", "text": "Confirmed leak"}, headers=toks["ver"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{ref1}/assign", json={"officer_id": ids["T4_OFF1"]}, headers=toks["adm"]).status_code == 200
    assert client.post(f"/api/officer/{ref1}/start", headers=toks["off1"]).status_code == 200
    assert client.post(f"/api/officer/{ref1}/evidence", data={**gps, "kind": "before"}, files={"photo": ("b.jpg", _jpg("brown"), "image/jpeg")}, headers=toks["off1"]).status_code == 200
    assert client.post(f"/api/officer/{ref1}/evidence", data={**gps, "kind": "after"}, files={"photo": ("a.jpg", _jpg("navy"), "image/jpeg")}, headers=toks["off1"]).status_code == 200
    assert client.post(f"/api/officer/{ref1}/submit", json={"text": "Replaced broken water pipe joint and sealed leak"}, headers=toks["off1"]).status_code == 200

    # Check live Truth API & RBAC.
    assert client.get(f"/api/staff/complaints/{ref1}/truth").status_code == 401
    assert client.get(f"/api/staff/complaints/{ref1}/truth", headers=toks["off2"]).status_code == 404  # peer officer blocked!
    assert client.post(f"/api/staff/complaints/{ref1}/truth/assess", headers=toks["off1"]).status_code == 403
    assert client.get("/api/admin/truth/summary", headers=toks["off1"]).status_code == 403
    assert client.get("/api/admin/truth/summary", headers=toks["ver"]).status_code == 403

    t_sub = client.get(f"/api/staff/complaints/{ref1}/truth", headers=toks["off1"]).json()
    assert t_sub["assessment_status"] == "supported_pending_verification"
    assert t_sub["auto_action_taken"] is False
    assert [s["trigger"] for s in t_sub["snapshots"]] == ["submit", "evidence_added", "evidence_added"]

    # Verifier approves with high quality=5 -> moves to Pending Admin Approval;
    # Admin final approval transitions the complaint to Resolved.
    assert client.post(f"/api/verifier/{ref1}/review", json={"approve": True, "quality": 5, "text": "Clean repair"}, headers=toks["ver"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{ref1}/decide", json={"action": "final_approve", "text": "Final admin approval"}, headers=toks["adm"]).status_code == 200
    # Manual Truth assess must NOT mutate complaint fields.
    manual = client.post(f"/api/staff/complaints/{ref1}/truth/assess", headers=toks["ver"])
    assert manual.status_code == 200
    d1 = client.get(f"/api/staff/complaints/{ref1}", headers=toks["adm"]).json()
    assert d1["status"] == "Resolved" and d1["quality"] == 5 and d1["visible"] is False

    # Citizen gives negative feedback (1 star) -> triggers HIGH contradiction!
    assert client.post("/api/complaints/feedback", json={"complaint_id": ref1, "tracking_code": c1["tracking_code"], "rating": 1, "comment": "Still leaking badly"}).status_code == 200
    t_fb = client.get(f"/api/staff/complaints/{ref1}/truth", headers=toks["ver"]).json()
    assert t_fb["assessment_status"] == "contradictory_needs_review"
    assert "verifier_high_vs_citizen_low" in {x["code"] for x in t_fb["contradictions"]}

    # Admin summary shows contradictory ref.
    asum = client.get("/api/admin/truth/summary", headers=toks["adm"]).json()
    assert asum["total_assessed"] == 1
    assert ref1 in [x["ref"] for x in asum["contradictory_refs"]]

    # Citizen reopens -> MUST capture pre_reopen snapshot WITH rating=1 BEFORE Feedback is deleted!
    assert client.post("/api/complaints/reopen", json={"complaint_id": ref1, "tracking_code": c1["tracking_code"], "reason": "Pipe still dripping"}).status_code == 200
    db = TestingSession()
    try:
        assert db.query(Feedback).filter_by(complaint_id=1).first() is None  # existing delete preserved!
        snaps = db.query(TruthAssessment).filter_by(complaint_id=1).order_by(TruthAssessment.id.asc()).all()
        triggers = [s.trigger for s in snaps]
        assert triggers == [
            "evidence_added",
            "evidence_added",
            "submit",
            "review",
            "admin_decision",
            "manual",
            "feedback",
            "pre_reopen",
            "reopen",
        ], triggers
        pre = next(s for s in snaps if s.trigger == "pre_reopen")
        assert pre.snapshot["citizen_feedback_status"]["rating"] == 1
        assert pre.snapshot["citizen_feedback_status"]["feedback_status"] == "negative"
        post = next(s for s in snaps if s.trigger == "reopen")
        assert post.snapshot["citizen_feedback_status"]["feedback_status"] == "unavailable_lost_on_reopen"
        assert post.snapshot["citizen_feedback_status"]["rating"] is None

        # ZERO PII / raw text / GPS / paths / hashes persisted inside ANY snapshot or Audit!
        all_ev = db.query(Evidence).all()
        blob = json.dumps([s.snapshot for s in snaps]) + json.dumps([a.detail for a in db.query(Audit).filter_by(action="truth_assessed").all()])
        for forbidden in ("9876543210", "Secret House 99", "Still leaking badly", "Pipe still dripping", "Replaced broken water pipe", "19.15", "77.31", all_ev[0].sha256, all_ev[0].path):
            assert forbidden not in blob
    finally:
        db.close()

    # 2. Officer isolation in pattern_context: complaint #2 at same location assigned to OFF2.
    c2 = _submit(client, "9876543211", {
        "title": "Water leak Gate 2 peer",
        "description": "Water pipe leaking near Gate 2 on MG Road",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
    })
    ref2 = c2["ref"]
    assert client.post(f"/api/admin/complaints/{ref2}/assign", json={"officer_id": ids["T4_OFF2"]}, headers=toks["adm"]).status_code == 200
    t_off1 = client.get(f"/api/staff/complaints/{ref1}/truth", headers=toks["off1"]).json()
    t_adm1 = client.get(f"/api/staff/complaints/{ref1}/truth", headers=toks["adm"]).json()
    # OFF1's pattern_context counts ONLY OFF1's own complaint (1), NOT OFF2's complaint (2)!
    assert t_off1["citizen_feedback_status"]["pattern_context"]["complaint_count"] == 1
    assert t_adm1["citizen_feedback_status"]["pattern_context"]["complaint_count"] == 2

    # 3. Sensitive unreviewed complaint restrictions.
    c3 = _submit(client, "9876543212", {
        "title": "Secret bribe demand",
        "description": "Officer demanded a bribe for water connection",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
    })
    ref3 = c3["ref"]
    assert client.get(f"/api/staff/complaints/{ref3}/truth", headers=toks["off1"]).status_code == 404
    assert client.post(f"/api/staff/complaints/{ref3}/truth/assess", headers=toks["ver"]).status_code == 409
    assert client.post(f"/api/staff/complaints/{ref3}/truth/assess", headers=toks["adm"]).status_code == 409
    t_sens = client.get(f"/api/staff/complaints/{ref3}/truth", headers=toks["adm"]).json()
    assert t_sens["assessment_status"] == "blocked_human_review" and t_sens["snapshots"] == []
    # Admin review_ok unlocks and records admin_decision snapshot.
    assert client.post(f"/api/admin/complaints/{ref3}/decide", json={"action": "review_ok", "text": "Reviewed by admin"}, headers=toks["adm"]).status_code == 200
    t_sens_ok = client.get(f"/api/staff/complaints/{ref3}/truth", headers=toks["adm"]).json()
    assert t_sens_ok["assessment_status"] != "blocked_human_review"
    assert any(s["trigger"] == "admin_decision" for s in t_sens_ok["snapshots"])

    # 4. Public / citizen endpoints leak zero Truth Assessment data.
    assert client.post("/api/admin/visibility", json={"ids": [1], "visible": True}, headers=toks["adm"]).status_code == 200
    pub = client.get("/api/public/complaints").json()
    trk = client.post("/api/complaints/track", json={"complaint_id": ref1, "tracking_code": c1["tracking_code"]}).json()
    for obj in (pub[0], trk):
        for forbidden in ("assessment_status", "contradictions", "basis_level", "epistemic_breakdown", "truth_assessments"):
            assert forbidden not in obj

    # 5. OperationalError on POST /truth/assess rolls back safely and returns 503 database_error.
    def boom(*_a, **_kw):
        raise OperationalError("stmt", {}, Exception("database is locked"))

    monkeypatch.setattr(truth_service, "record_snapshot", boom)
    err_r = client.post(f"/api/staff/complaints/{ref1}/truth/assess", headers=toks["adm"])
    assert err_r.status_code == 503 and err_r.json()["detail"] == "database_error"


def test_historical_assignee_cannot_verify_after_role_change_or_reassignment(env):
    client, toks, ids, TestingSession = env
    gps = {"latitude": 19.15, "longitude": 77.31, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    c = _submit(client, "9876543220", {
        "title": "Water leak reassignment",
        "description": "Main water pipe leaking on MG Road near Gate 2",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
    })
    refc = c["ref"]
    db = TestingSession()
    c_row = db.get(Complaint, int(refc.removeprefix("GRV-")) - 1000)
    c_row.sensitive = True
    c_row.human_reviewed = True
    c_row.status = "Pending Verification"
    db.commit()
    db.close()
    assert client.post(f"/api/verifier/{refc}/inspect", json={"result": "genuine", "text": "Confirmed"}, headers=toks["ver"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{refc}/assign", json={"officer_id": ids["T4_OFF1"]}, headers=toks["adm"]).status_code == 200
    assert client.post(f"/api/officer/{refc}/start", headers=toks["off1"]).status_code == 200
    assert client.post(f"/api/officer/{refc}/evidence", data={**gps, "kind": "before"}, files={"photo": ("b.jpg", _jpg("olive"), "image/jpeg")}, headers=toks["off1"]).status_code == 200
    # Reassign to OFF2, who starts, finishes and submits.
    assert client.post(f"/api/admin/complaints/{refc}/assign", json={"officer_id": ids["T4_OFF2"]}, headers=toks["adm"]).status_code == 200
    assert client.post(f"/api/officer/{refc}/start", headers=toks["off2"]).status_code == 200
    assert client.post(f"/api/officer/{refc}/evidence", data={**gps, "kind": "after"}, files={"photo": ("a.jpg", _jpg("coral"), "image/jpeg")}, headers=toks["off2"]).status_code == 200
    assert client.post(f"/api/officer/{refc}/submit", json={"text": "Sealed broken water pipe joint"}, headers=toks["off2"]).status_code == 200

    # Simulate OFF1 becoming a verifier -> MUST still be blocked with 403 because OFF1 was historically assigned & uploaded before photo!
    db = TestingSession()
    try:
        u = db.get(User, ids["T4_OFF1"])
        u.role = "verifier"
        u.token_version += 1
        db.commit()
    finally:
        db.close()
    t_off1_ver = client.post("/api/auth/login", json={"login_id": "T4_OFF1", "password": "password123"}).json()["token"]
    r_blk = client.post(f"/api/verifier/{refc}/review", json={"approve": True, "quality": 5, "text": "Self review"}, headers={"Authorization": f"Bearer {t_off1_ver}"})
    assert r_blk.status_code == 403


def test_feedback_and_reopen_commit_failure_rolls_back_otp_and_snapshots(env, monkeypatch):
    client, toks, ids, TestingSession = env
    gps = {"latitude": 19.15, "longitude": 77.31, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    c = _submit(client, "9876543230", {
        "title": "Water leak rollback check",
        "description": "Main water pipe leaking on MG Road near Gate 2",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
    })
    refc = c["ref"]
    db = TestingSession()
    c_row = db.get(Complaint, int(refc.removeprefix("GRV-")) - 1000)
    c_row.sensitive = True
    c_row.human_reviewed = True
    c_row.status = "Pending Verification"
    db.commit()
    db.close()
    assert client.post(f"/api/verifier/{refc}/inspect", json={"result": "genuine", "text": "Confirmed"}, headers=toks["ver"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{refc}/assign", json={"officer_id": ids["T4_OFF1"]}, headers=toks["adm"]).status_code == 200
    assert client.post(f"/api/officer/{refc}/start", headers=toks["off1"]).status_code == 200
    assert client.post(f"/api/officer/{refc}/evidence", data={**gps, "kind": "after"}, files={"photo": ("a.jpg", _jpg("purple"), "image/jpeg")}, headers=toks["off1"]).status_code == 200
    assert client.post(f"/api/officer/{refc}/submit", json={"text": "Fixed water pipe leakage"}, headers=toks["off1"]).status_code == 200
    assert client.post(f"/api/verifier/{refc}/review", json={"approve": True, "quality": 4, "text": "Approved"}, headers=toks["ver"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{refc}/decide", json={"action": "final_approve", "text": "Final admin approval"}, headers=toks["adm"]).status_code == 200

    fb_tok = _otp_for(client, "9876543230", "feedback")
    real_commit = OrmSession.commit

    def fail_ta_commit(self):
        if any(isinstance(obj, TruthAssessment) for obj in self.new):
            raise OperationalError("COMMIT", {}, Exception("database is locked"))
        return real_commit(self)

    monkeypatch.setattr(OrmSession, "commit", fail_ta_commit)
    r_fb = client.post("/api/complaints/feedback", json={"complaint_id": refc, "otp_token": fb_tok, "rating": 2, "comment": "Bad"})
    assert r_fb.status_code == 404
    db = TestingSession()
    try:
        assert db.query(Feedback).count() == 0
        assert db.query(OtpToken).filter_by(purpose="feedback", consumed=False).count() == 1
        assert db.query(TruthAssessment).filter_by(trigger="feedback").count() == 0
    finally:
        db.close()

    # Now succeed feedback, then fail reopen commit -> Feedback & OTP & snapshots must ALL roll back!
    monkeypatch.setattr(OrmSession, "commit", real_commit)
    assert client.post("/api/complaints/feedback", json={"complaint_id": refc, "otp_token": fb_tok, "rating": 2, "comment": "Bad"}).status_code == 200

    re_tok = _otp_for(client, "9876543230", "reopen")
    monkeypatch.setattr(OrmSession, "commit", fail_ta_commit)
    r_re = client.post("/api/complaints/reopen", json={"complaint_id": refc, "otp_token": re_tok, "reason": "Still leaking badly"})
    assert r_re.status_code == 404
    db = TestingSession()
    try:
        assert db.get(Complaint, 1).status == "Resolved"
        assert db.query(Feedback).count() == 1
        assert db.query(OtpToken).filter_by(purpose="reopen", consumed=False).count() == 1
        assert db.query(TruthAssessment).filter(TruthAssessment.trigger.in_(["pre_reopen", "reopen"])).count() == 0
    finally:
        db.close()
