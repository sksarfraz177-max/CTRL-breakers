"""Security regression tests for staff logout, token revocation, and password change hardening."""
import atexit
import os
import shutil
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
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
from sqlalchemy.orm import Session as OrmSession, sessionmaker  # noqa: E402

from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Audit, User  # noqa: E402
from security import _hits, hash_password, issue_otp_token, sign  # noqa: E402


@pytest.fixture()
def env():
    tmp = tempfile.mkdtemp()
    engine = create_engine(
        f"sqlite:///{tmp}/auth.db",
        connect_args={"check_same_thread": False},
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
    db = None

    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        db = TestingSession()
        u = User(
            login_id="AUTH_OFF",
            name="Auth Officer",
            role="officer",
            department="Water Supply",
            password_hash=hash_password("oldpassword123"),
        )
        db.add(u)
        db.commit()
        uid = u.id
        login_id = u.login_id
        db.close()
        db = None

        with TestClient(app) as client:
            yield client, TestingSession, uid, login_id
    finally:
        if db is not None:
            db.close()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        shutil.rmtree(tmp, ignore_errors=True)
        _hits.clear()


def login(client, login_id="AUTH_OFF", password="oldpassword123"):
    r = client.post("/api/auth/login", json={"login_id": login_id, "password": password})
    assert r.status_code == 200, r.text
    tok = r.json()["token"]
    return tok, {"Authorization": f"Bearer {tok}"}


def test_logout_revokes_all_tokens_and_records_audit(env):
    client, TestingSession, uid, login_id = env
    _, h1 = login(client)
    _, h2 = login(client)

    assert client.get("/api/staff/complaints", headers=h1).status_code == 200
    assert client.get("/api/staff/complaints", headers=h2).status_code == 200

    r_out = client.post("/api/auth/logout", headers=h1)
    assert r_out.status_code == 200, r_out.text
    assert r_out.json() == {"ok": True}

    # Both previously issued tokens must now be rejected.
    assert client.get("/api/staff/complaints", headers=h1).status_code == 401
    assert client.get("/api/staff/complaints", headers=h2).status_code == 401
    assert client.post("/api/auth/logout", headers=h1).status_code == 401

    db = TestingSession()
    try:
        assert db.get(User, uid).token_version == 1
        aud = db.query(Audit).filter_by(actor=login_id, action="logout").first()
        assert aud is not None
    finally:
        db.close()

    # Re-login issues a valid token while old tokens stay revoked.
    _, h3 = login(client)
    assert client.get("/api/staff/complaints", headers=h3).status_code == 200
    assert client.get("/api/staff/complaints", headers=h1).status_code == 401


def test_logout_requires_staff_authentication(env):
    client, TestingSession, _, _ = env
    assert client.post("/api/auth/logout").status_code == 401
    assert client.post("/api/auth/logout", headers={"Authorization": "Bearer invalid"}).status_code == 401

    db = TestingSession()
    try:
        otp_tok = issue_otp_token(db, "9876543210", "submit")
        db.commit()
    finally:
        db.close()
    assert client.post("/api/auth/logout", headers={"Authorization": f"Bearer {otp_tok}"}).status_code == 401


def test_current_user_rejects_boolean_and_missing_token_version(env):
    client, TestingSession, uid, _ = env
    # User starts with token_version=0; Python treats False == 0 and True == 1.
    for bad_payload in (
        {"typ": "staff", "uid": uid, "v": False},
        {"typ": "staff", "uid": uid, "v": True},
        {"typ": "staff", "uid": uid, "v": "0"},
        {"typ": "staff", "uid": uid, "v": 0.0},
        {"typ": "staff", "uid": uid},
        {"typ": "staff", "uid": True, "v": 0},
    ):
        tok = sign(bad_payload, 3600)
        r = client.get("/api/staff/complaints", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 401, (bad_payload, r.status_code, r.text)

    # Confirm valid int token_version=0 works, and True still fails when token_version=1.
    assert client.get(
        "/api/staff/complaints",
        headers={"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': uid, 'v': 0}, 3600)}"},
    ).status_code == 200
    db = TestingSession()
    try:
        db.get(User, uid).token_version = 1
        db.commit()
    finally:
        db.close()
    assert client.get(
        "/api/staff/complaints",
        headers={"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': uid, 'v': True}, 3600)}"},
    ).status_code == 401
    assert client.get(
        "/api/staff/complaints",
        headers={"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': uid, 'v': 1}, 3600)}"},
    ).status_code == 200


def test_password_change_invalidates_old_tokens_and_audits_failures(env):
    client, TestingSession, uid, login_id = env
    _, h_old = login(client, login_id, "oldpassword123")
    wrong_pw = "wrongpassword123"
    new_pw = "newpassword456"

    r_fail = client.post("/api/auth/password", json={"old": wrong_pw, "new": new_pw}, headers=h_old)
    assert r_fail.status_code == 400 and r_fail.json()["detail"] == "bad_credentials"

    # Failed audit must not contain any password string.
    db = TestingSession()
    try:
        aud_fail = db.query(Audit).filter_by(actor=login_id, action="password_change_failed").first()
        assert aud_fail is not None
        serialized = str(aud_fail.detail)
        assert wrong_pw not in serialized
        assert new_pw not in serialized
        assert "oldpassword123" not in serialized
    finally:
        db.close()

    r_ok = client.post("/api/auth/password", json={"old": "oldpassword123", "new": new_pw}, headers=h_old)
    assert r_ok.status_code == 200, r_ok.text
    h_new = {"Authorization": f"Bearer {r_ok.json()['token']}"}

    # Old token revoked; new token works; old password rejected on login; new password works.
    assert client.get("/api/staff/complaints", headers=h_old).status_code == 401
    assert client.get("/api/staff/complaints", headers=h_new).status_code == 200
    assert client.post("/api/auth/login", json={"login_id": login_id, "password": "oldpassword123"}).status_code == 401
    assert client.post("/api/auth/login", json={"login_id": login_id, "password": new_pw}).status_code == 200

    db = TestingSession()
    try:
        assert db.get(User, uid).token_version == 1
        assert db.query(Audit).filter_by(actor=login_id, action="password_changed").count() == 1
    finally:
        db.close()


def test_password_change_is_rate_limited_before_verification(env, monkeypatch):
    client, _, _, login_id = env
    _, h = login(client, login_id, "oldpassword123")
    from routers import staff as staff_router

    verify_calls = []
    real_check = staff_router.check_password

    def tracked_check(pw, stored):
        verify_calls.append(True)
        return real_check(pw, stored)

    monkeypatch.setattr(staff_router, "check_password", tracked_check)

    for _ in range(5):
        r = client.post(
            "/api/auth/password",
            json={"old": "wrongpassword123", "new": "newpassword456"},
            headers=h,
        )
        assert r.status_code == 400
    assert len(verify_calls) == 5

    # 6th call must be rejected with 429 BEFORE calling check_password/scrypt.
    r_limited = client.post(
        "/api/auth/password",
        json={"old": "wrongpassword123", "new": "newpassword456"},
        headers=h,
    )
    assert r_limited.status_code == 429 and r_limited.json()["detail"] == "too_many_requests"
    assert len(verify_calls) == 5


def test_concurrent_logout_and_password_change_version_race(env, monkeypatch):
    client, TestingSession, uid, login_id = env
    _, h = login(client, login_id, "oldpassword123")
    from routers import staff as staff_router

    # 1. Deterministic race: simulate logout committing while check_password() runs.
    real_check = staff_router.check_password

    def racing_check(pw, stored):
        other = TestingSession()
        try:
            other.query(User).filter(User.id == uid).update(
                {"token_version": User.token_version + 1},
                synchronize_session=False,
            )
            other.commit()
        finally:
            other.close()
        return real_check(pw, stored)

    with monkeypatch.context() as mp:
        mp.setattr(staff_router, "check_password", racing_check)
        r_race = client.post(
            "/api/auth/password",
            json={"old": "oldpassword123", "new": "newpassword456"},
            headers=h,
        )
    assert r_race.status_code == 401 and r_race.json()["detail"] == "login_required"
    assert "token" not in r_race.json()

    db = TestingSession()
    try:
        assert db.get(User, uid).token_version == 1
        assert db.query(Audit).filter_by(actor=login_id, action="password_changed").count() == 0
    finally:
        db.close()
    assert client.post("/api/auth/login", json={"login_id": login_id, "password": "oldpassword123"}).status_code == 200
    assert client.post("/api/auth/login", json={"login_id": login_id, "password": "newpassword456"}).status_code == 401

    # 2. Simultaneous barrier-synchronized logout and password change with same token version.
    _, h2 = login(client, login_id, "oldpassword123")
    barrier = threading.Barrier(2)

    def do_logout():
        with TestClient(app) as c:
            barrier.wait()
            return c.post("/api/auth/logout", headers=h2)

    def do_pw_change():
        with TestClient(app) as c:
            barrier.wait()
            return c.post(
                "/api/auth/password",
                json={"old": "oldpassword123", "new": "newpassword789"},
                headers=h2,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_out = pool.submit(do_logout)
        f_pw = pool.submit(do_pw_change)
        r_out, r_pw = f_out.result(), f_pw.result()

    assert 500 not in (r_out.status_code, r_pw.status_code), (r_out.status_code, r_pw.status_code)
    assert sorted([r_out.status_code, r_pw.status_code]) in ([200, 401], [200, 503]), (r_out.status_code, r_pw.status_code)
    assert client.get("/api/staff/complaints", headers=h2).status_code == 401

    if r_pw.status_code == 200:
        winner_h = {"Authorization": f"Bearer {r_pw.json()['token']}"}
        assert client.get("/api/staff/complaints", headers=winner_h).status_code == 200
        assert client.post("/api/auth/login", json={"login_id": login_id, "password": "newpassword789"}).status_code == 200
    else:
        assert r_out.status_code == 200
        assert "token" not in r_pw.json()
        assert client.post("/api/auth/login", json={"login_id": login_id, "password": "oldpassword123"}).status_code == 200

    db = TestingSession()
    try:
        assert db.get(User, uid).token_version == 2
    finally:
        db.close()


def test_officer_a_logout_does_not_revoke_officer_b(env):
    client, TestingSession, uid_a, login_a = env
    db = TestingSession()
    try:
        b = User(
            login_id="AUTH_OFF_B",
            name="Auth Officer B",
            role="officer",
            department="Public Works",
            password_hash=hash_password("officerBpass1"),
        )
        db.add(b)
        db.commit()
        uid_b = b.id
    finally:
        db.close()

    _, h_a = login(client, login_a, "oldpassword123")
    _, h_b = login(client, "AUTH_OFF_B", "officerBpass1")

    assert client.post("/api/auth/logout", headers=h_a).status_code == 200
    assert client.get("/api/staff/complaints", headers=h_a).status_code == 401
    assert client.get("/api/staff/complaints", headers=h_b).status_code == 200

    db = TestingSession()
    try:
        assert db.get(User, uid_a).token_version == 1
        assert db.get(User, uid_b).token_version == 0
    finally:
        db.close()


def test_database_error_rolls_back_logout_and_password_change(env, monkeypatch):
    client, TestingSession, uid, login_id = env
    _, h = login(client, login_id, "oldpassword123")
    events = []
    real_rollback = OrmSession.rollback

    def failing_commit(self):
        events.append("commit_error")
        raise OperationalError("UPDATE users", {}, Exception("database is locked"))

    def tracked_rollback(self):
        events.append("rollback")
        return real_rollback(self)

    with monkeypatch.context() as mp:
        mp.setattr(OrmSession, "commit", failing_commit)
        mp.setattr(OrmSession, "rollback", tracked_rollback)

        events.clear()
        r_out = client.post("/api/auth/logout", headers=h)
        assert r_out.status_code == 503 and r_out.json()["detail"] == "database_error"
        assert "commit_error" in events, events
        err_idx = events.index("commit_error")
        assert "rollback" in events[:err_idx], events
        assert "rollback" in events[err_idx + 1:], events

        events.clear()
        r_pw = client.post(
            "/api/auth/password",
            json={"old": "oldpassword123", "new": "newpassword456"},
            headers=h,
        )
        assert r_pw.status_code == 503 and r_pw.json()["detail"] == "database_error"
        assert "commit_error" in events, events
        err_idx = events.index("commit_error")
        assert "rollback" in events[:err_idx], events
        assert "rollback" in events[err_idx + 1:], events

    db = TestingSession()
    try:
        assert db.get(User, uid).token_version == 0
        assert db.query(Audit).filter(Audit.action.in_(["logout", "password_changed"])).count() == 0
    finally:
        db.close()
    assert client.get("/api/staff/complaints", headers=h).status_code == 200
    assert client.post("/api/auth/login", json={"login_id": login_id, "password": "oldpassword123"}).status_code == 200
