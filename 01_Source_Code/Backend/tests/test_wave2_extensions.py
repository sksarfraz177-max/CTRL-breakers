"""Wave 2 comprehensive tests: Extension 5 (idempotency, silent citizen, simulated SMS) & Extension 6 (root causes, hotspots, migration 0007)."""
from datetime import timedelta
import os
import sqlite3
import tempfile
from pathlib import Path

_TMP_ROOT = tempfile.mkdtemp(prefix="hf_wave2_")
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP_ROOT, 'wave2_boot.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", str(Path(_TMP_ROOT, "uploads_boot")))
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-wave2-secret")
os.environ.setdefault("GEMINI_API_KEY", "")

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from database import Base, get_db
from main import app
from models import Complaint, User, now
from security import hash_password, sign
from services import evidence, followup_agent, root_cause
from tests.citizen_auth_helpers import citizen_headers_for_phone


def _alembic_cfg(db_path: Path) -> Config:
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "wave2.db"
    up_dir = tmp_path / "uploads"
    up_dir.mkdir()
    monkeypatch.setattr(evidence, "ROOT", up_dir)
    monkeypatch.setenv("DEV_OTP", "1")
    monkeypatch.setenv("ENV", "development")

    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    def _override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    db = Session()
    pw = hash_password("Pass!1234")
    adm = User(login_id="ADM2", name="Admin Two", role="admin", department="General Administration", password_hash=pw)
    off1 = User(login_id="OFF21", name="Officer A", role="officer", department="Water Supply", password_hash=pw)
    off2 = User(login_id="OFF22", name="Officer B", role="officer", department="Public Works", password_hash=pw)
    ver = User(login_id="VER2", name="Verifier Two", role="verifier", department="General Administration", password_hash=pw)
    db.add_all([adm, off1, off2, ver])
    db.commit()
    tokens = {
        "admin": {"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': adm.id, 'v': 0}, 3600)}"},
        "off1": {"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': off1.id, 'v': 0}, 3600)}"},
        "off2": {"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': off2.id, 'v': 0}, 3600)}"},
        "ver": {"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': ver.id, 'v': 0}, 3600)}"},
    }
    ids = {"admin": adm.id, "off1": off1.id, "off2": off2.id, "ver": ver.id}
    db.close()
    try:
        with TestClient(app) as client:
            yield client, Session, tokens, ids
    finally:
        app.dependency_overrides.clear()
        eng.dispose()


def _otp_token(client, phone="9876543211", purpose="submit"):
    r = client.post("/api/otp/send", json={"phone": phone})
    assert r.status_code == 200
    rv = client.post("/api/otp/verify", json={"phone": phone, "code": r.json()["dev_code"], "purpose": purpose})
    assert rv.status_code == 200
    return rv.json()["otp_token"]


# ---------------- Extension 5: Idempotency, Silent Citizen, Local SMS Simulation ----------------

def test_idempotent_complaint_submission_prevents_duplicates_and_enforces_auth(env):
    client, Session, _, _ = env
    tok = _otp_token(client, "9876543211", "submit")
    idem = "idemp_test_key_0001_abc"
    payload = {
        "title": "Water leak",
        "description": "Large water pipeline leakage near Shivaji Nagar bus stand",
        "language": "en",
        "area": "Shivaji Nagar",
        "latitude": 18.559,
        "longitude": 73.786,
        "gps_accuracy": 15.0,
        "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "otp_token": tok,
        "idempotency_key": idem,
    }
    # First submission creates the complaint.
    r1 = client.post("/api/complaints/", json=payload, headers=citizen_headers_for_phone("9876543211"))
    assert r1.status_code == 200, r1.text
    ref1 = r1.json()["ref"]
    assert r1.json()["tracking_code"]

    # Retry with exact same key & same signed phone OTP token -> returns original ref, NO duplicate!
    r2 = client.post("/api/complaints/", json=payload, headers=citizen_headers_for_phone("9876543211"))
    assert r2.status_code == 200, r2.text
    assert r2.json()["ref"] == ref1
    assert r2.json()["idempotent_replay"] is True
    assert r2.json()["tracking_code"] is None  # Never re-exposes secret tracking code hash.

    db = Session()
    assert db.query(Complaint).count() == 1
    db.close()

    # Different phone trying to replay the same idempotency_key -> 409 conflict!
    other_tok = _otp_token(client, "9876543222", "submit")
    r3 = client.post("/api/complaints/", json={**payload, "otp_token": other_tok}, headers=citizen_headers_for_phone("9876543222"))
    assert r3.status_code == 409

    # New key with invalid OTP token still fails with 401 (never bypasses OTP).
    r4 = client.post("/api/complaints/", json={**payload, "idempotency_key": "idemp_test_key_0002_xyz", "otp_token": "bad.tok"}, headers=citizen_headers_for_phone("9876543210"))
    assert r4.status_code == 401


def test_silent_citizen_unanswered_clarification_and_unconfirmed_closure(env):
    _, Session, _, _ = env
    db = Session()
    ts = now()
    # 1) Unanswered clarification > 48h (urgent -> escalated to officer for human attention).
    c1 = Complaint(
        title="Urgent issue",
        description="Needs detail",
        language="en",
        category="other",
        subcategory="general",
        department="General Administration",
        status="Pending Verification",
        urgency="high",
        area="Baner",
        created_at=ts - timedelta(hours=60),
        ai_trace=[{"agent": "understanding", "out": {"clarification_required": True, "missing_information": ["details"]}}],
    )
    # 2) Unconfirmed closure > 72h with NO citizen feedback (silence != consent).
    c2 = Complaint(
        title="Repaired pothole",
        description="Fixed pothole on main road",
        language="hi",
        category="roads",
        subcategory="pothole",
        department="Public Works",
        status="Resolved",
        area="Wakad",
        created_at=ts - timedelta(days=6),
        resolved_at=ts - timedelta(hours=80),
    )
    db.add_all([c1, c2])
    db.commit()

    recs = followup_agent.observe_and_recommend(db, ref_now=ts)
    by_type = {(r["complaint_id"], r["trigger_type"]): r for r in recs}
    assert (c1.id, "unanswered_clarification") in by_type
    assert by_type[(c1.id, "unanswered_clarification")]["audience"] == "officer"
    assert by_type[(c1.id, "unanswered_clarification")]["auto_action_taken"] is False

    assert (c2.id, "unconfirmed_closure") in by_type
    assert "मौन" in by_type[(c2.id, "unconfirmed_closure")]["preview_message"]
    assert by_type[(c2.id, "unconfirmed_closure")]["audience"] == "citizen"

    # Draft creation starts truthfully as delivery_status='not_sent'.
    d = followup_agent.create_draft(db, c2, trigger_type="unconfirmed_closure", audience="citizen", language="hi", task_id=None, message_text=None, actor="ADM2")
    assert d.delivery_status == "not_sent"
    assert d.sent_at is None
    db.close()


def test_sms_simulation_requires_admin_and_labels_simulated_local(env):
    client, Session, tokens, _ = env
    assert client.post("/api/admin/intake/sms-simulate", json={"message": "Water leak near Baner"}).status_code == 401
    assert client.post("/api/admin/intake/sms-simulate", json={"message": "Water leak near Baner"}, headers=tokens["off1"]).status_code == 403
    r = client.post("/api/admin/intake/sms-simulate", json={"message": "Water leak near Baner Road", "language": "en"}, headers=tokens["admin"])
    assert r.status_code == 200
    body = r.json()
    assert body["channel"] == "simulated_local"
    assert body["real_sms_sent"] is False
    assert body["real_sms_received"] is False
    assert body["complaint_created"] is False
    assert body["preview"]["category"] == "water"

    db = Session()
    assert db.query(Complaint).count() == 0  # Simulation never creates a grievance.
    db.close()


# ---------------- Extension 6: Root-Cause Intelligence & Aggregated Hotspots ----------------

def test_root_causes_separates_single_vs_recurring_cross_category_and_protects_pii(env):
    client, Session, tokens, ids = env
    db = Session()
    ts = now()

    # Cluster A (Shivaji Nagar, Ward 12): recurring drainage issues over time + reopen + cross-category road damage.
    d1 = Complaint(
        title="Drain overflow", description="Drainage choked near bus stop", category="sanitation", subcategory="drainage",
        department="Sanitation", area="Shivaji Nagar", ward="Ward 12", phone="9999911111", address="Flat 4B Private",
        status="Resolved", officer_id=ids["off1"], created_at=ts - timedelta(days=30), resolved_at=ts - timedelta(days=25),
        reopen_count=1, visible=True, latitude=19.151234, longitude=77.311234,
    )
    d2 = Complaint(
        title="Drain choked again", description="Gutter overflow after rain", category="sanitation", subcategory="drainage",
        department="Sanitation", area="Shivaji Nagar", ward="Ward 12", phone="9999922222", address="Flat 7C Private",
        status="In Progress", officer_id=ids["off1"], created_at=ts - timedelta(days=5), recurrence_of=1, relation_type="recurrence",
        visible=True, latitude=19.151290, longitude=77.311280,
    )
    rd1 = Complaint(
        title="Road pothole", description="Waterlogged pothole near bus stop", category="roads", subcategory="pothole",
        department="Public Works", area="Shivaji Nagar", ward="Ward 12", phone="9999933333",
        status="Assigned", officer_id=ids["off2"], created_at=ts - timedelta(days=10), visible=True,
    )

    # Cluster B (Wakad, Ward 4): two duplicate reports of ONE active incident within 2 days, NO GPS.
    w1 = Complaint(
        title="Streetlight off", description="Dark street near temple", category="electricity", subcategory="streetlight",
        department="Electricity", area="Wakad", ward="Ward 4", phone="9999944444",
        status="In Progress", officer_id=ids["off2"], created_at=ts - timedelta(days=2), visible=True,
    )
    w2 = Complaint(
        title="Streetlight off report 2", description="Same pole dark near temple", category="electricity", subcategory="streetlight",
        department="Electricity", area="Wakad", ward="Ward 4", phone="9999955555",
        status="Pending Verification", created_at=ts - timedelta(days=1), duplicate_of=4, relation_type="duplicate", visible=True,
    )

    # Unreviewed sensitive complaint must NEVER appear in root causes or public hotspots.
    sens = Complaint(
        title="Harassment case", description="Private sensitive report", category="other", subcategory="general",
        department="General Administration", area="SecretArea", ward="Ward 99", sensitive=True, human_reviewed=False,
        phone="9999966666", status="Pending Verification", created_at=ts - timedelta(days=1), visible=False,
    )
    db.add_all([d1, d2, rd1, w1, w2, sens])
    db.commit()
    db.close()

    # Admin sees both clusters; recurring vs single-incident separated; cross-category detected; zero PII!
    adm_rc = client.get("/api/staff/memory/root-causes", headers=tokens["admin"])
    assert adm_rc.status_code == 200
    data = adm_rc.json()
    assert data["hypothesis_type"] == "possible_root_cause"
    assert data["estimate_type"] == "historical_heuristic"
    raw_json = adm_rc.text
    assert "9999911111" not in raw_json
    assert "Flat 4B Private" not in raw_json
    assert "SecretArea" not in raw_json

    hyps = data["hypotheses"]
    drain_h = next(h for h in hyps if h["category"] == "sanitation" and "Shivaji Nagar" in h["locality_label"])
    assert drain_h["pattern_kind"] == "recurring_incidents_over_time"
    assert drain_h["cross_category_hypothesis"] == "drainage_waterlogging_may_accelerate_road_damage"

    elec_h = next(h for h in hyps if h["category"] == "electricity" and "Wakad" in h["locality_label"])
    assert elec_h["pattern_kind"] == "single_incident_multiple_reports"
    assert "no_gps_coordinates_text_locality_only" in elec_h["uncertainty_reasons"]

    # Distinct localities are NEVER merged.
    assert not any("Shivaji Nagar" in h["locality_label"] and "Wakad" in h["locality_label"] for h in hyps)

    # Officer isolation: off1 sees only Shivaji Nagar sanitation, NOT Wakad electricity!
    off1_rc = client.get("/api/staff/memory/root-causes", headers=tokens["off1"]).json()["hypotheses"]
    assert all(h["category"] == "sanitation" for h in off1_rc)

    # Verifier blocked from staff root-causes & hotspots.
    assert client.get("/api/staff/memory/root-causes", headers=tokens["ver"]).status_code == 403
    assert client.get("/api/staff/memory/hotspots", headers=tokens["ver"]).status_code == 403

    # Public hotspots: aggregated zone counts ONLY, zero coordinates, zero sensitive zones.
    pub = client.get("/api/public/hotspots")
    assert pub.status_code == 200
    pb = pub.json()
    assert pb["coordinates_exposed"] is False
    assert "19.151234" not in pub.text
    assert "SecretArea" not in pub.text
    assert any(z["zone"] == "Ward 12" for z in pb["zones"])


# ---------------- Migration 0007 Round-Trip on Temp Copy of demo_presentation.db ----------------

def test_migration_0007_upgrade_downgrade_roundtrip_on_demo_copy(tmp_path):
    src = Path(__file__).resolve().parent.parent / "demo_presentation.db"
    if not src.exists():
        pytest.skip("demo_presentation.db not present")
    copy_db = tmp_path / "demo_copy_0007.db"
    src_con = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    dst_con = sqlite3.connect(str(copy_db))
    src_con.backup(dst_con)
    before_count = src_con.execute("SELECT COUNT(*) FROM complaints").fetchone()[0]
    src_con.close()
    dst_con.close()

    cfg = _alembic_cfg(copy_db)
    command.upgrade(cfg, "0007_wave2_offline_idempotency")
    eng = create_engine(f"sqlite:///{copy_db.as_posix()}")
    cols = {c["name"] for c in inspect(eng).get_columns("complaints")}
    assert "idempotency_key" in cols
    with eng.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0007_wave2_offline_idempotency"
        assert conn.execute(text("SELECT COUNT(*) FROM complaints")).scalar() == before_count
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    eng.dispose()

    command.downgrade(cfg, "0006_wave1_extensions")
    eng = create_engine(f"sqlite:///{copy_db.as_posix()}")
    assert "idempotency_key" not in {c["name"] for c in inspect(eng).get_columns("complaints")}
    eng.dispose()

    command.upgrade(cfg, "0007_wave2_offline_idempotency")
    eng = create_engine(f"sqlite:///{copy_db.as_posix()}")
    with eng.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0007_wave2_offline_idempotency"
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    eng.dispose()


def test_service_worker_excludes_sensitive_endpoints_from_cache():
    sw_path = Path(__file__).resolve().parents[2] / "frontend" / "public" / "sw.js"
    assert sw_path.is_file()
    sw = sw_path.read_text(encoding="utf-8")
    for prefix in ("'/api/staff/'", "'/api/admin/'", "'/api/auth/'", "'/api/otp/'", "'/api/complaints/'"):
        assert prefix in sw
    assert "req.headers.get('Authorization')" in sw
    assert "caches.delete(k)" in sw
