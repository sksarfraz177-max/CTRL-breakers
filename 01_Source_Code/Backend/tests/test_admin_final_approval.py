"""Tests for Option A: Strict Admin Final Approval Gate & Gap 2 Hardening."""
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
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/gate_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-admin-final-approval")
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Audit, Complaint, Notification, StatusHistory, User  # noqa: E402
from security import _hits, hash_password
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402


def _jpg(color: str) -> tuple:
    b = io.BytesIO()
    Image.new("RGB", (600, 400), color).save(b, "JPEG")
    return ("p.jpg", b.getvalue(), "image/jpeg")


def _gps() -> dict:
    return {
        "latitude": 18.5590,
        "longitude": 73.7868,
        "gps_accuracy": 10.0,
        "gps_captured_at": datetime.now(timezone.utc).isoformat(),
    }


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/gate.db", connect_args={"check_same_thread": False})
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    had_prev = database.get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(database.get_db)
    _hits.clear()
    try:
        database.Base.metadata.create_all(bind=engine)
        app.dependency_overrides[database.get_db] = override_get_db
        with TestClient(app) as client:
            db = Session()
            adm = User(login_id="GATE_ADM", name="Admin", role="admin", password_hash=hash_password("password123"))
            ver = User(login_id="GATE_VER", name="Verifier", role="verifier", password_hash=hash_password("password123"))
            off = User(login_id="GATE_OFF", name="Officer", role="officer", department="Water Supply", password_hash=hash_password("password123"))
            db.add_all([adm, ver, off])
            db.commit()
            ids = {"adm": adm.id, "ver": ver.id, "off": off.id}
            db.close()
            yield client, Session, ids
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        engine.dispose()


def _hdr(client: TestClient, login_id: str) -> dict:
    tok = client.post("/api/auth/login", json={"login_id": login_id, "password": "password123"}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def _create_to_under_verification(client: TestClient, Session, adm: dict, ver: dict, off: dict, off_id: int, phone: str) -> tuple[str, int]:
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    otp_tok = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"}).json()["otp_token"]
    made = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={
        "title": "Water main leakage",
        "description": "Heavy drinking water pipe leak outside gate for two days.",
        "language": "en",
        "area": "Shivajinagar",
        "otp_token": otp_tok,
        **_gps(),
    }).json()
    cref = made["ref"]
    cid = int(cref.removeprefix("GRV-")) - 1000
    # Mark complaint sensitive+reviewed so the mandatory human verifier loop is exercised end-to-end.
    db = Session()
    c = db.get(Complaint, cid)
    c.sensitive = True
    c.human_reviewed = True
    c.status = "Pending Verification"
    db.commit()
    db.close()
    assert client.post(f"/api/verifier/{cref}/inspect", json={"result": "genuine", "text": "Confirmed leak"}, headers=ver).status_code == 200
    assert client.post(f"/api/admin/complaints/{cref}/assign", json={"officer_id": off_id}, headers=adm).status_code == 200
    assert client.post(f"/api/officer/{cref}/start", headers=off).status_code == 200
    form = {"kind": "after", "latitude": 18.5591, "longitude": 73.7869, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/officer/{cref}/evidence", data=form, files={"photo": _jpg("teal")}, headers=off).status_code == 200
    assert client.post(f"/api/officer/{cref}/submit", json={"text": "Sealed joint and tested pressure"}, headers=off).status_code == 200
    return cref, cid


def test_verifier_approval_waits_for_admin_final_approval_and_notifies(env):
    client, Session, ids = env
    adm, ver, off = _hdr(client, "GATE_ADM"), _hdr(client, "GATE_VER"), _hdr(client, "GATE_OFF")
    cref, cid = _create_to_under_verification(client, Session, adm, ver, off, ids["off"], "9812345670")

    # Verifier approves -> Pending Admin Approval (NOT Resolved)
    r = client.post(f"/api/verifier/{cref}/review", json={"approve": True, "quality": 4, "text": "Verified on site"}, headers=ver)
    assert r.status_code == 200
    d = client.get(f"/api/staff/complaints/{cref}", headers=adm).json()
    assert d["status"] == "Pending Admin Approval"
    assert d["resolved_at"] is None
    assert d["quality"] == 4

    # Admin notified; officer NOT notified of final resolution yet
    adm_notes = [n["key"] for n in client.get("/api/staff/notifications", headers=adm).json()]
    off_notes = [n["key"] for n in client.get("/api/staff/notifications", headers=off).json()]
    assert "n_admin_approval" in adm_notes
    assert "n_approved" not in off_notes

    # RBAC: non-admins cannot final-approve
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "final_approve", "text": "Try approve"}, headers=ver).status_code == 403
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "final_approve", "text": "Try approve"}, headers=off).status_code == 403

    # Reason is mandatory (>= 5 chars)
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "final_approve", "text": "ok"}, headers=adm).status_code == 422

    # Gap 2: public_photos is never persisted before Resolved
    assert client.post("/api/admin/visibility", json={"ids": [cid], "visible": True, "public_photos": True, "public_note": "Preview"}, headers=adm).status_code == 200
    assert client.get(f"/api/staff/complaints/{cref}", headers=adm).json()["public_photos"] is False

    # Admin final approval -> Resolved + officer notification + audit
    f = client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "final_approve", "text": "Final check passed"}, headers=adm)
    assert f.status_code == 200
    d_after = client.get(f"/api/staff/complaints/{cref}", headers=adm).json()
    assert d_after["status"] == "Resolved"
    assert d_after["resolved_at"] is not None
    assert "n_approved" in [n["key"] for n in client.get("/api/staff/notifications", headers=off).json()]

    # Now public_photos CAN be persisted
    assert client.post("/api/admin/visibility", json={"ids": [cid], "visible": True, "public_photos": True, "public_note": "Done"}, headers=adm).status_code == 200
    assert client.get(f"/api/staff/complaints/{cref}", headers=adm).json()["public_photos"] is True

    db = Session()
    actions = {a.action for a in db.query(Audit).filter_by(target=cref).all()}
    assert "verifier_approved_pending_admin" in actions
    assert "admin_final_approved" in actions
    db.close()


def test_verifier_rejection_notifies_admin_and_admin_rework_reinspect_flows(env):
    client, Session, ids = env
    adm, ver, off = _hdr(client, "GATE_ADM"), _hdr(client, "GATE_VER"), _hdr(client, "GATE_OFF")
    cref, _ = _create_to_under_verification(client, Session, adm, ver, off, ids["off"], "9812345671")

    # Verifier rejects -> In Progress, notifies BOTH officer and Admin
    rej = client.post(f"/api/verifier/{cref}/review", json={"approve": False, "text": "Still leaking"}, headers=ver)
    assert rej.status_code == 200
    assert "n_verifier_rejected" in [n["key"] for n in client.get("/api/staff/notifications", headers=adm).json()]
    assert "n_rejected" in [n["key"] for n in client.get("/api/staff/notifications", headers=off).json()]

    # Re-submit fresh photo -> approve to Pending Admin Approval -> Admin returns for rework
    form = {"kind": "after", "latitude": 18.5591, "longitude": 73.7869, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/officer/{cref}/evidence", data=form, files={"photo": _jpg("navy")}, headers=off).status_code == 200
    assert client.post(f"/api/officer/{cref}/submit", json={"text": "Replaced pipe section"}, headers=off).status_code == 200
    assert client.post(f"/api/verifier/{cref}/review", json={"approve": True, "quality": 3, "text": "Looks dry"}, headers=ver).status_code == 200

    rw = client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "return_rework", "text": "Need clearer pipe joint photo"}, headers=adm)
    assert rw.status_code == 200
    d_rw = client.get(f"/api/staff/complaints/{cref}", headers=adm).json()
    assert d_rw["status"] == "In Progress"
    assert d_rw["quality"] is None
    # Officer must upload a fresh after photo after return_rework
    assert client.post(f"/api/officer/{cref}/submit", json={"text": "Resubmitting old photo"}, headers=off).status_code == 409

    # Upload fresh photo -> submit -> verifier approves -> Admin requests reinspection
    assert client.post(f"/api/officer/{cref}/evidence", data=form, files={"photo": _jpg("olive")}, headers=off).status_code == 200
    assert client.post(f"/api/officer/{cref}/submit", json={"text": "Added close-up joint photo"}, headers=off).status_code == 200
    assert client.post(f"/api/verifier/{cref}/review", json={"approve": True, "quality": 5, "text": "Clear photo"}, headers=ver).status_code == 200
    ri = client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "reinspect", "text": "Double-check site pressure"}, headers=adm)
    assert ri.status_code == 200
    assert client.get(f"/api/staff/complaints/{cref}", headers=adm).json()["status"] == "Pending Verification"

    db = Session()
    actions = {a.action for a in db.query(Audit).filter_by(target=cref).all()}
    assert "admin_returned_rework" in actions
    assert "admin_requested_reinspect" in actions
    db.close()


def test_gap2_sod_and_inspection_photo_status_guards(env):
    client, Session, ids = env
    adm, ver, off = _hdr(client, "GATE_ADM"), _hdr(client, "GATE_VER"), _hdr(client, "GATE_OFF")
    cref, cid = _create_to_under_verification(client, Session, adm, ver, off, ids["off"], "9812345672")

    # Simulate an officer-side user who later got assigned as verifier (historical assignee in StatusHistory)
    db = Session()
    c = db.get(Complaint, cid)
    c.status = "Pending Verification"
    db.add(StatusHistory(complaint_id=cid, previous="Verified", new="Assigned", actor="GATE_ADM", reason="GATE_VER"))
    db.commit()
    db.close()

    # Gap 2: inspect_ AND inspection_photo must block officer-side verifier (403)
    assert client.post(f"/api/verifier/{cref}/inspect", json={"result": "genuine", "text": "Self inspect"}, headers=ver).status_code == 403
    form = {"latitude": 18.5591, "longitude": 73.7869, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/verifier/{cref}/photo", data=form, files={"photo": _jpg("gray")}, headers=ver).status_code == 403

    # Clear historical link, set status to Resolved -> inspection_photo must reject with 409
    db = Session()
    db.query(StatusHistory).filter_by(complaint_id=cid, reason="GATE_VER").delete()
    c = db.get(Complaint, cid)
    c.status = "Resolved"
    db.commit()
    db.close()
    assert client.post(f"/api/verifier/{cref}/photo", data=form, files={"photo": _jpg("gray")}, headers=ver).status_code == 409
