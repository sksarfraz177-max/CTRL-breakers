"""Phase 2E: Integration & Production Readiness E2E + Security + Copy-Migration tests.

Strictly isolated temporary SQLite databases only. Never touches hackfusion.db or demo.db.
Covers:
1. Full 14-step end-to-end policy workflow with deterministic timestamps (no sleeping).
2. Audit trail verification for every policy lifecycle & acknowledgement action.
3. Historical complaint immutability vs new complaint policy snapshots.
4. Security hardening: unauthorized (401), officer/verifier forbidden (403), mass-assignment (422),
   published immutability (409), sensitive visibility, zero citizen PII in policy diff/impact/conflicts.
5. Multilingual policy diff explanation keys + params alongside backward-compatible English explanation.
"""
import atexit
import copy
import os
import shutil
import sys
import tempfile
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
from models import Audit, Complaint, PolicyVersion, User  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import policy_conflicts, policy_service  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


@pytest.fixture()
def env(tmp_path):
    eng = create_engine(
        f"sqlite:///{tmp_path}/p2e.db",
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
                User(login_id="P2E_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1")),
                User(login_id="P2E_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11")),
                User(login_id="P2E_OFF", name="Officer", role="officer", department="Water Supply",
                     password_hash=hash_password("OffPass!11")),
            ])
            db.commit()
        finally:
            db.close()

        with TestClient(app) as client:
            toks = {}
            for k, lid, pw in (
                ("adm", "P2E_ADM", "AdminPass!1"),
                ("ver", "P2E_VER", "VerPass!11"),
                ("off", "P2E_OFF", "OffPass!11"),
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


def _submit_complaint(client: TestClient, phone: str, title: str, description: str, area: str = "Sector 1"):
    s = client.post("/api/otp/send", json={"phone": phone})
    assert s.status_code == 200, s.text
    v = client.post("/api/otp/verify", json={"phone": phone, "code": s.json()["dev_code"], "purpose": "submit"})
    assert v.status_code == 200, v.text
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={
        "otp_token": v.json()["otp_token"],
        "title": title,
        "description": description,
        "area": area,
        "language": "en",
        "latitude": 18.559,
        "longitude": 73.786,
        "gps_accuracy": 15.0,
        "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_full_14_step_policy_workflow_and_audit_trail(env, monkeypatch):
    client, toks, Session = env
    adm = toks["adm"]

    # Controllable deterministic clock (UTC naive matching models.now() convention).
    clock = {"now": datetime(2026, 12, 30, 10, 0, 0)}

    def fake_now():
        return clock["now"]

    monkeypatch.setattr(policy_service, "now", fake_now)

    # Historical complaint filed under baseline fallback BEFORE any versioned policy exists.
    hist_res = _submit_complaint(
        client,
        "9800000001",
        "Historical water pipe leak",
        "Large drinking water pipe leaking near Gate 1 in Shivaji Nagar.",
        area="Shivaji Nagar",
    )
    assert hist_res["department"] == "Water Supply"

    # Step 1: Create draft.
    c = client.post("/api/admin/policies", headers=adm, json={"name": "E2E Policy v1", "description": "Initial draft"})
    assert c.status_code == 200, c.text
    pid1 = c.json()["id"]

    # Step 2: Edit categories and SLA (lower water SLA 48 -> 24, rename dept, add parks).
    doc1 = copy.deepcopy(c.json()["policy_document"])
    doc1["categories"]["water"]["sla_hours"] = 24
    doc1["categories"]["water"]["department"] = "Metro Water Works"
    doc1["categories"]["parks"] = {
        "department": "Parks & Gardens",
        "sla_hours": 84,
        "enabled": True,
        "generic_keywords": ["park", "garden"],
        "subcategories": {"benches": {"keywords": ["broken bench"], "enabled": True}},
        "escalation_tiers": [],
    }
    u = client.put(f"/api/admin/policies/{pid1}", headers=adm, json={"policy_document": doc1})
    assert u.status_code == 200, u.text

    # Step 3: Check conflicts (0 blocking).
    conf = client.get(f"/api/admin/policies/{pid1}/conflicts", headers=adm)
    assert conf.status_code == 200, conf.text
    assert conf.json()["summary"]["can_publish"] is True

    # Step 4: View policy differences + verify multilingual explanation keys & zero PII.
    diff = client.get(f"/api/admin/policies/{pid1}/diff", headers=adm)
    assert diff.status_code == 200, diff.text
    assert "9800000001" not in diff.text
    changes = diff.json()["diff"]["changes"]
    sla_change = next(ch for ch in changes if ch["path"] == "categories.water.sla_hours")
    assert sla_change["explanation_key"] == "policy.diff.explain.sla_changed_delta"
    assert sla_change["explanation_params"] == {"category": "water", "previous": 48, "new": 24, "delta": "-24"}
    assert "24h" in sla_change["explanation"]
    assert diff.json()["impact"]["totals"]["pending_complaints"] == 1

    # Step 5: Submit for review.
    sr = client.post(f"/api/admin/policies/{pid1}/submit-review", headers=adm)
    assert sr.status_code == 200 and sr.json()["status"] == "in_review"

    # Step 6: Return for correction, tweak SLA to 20h, resubmit.
    ret = client.post(f"/api/admin/policies/{pid1}/return", headers=adm, json={"reason": "Tighten water SLA to 20h"})
    assert ret.status_code == 200 and ret.json()["status"] == "draft"
    doc1["categories"]["water"]["sla_hours"] = 20
    assert client.put(f"/api/admin/policies/{pid1}", headers=adm, json={"policy_document": doc1}).status_code == 200
    assert client.post(f"/api/admin/policies/{pid1}/submit-review", headers=adm).status_code == 200

    # Step 7: Publish v1 immediately (at 2026-12-30T10:00Z).
    pub1 = client.post(f"/api/admin/policies/{pid1}/publish", headers=adm, json={"acknowledgements": []})
    assert pub1.status_code == 200, pub1.text
    assert pub1.json()["policy"]["status"] == "published"

    # Step 8: Schedule future policy v2 (effective 2026-12-31T10:00Z, water SLA = 12h).
    doc2 = copy.deepcopy(doc1)
    doc2["categories"]["water"]["sla_hours"] = 12
    c2 = client.post("/api/admin/policies", headers=adm, json={"name": "E2E Future v2", "policy_document": doc2})
    assert c2.status_code == 200
    pid2 = c2.json()["id"]
    assert client.post(f"/api/admin/policies/{pid2}/submit-review", headers=adm).status_code == 200
    future_iso = datetime(2026, 12, 31, 10, 0, 0, tzinfo=timezone.utc).isoformat()
    pub2 = client.post(f"/api/admin/policies/{pid2}/publish", headers=adm, json={"effective_from": future_iso})
    assert pub2.status_code == 200, pub2.text
    assert pub1.json()["policy"]["id"] not in pub2.json()["superseded_ids"]

    # Step 9: Verify future policy does NOT activate early (clock still 2026-12-30T10:00Z).
    active_before = client.get("/api/admin/policies/active", headers=adm).json()
    assert active_before["version_number"] == 1
    assert active_before["policy_doc"]["categories"]["water"]["sla_hours"] == 20

    # Step 10: Advance deterministic clock past effective date -> v2 activates automatically!
    clock["now"] = datetime(2026, 12, 31, 12, 0, 0)
    active_after = client.get("/api/admin/policies/active", headers=adm).json()
    assert active_after["version_number"] == 2
    assert active_after["policy_doc"]["categories"]["water"]["sla_hours"] == 12

    # Step 13: Submit a new complaint under active v2 and verify its immutable snapshot.
    new_res = _submit_complaint(
        client,
        "9800000002",
        "New water leak under v2",
        "Water pipe burst and leaking continuously near Metro Station.",
        area="Kothrud",
    )
    assert new_res["department"] == "Metro Water Works"

    # Step 11: Roll back to v1 -> creates NEW immutable v3 (does not erase v1 or v2).
    clock["now"] = datetime(2026, 12, 31, 14, 0, 0)
    rb = client.post(
        f"/api/admin/policies/{pid1}/rollback",
        headers=adm,
        json={"reason": "Revert water SLA to 20h for staffing capacity"},
    )
    assert rb.status_code == 200, rb.text
    assert rb.json()["policy"]["version_number"] == 3
    assert rb.json()["policy"]["rollback_reason"] == "Revert water SLA to 20h for staffing capacity"
    assert client.get("/api/admin/policies/active", headers=adm).json()["version_number"] == 3

    # Step 12 & 14: Verify audit trail for every lifecycle action + historical complaint unchanged.
    db = Session()
    try:
        actions = [r.action for r in db.query(Audit).all()]
        for expected in (
            "policy_draft_created",
            "policy_draft_updated",
            "policy_submitted_review",
            "policy_returned_draft",
            "policy_published",
            "policy_rolled_back",
        ):
            assert expected in actions, f"Missing audit action: {expected}"

        assert db.query(PolicyVersion).count() == 3
        c_hist = db.query(Complaint).filter_by(phone="9800000001").first()
        c_new = db.query(Complaint).filter_by(phone="9800000002").first()
        assert c_hist is not None and c_hist.department == "Water Supply"
        assert c_hist.policy_version_id is None
        assert c_hist.policy_snapshot["source"] == "baseline_fallback"
        assert c_new is not None and c_new.policy_version_id == pid2
        assert c_new.policy_snapshot["version_number"] == 2
        assert c_new.policy_snapshot["sla_hours"] == 12
        assert c_new.policy_snapshot["department"] == "Metro Water Works"
    finally:
        db.close()


def test_security_rbac_mass_assignment_immutability_and_sensitive_pii(env):
    client, toks, Session = env
    adm, ver, off = toks["adm"], toks["ver"], toks["off"]

    # Unauthenticated -> 401; Verifier & Officer -> 403 across policy management routes.
    assert client.get("/api/admin/policies").status_code == 401
    for tok in (ver, off):
        assert client.get("/api/admin/policies", headers=tok).status_code == 403
        assert client.post("/api/admin/policies", headers=tok, json={"name": "Hack"}).status_code == 403

    # Mass assignment rejected (extra="forbid" -> 422).
    ma = client.post("/api/admin/policies", headers=adm, json={"name": "Sneaky", "status": "published"})
    assert ma.status_code == 422, ma.text

    # Published immutability enforced (409).
    doc = policy_conflicts.baseline_policy_document()
    p = client.post("/api/admin/policies", headers=adm, json={"name": "Immutable v1", "policy_document": doc}).json()
    client.post(f"/api/admin/policies/{p['id']}/submit-review", headers=adm)
    assert client.post(f"/api/admin/policies/{p['id']}/publish", headers=adm, json={}).status_code == 200
    assert client.put(f"/api/admin/policies/{p['id']}", headers=adm, json={"name": "Tampered"}).status_code == 409
    assert client.post(f"/api/admin/policies/{p['id']}/archive", headers=adm, json={}).status_code == 409

    # Sensitive complaint hidden from officer detail/queue AND excluded from policy diff impact counts.
    sens = _submit_complaint(
        client,
        "9800000099",
        "Bribe demanded for water connection",
        "An official demanded a bribe for releasing our drinking water supply connection.",
        area="Secret Lane",
    )
    db_chk = Session()
    try:
        sens_row = db_chk.query(Complaint).filter_by(phone="9800000099").first()
        assert sens_row is not None and sens_row.sensitive is True
    finally:
        db_chk.close()
    assert client.get(f"/api/staff/complaints/{sens['ref']}", headers=off).status_code == 404

    doc_mod = copy.deepcopy(doc)
    doc_mod["categories"]["water"]["sla_hours"] = 30
    d2 = client.post("/api/admin/policies", headers=adm, json={"name": "Impact Check", "policy_document": doc_mod}).json()
    diff_res = client.get(f"/api/admin/policies/{d2['id']}/diff", headers=adm)
    assert diff_res.status_code == 200
    assert diff_res.json()["impact"]["totals"]["total_complaints"] == 0
    assert "9800000099" not in diff_res.text and "Secret Lane" not in diff_res.text

    # Structured 409 blocking payload on critical conflict (cannot be bypassed by acknowledgement).
    bad_doc = copy.deepcopy(doc)
    bad_doc["categories"]["water"]["sla_hours"] = 0
    bad = client.post("/api/admin/policies", headers=adm, json={"name": "Bad SLA", "policy_document": bad_doc}).json()
    client.post(f"/api/admin/policies/{bad['id']}/submit-review", headers=adm)
    pub_bad = client.post(
        f"/api/admin/policies/{bad['id']}/publish",
        headers=adm,
        json={"acknowledgements": [{"code": "invalid_sla_value", "path": "categories.water.sla_hours", "reason": "Try bypass"}]},
    )
    assert pub_bad.status_code == 409
    detail = pub_bad.json()["detail"]
    assert isinstance(detail, dict) and detail["error"] == "policy_conflicts_blocking"
    assert detail["summary"]["by_severity"]["critical"] >= 1
