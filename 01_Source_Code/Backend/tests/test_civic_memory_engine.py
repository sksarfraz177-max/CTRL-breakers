"""Phase 3 + Audit Remediation tests: Civic Memory matching, officer isolation, GPS clustering, upsert, and risk heuristics."""
import atexit
import os
import shutil
import sys
import tempfile
from datetime import timedelta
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

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from models import CivicPattern, Complaint, Feedback, StatusHistory, User, now  # noqa: E402
from security import hash_password  # noqa: E402
from services import civic_memory  # noqa: E402


def test_matching_distinguishes_duplicate_recurrence_cross_language_and_never_merges_by_area_or_ward_only():
    t_now = now()

    open_pipe = {
        "id": 1, "category": "water", "subcategory": "leakage",
        "area": "Shivaji Nagar", "street": "MG Road", "landmark": "Gate 2", "ward": "Ward 4",
        "text": "Clean water pipe leaking near Gate 2 on MG Road",
        "status": "In Progress", "created_at": t_now - timedelta(days=2), "ever_resolved": False,
        "affected_asset": "water_pipe", "symptoms": ["leaking"],
    }
    resolved_pipe = {
        "id": 2, "category": "water", "subcategory": "leakage",
        "area": "Shivaji Nagar", "street": "MG Rd", "landmark": "Gate 2", "ward": "Ward 4",
        "text": "Water main burst near Gate 2",
        "status": "Resolved", "created_at": t_now - timedelta(days=40),
        "resolved_at": t_now - timedelta(days=35), "ever_resolved": True,
        "affected_asset": "water_pipe", "symptoms": ["burst", "leaking"],
    }
    pothole_same_gps = {
        "id": 3, "category": "roads", "subcategory": "pothole",
        "area": "Shivaji Nagar", "street": "MG Road", "landmark": "Gate 2", "ward": "Ward 4",
        "latitude": 19.1500, "longitude": 77.3100,
        "text": "Large pothole on MG Road near Gate 2",
        "status": "Pending Verification", "created_at": t_now - timedelta(days=1), "ever_resolved": False,
        "affected_asset": "pothole", "symptoms": [],
    }
    new_mr = {
        "category": "water", "subcategory": "leakage",
        "area": "Shivaji Nagar", "street": "MG Road", "landmark": "Gate 2", "ward": "Ward 4",
        "latitude": 19.15005, "longitude": 77.31005,
        "text": "आमच्या भागात पाणी गळत आहे",
        "affected_asset": "water_pipe", "symptoms": ["leaking"],
    }
    res = civic_memory.find_related_complaints(new_mr, [open_pipe, resolved_pipe, pothole_same_gps], ref_now=t_now)
    assert [m["id"] for m in res["duplicates"]] == [1], res
    assert [m["id"] for m in res["recurrences"]] == [2], res
    # GPS proximity never overrides unrelated category/subcategory.
    assert all(m["id"] != 3 for m in res["all"]), res

    # Strict anti-merge: area-only or ward-only MUST NEVER match even with identical text/subcategory/asset.
    area_only_hist = {
        "id": 4, "category": "water", "subcategory": "leakage",
        "area": "Shivaji Nagar", "street": None, "landmark": None, "ward": None,
        "latitude": None, "longitude": None,
        "text": "Water pipe leaking badly", "status": "In Progress",
        "created_at": t_now - timedelta(days=1), "ever_resolved": False,
        "affected_asset": "water_pipe", "symptoms": ["leaking"],
    }
    area_only_new = {
        "category": "water", "subcategory": "leakage",
        "area": "Shivaji Nagar", "street": None, "landmark": None, "ward": None,
        "latitude": None, "longitude": None,
        "text": "Water pipe leaking badly", "affected_asset": "water_pipe", "symptoms": ["leaking"],
    }
    assert civic_memory.match_candidate(area_only_new, area_only_hist, ref_now=t_now) is None
    assert civic_memory.match_candidate({**area_only_new, "area": None, "ward": "Ward 4"}, {**area_only_hist, "area": None, "ward": "Ward 4"}, ref_now=t_now) is None
    assert civic_memory.build_location_key(area="Shivaji Nagar") == "unknown"
    assert civic_memory.build_location_key(ward="Ward 4") == "unknown"
    assert civic_memory.build_location_key(area="Shivaji Nagar", ward="Ward 4") == "unknown"

    # Prior resolution ALWAYS beats active duplicate window even if recently reopened.
    recently_reopened = {
        "id": 5, "category": "water", "subcategory": "leakage",
        "area": "Shivaji Nagar", "street": "MG Road", "landmark": "Gate 2", "ward": "Ward 4",
        "text": "Water pipe leaking near Gate 2",
        "status": "Reopened", "created_at": t_now - timedelta(days=3),
        "resolved_at": t_now - timedelta(days=2), "ever_resolved": True,
        "affected_asset": "water_pipe", "symptoms": ["leaking"],
    }
    m_reopen = civic_memory.match_candidate(new_mr, recently_reopened, ref_now=t_now)
    assert m_reopen is not None and m_reopen["link_type"] == "recurrence"


def test_normalize_place_handles_ward_no_and_abbreviations():
    assert civic_memory.normalize_place("Ward 4") == "ward 4"
    assert civic_memory.normalize_place("Ward No. 4") == "ward 4"
    assert civic_memory.normalize_place("Ward Number 4") == "ward 4"
    assert civic_memory.normalize_place("Prabhag 4") == "ward 4"
    assert civic_memory.normalize_place("Prabhag No. 4") == "ward 4"
    assert civic_memory.normalize_place("MG Rd") == "mg road"
    assert civic_memory.normalize_place("MG Marg") == "mg road"


def test_sparse_data_risk_never_high_under_three_complaints():
    score, level, conf = civic_memory.compute_heuristic_risk(2, 1, 1, 1, 2.0, 2.0)
    assert score >= 0.60
    assert level == "medium"  # capped because complaint_count < 3
    assert conf == 0.40

    score3, level3, conf3 = civic_memory.compute_heuristic_risk(3, 1, 1, 1, 2.0, 2.0)
    assert score3 >= 0.60
    assert level3 == "high"
    assert conf3 == 0.60


def test_refresh_patterns_upsert_gps_clustering_officer_isolation_days_filter_and_truncation(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/mem.db", connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=eng)
    try:
        database.Base.metadata.create_all(bind=eng)
        db = Session()
        try:
            off_w1 = User(login_id="CM_W1", name="Water Off 1", role="officer", department="Water Supply", password_hash=hash_password("password123"))
            off_w2 = User(login_id="CM_W2", name="Water Off 2", role="officer", department="Water Supply", password_hash=hash_password("password123"))
            off_r = User(login_id="CM_R", name="Roads Off", role="officer", department="Public Works", password_hash=hash_password("password123"))
            adm = User(login_id="CM_A", name="Admin", role="admin", password_hash=hash_password("password123"))
            db.add_all([off_w1, off_w2, off_r, adm])
            db.flush()

            t0 = now() - timedelta(days=120)
            # Old water leak (120d ago) resolved and later reopened -> resolved_at cleared, history preserved!
            c1 = Complaint(
                title="Pipe leak 1", description="Water pipe leak", category="water", subcategory="leakage",
                department="Water Supply", area="Kothrud", street="MG Road", landmark="Gate 2", ward="Ward 4",
                latitude=19.15000, longitude=77.31000,
                status="Reopened", officer_id=off_w1.id, created_at=t0, sla_due=t0 + timedelta(hours=48),
                resolved_at=None, reopen_count=1, relation_type="reopened", quality=2, sensitive=False,
            )
            db.add(c1)
            db.flush()
            resolved_ts = t0 + timedelta(hours=72)
            db.add(StatusHistory(complaint_id=c1.id, previous="In Progress", new="Resolved", actor="VER", at=resolved_ts))
            db.add(Feedback(complaint_id=c1.id, rating=2, comment="Leaked again"))

            # Different landmark text ("Main Gate") ONLY 17.5m away -> clusters into same CivicPattern via GPS!
            c2 = Complaint(
                title="Pipe leak 2", description="Pipe leaking again", category="water", subcategory="leakage",
                department="Water Supply", area="Kothrud", street=None, landmark="Main Gate", ward="Ward 4",
                latitude=19.15015, longitude=77.31005,
                status="Pending Verification", officer_id=off_w1.id, created_at=now() - timedelta(days=2),
                sla_due=now() + timedelta(hours=46), recurrence_of=c1.id, relation_type="recurrence",
                sensitive=False,
            )
            # Peer officer (off_w2) human-reviewed sensitive complaint in SAME location & department!
            c_peer_sens = Complaint(
                title="Peer reviewed sensitive", description="Sensitive case for off_w2", category="water", subcategory="leakage",
                department="Water Supply", area="Kothrud", street="MG Road", landmark="Gate 2", ward="Ward 4",
                latitude=19.15002, longitude=77.31002,
                status="Pending Verification", officer_id=off_w2.id, created_at=now() - timedelta(days=1),
                sensitive=True, human_reviewed=True,
            )
            # Unreviewed sensitive complaint -> excluded everywhere!
            c_unrev = Complaint(
                title="Secret threat", description="Bribe and threat", category="water", subcategory="leakage",
                department="Water Supply", area="Kothrud", street="MG Road", landmark="Gate 2", ward="Ward 4",
                status="Pending Verification", officer_id=off_w1.id, created_at=now() - timedelta(days=1),
                sensitive=True, human_reviewed=False,
            )
            # Area-only complaint -> NOT merged into any pattern!
            c_area_only = Complaint(
                title="Vague area leak", description="Some leak", category="water", subcategory="leakage",
                department="Water Supply", area="Kothrud", status="Pending Verification",
                officer_id=off_w1.id, created_at=now() - timedelta(days=1), sensitive=False,
            )
            # Roads complaint with NO quality and NO feedback -> None (never fabricated).
            c_road = Complaint(
                title="Pothole", description="Big pothole", category="roads", subcategory="pothole",
                department="Public Works", area="Baner", street="Baner Road", ward="Ward 8",
                status="Pending Verification", officer_id=off_r.id, created_at=now() - timedelta(days=3),
                sla_due=now() + timedelta(hours=100), sensitive=False,
            )
            db.add_all([c2, c_peer_sens, c_unrev, c_area_only, c_road])
            db.commit()

            count = civic_memory.refresh_patterns(db)
            db.commit()
            assert count == 2

            water_p = db.query(CivicPattern).filter_by(category="water").first()
            road_p = db.query(CivicPattern).filter_by(category="roads").first()
            water_id_before = water_p.id
            road_id_before = road_p.id

            # GPS clustered c1, c2, c_peer_sens (3), while excluding c_unrev and c_area_only!
            assert water_p.complaint_count == 3
            assert water_p.recurred_after_resolution_count == 1
            assert water_p.reopen_count == 1
            assert water_p.avg_quality == 2.0
            assert water_p.avg_feedback == 2.0
            assert water_p.last_resolved_at is not None  # reconstructed from StatusHistory!

            # Stable upsert: inserting an earlier-ordered pattern (id=0) via human review preserves existing IDs!
            c_early_sens = Complaint(
                id=0, title="Early health issue", description="Mosquito breeding", category="health", subcategory="mosquito",
                department="Health", area="Aundh", street="Aundh Rd", status="Pending Verification",
                created_at=now() - timedelta(days=1), sensitive=True, human_reviewed=False,
            )
            db.add(c_early_sens)
            db.commit()
            civic_memory.refresh_patterns(db)
            db.commit()
            c_early_sens.human_reviewed = True
            civic_memory.refresh_patterns(db)
            db.commit()
            assert db.query(CivicPattern).filter_by(category="water").first().id == water_id_before
            assert db.query(CivicPattern).filter_by(category="roads").first().id == road_id_before

            # Road pattern has no fabricated ratings and no premature preventive recommendation.
            assert road_p.avg_quality is None
            assert road_p.avg_feedback is None
            assert road_p.recommended_action_key is None

            # Strict officer isolation (off_w1 sees ONLY c1 + c2, NEVER off_w2's c_peer_sens or c_unrev!).
            sw1 = civic_memory.memory_summary(db, off_w1, days=None)
            assert sw1["stats"]["total_patterns"] == 1
            assert sw1["recurring_locations"][0]["complaint_count"] == 2
            pdet_w1 = civic_memory.pattern_detail(db, off_w1, water_id_before)
            assert len(pdet_w1["history"]) == 2
            assert all("Peer reviewed sensitive" not in h["title"] and "Secret threat" not in h["title"] for h in pdet_w1["history"])
            # Historical resolved_at recovered from StatusHistory even though c1.resolved_at is None!
            h_c1 = next(h for h in pdet_w1["history"] if h["ref"] == f"GRV-{1000 + c1.id}")
            assert h_c1["resolved_at"] == resolved_ts

            # off_w2 sees ONLY c_peer_sens (1 complaint, not recurring!).
            sw2 = civic_memory.memory_summary(db, off_w2, days=None)
            assert sw2["stats"]["total_patterns"] == 1
            assert sw2["recurring_locations"] == []
            # off_r cannot open water pattern detail at all.
            assert civic_memory.pattern_detail(db, off_r, water_id_before) is None

            # Consistent days=30 filter across stats, recurring_locations, categories, and trends!
            s30 = civic_memory.memory_summary(db, adm, days=30)
            water_30 = next(p for p in s30["recurring_locations"] if p["category"] == "water")
            assert water_30["complaint_count"] == 2  # c2 + c_peer_sens (c1 is 120d old -> excluded!)
            assert water_30["reopen_count"] == 0     # c1 is 120d old!
            assert s30["stats"]["reopened_patterns"] == 0
            assert s30["stats"]["recurred_after_resolution"] == 1
            # Trends strictly separate recurred vs reopened!
            sa_all = civic_memory.memory_summary(db, adm, days=None)
            assert sa_all["stats"]["reopened_patterns"] == 1
            assert sa_all["stats"]["recurred_after_resolution"] == 1
            old_month = t0.strftime("%Y-%m")
            m_old = next(m for m in sa_all["trends"] if m["month"] == old_month)
            assert m_old["reopened"] == 1 and m_old["recurred"] == 0

            # Truncation metadata when >10 complaints exist in one pattern.
            extra = [
                Complaint(
                    title=f"Drain {i}", description="Drainage blocked", category="sanitation", subcategory="drainage",
                    department="Sanitation", area="Pimpri", street="Link Road", status="Pending Verification",
                    created_at=now() - timedelta(hours=i), sensitive=False,
                )
                for i in range(12)
            ]
            db.add_all(extra)
            db.commit()
            civic_memory.refresh_patterns(db)
            db.commit()
            san_p = db.query(CivicPattern).filter_by(category="sanitation").first()
            san_det = civic_memory.pattern_detail(db, adm, san_p.id)
            assert san_det["truncated"] is True
            assert san_det["total_evidence_count"] == 12
            assert len(san_det["history"]) == 10
        finally:
            db.close()
    finally:
        eng.dispose()
