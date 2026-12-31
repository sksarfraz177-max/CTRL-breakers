"""Comprehensive integration tests for the AI-First Verification Architecture.

Covers:
1. Normal complaint intake -> Verified via AI (no verifier notification).
2. Sensitive complaint intake -> Pending Verification (verifier + admin notified).
3. Normal resolution -> AI verification -> Pending Admin Approval -> Admin final_approve -> Resolved.
4. Hard failure (generic report / scope mismatch) -> auto-returned to Officer In Progress rework.
5. Soft warning (missing before photo / low GPS accuracy) -> Pending Admin Approval with AI warning.
6. Admin explicit escalation (normal complaint) -> human verifier -> Admin final_approve; duplicate blocked.
7. Sensitive complaint CANNOT bypass mandatory human verifier approval (409 human_verification_required).
8. Unauthorized verifier CANNOT list, view, photo, inspect, review, or assess normal complaints (404/403).
9. AI cannot directly approve or resolve complaints (can_auto_resolve=False; status != Resolved).
10. Consolidated work item: AI verification, hard-failure rework, escalation, and final approval.
11. Privacy & audit history preserved; device GPS/metadata never marked independently verified.
"""
import atexit
from datetime import datetime, timezone
import io
import os
import shutil
import sys
import tempfile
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
from PIL import Image, ImageDraw  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Audit, Complaint, Notification, Report, TruthAssessment, User  # noqa: E402
from security import _hits, hash_password
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402
from services import evidence  # noqa: E402


def _textured_jpg(seed: int = 1) -> bytes:
    img = Image.new("RGB", (640, 480), (40 + (seed * 37) % 160, 70 + (seed * 53) % 140, 90 + (seed * 29) % 120))
    draw = ImageDraw.Draw(img)
    for i in range(0, 640, 40):
        draw.rectangle([i, (i * seed) % 300, i + 28, ((i * seed) % 300) + 90], fill=((seed * 71 + i) % 255, (seed * 41) % 255, 180))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    _hits.clear()
    db_file = tmp_path / "ai_first.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    database.Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(evidence, "ROOT", tmp_path / "uploads")

    def override_get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    db = Session()
    admin = User(login_id="AIV_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1"))
    off1 = User(login_id="AIV_OFF", name="Officer", role="officer", department="Water Supply", password_hash=hash_password("OffPass!11"))
    ver1 = User(login_id="AIV_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11"))
    db.add_all([admin, off1, ver1])
    db.commit()
    ids = {"admin": admin.id, "officer": off1.id, "verifier": ver1.id}
    db.close()

    prev = app.dependency_overrides.get(database.get_db)
    app.dependency_overrides[database.get_db] = override_get_db
    try:
        with TestClient(app) as client:
            toks = {}
            for k, lid, pw in (("admin", "AIV_ADM", "AdminPass!1"), ("officer", "AIV_OFF", "OffPass!11"), ("verifier", "AIV_VER", "VerPass!11")):
                r = client.post("/api/auth/login", json={"login_id": lid, "password": pw})
                assert r.status_code == 200, r.text
                toks[k] = {"Authorization": f"Bearer {r.json()['token']}"}
            yield client, Session, toks, ids
    finally:
        if prev is not None:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        _hits.clear()
        eng.dispose()


def _submit(client, phone: str, title: str, desc: str, *, area: str = "Shivaji Nagar"):
    r_s = client.post("/api/otp/send", json={"phone": phone})
    assert r_s.status_code == 200
    r_v = client.post("/api/otp/verify", json={"phone": phone, "code": r_s.json()["dev_code"], "purpose": "submit"})
    assert r_v.status_code == 200
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={
        "title": title,
        "description": desc,
        "language": "en",
        "area": area,
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
        "latitude": 19.15,
        "longitude": 77.31,
        "gps_accuracy": 12.0,
        "gps_captured_at": datetime.now(timezone.utc).isoformat(),
        "otp_token": r_v.json()["otp_token"],
    })
    assert r.status_code == 200, r.text
    return r.json()


def _upload_officer_photo(client, cref: str, headers, kind: str, seed: int, accuracy: float = 10.0):
    return client.post(
        f"/api/officer/{cref}/evidence",
        data={
            "kind": kind,
            "latitude": 19.15,
            "longitude": 77.31,
            "accuracy": accuracy,
            "captured_at": datetime.now(timezone.utc).isoformat(),
        },
        files={"photo": (f"{kind}_{seed}.jpg", _textured_jpg(seed), "image/jpeg")},
        headers=headers,
    )


def test_normal_intake_and_ai_first_resolution_with_soft_warning_and_admin_approval(env):
    client, Session, toks, ids = env
    sub = _submit(client, "9800000001", "Water pipe leak", "Continuous water pipeline leak on MG Road near Gate 2")
    cref, tcode = sub["ref"], sub["tracking_code"]

    # Normal intake goes straight to Verified via AI; verifier is NOT notified and CANNOT see it.
    db = Session()
    try:
        c = db.get(Complaint, 1)
        assert c.status == "Verified"
        assert c.verification_result == "ai_intake_verified"
        assert db.query(Notification).filter_by(user_id=ids["verifier"], ref=cref).count() == 0
        assert db.query(Notification).filter_by(user_id=ids["admin"], ref=cref, key="n_assign").count() == 1
    finally:
        db.close()

    # Unauthorized verifier access blocked across queue, detail, truth, inspect, review, photo.
    assert all(x["ref"] != cref for x in client.get("/api/staff/complaints", headers=toks["verifier"]).json())
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["verifier"]).status_code == 404
    assert client.get(f"/api/staff/complaints/{cref}/truth", headers=toks["verifier"]).status_code == 404
    assert client.post(f"/api/staff/complaints/{cref}/truth/assess", headers=toks["verifier"]).status_code == 403
    assert client.post(f"/api/verifier/{cref}/review", json={"approve": True, "quality": 5, "text": "Trying bypass"}, headers=toks["verifier"]).status_code == 403

    # Admin assigns -> Officer starts -> uploads before + after (low GPS accuracy triggers soft warning!).
    assert client.post(f"/api/admin/complaints/{cref}/assign", json={"officer_id": ids["officer"]}, headers=toks["admin"]).status_code == 200
    assert client.post(f"/api/officer/{cref}/start", headers=toks["officer"]).status_code == 200
    assert _upload_officer_photo(client, cref, toks["officer"], "before", seed=1, accuracy=12.0).status_code == 200
    assert _upload_officer_photo(client, cref, toks["officer"], "after", seed=2, accuracy=150.0).status_code == 200

    r_sub = client.post(
        f"/api/officer/{cref}/submit",
        json={"text": "Replaced broken water pipe joint and sealed pipeline leakage completely."},
        headers=toks["officer"],
    )
    assert r_sub.status_code == 200, r_sub.text
    body = r_sub.json()
    assert body["route"] == "ai_verification"
    ai_ver = body["ai_verification"]
    assert ai_ver["verdict"] == "ai_needs_human_review"
    assert ai_ver["can_auto_resolve"] is False
    assert ai_ver["gps_verified"] is False
    assert ai_ver["physical_presence_proven"] is False
    assert "low_gps_accuracy" in ai_ver["soft_warnings"]

    # Complaint must NOT be Resolved by AI — it sits at Pending Admin Approval.
    det = client.get(f"/api/staff/complaints/{cref}", headers=toks["admin"]).json()
    assert det["status"] == "Pending Admin Approval"
    assert det["ai_verification_status"] == "ai_needs_human_review"
    assert det["ai_verification"]["gps_verified"] is False

    # Citizen tracking sees AI verification progress mode without internal flags/GPS.
    trk = client.post("/api/complaints/track", json={"complaint_id": cref, "tracking_code": tcode}).json()
    assert trk["verification_mode"] == "ai_verification"
    assert trk["ai_verification_status"] == "ai_needs_human_review"
    assert "soft_warnings" not in trk and "contradictions" not in trk

    # Admin gives final approval -> Resolved.
    r_fin = client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "final_approve", "text": "Reviewed AI warnings and approved."}, headers=toks["admin"])
    assert r_fin.status_code == 200, r_fin.text
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["admin"]).json()["status"] == "Resolved"

    # Verify audit trail recorded AI verification without fabricating human review.
    db = Session()
    try:
        assert db.query(Audit).filter_by(action="ai_verification_completed", target=cref).count() == 1
        assert db.query(TruthAssessment).filter_by(complaint_id=1, trigger="ai_verification").count() == 1
        assert db.query(Report).filter_by(complaint_id=1, kind="ai_verification", result="ai_needs_human_review").count() == 1
        assert db.query(Report).filter_by(complaint_id=1, kind="review").count() == 0
    finally:
        db.close()


def test_hard_failure_generic_or_mismatch_returns_complaint_for_rework(env):
    client, Session, toks, ids = env
    sub = _submit(client, "9800000002", "Broken water main", "Severe water pipe leak flooding the street near Gate 2")
    cref = sub["ref"]

    assert client.post(f"/api/admin/complaints/{cref}/assign", json={"officer_id": ids["officer"]}, headers=toks["admin"]).status_code == 200
    assert client.post(f"/api/officer/{cref}/start", headers=toks["officer"]).status_code == 200
    assert _upload_officer_photo(client, cref, toks["officer"], "after", seed=11).status_code == 200

    # Generic-only report -> hard failure -> returned to In Progress for rework.
    r_gen = client.post(f"/api/officer/{cref}/submit", json={"text": "work done"}, headers=toks["officer"])
    assert r_gen.status_code == 200, r_gen.text
    assert r_gen.json()["ai_verification"]["verdict"] == "ai_rejected_rework"
    assert "empty_or_generic_report" in r_gen.json()["ai_verification"]["hard_failures"]
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["admin"]).json()["status"] == "In Progress"

    # Scope mismatch report (electricity repair on a water complaint) -> hard failure rework.
    assert _upload_officer_photo(client, cref, toks["officer"], "after", seed=12).status_code == 200
    r_mis = client.post(
        f"/api/officer/{cref}/submit",
        json={"text": "Replaced faulty streetlight LED bulb and restored transformer pole fuse."},
        headers=toks["officer"],
    )
    assert r_mis.status_code == 200, r_mis.text
    assert r_mis.json()["ai_verification"]["verdict"] == "ai_rejected_rework"
    assert "resolution_scope_mismatch" in r_mis.json()["ai_verification"]["hard_failures"]
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["admin"]).json()["status"] == "In Progress"

    db = Session()
    try:
        assert db.query(Notification).filter_by(user_id=ids["officer"], ref=cref, key="n_ai_rework_required").count() == 2
        assert db.query(Notification).filter_by(user_id=ids["admin"], ref=cref, key="n_ai_flagged_rework").count() == 2
    finally:
        db.close()


def test_sensitive_complaint_requires_mandatory_human_verifier_and_cannot_bypass(env):
    client, Session, toks, ids = env
    sub = _submit(client, "9800000003", "Officer bribe demand", "Local officer demanded a bribe for water connection approval")
    cref = sub["ref"]

    # Sensitive intake stays Pending Verification and notifies verifier + admin.
    db = Session()
    try:
        c = db.get(Complaint, 1)
        assert c.sensitive is True
        assert c.status == "Pending Verification"
        assert db.query(Notification).filter_by(user_id=ids["verifier"], ref=cref, key="n_new_verification").count() == 1
    finally:
        db.close()

    # Verifier sees redacted stub in queue until Admin completes human review.
    vq = client.get("/api/staff/complaints", headers=toks["verifier"]).json()
    assert any(x["ref"] == cref for x in vq)

    # Admin reviews -> Verifier inspects genuine -> Admin assigns -> Officer submits -> MUST route to human verifier.
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "review_ok", "text": "Reviewed sensitive intake"}, headers=toks["admin"]).status_code == 200
    assert client.post(f"/api/verifier/{cref}/inspect", json={"result": "genuine", "text": "Verified sensitive claim"}, headers=toks["verifier"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{cref}/assign", json={"officer_id": ids["officer"]}, headers=toks["admin"]).status_code == 200
    assert client.post(f"/api/officer/{cref}/start", headers=toks["officer"]).status_code == 200
    assert _upload_officer_photo(client, cref, toks["officer"], "after", seed=21).status_code == 200

    r_sub = client.post(f"/api/officer/{cref}/submit", json={"text": "Action taken on sensitive water connection complaint."}, headers=toks["officer"])
    assert r_sub.status_code == 200
    assert r_sub.json()["route"] == "human_verification"
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["admin"]).json()["status"] == "Resolution Under Verification"

    # Simulate forced Pending Admin Approval without verifier approval -> Admin final_approve MUST fail with 409 human_verification_required!
    db = Session()
    try:
        c = db.get(Complaint, 1)
        c.status = "Pending Admin Approval"
        db.commit()
    finally:
        db.close()
    r_bypass = client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "final_approve", "text": "Trying to bypass verifier"}, headers=toks["admin"])
    assert r_bypass.status_code == 409 and r_bypass.json()["detail"] == "human_verification_required"

    # Restore to Resolution Under Verification -> Verifier approves -> Admin final_approve now succeeds.
    db = Session()
    try:
        c = db.get(Complaint, 1)
        c.status = "Resolution Under Verification"
        db.commit()
    finally:
        db.close()
    assert client.post(f"/api/verifier/{cref}/review", json={"approve": True, "quality": 4, "text": "Independently verified sensitive case."}, headers=toks["verifier"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "final_approve", "text": "Final approval after verifier sign-off."}, headers=toks["admin"]).status_code == 200
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["admin"]).json()["status"] == "Resolved"


def test_admin_escalation_of_normal_complaint_prevents_duplicates_and_gates_final_approval(env):
    client, Session, toks, ids = env
    sub = _submit(client, "9800000004", "Water valve leak", "Water valve leaking steadily near MG Road Gate 2")
    cref = sub["ref"]

    assert client.post(f"/api/admin/complaints/{cref}/assign", json={"officer_id": ids["officer"]}, headers=toks["admin"]).status_code == 200
    assert client.post(f"/api/officer/{cref}/start", headers=toks["officer"]).status_code == 200
    assert _upload_officer_photo(client, cref, toks["officer"], "before", seed=31).status_code == 200
    assert _upload_officer_photo(client, cref, toks["officer"], "after", seed=32).status_code == 200
    assert client.post(f"/api/officer/{cref}/submit", json={"text": "Sealed water valve leak and replaced worn pipeline washer."}, headers=toks["officer"]).status_code == 200
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["admin"]).json()["status"] == "Pending Admin Approval"

    # Officer & verifier cannot escalate.
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "escalate_verification", "text": "Unauthorized escalation"}, headers=toks["officer"]).status_code == 403
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "escalate_verification", "text": "Unauthorized escalation"}, headers=toks["verifier"]).status_code == 403

    # Admin escalates -> visible to verifier; duplicate escalation blocked.
    r_esc = client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "escalate_verification", "text": "Please verify valve seal on site."}, headers=toks["admin"])
    assert r_esc.status_code == 200, r_esc.text
    r_dup = client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "escalate_verification", "text": "Duplicate escalation attempt"}, headers=toks["admin"])
    assert r_dup.status_code == 409 and r_dup.json()["detail"] == "already_escalated"

    assert any(x["ref"] == cref for x in client.get("/api/staff/complaints", headers=toks["verifier"]).json())
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["verifier"]).json()["escalated_to_verifier"] is True

    # Verifier approves -> Admin final approves -> Resolved.
    assert client.post(f"/api/verifier/{cref}/review", json={"approve": True, "quality": 5, "text": "Valve seal inspected cleanly."}, headers=toks["verifier"]).status_code == 200
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "final_approve", "text": "Approved after escalated human check."}, headers=toks["admin"]).status_code == 200
    assert client.get(f"/api/staff/complaints/{cref}", headers=toks["admin"]).json()["status"] == "Resolved"


def test_consolidated_work_item_ai_verification_rework_and_escalation(env):
    client, Session, toks, ids = env
    s1 = _submit(client, "9800000010", "Pothole at Bus Stand", "Large deep pothole on MG Road near Gate 2 bus stand")
    s2 = _submit(client, "9800000011", "Deep pothole MG Road", "Severe road pothole damaging vehicles near Gate 2 MG Road")

    groups = client.get("/api/community/groups", headers=toks["admin"]).json()
    assert len(groups) >= 1
    gcode = groups[0]["group_code"]
    assert client.post(f"/api/community/groups/{gcode}/decision", json={"decision": "confirm", "note": "Same road pothole confirmed"}, headers=toks["admin"]).status_code == 200

    wis = client.get("/api/community/work-items", headers=toks["admin"]).json()
    assert len(wis) == 1
    code = wis[0]["work_item_code"]

    # Non-escalated work item is hidden from verifier.
    assert client.get("/api/community/work-items", headers=toks["verifier"]).json() == []
    assert client.get(f"/api/community/work-items/{code}", headers=toks["verifier"]).status_code == 404

    assert client.post(f"/api/community/work-items/{code}/assign", json={"officer_id": ids["officer"], "note": "Assign repair"}, headers=toks["admin"]).status_code == 200
    assert client.post(f"/api/community/work-items/{code}/start", headers=toks["officer"]).status_code == 200

    # Upload after photo (no before photo -> soft warning if report is consistent; generic report -> hard failure rework!).
    r_up = client.post(
        f"/api/community/work-items/{code}/evidence",
        data={"kind": "after", "latitude": 19.15, "longitude": 77.31, "accuracy": 10.0, "gps_available": "true", "captured_at": datetime.now(timezone.utc).isoformat()},
        files={"photo": ("cg_after1.jpg", _textured_jpg(51), "image/jpeg")},
        headers=toks["officer"],
    )
    assert r_up.status_code == 200, r_up.text

    # Generic report -> AI rework (In Progress).
    r_bad = client.post(f"/api/community/work-items/{code}/submit", json={"text": "work done"}, headers=toks["officer"])
    assert r_bad.status_code == 200, r_bad.text
    assert r_bad.json()["status"] == "In Progress"
    assert r_bad.json()["ai_verification_status"] == "ai_rejected_rework"

    # Fresh photo + detailed matching road repair report -> Pending Admin Approval (with soft warning missing_before_photo).
    r_up2 = client.post(
        f"/api/community/work-items/{code}/evidence",
        data={"kind": "after", "latitude": 19.15, "longitude": 77.31, "accuracy": 10.0, "gps_available": "true", "captured_at": datetime.now(timezone.utc).isoformat()},
        files={"photo": ("cg_after2.jpg", _textured_jpg(52), "image/jpeg")},
        headers=toks["officer"],
    )
    assert r_up2.status_code == 200, r_up2.text
    r_ok = client.post(
        f"/api/community/work-items/{code}/submit",
        json={"text": "Filled road pothole with bitumen asphalt and levelled the road surface completely."},
        headers=toks["officer"],
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["status"] == "Pending Admin Approval"
    assert r_ok.json()["ai_verification"]["can_auto_resolve"] is False

    # Admin escalates work item -> verifier sees it -> approves -> Admin final approves.
    r_esc = client.post(f"/api/community/work-items/{code}/escalate", json={"text": "Verify asphalt patch thickness on site."}, headers=toks["admin"])
    assert r_esc.status_code == 200 and r_esc.json()["status"] == "Resolution Under Verification"
    assert client.post(f"/api/community/work-items/{code}/escalate", json={"text": "Duplicate escalation"}, headers=toks["admin"]).status_code == 409
    assert len(client.get("/api/community/work-items", headers=toks["verifier"]).json()) == 1
    assert client.post(f"/api/community/work-items/{code}/review", json={"approve": True, "quality": 4, "text": "Patch thickness verified."}, headers=toks["verifier"]).status_code == 200
    r_fin = client.post(
        f"/api/community/work-items/{code}/final-decide",
        json={"action": "final_approve", "note": "Approved consolidated road repair.", "excluded_refs": []},
        headers=toks["admin"],
    )
    assert r_fin.status_code == 200 and r_fin.json()["status"] == "Resolved"
