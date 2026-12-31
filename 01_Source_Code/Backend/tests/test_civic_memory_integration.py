"""Phase 4 + Audit Remediation integration tests: Civic Memory workflow, RBAC, privacy, and endpoints."""
import atexit
import io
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
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, ComplaintLink, User  # noqa: E402
from security import _hits, hash_password
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402
from services import civic_memory, evidence  # noqa: E402


def _jpg(color: str) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (640, 480), color).save(b, "JPEG")
    return b.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{tmp_path}/cm_int.db", connect_args={"check_same_thread": False})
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
                User(login_id="CMI_ADM", name="Admin", role="admin", password_hash=hash_password("password123")),
                User(login_id="CMI_VER", name="Verifier", role="verifier", password_hash=hash_password("password123")),
                User(login_id="CMI_OFF_W", name="Water Off 1", role="officer", department="Water Supply", password_hash=hash_password("password123")),
                User(login_id="CMI_OFF_W2", name="Water Off 2", role="officer", department="Water Supply", password_hash=hash_password("password123")),
                User(login_id="CMI_OFF_R", name="Roads Off", role="officer", department="Public Works", password_hash=hash_password("password123")),
            ])
            db.commit()
            off_w_id = db.query(User).filter_by(login_id="CMI_OFF_W").first().id
            off_w2_id = db.query(User).filter_by(login_id="CMI_OFF_W2").first().id
        finally:
            db.close()
        with TestClient(app) as client:
            toks = {}
            for k, lid in (("adm", "CMI_ADM"), ("ver", "CMI_VER"), ("off_w", "CMI_OFF_W"), ("off_w2", "CMI_OFF_W2"), ("off_r", "CMI_OFF_R")):
                t = client.post("/api/auth/login", json={"login_id": lid, "password": "password123"}).json()["token"]
                toks[k] = {"Authorization": f"Bearer {t}"}
            yield client, toks, off_w_id, off_w2_id, TestingSession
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


def test_end_to_end_duplicate_recurrence_reopen_rbac_review_ok_and_privacy(env, monkeypatch):
    client, toks, off_w_id, off_w2_id, TestingSession = env

    # 1. Submit and resolve complaint #1 (Water pipe leak at MG Road / Gate 2 / Ward 4), assigned to OFF_W.
    c1 = _submit(client, "9876543210", {
        "title": "Water pipe leak at Gate 2",
        "description": "Main water pipe leaking near Gate 2 on MG Road",
        "language": "en",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
    })
    ref1 = c1["ref"]
    assert client.post(f"/api/admin/complaints/{ref1}/assign", json={"officer_id": off_w_id}, headers=toks["adm"]).status_code == 200
    assert client.post(f"/api/officer/{ref1}/start", headers=toks["off_w"]).status_code == 200
    gps = {"latitude": 19.15, "longitude": 77.31, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/officer/{ref1}/evidence", data={**gps, "kind": "after"}, files={"photo": ("a.jpg", _jpg("navy"), "image/jpeg")}, headers=toks["off_w"]).status_code == 200
    assert client.post(f"/api/officer/{ref1}/submit", json={"text": "Sealed leaking water pipe joint"}, headers=toks["off_w"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{ref1}/decide", json={"action": "final_approve", "text": "Admin approved closure"}, headers=toks["adm"]).status_code == 200
    assert client.post("/api/complaints/feedback", json={"complaint_id": ref1, "tracking_code": c1["tracking_code"], "rating": 2, "comment": "Weak repair"}).status_code == 200

    # 2. Submit complaint #2 in Marathi at same location -> must link as RECURRENCE, NOT duplicate!
    c2 = _submit(client, "9876543211", {
        "title": "पुन्हा पाणी गळती",
        "description": "आमच्या भागात पाणी गळत आहे",
        "language": "mr",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
    })
    ref2 = c2["ref"]
    # AI intake already set non-sensitive c2 to Verified; assign to OFF_W2 to test cross-officer isolation.
    assert client.post(f"/api/admin/complaints/{ref2}/assign", json={"officer_id": off_w2_id}, headers=toks["adm"]).status_code == 200

    # 3. Submit complaint #3 (active while #2 is open) -> active duplicate (#2) AND recurrence (#1).
    c3 = _submit(client, "9876543212", {
        "title": "Pipe leaking again on MG Rd",
        "description": "Water pipe leaking badly near Gate 2 on MG Rd",
        "language": "en",
        "area": "Shivaji Nagar",
        "street": "MG Rd",
        "landmark": "Gate 2",
        "ward": "Ward 4",
    })
    ref3 = c3["ref"]

    # 4. Submit an unreviewed sensitive complaint at same location -> must be EXCLUDED from Civic Memory.
    c4 = _submit(client, "9876543213", {
        "title": "Secret bribe demand",
        "description": "Officer demanded a bribe for fixing water pipe at Gate 2",
        "language": "en",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
    })
    ref4 = c4["ref"]

    db = TestingSession()
    try:
        r2 = db.get(Complaint, 2)
        assert r2.recurrence_of == 1 and r2.relation_type == "recurrence" and r2.duplicate_of is None
        r3 = db.get(Complaint, 3)
        assert r3.duplicate_of == 2 and r3.recurrence_of == 1 and r3.relation_type == "recurrence"
        link_types = {(lnk.complaint_id, lnk.related_complaint_id, lnk.link_type) for lnk in db.query(ComplaintLink).all()}
        assert (2, 1, "recurrence") in link_types
        assert (3, 2, "duplicate") in link_types
        assert (3, 1, "recurrence") in link_types
        assert db.query(ComplaintLink).filter((ComplaintLink.complaint_id == 4) | (ComplaintLink.related_complaint_id == 4)).count() == 0
    finally:
        db.close()

    # 5. Reopen original complaint #1 -> relation_type becomes "reopened" (distinct from new recurrence #2).
    assert client.post("/api/complaints/reopen", json={"complaint_id": ref1, "tracking_code": c1["tracking_code"], "reason": "Still leaking"}).status_code == 200
    d1 = client.get(f"/api/staff/complaints/{ref1}", headers=toks["adm"]).json()
    assert d1["relation_type"] == "reopened" and d1["reopen_count"] == 1

    # Also resolve and reopen recurrence c2 -> must PRESERVE relation_type == "recurrence" and increment reopen_count!
    assert client.post(f"/api/officer/{ref2}/start", headers=toks["off_w2"]).status_code == 200
    gps2 = {"latitude": 19.15, "longitude": 77.31, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/officer/{ref2}/evidence", data={**gps2, "kind": "after"}, files={"photo": ("b.jpg", _jpg("teal"), "image/jpeg")}, headers=toks["off_w2"]).status_code == 200
    assert client.post(f"/api/officer/{ref2}/submit", json={"text": "Replaced water pipe clamp"}, headers=toks["off_w2"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{ref2}/decide", json={"action": "final_approve", "text": "Admin approved closure"}, headers=toks["adm"]).status_code == 200
    assert client.post("/api/complaints/reopen", json={"complaint_id": ref2, "tracking_code": c2["tracking_code"], "reason": "Leaked again"}).status_code == 200
    d2 = client.get(f"/api/staff/complaints/{ref2}", headers=toks["adm"]).json()
    assert d2["relation_type"] == "recurrence" and d2["reopen_count"] == 1

    # 6. Memory summary endpoints & strict RBAC.
    assert client.get("/api/staff/memory/summary").status_code == 401
    # Explicit verifier policy: 403 on summary & pattern detail endpoints.
    assert client.get("/api/staff/memory/summary", headers=toks["ver"]).status_code == 403

    adm_mem = client.get("/api/staff/memory/summary", headers=toks["adm"]).json()
    assert adm_mem["estimate_type"] == "historical_heuristic"
    assert adm_mem["stats"]["total_patterns"] == 1
    assert adm_mem["stats"]["reopened_patterns"] == 1
    assert adm_mem["recurring_locations"][0]["complaint_count"] == 3  # sensitive #4 excluded!
    assert adm_mem["recurring_locations"][0]["recurred_after_resolution_count"] == 2
    assert adm_mem["recurring_locations"][0]["reopen_count"] == 2
    assert adm_mem["recommendations"][0]["action_key"] == "rec_water_leakage"

    pid = adm_mem["recurring_locations"][0]["id"]
    assert client.get(f"/api/staff/memory/patterns/{pid}", headers=toks["ver"]).status_code == 403

    # Pattern detail recovers pre-reopen resolved_at from StatusHistory and flags lost feedback honestly.
    pdet = client.get(f"/api/staff/memory/patterns/{pid}", headers=toks["adm"]).json()
    assert len(pdet["history"]) == 3
    h1 = next(x for x in pdet["history"] if x["ref"] == ref1)
    assert h1["feedback_lost_on_reopen"] is True and h1["feedback_rating"] is None
    assert h1["resolved_at"] is not None

    # Officer scoping (strict officer_id == user.id, NOT department!):
    off_w_mem = client.get("/api/staff/memory/summary", headers=toks["off_w"]).json()
    assert off_w_mem["stats"]["total_patterns"] == 1
    # OFF_W only sees ref1 (NOT ref2 assigned to OFF_W2, NOT unassigned ref3!).
    off_w_pdet = client.get(f"/api/staff/memory/patterns/{pid}", headers=toks["off_w"]).json()
    assert [x["ref"] for x in off_w_pdet["history"]] == [ref1]

    # Admin completes human review on sensitive complaint #4 -> Civic Memory MUST refresh immediately!
    assert client.post(f"/api/admin/complaints/{ref4}/decide", json={"action": "review_ok", "text": "Reviewed by admin"}, headers=toks["adm"]).status_code == 200
    adm_mem_after = client.get("/api/staff/memory/summary", headers=toks["adm"]).json()
    assert adm_mem_after["recurring_locations"][0]["complaint_count"] == 4
    # Assign reviewed sensitive complaint #4 to OFF_W2 -> OFF_W STILL cannot see it!
    assert client.post(f"/api/verifier/{ref4}/inspect", json={"result": "genuine", "text": "Verified"}, headers=toks["ver"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{ref4}/assign", json={"officer_id": off_w2_id}, headers=toks["adm"]).status_code == 200
    off_w_pdet_after = client.get(f"/api/staff/memory/patterns/{pid}", headers=toks["off_w"]).json()
    assert [x["ref"] for x in off_w_pdet_after["history"]] == [ref1]
    assert ref4 not in [x["ref"] for x in off_w_pdet_after["history"]]
    off_w2_pdet = client.get(f"/api/staff/memory/patterns/{pid}", headers=toks["off_w2"]).json()
    assert sorted(x["ref"] for x in off_w2_pdet["history"]) == sorted([ref2, ref4])

    # Roads officer sees 0 patterns and gets 404 on pattern detail.
    assert client.get("/api/staff/memory/summary", headers=toks["off_r"]).json()["stats"]["total_patterns"] == 0
    assert client.get(f"/api/staff/memory/patterns/{pid}", headers=toks["off_r"]).status_code == 404

    # Per-complaint memory endpoint: admin sees linked eligible items; verifier blocked on non-sensitive; owning officer sees only own!
    cm3_adm = client.get(f"/api/staff/complaints/{ref3}/memory", headers=toks["adm"]).json()
    assert [x["ref"] for x in cm3_adm["duplicates"]] == [ref2]
    assert [x["ref"] for x in cm3_adm["recurrences"]] == [ref1]
    assert client.get(f"/api/staff/complaints/{ref3}/memory", headers=toks["ver"]).status_code == 404
    # Assign ref3 to OFF_W -> OFF_W sees ref1 (own) as recurrence, NOT ref2 (OFF_W2's)!
    assert client.post(f"/api/admin/complaints/{ref3}/assign", json={"officer_id": off_w_id}, headers=toks["adm"]).status_code == 200
    cm3_w1 = client.get(f"/api/staff/complaints/{ref3}/memory", headers=toks["off_w"]).json()
    assert [x["ref"] for x in cm3_w1["recurrences"]] == [ref1]
    assert cm3_w1["duplicates"] == []

    # Rebuild endpoint is Admin-only and handles OperationalError safely with HTTP 503.
    assert client.post("/api/admin/memory/rebuild", headers=toks["off_w"]).status_code == 403
    assert client.post("/api/admin/memory/rebuild", headers=toks["ver"]).status_code == 403
    reb = client.post("/api/admin/memory/rebuild", headers=toks["adm"])
    assert reb.status_code == 200 and reb.json()["patterns"] == 1

    def boom(_db):
        raise OperationalError("stmt", {}, Exception("database is locked"))

    monkeypatch.setattr(civic_memory, "refresh_patterns", boom)
    reb_err = client.post("/api/admin/memory/rebuild", headers=toks["adm"])
    assert reb_err.status_code == 503 and reb_err.json()["detail"] == "database_error"

    # Public feed leaks zero memory/location fields.
    assert client.post("/api/admin/visibility", json={"ids": [2], "visible": True}, headers=toks["adm"]).status_code == 200
    pub = client.get("/api/public/complaints").json()
    for p_row in pub:
        for forbidden in ("recurrence_of", "relation_type", "street", "landmark", "ward", "address", "location_key"):
            assert forbidden not in p_row
