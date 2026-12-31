"""Security regression tests for single-use, purpose-bound citizen OTP tokens."""
import atexit
import base64
import json
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

_import_tmp = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("GEMINI_API_KEY", "")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, OtpCode, OtpToken, User, now  # noqa: E402
from security import _hits, consume_otp_token, hash_password, keyed_hash, sign  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


COMPLAINT_BODY = {
    "title": "Water leak",
    "description": "Large water pipe leaking continuously on the main road near school",
    "language": "en",
    "area": "Ward 4",
    "latitude": 18.559,
    "longitude": 73.786,
    "gps_accuracy": 15.0,
    "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
}


@pytest.fixture()
def env():
    tmp = tempfile.mkdtemp()
    engine = create_engine(
        f"sqlite:///{tmp}/otp.db",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    had_prev = get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(get_db)
    _hits.clear()

    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        with TestClient(app) as client:
            yield client, TestingSession
    finally:
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        shutil.rmtree(tmp, ignore_errors=True)
        _hits.clear()


def issue_token(client, phone="9876543210", purpose="submit"):
    s = client.post("/api/otp/send", json={"phone": phone})
    assert s.status_code == 200, s.text
    code = s.json()["dev_code"]
    v = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": purpose})
    assert v.status_code == 200, v.text
    return v.json()["otp_token"], code


def test_first_use_succeeds_and_second_use_fails(env):
    client, TestingSession = env
    token, raw_code = issue_token(client, "9876543210", "submit")

    # DB must not persist raw OTP code or raw bearer token.
    db = TestingSession()
    try:
        otp_row = db.query(OtpCode).first()
        tok_row = db.query(OtpToken).first()
        assert otp_row is not None and otp_row.code_hash != raw_code
        assert tok_row is not None and tok_row.jti_hash not in token
        assert tok_row.consumed is False
    finally:
        db.close()

    r1 = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": token})
    assert r1.status_code == 200, r1.text

    # Reusing the same token must fail.
    r2 = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": token})
    assert r2.status_code == 401, r2.text

    db = TestingSession()
    try:
        assert db.query(Complaint).count() == 1
        tok_row = db.query(OtpToken).first()
        assert tok_row.consumed is True
        assert tok_row.consumed_at is not None
    finally:
        db.close()


def test_expired_token_fails(env):
    client, TestingSession = env
    # 1. Signed payload already expired.
    jti = secrets.token_urlsafe(24)
    db = TestingSession()
    try:
        db.add(OtpToken(
            jti_hash=keyed_hash(jti),
            phone="9876543211",
            purpose="submit",
            expires_at=now() + timedelta(minutes=5),
            consumed=False,
        ))
        db.commit()
    finally:
        db.close()
    expired_sig = sign({"typ": "otp", "jti": jti, "phone": "9876543211", "purpose": "submit"}, -10)
    assert client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543211"), json={**COMPLAINT_BODY, "otp_token": expired_sig}).status_code == 401

    # 2. Valid signature, but server-side expires_at has elapsed.
    token, _ = issue_token(client, "9876543212", "submit")
    db = TestingSession()
    try:
        row = db.query(OtpToken).filter_by(phone="9876543212").first()
        row.expires_at = now() - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    assert client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543212"), json={**COMPLAINT_BODY, "otp_token": token}).status_code == 401


def test_wrong_purpose_and_wrong_type_tokens_fail(env):
    client, TestingSession = env
    # Create complaint first with submit token.
    submit_tok, _ = issue_token(client, "9876543210", "submit")
    created = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": submit_tok})
    assert created.status_code == 200, created.text
    cref = created.json()["ref"]

    # Track token must not work for complaint submission, and failing does not consume it.
    track_tok, _ = issue_token(client, "9876543210", "track")
    assert client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": track_tok}).status_code == 401
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "otp_token": track_tok}).status_code == 200
    # Now consumed, so second track attempt fails.
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "otp_token": track_tok}).status_code == 404

    # Track token for another phone number must fail.
    other_phone_tok, _ = issue_token(client, "9123456789", "track")
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "otp_token": other_phone_tok}).status_code == 404

    # Feedback/reopen purpose isolation.
    db = TestingSession()
    try:
        c = db.query(Complaint).first()
        c.status = "Resolved"
        c.resolved_at = now()
        db.add(User(login_id="OTP_ADM", name="Admin", role="admin", password_hash=hash_password("password123")))
        db.commit()
    finally:
        db.close()

    fb_tok, _ = issue_token(client, "9876543210", "feedback")
    assert client.post("/api/complaints/reopen", json={"complaint_id": cref, "otp_token": fb_tok, "reason": "Still broken"}).status_code == 404
    assert client.post("/api/complaints/feedback", json={"complaint_id": cref, "otp_token": fb_tok, "rating": 5}).status_code == 200
    assert client.post("/api/complaints/feedback", json={"complaint_id": cref, "otp_token": fb_tok, "rating": 4}).status_code == 404

    # Clear in-memory OTP send limiter before issuing the 4th OTP for the same test phone.
    _hits.clear()
    reopen_tok, _ = issue_token(client, "9876543210", "reopen")
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "otp_token": reopen_tok}).status_code == 404
    assert client.post("/api/complaints/reopen", json={"complaint_id": cref, "otp_token": reopen_tok, "reason": "Leaking again"}).status_code == 200
    assert client.post("/api/complaints/reopen", json={"complaint_id": cref, "otp_token": reopen_tok, "reason": "Still leaking"}).status_code == 404

    # Cross-type rejection: OTP token rejected on staff endpoint; staff token rejected as OTP token.
    fresh_otp, _ = issue_token(client, "9876543213", "submit")
    assert client.get("/api/staff/complaints", headers={"Authorization": f"Bearer {fresh_otp}"}).status_code == 401
    login_r = client.post("/api/auth/login", json={"login_id": "OTP_ADM", "password": "password123"})
    staff_tok = login_r.json()["token"]
    assert client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543213"), json={**COMPLAINT_BODY, "otp_token": staff_tok}).status_code == 401


def test_invalid_signature_and_malformed_tokens_fail(env):
    client, _ = env
    token, _ = issue_token(client, "9876543210", "submit")
    body, mac = token.split(".")
    tampered_mac = mac[:-1] + ("0" if mac[-1] != "0" else "1")
    untracked = sign({"typ": "otp", "jti": secrets.token_urlsafe(24), "phone": "9876543210", "purpose": "submit"}, 900)
    non_dict = base64.urlsafe_b64encode(json.dumps(["not", "a", "dict"]).encode()).decode()
    bool_exp = base64.urlsafe_b64encode(json.dumps({"typ": "otp", "exp": True}).encode()).decode()

    bad_tokens = [
        "",
        "not-a-token",
        f"{body}.{tampered_mac}",
        f"{body}.{mac}.extra",
        untracked,
        f"{non_dict}.{keyed_hash(non_dict)}",
        f"{bool_exp}.{keyed_hash(bool_exp)}",
        sign({"typ": "otp", "jti": "short", "phone": "9876543210", "purpose": "submit"}, 900),
        sign({"phone": "9876543210", "exp": time.time() + 900}, 900),
    ]
    for bad in bad_tokens:
        r = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": bad})
        assert r.status_code == 401, (bad, r.status_code, r.text)


def test_concurrent_requests_cannot_consume_same_token_twice(env):
    client, TestingSession = env
    token, _ = issue_token(client, "9876543210", "submit")
    cit_hdr = citizen_headers_for_phone("9876543210")
    barrier = threading.Barrier(6)

    def attempt(_):
        with TestClient(app) as local_client:
            barrier.wait()
            return local_client.post("/api/complaints/", headers=cit_hdr, json={**COMPLAINT_BODY, "otp_token": token}).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(attempt, range(6)))

    assert codes.count(200) == 1, codes
    assert codes.count(401) == 5, codes

    db = TestingSession()
    try:
        assert db.query(Complaint).count() == 1
        assert db.query(OtpToken).filter_by(consumed=True).count() == 1
    finally:
        db.close()


def test_concurrent_otp_verify_mints_only_one_token(env):
    client, TestingSession = env
    s = client.post("/api/otp/send", json={"phone": "9876543210"})
    assert s.status_code == 200, s.text
    code = s.json()["dev_code"]
    barrier = threading.Barrier(6)

    def attempt(_):
        with TestClient(app) as local_client:
            barrier.wait()
            return local_client.post(
                "/api/otp/verify",
                json={"phone": "9876543210", "code": code, "purpose": "submit"},
            ).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(attempt, range(6)))

    assert codes.count(200) == 1, codes
    assert codes.count(400) == 5, codes

    db = TestingSession()
    try:
        assert db.query(OtpToken).count() == 1
        assert db.query(OtpCode).filter_by(used=True).count() == 1
    finally:
        db.close()


def test_concurrent_track_otp_consumption(env):
    client, TestingSession = env
    submit_tok, _ = issue_token(client, "9876543210", "submit")
    created = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": submit_tok})
    assert created.status_code == 200, created.text
    cref = created.json()["ref"]

    track_tok, _ = issue_token(client, "9876543210", "track")
    barrier = threading.Barrier(6)

    def attempt(_):
        with TestClient(app) as local_client:
            barrier.wait()
            return local_client.post(
                "/api/complaints/track",
                json={"complaint_id": cref, "otp_token": track_tok},
            ).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(attempt, range(6)))

    assert 500 not in codes, codes
    assert codes.count(200) == 1, codes
    assert codes.count(404) == 5, codes

    db = TestingSession()
    try:
        assert db.query(OtpToken).filter_by(purpose="track", consumed=True).count() == 1
    finally:
        db.close()


def test_tracking_code_and_otp_token_together_preserves_otp_token(env):
    client, TestingSession = env
    submit_tok, _ = issue_token(client, "9876543210", "submit")
    made = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": submit_tok})
    assert made.status_code == 200, made.text
    cref, tcode = made.json()["ref"], made.json()["tracking_code"]

    track_tok, _ = issue_token(client, "9876543210", "track")
    r = client.post(
        "/api/complaints/track",
        json={"complaint_id": cref, "tracking_code": tcode, "otp_token": track_tok},
    )
    assert r.status_code == 200, r.text

    db = TestingSession()
    try:
        row = db.query(OtpToken).filter_by(purpose="track").first()
        assert row is not None and row.consumed is False
    finally:
        db.close()

    # The unconsumed track OTP token must still work once on its own.
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "otp_token": track_tok}).status_code == 200
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "otp_token": track_tok}).status_code == 404


def test_operational_error_rolls_back_and_fails_closed(env, monkeypatch):
    client, TestingSession = env
    token, _ = issue_token(client, "9876543210", "submit")
    db = TestingSession()
    rolled_back = []
    real_rollback = db.rollback

    def track_rollback():
        rolled_back.append(True)
        return real_rollback()

    def boom(*_args, **_kwargs):
        raise OperationalError("UPDATE otp_tokens", {}, Exception("database is locked"))

    monkeypatch.setattr(db, "rollback", track_rollback)
    monkeypatch.setattr(db, "query", boom)
    try:
        assert consume_otp_token(db, token, expected_purpose="submit") is None
        assert len(rolled_back) == 1
    finally:
        db.close()

    # Endpoint must return controlled 401 (never 500) and leave token unconsumed.
    from sqlalchemy.orm import Session as OrmSession

    real_query = OrmSession.query

    def boom_on_otp_token(self, *entities, **kwargs):
        if entities and entities[0] is OtpToken:
            raise OperationalError("UPDATE otp_tokens", {}, Exception("database is locked"))
        return real_query(self, *entities, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(OrmSession, "query", boom_on_otp_token)
        r = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": token})
        assert r.status_code == 401, (r.status_code, r.text)

    check_db = TestingSession()
    try:
        row = check_db.query(OtpToken).filter_by(purpose="submit").first()
        assert row is not None and row.consumed is False
    finally:
        check_db.close()


def test_wrong_status_does_not_consume_valid_otp_token(env):
    client, TestingSession = env
    submit_tok, _ = issue_token(client, "9876543210", "submit")
    made = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": submit_tok})
    assert made.status_code == 200, made.text
    cref = made.json()["ref"]

    fb_tok, _ = issue_token(client, "9876543210", "feedback")
    reopen_tok, _ = issue_token(client, "9876543210", "reopen")

    # Complaint is Pending Verification (not Resolved) -> 409, tokens must stay unconsumed.
    assert client.post("/api/complaints/feedback", json={"complaint_id": cref, "otp_token": fb_tok, "rating": 5}).status_code == 409
    assert client.post("/api/complaints/reopen", json={"complaint_id": cref, "otp_token": reopen_tok, "reason": "Still broken"}).status_code == 409

    db = TestingSession()
    try:
        rows = {r.purpose: r.consumed for r in db.query(OtpToken).filter(OtpToken.purpose.in_(["feedback", "reopen"]))}
        assert rows == {"feedback": False, "reopen": False}
        c = db.query(Complaint).first()
        c.status = "Resolved"
        c.resolved_at = now()
        db.commit()
    finally:
        db.close()

    # Once Resolved, both previously unconsumed tokens must succeed exactly once.
    assert client.post("/api/complaints/feedback", json={"complaint_id": cref, "otp_token": fb_tok, "rating": 5}).status_code == 200
    assert client.post("/api/complaints/feedback", json={"complaint_id": cref, "otp_token": fb_tok, "rating": 4}).status_code == 404
    assert client.post("/api/complaints/reopen", json={"complaint_id": cref, "otp_token": reopen_tok, "reason": "Leaking again"}).status_code == 200
    assert client.post("/api/complaints/reopen", json={"complaint_id": cref, "otp_token": reopen_tok, "reason": "Leaking again"}).status_code == 404


def test_existing_submission_and_tracking_code_workflow_still_works(env):
    client, _ = env
    # Default purpose omitted on /otp/verify must default to "submit".
    s = client.post("/api/otp/send", json={"phone": "9876543210"})
    assert s.status_code == 200
    v = client.post("/api/otp/verify", json={"phone": "9876543210", "code": s.json()["dev_code"]})
    assert v.status_code == 200
    made = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**COMPLAINT_BODY, "otp_token": v.json()["otp_token"]})
    assert made.status_code == 200, made.text
    cref, tcode = made.json()["ref"], made.json()["tracking_code"]

    # Tracking code remains reusable for reading status.
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "tracking_code": tcode}).status_code == 200
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "tracking_code": tcode}).status_code == 200
    assert client.post("/api/complaints/track", json={"complaint_id": cref, "tracking_code": "wrong"}).status_code == 404
