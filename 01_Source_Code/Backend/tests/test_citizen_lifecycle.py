"""Integration tests for authenticated Citizen Dashboard lifecycle actions."""
import atexit
from datetime import datetime, timezone
import os
import shutil
import tempfile
from pathlib import Path

_TMP_ROOT = tempfile.mkdtemp(prefix="hf_cit_life_")
atexit.register(shutil.rmtree, _TMP_ROOT, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP_ROOT, 'life.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", str(Path(_TMP_ROOT, "uploads")))
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-citizen-lifecycle-secret-key-32-chars!")
os.environ.setdefault("GEMINI_API_KEY", "")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, FollowUpAction, StatusHistory, User  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone  # noqa: E402


def test_authenticated_citizen_feedback_reopen_clarify_and_isolation(tmp_path):
    _hits.clear()
    db_path = tmp_path / "life.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    LocalSession = sessionmaker(bind=eng, autoflush=False, autocommit=False)

    def _override():
        s = LocalSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override
    try:
        db = LocalSession()
        db.add(User(login_id="ADMIN", name="Admin", role="admin", department="General Administration", password_hash=hash_password("AdminPass123!")))
        db.add(User(login_id="OFF001", name="Officer", role="officer", department="Water Supply", password_hash=hash_password("OffPass123!")))
        db.commit()
        db.close()

        client = TestClient(app)
        phone_a, phone_b = "9876541111", "9876542222"
        h_a = citizen_headers_for_phone(phone_a, session_factory=LocalSession)
        h_b = citizen_headers_for_phone(phone_b, session_factory=LocalSession)

        # Submit complaint for Citizen A.
        s = client.post("/api/otp/send", json={"phone": phone_a})
        v = client.post("/api/otp/verify", json={"phone": phone_a, "code": s.json()["dev_code"], "purpose": "submit"})
        sub = client.post("/api/complaints/", headers=h_a, json={
            "title": "Water leak near gate",
            "description": "Continuous pipe leakage on main street since morning.",
            "language": "en",
            "category": "water",
            "subcategory": "leakage",
            "area": "Baner",
            "latitude": 18.559,
            "longitude": 73.786,
            "gps_accuracy": 18.0,
            "gps_captured_at": datetime.now(timezone.utc).isoformat(),
            "otp_token": v.json()["otp_token"],
        })
        assert sub.status_code == 200, sub.text
        c_ref = sub.json()["ref"]
        cid = int(c_ref.split("-")[1]) - 1000

        # Clarification blocked before requested.
        assert client.post(f"/api/citizen/complaints/{c_ref}/clarify", headers=h_a, json={"text": "Pole number 12"}).status_code == 409

        # Admin approves a missing-info follow-up -> clarification_requested=True.
        db = LocalSession()
        db.add(FollowUpAction(
            complaint_id=cid,
            trigger_type="missing_citizen_info",
            audience="citizen",
            language="en",
            message_text="Please share the nearest house number.",
            reason_key="missing_citizen_info",
            status="approved",
            delivery_status="pending_channel",
            created_by="ADMIN",
            dedup_key=f"clarify-{cid}",
        ))
        db.commit()
        db.close()

        # Cross-citizen blocked on clarify, feedback, reopen.
        assert client.post(f"/api/citizen/complaints/{c_ref}/clarify", headers=h_b, json={"text": "Intruder text"}).status_code == 404
        assert client.post(f"/api/citizen/complaints/{c_ref}/feedback", headers=h_b, json={"rating": 1}).status_code == 404
        assert client.post(f"/api/citizen/complaints/{c_ref}/reopen", headers=h_b, json={"reason": "Intruder reopen"}).status_code == 404

        det1 = client.get(f"/api/citizen/complaints/{c_ref}", headers=h_a).json()
        assert det1["clarification_requested"] is True
        cl_res = client.post(f"/api/citizen/complaints/{c_ref}/clarify", headers=h_a, json={"text": "House number 42 beside temple"})
        assert cl_res.status_code == 200, cl_res.text

        # Feedback/reopen blocked until Resolved.
        assert client.post(f"/api/citizen/complaints/{c_ref}/feedback", headers=h_a, json={"rating": 5}).status_code == 409
        assert client.post(f"/api/citizen/complaints/{c_ref}/reopen", headers=h_a, json={"reason": "Still leaking badly"}).status_code == 409

        # Resolve via Admin final approval.
        db = LocalSession()
        c = db.get(Complaint, cid)
        c.status = "Pending Admin Approval"
        db.add(StatusHistory(complaint_id=cid, previous="Verified", new="Pending Admin Approval", actor="ai_verifier", reason="Test"))
        db.commit()
        db.close()
        adm_tok = client.post("/api/auth/login", json={"login_id": "ADMIN", "password": "AdminPass123!"}).json()["token"]
        assert client.post(
            f"/api/admin/complaints/{c_ref}/decide",
            headers={"Authorization": f"Bearer {adm_tok}"},
            json={"action": "final_approve", "text": "Approved."},
        ).status_code == 200

        # Feedback succeeds once and rejects duplicate (409 already_done).
        fb_ok = client.post(f"/api/citizen/complaints/{c_ref}/feedback", headers=h_a, json={"rating": 4, "comment": "Quick fix!"})
        assert fb_ok.status_code == 200, fb_ok.text
        fb_dup = client.post(f"/api/citizen/complaints/{c_ref}/feedback", headers=h_a, json={"rating": 5, "comment": "Duplicate"})
        assert fb_dup.status_code == 409

        # Reopen succeeds, records history, increments reopen_count, and clears feedback.
        ro_ok = client.post(f"/api/citizen/complaints/{c_ref}/reopen", headers=h_a, json={"reason": "Leak restarted after two hours"})
        assert ro_ok.status_code == 200, ro_ok.text
        det2 = client.get(f"/api/citizen/complaints/{c_ref}", headers=h_a).json()
        assert det2["status"] == "Reopened"
        assert det2["feedback"] is None
        assert len(det2["reopen_history"]) == 1
        assert det2["reopen_history"][0]["text"] == "Leak restarted after two hours"
        assert len(det2["clarification_replies"]) == 1
    finally:
        app.dependency_overrides.clear()
        eng.dispose()
