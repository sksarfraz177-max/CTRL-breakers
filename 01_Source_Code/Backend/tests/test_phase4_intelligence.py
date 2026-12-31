"""Phase 4 comprehensive tests: normalized root causes, 150m GPS clustering, TruthAssessment integration, preventive actions, and migration 0008."""
from datetime import timedelta
import os
import sqlite3
import tempfile
from pathlib import Path

_TMP_ROOT = tempfile.mkdtemp(prefix="hf_phase4_")
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP_ROOT, 'phase4_boot.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", str(Path(_TMP_ROOT, "uploads_boot")))
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-phase4-secret")
os.environ.setdefault("GEMINI_API_KEY", "")

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from database import Base, get_db
from main import app
from models import Audit, Complaint, PreventiveAction, TruthAssessment, User, now
from security import hash_password, sign


def _alembic_cfg(db_path: Path) -> Config:
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


@pytest.fixture()
def env(tmp_path):
    db_path = tmp_path / "phase4.db"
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
    adm = User(login_id="ADM4", name="Admin Four", role="admin", department="General Administration", password_hash=pw)
    off = User(login_id="OFF4", name="Officer Four", role="officer", department="Water Supply", password_hash=pw)
    ver = User(login_id="VER4", name="Verifier Four", role="verifier", department="General Administration", password_hash=pw)
    db.add_all([adm, off, ver])
    db.commit()
    tokens = {
        "admin": {"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': adm.id, 'v': 0}, 3600)}"},
        "officer": {"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': off.id, 'v': 0}, 3600)}"},
        "verifier": {"Authorization": f"Bearer {sign({'typ': 'staff', 'uid': ver.id, 'v': 0}, 3600)}"},
    }
    ids = {"admin": adm.id, "officer": off.id, "off": off.id, "verifier": ver.id}
    db.close()
    try:
        with TestClient(app) as client:
            yield client, Session, tokens, ids
    finally:
        app.dependency_overrides.clear()
        eng.dispose()


def test_place_normalization_and_150m_gps_clustering_and_disambiguation(env):
    client, Session, tokens, ids = env
    db = Session()
    ts = now()

    # Baner Rd & Baner Road (same area + street abbreviation) MUST merge.
    c1 = Complaint(
        title="Leak 1", description="Pipe leaking near Baner Rd", category="water", subcategory="leakage",
        department="Water Supply", area="Baner", street="Baner Rd", status="In Progress", officer_id=ids["off"],
        created_at=ts - timedelta(days=20), latitude=19.15000, longitude=77.31000, visible=True,
    )
    c2 = Complaint(
        title="Leak 2", description="Pipe burst on Baner Road", category="water", subcategory="leakage",
        department="Water Supply", area="Baner", street="Baner Road", status="Assigned", officer_id=ids["off"],
        created_at=ts - timedelta(days=2), latitude=19.15050, longitude=77.31020, visible=True,  # ~60m away
    )

    # Station Road in TWO distinct areas MUST NEVER merge.
    s1 = Complaint(
        title="Pothole Kothrud", description="Pothole on Station Road", category="roads", subcategory="pothole",
        department="Public Works", area="Kothrud", street="Station Road", status="In Progress",
        created_at=ts - timedelta(days=5), visible=True,
    )
    s2 = Complaint(
        title="Pothole Deccan", description="Pothole on Station Road", category="roads", subcategory="pothole",
        department="Public Works", area="Deccan", street="Station Road", status="In Progress",
        created_at=ts - timedelta(days=4), visible=True,
    )
    db.add_all([c1, c2, s1, s2])
    db.commit()
    db.close()

    res = client.get("/api/staff/memory/root-causes?days=90", headers=tokens["admin"])
    assert res.status_code == 200
    hyps = res.json()["hypotheses"]
    baner_h = [h for h in hyps if h["category"] == "water" and "Baner" in h["locality_label"]]
    assert len(baner_h) == 1
    assert baner_h[0]["report_count"] == 2
    assert baner_h[0]["pattern_kind"] == "recurring_incidents_over_time"

    # Kothrud & Deccan single reports did NOT merge into a fake 2-report cluster.
    assert not any(h["category"] == "roads" and "Station" in h["locality_label"] for h in hyps)


def test_truth_assessment_contradiction_elevates_failed_repair_and_cross_refs(env):
    client, Session, tokens, ids = env
    db = Session()
    ts = now()

    w1 = Complaint(
        title="Water leak", description="Recurring leak near market", category="water", subcategory="leakage",
        department="Water Supply", area="Wakad", ward="Ward No. 5", status="Resolved", officer_id=ids["off"],
        created_at=ts - timedelta(days=10), resolved_at=ts - timedelta(days=5), visible=True,
    )
    # Cross-category road damage in same Ward (Prabhag 5 == Ward No. 5!).
    r1 = Complaint(
        title="Road sink", description="Surface damaged near market", category="roads", subcategory="damaged",
        department="Public Works", area="Wakad", ward="Prabhag 5", status="Assigned",
        created_at=ts - timedelta(days=3), visible=True,
    )
    db.add_all([w1, r1])
    db.flush()

    # Non-blocked TruthAssessment with resolution_scope_mismatch -> counts as failed repair!
    db.add(TruthAssessment(
        complaint_id=w1.id, cycle_number=1, trigger="review",
        assessment_status="contradictory_needs_review", basis_level="high",
        contradiction_codes=["resolution_scope_mismatch"], snapshot={},
    ))
    db.commit()
    r1_ref = f"GRV-{1000 + r1.id}"
    w1_ref = f"GRV-{1000 + w1.id}"
    db.close()

    res = client.get("/api/staff/memory/root-causes?category=water", headers=tokens["admin"])
    assert res.status_code == 200
    hyps = res.json()["hypotheses"]
    assert len(hyps) == 1
    h = hyps[0]
    assert h["failed_repair_count"] == 1
    assert h["truth_contradiction_count"] == 1
    assert h["cross_category_hypothesis"] == "underground_water_leak_may_correlate_with_road_damage"
    assert r1_ref in h["cross_category_refs"]
    assert h["citations"][0]["ref"] == w1_ref
    assert h["citations"][0]["failed_repair"] is True
    assert "resolution_scope_mismatch" in h["citations"][0]["truth_contradictions"]
    assert "truth_assessment_contradiction_present" in h["uncertainty_reasons"]


def test_preventive_action_lifecycle_rbac_audit_and_stale_flag(env):
    client, Session, tokens, ids = env
    db = Session()
    ts = now()
    for i in range(2):
        db.add(Complaint(
            title=f"Drain {i}", description="Drain choked", category="sanitation", subcategory="drainage",
            department="Sanitation", area="Aundh", ward="Ward 7", status="In Progress",
            officer_id=ids["off"], created_at=ts - timedelta(days=20 - i * 18), visible=True,
        ))
    db.commit()
    db.close()

    hyps = client.get("/api/staff/memory/root-causes", headers=tokens["admin"]).json()["hypotheses"]
    h = hyps[0]
    payload = {
        "pattern_key": h["pattern_key"],
        "locality_label": h["locality_label"],
        "category": h["category"],
        "subcategory": h["subcategory"],
        "possible_cause_key": h["possible_cause_key"],
        "preventive_action_key": h["preventive_action_key"],
        "decision": "approved",
        "note": "Schedule desilting inspection with ward engineer.",
        "evidence_refs": [ct["ref"] for ct in h["citations"]],
        "report_count": h["report_count"],
    }

    # Officer & verifier strictly blocked from decisions & history.
    assert client.post("/api/admin/memory/root-causes/decision", json=payload, headers=tokens["officer"]).status_code == 403
    assert client.post("/api/admin/memory/root-causes/decision", json=payload, headers=tokens["verifier"]).status_code == 403
    assert client.get("/api/admin/memory/preventive-actions", headers=tokens["officer"]).status_code == 403

    # Short reason rejected.
    assert client.post("/api/admin/memory/root-causes/decision", json={**payload, "note": "ok"}, headers=tokens["admin"]).status_code == 422

    # Admin approves advisory inspection -> persisted & audited, never auto-closes complaints.
    r = client.post("/api/admin/memory/root-causes/decision", json=payload, headers=tokens["admin"])
    assert r.status_code == 200 and r.json()["auto_executed"] is False

    db = Session()
    assert db.query(PreventiveAction).count() == 1
    assert db.query(Audit).filter_by(action="preventive_action_decided").count() == 1
    assert db.query(Complaint).filter_by(status="Resolved").count() == 0
    db.close()

    # Officer sees non-private decision summary; Admin sees full note & decided_by.
    off_h = client.get("/api/staff/memory/root-causes", headers=tokens["officer"]).json()["hypotheses"][0]
    assert off_h["preventive_decision"]["decision"] == "approved"
    assert off_h["preventive_decision"]["stale_after_new_reports"] is False
    assert "note" not in off_h["preventive_decision"]

    # Adding a new complaint in same pattern flips stale_after_new_reports=True!
    db = Session()
    db.add(Complaint(
        title="Drain 3", description="Drain choked again", category="sanitation", subcategory="drainage",
        department="Sanitation", area="Aundh", ward="Ward 7", status="In Progress",
        officer_id=ids["off"], created_at=ts, visible=True,
    ))
    db.commit()
    db.close()
    adm_h = client.get("/api/staff/memory/root-causes", headers=tokens["admin"]).json()["hypotheses"][0]
    assert adm_h["preventive_decision"]["stale_after_new_reports"] is True
    assert adm_h["preventive_decision"]["decided_by"] == "ADM4"


def test_public_hotspots_filters_and_privacy(env):
    client, Session, _, _ = env
    db = Session()
    ts = now()
    db.add_all([
        Complaint(title="Pub water", description="x", category="water", subcategory="leakage", department="Water Supply", area="Baner", ward="Ward 1", status="In Progress", visible=True, created_at=ts - timedelta(days=5), latitude=19.155, longitude=77.315),
        Complaint(title="Old roads", description="x", category="roads", subcategory="pothole", department="Public Works", area="Wakad", ward="Ward 2", status="Resolved", visible=True, created_at=ts - timedelta(days=120)),
        Complaint(title="Hidden sens", description="x", category="water", subcategory="leakage", department="Water Supply", area="Secret", ward="Ward 9", sensitive=True, human_reviewed=False, visible=True, created_at=ts - timedelta(days=1)),
    ])
    db.commit()
    db.close()

    r30 = client.get("/api/public/hotspots?days=30&category=water")
    assert r30.status_code == 200
    assert r30.json()["coordinates_exposed"] is False
    assert "19.155" not in r30.text
    assert "Ward 9" not in r30.text
    assert [z["zone"] for z in r30.json()["zones"]] == ["Ward 1"]


def test_migration_0008_upgrade_downgrade_roundtrip_on_demo_copy(tmp_path):
    src = Path(__file__).resolve().parent.parent / "demo_presentation.db"
    if not src.exists():
        pytest.skip("demo_presentation.db not present")
    copy_db = tmp_path / "demo_copy_0008.db"
    src_con = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    dst_con = sqlite3.connect(str(copy_db))
    src_con.backup(dst_con)
    before_count = src_con.execute("SELECT COUNT(*) FROM complaints").fetchone()[0]
    src_con.close()
    dst_con.close()

    cfg = _alembic_cfg(copy_db)
    command.upgrade(cfg, "0008_preventive_actions")
    eng = create_engine(f"sqlite:///{copy_db.as_posix()}")
    assert "preventive_actions" in inspect(eng).get_table_names()
    with eng.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0008_preventive_actions"
        assert conn.execute(text("SELECT COUNT(*) FROM complaints")).scalar() == before_count
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    eng.dispose()

    command.downgrade(cfg, "0007_wave2_offline_idempotency")
    eng = create_engine(f"sqlite:///{copy_db.as_posix()}")
    assert "preventive_actions" not in inspect(eng).get_table_names()
    eng.dispose()

    command.upgrade(cfg, "0008_preventive_actions")
    eng = create_engine(f"sqlite:///{copy_db.as_posix()}")
    with eng.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0008_preventive_actions"
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    eng.dispose()
