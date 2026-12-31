"""Focused integration tests for Master HackFusion 4.0 upgrades (P0-A, P0-B, P1-C, P1-D, P1-F)."""
import atexit
from datetime import datetime, timedelta, timezone
import io
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

_TMP_ROOT = tempfile.mkdtemp(prefix="hf_master_")
atexit.register(shutil.rmtree, _TMP_ROOT, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP_ROOT, 'master_boot.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", str(Path(_TMP_ROOT, "uploads_boot")))
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-master-secret-key-at-least-32-chars!!")
os.environ.setdefault("GEMINI_API_KEY", "")

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, EscalationEvent, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import evidence, policy_conflicts, policy_diff, root_cause, scheduler  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402


def _make_env(tmp_path: Path, monkeypatch):
    _hits.clear()
    db_path = tmp_path / "master.db"
    up_dir = tmp_path / "uploads"
    up_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_OTP", "1")
    monkeypatch.setenv("UPLOAD_DIR", str(up_dir))
    monkeypatch.setattr(evidence, "ROOT", up_dir)

    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    LocalSession = sessionmaker(bind=eng, autoflush=False, autocommit=False)

    def _override_db():
        s = LocalSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    db = LocalSession()
    try:
        db.add(User(login_id="ADMIN", name="Main Admin", role="admin", department="General Administration", password_hash=hash_password("AdminPass123!")))
        db.add(User(login_id="OFF001", name="Duty Officer", role="officer", department="Water Supply", password_hash=hash_password("OffPass123!")))
        db.add(User(login_id="VER001", name="Verifier", role="verifier", department="General Administration", password_hash=hash_password("VerPass123!")))
        db.commit()
    finally:
        db.close()
    return TestClient(app), LocalSession, eng


def _cleanup_env(eng):
    app.dependency_overrides.clear()
    eng.dispose()


def _staff_token(client: TestClient, login_id: str, password: str) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"login_id": login_id, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _otp_token(client: TestClient, phone: str, purpose: str = "submit") -> str:
    s = client.post("/api/otp/send", json={"phone": phone})
    assert s.status_code == 200, s.text
    v = client.post("/api/otp/verify", json={"phone": phone, "code": s.json()["dev_code"], "purpose": purpose})
    assert v.status_code == 200, v.text
    return v.json()["otp_token"]


def _base_complaint_payload(otp_token: str, **overrides) -> dict:
    payload = {
        "title": "Main pipe burst near market",
        "description": "Continuous clean water leakage flooding the main road since morning.",
        "language": "en",
        "category": "water",
        "subcategory": "leakage",
        "area": "Shivajinagar",
        "latitude": 19.076,
        "longitude": 72.8777,
        "gps_accuracy": 20.0,
        "gps_captured_at": datetime.now(timezone.utc).isoformat(),
        "otp_token": otp_token,
    }
    payload.update(overrides)
    return payload


def test_p0_supervisor_senior_officer_roles_and_escalation_hierarchy(tmp_path, monkeypatch):
    client, LocalSession, eng = _make_env(tmp_path, monkeypatch)
    try:
        admin_h = _staff_token(client, "ADMIN", "AdminPass123!")

        # Admin role creation still blocked.
        bad_admin = client.post("/api/admin/users", headers=admin_h, json={
            "login_id": "ADM2", "name": "Rogue Admin", "role": "admin", "department": "General Administration", "password": "Password123!",
        })
        assert bad_admin.status_code == 422

        # Create supervisor and senior_officer accounts.
        r1 = client.post("/api/admin/users", headers=admin_h, json={
            "login_id": "SUP001", "name": "Ward Supervisor", "role": "supervisor", "department": "Water Supply", "password": "SupPass123!",
        })
        r2 = client.post("/api/admin/users", headers=admin_h, json={
            "login_id": "SEN001", "name": "Senior Officer", "role": "senior_officer", "department": "Water Supply", "password": "SenPass123!",
        })
        assert r1.status_code == 200 and r2.status_code == 200

        sup_h = _staff_token(client, "SUP001", "SupPass123!")
        sen_h = _staff_token(client, "SEN001", "SenPass123!")

        # Publish policy with 3-tier escalation: officer@50%, supervisor@75%, senior_officer@100%.
        doc = policy_conflicts.baseline_policy_document()
        doc["categories"]["water"]["escalation_tiers"] = [
            {"after_pct": 50, "target_role": "officer", "action": "officer_reminder"},
            {"after_pct": 75, "target_role": "supervisor", "action": "supervisor_escalation"},
            {"after_pct": 100, "target_role": "senior_officer", "action": "senior_escalation"},
        ]
        d = client.post("/api/admin/policies", headers=admin_h, json={"name": "Esc Policy", "policy_document": doc})
        assert d.status_code == 200, d.text
        pid = d.json()["id"]
        assert client.post(f"/api/admin/policies/{pid}/submit-review", headers=admin_h).status_code == 200
        assert client.post(f"/api/admin/policies/{pid}/publish", headers=admin_h, json={}).status_code == 200

        # Normal complaint pushed past 100% SLA.
        phone = "9876543210"
        cit_h = citizen_headers_for_phone(phone, session_factory=LocalSession)
        sub = client.post("/api/complaints/", headers=cit_h, json=_base_complaint_payload(_otp_token(client, phone)))
        assert sub.status_code == 200, sub.text
        cid = int(sub.json()["ref"].split("-")[1]) - 1000

        # Sensitive complaint must remain hidden from supervisor & senior_officer until reviewed.
        s_phone = "9876543211"
        s_cit_h = citizen_headers_for_phone(s_phone, session_factory=LocalSession)
        s_sub = client.post("/api/complaints/", headers=s_cit_h, json=_base_complaint_payload(
            _otp_token(client, s_phone),
            title="Harassment threat by local staff",
            description="Severe verbal harassment, threat of violence, and bribery extortion.",
        ))
        assert s_sub.status_code == 200, s_sub.text
        sens_ref = s_sub.json()["ref"]

        db = LocalSession()
        try:
            c = db.get(Complaint, cid)
            old_ts = now() - timedelta(hours=30)
            c.created_at = old_ts
            c.sla_due = old_ts + timedelta(hours=24)
            db.commit()
        finally:
            db.close()

        run1 = scheduler.run_once(session_factory=LocalSession, owner_id="worker-a")
        assert run1["ran"] is True
        assert run1["created_count"] == 4

        run2 = scheduler.run_once(session_factory=LocalSession, owner_id="worker-b")
        assert run2["ran"] is True
        assert run2["created_count"] == 0

        db = LocalSession()
        try:
            evs = db.query(EscalationEvent).filter_by(complaint_id=cid).all()
            by_role = {e.target_role: e for e in evs if e.trigger_type == "sla_tier"}
            assert by_role["supervisor"].missing_role is False
            assert by_role["senior_officer"].missing_role is False
            c = db.get(Complaint, cid)
            assert c.status != "Resolved"
            sen_ev_id = by_role["senior_officer"].id
            sup_ev_id = by_role["supervisor"].id
        finally:
            db.close()

        assert client.get(f"/api/staff/complaints/{sens_ref}", headers=sup_h).status_code == 404
        assert client.get(f"/api/staff/complaints/{sens_ref}", headers=sen_h).status_code == 404
        sup_list = client.get("/api/staff/escalations", headers=sup_h)
        assert sup_list.status_code == 200
        sup_ids = {e["id"] for e in sup_list.json()["events"]}
        assert sup_ev_id in sup_ids and sen_ev_id not in sup_ids

        assert client.post(f"/api/staff/escalations/{sen_ev_id}/acknowledge", headers=sup_h, json={"note": "no"}).status_code == 403
        assert client.post(f"/api/staff/escalations/{sup_ev_id}/acknowledge", headers=sup_h, json={"note": "on it"}).status_code == 200
        assert client.post(f"/api/staff/escalations/{sen_ev_id}/acknowledge", headers=sen_h, json={"note": "escalated"}).status_code == 200

        assert client.post("/api/admin/escalations/run", headers=sup_h).status_code == 403
        assert client.put("/api/admin/escalations/config", headers=sen_h, json={"repeat_reopen_threshold": 3}).status_code == 403
        assert client.get("/api/admin/escalations/scheduler", headers=sen_h).status_code == 200
    finally:
        _cleanup_env(eng)


def test_p0_scheduler_lease_prevents_concurrent_workers(tmp_path, monkeypatch):
    client, LocalSession, eng = _make_env(tmp_path, monkeypatch)
    try:
        db = LocalSession()
        try:
            assert scheduler.try_acquire_lease(db, "worker-1", 120) is True
            assert scheduler.try_acquire_lease(db, "worker-2", 120) is False
            scheduler.release_lease(db, "worker-1")
            assert scheduler.try_acquire_lease(db, "worker-2", 120) is True
        finally:
            db.close()

        h = scheduler.get_scheduler_health()
        assert "state" in h and "interval_seconds" in h
    finally:
        _cleanup_env(eng)


def test_p1_dynamic_v2_policy_custom_fields_and_snapshot_isolation(tmp_path, monkeypatch):
    client, LocalSession, eng = _make_env(tmp_path, monkeypatch)
    try:
        admin_h = _staff_token(client, "ADMIN", "AdminPass123!")

        bad_doc = policy_conflicts.baseline_policy_document()
        bad_doc["categories"]["water"]["custom_fields"] = [
            {"key": "pipe_size", "type": "select", "label": "Pipe Size", "required": True},
        ]
        assert policy_conflicts.detect_conflicts(bad_doc)["summary"]["can_publish"] is False

        v2_doc = policy_conflicts.baseline_policy_document()
        v2_doc["categories"]["water"]["custom_fields"] = [
            {
                "key": "supply_impact",
                "type": "select",
                "label": "Supply Impact",
                "label_hi": "आपूर्ति प्रभाव",
                "label_mr": "पुरवठा परिणाम",
                "required": True,
                "options": ["no_water", "low_pressure"],
            },
            {
                "key": "hours_without_water",
                "type": "number",
                "label": "Hours without water",
                "required": True,
                "min": 1,
                "max": 240,
                "show_when": {"field": "supply_impact", "equals": "no_water"},
            },
        ]
        diff = policy_diff.diff_policies(policy_conflicts.baseline_policy_document(), v2_doc)
        assert any(ch["area"] == "schema" and ch["change_type"] == "added" for ch in diff["changes"])

        d = client.post("/api/admin/policies", headers=admin_h, json={"name": "V2 Intake Schema", "policy_document": v2_doc})
        pid = d.json()["id"]
        assert client.post(f"/api/admin/policies/{pid}/submit-review", headers=admin_h).status_code == 200
        assert client.post(f"/api/admin/policies/{pid}/publish", headers=admin_h, json={}).status_code == 200

        meta = client.get("/api/meta").json()
        assert len(meta["categories"]["water"]["custom_fields"]) == 2

        phone = "9876543222"
        cit_h = citizen_headers_for_phone(phone, session_factory=LocalSession)
        tok = _otp_token(client, phone)

        bad_sub = client.post("/api/complaints/", headers=cit_h, json=_base_complaint_payload(
            tok,
            custom_fields={"supply_impact": "no_water"},
        ))
        assert bad_sub.status_code == 422

        # Same OTP token remains usable after validation failure!
        ok_sub = client.post("/api/complaints/", headers=cit_h, json=_base_complaint_payload(
            tok,
            custom_fields={"supply_impact": "no_water", "hours_without_water": 12},
        ))
        assert ok_sub.status_code == 200, ok_sub.text
        cid = int(ok_sub.json()["ref"].split("-")[1]) - 1000

        db = LocalSession()
        try:
            c = db.get(Complaint, cid)
            assert c.policy_snapshot["custom_fields"] == {"supply_impact": "no_water", "hours_without_water": 12}
        finally:
            db.close()
    finally:
        _cleanup_env(eng)


def _write_img(path: Path, size, color):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=90)
    path.write_bytes(buf.getvalue())


def test_p1_evidence_compare_and_coarse_hotspot_privacy(tmp_path, monkeypatch):
    _client, LocalSession, eng = _make_env(tmp_path, monkeypatch)
    try:
        ev_dir = tmp_path / "uploads" / "GRV-1001"
        ev_dir.mkdir(parents=True, exist_ok=True)
        b_path = ev_dir / "b"
        a_path = ev_dir / "a"
        crop_path = ev_dir / "c"
        _write_img(b_path.with_suffix(".jpg"), (400, 300), (20, 40, 60))
        _write_img(a_path.with_suffix(".jpg"), (400, 300), (210, 220, 230))
        _write_img(crop_path.with_suffix(".jpg"), (400, 120), (210, 220, 230))

        assert evidence.compare_before_after(None, None)["status"] == "insufficient"

        ev_same_1 = SimpleNamespace(sha256="abc", dhash="0123456789abcdef", flags=[], path=str(b_path))
        ev_same_2 = SimpleNamespace(sha256="abc", dhash="0123456789abcdef", flags=[], path=str(a_path))
        assert evidence.compare_before_after(ev_same_1, ev_same_2)["status"] == "suspicious"

        ev_b = SimpleNamespace(sha256="h1", dhash="0000000000000000", flags=[], path=str(b_path))
        ev_a = SimpleNamespace(sha256="h2", dhash="ffffffffffffffff", flags=[], path=str(a_path))
        res_matched = evidence.compare_before_after(ev_b, ev_a)
        assert res_matched["status"] == "matched"
        assert res_matched["advisory_only"] is True
        assert res_matched["conclusive_proof"] is False

        ev_crop = SimpleNamespace(sha256="h3", dhash="ffffffffffffffff", flags=[], path=str(crop_path))
        assert evidence.compare_before_after(ev_b, ev_crop)["status"] == "suspicious"

        ev_missing_meta = SimpleNamespace(sha256="h4", dhash="ffffffffffffffff", flags=["exif_missing"], path=str(a_path))
        assert evidence.compare_before_after(ev_b, ev_missing_meta)["status"] == "uncertain"

        db = LocalSession()
        try:
            db.add(Complaint(
                title="C1", description="Water leak 1", category="water", area="ZoneA",
                latitude=19.076123, longitude=72.877456, visible=True, status="Verified",
            ))
            db.add(Complaint(
                title="C2", description="Water leak 2", category="water", area="ZoneA",
                latitude=19.076555, longitude=72.877999, visible=True, status="Verified",
            ))
            db.add(Complaint(
                title="C3", description="Single road pothole", category="roads", area="ZoneB",
                latitude=19.091234, longitude=72.899876, visible=True, status="Verified",
            ))
            db.commit()
            pub = root_cause.aggregated_hotspots(db, public_only=True)
            assert pub["coordinates_exposed"] is False
            assert all("center_lat" not in z for z in pub["zones"])

            staff_hs = root_cause.aggregated_hotspots(db, public_only=False)
            by_zone = {z["zone"]: z for z in staff_hs["zones"]}
            assert "center_lat" in by_zone["ZoneA"] and by_zone["ZoneA"]["center_lat"] == 19.076
            assert "center_lat" not in by_zone["ZoneB"]
        finally:
            db.close()
    finally:
        _cleanup_env(eng)
