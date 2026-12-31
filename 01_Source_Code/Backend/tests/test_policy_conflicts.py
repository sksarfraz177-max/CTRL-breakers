"""Phase 2B tests: Deterministic Policy Conflict Detector."""
import copy
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import database
from models import PolicyVersion, User
from services.policy_conflicts import baseline_policy_document, detect_conflicts


@pytest.fixture()
def temp_db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/pc.db", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    database.Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        yield db
    finally:
        db.close()
        eng.dispose()


def test_baseline_catalog_policy_has_zero_conflicts():
    doc = baseline_policy_document()
    res = detect_conflicts(doc)
    assert res["conflicts"] == []
    assert res["summary"] == {
        "total": 0,
        "blocking_count": 0,
        "by_severity": {"critical": 0, "high": 0, "medium": 0, "warning": 0},
        "can_publish": True,
    }


def test_accepts_policy_version_orm_model():
    pv = PolicyVersion(
        version_number=1,
        name="Baseline",
        policy_document=baseline_policy_document(),
        status="draft",
        created_by="ADMIN",
    )
    res = detect_conflicts(pv)
    assert res["conflicts"] == []
    assert res["summary"]["can_publish"] is True


def test_malformed_documents_handled_safely():
    for bad in (None, "invalid", 123, [], {}, {"categories": []}, {"categories": "bad"}):
        res = detect_conflicts(bad)
        assert res["summary"]["can_publish"] is False
        assert res["conflicts"][0]["code"] == "invalid_policy_structure"
        assert res["conflicts"][0]["severity"] == "critical"
        assert res["conflicts"][0]["blocking"] is True


def test_invalid_sla_and_legacy_override_warning(temp_db):
    doc = baseline_policy_document()
    for bad_sla in (0, -10, 2161, True, "48", 12.5, None):
        d = copy.deepcopy(doc)
        d["categories"]["water"]["sla_hours"] = bad_sla
        res = detect_conflicts(d)
        codes = [c["code"] for c in res["conflicts"]]
        assert "invalid_sla_value" in codes
        assert res["summary"]["can_publish"] is False

    # Valid SLA differing from legacy Setting("category_sla") emits non-blocking warning.
    d_ok = copy.deepcopy(doc)
    d_ok["categories"]["water"]["sla_hours"] = 24
    res_warn = detect_conflicts(d_ok, sla_overrides={"water": 48})
    assert len(res_warn["conflicts"]) == 1
    c = res_warn["conflicts"][0]
    assert c["code"] == "conflicting_sla_override"
    assert c["severity"] == "warning"
    assert c["blocking"] is False
    assert res_warn["summary"]["can_publish"] is True


def test_missing_department_and_multi_department_conflicts():
    doc = baseline_policy_document()
    doc["categories"]["water"]["department"] = "   "
    doc["categories"]["roads"]["departments"] = ["Public Works", "Transport"]
    # Two category keys normalizing identically with conflicting departments.
    doc["categories"]["Water"] = {
        "department": "Irrigation",
        "sla_hours": 48,
        "enabled": True,
        "subcategories": {"misc": {"keywords": ["canal"], "enabled": True}},
    }
    res = detect_conflicts(doc)
    codes = {c["code"] for c in res["conflicts"]}
    assert "missing_department_mapping" in codes
    assert "multi_department_same_category" in codes
    assert res["summary"]["can_publish"] is False


def test_missing_category_or_subcategory_and_sensitive_baseline_protection():
    doc = baseline_policy_document()
    doc["sensitive_protect_baseline"] = False
    doc["categories"]["other"]["subcategories"]["general"]["enabled"] = False
    doc["categories"]["health"]["subcategories"]["mosquito"]["enabled"] = False
    doc["categories"]["health"]["subcategories"]["facility"]["enabled"] = False

    res = detect_conflicts(doc)
    codes = [c["code"] for c in res["conflicts"]]
    assert "sensitive_baseline_removal_blocked" in codes
    missing = [c for c in res["conflicts"] if c["code"] == "missing_category_or_subcategory"]
    assert {(c["path"], c["details"]["reason"]) for c in missing} == {
        ("categories.health.subcategories", "no_enabled_subcategories"),
        ("categories.other.subcategories", "no_enabled_subcategories"),
        ("categories.other.subcategories.general", "fallback_other_general_required"),
    }
    assert res["summary"]["can_publish"] is False


def test_duplicate_keywords_and_acknowledgement_rules():
    doc = baseline_policy_document()
    # Cross-category duplicate (high, blocking unless validly acknowledged).
    doc["categories"]["roads"]["subcategories"]["pothole"]["keywords"].append("LEAKAGE")
    # Cross-subcategory duplicate within water (medium, non-blocking).
    doc["categories"]["water"]["subcategories"]["no_supply"]["keywords"].append("pipe burst")
    # Sensitive term collision (high, blocking unless validly acknowledged).
    doc["categories"]["water"]["subcategories"]["leakage"]["keywords"].append("bribe")
    # Redundant/ReDoS-like string treated strictly as literal — must NOT raise or hang.
    doc["categories"]["water"]["subcategories"]["leakage"]["keywords"].append("(a+)+$")

    res = detect_conflicts(doc)
    by_code = {c["code"]: c for c in res["conflicts"]}
    assert by_code["duplicate_keyword_cross_category"]["severity"] == "high"
    assert by_code["duplicate_keyword_cross_category"]["blocking"] is True
    assert by_code["duplicate_keyword_cross_subcategory"]["severity"] == "medium"
    assert by_code["duplicate_keyword_cross_subcategory"]["blocking"] is False
    assert by_code["contradictory_keyword_with_sensitive"]["severity"] == "high"
    assert by_code["contradictory_keyword_with_sensitive"]["blocking"] is True
    assert res["summary"]["can_publish"] is False

    # Invalid acknowledgements (missing reason / timestamp / admin) do NOT clear blocking.
    bad_acks = [
        {"code": "duplicate_keyword_cross_category", "path": "keywords.leakage", "admin_id": "", "reason": "ok reason", "acknowledged_at": "2026-12-30T00:00:00"},
        {"code": "duplicate_keyword_cross_category", "path": "keywords.leakage", "admin_id": "ADMIN", "reason": "no", "acknowledged_at": "2026-12-30T00:00:00"},
        {"code": "duplicate_keyword_cross_category", "path": "keywords.leakage", "admin_id": "ADMIN", "reason": "valid reason", "acknowledged_at": "not-a-date"},
    ]
    res_bad_ack = detect_conflicts(doc, acknowledgements=bad_acks)
    assert res_bad_ack["summary"]["can_publish"] is False

    # Valid acknowledgements clear ONLY the matched high conflicts (not critical!).
    ts = datetime.now(timezone.utc).isoformat()
    good_acks = [
        {
            "code": "duplicate_keyword_cross_category",
            "path": "keywords.leakage",
            "admin_id": "ADMIN",
            "reason": "Temporary overlap approved during rollout",
            "acknowledged_at": ts,
        },
        {
            "code": "contradictory_keyword_with_sensitive",
            "path": "categories.water.subcategories.leakage.keywords",
            "admin_id": "ADMIN",
            "reason": "Reviewed manually; safety filter stays active",
            "acknowledged_at": ts,
        },
    ]
    res_acked = detect_conflicts(doc, acknowledgements=good_acks)
    assert res_acked["summary"]["can_publish"] is True
    dup_item = next(c for c in res_acked["conflicts"] if c["code"] == "duplicate_keyword_cross_category")
    assert dup_item["blocking"] is False
    assert dup_item["acknowledged"] is True
    assert dup_item["acknowledgement"]["admin_id"] == "ADMIN"

    # Critical conflict can NEVER be bypassed by an acknowledgement.
    doc["categories"]["water"]["sla_hours"] = 0
    crit_ack = [{
        "code": "invalid_sla_value",
        "path": "categories.water.sla_hours",
        "admin_id": "ADMIN",
        "reason": "Attempting to bypass critical SLA check",
        "acknowledged_at": ts,
    }]
    res_crit = detect_conflicts(doc, acknowledgements=good_acks + crit_ack)
    assert res_crit["summary"]["can_publish"] is False


def test_escalation_rules_validation():
    doc = baseline_policy_document()
    doc["categories"]["water"]["escalation_tiers"] = [
        {"after_pct": 80, "target_role": "admin", "action": "notify"},
        {"after_pct": 80, "target_role": "officer", "action": "remind"},     # duplicate threshold
        {"after_pct": 50, "target_role": "ghost", "action": "  "},           # non-monotonic, invalid role, empty action
        {"after_pct": 250, "target_role": "admin", "action": "escalate"},    # out of range
    ]
    res = detect_conflicts(doc)
    reasons = {c["details"].get("reason") for c in res["conflicts"] if c["code"] == "conflicting_escalation_rules"}
    assert "duplicate_threshold" in reasons
    assert "not_monotonic" in reasons
    assert "empty_action" in reasons
    assert res["summary"]["can_publish"] is False

    # Valid monotonic tiers produce zero conflicts.
    doc["categories"]["water"]["escalation_tiers"] = [
        {"after_pct": 75, "target_role": "officer", "action": "notify_warning"},
        {"after_pct": 100, "target_role": "admin", "action": "notify_breach"},
    ]
    assert detect_conflicts(doc)["conflicts"] == []


def test_orphan_officer_department_check(temp_db):
    temp_db.add_all([
        User(login_id="OFF_OK", name="Water Off", role="officer", department="Water Supply", password_hash="x$y"),
        User(login_id="OFF_ORPHAN", name="Old Off", role="officer", department="Legacy Parks", password_hash="x$y"),
        User(login_id="OFF_INACT", name="Inactive Off", role="officer", department="Closed Dept", active=False, password_hash="x$y"),
    ])
    temp_db.commit()

    res = detect_conflicts(baseline_policy_document(), db=temp_db)
    orphans = [c for c in res["conflicts"] if c["code"] == "orphan_officer_department"]
    assert len(orphans) == 1
    assert orphans[0]["details"] == {"department": "Legacy Parks", "active_officers": 1}
    assert orphans[0]["severity"] == "warning"
    assert orphans[0]["blocking"] is False
    assert res["summary"]["can_publish"] is True


def test_conflict_payload_has_all_required_fields():
    doc = baseline_policy_document()
    doc["categories"]["water"]["sla_hours"] = -5
    res = detect_conflicts(doc)
    required = {"code", "severity", "path", "details", "reason_key", "suggestion_key", "blocking"}
    assert len(res["conflicts"]) == 1
    assert required.issubset(res["conflicts"][0].keys())
