"""Security regression tests for thread-safe, memory-bounded rate limiting."""
import atexit
import io
import os
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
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
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import security  # noqa: E402
from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, User, now  # noqa: E402
from security import _MAX_HIT_KEYS, _hits, hash_password, limit  # noqa: E402
from services import evidence  # noqa: E402
from services.workflow import ref  # noqa: E402


def _make_jpeg(color="navy") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def reset_hits():
    _hits.clear()
    yield
    _hits.clear()


@pytest.fixture()
def env(monkeypatch):
    tmp = tempfile.mkdtemp()
    engine = create_engine(
        f"sqlite:///{tmp}/ratelimit.db",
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
    monkeypatch.setattr(evidence, "ROOT", Path(tmp) / "uploads")
    db = None

    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        db = TestingSession()

        officer = User(
            login_id="RL_OFF",
            name="Rate Officer",
            role="officer",
            department="Water Supply",
            password_hash=hash_password("password123"),
        )
        verifier = User(
            login_id="RL_VER",
            name="Rate Verifier",
            role="verifier",
            password_hash=hash_password("password123"),
        )
        db.add_all([officer, verifier])
        db.flush()

        c = Complaint(
            title="Pipe leak",
            description="Continuous pipe leak on main road near school",
            language="en",
            category="water",
            subcategory="leakage",
            department="Water Supply",
            status="In Progress",
            area="Ward 4",
            latitude=19.15,
            longitude=77.31,
            officer_id=officer.id,
            sensitive=True,
            human_reviewed=True,
            created_at=now() - timedelta(hours=1),
            sla_due=now() + timedelta(hours=47),
        )
        db.add(c)
        db.commit()
        cref = ref(c)
        db.close()
        db = None

        with TestClient(app) as client:
            def auth(login_id):
                r = client.post("/api/auth/login", json={"login_id": login_id, "password": "password123"})
                assert r.status_code == 200, r.text
                return {"Authorization": f"Bearer {r.json()['token']}"}

            headers = {"officer": auth("RL_OFF"), "verifier": auth("RL_VER")}
            yield client, headers, cref
    finally:
        if db is not None:
            db.close()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        shutil.rmtree(tmp, ignore_errors=True)


def test_expired_keys_are_cleaned_and_empty_keys_deleted(monkeypatch):
    clock = [100_000.0]
    monkeypatch.setattr(security.time, "monotonic", lambda: clock[0])

    # Single-key expiry deletes the key entry before checking times<=0 (does not re-insert).
    limit("single", 1, 60)
    assert "single" in _hits
    clock[0] += 61.0
    with pytest.raises(HTTPException) as exc:
        limit("single", 0, 60)
    assert exc.value.status_code == 429
    assert "single" not in _hits

    # Periodic cleanup removes expired unknown keys beyond threshold while preserving active keys.
    _hits.clear()
    stale_ts = clock[0] - 90_000.0
    for i in range(security._CLEANUP_THRESHOLD + 25):
        _hits[f"stale:{i}"] = [stale_ts]
    _hits["active_keep"] = [clock[0]]
    clock[0] += security._CLEANUP_INTERVAL + 1.0
    limit("trigger", 5, 60)

    assert "stale:0" not in _hits
    assert "active_keep" in _hits
    assert "trigger" in _hits
    assert len(_hits) == 2


def test_short_window_cleanup_and_24h_key_retention(monkeypatch):
    clock = [300_000.0]
    monkeypatch.setattr(security.time, "monotonic", lambda: clock[0])

    # Populate short-window (300s, 600s), 1-hour (3600s), and 24-hour (86400s) keys.
    limit("login:1.2.3.4:USER1", 8, 300)
    limit("otpverify:9876543210", 10, 600)
    limit("otpip:1.2.3.4", 20, 3600)
    limit("create:1.2.3.4", 30, 3600)
    limit("create_phone:9876543210", 10, 86400)
    # Fill to hard cap with expired 300s login keys.
    for i in range(_MAX_HIT_KEYS - len(_hits)):
        _hits[f"login:9.9.9.9:SPAM{i}"] = [clock[0]]

    # After 601s: 300s and 600s keys must be swept promptly; 3600s and 86400s keys MUST stay.
    clock[0] += 601.0
    limit("login:5.5.5.5:LEGIT", 8, 300)
    assert "login:1.2.3.4:USER1" not in _hits
    assert "otpverify:9876543210" not in _hits
    assert "login:9.9.9.9:SPAM0" not in _hits
    assert "otpip:1.2.3.4" in _hits
    assert "create:1.2.3.4" in _hits
    assert "create_phone:9876543210" in _hits
    assert "login:5.5.5.5:LEGIT" in _hits

    # After 3601s total: 3600s keys are swept, 24h create_phone key STILL stays protected.
    clock[0] += 3000.0
    with security._hits_lock:
        security._sweep_expired_locked(clock[0])
    assert "otpip:1.2.3.4" not in _hits
    assert "create:1.2.3.4" not in _hits
    assert "create_phone:9876543210" in _hits

    # After 86401s total: 24h create_phone key is finally swept.
    clock[0] += 82800.0
    with security._hits_lock:
        security._sweep_expired_locked(clock[0])
    assert "create_phone:9876543210" not in _hits


def test_concurrent_hard_cap_never_exceeds_limit(monkeypatch):
    clock = [400_000.0]
    monkeypatch.setattr(security.time, "monotonic", lambda: clock[0])

    # Leave exactly 1 free slot below _MAX_HIT_KEYS.
    for i in range(_MAX_HIT_KEYS - 1):
        _hits[f"active:{i}"] = [clock[0]]

    barrier = threading.Barrier(20)

    def attempt(i):
        barrier.wait()
        try:
            limit(f"login:2.2.2.2:NEW{i}", 8, 300)
            return 200
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(attempt, range(20)))

    assert codes.count(200) == 1, codes
    assert codes.count(429) == 19, codes
    assert len(_hits) == _MAX_HIT_KEYS
    assert "active:0" in _hits


def test_hard_cap_fails_closed_without_evicting_active_keys(monkeypatch):
    clock = [200_000.0]
    monkeypatch.setattr(security.time, "monotonic", lambda: clock[0])

    for i in range(_MAX_HIT_KEYS):
        _hits[f"active:{i}"] = [clock[0]]

    # New unknown key must fail closed with 429 and leave all active keys intact.
    with pytest.raises(HTTPException) as exc:
        limit("new:unknown", 5, 60)
    assert exc.value.status_code == 429 and exc.value.detail == "too_many_requests"
    assert len(_hits) == _MAX_HIT_KEYS
    assert "active:0" in _hits and "new:unknown" not in _hits

    # Once a slot expires, cleanup frees it and new keys are allowed again.
    _hits["active:0"] = [clock[0] - 90_000.0]
    limit("new:allowed", 5, 60)
    assert "active:0" not in _hits
    assert "new:allowed" in _hits
    assert "active:1" in _hits


def test_limiter_is_thread_safe():
    barrier = threading.Barrier(20)

    def hit(_):
        barrier.wait()
        try:
            limit("race", 5, 60)
            return 200
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(hit, range(20)))

    assert codes.count(200) == 5, codes
    assert codes.count(429) == 15, codes


def test_limiter_uses_monotonic_clock_not_wall_clock(monkeypatch):
    wall = [1_700_000_000.0]
    mono = [500.0]
    monkeypatch.setattr(security.time, "time", lambda: wall[0])
    monkeypatch.setattr(security.time, "monotonic", lambda: mono[0])

    limit("mono_key", 1, 60)
    # Large wall-clock jump forward must NOT expire the rate limit.
    wall[0] += 86_400.0
    with pytest.raises(HTTPException) as exc:
        limit("mono_key", 1, 60)
    assert exc.value.status_code == 429

    # Wall-clock jump backward must NOT prevent monotonic expiry.
    wall[0] -= 172_800.0
    mono[0] += 61.0
    limit("mono_key", 1, 60)


def test_hits_clear_resets_limiter_compatibly():
    assert isinstance(_hits, dict)
    limit("compat", 1, 60)
    with pytest.raises(HTTPException):
        limit("compat", 1, 60)
    _hits.clear()
    assert len(_hits) == 0
    limit("compat", 1, 60)


def test_otp_send_limit_remains_three_per_600s(env):
    client, _, _ = env
    for _ in range(3):
        r = client.post("/api/otp/send", json={"phone": "9876543210"})
        assert r.status_code == 200, r.text
    r4 = client.post("/api/otp/send", json={"phone": "9876543210"})
    assert r4.status_code == 429 and r4.json()["detail"] == "too_many_requests"


def test_otp_verify_limits_and_order(env, monkeypatch):
    client, _, _ = env
    db_calls = []

    # Per-phone limit: 10/600s.
    for _ in range(10):
        r = client.post("/api/otp/verify", json={"phone": "9876543210", "code": "123456"})
        assert r.status_code == 400, r.text
    r11 = client.post("/api/otp/verify", json={"phone": "9876543210", "code": "123456"})
    assert r11.status_code == 429 and r11.json()["detail"] == "too_many_requests"

    # Per-IP limit: 30/600s across different phone numbers.
    _hits.clear()
    for i in range(30):
        phone = f"98765432{i:02d}"
        r = client.post("/api/otp/verify", json={"phone": phone, "code": "123456"})
        assert r.status_code == 400, r.text

    # Confirm 31st call is rejected before DB reads.
    from sqlalchemy.orm import Session as OrmSession

    def boom_query(self, *args, **kwargs):
        db_calls.append(True)
        raise AssertionError("DB should not be queried after rate limit")

    with monkeypatch.context() as mp:
        mp.setattr(OrmSession, "query", boom_query)
        r31 = client.post("/api/otp/verify", json={"phone": "9876549999", "code": "123456"})
    assert r31.status_code == 429 and r31.json()["detail"] == "too_many_requests"
    assert db_calls == []


def test_citizen_photo_feedback_and_reopen_limits_before_db_or_image(env, monkeypatch):
    client, _, cref = env
    from routers import complaints as complaints_router

    raw = _make_jpeg("teal")
    save_calls = []
    owned_calls = []
    real_save = evidence.save

    def tracked_save(*args, **kwargs):
        save_calls.append(True)
        return real_save(*args, **kwargs)

    def fail_owned(*_args, **_kwargs):
        owned_calls.append(True)
        raise AssertionError("_owned should not run after rate limit")

    monkeypatch.setattr(evidence, "save", tracked_save)

    # Citizen photo: 20/IP/600s.
    for _ in range(20):
        r = client.post(
            f"/api/complaints/{cref}/photo",
            data={"tracking_code": "wrong"},
            files={"photo": ("p.jpg", raw, "image/jpeg")},
        )
        assert r.status_code == 404, r.text
    with monkeypatch.context() as mp:
        mp.setattr(complaints_router, "_owned", fail_owned)
        r_cphoto = client.post(
            f"/api/complaints/{cref}/photo",
            data={"tracking_code": "wrong"},
            files={"photo": ("p.jpg", raw, "image/jpeg")},
        )
    assert r_cphoto.status_code == 429 and save_calls == [] and owned_calls == []

    # Feedback: 30/IP/600s.
    _hits.clear()
    for _ in range(30):
        r = client.post("/api/complaints/feedback", json={"complaint_id": cref, "tracking_code": "wrong", "rating": 5})
        assert r.status_code == 404, r.text
    with monkeypatch.context() as mp:
        mp.setattr(complaints_router, "_owned", fail_owned)
        r_fb = client.post("/api/complaints/feedback", json={"complaint_id": cref, "tracking_code": "wrong", "rating": 5})
    assert r_fb.status_code == 429 and owned_calls == []

    # Reopen: 20/IP/600s.
    _hits.clear()
    for _ in range(20):
        r = client.post(
            "/api/complaints/reopen",
            json={"complaint_id": cref, "tracking_code": "wrong", "reason": "Still leaking badly"},
        )
        assert r.status_code == 404, r.text
    with monkeypatch.context() as mp:
        mp.setattr(complaints_router, "_owned", fail_owned)
        r_reopen = client.post(
            "/api/complaints/reopen",
            json={"complaint_id": cref, "tracking_code": "wrong", "reason": "Still leaking badly"},
        )
    assert r_reopen.status_code == 429 and owned_calls == []


def test_staff_upload_limits_run_before_image_processing(env, monkeypatch):
    client, h, cref = env
    raw = _make_jpeg("olive")
    form = {
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    save_calls = []

    def fail_save(*_args, **_kwargs):
        save_calls.append(True)
        raise AssertionError("evidence.save should not run after rate limit")

    # Officer evidence: 30/user/600s.
    for _ in range(30):
        r = client.post(
            f"/api/officer/{cref}/evidence",
            data={**form, "kind": "after"},
            files={"photo": ("o.jpg", raw, "image/jpeg")},
            headers=h["officer"],
        )
        assert r.status_code in (200, 409), r.text

    with monkeypatch.context() as mp:
        mp.setattr(evidence, "save", fail_save)
        r_off = client.post(
            f"/api/officer/{cref}/evidence",
            data={**form, "kind": "after"},
            files={"photo": ("o.jpg", raw, "image/jpeg")},
            headers=h["officer"],
        )
    assert r_off.status_code == 429 and save_calls == []

    # Verifier photo: 30/user/600s. Transition complaint into a valid verification stage first.
    _hits.clear()
    r_sub = client.post(
        f"/api/officer/{cref}/submit",
        json={"text": "Submitted resolution for verification"},
        headers=h["officer"],
    )
    assert r_sub.status_code == 200, r_sub.text
    for _ in range(30):
        r = client.post(
            f"/api/verifier/{cref}/photo",
            data=form,
            files={"photo": ("v.jpg", raw, "image/jpeg")},
            headers=h["verifier"],
        )
        assert r.status_code == 200, r.text

    with monkeypatch.context() as mp:
        mp.setattr(evidence, "save", fail_save)
        r_ver = client.post(
            f"/api/verifier/{cref}/photo",
            data=form,
            files={"photo": ("v.jpg", raw, "image/jpeg")},
            headers=h["verifier"],
        )
    assert r_ver.status_code == 429 and save_calls == []


def test_login_ip_level_limit_caps_rotating_login_ids(env):
    client, _, _ = env
    # The env fixture logs in 2 staff accounts from this IP; clear hits so we test the full 30-request cap.
    _hits.clear()
    # 30 attempts across distinct login IDs from the same IP are permitted to reach auth check (401).
    for i in range(30):
        r = client.post("/api/auth/login", json={"login_id": f"NOUSER_{i}", "password": "wrongpassword"})
        assert r.status_code == 401, (i, r.status_code, r.text)
    # 31st attempt from the same IP must be rejected with 429 even for a brand-new login_id.
    r31 = client.post("/api/auth/login", json={"login_id": "NOUSER_NEW", "password": "wrongpassword"})
    assert r31.status_code == 429 and r31.json()["detail"] == "too_many_requests"


def test_officer_evidence_limit_is_isolated_per_officer(env):
    client, h, cref = env
    # Authenticate a second officer via a temporary DB record using the same app dependency override.
    from database import get_db as dep_get_db
    from models import User as UserModel

    gen = app.dependency_overrides[dep_get_db]()
    db = next(gen)
    try:
        other = UserModel(
            login_id="RL_OFF_2",
            name="Rate Officer 2",
            role="officer",
            department="Water Supply",
            password_hash=hash_password("password123"),
        )
        db.add(other)
        db.commit()
    finally:
        try:
            next(gen)
        except StopIteration:
            pass

    r_login = client.post("/api/auth/login", json={"login_id": "RL_OFF_2", "password": "password123"})
    assert r_login.status_code == 200, r_login.text
    h_other = {"Authorization": f"Bearer {r_login.json()['token']}"}

    raw = _make_jpeg("indigo")
    form = {
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }

    # Exhaust officer 1's 30/600s limit.
    for _ in range(30):
        r = client.post(
            f"/api/officer/{cref}/evidence",
            data={**form, "kind": "after"},
            files={"photo": ("o.jpg", raw, "image/jpeg")},
            headers=h["officer"],
        )
        assert r.status_code in (200, 409), r.text
    assert client.post(
        f"/api/officer/{cref}/evidence",
        data={**form, "kind": "after"},
        files={"photo": ("o.jpg", raw, "image/jpeg")},
        headers=h["officer"],
    ).status_code == 429

    # Officer 2 must NOT be throttled (gets 404 from visible_to, not 429).
    r_other = client.post(
        f"/api/officer/{cref}/evidence",
        data={**form, "kind": "after"},
        files={"photo": ("o2.jpg", raw, "image/jpeg")},
        headers=h_other,
    )
    assert r_other.status_code == 404, (r_other.status_code, r_other.text)
