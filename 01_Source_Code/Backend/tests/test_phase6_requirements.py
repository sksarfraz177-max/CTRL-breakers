"""Phase 6 regression tests:
1. Admin category & SLA policy management (RBAC, validation, override applied at submit, fallback to catalog).
2. Track view includes department without leaking private officer/internal fields.
3. Citizen photo upload retry after failed upload without duplicate complaint creation.
4. Admin individual publish/hide RBAC and sensitive human-review restrictions.
"""
import atexit
import io
import os
import shutil
import sys
import tempfile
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
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import catalog  # noqa: E402
import database  # noqa: E402
from database import get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, User  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import evidence  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


@pytest.fixture()
def env(tmp_path, monkeypatch):
    _hits.clear()
    db_file = tmp_path / "p6.db"
    up_dir = tmp_path / "up"
    up_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(evidence, "ROOT", up_dir)
    monkeypatch.setenv("DEV_OTP", "1")
    monkeypatch.setenv("ENV", "test")

    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=eng)
    orig_engine = database.engine
    database.engine = eng
    try:
        database.init_db()
        db = Session()
        try:
            db.add_all([
                User(login_id="P6_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1")),
                User(login_id="P6_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11")),
                User(login_id="P6_OFF", name="Officer", role="officer", department="Water Supply",
                     password_hash=hash_password("OffPass!11")),
            ])
            db.commit()
        finally:
            db.close()

        def _override():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = _override
        with TestClient(app) as client:
            yield client, Session
    finally:
        app.dependency_overrides.clear()
        database.engine = orig_engine
        eng.dispose()


def _login(client, login_id, password):
    r = client.post("/api/auth/login", json={"login_id": login_id, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _otp_token(client, phone="9876543210", purpose="submit"):
    s = client.post("/api/otp/send", json={"phone": phone})
    assert s.status_code == 200, s.text
    v = client.post("/api/otp/verify", json={"phone": phone, "code": s.json()["dev_code"], "purpose": purpose})
    assert v.status_code == 200, v.text
    return v.json()["otp_token"]


def _jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (15, 45, 89)).save(buf, format="JPEG")
    return buf.getvalue()


def test_admin_categories_sla_override_validation_and_fallback(env):
    client, Session = env
    adm = _login(client, "P6_ADM", "AdminPass!1")
    ver = _login(client, "P6_VER", "VerPass!11")
    off = _login(client, "P6_OFF", "OffPass!11")

    # RBAC: only admin can view or edit SLA policy.
    for hdr in (ver, off):
        assert client.get("/api/admin/categories", headers=hdr).status_code == 403
        assert client.put("/api/admin/categories/sla", json={"overrides": {"water": 12}}, headers=hdr).status_code == 403

    cats = client.get("/api/admin/categories", headers=adm)
    assert cats.status_code == 200
    water = next(x for x in cats.json() if x["key"] == "water")
    assert water["department"] == "Water Supply"
    assert water["default_sla"] == catalog.CATEGORIES["water"]["sla"]
    assert water["override_sla"] is None
    assert water["effective_sla"] == water["default_sla"]

    # Validation rejects unknown category, 0, negative, >2160, and boolean.
    for bad in (
        {"unknown_cat": 12},
        {"water": 0},
        {"water": -5},
        {"water": 2161},
        {"water": True},
    ):
        assert client.put("/api/admin/categories/sla", json={"overrides": bad}, headers=adm).status_code == 422

    # Set override -> 12h; submit complaint -> sla_due reflects ~12h.
    r_set = client.put("/api/admin/categories/sla", json={"overrides": {"water": 12}}, headers=adm)
    assert r_set.status_code == 200
    c1 = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543211"), json={
        "title": "Water leak override test",
        "description": "Drinking water pipe leaking near Gate 1 since morning.",
        "language": "en",
        "category": "water",
        "subcategory": "leakage",
        "area": "Shivaji Nagar",
        "latitude": 18.559,
        "longitude": 73.786,
        "gps_accuracy": 15.0,
        "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "otp_token": _otp_token(client, "9876543211"),
    })
    assert c1.status_code == 200, c1.text

    # Clear override -> reverts to catalog default (48h).
    r_clr = client.put("/api/admin/categories/sla", json={"overrides": {"water": None}}, headers=adm)
    assert r_clr.status_code == 200
    c2 = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543212"), json={
        "title": "Water leak default test",
        "description": "Clean water pipe leaking near Gate 2 since morning.",
        "language": "en",
        "category": "water",
        "subcategory": "leakage",
        "area": "Kothrud",
        "latitude": 18.559,
        "longitude": 73.786,
        "gps_accuracy": 15.0,
        "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "otp_token": _otp_token(client, "9876543212"),
    })
    assert c2.status_code == 200, c2.text

    db = Session()
    try:
        r1 = db.get(Complaint, int(c1.json()["ref"].split("-")[1]) - 1000)
        r2 = db.get(Complaint, int(c2.json()["ref"].split("-")[1]) - 1000)
        h1 = (r1.sla_due - r1.created_at).total_seconds() / 3600
        h2 = (r2.sla_due - r2.created_at).total_seconds() / 3600
        assert abs(h1 - 12.0) < 0.05
        assert abs(h2 - catalog.CATEGORIES["water"]["sla"]) < 0.05
    finally:
        db.close()


def test_track_department_privacy_and_photo_retry_without_duplicate(env):
    client, Session = env
    sub = client.post("/api/complaints/", headers=citizen_headers_for_phone("9876543213"), json={
        "title": "Streetlight dark on Main Road",
        "description": "Two streetlights are not working on Main Road near park.",
        "language": "en",
        "category": "electricity",
        "subcategory": "streetlight",
        "area": "Baner",
        "latitude": 18.559,
        "longitude": 73.786,
        "gps_accuracy": 15.0,
        "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "otp_token": _otp_token(client, "9876543213"),
    })
    assert sub.status_code == 200, sub.text
    ref = sub.json()["ref"]
    code = sub.json()["tracking_code"]

    # Track response includes department and excludes private/internal fields.
    tr = client.post("/api/complaints/track", json={"complaint_id": ref, "tracking_code": code})
    assert tr.status_code == 200, tr.text
    body = tr.json()
    assert body["department"] == "Electricity"
    for forbidden in ("officer_id", "phone", "tracking_code", "latitude", "longitude", "ai_trace", "sensitive", "address"):
        assert forbidden not in body

    # First photo attempt fails (invalid non-image bytes); complaint count stays 1.
    bad_up = client.post(
        f"/api/complaints/{ref}/photo",
        data={"tracking_code": code},
        files={"photo": ("bad.jpg", b"not-an-image", "image/jpeg")},
    )
    assert bad_up.status_code == 400

    # Retry succeeds with the same ref & tracking code without creating a duplicate complaint.
    good_up = client.post(
        f"/api/complaints/{ref}/photo",
        data={"tracking_code": code},
        files={"photo": ("ok.jpg", _jpeg_bytes(), "image/jpeg")},
    )
    assert good_up.status_code == 200, good_up.text

    db = Session()
    try:
        assert db.query(Complaint).count() == 1
    finally:
        db.close()


def test_admin_individual_publish_hide_and_sensitive_restriction(env):
    client, Session = env
    adm = _login(client, "P6_ADM", "AdminPass!1")
    ver = _login(client, "P6_VER", "VerPass!11")
    off = _login(client, "P6_OFF", "OffPass!11")

    db = Session()
    try:
        normal = Complaint(
            title="Normal complaint",
            description="Water pipe leak near park gate.",
            category="water",
            subcategory="leakage",
            department="Water Supply",
            status="Resolved",
            area="Kothrud",
            sensitive=False,
            human_reviewed=False,
            visible=False,
        )
        sens = Complaint(
            title="Sensitive case",
            description="Bribe allegation at counter.",
            category="other",
            subcategory="general",
            department="General Administration",
            status="Pending Verification",
            area="Ward 1",
            sensitive=True,
            human_reviewed=False,
            visible=False,
        )
        db.add_all([normal, sens])
        db.commit()
        nid, sid = normal.id, sens.id
    finally:
        db.close()

    # Non-admin roles cannot publish/hide.
    for hdr in (ver, off):
        assert client.post("/api/admin/visibility", json={"ids": [nid], "visible": True}, headers=hdr).status_code == 403

    # Unreviewed sensitive complaint cannot be published.
    r_sens = client.post("/api/admin/visibility", json={"ids": [sid], "visible": True}, headers=adm)
    assert r_sens.status_code == 409
    assert r_sens.json()["detail"] == "review_required"

    # Individual publish -> appears publicly with note; hide -> clears note & photos.
    r_pub = client.post(
        "/api/admin/visibility",
        json={"ids": [nid], "visible": True, "public_photos": True, "public_note": "Pipe fixed"},
        headers=adm,
    )
    assert r_pub.status_code == 200
    pub_list = client.get("/api/public/complaints").json()
    assert [x["ref"] for x in pub_list] == [f"GRV-{1000 + nid}"]
    assert pub_list[0]["note"] == "Pipe fixed"

    r_hide = client.post("/api/admin/visibility", json={"ids": [nid], "visible": False}, headers=adm)
    assert r_hide.status_code == 200
    assert client.get("/api/public/complaints").json() == []
    db = Session()
    try:
        refreshed = db.get(Complaint, nid)
        assert refreshed.visible is False
        assert refreshed.public_note is None
        assert refreshed.public_photos is False
    finally:
        db.close()
