"""Mandatory Citizen Sign Up / Sign In enforcement tests."""
import atexit
from datetime import datetime, timezone
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

_import_tmp = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/mca_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-mandatory-citizen-auth")
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import CitizenAccount, Complaint, User  # noqa: E402
from security import _hits, hash_password, sign  # noqa: E402


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/mca.db", connect_args={"check_same_thread": False})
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
            db.add_all([
                User(login_id="ADMIN", name="Admin", role="admin", password_hash=hash_password("AdminPass!1")),
                User(login_id="OFF001", name="Officer", role="officer", department="Water Supply", password_hash=hash_password("OffPass!11")),
            ])
            db.commit()
            db.close()
            yield client, Session
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        engine.dispose()


def _submit_otp(client: TestClient, phone: str) -> str:
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    r = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"})
    assert r.status_code == 200, r.text
    return r.json()["otp_token"]


def _complaint_payload(otp_token: str, title: str = "Water pipe leak") -> dict:
    return {
        "title": title,
        "description": "Continuous drinking water pipe leak outside main gate.",
        "language": "en",
        "area": "Shivajinagar",
        "latitude": 18.5590,
        "longitude": 73.7868,
        "gps_accuracy": 12.0,
        "gps_captured_at": datetime.now(timezone.utc).isoformat(),
        "otp_token": otp_token,
    }


def test_mandatory_citizen_registration_login_submission_logout_and_forgot(env):
    client, Session = env
    phone = "9876541111"

    # 1. Unauthenticated submission blocked even with a valid submit OTP token.
    otp_tok = _submit_otp(client, phone)
    r_unauth = client.post("/api/complaints/", json=_complaint_payload(otp_tok))
    assert r_unauth.status_code == 401 and r_unauth.json()["detail"] == "login_required"

    # 2. Officer/Admin accounts CANNOT log in as citizens or submit with staff tokens.
    assert client.post("/api/citizen/auth/login", json={"login_id": "ADMIN", "password": "AdminPass!1"}).status_code == 401
    assert client.post("/api/citizen/auth/login", json={"login_id": "OFF001", "password": "OffPass!11"}).status_code == 401
    adm_tok = client.post("/api/auth/login", json={"login_id": "ADMIN", "password": "AdminPass!1"}).json()["token"]
    off_tok = client.post("/api/auth/login", json={"login_id": "OFF001", "password": "OffPass!11"}).json()["token"]
    assert client.post("/api/complaints/", json=_complaint_payload(otp_tok), headers={"Authorization": f"Bearer {adm_tok}"}).status_code == 401
    assert client.post("/api/complaints/", json=_complaint_payload(otp_tok), headers={"Authorization": f"Bearer {off_tok}"}).status_code == 401

    # 3. Full citizen registration with OTP verification.
    reg_body = {
        "full_name": "Priya Deshmukh",
        "phone": phone,
        "email": "priya@example.com",
        "address": "Lane 4, Shivajinagar",
        "login_id": "priya.citizen",
        "password": "StrongPass!1",
        "confirm_password": "StrongPass!1",
    }
    _hits.clear()
    s = client.post("/api/citizen/auth/register/otp", json=reg_body)
    assert s.status_code == 200, s.text
    rc = client.post("/api/citizen/auth/register/complete", json={**reg_body, "code": s.json()["dev_code"]})
    assert rc.status_code == 200 and rc.json()["registered"] is True

    # 4. Login with Login ID + Password -> authenticated complaint submission succeeds.
    lg = client.post("/api/citizen/auth/login", json={"login_id": "priya.citizen", "password": "StrongPass!1"})
    assert lg.status_code == 200, lg.text
    cit_tok = lg.json()["token"]
    cit_hdr = {"Authorization": f"Bearer {cit_tok}"}

    # 5. Mismatched phone OTP token rejected with 403.
    other_otp = _submit_otp(client, "9876542222")
    assert client.post("/api/complaints/", json=_complaint_payload(other_otp), headers=cit_hdr).status_code == 403

    # 6. Matching OTP + valid citizen Bearer token succeeds and links citizen_id.
    ok_otp = _submit_otp(client, phone)
    made = client.post("/api/complaints/", json=_complaint_payload(ok_otp), headers=cit_hdr)
    assert made.status_code == 200, made.text
    db = Session()
    try:
        acc = db.query(CitizenAccount).filter_by(login_id="priya.citizen").one()
        c = db.get(Complaint, 1)
        assert c.citizen_id == acc.id
        # 7. Expired citizen token rejected with 401.
        expired_tok = sign({"typ": "citizen", "cid": acc.id, "v": acc.token_version}, -10)
    finally:
        db.close()
    assert client.post("/api/complaints/", json=_complaint_payload(ok_otp), headers={"Authorization": f"Bearer {expired_tok}"}).status_code == 401

    # 8. Forgot Password OTP resets password and revokes prior session token.
    _hits.clear()
    fs = client.post("/api/citizen/auth/forgot/otp", json={"identifier": "priya.citizen"})
    assert fs.status_code == 200 and fs.json().get("dev_code")
    fr = client.post("/api/citizen/auth/forgot/reset", json={
        "identifier": "priya.citizen",
        "code": fs.json()["dev_code"],
        "new_password": "NewStrong!2",
        "confirm_password": "NewStrong!2",
    })
    assert fr.status_code == 200
    assert client.post("/api/complaints/", json=_complaint_payload(ok_otp), headers=cit_hdr).status_code == 401

    # 9. Re-login with new password succeeds, then logout invalidates token.
    lg2 = client.post("/api/citizen/auth/login", json={"login_id": "priya.citizen", "password": "NewStrong!2"})
    assert lg2.status_code == 200
    cit_tok2 = lg2.json()["token"]
    assert client.post("/api/citizen/auth/logout", headers={"Authorization": f"Bearer {cit_tok2}"}).status_code == 200
    assert client.post("/api/complaints/", json=_complaint_payload(ok_otp), headers={"Authorization": f"Bearer {cit_tok2}"}).status_code == 401
