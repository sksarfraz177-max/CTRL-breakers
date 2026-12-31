"""Phase 4 regression tests: Verifier read-only redaction on unreviewed sensitive complaints.

Guarantees that before Main Admin completes mandatory human review:
- Verifiers still see the case stub in queue/detail (preserving blocked-pending-review UI).
- Raw description, title, phone, area, street, landmark, ward, address, GPS, ai_trace,
  reports, evidence metadata, and feedback are strictly withheld from verifiers.
- Verifiers get HTTP 404 on unreviewed sensitive staff photos and coordination tasks.
- Verifiers cannot extract sensitive details through /api/ai/staff.
- Main Admin retains full visibility, and Admin review_ok restores verifier access.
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

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, Evidence, Feedback, Report, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services.workflow import ref  # noqa: E402


def test_verifier_cannot_read_unreviewed_sensitive_pii_photos_tasks_or_assistant(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/p4.db", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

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
        database.Base.metadata.create_all(bind=eng)
        app.dependency_overrides[database.get_db] = override_get_db
        db = Session()
        try:
            adm = User(login_id="P4_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1"))
            ver = User(login_id="P4_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11"))
            db.add_all([adm, ver])
            db.flush()

            c = Complaint(
                title="SECRET_HARASSMENT_TITLE",
                description="SECRET_BRIBE_AND_THREAT_TEXT",
                language="en",
                category="other",
                subcategory="general",
                department="General Administration",
                status="Pending Verification",
                phone="9876543210",
                area="SecretArea",
                street="SecretStreet",
                landmark="SecretLandmark",
                ward="Ward 99",
                address="Flat 404 Secret Building",
                latitude=18.5204,
                longitude=73.8567,
                urgency="high",
                sensitive=True,
                human_reviewed=False,
                ai_trace=[{"agent": "safety", "out": {"secret": "leak"}}],
                created_at=now() - timedelta(hours=1),
                sla_due=now() + timedelta(hours=23),
            )
            db.add(c)
            db.flush()
            ev = Evidence(
                complaint_id=c.id,
                kind="citizen",
                path=f"{tmp_path}/fake_ev",
                sha256="a" * 64,
                latitude=18.5204,
                longitude=73.8567,
                location_text="SecretPlace",
            )
            rep = Report(complaint_id=c.id, kind="progress", text="SECRET_REPORT_TEXT")
            fb = Feedback(complaint_id=c.id, rating=1, comment="SECRET_FEEDBACK_TEXT")
            db.add_all([ev, rep, fb])
            db.commit()
            cref, ev_id = ref(c), ev.id
        finally:
            db.close()

        with TestClient(app) as client:
            adm_h = {"Authorization": f"Bearer {client.post('/api/auth/login', json={'login_id': 'P4_ADM', 'password': 'AdminPass!1'}).json()['token']}"}
            ver_h = {"Authorization": f"Bearer {client.post('/api/auth/login', json={'login_id': 'P4_VER', 'password': 'VerPass!11'}).json()['token']}"}

            # 1. Queue returns safe redacted stub for verifier.
            q_ver = client.get("/api/staff/complaints", headers=ver_h).json()
            assert len(q_ver) == 1
            row = q_ver[0]
            assert row["ref"] == cref and row["sensitive"] is True and row["human_reviewed"] is False
            assert row["title"] != "SECRET_HARASSMENT_TITLE"
            assert row["description"] == "" and row["phone"] == "" and row["area"] == ""
            assert row["address"] is None and row["latitude"] is None and row["ai_trace"] is None

            # 2. Detail returns safe redacted stub with empty nested collections.
            d_ver = client.get(f"/api/staff/complaints/{cref}", headers=ver_h)
            assert d_ver.status_code == 200
            body = d_ver.json()
            assert "SECRET_" not in str(body)
            assert body["history"] == [] and body["reports"] == [] and body["evidence"] == [] and body["feedback"] is None

            # 3. Staff photos & coordination tasks return 404 for verifier before human review.
            assert client.get(f"/api/staff/photos/{ev_id}", headers=ver_h).status_code == 404
            assert client.get(f"/api/staff/complaints/{cref}/tasks", headers=ver_h).status_code == 404

            # 4. Staff assistant returns ref/status only — refuses to leak sensitive title/area/draft to verifier.
            ai_ver = client.post("/api/ai/staff", json={"question": f"draft report for {cref}", "language": "en"}, headers=ver_h)
            assert ai_ver.status_code == 200
            assert cref in ai_ver.json()["answer"]
            assert "SECRET_" not in ai_ver.json()["answer"]

            # 5. Admin retains full access.
            d_adm = client.get(f"/api/staff/complaints/{cref}", headers=adm_h).json()
            assert d_adm["title"] == "SECRET_HARASSMENT_TITLE"
            assert d_adm["description"] == "SECRET_BRIBE_AND_THREAT_TEXT"

            # 6. After Admin completes human review, verifier regains authorized read access.
            r_ok = client.post(f"/api/admin/complaints/{cref}/decide", json={"action": "review_ok", "text": "Cleared by admin"}, headers=adm_h)
            assert r_ok.status_code == 200
            d_after = client.get(f"/api/staff/complaints/{cref}", headers=ver_h).json()
            assert d_after["title"] == "SECRET_HARASSMENT_TITLE"
            assert d_after["human_reviewed"] is True
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        eng.dispose()
