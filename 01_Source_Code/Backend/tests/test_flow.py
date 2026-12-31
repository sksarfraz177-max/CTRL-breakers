import io
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ.update(ENV="test", DATABASE_URL=f"sqlite:///{tmp}/t.db", UPLOAD_DIR=f"{tmp}/up", DEV_OTP="1", SECRET_KEY="test", GEMINI_API_KEY="")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from database import SessionLocal  # noqa: E402
from main import app  # noqa: E402
from models import User  # noqa: E402
from security import hash_password  # noqa: E402
from services.agents import analyze  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone

api = TestClient(app)
MR = "आमच्या भागात दोन दिवसांपासून पाणी गळत आहे आणि रस्त्यावर खूप पाणी जमा झालं आहे."


def jpg(color):
    b = io.BytesIO()
    Image.new("RGB", (800, 600), color).save(b, "JPEG")
    return ("p.jpg", b.getvalue(), "image/jpeg")


def login(name, role):
    db = SessionLocal()
    if not db.query(User).filter_by(login_id=name).first():
        db.add(User(login_id=name, name=name, role=role, password_hash=hash_password("password123")))
        db.commit()
    db.close()
    r = api.post("/api/auth/login", json={"login_id": name, "password": "password123"})
    return {"Authorization": "Bearer " + r.json()["token"]}


def ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text)
    return r.json()


def test_classification_of_spec_example():
    r = analyze(MR, "", [])
    assert (r["language"], r["category"], r["subcategory"], r["department"]) == ("mr", "water", "leakage", "Water Supply")
    assert "area" in r["missing"]


def test_full_lifecycle_and_permissions():
    admin, off, other, ver = login("ADMIN", "admin"), login("OFF1", "officer"), login("OFF2", "officer"), login("VER1", "verifier")
    body = {"title": "Water leak", "description": MR, "language": "mr", "area": "Ward 4", "latitude": 19.15, "longitude": 77.31, "gps_accuracy": 12.0, "gps_captured_at": datetime.now(timezone.utc).isoformat()}
    ok(api.post("/api/complaints/", json={**body, "otp_token": "forged"}, headers=citizen_headers_for_phone("9876543210", session_factory=SessionLocal)), 401)
    code = ok(api.post("/api/otp/send", json={"phone": "9876543210"}))["dev_code"]
    ok(api.post("/api/otp/verify", json={"phone": "9876543210", "code": "000000" if code != "000000" else "111111"}), 400)
    token = ok(api.post("/api/otp/verify", json={"phone": "9876543210", "code": code}))["otp_token"]
    made = ok(api.post("/api/complaints/", json={**body, "otp_token": token}, headers=citizen_headers_for_phone("9876543210", session_factory=SessionLocal)))
    ref, proof = made["ref"], {"complaint_id": made["ref"], "tracking_code": made["tracking_code"]}
    assert ref == "GRV-1001"
    assert ok(api.get("/api/public/complaints")) == []
    ok(api.post("/api/complaints/track", json={"complaint_id": ref, "tracking_code": "wrong"}), 404)

    oid = next(u["id"] for u in ok(api.get("/api/admin/users", headers=admin)) if u["login_id"] == "OFF1")
    # AI-first intake validates non-sensitive complaints directly to Verified.
    assert ok(api.get(f"/api/staff/complaints/{ref}", headers=admin))["status"] == "Verified"
    ok(api.post(f"/api/verifier/{ref}/inspect", json={"result": "genuine", "text": "seen it"}, headers=off), 403)
    # Normal complaints are hidden from the verifier until Admin explicitly escalates them.
    ok(api.post(f"/api/verifier/{ref}/inspect", json={"result": "genuine", "text": "seen it"}, headers=ver), 403)
    ok(api.post(f"/api/admin/complaints/{ref}/decide", json={"action": "escalate_verification", "text": "Verify leak on site"}, headers=admin))
    ok(api.post(f"/api/verifier/{ref}/inspect", json={"result": "not_found", "text": "not seen today"}, headers=ver))
    assert ok(api.get(f"/api/staff/complaints/{ref}", headers=ver))["status"] == "Pending Verification"
    ok(api.post(f"/api/verifier/{ref}/inspect", json={"result": "genuine", "text": "leak confirmed"}, headers=ver))
    ok(api.post(f"/api/admin/complaints/{ref}/assign", json={"officer_id": oid}, headers=admin))
    assert ok(api.get("/api/staff/complaints", headers=other)) == []
    ok(api.get(f"/api/staff/complaints/{ref}", headers=other), 404)

    for who in (off, ver):  # only the Main Admin controls visibility
        ok(api.post("/api/admin/visibility", json={"ids": [1], "visible": True}, headers=who), 403)

    ok(api.post(f"/api/officer/{ref}/start", headers=off))
    ok(api.post(f"/api/officer/{ref}/submit", json={"text": "fixed pipe"}, headers=off), 409)  # no photo
    form = {"latitude": 19.1501, "longitude": 77.3101, "accuracy": 10, "captured_at": datetime.now(timezone.utc).isoformat()}
    assert ok(api.post(f"/api/officer/{ref}/evidence", data=form, files={"photo": jpg("red")}, headers=off))["flags"] == []
    ok(api.post(f"/api/officer/{ref}/evidence", data=form, files={"photo": jpg("red")}, headers=off), 409)  # reused photo
    ok(api.post(f"/api/officer/{ref}/submit", json={"text": "Sealed leaking water pipe joint"}, headers=off))
    # Escalate so independent verifier exercises rejection -> rework -> re-verify flow.
    ok(api.post(f"/api/admin/complaints/{ref}/decide", json={"action": "escalate_verification", "text": "Verify pipe repair on site"}, headers=admin))
    ok(api.post(f"/api/verifier/{ref}/review", json={"approve": False, "text": "still leaking"}, headers=ver))
    ok(api.post(f"/api/officer/{ref}/submit", json={"text": "fixed again"}, headers=off), 409)  # needs a new photo
    far = {**form, "latitude": 19.2}
    assert "gps_mismatch" in ok(api.post(f"/api/officer/{ref}/evidence", data=far, files={"photo": jpg("blue")}, headers=off))["flags"]
    ok(api.post(f"/api/officer/{ref}/submit", json={"text": "Replaced leaking water pipe valve"}, headers=off))
    ok(api.post(f"/api/admin/complaints/{ref}/decide", json={"action": "escalate_verification", "text": "Re-check valve replacement on site"}, headers=admin))
    ok(api.post(f"/api/verifier/{ref}/review", json={"approve": True, "quality": 4, "text": "leak stopped"}, headers=ver))
    assert ok(api.get(f"/api/staff/complaints/{ref}", headers=admin))["status"] == "Pending Admin Approval"
    # Only Main Admin may give final approval to reach Resolved.
    ok(api.post(f"/api/admin/complaints/{ref}/decide", json={"action": "final_approve", "text": "unauthorized attempt"}, headers=ver), 403)
    ok(api.post(f"/api/admin/complaints/{ref}/decide", json={"action": "final_approve", "text": "unauthorized attempt"}, headers=off), 403)
    # Gap 2: public_photos is never persisted before Resolved.
    ok(api.post("/api/admin/visibility", json={"ids": [1], "visible": True, "public_photos": True, "public_note": "Pending check"}, headers=admin))
    assert ok(api.get(f"/api/staff/complaints/{ref}", headers=admin))["public_photos"] is False
    ok(api.post(f"/api/admin/complaints/{ref}/decide", json={"action": "final_approve", "text": "Final admin approval granted"}, headers=admin))
    assert ok(api.get(f"/api/staff/complaints/{ref}", headers=admin))["status"] == "Resolved"

    ok(api.post("/api/admin/visibility", json={"ids": [1], "visible": True, "public_photos": True, "public_note": "Pipe replaced"}, headers=admin))
    pub = ok(api.get("/api/public/complaints"))[0]
    assert set(pub) == {"ref", "category", "subcategory", "area", "status", "created_at", "resolved_at", "note", "photos"}
    assert api.get(f"/api/public/photos/{pub['photos'][-1]['id']}").status_code == 200
    ok(api.post("/api/complaints/feedback", json={**proof, "rating": 5}))
    row = next(r for r in ok(api.get("/api/staff/leaderboard", headers=admin)) if r["login_id"] == "OFF1")
    assert row["verified"] == 1 and row["rejected"] == 1 and row["eligible"]
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    ok(api.post("/api/admin/rewards/approve", json={"month": month, "officer_id": oid}, headers=admin))
    ok(api.post("/api/admin/rewards/approve", json={"month": month, "officer_id": oid}, headers=admin), 409)

    ok(api.post("/api/complaints/reopen", json={**proof, "reason": "leaking again"}))
    assert next(r for r in ok(api.get("/api/staff/leaderboard", headers=admin)) if r["login_id"] == "OFF1")["verified"] == 0
    assert api.get(f"/api/public/photos/{pub['photos'][-1]['id']}").status_code == 404
    for lang in ("en", "hi", "mr"):
        assert ref in ok(api.post("/api/ai/staff", json={"question": f"status {ref}", "language": lang}, headers=admin))["answer"]
    assert ref in ok(api.post("/api/ai/citizen", json={"question": "status", "language": "hi", **proof}))["answer"]
    ok(api.get("/api/admin/analytics", headers=admin))
    assert ok(api.get("/api/admin/audit", headers=admin))
