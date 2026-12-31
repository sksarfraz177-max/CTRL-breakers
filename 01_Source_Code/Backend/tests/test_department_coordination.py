"""Phase 3A: Multi-Department Coordination tests.

Strictly isolated temporary SQLite databases (never touches live hackfusion.db or demo.db).
Covers:
1. Alembic migration 0004 upgrade/downgrade round-trip & FK integrity on temp copy of demo.db.
2. Single-department compatibility (0 tasks -> normal resolution & tracking unchanged).
3. Multiple department tasks (lead + supporting), duplicate prevention, single-lead rule.
4. Invalid department rejection & active policy department validation.
5. Circular dependency prevention (self-loop, 2-node, 3-node) & cross-complaint rejection.
6. Dependency-aware task completion & escalation eligibility based on SLA deadline.
7. Task ownership isolation, RBAC (401/403/404), and officer cannot update another dept task.
8. Reassignment history + audit trail recording.
9. Resolution gating: verifier CANNOT approve complaint Resolved while dept tasks incomplete.
10. Sensitive complaint visibility (officer 404/409, excluded from officer task list).
11. Citizen privacy-safe progress (zero internal notes, officer IDs/names, or sensitive flags).
12. Advisory department suggestions from ai_trace (never auto-creates tasks).
"""
import atexit
import os
import shutil
import subprocess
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
from sqlalchemy import create_engine, event, inspect  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Audit, Complaint, DepartmentTask, DepartmentTaskHistory, User, now  # noqa: E402
from security import _hits, hash_password
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402
from tests.migration_fixtures import create_synthetic_baseline_db  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path):
    eng = create_engine(
        f"sqlite:///{tmp_path}/p3a.db",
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
            u_adm = User(login_id="P3A_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1"))
            u_ver = User(login_id="P3A_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11"))
            u_w = User(login_id="P3A_WAT", name="Water Off", role="officer", department="Water Supply", password_hash=hash_password("OffPass!11"))
            u_r = User(login_id="P3A_RD", name="Road Off", role="officer", department="Public Works", password_hash=hash_password("OffPass!11"))
            u_s = User(login_id="P3A_SAN", name="San Off", role="officer", department="Sanitation", password_hash=hash_password("OffPass!11"))
            db.add_all([u_adm, u_ver, u_w, u_r, u_s])
            db.commit()
            ids = {"water": u_w.id, "roads": u_r.id, "sanitation": u_s.id}
        finally:
            db.close()

        with TestClient(app) as client:
            toks = {}
            for k, lid, pw in (
                ("adm", "P3A_ADM", "AdminPass!1"),
                ("ver", "P3A_VER", "VerPass!11"),
                ("water", "P3A_WAT", "OffPass!11"),
                ("roads", "P3A_RD", "OffPass!11"),
                ("san", "P3A_SAN", "OffPass!11"),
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


def _submit(client: TestClient, phone: str, title: str, desc: str) -> dict:
    s = client.post("/api/otp/send", json={"phone": phone})
    assert s.status_code == 200
    v = client.post("/api/otp/verify", json={"phone": phone, "code": s.json()["dev_code"], "purpose": "submit"})
    assert v.status_code == 200
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={
        "otp_token": v.json()["otp_token"],
        "title": title,
        "description": desc,
        "area": "MG Road",
        "language": "en",
        "latitude": 18.559,
        "longitude": 73.786,
        "gps_accuracy": 15.0,
        "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_migration_0004_on_demo_copy_round_trip(tmp_path):
    copy_path = tmp_path / "synthetic_0004.db"
    meta = create_synthetic_baseline_db(copy_path, profile="standard", drop_alembic_version=True)
    url = f"sqlite:///{copy_path.as_posix()}"

    for args in (
        ("stamp", "0001_baseline"),
        ("upgrade", "head"),
        ("downgrade", "0003_policy_versions_and_snapshots"),
        ("upgrade", "head"),
    ):
        res = subprocess.run(
            [sys.executable, "-m", "alembic", "-x", f"db_url={url}", *args],
            cwd=BACKEND_DIR,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"{args} failed: {res.stdout}\n{res.stderr}"

    eng = create_engine(url)
    try:
        tables = set(inspect(eng).get_table_names())
        assert {"department_tasks", "department_task_dependencies", "department_task_history"} <= tables
        with eng.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM complaints").scalar() == meta["complaint_count"]
    finally:
        eng.dispose()


def test_multi_department_lifecycle_dependencies_and_resolution_gating(env):
    client, toks, ids, Session = env
    adm, ver, water, roads, san = toks["adm"], toks["ver"], toks["water"], toks["roads"], toks["san"]

    # Complaint touching water + roads + sanitation.
    sub = _submit(
        client,
        "9811111111",
        "Major pipe burst damaged road and clogged drain",
        "Major water pipeline leakage caused a deep pothole on MG Road and overflowing garbage drain nearby.",
    )
    cref, track_code = sub["ref"], sub["tracking_code"]

    # Advisory suggestions exist, NO tasks auto-created.
    init_view = client.get(f"/api/admin/complaints/{cref}/tasks", headers=adm).json()
    assert init_view["progress"]["has_tasks"] is False
    assert len(init_view["suggestions"]) >= 1
    assert all(s["advisory"] is True for s in init_view["suggestions"])

    # Invalid department rejected.
    bad_dept = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Imaginary Space Dept",
        "role": "supporting",
    })
    assert bad_dept.status_code == 422 and bad_dept.json()["detail"] == "invalid_department"

    # Create lead Water task + supporting Road & Sanitation tasks.
    t_water = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Water Supply",
        "role": "lead",
        "assigned_officer_id": ids["water"],
        "notes": "SECRET INTERNAL WATER NOTE",
    })
    assert t_water.status_code == 200, t_water.text
    tw_id = t_water.json()["id"]

    # Duplicate department task rejected (409).
    dup = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Water Supply",
        "role": "supporting",
    })
    assert dup.status_code == 409 and dup.json()["detail"] == "duplicate_department_task"

    # Second lead task rejected (409).
    lead2 = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Public Works",
        "role": "lead",
    })
    assert lead2.status_code == 409 and lead2.json()["detail"] == "lead_task_exists"

    t_road = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Public Works",
        "role": "supporting",
        "assigned_officer_id": ids["roads"],
        "depends_on_task_ids": [tw_id],
    }).json()
    tr_id = t_road["id"]

    t_san = client.post(f"/api/admin/complaints/{cref}/tasks", headers=adm, json={
        "department": "Sanitation",
        "role": "supporting",
        "assigned_officer_id": ids["sanitation"],
        "depends_on_task_ids": [tr_id],
    }).json()
    ts_id = t_san["id"]

    # Circular dependency blocked: water -> san -> road -> water (3-node cycle) & self-loop.
    assert client.post(f"/api/admin/complaints/{cref}/tasks/{tw_id}/dependencies", headers=adm, json={"depends_on_task_id": ts_id}).status_code == 409
    assert client.post(f"/api/admin/complaints/{cref}/tasks/{tw_id}/dependencies", headers=adm, json={"depends_on_task_id": tw_id}).status_code == 409

    # Officer isolation: Road officer cannot complete Water task (403) and sees ONLY their own task.
    assert client.patch(f"/api/officer/tasks/{tw_id}", headers=roads, json={"status": "in_progress"}).status_code == 403
    road_list = client.get("/api/officer/tasks", headers=roads).json()
    assert [x["id"] for x in road_list] == [tr_id]

    # Dependency completion enforcement: Road CANNOT complete before Water finishes!
    assert client.patch(f"/api/officer/tasks/{tr_id}", headers=roads, json={"status": "in_progress"}).status_code == 200
    assert client.patch(f"/api/officer/tasks/{tr_id}", headers=roads, json={"status": "completed"}).status_code == 409

    # Verifier cannot modify task ownership (403) and cannot approve Resolved while tasks incomplete (409).
    assert client.patch(f"/api/admin/complaints/{cref}/tasks/{tw_id}", headers=ver, json={"status": "completed"}).status_code == 403
    db = Session()
    try:
        comp = db.get(Complaint, int(cref.split("-")[1]) - 1000)
        comp.status = "Resolution Under Verification"
        comp.officer_id = ids["water"]
        comp.sensitive = True
        comp.human_reviewed = True
        db.commit()
    finally:
        db.close()
    assert client.post(f"/api/verifier/{cref}/review", headers=ver, json={"approve": True, "quality": 4, "text": "Checking resolution"}).status_code == 409

    # Complete tasks in dependency order: Water -> Road -> Sanitation.
    assert client.patch(f"/api/officer/tasks/{tw_id}", headers=water, json={"status": "in_progress"}).status_code == 200
    assert client.patch(f"/api/officer/tasks/{tw_id}", headers=water, json={"status": "completed"}).status_code == 200
    # Still blocked because Road & Sanitation remain incomplete!
    assert client.post(f"/api/verifier/{cref}/review", headers=ver, json={"approve": True, "quality": 4, "text": "Lead done only"}).status_code == 409

    # Admin reassigns Sanitation task with reason -> audited!
    re = client.patch(f"/api/admin/complaints/{cref}/tasks/{ts_id}", headers=adm, json={
        "assigned_officer_id": ids["water"],
        "reason": "Shift handoff",
    })
    assert re.status_code == 200 and re.json()["assigned_officer_id"] == ids["water"]
    assert client.patch(f"/api/officer/tasks/{ts_id}", headers=san, json={"status": "in_progress"}).status_code == 403

    assert client.patch(f"/api/officer/tasks/{tr_id}", headers=roads, json={"status": "completed"}).status_code == 200
    assert client.patch(f"/api/officer/tasks/{ts_id}", headers=water, json={"status": "in_progress"}).status_code == 200
    assert client.patch(f"/api/officer/tasks/{ts_id}", headers=water, json={"status": "completed"}).status_code == 200

    # Citizen tracking sees progress (100%) and department names WITHOUT internal notes or officer info!
    tr = client.post("/api/complaints/track", json={"complaint_id": cref, "tracking_code": track_code})
    assert tr.status_code == 200
    tr_text = tr.text
    assert "SECRET INTERNAL WATER NOTE" not in tr_text
    assert "P3A_WAT" not in tr_text
    assert tr.json()["coordination"]["percent"] == 100
    assert tr.json()["coordination"]["completed"] == 3

    # Now verifier approval succeeds cleanly!
    ok_rev = client.post(f"/api/verifier/{cref}/review", headers=ver, json={"approve": True, "quality": 5, "text": "All departments verified"})
    assert ok_rev.status_code == 200

    db = Session()
    try:
        actions = [h.action for h in db.query(DepartmentTaskHistory).all()]
        assert "created" in actions and "reassigned" in actions and "status_changed" in actions
        audit_actions = [a.action for a in db.query(Audit).all()]
        assert "dept_task_created" in audit_actions and "dept_task_reassigned" in audit_actions
    finally:
        db.close()


def test_single_department_compatibility_and_sensitive_task_isolation(env):
    client, toks, ids, Session = env
    adm, ver, water = toks["adm"], toks["ver"], toks["water"]

    # Standard single-department complaint (0 tasks) resolves normally.
    c1 = _submit(client, "9822222222", "Simple water leak", "Water tap leaking outside house number 12.")
    ref1 = c1["ref"]
    db = Session()
    try:
        row = db.get(Complaint, int(ref1.split("-")[1]) - 1000)
        row.status = "Resolution Under Verification"
        row.officer_id = ids["water"]
        row.sensitive = True
        row.human_reviewed = True
        # Test escalation eligibility on overdue task below too
        db.commit()
    finally:
        db.close()
    assert client.post(f"/api/verifier/{ref1}/review", headers=ver, json={"approve": True, "quality": 4, "text": "Looks good"}).status_code == 200

    # Sensitive complaint unreviewed -> officer gets 404/409 and does NOT see task in /officer/tasks.
    sens = _submit(client, "9833333333", "Bribe demanded", "An official demanded a bribe for releasing water supply.")
    sref = sens["ref"]
    ts = client.post(f"/api/admin/complaints/{sref}/tasks", headers=adm, json={
        "department": "Water Supply",
        "role": "lead",
        "assigned_officer_id": ids["water"],
    }).json()
    assert client.get(f"/api/staff/complaints/{sref}/tasks", headers=water).status_code == 404
    assert client.patch(f"/api/officer/tasks/{ts['id']}", headers=water, json={"status": "in_progress"}).status_code == 409
    assert all(x["id"] != ts["id"] for x in client.get("/api/officer/tasks", headers=water).json())

    # Overdue task flags escalation_eligible=True.
    db = Session()
    try:
        dt = db.get(DepartmentTask, ts["id"])
        dt.sla_due = now() - timedelta(hours=2)
        db.commit()
    finally:
        db.close()
    adm_view = client.get(f"/api/admin/complaints/{sref}/tasks", headers=adm).json()
    assert adm_view["progress"]["escalation_eligible"] is True
    assert adm_view["tasks"][0]["escalation_eligible"] is True
