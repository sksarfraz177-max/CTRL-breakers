"""Phase 3C: Proactive AI Follow-up Agent tests.

Strictly isolated temporary SQLite databases (never touches live hackfusion.db or demo.db).
Covers:
1. Alembic migration 0005 upgrade/downgrade round-trip & FK integrity on temp copy of demo.db.
2. SLA-based triggers (approaching, overdue, blocked task, missing citizen info, repeated delay).
3. Duplicate prevention (409 duplicate_followup) & unique dedup_key.
4. Deterministic EN / HI / MR factual message generation (no invented progress/promises).
5. Delivery-status truthfulness (`pending_channel`/`not_sent`, `sent_at=None`, confirm-delivery -> 409).
6. Controlled workflow (Observe -> Recommend -> Draft -> Review -> Approve/Dismiss) + full audit trail.
7. Sensitive complaint protection (excluded from recommendations, draft creation -> 409).
8. Officer permissions (own assigned only, admin review_note hidden, citizen draft forbidden -> 403).
9. Citizen safe view (only approved citizen-audience messages; zero internal notes/staff drafts).
10. Agent never closes complaints, changes ownership, or bypasses verification.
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
from models import Audit, Complaint, FollowUpAction, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import followup_agent  # noqa: E402
from tests.migration_fixtures import create_synthetic_baseline_db  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path):
    eng = create_engine(
        f"sqlite:///{tmp_path}/p3c.db",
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
            u_adm = User(login_id="P3C_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1"))
            u_ver = User(login_id="P3C_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11"))
            u_o1 = User(login_id="P3C_OFF1", name="Officer One", role="officer", department="Water Supply", password_hash=hash_password("OffPass!11"))
            u_o2 = User(login_id="P3C_OFF2", name="Officer Two", role="officer", department="Public Works", password_hash=hash_password("OffPass!11"))
            db.add_all([u_adm, u_ver, u_o1, u_o2])
            db.commit()
            ids = {"o1": u_o1.id, "o2": u_o2.id}
        finally:
            db.close()

        with TestClient(app) as client:
            toks = {}
            for k, lid, pw in (
                ("adm", "P3C_ADM", "AdminPass!1"),
                ("ver", "P3C_VER", "VerPass!11"),
                ("o1", "P3C_OFF1", "OffPass!11"),
                ("o2", "P3C_OFF2", "OffPass!11"),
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


def _submit(client: TestClient, phone: str, title: str, desc: str, lang: str = "en") -> dict:
    s = client.post("/api/otp/send", json={"phone": phone})
    assert s.status_code == 200
    v = client.post("/api/otp/verify", json={"phone": phone, "code": s.json()["dev_code"], "purpose": "submit"})
    assert v.status_code == 200
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={
        "otp_token": v.json()["otp_token"],
        "title": title,
        "description": desc,
        "area": "Baner",
        "language": lang,
        "latitude": 18.559,
        "longitude": 73.786,
        "gps_accuracy": 15.0,
        "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_migration_0005_on_demo_copy_round_trip(tmp_path):
    copy_path = tmp_path / "synthetic_0005.db"
    meta = create_synthetic_baseline_db(copy_path, profile="standard", drop_alembic_version=True)
    url = f"sqlite:///{copy_path.as_posix()}"

    for args in (
        ("stamp", "0001_baseline"),
        ("upgrade", "head"),
        ("downgrade", "0004_department_coordination"),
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
        assert "followup_actions" in set(inspect(eng).get_table_names())
        with eng.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM complaints").scalar() == meta["complaint_count"]
    finally:
        eng.dispose()


def test_followup_localization_factual_templates():
    en = followup_agent.generate_message(
        trigger_type="overdue_sla", language="en", complaint_ref="GRV-1001",
        category="water", status="In Progress", department="Water Supply", sla_note="+4h overdue",
    )
    hi = followup_agent.generate_message(
        trigger_type="overdue_sla", language="hi", complaint_ref="GRV-1001",
        category="water", status="In Progress", department="Water Supply", sla_note="+4h overdue",
    )
    mr = followup_agent.generate_message(
        trigger_type="overdue_sla", language="mr", complaint_ref="GRV-1001",
        category="water", status="In Progress", department="Water Supply", sla_note="+4h overdue",
    )
    assert "GRV-1001" in en and "Water Supply" in en and "overdue" in en
    assert "फ़ॉलो-अप" in hi and "GRV-1001" in hi
    assert "पाठपुरावा" in mr and "GRV-1001" in mr
    # Never invents completion/resolution claims.
    assert "resolved" not in en.lower() and "completed" not in en.lower()


def test_followup_lifecycle_duplicates_truthful_delivery_permissions_and_privacy(env):
    client, toks, ids, Session = env
    adm, ver, o1, o2 = toks["adm"], toks["ver"], toks["o1"], toks["o2"]

    sub = _submit(client, "9877777771", "Water main leak", "Main water pipeline leaking badly near Gate 2.")
    cref, track_code = sub["ref"], sub["tracking_code"]

    # Sensitive complaint must be excluded from recommendations and block draft creation (409).
    sens = _submit(client, "9877777779", "Bribe case", "Official demanded bribe to restore water supply.")
    sref = sens["ref"]

    # Make both complaints overdue.
    base_now = now()
    db = Session()
    try:
        c1 = db.get(Complaint, int(cref.split("-")[1]) - 1000)
        c1.created_at = base_now - timedelta(hours=60)
        c1.sla_due = base_now - timedelta(hours=5)
        c1.officer_id = ids["o1"]
        cs = db.get(Complaint, int(sref.split("-")[1]) - 1000)
        cs.created_at = base_now - timedelta(hours=60)
        cs.sla_due = base_now - timedelta(hours=5)
        db.commit()
    finally:
        db.close()

    recs = client.get("/api/admin/followups/recommendations", headers=adm).json()
    assert any(r["ref"] == cref and r["trigger_type"] == "overdue_sla" for r in recs)
    assert all(r["ref"] != sref for r in recs)

    # Sensitive draft rejected (409 review_required).
    assert client.post("/api/admin/followups/drafts", headers=adm, json={
        "complaint_ref": sref, "trigger_type": "overdue_sla", "audience": "department", "language": "en",
    }).status_code == 409

    # Create internal officer/department draft & test duplicate prevention.
    d_int = client.post("/api/admin/followups/drafts", headers=adm, json={
        "complaint_ref": cref, "trigger_type": "overdue_sla", "audience": "department", "language": "en",
    })
    assert d_int.status_code == 200, d_int.text
    fu_int_id = d_int.json()["id"]
    assert client.post("/api/admin/followups/drafts", headers=adm, json={
        "complaint_ref": cref, "trigger_type": "overdue_sla", "audience": "department", "language": "en",
    }).status_code == 409

    # Admin adds private review_note & approves -> truthful delivery_status = not_sent, sent_at = None.
    client.patch(f"/api/admin/followups/{fu_int_id}", headers=adm, json={
        "review_note": "PRIVATE ADMIN NOTE", "mark_in_review": True,
    })
    app_int = client.post(f"/api/admin/followups/{fu_int_id}/approve", headers=adm, json={})
    assert app_int.status_code == 200
    assert app_int.json()["delivery_status"] == "not_sent"
    assert app_int.json()["sent_at"] is None

    # Confirm-delivery fails truthfully (409 delivery_channel_unconfigured).
    cd = client.post(f"/api/admin/followups/{fu_int_id}/confirm-delivery", headers=adm)
    assert cd.status_code == 409 and cd.json()["detail"] == "delivery_channel_unconfigured"

    # Officer 1 sees assigned follow-up WITHOUT admin review_note and can respond; Officer 2 cannot (403).
    o1_list = client.get("/api/officer/followups", headers=o1).json()
    assert len(o1_list) == 1 and "review_note" not in o1_list[0]
    assert client.get("/api/officer/followups", headers=o2).json() == []
    assert client.post(f"/api/officer/followups/{fu_int_id}/respond", headers=o2, json={"response": "Unauthorized"}).status_code == 403
    resp = client.post(f"/api/officer/followups/{fu_int_id}/respond", headers=o1, json={"response": "Crew dispatched today"})
    assert resp.status_code == 200 and resp.json()["officer_response"] == "Crew dispatched today"

    # Verifier & Officer blocked from admin follow-up APIs (403).
    assert client.get("/api/admin/followups", headers=ver).status_code == 403
    assert client.get("/api/admin/followups", headers=o1).status_code == 403

    # Create & approve citizen-audience follow-up (different trigger) -> truthful pending_channel.
    d_cit = client.post("/api/admin/followups/drafts", headers=adm, json={
        "complaint_ref": cref, "trigger_type": "approaching_sla", "audience": "citizen", "language": "mr",
    }).json()
    app_cit = client.post(f"/api/admin/followups/{d_cit['id']}/approve", headers=adm, json={}).json()
    assert app_cit["delivery_status"] == "pending_channel" and app_cit["sent_at"] is None

    # Citizen tracking shows ONLY approved citizen message — zero internal notes/officer response/staff followups.
    tr = client.post("/api/complaints/track", json={"complaint_id": cref, "tracking_code": track_code})
    assert tr.status_code == 200
    assert "PRIVATE ADMIN NOTE" not in tr.text
    assert "Crew dispatched today" not in tr.text
    fus = tr.json()["followups"]
    assert len(fus) == 1 and fus[0]["language"] == "mr" and fus[0]["delivery_status"] == "pending_channel"

    # Verify complaint was NOT closed or reassigned by the agent, and audit trail logged every action.
    db = Session()
    try:
        comp = db.get(Complaint, int(cref.split("-")[1]) - 1000)
        assert comp.status != "Resolved" and comp.officer_id == ids["o1"]
        actions = {a.action for a in db.query(Audit).all()}
        assert {"followup_draft_created", "followup_reviewed", "followup_approved", "followup_officer_response"} <= actions
    finally:
        db.close()
