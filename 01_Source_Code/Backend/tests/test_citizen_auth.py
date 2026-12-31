"""Comprehensive tests for Step 5: Citizen Sign Up / Sign In System."""
import atexit
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_import_tmp = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/ca_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-citizen-auth-tests")
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, inspect  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Audit, CitizenAccount, Complaint, OtpCode, User, now  # noqa: E402
from security import _hits, hash_password
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _gps() -> dict:
    return {
        "latitude": 18.5590,
        "longitude": 73.7868,
        "gps_accuracy": 12.0,
        "gps_captured_at": datetime.now(timezone.utc).isoformat(),
    }


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/ca.db", connect_args={"check_same_thread": False})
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
            db.add(User(login_id="CA_ADM", name="Admin", role="admin", password_hash=hash_password("password123")))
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


def _submit_complaint(client: TestClient, phone: str, title: str = "Broken water pipe") -> dict:
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    tok = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"}).json()["otp_token"]
    payload = {
        "title": title,
        "description": "Drinking water supply stopped for two days near main square.",
        "language": "en",
        "area": "Shivajinagar",
        "otp_token": tok,
        **_gps(),
    }
    res = client.post("/api/complaints/", json=payload, headers=citizen_headers_for_phone(phone))
    assert res.status_code == 200, res.text
    return res.json()


def _citizen_login(client: TestClient, phone: str, display_name: str | None = None) -> dict:
    _hits.clear()
    s = client.post("/api/citizen/auth/otp/send", json={"phone": phone})
    assert s.status_code == 200, s.text
    code = s.json()["dev_code"]
    body = {"phone": phone, "code": code}
    if display_name:
        body["display_name"] = display_name
    v = client.post("/api/citizen/auth/otp/verify", json=body)
    assert v.status_code == 200, v.text
    return v.json()


def test_registration_login_anti_enumeration_and_logout(env):
    client, Session = env
    phone = "9876543210"

    # First-time send & verify creates a CitizenAccount
    send1 = client.post("/api/citizen/auth/otp/send", json={"phone": phone})
    assert send1.status_code == 200
    d1 = send1.json()
    assert set(d1.keys()) == {"sent", "resend_after", "dev_code"}
    assert d1["sent"] is True
    assert d1["resend_after"] == 30

    # Immediate resend is blocked by cooldown
    cooldown_res = client.post("/api/citizen/auth/otp/send", json={"phone": phone})
    assert cooldown_res.status_code == 429
    assert cooldown_res.json()["detail"] == "otp_cooldown"

    v1 = client.post("/api/citizen/auth/otp/verify", json={"phone": phone, "code": d1["dev_code"], "display_name": "Asha"})
    assert v1.status_code == 200
    reg = v1.json()
    assert reg["is_new_account"] is True
    assert reg["citizen"]["citizen_code"].startswith("CIT-")
    assert reg["citizen"]["phone_masked"] == "******3210"
    assert reg["citizen"]["display_name"] == "Asha"
    tok1 = reg["token"]

    # Second send for existing account has the exact same response shape (anti-enumeration)
    _hits.clear()
    send2 = client.post("/api/citizen/auth/otp/send", json={"phone": phone})
    assert send2.status_code == 200
    d2 = send2.json()
    assert set(d2.keys()) == set(d1.keys())

    # Second verify logs into the same account
    v2 = client.post("/api/citizen/auth/otp/verify", json={"phone": phone, "code": d2["dev_code"]})
    assert v2.status_code == 200
    login = v2.json()
    assert login["is_new_account"] is False
    assert login["citizen"]["citizen_code"] == reg["citizen"]["citizen_code"]
    tok2 = login["token"]

    # Profile works
    me = client.get("/api/citizen/me", headers={"Authorization": f"Bearer {tok2}"})
    assert me.status_code == 200
    assert me.json()["citizen_code"] == reg["citizen"]["citizen_code"]

    # Logout increments token_version and invalidates ALL active tokens
    out = client.post("/api/citizen/auth/logout", headers={"Authorization": f"Bearer {tok2}"})
    assert out.status_code == 200
    assert client.get("/api/citizen/me", headers={"Authorization": f"Bearer {tok1}"}).status_code == 401
    assert client.get("/api/citizen/me", headers={"Authorization": f"Bearer {tok2}"}).status_code == 401

    # Audit log must never contain plaintext phone or OTP codes
    db = Session()
    audits = db.query(Audit).all()
    for a in audits:
        blob = f"{a.actor} {a.action} {a.target} {a.detail}"
        assert phone not in blob
        assert d1["dev_code"] not in blob
        assert d2["dev_code"] not in blob
    db.close()


def test_invalid_expired_and_attempt_limited_otp(env):
    client, Session = env
    phone = "9876500001"
    s = client.post("/api/citizen/auth/otp/send", json={"phone": phone})
    assert s.status_code == 200
    real_code = s.json()["dev_code"]
    wrong_code = "000000" if real_code != "000000" else "111111"

    # 5 wrong attempts invalidate the OTP
    for _ in range(5):
        r = client.post("/api/citizen/auth/otp/verify", json={"phone": phone, "code": wrong_code})
        assert r.status_code == 400
        assert r.json()["detail"] == "otp_wrong"

    # Even the real code is now rejected (attempts >= 5)
    after = client.post("/api/citizen/auth/otp/verify", json={"phone": phone, "code": real_code})
    assert after.status_code == 400
    assert after.json()["detail"] == "otp_expired"

    # Verify expired OTP fails
    _hits.clear()
    s2 = client.post("/api/citizen/auth/otp/send", json={"phone": "9876500002"})
    code2 = s2.json()["dev_code"]
    db = Session()
    otp_row = db.query(OtpCode).filter_by(phone="9876500002", used=False).order_by(OtpCode.id.desc()).first()
    otp_row.created_at = now() - timedelta(seconds=305)
    db.commit()
    db.close()

    exp = client.post("/api/citizen/auth/otp/verify", json={"phone": "9876500002", "code": code2})
    assert exp.status_code == 400
    assert exp.json()["detail"] == "otp_expired"


def test_safe_complaint_linking_and_ownership_isolation(env):
    client, Session = env
    phone_a = "9811111111"
    phone_b = "9822222222"

    # Simulate pre-account legacy complaints (citizen_id=None) saved before mandatory sign-in was enabled.
    comp_a1 = _submit_complaint(client, phone_a, title="Pre-account pipe leak")
    comp_b1 = _submit_complaint(client, phone_b, title="Citizen B street light")
    db = Session()
    try:
        for row in db.query(Complaint).all():
            row.citizen_id = None
        db.query(CitizenAccount).delete()
        db.commit()
    finally:
        db.close()

    # Citizen A signs up — comp_a1 is safely linked via OTP-verified phone
    auth_a = _citizen_login(client, phone_a)
    hdr_a = {"Authorization": f"Bearer {auth_a['token']}"}
    assert auth_a["linked_complaints"] == 1

    # Citizen B signs up — comp_b1 linked to B
    auth_b = _citizen_login(client, phone_b)
    hdr_b = {"Authorization": f"Bearer {auth_b['token']}"}
    assert auth_b["linked_complaints"] == 1

    # Citizen A files another complaint AFTER creating account — auto-linked cleanly
    comp_a2 = _submit_complaint(client, phone_a, title="Post-account drainage issue")

    # Verify list isolation
    list_a = client.get("/api/citizen/complaints", headers=hdr_a).json()
    refs_a = {r["ref"] for r in list_a}
    assert refs_a == {comp_a1["ref"], comp_a2["ref"]}
    assert comp_b1["ref"] not in refs_a
    # Priority summary present and safe
    assert "priority_summary" in list_a[0]
    assert "level" in list_a[0]["priority_summary"]

    # Detail ownership isolation: A cannot view B's complaint (404)
    assert client.get(f"/api/citizen/complaints/{comp_a1['ref']}", headers=hdr_a).status_code == 200
    assert client.get(f"/api/citizen/complaints/{comp_b1['ref']}", headers=hdr_a).status_code == 404
    assert client.get(f"/api/citizen/complaints/GRV-999999", headers=hdr_a).status_code == 404

    # Already-owned complaint is NEVER stolen even if phone matches later
    db = Session()
    acc_a_id = db.query(CitizenAccount).filter_by(phone=phone_a).first().id
    c_b = db.query(Complaint).filter_by(title="Citizen B street light").first()
    c_b.phone = phone_a  # Simulate mismatched phone on an already-owned row
    db.commit()
    orig_owner = c_b.citizen_id
    db.close()

    _citizen_login(client, phone_a)
    db = Session()
    c_b_after = db.query(Complaint).filter_by(title="Citizen B street light").first()
    assert c_b_after.citizen_id == orig_owner
    assert c_b_after.citizen_id != acc_a_id
    db.close()


def test_strict_citizen_staff_token_separation(env):
    client, _ = env
    auth_c = _citizen_login(client, "9833333333")
    cit_hdr = {"Authorization": f"Bearer {auth_c['token']}"}

    staff_tok = client.post("/api/auth/login", json={"login_id": "CA_ADM", "password": "password123"}).json()["token"]
    staff_hdr = {"Authorization": f"Bearer {staff_tok}"}

    # Citizen token rejected by staff endpoints
    assert client.get("/api/staff/complaints", headers=cit_hdr).status_code == 401
    # Staff token rejected by citizen endpoints
    assert client.get("/api/citizen/me", headers=staff_hdr).status_code == 401
    assert client.get("/api/citizen/complaints", headers=staff_hdr).status_code == 401


def test_migration_0013_round_trip_preserves_rows(tmp_path):
    db_file = tmp_path / "mig0013.db"
    db_url = f"sqlite:///{db_file}"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "0012_civic_severity_intelligence")

    conn = sqlite3.connect(db_file)
    conn.execute(
        "INSERT INTO complaints (title, description, language, category, department, status, area, phone, sensitive) "
        "VALUES ('Legacy issue', 'Water pipe issue description', 'en', 'water', 'Water Supply', 'Pending Verification', 'Ward 5', '9844444444', 0)"
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "0013_citizen_accounts")
    eng = create_engine(db_url)
    insp = inspect(eng)
    assert "citizen_accounts" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("complaints")}
    assert "citizen_id" in cols
    eng.dispose()

    conn = sqlite3.connect(db_file)
    row = conn.execute("SELECT title, phone, citizen_id FROM complaints").fetchone()
    assert row == ("Legacy issue", "9844444444", None)
    conn.close()

    command.downgrade(cfg, "0012_civic_severity_intelligence")
    eng = create_engine(db_url)
    insp = inspect(eng)
    assert "citizen_accounts" not in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("complaints")}
    assert "citizen_id" not in cols
    eng.dispose()

    conn = sqlite3.connect(db_file)
    row = conn.execute("SELECT title, phone FROM complaints").fetchone()
    assert row == ("Legacy issue", "9844444444")
    conn.close()


def test_citizen_registration_login_forgot_password_and_security(env):
    client, Session = env
    phone = "9855555555"
    pw_strong = "Citizen@2026"
    pw_new = "ResetPass#99"

    # Weak password & mismatch rejected before OTP
    assert client.post("/api/citizen/auth/register/otp", json={
        "full_name": "Asha Kulkarni",
        "phone": phone,
        "email": "asha@example.com",
        "address": "Shivajinagar Ward 4",
        "login_id": "Asha_Pune",
        "password": "weak",
        "confirm_password": "weak",
    }).status_code == 422
    assert client.post("/api/citizen/auth/register/otp", json={
        "full_name": "Asha Kulkarni",
        "phone": phone,
        "email": "asha@example.com",
        "address": "Shivajinagar Ward 4",
        "login_id": "Asha_Pune",
        "password": pw_strong,
        "confirm_password": "Other@2026",
    }).status_code == 422
    assert client.post("/api/citizen/auth/register/otp", json={
        "full_name": "Asha Kulkarni",
        "phone": phone,
        "email": "not-an-email",
        "address": "Shivajinagar Ward 4",
        "login_id": "Asha_Pune",
        "password": pw_strong,
        "confirm_password": pw_strong,
    }).status_code == 422

    # Availability check
    chk = client.get("/api/citizen/auth/check-login-id?login_id=Asha_Pune")
    assert chk.status_code == 200
    assert chk.json() == {"login_id": "asha_pune", "available": True}

    # Pre-registration OTP does NOT create any account
    _hits.clear()
    otp_res = client.post("/api/citizen/auth/register/otp", json={
        "full_name": "Asha Kulkarni",
        "phone": phone,
        "email": "Asha@Example.com",
        "address": "Shivajinagar Ward 4",
        "login_id": "Asha_Pune",
        "password": pw_strong,
        "confirm_password": pw_strong,
    })
    assert otp_res.status_code == 200, otp_res.text
    code = otp_res.json()["dev_code"]
    db = Session()
    assert db.query(CitizenAccount).filter_by(phone=phone).first() is None
    db.close()

    # Complete registration with OTP creates account (normalized lowercase login_id, scrypt hash, no auto-login token)
    done = client.post("/api/citizen/auth/register/complete", json={
        "full_name": "Asha Kulkarni",
        "phone": phone,
        "email": "Asha@Example.com",
        "address": "Shivajinagar Ward 4",
        "login_id": "Asha_Pune",
        "password": pw_strong,
        "confirm_password": pw_strong,
        "code": code,
    })
    assert done.status_code == 200, done.text
    assert done.json()["registered"] is True
    assert "token" not in done.json()
    assert done.json()["citizen"]["login_id"] == "asha_pune"

    # Password stored strictly hashed (never plaintext)
    db = Session()
    acc = db.query(CitizenAccount).filter_by(login_id="asha_pune").one()
    assert acc.password_hash != pw_strong
    assert "$" in acc.password_hash
    db.close()

    # Duplicate normalized Login ID rejected
    assert client.get("/api/citizen/auth/check-login-id?login_id=ASHA_PUNE").json()["available"] is False
    dup = client.post("/api/citizen/auth/register/otp", json={
        "full_name": "Second Person",
        "phone": "9866666666",
        "email": None,
        "address": "Baner",
        "login_id": "ASHA_PUNE",
        "password": pw_strong,
        "confirm_password": pw_strong,
    })
    assert dup.status_code == 409
    assert dup.json()["detail"] == "login_id_taken"

    # Wrong password & unknown login_id return generic 401 bad_credentials
    bad_pw = client.post("/api/citizen/auth/login", json={"login_id": "asha_pune", "password": "Wrong@123"})
    assert bad_pw.status_code == 401 and bad_pw.json()["detail"] == "bad_credentials"
    bad_id = client.post("/api/citizen/auth/login", json={"login_id": "nobody_99", "password": pw_strong})
    assert bad_id.status_code == 401 and bad_id.json()["detail"] == "bad_credentials"

    # Valid Login ID + password (case-insensitive) issues isolated citizen token
    login_res = client.post("/api/citizen/auth/login", json={"login_id": "ASHA_PUNE", "password": pw_strong})
    assert login_res.status_code == 200
    tok = login_res.json()["token"]
    assert client.get("/api/citizen/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    assert client.get("/api/staff/complaints", headers={"Authorization": f"Bearer {tok}"}).status_code == 401

    # Forgot password: unknown identifier returns identical non-enumerating response shape (no dev_code)
    _hits.clear()
    unk = client.post("/api/citizen/auth/forgot/otp", json={"identifier": "unknown_user_x"})
    assert unk.status_code == 200
    assert unk.json() == {"sent": True, "resend_after": 30}

    # Forgot password with Login ID -> OTP -> reset revokes old token
    f_otp = client.post("/api/citizen/auth/forgot/otp", json={"identifier": "asha_pune"})
    assert f_otp.status_code == 200
    f_code = f_otp.json()["dev_code"]
    rst = client.post("/api/citizen/auth/forgot/reset", json={
        "identifier": "asha_pune",
        "code": f_code,
        "new_password": pw_new,
        "confirm_password": pw_new,
    })
    assert rst.status_code == 200 and rst.json()["ok"] is True

    # Old session revoked; old password rejected; new password succeeds
    assert client.get("/api/citizen/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    assert client.post("/api/citizen/auth/login", json={"login_id": "asha_pune", "password": pw_strong}).status_code == 401
    relogin = client.post("/api/citizen/auth/login", json={"login_id": "asha_pune", "password": pw_new})
    assert relogin.status_code == 200

    # Staff authentication unaffected
    staff_login = client.post("/api/auth/login", json={"login_id": "CA_ADM", "password": "password123"})
    assert staff_login.status_code == 200
    staff_tok = staff_login.json()["token"]
    assert client.get("/api/citizen/me", headers={"Authorization": f"Bearer {staff_tok}"}).status_code == 401

    # Audit log must never leak plaintext passwords, OTPs, or phone numbers
    db = Session()
    for a in db.query(Audit).all():
        blob = f"{a.actor} {a.action} {a.target} {a.detail}"
        for secret in (pw_strong, pw_new, code, f_code, phone):
            assert secret not in blob
    db.close()


def test_legacy_otp_account_preserved_and_upgradeable(env):
    client, Session = env
    phone = "9877777777"
    # Simulate legacy OTP-only account owning a pre-migration complaint (no password_hash yet).
    comp = _submit_complaint(client, phone, title="Legacy owner complaint")
    db = Session()
    try:
        acc = db.query(CitizenAccount).filter_by(phone=phone).one()
        acc.login_id = None
        acc.password_hash = None
        acc.display_name = None
        acc.address = None
        db.commit()
    finally:
        db.close()
    legacy = _citizen_login(client, phone, display_name="Legacy User")
    orig_code = legacy["citizen"]["citizen_code"]

    # Legacy account has no password yet -> login endpoint rejects generically
    r = client.post("/api/citizen/auth/login", json={"login_id": "legacy_user", "password": "Password@123"})
    assert r.status_code == 401

    # Citizen can upgrade existing OTP-only account via verified registration without losing citizen_code/complaints
    _hits.clear()
    otp = client.post("/api/citizen/auth/register/otp", json={
        "full_name": "Legacy User",
        "phone": phone,
        "email": None,
        "address": "Kothrud",
        "login_id": "legacy_user",
        "password": "Password@123",
        "confirm_password": "Password@123",
    })
    assert otp.status_code == 200
    done = client.post("/api/citizen/auth/register/complete", json={
        "full_name": "Legacy User",
        "phone": phone,
        "email": None,
        "address": "Kothrud",
        "login_id": "legacy_user",
        "password": "Password@123",
        "confirm_password": "Password@123",
        "code": otp.json()["dev_code"],
    })
    assert done.status_code == 200
    assert done.json()["citizen"]["citizen_code"] == orig_code

    tok = client.post("/api/citizen/auth/login", json={"login_id": "legacy_user", "password": "Password@123"}).json()["token"]
    my_list = client.get("/api/citizen/complaints", headers={"Authorization": f"Bearer {tok}"}).json()
    assert [x["ref"] for x in my_list] == [comp["ref"]]


def test_migration_0014_round_trip_preserves_existing_citizen_accounts(tmp_path):
    db_file = tmp_path / "mig0014.db"
    db_url = f"sqlite:///{db_file}"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "0013_citizen_accounts")
    conn = sqlite3.connect(db_file)
    conn.execute(
        "INSERT INTO citizen_accounts (citizen_code, phone, display_name, active, token_version) "
        "VALUES ('CIT-1001', '9888888888', 'Existing OTP Citizen', 1, 0)"
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "0014_citizen_login_credentials")
    eng = create_engine(db_url)
    cols = {c["name"] for c in inspect(eng).get_columns("citizen_accounts")}
    assert {"login_id", "password_hash", "email", "address"}.issubset(cols)
    eng.dispose()

    conn = sqlite3.connect(db_file)
    row = conn.execute("SELECT citizen_code, phone, login_id, password_hash FROM citizen_accounts").fetchone()
    assert row == ("CIT-1001", "9888888888", None, None)
    conn.close()

    command.downgrade(cfg, "0013_citizen_accounts")
    eng = create_engine(db_url)
    cols_after = {c["name"] for c in inspect(eng).get_columns("citizen_accounts")}
    assert "login_id" not in cols_after and "password_hash" not in cols_after
    eng.dispose()

    conn = sqlite3.connect(db_file)
    assert conn.execute("SELECT citizen_code, phone FROM citizen_accounts").fetchone() == ("CIT-1001", "9888888888")
    conn.close()
