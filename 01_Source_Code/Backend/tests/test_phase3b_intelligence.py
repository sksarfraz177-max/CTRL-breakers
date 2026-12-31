"""Phase 3B: Intelligent Coordination, Department Loop Detection & Escalation Advisory tests.

Strictly isolated temporary SQLite databases (never touches live hackfusion.db or demo.db).
Covers:
1. Actual A -> B -> A ping-pong department hand-off loop detection (zero auto-reassignment).
2. Repeated reassignment without progress & repeated blocked rejection loop detection.
3. False-positive prevention on normal linear single hand-off workflows.
4. SLA warning threshold (75% at-risk) vs overdue task separation & duplicate alert prevention.
5. Dependency block bottleneck detection & stalled complaint monitoring.
6. Admin decision audit trail recording (advisory-only, never auto-closes/reassigns).
7. RBAC: officer/verifier denied admin intelligence; officer scoped alert only for own task.
8. Sensitive complaint privacy: excluded from aggregate monitoring and zero PII exposure.
"""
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

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Audit, Complaint, DepartmentTask, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import coordination_intelligence  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


@pytest.fixture()
def env(tmp_path):
    eng = create_engine(
        f"sqlite:///{tmp_path}/p3b.db",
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
            u_adm = User(login_id="P3B_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1"))
            u_ver = User(login_id="P3B_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11"))
            u_w = User(login_id="P3B_WAT", name="Water Off", role="officer", department="Water Supply", password_hash=hash_password("OffPass!11"))
            u_r = User(login_id="P3B_RD", name="Road Off", role="officer", department="Public Works", password_hash=hash_password("OffPass!11"))
            u_s = User(login_id="P3B_SAN", name="San Off", role="officer", department="Sanitation", password_hash=hash_password("OffPass!11"))
            db.add_all([u_adm, u_ver, u_w, u_r, u_s])
            db.commit()
            ids = {"water": u_w.id, "roads": u_r.id, "san": u_s.id}
        finally:
            db.close()

        with TestClient(app) as client:
            toks = {}
            for k, lid, pw in (
                ("adm", "P3B_ADM", "AdminPass!1"),
                ("ver", "P3B_VER", "VerPass!11"),
                ("water", "P3B_WAT", "OffPass!11"),
                ("roads", "P3B_RD", "OffPass!11"),
                ("san", "P3B_SAN", "OffPass!11"),
            ):
                r = client.post("/api/auth/login", json={"login_id": lid, "password": pw})
                assert r.status_code == 200, r.text
                toks[k] = {"Authorization": f"Bearer {r.json()['token']}"}
            yield client, toks, ids, TestingSession
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        eng.dispose()


def _submit(client: TestClient, phone: str, title: str, desc: str) -> str:
    s = client.post("/api/otp/send", json={"phone": phone})
    assert s.status_code == 200
    v = client.post("/api/otp/verify", json={"phone": phone, "code": s.json()["dev_code"], "purpose": "submit"})
    assert v.status_code == 200
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={
        "otp_token": v.json()["otp_token"],
        "title": title,
        "description": desc,
        "area": "Kothrud",
        "language": "en",
        "latitude": 18.559,
        "longitude": 73.786,
        "gps_accuracy": 15.0,
        "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    })
    assert r.status_code == 200, r.text
    return r.json()["ref"]


def test_ping_pong_loop_repeated_reassignment_and_audited_decision(env):
    client, toks, ids, Session = env
    adm, water, roads = toks["adm"], toks["water"], toks["roads"]

    cref = _submit(client, "9844444444", "Pipe leak near curb", "Water supply pipe leaking heavily near MG Road.")
    t = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Water Supply",
        "role": "lead",
        "assigned_officer_id": ids["water"],
    }).json()
    tid = t["id"]

    # Normal single hand-off A -> B must NOT trigger a loop (false-positive prevention).
    assert client.patch(f"/api/admin/complaints/{cref}/tasks/{tid}", headers=adm, json={
        "assigned_officer_id": ids["roads"], "reason": "Inspect road base",
    }).status_code == 200
    no_loop = client.get(f"/api/admin/complaints/{cref}/intelligence", headers=adm).json()
    assert no_loop["summary"]["active_loops"] == 0

    # Hand back B -> A (completes A -> B -> A ping-pong loop!) and one more -> >= 3 reassignments too!
    assert client.patch(f"/api/admin/complaints/{cref}/tasks/{tid}", headers=adm, json={
        "assigned_officer_id": ids["water"], "reason": "Water line issue",
    }).status_code == 200
    assert client.patch(f"/api/admin/complaints/{cref}/tasks/{tid}", headers=adm, json={
        "assigned_officer_id": ids["roads"], "reason": "Back to roads",
    }).status_code == 200
    assert client.patch(f"/api/admin/complaints/{cref}/tasks/{tid}", headers=adm, json={
        "assigned_officer_id": ids["water"], "reason": "Still bouncing",
    }).status_code == 200

    intel = client.get("/api/admin/coordination/intelligence", headers=adm).json()
    loop_types = {lp["loop_type"] for lp in intel["loops"]}
    assert "ping_pong_department_handoff" in loop_types
    assert "repeated_reassignment_no_progress" in loop_types
    assert all(lp["auto_action_taken"] is False for lp in intel["loops"])

    # Deduplication check: no duplicate dedup_keys across loops or recommendations.
    l_keys = [lp["dedup_key"] for lp in intel["loops"]]
    r_keys = [r["dedup_key"] for r in intel["recommendations"]]
    assert len(l_keys) == len(set(l_keys))
    assert len(r_keys) == len(set(r_keys))

    # Admin records decision -> audited, task owner unchanged (no auto-reassignment!).
    rec = intel["recommendations"][0]
    dec = client.post("/api/admin/coordination/intelligence/decision", headers=adm, json={
        "dedup_key": rec["dedup_key"],
        "complaint_ref": cref,
        "recommendation_type": rec["type"],
        "decision": "escalate",
        "reason": "Calling joint department meeting",
    })
    assert dec.status_code == 200
    db = Session()
    try:
        assert db.get(DepartmentTask, tid).assigned_officer_id == ids["water"]
        assert db.query(Audit).filter_by(action="coord_intel_decision").count() == 1
    finally:
        db.close()

    # Officer cannot read admin intelligence (403) or another officer's task alert (403).
    assert client.get("/api/admin/coordination/intelligence", headers=water).status_code == 403
    assert client.get(f"/api/officer/tasks/{tid}/alerts", headers=roads).status_code == 403
    own_alert = client.get(f"/api/officer/tasks/{tid}/alerts", headers=water)
    assert own_alert.status_code == 200
    assert "loops" not in own_alert.json()


def test_sla_thresholds_overdue_blocked_bottleneck_and_sensitive_privacy(env):
    client, toks, ids, Session = env
    adm, ver, water = toks["adm"], toks["ver"], toks["water"]

    cref = _submit(client, "9855555555", "Road and drain issue", "Overflowing drain damaged road surface severely.")
    t1 = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Water Supply", "role": "lead", "assigned_officer_id": ids["water"],
    }).json()
    t2 = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Public Works", "role": "supporting", "depends_on_task_ids": [t1["id"]],
    }).json()
    t3 = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Sanitation", "role": "supporting", "assigned_officer_id": ids["san"],
    }).json()

    # Repeatedly mark t3 blocked twice -> repeated_rejection_responsibility loop!
    assert client.patch(f"/api/admin/complaints/{cref}/tasks/{t3['id']}", headers=adm, json={"status": "blocked", "reason": "Access denied"}).status_code == 200
    assert client.patch(f"/api/admin/complaints/{cref}/tasks/{t3['id']}", headers=adm, json={"status": "in_progress"}).status_code == 200
    assert client.patch(f"/api/admin/complaints/{cref}/tasks/{t3['id']}", headers=adm, json={"status": "blocked", "reason": "No clearance"}).status_code == 200

    # Set t1 overdue, t2 at-risk (85% elapsed), and verify SLA separation + bottleneck + dependency loop!
    base_now = now()
    db = Session()
    try:
        dt1 = db.get(DepartmentTask, t1["id"])
        dt1.created_at = base_now - timedelta(hours=30)
        dt1.sla_due = base_now - timedelta(hours=2)
        dt2 = db.get(DepartmentTask, t2["id"])
        dt2.created_at = base_now - timedelta(hours=85)
        dt2.sla_due = base_now + timedelta(hours=15)
        dt3 = db.get(DepartmentTask, t3["id"])
        dt3.created_at = base_now - timedelta(hours=30)
        dt3.sla_due = base_now - timedelta(hours=1)
        db.commit()
    finally:
        db.close()

    # Unreviewed sensitive complaint with overdue task MUST be excluded from aggregate intelligence & PII.
    sref = _submit(client, "9866666666", "Bribe case", "Official asked for bribe to clear complaint.")
    st = client.post(f"/api/admin/complaints/{sref}/tasks", headers=adm, json={
        "department": "Water Supply", "role": "lead", "assigned_officer_id": ids["water"],
    }).json()
    db = Session()
    try:
        srow = db.get(DepartmentTask, st["id"])
        srow.sla_due = base_now - timedelta(hours=5)
        db.commit()
    finally:
        db.close()

    res = client.get("/api/admin/coordination/intelligence", headers=adm)
    assert res.status_code == 200
    body = res.json()
    assert sref not in res.text and "9866666666" not in res.text and "9855555555" not in res.text
    overdue_ids = {x["task_id"] for x in body["overdue_tasks"]}
    at_risk_ids = {x["task_id"] for x in body["at_risk_tasks"]}
    assert t1["id"] in overdue_ids and t3["id"] in overdue_ids
    assert t1["id"] not in at_risk_ids  # never duplicated in at_risk!
    assert t2["id"] in at_risk_ids
    loop_types = {lp["loop_type"] for lp in body["loops"]}
    assert "repeated_rejection_responsibility" in loop_types
    assert "dependency_block_bottleneck" in loop_types

    # Verifier cannot access admin coordination intelligence.
    assert client.get("/api/admin/coordination/intelligence", headers=ver).status_code == 403
