"""Comprehensive tests for Task 3: Community Voice Intelligence (multi-citizen aggregation)."""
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
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/cv_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-community-voice-tests")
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
from models import Complaint, GrievanceGroup, GrievanceGroupMember, User  # noqa: E402
from security import _hits, hash_password
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402
from services import ai, community_voice  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _fresh_ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def _gps(lat: float = 18.5590, lon: float = 73.7868, acc: float = 12.0) -> dict:
    return {
        "latitude": lat,
        "longitude": lon,
        "gps_accuracy": acc,
        "gps_captured_at": _fresh_ts(),
    }


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/cv.db", connect_args={"check_same_thread": False})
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
                User(login_id="CV_ADM", name="Admin", role="admin", password_hash=hash_password("password123")),
                User(login_id="CV_VER", name="Verifier", role="verifier", password_hash=hash_password("password123")),
                User(login_id="CV_OFF1", name="Officer 1", role="officer", department="Water Supply", password_hash=hash_password("password123")),
                User(login_id="CV_OFF2", name="Officer 2", role="officer", department="Water Supply", password_hash=hash_password("password123")),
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


def _login(client: TestClient, login_id: str) -> dict:
    tok = client.post("/api/auth/login", json={"login_id": login_id, "password": "password123"}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def _submit(client: TestClient, phone: str, **overrides) -> dict:
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    tok = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"}).json()["otp_token"]
    body = {
        "title": "Water pipe leak",
        "description": "Main water pipe leaking badly near Ganesh Mandir on Baner Road.",
        "language": "en",
        "area": "Baner",
        "street": "Baner Road",
        "landmark": "Ganesh Mandir",
        "otp_token": tok,
        **_gps(),
        **overrides,
    }
    r = client.post("/api/complaints/", json=body, headers=citizen_headers_for_phone(phone))
    assert r.status_code == 200, r.text
    return r.json()


def test_cross_lingual_same_location_grouping_confirm_reject_and_independent_tracking(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, Session = env
    adm_h = _login(client, "CV_ADM")
    ver_h = _login(client, "CV_VER")

    # Citizen 1 reports in English
    c1 = _submit(
        client,
        "9876541001",
        title="Water pipe leak near Ganesh Mandir",
        description="Main water pipe leaking badly near Ganesh Mandir on Baner Road.",
        language="en",
        **_gps(18.5590, 73.7868),
    )
    assert "common_grievance" not in c1  # First report alone does not create a group.

    # Citizen 2 reports same issue ~20m away in Marathi!
    c2 = _submit(
        client,
        "9876541002",
        title="गणेश मंदिराजवळ पाणी गळती",
        description="बानेर रोडवर गणेश मंदिराजवळ पाण्याची पाईप गळत आहे.",
        language="mr",
        **_gps(18.5591, 73.7869),
    )
    assert "common_grievance" in c2
    gcode = c2["common_grievance"]["group_code"]
    assert gcode.startswith("GRP-")
    assert c2["common_grievance"]["group_status"] == "pending_review"
    assert c2["common_grievance"]["independent_tracking"] is True
    assert c2["common_grievance"]["verified_physical_issue"] is False

    # Citizen 3 reports same issue ~30m away in Hindi!
    c3 = _submit(
        client,
        "9876541003",
        title="पाइप लीक हो रही है",
        description="बनेर रोड पर गणेश मंदिर के पास पानी की पाइप लीक हो रही है।",
        language="hi",
        **_gps(18.5592, 73.78685),
    )
    assert c3["common_grievance"]["group_code"] == gcode

    # Citizen 4 submits a duplicate from SAME phone as Citizen 2 -> distinct citizen count must NOT inflate!
    c4 = _submit(
        client,
        "9876541002",
        title="Still leaking",
        description="Main water pipe leaking badly near Ganesh Mandir on Baner Road again.",
        language="en",
        **_gps(18.5591, 73.78685),
    )
    assert c4["common_grievance"]["group_code"] == gcode

    # All 4 individual complaints remain completely preserved in DB!
    db = Session()
    try:
        assert db.query(Complaint).count() == 4
        orig_mr = db.get(Complaint, int(c2["ref"].split("-")[1]) - 1000)
        assert orig_mr.description == "बानेर रोडवर गणेश मंदिराजवळ पाण्याची पाईप गळत आहे."
        assert orig_mr.gps_accuracy == 12.0
    finally:
        db.close()

    # Admin inspects pending group -> cross_lingual_match explanation present, high confidence.
    groups = client.get("/api/community/groups", headers=adm_h).json()
    assert len(groups) == 1
    g = groups[0]
    assert g["group_code"] == gcode
    assert g["status"] == "pending_review"
    assert "cross_lingual_match" in g["explanation"]
    assert g["confidence_level"] == "high"
    assert g["priority_signal"]["is_sole_priority_factor"] is False
    assert g["priority_signal"]["auto_priority_inflated"] is False
    assert g["priority_signal"]["verified_physical_issue"] is False

    # Verifier/Officer cannot confirm or reject groups (Admin only -> 403).
    assert client.post(
        f"/api/community/groups/{gcode}/decision",
        json={"decision": "confirm", "note": "Trying unauthorized confirm"},
        headers=ver_h,
    ).status_code == 403

    # Admin confirms c2 and c3, rejects c4 (repeat phone report).
    r_conf2 = client.post(
        f"/api/community/groups/{gcode}/members/{c2['ref']}/decision",
        json={"decision": "confirm", "note": "Same pipeline leak verified on map"},
        headers=adm_h,
    )
    assert r_conf2.status_code == 200
    assert r_conf2.json()["status"] == "confirmed"
    assert r_conf2.json()["confirmed_report_count"] == 2

    r_conf3 = client.post(
        f"/api/community/groups/{gcode}/members/{c3['ref']}/decision",
        json={"decision": "confirm", "note": "Hindi report describes same leak"},
        headers=adm_h,
    )
    assert r_conf3.status_code == 200
    assert r_conf3.json()["confirmed_report_count"] == 3
    assert r_conf3.json()["distinct_citizen_count"] == 3

    r_rej4 = client.post(
        f"/api/community/groups/{gcode}/members/{c4['ref']}/decision",
        json={"decision": "reject", "note": "Duplicate retry kept separate"},
        headers=adm_h,
    )
    assert r_rej4.status_code == 200
    assert r_rej4.json()["confirmed_report_count"] == 3

    # Individual citizen tracking continues independently & exposes zero other citizens' PII or GPS.
    tr = client.post("/api/complaints/track", json={"complaint_id": c2["ref"], "tracking_code": c2["tracking_code"]})
    assert tr.status_code == 200
    tr_j = tr.json()
    assert tr_j["ref"] == c2["ref"]
    assert tr_j["common_grievance"]["group_code"] == gcode
    assert tr_j["common_grievance"]["confirmed_report_count"] == 3
    assert tr_j["common_grievance"]["verified_physical_issue"] is False
    for forbidden in ("members", "phone", "latitude", "longitude", "distance_m"):
        assert forbidden not in tr_j["common_grievance"]


def test_safe_matching_rules_locations_categories_dates_and_confidence_bands(env):
    _, Session = env
    now_dt = datetime.now(timezone.utc).replace(tzinfo=None)

    def make_c(cid, **kw):
        defaults = {
            "id": cid,
            "title": "Water leak",
            "description": "Main water pipe leaking near Ganesh Mandir",
            "language": "en",
            "category": "water",
            "subcategory": "leakage",
            "area": "Baner",
            "street": "Baner Road",
            "landmark": "Ganesh Mandir",
            "latitude": 18.5590,
            "longitude": 73.7868,
            "status": "Pending Verification",
            "created_at": now_dt,
            "sensitive": False,
        }
        defaults.update(kw)
        return Complaint(**defaults)

    base = make_c(1)

    # 1. Same category, different location (> 300m) -> NEVER grouped!
    far = make_c(2, area="Kothrud", street="Karve Road", landmark="City Mall", latitude=18.5074, longitude=73.8077)
    assert community_voice.evaluate_pair(far, base) is None

    # 2. Same location, identical text pattern, DIFFERENT category/problem -> NEVER grouped!
    diff_cat = make_c(3, category="roads", subcategory="pothole", description="Main water pipe leaking near Ganesh Mandir pothole")
    assert community_voice.evaluate_pair(diff_cat, base) is None

    # 3. Same location, same problem, > 14 days apart -> separate incident (NOT continuous active group)!
    old = make_c(4, created_at=now_dt - timedelta(days=20))
    assert community_voice.evaluate_pair(old, base) is None

    # 4. Same location, same problem, RESOLVED earlier -> recurrence, NOT active group!
    resolved = make_c(5, status="Resolved", resolved_at=now_dt - timedelta(days=3))
    assert community_voice.evaluate_pair(resolved, base) is None

    # 5. Same category ONLY (area-only, no landmark/street, no close GPS) -> NEVER grouped!
    area_only_a = make_c(6, street=None, landmark=None, latitude=None, longitude=None, description="General water problem")
    area_only_b = make_c(7, street=None, landmark=None, latitude=None, longitude=None, description="Another water issue")
    assert community_voice.evaluate_pair(area_only_a, area_only_b) is None

    # 6. High confidence match (close GPS + same landmark + same asset/symptom + within 24h)
    high = make_c(8, latitude=18.5591, longitude=73.78685, created_at=now_dt - timedelta(hours=4))
    ev_high = community_voice.evaluate_pair(high, base)
    assert ev_high is not None and ev_high["confidence_level"] == "high"

    # 7. Medium confidence match (~220m away, different landmark, no street match, 10 days apart)
    med = make_c(
        9,
        landmark=None,
        street=None,
        latitude=18.5610,  # ~222m north
        longitude=73.7868,
        description="Water pipe dripping continuously in this locality",
        created_at=now_dt - timedelta(days=10),
    )
    ev_med = community_voice.evaluate_pair(med, base)
    assert ev_med is not None and ev_med["confidence_level"] == "medium"

    # 8. Low confidence threshold check: classify_confidence(0.45) == 'low' -> rejected
    assert community_voice.classify_confidence(0.45) == "low"
    assert community_voice.classify_confidence(0.65) == "medium"
    assert community_voice.classify_confidence(0.82) == "high"


def test_sensitive_privacy_and_officer_rbac_scoping(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, Session = env
    adm_h = _login(client, "CV_ADM")
    off1_h = _login(client, "CV_OFF1")
    off2_h = _login(client, "CV_OFF2")

    # Sensitive unreviewed complaint MUST NOT join any group or expose counts.
    sens = _submit(
        client,
        "9876542000",
        title="Bribe demand on water pipe",
        description="Officer demanded a bribe for the water pipe leaking near Ganesh Mandir.",
        **_gps(18.5590, 73.7868),
    )
    assert "common_grievance" not in sens

    # Two ordinary complaints at same spot -> grouped cleanly without sensitive complaint!
    c1 = _submit(client, "9876542001", **_gps(18.5590, 73.7868))
    c2 = _submit(client, "9876542002", **_gps(18.5591, 73.7869))
    gcode = c2["common_grievance"]["group_code"]

    # Assign ONLY c1 to Officer 1; Officer 2 has ZERO complaints in this group.
    db = Session()
    try:
        o1 = db.query(User).filter_by(login_id="CV_OFF1").first()
        comp1 = db.get(Complaint, int(c1["ref"].split("-")[1]) - 1000)
        comp1.officer_id = o1.id
        comp1.status = "Assigned"
        db.commit()
    finally:
        db.close()

    # Admin sees both ordinary members (and NOT the sensitive complaint).
    adm_g = client.get(f"/api/community/groups/{gcode}", headers=adm_h).json()
    assert {m["complaint_ref"] for m in adm_g["members"]} == {c1["ref"], c2["ref"]}

    # Officer 1 sees the group (because c1 is assigned to them), but ONLY their own member detail (strict RBAC)!
    o1_list = client.get("/api/community/groups", headers=off1_h).json()
    assert len(o1_list) == 1
    assert [m["complaint_ref"] for m in o1_list[0]["members"]] == [c1["ref"]]

    # Officer 2 sees ZERO groups and gets 404 on direct lookup!
    assert client.get("/api/community/groups", headers=off2_h).json() == []
    assert client.get(f"/api/community/groups/{gcode}", headers=off2_h).status_code == 404


def test_alembic_migration_0011_roundtrip_preserves_existing_complaints(tmp_path):
    db_file = tmp_path / "mig0011.db"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "0010_complaint_gps_metadata")
    con = sqlite3.connect(str(db_file))
    try:
        con.execute(
            "INSERT INTO complaints (id, title, description, area, status, latitude, longitude, gps_accuracy) "
            "VALUES (1, 'Keep me', 'Existing complaint row', 'Baner', 'Pending Verification', 18.55, 73.78, 12.0)"
        )
        con.commit()
    finally:
        con.close()

    command.upgrade(cfg, "0011_community_voice_groups")
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        tables = set(inspect(eng).get_table_names())
        assert {"grievance_groups", "grievance_group_members"}.issubset(tables)
        with eng.connect() as conn:
            assert conn.exec_driver_sql("SELECT title FROM complaints WHERE id=1").scalar() == "Keep me"
    finally:
        eng.dispose()

    command.downgrade(cfg, "0010_complaint_gps_metadata")
    eng2 = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        tables2 = set(inspect(eng2).get_table_names())
        assert "grievance_groups" not in tables2 and "grievance_group_members" not in tables2
        with eng2.connect() as conn:
            assert conn.exec_driver_sql("SELECT title FROM complaints WHERE id=1").scalar() == "Keep me"
    finally:
        eng2.dispose()
