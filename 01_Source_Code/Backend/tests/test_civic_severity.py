"""Comprehensive tests for Task 4: Civic Severity Intelligence (CSI) priority engine."""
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
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/csi_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-csi-severity-tests")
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
from models import Complaint, EscalationEvent, GrievanceGroup, GrievanceGroupMember, PriorityAssessment, User  # noqa: E402
from security import _hits, hash_password
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402
from services import ai, severity_engine  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _fresh_ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def _gps(lat: float = 18.5590, lon: float = 73.7868, acc: float = 12.0) -> dict:
    return {"latitude": lat, "longitude": lon, "gps_accuracy": acc, "gps_captured_at": _fresh_ts()}


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/csi.db", connect_args={"check_same_thread": False})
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
                User(login_id="CSI_ADM", name="Admin", role="admin", password_hash=hash_password("password123")),
                User(login_id="CSI_VER", name="Verifier", role="verifier", password_hash=hash_password("password123")),
                User(login_id="CSI_OFF", name="Officer", role="officer", department="Water Supply", password_hash=hash_password("password123")),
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
        "description": "Water pipe leaking near Baner Road.",
        "language": "en",
        "area": "Baner",
        "street": "Baner Road",
        "otp_token": tok,
        **_gps(),
        **overrides,
    }
    r = client.post("/api/complaints/", json=body, headers=citizen_headers_for_phone(phone))
    assert r.status_code == 200, r.text
    return r.json()


def test_critical_hazards_essential_disruptions_and_minor_priority(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, Session = env
    adm_h = _login(client, "CSI_ADM")

    # 1. Critical safety hazard (English live wire + Marathi open wire / short circuit + open manhole)
    c_crit = _submit(
        client,
        "9876500001",
        title="Live wire sparking on road",
        description="Exposed live wire sparking dangerously near Baner Road pedestrians.",
        category="electricity",
        subcategory="hazard",
    )
    sev_crit = client.get(f"/api/severity/complaints/{c_crit['ref']}", headers=adm_h).json()
    assert sev_crit["priority_level"] == "critical"
    assert "critical_safety_hazard" in sev_crit["reasons"]
    assert sev_crit["factors"]["public_safety"]["critical_hazard_rule"] is True

    c_mr = _submit(
        client,
        "9876500002",
        title="उघडी तार आणि शॉर्ट सर्किट",
        description="बानेर रोडवर उघडी तार लटकत आहे आणि शॉर्ट सर्किट होत आहे.",
        language="mr",
    )
    assert client.get(f"/api/severity/complaints/{c_mr['ref']}", headers=adm_h).json()["priority_level"] == "critical"

    # 2. Essential water disruption near hospital/school -> HIGH (at least)
    c_high = _submit(
        client,
        "9876500003",
        title="No drinking water near hospital",
        description="Contaminated dirty drinking water supply affecting City Hospital and residents for 4 days.",
        category="water",
        subcategory="contaminated",
    )
    sev_high = client.get(f"/api/severity/complaints/{c_high['ref']}", headers=adm_h).json()
    assert sev_high["priority_level"] in ("high", "critical")
    assert "essential_water_disruption" in sev_high["reasons"]
    assert "critical_facility_affected" in sev_high["reasons"]
    assert "duration_3d_plus" in sev_high["reasons"]

    # 3. Minor cosmetic issue -> LOW
    c_low = _submit(
        client,
        "9876500004",
        title="Minor faded name board",
        description="Minor cosmetic suggestion to repaint a small faded name board.",
        category="other",
        subcategory="general",
    )
    sev_low = client.get(f"/api/severity/complaints/{c_low['ref']}", headers=adm_h).json()
    assert sev_low["priority_level"] == "low"


def test_community_voice_confirmed_vs_suggested_and_repeat_phone_anti_inflation(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, Session = env
    adm_h = _login(client, "CSI_ADM")

    # 1st citizen report
    c1 = _submit(
        client,
        "9876511001",
        title="Pipe leak near temple",
        description="Water pipe leaking near Ganesh Mandir on Baner Road.",
        landmark="Ganesh Mandir",
        **_gps(18.5590, 73.7868),
    )
    base_score = client.get(f"/api/severity/complaints/{c1['ref']}", headers=adm_h).json()["severity_score"]

    # 2nd & 3rd complaints (one from SAME phone as c1, one new phone) -> initially 'suggested'
    c2 = _submit(
        client,
        "9876511001",
        title="Pipe leak repeated",
        description="Water pipe leaking near Ganesh Mandir on Baner Road again.",
        landmark="Ganesh Mandir",
        **_gps(18.55905, 73.78685),
    )
    c3 = _submit(
        client,
        "9876511002",
        title="Pipe leak second citizen",
        description="Water pipe leaking near Ganesh Mandir on Baner Road.",
        landmark="Ganesh Mandir",
        **_gps(18.5591, 73.7869),
    )
    gcode = c2["common_grievance"]["group_code"]

    # Unconfirmed (suggested) reports MUST contribute 0 points!
    sev_before = client.get(f"/api/severity/complaints/{c1['ref']}", headers=adm_h).json()
    assert sev_before["severity_score"] == base_score
    assert sev_before["factors"]["community_voice"]["suggested_reports_excluded"] == 2
    assert sev_before["factors"]["community_voice"]["confirmed_distinct_citizens"] == 1
    assert sev_before["factors"]["community_voice"]["low_count_penalty"] is False

    # Confirm c2 (same phone) -> distinct citizens stays 1 -> score does NOT inflate!
    client.post(
        f"/api/community/groups/{gcode}/members/{c2['ref']}/decision",
        json={"decision": "confirm", "note": "Linked same phone report"},
        headers=adm_h,
    )
    sev_same_phone = client.get(f"/api/severity/complaints/{c1['ref']}", headers=adm_h).json()
    assert sev_same_phone["factors"]["community_voice"]["confirmed_distinct_citizens"] == 1
    assert sev_same_phone["severity_score"] == base_score

    # Confirm c3 (new distinct citizen) -> distinct citizens becomes 2 -> automatic reassessment boosts score by +5!
    client.post(
        f"/api/community/groups/{gcode}/members/{c3['ref']}/decision",
        json={"decision": "confirm", "note": "Confirmed second citizen"},
        headers=adm_h,
    )
    sev_after = client.get(f"/api/severity/complaints/{c1['ref']}", headers=adm_h).json()
    assert sev_after["factors"]["community_voice"]["confirmed_distinct_citizens"] == 2
    assert sev_after["severity_score"] == base_score + 5
    assert "confirmed_community_reports" in sev_after["reasons"]


def test_missing_fields_unknown_sla_breach_escalation_and_recurrence(env):
    _, Session = env
    db = Session()
    try:
        # Legacy complaint missing GPS, duration, public impact, and SLA deadline -> marked unknown, never assumed safe!
        c = Complaint(
            title="Water issue",
            description="Leak",
            category="water",
            subcategory="leakage",
            area="Baner",
            status="Pending Verification",
            latitude=None,
            longitude=None,
            gps_accuracy=None,
            sla_due=None,
        )
        db.add(c)
        db.flush()
        a1 = severity_engine.compute_assessment(db, c)
        for field in ("gps_accuracy", "details", "public_impact", "duration", "sla_due"):
            assert field in a1["unknown_fields"], a1["unknown_fields"]
        assert a1["factors"]["location_uncertainty"] == "gps_missing_or_inaccurate"

        # Now breach SLA, add open escalation, and mark reopened -> score rises deterministically!
        now_dt = datetime.now(timezone.utc).replace(tzinfo=None)
        c.created_at = now_dt - timedelta(days=5)
        c.sla_due = now_dt - timedelta(hours=12)
        c.reopen_count = 1
        db.add(EscalationEvent(
            complaint_id=c.id,
            cycle_number=1,
            dedup_key=f"test_esc_{c.id}",
            trigger_type="senior_deadline_missed",
            target_role="admin",
            action="human_intervention_required",
            status="intervention_required",
            created_by="system",
        ))
        db.flush()
        a2 = severity_engine.compute_assessment(db, c)
        assert a2["severity_score"] > a1["severity_score"]
        assert "sla_breached" in a2["reasons"]
        assert "escalated_case" in a2["reasons"]
        assert "recurring_or_reopened" in a2["reasons"]
    finally:
        db.close()


def test_admin_override_audit_history_officer_rbac_sensitive_redaction_and_citizen_summary(env, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    client, Session = env
    adm_h = _login(client, "CSI_ADM")
    ver_h = _login(client, "CSI_VER")
    off_h = _login(client, "CSI_OFF")

    c1 = _submit(client, "9876522001", title="Water pipe leak", description="Water pipe leaking near Baner Road.")
    cref = c1["ref"]

    # Assign c1 to Officer
    db = Session()
    try:
        o = db.query(User).filter_by(login_id="CSI_OFF").first()
        comp = db.get(Complaint, int(cref.split("-")[1]) - 1000)
        comp.officer_id = o.id
        comp.status = "Assigned"
        db.commit()
    finally:
        db.close()

    # Officer & Verifier CANNOT override priority, recalculate, or change thresholds (403)!
    assert client.post(f"/api/severity/complaints/{cref}/override", json={"priority_level": "critical", "reason": "Unauthorized attempt"}, headers=off_h).status_code == 403
    assert client.post(f"/api/severity/complaints/{cref}/override", json={"priority_level": "low", "reason": "Unauthorized attempt"}, headers=ver_h).status_code == 403
    assert client.post(f"/api/severity/complaints/{cref}/recalculate", headers=off_h).status_code == 403
    assert client.put("/api/severity/thresholds", json={"critical": 70, "high": 45, "medium": 25}, headers=off_h).status_code == 403

    # Officer CAN read priority & reasons for assigned complaint (no override permission).
    o_sev = client.get(f"/api/severity/complaints/{cref}", headers=off_h).json()
    assert o_sev["can_override"] is False
    assert o_sev["history"] == []

    # Admin override requires mandatory reason >= 5 chars.
    assert client.post(f"/api/severity/complaints/{cref}/override", json={"priority_level": "high", "reason": "no"}, headers=adm_h).status_code == 422

    # Admin overrides -> updates complaint priority, logs history, preserved on recalculate!
    ov = client.post(
        f"/api/severity/complaints/{cref}/override",
        json={"priority_level": "high", "reason": "VIP festival route tomorrow"},
        headers=adm_h,
    )
    assert ov.status_code == 200
    assert ov.json()["priority_level"] == "high"
    assert ov.json()["source"] == "admin_override"
    assert len(ov.json()["history"]) >= 2

    recalc = client.post(f"/api/severity/complaints/{cref}/recalculate", headers=adm_h).json()
    assert recalc["priority_level"] == "high"
    assert "admin_override_preserved" in recalc["reasons"]

    # Threshold configuration works for Admin.
    assert client.put("/api/severity/thresholds", json={"critical": 70, "high": 45, "medium": 25}, headers=adm_h).json()["critical"] == 70

    # Citizen tracking exposes only citizen-safe priority summary (no internal score, staff IDs, or override note).
    tr = client.post("/api/complaints/track", json={"complaint_id": cref, "tracking_code": c1["tracking_code"]}).json()
    assert tr["priority_summary"]["level"] == "high"
    assert "override_reason" not in tr["priority_summary"]
    assert "severity_score" not in tr["priority_summary"]

    # Sensitive complaint retains >= HIGH and redacts details for verifier.
    sens = _submit(client, "9876522002", title="Bribe complaint", description="Officer asked for bribe regarding water pipe.")
    v_sens = client.get(f"/api/severity/complaints/{sens['ref']}", headers=ver_h).json()
    assert v_sens["redacted"] is True
    assert v_sens["priority_level"] == "high"
    assert v_sens["factors"] == {}


def test_alembic_migration_0012_roundtrip_preserves_existing_data(tmp_path):
    db_file = tmp_path / "mig0012.db"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "0011_community_voice_groups")
    con = sqlite3.connect(str(db_file))
    try:
        con.execute(
            "INSERT INTO complaints (id, title, description, area, status, urgency) "
            "VALUES (1, 'Legacy row', 'Existing complaint', 'Baner', 'Pending Verification', 'medium')"
        )
        con.commit()
    finally:
        con.close()

    command.upgrade(cfg, "0012_civic_severity_intelligence")
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        assert "priority_assessments" in inspect(eng).get_table_names()
        with eng.connect() as conn:
            assert conn.exec_driver_sql("SELECT urgency FROM complaints WHERE id=1").scalar() == "medium"
    finally:
        eng.dispose()

    command.downgrade(cfg, "0011_community_voice_groups")
    eng2 = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        assert "priority_assessments" not in inspect(eng2).get_table_names()
        with eng2.connect() as conn:
            assert conn.exec_driver_sql("SELECT urgency FROM complaints WHERE id=1").scalar() == "medium"
    finally:
        eng2.dispose()
