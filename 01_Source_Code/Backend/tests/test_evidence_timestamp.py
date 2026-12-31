"""Security regression tests for authoritative server receipt timestamps in evidence."""
import atexit
import io
import os
import shutil
import sys
import tempfile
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
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageChops  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from starlette.datastructures import UploadFile  # noqa: E402

from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, Evidence, User, now  # noqa: E402
from security import hash_password  # noqa: E402
from services import evidence  # noqa: E402
from services.workflow import ref  # noqa: E402


def make_jpeg(color="green") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), color).save(buf, "JPEG")
    return buf.getvalue()


def make_upload(data: bytes, filename="photo.jpg") -> UploadFile:
    return UploadFile(filename=filename, file=io.BytesIO(data))


@pytest.fixture()
def env(monkeypatch):
    tmp = tempfile.mkdtemp()
    engine = create_engine(f"sqlite:///{tmp}/evidence.db", connect_args={"check_same_thread": False})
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
            login_id="EV_OFF_1",
            name="Evidence Officer",
            role="officer",
            department="Water Supply",
            password_hash=hash_password("password123"),
        )
        db.add(officer)
        db.flush()

        complaint = Complaint(
            title="Pipe leakage",
            description="Water pipe leaking near bus stand for two days",
            language="en",
            category="water",
            subcategory="leakage",
            department="Water Supply",
            status="In Progress",
            area="Ward 4",
            latitude=19.15,
            longitude=77.31,
            officer_id=officer.id,
            created_at=now() - timedelta(hours=1),
            sla_due=now() + timedelta(hours=47),
        )
        db.add(complaint)
        db.commit()
        cref = ref(complaint)
        cid = complaint.id
        uid = officer.id
        login_id = officer.login_id
        db.close()
        db = None

        with TestClient(app) as client:
            r = client.post("/api/auth/login", json={"login_id": login_id, "password": "password123"})
            assert r.status_code == 200, r.text
            headers = {"Authorization": "Bearer " + r.json()["token"]}
            yield client, headers, cref, cid, uid, TestingSession
    finally:
        if db is not None:
            db.close()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        shutil.rmtree(tmp, ignore_errors=True)


def test_watermark_uses_server_receipt_time_not_forged_client_timestamp(monkeypatch, env):
    _, _, cref, cid, uid, TestingSession = env
    fixed_server_utc = datetime(2026, 12, 23, 10, 30, tzinfo=timezone.utc)
    forged_past_utc = datetime(2019, 1, 1, 0, 0, tzinfo=timezone.utc)
    seen_lines = []

    real_stamp = evidence._stamp

    def capture_stamp(img, lines):
        seen_lines.append(list(lines))
        return real_stamp(img, lines)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_server_utc if tz is None else fixed_server_utc.astimezone(tz)

    monkeypatch.setattr(evidence, "_stamp", capture_stamp)
    monkeypatch.setattr(evidence, "datetime", FixedDateTime)

    db = TestingSession()
    try:
        complaint = db.get(Complaint, cid)
        user = db.get(User, uid)
        raw = make_jpeg("navy")
        ev_honest = evidence.save(make_upload(raw), complaint, "after", user, 19.15, 77.31, 10, fixed_server_utc)
        ev_forged = evidence.save(make_upload(raw), complaint, "after", user, 19.15, 77.31, 10, forged_past_utc)
    finally:
        db.close()

    # Expected IST is 2026-12-23 04:00 PM IST (UTC +05:30).
    expected_line = "Server Received: 23-12-2026   04:00 PM IST"
    assert len(seen_lines) == 4  # staff + public copy for each upload
    for lines in seen_lines:
        assert f"Complaint ID: {cref}" in lines
        assert expected_line in lines
        assert all("2019" not in line for line in lines)
    assert any("Device GPS (unverified):" in line for line in seen_lines[0])
    assert all("GPS" not in line for line in seen_lines[1])  # public copy excludes GPS

    # Forged client timestamp produces byte-identical stamped image pixels.
    for suffix in (".jpg", ".public.jpg"):
        with Image.open(f"{ev_honest.path}{suffix}") as raw_a, Image.open(f"{ev_forged.path}{suffix}") as raw_b:
            img_a = raw_a.convert("RGB")
            img_b = raw_b.convert("RGB")
            assert ImageChops.difference(img_a, img_b).getbbox() is None

    # Server receipt time stored as naive UTC; forged capture time kept separately and flagged.
    assert ev_forged.received_at == fixed_server_utc.replace(tzinfo=None)
    assert ev_forged.captured_at == forged_past_utc.replace(tzinfo=None)
    assert "clock_mismatch" in ev_forged.flags
    assert "clock_mismatch" not in ev_honest.flags


def test_offset_and_naive_timestamps_are_normalized_to_utc(monkeypatch, env):
    _, _, _, cid, uid, TestingSession = env
    fixed_server_utc = datetime(2026, 12, 23, 10, 30, tzinfo=timezone.utc)
    ist = timezone(timedelta(hours=5, minutes=30))
    same_instant_ist = datetime(2026, 12, 23, 16, 0, tzinfo=ist)
    naive_utc = datetime(2026, 12, 23, 10, 28)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_server_utc if tz is None else fixed_server_utc.astimezone(tz)

    monkeypatch.setattr(evidence, "datetime", FixedDateTime)

    db = TestingSession()
    try:
        complaint = db.get(Complaint, cid)
        user = db.get(User, uid)
        raw = make_jpeg("teal")
        ev_ist = evidence.save(make_upload(raw), complaint, "after", user, 19.15, 77.31, 10, same_instant_ist)
        ev_naive = evidence.save(make_upload(raw), complaint, "after", user, 19.15, 77.31, 10, naive_utc)
    finally:
        db.close()

    assert ev_ist.captured_at == datetime(2026, 12, 23, 10, 30)
    assert "clock_mismatch" not in ev_ist.flags
    assert ev_naive.captured_at == datetime(2026, 12, 23, 10, 28)
    assert "clock_mismatch" not in ev_naive.flags


def test_api_marks_client_captured_at_untrusted_and_preserves_upload_flow(env):
    client, headers, cref, _, _, _ = env
    forged = "2020-01-01T00:00:00+00:00"
    raw = make_jpeg("crimson")
    form = {"kind": "after", "latitude": 19.1501, "longitude": 77.3101, "accuracy": 10, "captured_at": forged}

    r = client.post(f"/api/officer/{cref}/evidence", data=form, files={"photo": ("p.jpg", raw, "image/jpeg")}, headers=headers)
    assert r.status_code == 200, r.text
    assert "clock_mismatch" in r.json()["flags"]

    # Duplicate photo check still works.
    dup = client.post(f"/api/officer/{cref}/evidence", data=form, files={"photo": ("p.jpg", raw, "image/jpeg")}, headers=headers)
    assert dup.status_code == 409

    # GPS mismatch flag still works.
    far_raw = make_jpeg("gold")
    far_form = {**form, "latitude": 19.2, "captured_at": datetime.now(timezone.utc).isoformat()}
    r_far = client.post(f"/api/officer/{cref}/evidence", data=far_form, files={"photo": ("f.jpg", far_raw, "image/jpeg")}, headers=headers)
    assert r_far.status_code == 200, r_far.text
    assert "gps_mismatch" in r_far.json()["flags"]
    assert "clock_mismatch" not in r_far.json()["flags"]

    # Detail response keeps both timestamps clearly separated and marks captured_at untrusted.
    detail = client.get(f"/api/staff/complaints/{cref}", headers=headers)
    assert detail.status_code == 200, detail.text
    ev_list = detail.json()["evidence"]
    assert len(ev_list) == 2
    first = ev_list[0]
    assert first["captured_at_trusted"] is False
    assert first["captured_at"].startswith("2020-01-01T00:00:00")
    assert not first["received_at"].startswith("2020-01-01")
    assert "clock_mismatch" in first["flags"]


def test_citizen_upload_without_captured_at_still_creates_all_files(env):
    _, _, _, cid, _, TestingSession = env
    db = TestingSession()
    try:
        complaint = db.get(Complaint, cid)
        ev = evidence.save(make_upload(make_jpeg("olive")), complaint, "citizen")
        db.add(ev)
        db.commit()
        assert db.query(Evidence).filter_by(id=ev.id).first() is not None
        assert ev.captured_at is None
        assert ev.received_at is not None
        assert ev.flags == []
        for suffix in (".orig", ".jpg", ".public.jpg"):
            assert Path(f"{ev.path}{suffix}").exists()
    finally:
        db.close()
