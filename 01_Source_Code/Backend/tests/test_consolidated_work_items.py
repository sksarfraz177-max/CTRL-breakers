"""Comprehensive regression tests for Consolidated Grievance Management (Scenarios A–J).

Also verifies Alembic migration 0015 upgrade -> downgrade -> re-upgrade on an isolated
temporary SQLite database copy. Never modifies demo.db, demo_judges.db, demo_presentation.db,
or hackfusion.db.
"""
import atexit
import io
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

_import_tmp = tempfile.mkdtemp(prefix="cg_import_")
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/cg_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-consolidated-work-items")
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine, inspect  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import (  # noqa: E402
    Complaint,
    ConsolidatedWorkItem,
    ConsolidatedWorkItemMember,
    GrievanceGroup,
    GrievanceGroupMember,
    User,
)
from security import _hits, hash_password
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402
from services import ai, evidence  # noqa: E402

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


def _jpeg_bytes(seed_color: tuple[int, int, int] = (40, 120, 200)) -> bytes:
    img = Image.new("RGB", (64, 64), seed_color)
    # Add non-uniform pixels so dHash is informative and unique per color seed.
    for x in range(0, 64, 4):
        for y in range(0, 64, 4):
            img.putpixel((x, y), ((seed_color[0] + x * 3) % 256, (seed_color[1] + y * 3) % 256, seed_color[2]))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    up_dir = tmp_path / "uploads"
    up_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(evidence, "ROOT", up_dir)

    engine = create_engine(f"sqlite:///{tmp_path}/cg.db", connect_args={"check_same_thread": False})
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
                User(login_id="CG_ADM", name="Main Admin", role="admin", password_hash=hash_password("password123")),
                User(login_id="CG_VER", name="Verifier", role="verifier", password_hash=hash_password("password123")),
                User(login_id="CG_OFF1", name="Officer One", role="officer", department="Public Works", password_hash=hash_password("password123")),
                User(login_id="CG_OFF2", name="Officer Two", role="officer", department="Public Works", password_hash=hash_password("password123")),
            ])
            db.commit()
            ids = {u.login_id: u.id for u in db.query(User).all()}
            db.close()
            yield client, Session, ids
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
        "title": "Deep pothole on Baner Road",
        "description": "Huge pothole on Baner Road near Ganesh Mandir causing traffic hazard.",
        "language": "en",
        "area": "Baner",
        "ward": "Ward 4",
        "street": "Baner Road",
        "landmark": "Ganesh Mandir",
        "otp_token": tok,
        **_gps(),
        **overrides,
    }
    r = client.post("/api/complaints/", json=body, headers=citizen_headers_for_phone(phone))
    assert r.status_code == 200, r.text
    return r.json()


def test_migration_0015_upgrade_downgrade_and_reupgrade_on_isolated_copy(tmp_path, monkeypatch):
    src = BACKEND_DIR / "demo_judges_live.db"
    if not src.exists():
        pytest.skip("demo_judges_live.db not present")
    copy_db = tmp_path / "live_copy.db"
    shutil.copy2(src, copy_db)
    url = f"sqlite:///{copy_db.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    tables = set(inspect(eng).get_table_names())
    assert {
        "consolidated_work_items",
        "consolidated_work_item_members",
        "consolidated_work_item_history",
        "consolidated_work_item_reports",
        "consolidated_work_item_evidence",
    }.issubset(tables)
    eng.dispose()

    command.downgrade(cfg, "0014_citizen_login_credentials")
    eng2 = create_engine(url)
    tables_after_down = set(inspect(eng2).get_table_names())
    assert "consolidated_work_items" not in tables_after_down
    eng2.dispose()

    command.upgrade(cfg, "head")
    con = sqlite3.connect(str(copy_db))
    rev = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    fk_err = con.execute("PRAGMA foreign_key_check").fetchall()
    con.close()
    assert rev == "0015_consolidated_work_items"
    assert fk_err == []


def test_scenario_a_f_g_h_i_j_ten_potholes_full_consolidated_lifecycle(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, Session, ids = env
    adm_h = _login(client, "CG_ADM")
    ver_h = _login(client, "CG_VER")
    off1_h = _login(client, "CG_OFF1")
    off2_h = _login(client, "CG_OFF2")

    # Scenario A: 10 citizens report the exact same pothole at the same location.
    submitted = []
    for i in range(10):
        c = _submit(
            client,
            f"98765420{i:02d}",
            title=f"Pothole report #{i + 1}",
            description="Deep dangerous pothole on Baner Road near Ganesh Mandir.",
            **_gps(18.5590 + i * 0.00001, 73.7868 + i * 0.00001),
        )
        submitted.append(c)

    groups = client.get("/api/community/groups", headers=adm_h).json()
    assert len(groups) == 1
    g = groups[0]
    gcode = g["group_code"]
    assert g["status"] == "pending_review"
    assert len(g["members"]) == 10

    # Verify all 10 individual complaints remain intact before confirmation.
    db = Session()
    try:
        assert db.query(Complaint).count() == 10
        assert db.query(ConsolidatedWorkItem).count() == 0
    finally:
        db.close()

    # Admin confirms group -> creates ONE consolidated work item CG-001 with ALL 10 linked IMMEDIATELY.
    r_conf = client.post(
        f"/api/community/groups/{gcode}/decision",
        json={"decision": "confirm", "note": "All 10 reports describe the same Baner Road pothole."},
        headers=adm_h,
    )
    assert r_conf.status_code == 200
    wi_code = r_conf.json()["work_item"]["work_item_code"]
    assert wi_code == "CG-001"
    wi_first = client.get(f"/api/community/work-items/{wi_code}", headers=adm_h).json()
    assert wi_first["linked_complaint_count"] == 10, f"Single confirm must link all 10 immediately, got {wi_first['linked_complaint_count']}"

    # Scenario I: Duplicate confirmation request MUST NOT create a duplicate work item.
    r_conf_dup = client.post(
        f"/api/community/groups/{gcode}/decision",
        json={"decision": "confirm", "note": "Duplicate confirm click check."},
        headers=adm_h,
    )
    assert r_conf_dup.status_code == 200
    assert r_conf_dup.json()["work_item"]["work_item_code"] == wi_code
    db = Session()
    try:
        assert db.query(ConsolidatedWorkItem).count() == 1
        assert db.query(ConsolidatedWorkItemMember).filter_by(status="active").count() == 10
    finally:
        db.close()

    # Transition individual complaints — AI intake already set non-sensitive complaints to Verified.
    for c in submitted:
        assert client.get(f"/api/staff/complaints/{c['ref']}", headers=adm_h).json()["status"] == "Verified"

    # Assign ONE consolidated work item to Officer One.
    r_assign = client.post(
        f"/api/community/work-items/{wi_code}/assign",
        json={"officer_id": ids["CG_OFF1"], "note": "Single coordinated repair crew assigned."},
        headers=adm_h,
    )
    assert r_assign.status_code == 200
    wi = r_assign.json()
    assert wi["status"] == "Assigned"
    assert wi["linked_complaint_count"] == 10
    assert wi["affected_citizen_count"] == 10

    # RBAC: Officer Two cannot see or touch Officer One's consolidated work item.
    assert client.get(f"/api/community/work-items/{wi_code}", headers=off2_h).status_code == 404
    assert client.get("/api/community/work-items", headers=off2_h).json() == []

    # Officer One sees ONE consolidated work item card.
    off1_wis = client.get("/api/community/work-items", headers=off1_h).json()
    assert len(off1_wis) == 1
    assert off1_wis[0]["work_item_code"] == wi_code

    # Scenario F: Officer accepts, logs progress, uploads before/after proof, submits resolution.
    assert client.post(f"/api/community/work-items/{wi_code}/start", headers=off1_h).status_code == 200
    assert client.post(
        f"/api/community/work-items/{wi_code}/progress",
        json={"text": "Excavation and sub-base leveling started on Baner Road."},
        headers=off1_h,
    ).status_code == 200

    # Cannot submit without a fresh after photo.
    assert client.post(
        f"/api/community/work-items/{wi_code}/submit",
        json={"text": "Trying to submit without photo."},
        headers=off1_h,
    ).status_code == 409

    # Upload before proof WITHOUT GPS (simulating desktop without geolocation) -> must NOT fabricate GPS!
    ev_before_nogps = client.post(
        f"/api/community/work-items/{wi_code}/evidence",
        data={"kind": "before", "gps_available": "false", "captured_at": _fresh_ts()},
        files={"photo": ("before.jpg", _jpeg_bytes((10, 40, 80)), "image/jpeg")},
        headers=off1_h,
    )
    assert ev_before_nogps.status_code == 200, ev_before_nogps.text
    nogps_j = ev_before_nogps.json()
    assert nogps_j["gps_available"] is False
    assert nogps_j["gps_status"] == "unavailable"
    assert nogps_j["gps_verified"] is False
    assert nogps_j["location"] == "Location unavailable / unverified"
    assert "gps_missing" in nogps_j["flags"]

    # Partial GPS (latitude without longitude) MUST be rejected cleanly with 400.
    bad_partial = client.post(
        f"/api/community/work-items/{wi_code}/evidence",
        data={"kind": "after", "latitude": "18.5590", "gps_available": "true", "captured_at": _fresh_ts()},
        files={"photo": ("partial.jpg", _jpeg_bytes((77, 88, 99)), "image/jpeg")},
        headers=off1_h,
    )
    assert bad_partial.status_code == 400

    ev_after = client.post(
        f"/api/community/work-items/{wi_code}/evidence",
        data={"kind": "after", "latitude": "18.5590", "longitude": "73.7868", "accuracy": "10", "captured_at": _fresh_ts()},
        files={"photo": ("after.jpg", _jpeg_bytes((90, 180, 60)), "image/jpeg")},
        headers=off1_h,
    )
    assert ev_after.status_code == 200
    assert ev_after.json()["gps_available"] is True
    assert ev_after.json()["gps_status"] == "device_reported"
    assert ev_after.json()["gps_verified"] is False

    # Authorized evidence fetch works for assigned officer & admin; blocked for Officer Two and unescalated verifier.
    ev_id = ev_after.json()["id"]
    assert client.get(f"/api/community/work-items/evidence/{ev_id}/photo", headers=off1_h).status_code == 200
    assert client.get(f"/api/community/work-items/evidence/{ev_id}/photo", headers=adm_h).status_code == 200
    assert client.get(f"/api/community/work-items/evidence/{ev_id}/photo", headers=ver_h).status_code == 404
    assert client.get(f"/api/community/work-items/evidence/{ev_id}/photo", headers=off2_h).status_code == 404

    r_sub = client.post(
        f"/api/community/work-items/{wi_code}/submit",
        json={"text": "Hot-mix pothole road patching completed and compacted across the road pothole surface."},
        headers=off1_h,
    )
    assert r_sub.status_code == 200
    assert r_sub.json()["status"] == "Pending Admin Approval"
    assert r_sub.json()["ai_verification"]["can_auto_resolve"] is False

    # Admin escalates work item to human verification -> CANNOT final-approve before independent Verifier decision.
    assert client.post(
        f"/api/community/work-items/{wi_code}/escalate",
        json={"text": "Escalate pothole repair for independent site check."},
        headers=adm_h,
    ).status_code == 200
    assert client.post(
        f"/api/community/work-items/{wi_code}/final-decide",
        json={"action": "final_approve", "note": "Trying to bypass verifier."},
        headers=adm_h,
    ).status_code == 409

    # Scenario G: Verifier rejects -> returns work item and eligible complaints to In Progress (NOT Resolved).
    r_rej = client.post(
        f"/api/community/work-items/{wi_code}/review",
        json={"approve": False, "quality": 2, "text": "Edge patchwork uneven; please re-compact."},
        headers=ver_h,
    )
    assert r_rej.status_code == 200
    assert r_rej.json()["status"] == "In Progress"
    assert all(m["status"] == "In Progress" for m in r_rej.json()["members"])

    # Officer must upload a FRESH after photo after rework rejection before resubmitting.
    assert client.post(
        f"/api/community/work-items/{wi_code}/submit",
        json={"text": "Resubmitting without fresh photo."},
        headers=off1_h,
    ).status_code == 409
    assert client.post(
        f"/api/community/work-items/{wi_code}/evidence",
        data={"kind": "after", "latitude": "18.5590", "longitude": "73.7868", "accuracy": "8", "captured_at": _fresh_ts()},
        files={"photo": ("after2.jpg", _jpeg_bytes((150, 90, 210)), "image/jpeg")},
        headers=off1_h,
    ).status_code == 200
    assert client.post(
        f"/api/community/work-items/{wi_code}/submit",
        json={"text": "Re-compacted road pothole edges and leveled asphalt surface smoothly."},
        headers=off1_h,
    ).status_code == 200
    assert client.post(
        f"/api/community/work-items/{wi_code}/escalate",
        json={"text": "Confirm re-compacted road edges before final approval."},
        headers=adm_h,
    ).status_code == 200

    # Verifier approves -> Pending Admin Approval (NOT Resolved yet!).
    r_vok = client.post(
        f"/api/community/work-items/{wi_code}/review",
        json={"approve": True, "quality": 5, "text": "Inspected on site; surface is solid and level."},
        headers=ver_h,
    )
    assert r_vok.status_code == 200
    assert r_vok.json()["status"] == "Pending Admin Approval"
    assert all(m["status"] == "Pending Admin Approval" for m in r_vok.json()["members"])

    # Scenario H & J: Final Admin approval excludes 1 complaint with unique unresolved condition.
    excluded_ref = submitted[9]["ref"]
    r_final = client.post(
        f"/api/community/work-items/{wi_code}/final-decide",
        json={
            "action": "final_approve",
            "note": "Common pothole repair approved; separate drain-edge issue stays open.",
            "excluded_refs": [excluded_ref],
        },
        headers=adm_h,
    )
    assert r_final.status_code == 200
    fin = r_final.json()
    assert fin["status"] == "Resolved"
    assert fin["linked_complaint_count"] == 9
    assert fin["excluded_complaint_count"] == 1

    # Check 9 resolved complaints & 1 still open separately actionable complaint (no auto public publish!).
    db = Session()
    try:
        excl_id = int(excluded_ref.split("-")[1]) - 1000
        resolved_rows = db.query(Complaint).filter(Complaint.id != excl_id).all()
        assert len(resolved_rows) == 9
        assert all(c.status == "Resolved" and c.visible is False for c in resolved_rows)
        excl_c = db.get(Complaint, excl_id)
        assert excl_c.status != "Resolved"
    finally:
        db.close()

    # Citizen tracking shows individual status + non-PII shared progress, ZERO other citizen PII.
    tr0 = client.post("/api/complaints/track", json={"complaint_id": submitted[0]["ref"], "tracking_code": submitted[0]["tracking_code"]}).json()
    assert tr0["status"] == "Resolved"
    cg0 = tr0["common_grievance"]["work_item"]
    assert cg0["work_item_code"] == wi_code
    assert cg0["work_item_status"] == "Resolved"
    assert cg0["member_status"] == "resolved_with_group"
    assert "Re-compacted" in (cg0["resolution_summary"] or "")
    for forbidden in ("phone", "latitude", "longitude", "members", "address"):
        assert forbidden not in tr0["common_grievance"]
        assert forbidden not in cg0

    tr9 = client.post("/api/complaints/track", json={"complaint_id": excluded_ref, "tracking_code": submitted[9]["tracking_code"]}).json()
    assert tr9["status"] != "Resolved"
    assert tr9["common_grievance"]["work_item"]["member_status"] == "excluded"


def test_scenarios_b_c_d_e_locations_categories_sensitive_and_reject(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, Session, _ = env
    adm_h = _login(client, "CG_ADM")

    # Scenario B: 10 similar descriptions at DIFFERENT locations (> 1 km apart) -> NO grouping.
    for i in range(10):
        _submit(
            client,
            f"98765430{i:02d}",
            title="Deep pothole",
            description="Deep dangerous pothole on main road causing traffic hazard.",
            area=f"Locality {i}",
            ward=f"Ward {i + 1}",
            street=f"Sector Road {i}",
            landmark=f"Park Gate {i}",
            **_gps(18.50 + i * 0.02, 73.70 + i * 0.02),
        )
    assert client.get("/api/community/groups", headers=adm_h).json() == []

    # Scenario C: Same location, DIFFERENT problem types -> NO cross-category grouping.
    _submit(
        client,
        "9876544001",
        title="Garbage uncollected",
        description="Garbage pile overflowing near Market Square dustbin for 3 days.",
        area="Kothrud",
        ward="Ward 2",
        street="Paud Road",
        landmark="Market Square",
        **_gps(18.5074, 73.8077),
    )
    _submit(
        client,
        "9876544002",
        title="Streetlight broken",
        description="Street light not working near Market Square since yesterday.",
        area="Kothrud",
        ward="Ward 2",
        street="Paud Road",
        landmark="Market Square",
        **_gps(18.5074, 73.8077),
    )
    assert client.get("/api/community/groups", headers=adm_h).json() == []

    # Scenario D: Sensitive complaint at same location -> NEVER pulled into a group.
    _submit(
        client,
        "9876544003",
        title="Officer demanded bribe for garbage clearance",
        description="Staff demanded bribe and threatened residents near Market Square garbage bin.",
        area="Kothrud",
        ward="Ward 2",
        street="Paud Road",
        landmark="Market Square",
        **_gps(18.5074, 73.8077),
    )
    assert client.get("/api/community/groups", headers=adm_h).json() == []

    # Scenario E: Admin rejects suggested group -> NO consolidated work item created, originals independent.
    _submit(
        client,
        "9876545001",
        title="Water leak",
        description="Main water pipe leaking badly near Shivaji Statue.",
        area="Deccan",
        ward="Ward 6",
        street="FC Road",
        landmark="Shivaji Statue",
        **_gps(18.5204, 73.8410),
    )
    c_e2 = _submit(
        client,
        "9876545002",
        title="Water pipe leak",
        description="Main water pipe leaking badly near Shivaji Statue on FC Road.",
        area="Deccan",
        ward="Ward 6",
        street="FC Road",
        landmark="Shivaji Statue",
        **_gps(18.5205, 73.8411),
    )
    groups = client.get("/api/community/groups", headers=adm_h).json()
    assert len(groups) == 1
    gcode = groups[0]["group_code"]

    r_rej = client.post(
        f"/api/community/groups/{gcode}/decision",
        json={"decision": "reject", "note": "Two different private feeder lines inspected."},
        headers=adm_h,
    )
    assert r_rej.status_code == 200
    assert r_rej.json()["status"] == "rejected"
    assert r_rej.json()["work_item"] is None
    assert client.get("/api/community/work-items", headers=adm_h).json() == []

    # Citizen's complaint stays intact and independently tracked.
    tr_e2 = client.post("/api/complaints/track", json={"complaint_id": c_e2["ref"], "tracking_code": c_e2["tracking_code"]}).json()
    assert tr_e2["ref"] == c_e2["ref"]
    assert tr_e2["common_grievance"] is None
