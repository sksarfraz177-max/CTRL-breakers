"""Regression tests for public photo serving, UPLOAD_DIR resolution, and privacy guards."""
import atexit
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

_import_tmp = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/pub_photo_import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ["DEV_OTP"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-public-photos")
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from config import BACKEND_DIR  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, Evidence  # noqa: E402
from services import evidence  # noqa: E402


def _jpeg_bytes(color: str = "teal") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), color).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(evidence, "ROOT", uploads)
    engine = create_engine(f"sqlite:///{tmp_path}/pub_photo.db", connect_args={"check_same_thread": False})
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    had_prev = database.get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(database.get_db)
    try:
        database.Base.metadata.create_all(bind=engine)
        app.dependency_overrides[database.get_db] = override_get_db
        with TestClient(app) as client:
            yield client, Session, uploads
    finally:
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        engine.dispose()


def _seed_photo(db, uploads: Path, *, kind: str = "after", write_file: bool = True, **c_kwargs) -> int:
    defaults = dict(
        title="Resolved pipe leak",
        description="Pipe repaired completely.",
        language="en",
        category="water",
        department="Water Supply",
        status="Resolved",
        area="Ward 4",
        visible=True,
        public_photos=True,
        sensitive=False,
        human_reviewed=False,
    )
    defaults.update(c_kwargs)
    c = Complaint(**defaults)
    db.add(c)
    db.flush()
    rel = f"GRV-{1000 + c.id}/sample_{c.id}_{kind}"
    if write_file:
        target = uploads / f"{rel}.public.jpg"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_jpeg_bytes())
    ev = Evidence(complaint_id=c.id, kind=kind, path=rel, sha256=f"sha_{c.id}_{kind}", flags=[])
    db.add(ev)
    db.commit()
    return ev.id


def test_relative_upload_dir_resolves_against_backend_dir(monkeypatch):
    monkeypatch.setenv("UPLOAD_DIR", "demo_uploads_judges")
    assert evidence._resolve_upload_root() == BACKEND_DIR / "demo_uploads_judges"

    monkeypatch.delenv("UPLOAD_DIR", raising=False)
    assert evidence._resolve_upload_root() == BACKEND_DIR / "uploads"


def test_valid_public_photo_served_with_safe_headers(env):
    client, Session, uploads = env
    db = Session()
    ev_id = _seed_photo(db, uploads, kind="after")
    db.close()

    res = client.get(f"/api/public/photos/{ev_id}")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.content.startswith(b"\xff\xd8\xff")


def test_missing_file_returns_404(env):
    client, Session, uploads = env
    db = Session()
    ev_id = _seed_photo(db, uploads, kind="after", write_file=False)
    db.close()
    assert client.get(f"/api/public/photos/{ev_id}").status_code == 404


@pytest.mark.parametrize("label,kwargs", [
    ("hidden", {"visible": False}),
    ("public_photos_disabled", {"public_photos": False}),
    ("not_resolved_in_progress", {"status": "In Progress"}),
    ("not_resolved_pending_admin", {"status": "Pending Admin Approval"}),
    ("sensitive_unreviewed", {"sensitive": True, "human_reviewed": False}),
    ("false_report", {"verification_result": "false_report"}),
    ("private_inspection_kind", {"kind": "inspection"}),
])
def test_private_unauthorized_and_non_public_photos_return_404(env, label, kwargs):
    client, Session, uploads = env
    db = Session()
    ev_id = _seed_photo(db, uploads, **kwargs)
    db.close()
    assert client.get(f"/api/public/photos/{ev_id}").status_code == 404, label
