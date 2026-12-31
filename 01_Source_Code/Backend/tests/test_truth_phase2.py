"""Phase 2 integration tests for Resolution Truth Engine DB adapter, hooks & admin summary."""
import atexit
import io
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_import_tmp = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/tp2_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-truth-phase2")
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402
from sqlalchemy.orm import Session as OrmSession, sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import (  # noqa: E402
    Complaint,
    Evidence,
    EvidenceClaim,
    EvidenceDisposition,
    GrievanceGroup,
    GrievanceGroupMember,
    PriorityAssessment,
    TruthAssessment,
    User,
    now,
)
from security import _hits, hash_password  # noqa: E402
from services import evidence  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


def _jpg(color: str) -> tuple:
    b = io.BytesIO()
    Image.new("RGB", (600, 400), color).save(b, "JPEG")
    return ("p.jpg", b.getvalue(), "image/jpeg")


def _gps() -> dict:
    return {
        "latitude": 18.5590,
        "longitude": 73.7868,
        "gps_accuracy": 10.0,
        "gps_captured_at": datetime.now(timezone.utc).isoformat(),
    }


@pytest.fixture()
def env(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(evidence, "ROOT", uploads)
    engine = create_engine(f"sqlite:///{tmp_path}/tp2.db", connect_args={"check_same_thread": False})
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    had_prev = database.get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(database.get_db)
    _hits.clear()
    try:
        database.Base.metadata.create_all(bind=engine)
        app.dependency_overrides[database.get_db] = override_get_db
        with TestClient(app) as client:
            db = Session()
            adm = User(login_id="TP2_ADM", name="Admin", role="admin", password_hash=hash_password("password123"))
            ver = User(login_id="TP2_VER", name="Verifier", role="verifier", password_hash=hash_password("password123"))
            off = User(login_id="TP2_OFF", name="Officer", role="officer", department="Water Supply", password_hash=hash_password("password123"))
            db.add_all([adm, ver, off])
            db.commit()
            ids = {"adm": adm.id, "ver": ver.id, "off": off.id}
            db.close()
            yield client, Session, ids, uploads
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        engine.dispose()


def _hdr(client: TestClient, login_id: str) -> dict:
    tok = client.post("/api/auth/login", json={"login_id": login_id, "password": "password123"}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def _create_in_progress(client: TestClient, adm: dict, ver: dict, off: dict, off_id: int, phone: str, title: str = "Water pipe leak") -> tuple[str, int]:
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    otp_tok = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"}).json()["otp_token"]
    made = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={
        "title": title,
        "description": "Heavy drinking water pipe leak outside main gate for two days.",
        "language": "en",
        "area": "Shivajinagar",
        "otp_token": otp_tok,
        **_gps(),
    }).json()
    cref = made["ref"]
    cid = int(cref.removeprefix("GRV-")) - 1000
    assert client.post(f"/api/admin/complaints/{cref}/assign", json={"officer_id": off_id}, headers=adm).status_code == 200
    assert client.post(f"/api/officer/{cref}/start", headers=off).status_code == 200
    return cref, cid


def test_snapshot_hooks_dispositions_and_csi_context(env):
    client, Session, ids, _ = env
    adm, ver, off = _hdr(client, "TP2_ADM"), _hdr(client, "TP2_VER"), _hdr(client, "TP2_OFF")
    cref, cid = _create_in_progress(client, adm, ver, off, ids["off"], "9811100001")

    # Upload officer after photo with distant GPS -> triggers evidence_added snapshot + gps_mismatch flag
    far_form = {"kind": "after", "latitude": 19.20, "longitude": 77.90, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    r_ev = client.post(f"/api/officer/{cref}/evidence", data=far_form, files={"photo": _jpg("teal")}, headers=off)
    assert r_ev.status_code == 200
    assert "gps_mismatch" in r_ev.json()["flags"]

    db = Session()
    ev_row = db.query(Evidence).filter_by(complaint_id=cid, kind="after").one()
    ev_id = ev_row.id
    snaps = [s.trigger for s in db.query(TruthAssessment).filter_by(complaint_id=cid).order_by(TruthAssessment.id).all()]
    orig_urgency = db.get(Complaint, cid).urgency
    orig_status = db.get(Complaint, cid).status
    db.close()
    assert "evidence_added" in snaps

    # Submit resolution -> Admin escalates to verifier -> verifier uploads inspection photo -> triggers inspection_photo snapshot
    assert client.post(f"/api/officer/{cref}/submit", json={"text": "Fixed water pipe leakage and sealed joint"}, headers=off).status_code == 200
    assert client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "escalate_verification", "text": "Escalate GPS mismatch for human check"}, headers=adm).status_code == 200
    insp_form = {"latitude": 18.5591, "longitude": 73.7869, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/verifier/{cref}/photo", data=insp_form, files={"photo": _jpg("navy")}, headers=ver).status_code == 200

    # Record escalated_suspicious disposition -> triggers evidence_disposition_recorded snapshot
    r_disp = client.post(
        f"/api/staff/evidence/{ev_id}/disposition",
        json={"disposition": "escalated_suspicious", "reason": "GPS far from reported site"},
        headers=ver,
    )
    assert r_disp.status_code == 200

    # Live truth endpoint must reflect real DB EvidenceDisposition + CSI context without mutating status/urgency
    truth = client.get(f"/api/staff/complaints/{cref}/truth", headers=adm).json()
    assert truth["auto_action_taken"] is False
    assert truth["assessment_status"] == "contradictory_needs_review"
    assert any(x["code"] == "evidence_escalated_suspicious" and x["severity"] == "high" for x in truth["contradictions"])
    assert "gps_mismatch" in truth["evidence_completeness"]["active_flags"]
    assert truth["severity_context"]["priority_level"] == orig_urgency
    assert truth["severity_context"]["context_only"] is True
    assert truth["severity_context"]["mutates_status_or_priority"] is False

    db = Session()
    triggers = {s.trigger for s in db.query(TruthAssessment).filter_by(complaint_id=cid).all()}
    assert {"evidence_added", "inspection_photo", "evidence_disposition_recorded"}.issubset(triggers)
    c_after = db.get(Complaint, cid)
    assert c_after.urgency == orig_urgency
    assert c_after.status == "Resolution Under Verification"
    assert orig_status == "In Progress"
    db.close()

    # Clear flag as benign -> original gps_mismatch flag stays preserved!
    assert client.post(
        f"/api/staff/evidence/{ev_id}/disposition",
        json={"disposition": "cleared_as_benign", "reason": "Verified field meter location manually"},
        headers=adm,
    ).status_code == 200
    truth2 = client.get(f"/api/staff/complaints/{cref}/truth", headers=adm).json()
    assert "gps_mismatch" in truth2["evidence_completeness"]["active_flags"]
    assert truth2["evidence_completeness"]["disposition_summary"]["original_flags_preserved"] is True
    assert truth2["evidence_completeness"]["disposition_summary"]["cleared_count"] == 1
    assert truth2["evidence_completeness"]["disposition_summary"]["history_counts"]["escalated_suspicious"] == 1


def test_confirmed_community_voice_included_and_suggested_excluded(env):
    client, Session, ids, _ = env
    adm, ver, off = _hdr(client, "TP2_ADM"), _hdr(client, "TP2_VER"), _hdr(client, "TP2_OFF")
    cref1, cid1 = _create_in_progress(client, adm, ver, off, ids["off"], "9811100010", title="Primary pipe leak")
    cref2, cid2 = _create_in_progress(client, adm, ver, off, ids["off"], "9811100011", title="Sibling confirmed leak")
    _, cid3 = _create_in_progress(client, adm, ver, off, ids["off"], "9811100012", title="Suggested unconfirmed leak")

    # Move c1 to Pending Admin Approval so post-approval timing can be measured
    form = {"kind": "after", "latitude": 18.5591, "longitude": 73.7869, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/officer/{cref1}/evidence", data=form, files={"photo": _jpg("green")}, headers=off).status_code == 200
    assert client.post(f"/api/officer/{cref1}/submit", json={"text": "Fixed water pipe leakage"}, headers=off).status_code == 200
    assert client.post(f"/api/admin/complaints/{cref1}/decide", json={"action": "escalate_verification", "text": "Escalate for human verification check"}, headers=adm).status_code == 200
    assert client.post(f"/api/verifier/{cref1}/review", json={"approve": True, "quality": 4, "text": "Approved on site"}, headers=ver).status_code == 200

    # Create a pending_review group first -> MUST be excluded from Truth context
    db = Session()
    c2 = db.get(Complaint, cid2)
    c2.created_at = now() + timedelta(minutes=5)  # post-approval sibling
    g = GrievanceGroup(
        group_code="GRP-2001",
        primary_complaint_id=cid1,
        category="water",
        status="pending_review",
        confidence_level="medium",
    )
    db.add(g)
    db.flush()
    db.add_all([
        GrievanceGroupMember(group_id=g.id, complaint_id=cid1, match_status="primary", match_score=1.0, confidence_level="high"),
        GrievanceGroupMember(group_id=g.id, complaint_id=cid2, match_status="suggested", match_score=0.80, confidence_level="high"),
        GrievanceGroupMember(group_id=g.id, complaint_id=cid3, match_status="suggested", match_score=0.68, confidence_level="medium"),
    ])
    db.commit()
    db.close()

    t_unconfirmed = client.get(f"/api/staff/complaints/{cref1}/truth", headers=off).json()
    assert t_unconfirmed["citizen_feedback_status"]["community_group_context"] is None

    # Confirm group + c2 ONLY (leave c3 as suggested)
    db = Session()
    g = db.query(GrievanceGroup).filter_by(group_code="GRP-2001").one()
    g.status = "confirmed"
    m2 = db.query(GrievanceGroupMember).filter_by(group_id=g.id, complaint_id=cid2).one()
    m2.match_status = "confirmed"
    db.commit()
    db.close()

    t_confirmed = client.get(f"/api/staff/complaints/{cref1}/truth", headers=off).json()
    cv = t_confirmed["citizen_feedback_status"]["community_group_context"]
    assert cv is not None
    assert cv["group_code"] == "GRP-2001"
    assert cv["group_status"] == "confirmed"
    assert cv["confirmed_member_count"] == 2  # c1 + c2 only (c3 suggested excluded!)
    assert cv["distinct_confirmed_citizens"] == 2
    assert cv["post_approval_report_count"] == 1
    assert cv["verified_physical_issue"] is False
    # Strictly zero PII / raw phone / GPS / sibling refs exposed to officer
    blob = json.dumps(t_confirmed)
    for secret in ("9811100010", "9811100011", "9811100012", "18.559", "73.786", cref2):
        assert secret not in blob


def test_admin_summary_pending_admin_approval_flagged_and_privacy(env):
    client, Session, ids, _ = env
    adm, ver, off = _hdr(client, "TP2_ADM"), _hdr(client, "TP2_VER"), _hdr(client, "TP2_OFF")
    cref1, cid1 = _create_in_progress(client, adm, ver, off, ids["off"], "9811100020", title="Flagged pending admin")
    cref2, cid2 = _create_in_progress(client, adm, ver, off, ids["off"], "9811100021", title="Clean pending admin")

    # c1 has gps_mismatch -> contradictory once Pending Admin Approval
    far = {"kind": "after", "latitude": 19.20, "longitude": 77.90, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/officer/{cref1}/evidence", data=far, files={"photo": _jpg("red")}, headers=off).status_code == 200
    assert client.post(f"/api/officer/{cref1}/submit", json={"text": "Fixed water pipe leakage"}, headers=off).status_code == 200
    assert client.post(f"/api/admin/complaints/{cref1}/decide", json={"action": "escalate_verification", "text": "Escalate GPS mismatch case"}, headers=adm).status_code == 200
    assert client.post(f"/api/verifier/{cref1}/review", json={"approve": True, "quality": 4, "text": "Approved"}, headers=ver).status_code == 200

    # c2 has clean before + after + consistent report -> supported_pending_verification (NOT flagged)
    ok_form = {"latitude": 18.5591, "longitude": 73.7869, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert client.post(f"/api/officer/{cref2}/evidence", data={**ok_form, "kind": "before"}, files={"photo": _jpg("yellow")}, headers=off).status_code == 200
    assert client.post(f"/api/officer/{cref2}/evidence", data={**ok_form, "kind": "after"}, files={"photo": _jpg("blue")}, headers=off).status_code == 200
    assert client.post(f"/api/officer/{cref2}/submit", json={"text": "Replaced broken water pipe joint and sealed leakage"}, headers=off).status_code == 200
    assert client.post(f"/api/admin/complaints/{cref2}/decide", json={"action": "escalate_verification", "text": "Escalate for routine QA check"}, headers=adm).status_code == 200
    assert client.post(f"/api/verifier/{cref2}/review", json={"approve": True, "quality": 4, "text": "Verified clean"}, headers=ver).status_code == 200

    # Add an unreviewed sensitive Pending Admin Approval complaint -> MUST NOT be counted or exposed!
    db = Session()
    sens = Complaint(
        title="Sensitive unreviewed secret",
        description="Bribe allegation secret",
        language="en",
        category="other",
        department="General Administration",
        status="Pending Admin Approval",
        area="Secret Area",
        phone="9899999999",
        sensitive=True,
        human_reviewed=False,
    )
    db.add(sens)
    db.commit()
    db.close()

    summary = client.get("/api/admin/truth/summary", headers=adm).json()
    assert summary["pending_admin_approval_flagged"] == 1
    assert "9899999999" not in json.dumps(summary)
    assert "Bribe allegation secret" not in json.dumps(summary)


def test_failed_evidence_commit_rolls_back_truth_snapshot_and_cleans_files(monkeypatch, env):
    client, Session, ids, uploads = env
    adm, ver, off = _hdr(client, "TP2_ADM"), _hdr(client, "TP2_VER"), _hdr(client, "TP2_OFF")
    cref, cid = _create_in_progress(client, adm, ver, off, ids["off"], "9811100030")

    db0 = Session()
    ta_before = db0.query(TruthAssessment).filter_by(complaint_id=cid).count()
    pa_before = db0.query(PriorityAssessment).filter_by(complaint_id=cid).count()
    db0.close()

    real_add = OrmSession.add
    real_commit = OrmSession.commit
    real_rollback = OrmSession.rollback
    pending: set[int] = set()

    def tracked_add(self, instance, _warn=True):
        if isinstance(instance, Evidence):
            pending.add(id(self))
        return real_add(self, instance, _warn=_warn)

    def tracked_rollback(self):
        pending.discard(id(self))
        return real_rollback(self)

    def fail_commit(self):
        if id(self) in pending:
            pending.discard(id(self))
            raise SQLAlchemyError("simulated commit failure")
        return real_commit(self)

    monkeypatch.setattr(OrmSession, "add", tracked_add)
    monkeypatch.setattr(OrmSession, "rollback", tracked_rollback)
    monkeypatch.setattr(OrmSession, "commit", fail_commit)

    form = {"kind": "after", "latitude": 18.5591, "longitude": 73.7869, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    with pytest.raises(SQLAlchemyError):
        client.post(f"/api/officer/{cref}/evidence", data=form, files={"photo": _jpg("purple")}, headers=off)

    folder = uploads / cref
    assert not folder.exists() or list(folder.iterdir()) == []
    db1 = Session()
    assert db1.query(Evidence).filter_by(complaint_id=cid).count() == 0
    assert db1.query(EvidenceClaim).count() == 0
    assert db1.query(PriorityAssessment).filter_by(complaint_id=cid).count() == pa_before
    assert db1.query(TruthAssessment).filter_by(complaint_id=cid).count() == ta_before
    db1.close()
