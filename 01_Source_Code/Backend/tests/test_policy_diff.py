"""Phase 2B tests: Policy Change Visualizer and SQL-backed Impact Analysis."""
import copy
import json
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import database
from models import Complaint, PolicyVersion, User, now
from services.policy_conflicts import baseline_policy_document
from services.policy_diff import analyze_impact, diff_policies


@pytest.fixture()
def temp_db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/pd.db", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    database.Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        yield db
    finally:
        db.close()
        eng.dispose()


def test_identical_policies_produce_empty_diff():
    base = baseline_policy_document()
    res = diff_policies(base, copy.deepcopy(base))
    assert res["valid"] is True
    assert res["changes"] == []
    assert res["summary"]["total"] == 0
    assert res["summary"]["changed_categories"] == []


def test_diff_detects_all_change_types_deterministically():
    base = baseline_policy_document()
    nxt = copy.deepcopy(base)

    # Category added
    nxt["categories"]["parks"] = {
        "department": "Parks & Gardens",
        "sla_hours": 96,
        "enabled": True,
        "generic_keywords": ["park"],
        "subcategories": {"bench": {"keywords": ["broken bench"], "enabled": True}},
        "escalation_tiers": [],
    }
    # Category removed
    del nxt["categories"]["health"]
    # Department + SLA changed
    nxt["categories"]["water"]["department"] = "Urban Water Board"
    nxt["categories"]["water"]["sla_hours"] = 24
    # Subcategory added & keyword added/removed
    nxt["categories"]["water"]["subcategories"]["meter"] = {"keywords": ["water meter"], "enabled": True}
    nxt["categories"]["water"]["subcategories"]["leakage"]["keywords"].remove("drip")
    nxt["categories"]["water"]["subcategories"]["leakage"]["keywords"].append("valve crack")
    # Escalation tier added
    nxt["categories"]["water"]["escalation_tiers"] = [
        {"after_pct": 75, "target_role": "admin", "action": "notify_warning"},
    ]
    # Sensitivity setting changed + extra sensitive keyword
    nxt["extra_sensitive_keywords"] = ["extortion ring"]
    nxt["urgent_keywords"].append("landslide")

    pv_base = PolicyVersion(version_number=1, name="v1", policy_document=base, status="published", created_by="ADMIN")
    pv_next = PolicyVersion(version_number=2, name="v2", policy_document=nxt, status="draft", created_by="ADMIN")

    r1 = diff_policies(pv_base, pv_next)
    r2 = diff_policies(base, nxt)
    assert r1 == r2  # Deterministic ordering & PolicyVersion support

    areas = {c["area"] for c in r1["changes"]}
    assert {"category", "subcategory", "department", "sla", "escalation", "keyword", "sensitivity", "urgent"}.issubset(areas)

    sla_ch = next(c for c in r1["changes"] if c["path"] == "categories.water.sla_hours")
    assert sla_ch["change_type"] == "modified"
    assert sla_ch["previous"] == 48
    assert sla_ch["new"] == 24
    assert "-24h" in sla_ch["explanation"]

    dept_ch = next(c for c in r1["changes"] if c["path"] == "categories.water.department")
    assert dept_ch["previous"] == "Water Supply"
    assert dept_ch["new"] == "Urban Water Board"

    assert r1["summary"]["sla_changed_categories"] == ["parks", "water"]
    assert r1["summary"]["department_changed_categories"] == ["parks", "water"]
    assert set(r1["summary"]["changed_categories"]) == {"health", "parks", "water"}


def test_malformed_diff_input_returns_invalid():
    res = diff_policies(None, baseline_policy_document())
    assert res["valid"] is False
    assert res["error"] == "invalid_policy_document"
    assert res["changes"] == []


def test_analyze_impact_uses_real_sql_counts_and_excludes_unreviewed_sensitive_and_pii(temp_db):
    off1 = User(login_id="PD_O1", name="Off 1", role="officer", department="Water Supply", password_hash="x$y")
    off2 = User(login_id="PD_O2", name="Off 2", role="officer", department="Water Supply", password_hash="x$y")
    temp_db.add_all([off1, off2])
    temp_db.flush()

    ts = now()
    temp_db.add_all([
        # Water: 1 pending recent (off1), 1 pending old (off1), 1 resolved recent (off2), 1 UNREVIEWED sensitive (must be excluded!)
        Complaint(
            title="Water pending recent", description="SECRET_CITIZEN_TEXT", phone="9876543210",
            address="123 Private Ln", latitude=19.15, longitude=77.31,
            category="water", status="In Progress", officer_id=off1.id,
            sensitive=False, human_reviewed=False, created_at=ts - timedelta(days=2),
        ),
        Complaint(
            title="Water pending old", description="Old leak", phone="9876543211",
            category="water", status="Assigned", officer_id=off1.id,
            sensitive=False, human_reviewed=False, created_at=ts - timedelta(days=60),
        ),
        Complaint(
            title="Water resolved recent", description="Fixed leak", phone="9876543212",
            category="water", status="Resolved", officer_id=off2.id,
            sensitive=False, human_reviewed=False, created_at=ts - timedelta(days=5), resolved_at=ts - timedelta(days=1),
        ),
        Complaint(
            title="SECRET_UNREVIEWED_SENSITIVE", description="Bribe demand", phone="9999988888",
            address="999 Secret St", latitude=19.99, longitude=77.99,
            category="water", status="Pending Verification",
            sensitive=True, human_reviewed=False, created_at=ts - timedelta(days=1),
        ),
        # Roads: unchanged category -> must NOT be counted in water-only diff!
        Complaint(
            title="Road pothole", description="Pothole", phone="9876543213",
            category="roads", status="Assigned", officer_id=off2.id,
            sensitive=False, human_reviewed=False, created_at=ts - timedelta(days=1),
        ),
    ])
    temp_db.commit()

    base = baseline_policy_document()
    nxt = copy.deepcopy(base)
    nxt["categories"]["water"]["sla_hours"] = 24  # SLA change on water only

    impact = analyze_impact(temp_db, base, nxt, recent_days=30)
    assert impact["valid"] is True
    assert impact["estimate_type"] == "historical_sql_counts"
    assert impact["excluded_unreviewed_sensitive"] is True
    assert "retain their original handling" in impact["note"]
    assert impact["totals"] == {
        "affected_categories": 1,
        "total_complaints": 3,                # excludes unreviewed sensitive AND unchanged roads
        "pending_complaints": 2,              # In Progress + Assigned
        "recent_complaints": 2,               # 2 eligible water complaints in last 30d
        "assigned_officers": 1,               # off1 only on pending water complaints
        "potentially_affected_by_sla": 2,
        "potentially_affected_by_department": 0,
    }

    blob = json.dumps(impact)
    for forbidden in ("SECRET_CITIZEN_TEXT", "SECRET_UNREVIEWED_SENSITIVE", "9876543210", "9999988888", "123 Private Ln", "19.15", "77.31"):
        assert forbidden not in blob


def test_analyze_impact_no_changes_returns_zero_totals(temp_db):
    base = baseline_policy_document()
    impact = analyze_impact(temp_db, base, copy.deepcopy(base))
    assert impact["totals"]["affected_categories"] == 0
    assert impact["totals"]["total_complaints"] == 0
    assert impact["by_category"] == []
