"""Phase 2C integration tests: Backend Policy Management lifecycle, scheduling, RBAC,
conflict gating/acknowledgement, concurrent publishing, rollback, snapshots, and SLA trace.

Uses strictly isolated temporary SQLite databases (never touches hackfusion.db or demo.db).
"""
import atexit
import copy
import os
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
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
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Audit, Complaint, PolicyVersion, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import policy_conflicts, policy_service  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


@pytest.fixture()
def env(tmp_path):
    eng = create_engine(
        f"sqlite:///{tmp_path}/p2c.db",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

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
        database.Base.metadata.create_all(bind=eng)
        app.dependency_overrides[database.get_db] = override_get_db
        db = TestingSession()
        try:
            db.add_all([
                User(login_id="P2C_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1")),
                User(login_id="P2C_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11")),
                User(login_id="P2C_OFF", name="Officer", role="officer", department="Water Supply",
                     password_hash=hash_password("OffPass!11")),
            ])
            db.commit()
        finally:
            db.close()

        with TestClient(app) as client:
            toks = {}
            for k, lid, pw in (
                ("adm", "P2C_ADM", "AdminPass!1"),
                ("ver", "P2C_VER", "VerPass!11"),
                ("off", "P2C_OFF", "OffPass!11"),
            ):
                r = client.post("/api/auth/login", json={"login_id": lid, "password": pw})
                assert r.status_code == 200, r.text
                toks[k] = {"Authorization": f"Bearer {r.json()['token']}"}
            yield client, toks, TestingSession
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        eng.dispose()


def _submit_complaint(client: TestClient, phone: str, body: dict) -> dict:
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    tok = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"}).json()["otp_token"]
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={"latitude": 18.559, "longitude": 73.786, "gps_accuracy": 15.0, "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(), **body, "otp_token": tok})
    assert r.status_code == 200, r.text
    return r.json()


def test_rbac_and_mass_assignment_protection(env):
    client, toks, _ = env
    # Anonymous -> 401; officer & verifier -> 403 on all policy endpoints.
    for method, path, payload in (
        ("GET", "/api/admin/policies", None),
        ("GET", "/api/admin/policies/active", None),
        ("GET", "/api/admin/policies/1", None),
        ("POST", "/api/admin/policies", {"name": "Unauthorized"}),
        ("PUT", "/api/admin/policies/1", {"name": "Tamper"}),
        ("POST", "/api/admin/policies/1/submit-review", None),
        ("POST", "/api/admin/policies/1/return", {"reason": "fix issues"}),
        ("GET", "/api/admin/policies/1/conflicts", None),
        ("GET", "/api/admin/policies/1/diff", None),
        ("POST", "/api/admin/policies/1/publish", {}),
        ("POST", "/api/admin/policies/1/rollback", {"reason": "rollback test"}),
        ("POST", "/api/admin/policies/1/archive", {}),
    ):
        r_anon = client.request(method, path, json=payload)
        assert r_anon.status_code == 401, (method, path, r_anon.status_code)
        for role_key in ("off", "ver"):
            r_forb = client.request(method, path, json=payload, headers=toks[role_key])
            assert r_forb.status_code == 403, (role_key, method, path, r_forb.status_code)

    # Mass assignment of server-controlled fields rejected with 422.
    r_ma = client.post(
        "/api/admin/policies",
        json={"name": "Bad", "status": "published", "version_number": 99},
        headers=toks["adm"],
    )
    assert r_ma.status_code == 422


def test_full_lifecycle_immutability_invalid_transitions_and_audit(env):
    client, toks, TestingSession = env
    adm = toks["adm"]

    # Create draft v1
    d1 = client.post("/api/admin/policies", json={"name": "Policy v1", "description": "Initial"}, headers=adm)
    assert d1.status_code == 200, d1.text
    p1_id = d1.json()["id"]
    assert d1.json()["status"] == "draft" and d1.json()["version_number"] == 1

    # Invalid transitions from draft: cannot publish, return, or rollback.
    assert client.post(f"/api/admin/policies/{p1_id}/publish", json={}, headers=adm).status_code == 409
    assert client.post(f"/api/admin/policies/{p1_id}/return", json={"reason": "bad state"}, headers=adm).status_code == 409
    assert client.post(f"/api/admin/policies/{p1_id}/rollback", json={"reason": "bad state"}, headers=adm).status_code == 409

    # Update draft
    doc1 = copy.deepcopy(d1.json()["policy_document"])
    doc1["categories"]["water"]["sla_hours"] = 36
    u1 = client.put(f"/api/admin/policies/{p1_id}", json={"name": "Policy v1 rev", "policy_document": doc1}, headers=adm)
    assert u1.status_code == 200 and u1.json()["name"] == "Policy v1 rev"

    # Submit for review -> return -> re-submit -> publish.
    assert client.post(f"/api/admin/policies/{p1_id}/submit-review", headers=adm).json()["status"] == "in_review"
    # Cannot edit or archive while in_review.
    assert client.put(f"/api/admin/policies/{p1_id}", json={"name": "Edit in review"}, headers=adm).status_code == 409
    assert client.post(f"/api/admin/policies/{p1_id}/archive", json={}, headers=adm).status_code == 409

    ret = client.post(f"/api/admin/policies/{p1_id}/return", json={"reason": "Adjust water SLA"}, headers=adm)
    assert ret.status_code == 200 and ret.json()["status"] == "draft"
    assert client.post(f"/api/admin/policies/{p1_id}/submit-review", headers=adm).status_code == 200

    pub1 = client.post(f"/api/admin/policies/{p1_id}/publish", json={}, headers=adm)
    assert pub1.status_code == 200, pub1.text
    assert pub1.json()["policy"]["status"] == "published"

    # Published policy is immutable.
    assert client.put(f"/api/admin/policies/{p1_id}", json={"name": "Tamper"}, headers=adm).status_code == 409
    assert client.post(f"/api/admin/policies/{p1_id}/archive", json={}, headers=adm).status_code == 409

    # Draft -> archive workflow.
    d_arch = client.post("/api/admin/policies", json={"name": "Discarded draft"}, headers=adm).json()
    arch = client.post(f"/api/admin/policies/{d_arch['id']}/archive", json={"reason": "Not needed"}, headers=adm)
    assert arch.status_code == 200 and arch.json()["status"] == "archived"

    # Verify audit trail recorded every action.
    db = TestingSession()
    try:
        actions = {a.action for a in db.query(Audit).all()}
        assert {
            "policy_draft_created",
            "policy_draft_updated",
            "policy_submitted_review",
            "policy_returned_draft",
            "policy_published",
            "policy_archived",
        }.issubset(actions)
    finally:
        db.close()


def test_conflict_blocking_high_acknowledgement_and_critical_rejection(env):
    client, toks, TestingSession = env
    adm = toks["adm"]

    # High conflict (cross-category duplicate keyword) blocks publish without acknowledgement.
    doc_high = policy_conflicts.baseline_policy_document()
    doc_high["categories"]["roads"]["subcategories"]["pothole"]["keywords"].append("leakage")
    p_high = client.post("/api/admin/policies", json={"name": "High conflict", "policy_document": doc_high}, headers=adm).json()
    client.post(f"/api/admin/policies/{p_high['id']}/submit-review", headers=adm)

    c_view = client.get(f"/api/admin/policies/{p_high['id']}/conflicts", headers=adm).json()
    assert c_view["summary"]["can_publish"] is False

    blocked = client.post(f"/api/admin/policies/{p_high['id']}/publish", json={}, headers=adm)
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["error"] == "policy_conflicts_blocking"

    # Publish succeeds with explicit high-conflict acknowledgement (server stamps admin_id & timestamp).
    ok_pub = client.post(
        f"/api/admin/policies/{p_high['id']}/publish",
        json={
            "acknowledgements": [{
                "code": "duplicate_keyword_cross_category",
                "path": "keywords.leakage",
                "reason": "Approved temporary keyword overlap during review",
            }]
        },
        headers=adm,
    )
    assert ok_pub.status_code == 200, ok_pub.text
    assert ok_pub.json()["policy"]["status"] == "published"

    db = TestingSession()
    try:
        ack_audit = db.query(Audit).filter_by(action="policy_conflict_acknowledged").first()
        assert ack_audit is not None
        assert ack_audit.detail["admin_id"] == "P2C_ADM"
        assert ack_audit.detail["conflict_code"] == "duplicate_keyword_cross_category"
        assert ack_audit.detail["conflict_path"] == "keywords.leakage"
        assert ack_audit.detail["acknowledged_at"]
    finally:
        db.close()

    # Critical conflict (invalid SLA) can NEVER be bypassed even with an acknowledgement.
    doc_crit = policy_conflicts.baseline_policy_document()
    doc_crit["categories"]["water"]["sla_hours"] = 0
    p_crit = client.post("/api/admin/policies", json={"name": "Critical SLA", "policy_document": doc_crit}, headers=adm).json()
    client.post(f"/api/admin/policies/{p_crit['id']}/submit-review", headers=adm)
    crit_pub = client.post(
        f"/api/admin/policies/{p_crit['id']}/publish",
        json={
            "acknowledgements": [{
                "code": "invalid_sla_value",
                "path": "categories.water.sla_hours",
                "reason": "Attempting to bypass critical validation",
            }]
        },
        headers=adm,
    )
    assert crit_pub.status_code == 409
    assert crit_pub.json()["detail"]["error"] == "policy_conflicts_blocking"


def test_future_scheduling_timezone_aware_and_deterministic_overlap(env):
    client, toks, TestingSession = env
    adm = toks["adm"]

    # Publish v1 immediately (water SLA = 30h).
    doc1 = policy_conflicts.baseline_policy_document()
    doc1["categories"]["water"]["sla_hours"] = 30
    p1 = client.post("/api/admin/policies", json={"name": "Active v1", "policy_document": doc1}, headers=adm).json()
    client.post(f"/api/admin/policies/{p1['id']}/submit-review", headers=adm)
    assert client.post(f"/api/admin/policies/{p1['id']}/publish", json={}, headers=adm).status_code == 200

    # Schedule v2 for +2 days using a non-UTC timezone (+05:30).
    ist = timezone(timedelta(hours=5, minutes=30))
    future_ist = (datetime.now(ist) + timedelta(days=2)).isoformat()
    doc2 = copy.deepcopy(doc1)
    doc2["categories"]["water"]["sla_hours"] = 12
    p2 = client.post("/api/admin/policies", json={"name": "Scheduled v2", "policy_document": doc2}, headers=adm).json()
    client.post(f"/api/admin/policies/{p2['id']}/submit-review", headers=adm)
    pub2 = client.post(f"/api/admin/policies/{p2['id']}/publish", json={"effective_from": future_ist}, headers=adm)
    assert pub2.status_code == 200, pub2.text
    assert pub2.json()["superseded_ids"] == []  # MUST NOT supersede current active policy!

    # Currently active MUST still be v1 (30h), NOT future v2!
    active_now = client.get("/api/admin/policies/active", headers=adm).json()
    assert active_now["version_number"] == 1
    assert active_now["policy_doc"]["categories"]["water"]["sla_hours"] == 30

    db = TestingSession()
    try:
        assert db.get(PolicyVersion, p1["id"]).status == "published"
        assert db.get(PolicyVersion, p2["id"]).status == "published"
        # Once time passes v2's effective_from, v2 becomes active deterministically.
        later = datetime.now(timezone.utc) + timedelta(days=3)
        assert policy_service.get_active_policy(db, at=later).version_number == 2
        # Overlapping same effective_from resolves deterministically to higher version_number.
        eff_same = policy_service.to_utc_naive(datetime.fromisoformat(future_ist))
        p3 = PolicyVersion(
            version_number=3,
            name="Overlap v3",
            policy_document=doc1,
            status="published",
            effective_from=eff_same,
            published_at=now(),
            created_by="P2C_ADM",
        )
        db.add(p3)
        db.commit()
        assert policy_service.get_active_policy(db, at=later).version_number == 3
    finally:
        db.close()


def test_concurrent_publish_prevents_duplicate_active_versions(env):
    client, toks, TestingSession = env
    adm = toks["adm"]

    p1 = client.post("/api/admin/policies", json={"name": "Race A"}, headers=adm).json()
    p2 = client.post("/api/admin/policies", json={"name": "Race B"}, headers=adm).json()
    client.post(f"/api/admin/policies/{p1['id']}/submit-review", headers=adm)
    client.post(f"/api/admin/policies/{p2['id']}/submit-review", headers=adm)

    # 1. Two concurrent publishes on the SAME policy ID -> strictly 1 succeeds, 1 gets 409.
    def _pub(pid):
        return client.post(f"/api/admin/policies/{pid}/publish", json={}, headers=adm).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        same_codes = list(pool.map(_pub, [p1["id"], p1["id"]]))
    assert sorted(same_codes) == [200, 409], same_codes

    # 2. Publish second immediate policy -> only 1 immediate published version remains active.
    p3 = client.post("/api/admin/policies", json={"name": "Race C"}, headers=adm).json()
    client.post(f"/api/admin/policies/{p3['id']}/submit-review", headers=adm)
    with ThreadPoolExecutor(max_workers=2) as pool:
        diff_codes = list(pool.map(_pub, [p2["id"], p3["id"]]))
    assert diff_codes == [200, 200], diff_codes

    db = TestingSession()
    try:
        active_rows = db.query(PolicyVersion).filter_by(status="published").all()
        assert len(active_rows) == 1
        assert active_rows[0].version_number in (2, 3)
    finally:
        db.close()


def test_rollback_creates_new_version_and_preserves_history(env):
    client, toks, TestingSession = env
    adm = toks["adm"]

    doc1 = policy_conflicts.baseline_policy_document()
    doc1["categories"]["water"]["sla_hours"] = 40
    p1 = client.post("/api/admin/policies", json={"name": "Original v1", "policy_document": doc1}, headers=adm).json()
    client.post(f"/api/admin/policies/{p1['id']}/submit-review", headers=adm)
    assert client.post(f"/api/admin/policies/{p1['id']}/publish", json={}, headers=adm).status_code == 200

    doc2 = copy.deepcopy(doc1)
    doc2["categories"]["water"]["sla_hours"] = 10
    p2 = client.post("/api/admin/policies", json={"name": "Tight v2", "policy_document": doc2}, headers=adm).json()
    client.post(f"/api/admin/policies/{p2['id']}/submit-review", headers=adm)
    assert client.post(f"/api/admin/policies/{p2['id']}/publish", json={}, headers=adm).status_code == 200

    rb = client.post(f"/api/admin/policies/{p1['id']}/rollback", json={"reason": "10h SLA caused false breaches"}, headers=adm)
    assert rb.status_code == 200, rb.text
    new_pol = rb.json()["policy"]
    assert new_pol["version_number"] == 3
    assert new_pol["id"] not in (p1["id"], p2["id"])
    assert new_pol["rollback_reason"] == "10h SLA caused false breaches"
    assert new_pol["policy_document"]["categories"]["water"]["sla_hours"] == 40

    db = TestingSession()
    try:
        assert db.get(PolicyVersion, p1["id"]).status == "superseded"
        assert db.get(PolicyVersion, p2["id"]).status == "superseded"
        assert db.get(PolicyVersion, new_pol["id"]).status == "published"
    finally:
        db.close()


def test_complaint_snapshots_legacy_sla_fallback_and_routing_trace(env):
    client, toks, TestingSession = env
    adm = toks["adm"]

    # 1. No versioned policy published yet -> legacy SLA endpoint works (Option A fallback-only).
    assert client.put("/api/admin/categories/sla", json={"overrides": {"water": 32}}, headers=adm).status_code == 200
    c_legacy = _submit_complaint(client, "9876543210", {
        "title": "Legacy SLA leak",
        "description": "Main water pipe leaking near Gate 2 on MG Road.",
        "area": "Shivaji Nagar",
    })
    assert c_legacy["department"] == "Water Supply"

    # 2. Publish versioned policy v1 (water SLA=18h, dept="Urban Water Board", custom category "parks").
    doc = policy_conflicts.baseline_policy_document()
    doc["categories"]["water"]["sla_hours"] = 18
    doc["categories"]["water"]["department"] = "Urban Water Board"
    doc["categories"]["parks"] = {
        "department": "Parks Department",
        "sla_hours": 96,
        "enabled": True,
        "generic_keywords": ["garden"],
        "subcategories": {"bench": {"keywords": ["broken bench"], "enabled": True}},
        "escalation_tiers": [],
    }
    p1 = client.post("/api/admin/policies", json={"name": "Policy v1", "policy_document": doc}, headers=adm).json()
    client.post(f"/api/admin/policies/{p1['id']}/submit-review", headers=adm)
    assert client.post(f"/api/admin/policies/{p1['id']}/publish", json={}, headers=adm).status_code == 200

    # Phase 2D: Once an active versioned policy is published, legacy SLA updates are rejected with 409
    # and do NOT create or modify PolicyVersion rows.
    rej = client.put("/api/admin/categories/sla", json={"overrides": {"water": 77}}, headers=adm)
    assert rej.status_code == 409 and rej.json()["detail"] == "policy_managed_sla"

    # New complaint uses active PolicyVersion v1 (18h, Urban Water Board), unaffected by rejected legacy SLA update.
    c_v1 = _submit_complaint(client, "9876543211", {
        "title": "Versioned water leak",
        "description": "Drinking water pipe leaking near Park Gate.",
        "area": "Kothrud",
    })
    assert c_v1["department"] == "Urban Water Board"

    # New complaint with custom category from active PolicyVersion works cleanly.
    c_parks = _submit_complaint(client, "9876543212", {
        "title": "Broken park bench",
        "description": "Wooden bench broken in community garden.",
        "category": "parks",
        "subcategory": "bench",
        "area": "Baner",
    })
    assert c_parks["category"] == "parks" and c_parks["department"] == "Parks Department"

    # Verify diff endpoint returns structured changes & zero citizen PII.
    diff_res = client.get(f"/api/admin/policies/{p1['id']}/diff", headers=adm)
    assert diff_res.status_code == 200
    assert "9876543210" not in diff_res.text and "9876543211" not in diff_res.text

    db = TestingSession()
    try:
        # Legacy complaint retains NULL policy_version_id, baseline fallback snapshot, 32h SLA & routing trace!
        row_leg = db.get(Complaint, 1)
        assert row_leg.policy_version_id is None
        assert row_leg.policy_snapshot["source"] == "baseline_fallback"
        assert row_leg.policy_snapshot["sla_hours"] == 32
        assert row_leg.department == "Water Supply"
        assert round((row_leg.sla_due - row_leg.created_at).total_seconds() / 3600) == 32
        leg_routing = next(s["out"] for s in row_leg.ai_trace if s["agent"] == "routing")
        assert leg_routing["sla_hours"] == 32

        # Versioned complaint retains v1 snapshot, 18h SLA, Urban Water Board & exact routing trace!
        row_v1 = db.get(Complaint, 2)
        assert row_v1.policy_version_id == p1["id"]
        assert row_v1.policy_snapshot["source"] == "versioned"
        assert row_v1.policy_snapshot["version_number"] == 1
        assert row_v1.policy_snapshot["sla_hours"] == 18
        assert row_v1.department == "Urban Water Board"
        assert round((row_v1.sla_due - row_v1.created_at).total_seconds() / 3600) == 18
        v1_routing = next(s["out"] for s in row_v1.ai_trace if s["agent"] == "routing")
        assert v1_routing["sla_hours"] == 18

        # Legacy SLA override call created zero extra PolicyVersion rows.
        assert db.query(PolicyVersion).count() == 1
    finally:
        db.close()
