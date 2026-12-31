"""Comprehensive tests for Task 2: Mandatory GPS location capture & validation."""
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
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/gps_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-mandatory-gps-tests")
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
from models import Audit, Complaint, User  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import ai  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _fresh_ts(delta: timedelta = timedelta(0)) -> str:
    return (datetime.now(timezone.utc) + delta).isoformat()


def _valid_gps(**overrides) -> dict:
    base = {
        "latitude": 18.5590,
        "longitude": 73.7868,
        "gps_accuracy": 18.5,
        "gps_captured_at": _fresh_ts(),
    }
    base.update(overrides)
    return base


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/gps.db", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = TestingSession()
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
            yield client, TestingSession
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        engine.dispose()


def _submit_token(client: TestClient, phone: str = "9876543210") -> str:
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    return client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"}).json()["otp_token"]


def test_meta_exposes_max_gps_accuracy(env):
    client, _ = env
    r = client.get("/api/meta")
    assert r.status_code == 200
    assert r.json()["max_gps_accuracy_m"] == 100.0


def test_valid_gps_persisted_private_publicly_and_redacted_for_sensitive_verifier(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, Session = env
    db = Session()
    try:
        db.add_all([
            User(login_id="GPS_ADM", name="Admin", role="admin", password_hash=hash_password("password123")),
            User(login_id="GPS_VER", name="Verifier", role="verifier", password_hash=hash_password("password123")),
        ])
        db.commit()
    finally:
        db.close()

    tok = _submit_token(client, "9876543201")
    gps = _valid_gps(latitude=18.559123, longitude=73.786789, gps_accuracy=14.2)
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543201"), json={
        "title": "Water leak near Baner",
        "description": "Main water pipe leaking badly near Baner Road since yesterday.",
        "language": "en",
        "area": "Baner",
        "street": "Baner Road",
        "otp_token": tok,
        **gps,
    })
    assert r.status_code == 200, r.text
    cref = r.json()["ref"]

    db = Session()
    try:
        c = db.query(Complaint).first()
        assert c.latitude == pytest.approx(18.559123)
        assert c.longitude == pytest.approx(73.786789)
        assert c.gps_accuracy == pytest.approx(14.2)
        assert c.gps_captured_at is not None
        # Audit log must NOT leak raw latitude/longitude.
        for a in db.query(Audit).filter_by(target=cref):
            assert "18.559123" not in str(a.detail)
            assert "73.786789" not in str(a.detail)
        c.visible = True
        c.status = "Resolved"
        db.commit()
    finally:
        db.close()

    # Public feed & hotspots NEVER expose precise citizen GPS coordinates or metadata.
    pub = client.get("/api/public/complaints").json()
    assert len(pub) == 1
    for secret in ("latitude", "longitude", "gps_accuracy", "gps_captured_at"):
        assert secret not in pub[0]
    hs = client.get("/api/public/hotspots").json()
    assert hs["coordinates_exposed"] is False

    # Authorized staff sees GPS marked explicitly as unverified device-reported data.
    adm_tok = client.post("/api/auth/login", json={"login_id": "GPS_ADM", "password": "password123"}).json()["token"]
    detail = client.get(f"/api/staff/complaints/{cref}", headers={"Authorization": f"Bearer {adm_tok}"}).json()
    assert detail["latitude"] == pytest.approx(18.559123)
    assert detail["longitude"] == pytest.approx(73.786789)
    assert detail["gps_accuracy"] == pytest.approx(14.2)
    assert detail["gps_captured_at"] is not None
    assert detail["gps_trusted"] is False

    # Unreviewed sensitive complaint redacts GPS metadata from verifier.
    sens_tok = _submit_token(client, "9876543202")
    rs = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543202"), json={
        "title": "Bribe demand report",
        "description": "Officer demanded a bribe to repair the streetlight near Baner Road.",
        "language": "en",
        "area": "Baner",
        "otp_token": sens_tok,
        **_valid_gps(),
    })
    assert rs.status_code == 200
    sref = rs.json()["ref"]
    ver_tok = client.post("/api/auth/login", json={"login_id": "GPS_VER", "password": "password123"}).json()["token"]
    vd = client.get(f"/api/staff/complaints/{sref}", headers={"Authorization": f"Bearer {ver_tok}"}).json()
    assert vd["latitude"] is None
    assert vd["longitude"] is None
    assert vd["gps_accuracy"] is None
    assert vd["gps_captured_at"] is None
    assert vd["gps_trusted"] is False


def test_missing_coordinates_manual_address_only_rejected_without_consuming_otp(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, _ = env
    tok = _submit_token(client, "9876543210")

    base = {
        "title": "Water pipe leak",
        "description": "Water pipe leaking badly near Baner Road for 2 days.",
        "language": "en",
        "area": "Baner",
        "street": "Baner Road",
        "landmark": "Ganesh Mandir",
        "ward": "Ward 4",
        "address": "House No. 12, Baner Road",
        "otp_token": tok,
    }

    # Missing all GPS fields
    assert client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json=base).status_code == 422
    # Missing longitude
    assert client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**base, "latitude": 18.55, "gps_accuracy": 15, "gps_captured_at": _fresh_ts()}).status_code == 422
    # Missing accuracy
    assert client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**base, "latitude": 18.55, "longitude": 73.78, "gps_captured_at": _fresh_ts()}).status_code == 422
    # Missing timestamp
    assert client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**base, "latitude": 18.55, "longitude": 73.78, "gps_accuracy": 15}).status_code == 422

    # Because 422 runs before OTP consumption, the SAME token still works once valid GPS is supplied!
    ok_resp = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543210"), json={**base, **_valid_gps()})
    assert ok_resp.status_code == 200, ok_resp.text


@pytest.mark.parametrize("bad_gps", [
    {"latitude": 91.0, "longitude": 73.78, "gps_accuracy": 15, "gps_captured_at": _fresh_ts()},
    {"latitude": -91.0, "longitude": 73.78, "gps_accuracy": 15, "gps_captured_at": _fresh_ts()},
    {"latitude": 18.55, "longitude": 181.0, "gps_accuracy": 15, "gps_captured_at": _fresh_ts()},
    {"latitude": 18.55, "longitude": -181.0, "gps_accuracy": 15, "gps_captured_at": _fresh_ts()},
    {"latitude": True, "longitude": 73.78, "gps_accuracy": 15, "gps_captured_at": _fresh_ts()},
    {"latitude": 18.55, "longitude": 73.78, "gps_accuracy": 0, "gps_captured_at": _fresh_ts()},
    {"latitude": 18.55, "longitude": 73.78, "gps_accuracy": -5, "gps_captured_at": _fresh_ts()},
    {"latitude": 18.55, "longitude": 73.78, "gps_accuracy": 150.0, "gps_captured_at": _fresh_ts()},
    {"latitude": 18.55, "longitude": 73.78, "gps_accuracy": 15, "gps_captured_at": _fresh_ts(timedelta(hours=-48))},
    {"latitude": 18.55, "longitude": 73.78, "gps_accuracy": 15, "gps_captured_at": _fresh_ts(timedelta(hours=2))},
    {"latitude": 18.55, "longitude": 73.78, "gps_accuracy": 15, "gps_captured_at": "not-a-timestamp"},
    {"latitude": None, "longitude": 73.78, "gps_accuracy": 15, "gps_captured_at": _fresh_ts()},
])
def test_invalid_gps_payloads_rejected_422(env, bad_gps):
    client, _ = env
    tok = _submit_token(client, "9876543222")
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543222"), json={
        "title": "Road pothole",
        "description": "Huge pothole causing traffic near Baner Road.",
        "language": "en",
        "area": "Baner",
        "otp_token": tok,
        **bad_gps,
    })
    assert r.status_code == 422, (bad_gps, r.status_code, r.text)


def test_gps_integrated_with_understand_duplicate_preview_without_leaking_coords(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, _ = env
    tok = _submit_token(client, "9876543233")
    r1 = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543233"), json={
        "title": "Pipe burst near school",
        "description": "Drinking water pipe leaking heavily near the primary school.",
        "language": "en",
        "area": "Baner",
        "otp_token": tok,
        **_valid_gps(latitude=18.5590, longitude=73.7868, gps_accuracy=10.0),
    })
    assert r1.status_code == 200
    first_ref = r1.json()["ref"]

    # Second citizen submits /ai/understand preview ~20m away with matching issue -> duplicate detected, no coords leaked!
    u = client.post("/api/ai/understand", json={
        "text": "Drinking water pipe leaking heavily near the primary school.",
        "area": "Baner",
        "latitude": 18.5591,
        "longitude": 73.7869,
    })
    assert u.status_code == 200, u.text
    dups = u.json()["duplicates"]
    assert any(d["ref"] == first_ref for d in dups), dups
    assert all("latitude" not in d and "longitude" not in d for d in dups)


def test_alembic_migration_0010_roundtrip_preserves_existing_rows(tmp_path):
    db_file = tmp_path / "mig0010.db"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "0009_evidence_dispositions")
    con = sqlite3.connect(str(db_file))
    try:
        con.execute(
            "INSERT INTO complaints (id, title, description, area, status, latitude, longitude) "
            "VALUES (1, 'Legacy GPS row', 'Old complaint before accuracy column', 'Baner', 'Pending Verification', 18.55, 73.78)"
        )
        con.commit()
    finally:
        con.close()

    command.upgrade(cfg, "0010_complaint_gps_metadata")
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        cols = {c["name"] for c in inspect(eng).get_columns("complaints")}
        assert {"gps_accuracy", "gps_captured_at"}.issubset(cols)
        with eng.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT title, latitude, longitude, gps_accuracy, gps_captured_at FROM complaints WHERE id=1"
            ).fetchone()
            assert row == ("Legacy GPS row", 18.55, 73.78, None, None)
    finally:
        eng.dispose()

    command.downgrade(cfg, "0009_evidence_dispositions")
    eng2 = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        cols2 = {c["name"] for c in inspect(eng2).get_columns("complaints")}
        assert "gps_accuracy" not in cols2 and "gps_captured_at" not in cols2
    finally:
        eng2.dispose()
