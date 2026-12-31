"""Phase 8 regression test: verifier review handles missing officer_id safely."""
import atexit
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

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from database import get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, User  # noqa: E402
from security import _hits, hash_password  # noqa: E402


def test_verifier_review_handles_missing_officer_safely(tmp_path):
    _hits.clear()
    db_file = tmp_path / "p8.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=eng)
    orig_engine = database.engine
    database.engine = eng
    try:
        database.init_db()
        db = Session()
        try:
            db.add(User(login_id="P8_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11")))
            c_app = Complaint(
                title="Orphan approve",
                description="Complaint awaiting review with missing officer_id",
                category="water",
                subcategory="leakage",
                department="Water Supply",
                status="Resolution Under Verification",
                area="Ward 1",
                officer_id=None,
                sensitive=True,
                human_reviewed=True,
                visible=False,
            )
            c_rej = Complaint(
                title="Orphan reject",
                description="Complaint awaiting review reject with missing officer_id",
                category="water",
                subcategory="leakage",
                department="Water Supply",
                status="Resolution Under Verification",
                area="Ward 1",
                officer_id=None,
                sensitive=True,
                human_reviewed=True,
                visible=False,
            )
            db.add_all([c_app, c_rej])
            db.commit()
            aid, rid = c_app.id, c_rej.id
        finally:
            db.close()

        def _override():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = _override
        with TestClient(app) as client:
            tok = client.post("/api/auth/login", json={"login_id": "P8_VER", "password": "VerPass!11"}).json()["token"]
            hdr = {"Authorization": f"Bearer {tok}"}

            r_ok = client.post(
                f"/api/verifier/GRV-{1000 + aid}/review",
                json={"approve": True, "quality": 4, "text": "Approved cleanly."},
                headers=hdr,
            )
            assert r_ok.status_code == 200, r_ok.text

            r_rej = client.post(
                f"/api/verifier/GRV-{1000 + rid}/review",
                json={"approve": False, "text": "Insufficient evidence."},
                headers=hdr,
            )
            assert r_rej.status_code == 200, r_rej.text

        db = Session()
        try:
            assert db.get(Complaint, aid).status == "Pending Admin Approval"
            assert db.get(Complaint, rid).status == "In Progress"
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()
        database.engine = orig_engine
        eng.dispose()
