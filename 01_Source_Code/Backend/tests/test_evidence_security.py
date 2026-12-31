"""Security regression tests for evidence upload integrity, storage safety, and file serving."""
import atexit
import io
import os
import shutil
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

_import_tmp = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("GEMINI_API_KEY", "")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import OperationalError, SQLAlchemyError  # noqa: E402
from sqlalchemy.orm import Session as OrmSession, sessionmaker  # noqa: E402
from starlette.datastructures import Headers, UploadFile  # noqa: E402

import database  # noqa: E402
from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, Evidence, EvidenceClaim, PriorityAssessment, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import evidence  # noqa: E402
from services.workflow import ref  # noqa: E402


def _make_image_bytes(fmt="JPEG", size=(640, 480), color="navy") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def _upload_obj(data: bytes, filename="photo.jpg", content_type="image/jpeg") -> UploadFile:
    return UploadFile(filename=filename, file=io.BytesIO(data), headers=Headers({"content-type": content_type}))


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/ev_sec.db", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    had_prev = get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(get_db)
    monkeypatch.setattr(evidence, "ROOT", tmp_path / "uploads")
    _hits.clear()
    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        db = TestingSession()
        try:
            off1 = User(login_id="ES_OFF1", name="Off 1", role="officer", department="Water Supply",
                        password_hash=hash_password("password123"))
            off2 = User(login_id="ES_OFF2", name="Off 2", role="officer", department="Water Supply",
                        password_hash=hash_password("password123"))
            ver = User(login_id="ES_VER", name="Ver", role="verifier",
                       password_hash=hash_password("password123"))
            adm = User(login_id="ES_ADM", name="Adm", role="admin",
                       password_hash=hash_password("password123"))
            db.add_all([off1, off2, ver, adm])
            db.flush()
            c = Complaint(
                title="Pipe issue",
                description="Water leakage near main chowk",
                language="en",
                category="water",
                subcategory="leakage",
                department="Water Supply",
                status="In Progress",
                area="Ward 2",
                latitude=19.15,
                longitude=77.31,
                officer_id=off1.id,
                created_at=now() - timedelta(hours=1),
                sla_due=now() + timedelta(hours=47),
            )
            db.add(c)
            db.commit()
            info = {"cid": c.id, "ref": ref(c), "off1_id": off1.id}
        finally:
            db.close()

        with TestClient(app) as client:
            tokens = {}
            for key, lid in (("off1", "ES_OFF1"), ("off2", "ES_OFF2"), ("ver", "ES_VER"), ("adm", "ES_ADM")):
                r = client.post("/api/auth/login", json={"login_id": lid, "password": "password123"})
                assert r.status_code == 200, r.text
                tokens[key] = {"Authorization": f"Bearer {r.json()['token']}"}
            yield client, tokens, info, TestingSession, tmp_path / "uploads"
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_non_image_svg_pdf_empty_and_gif_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    gif_buf = io.BytesIO()
    Image.new("RGB", (64, 64), "red").save(gif_buf, format="GIF")
    bad_payloads = [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"<html><body>not an image</body></html>",
        b"%PDF-1.7\nfake pdf",
        b"\xff\xd8\xff\xe0truncated-jpeg",
        gif_buf.getvalue(),
    ]
    for raw in bad_payloads:
        with pytest.raises(HTTPException) as exc:
            evidence.read_image(_upload_obj(raw, filename="fake.jpg", content_type="image/jpeg"))
        assert exc.value.status_code == 400
        assert exc.value.detail == "invalid_image"


def test_oversized_and_excessive_dimension_images_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    oversized = b"\x00" * (evidence.MAX_BYTES + 1)
    with pytest.raises(HTTPException) as exc:
        evidence.read_image(_upload_obj(oversized))
    assert exc.value.status_code == 413
    assert exc.value.detail == "file_too_large"

    monkeypatch.setattr(evidence, "MAX_DIMENSION", 100)
    wide = _make_image_bytes("PNG", size=(120, 40), color="green")
    with pytest.raises(HTTPException) as exc_dim:
        evidence.read_image(_upload_obj(wide, filename="wide.png", content_type="image/png"))
    assert exc_dim.value.status_code == 400
    assert exc_dim.value.detail == "invalid_image"


def test_traversal_filename_and_spoofed_mime_ignored_and_png_reencoded(env):
    client, tokens, info, TestingSession, uploads = env
    png_bytes = _make_image_bytes("PNG", size=(640, 480), color="teal")
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    r = client.post(
        f"/api/officer/{info['ref']}/evidence",
        data=form,
        files={"photo": ("../../evil.php.exe", png_bytes, "text/html")},
        headers=tokens["off1"],
    )
    assert r.status_code == 200, r.text

    db = TestingSession()
    try:
        ev = db.query(Evidence).filter_by(complaint_id=info["cid"]).one()
        ev_path = Path(ev.path).resolve()
        assert ev_path.is_relative_to(uploads.resolve())
        assert "evil" not in ev.path
        assert ".php" not in ev.path
        for suffix in (".orig", ".jpg", ".public.jpg"):
            assert Path(f"{ev.path}{suffix}").is_file()
        with Image.open(f"{ev.path}.jpg") as img:
            assert img.format == "JPEG"
            assert not img.getexif()
    finally:
        db.close()


def test_duplicate_officer_evidence_writes_no_orphan_files(env):
    client, tokens, info, _, uploads = env
    raw = _make_image_bytes("JPEG", color="crimson")
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    first = client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                        files={"photo": ("a.jpg", raw, "image/jpeg")}, headers=tokens["off1"])
    assert first.status_code == 200, first.text
    folder = uploads / info["ref"]
    before_files = sorted(p.name for p in folder.iterdir())
    assert len(before_files) == 3

    dup = client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                      files={"photo": ("b.jpg", raw, "image/jpeg")}, headers=tokens["off1"])
    assert dup.status_code == 409
    assert dup.json()["detail"] == "duplicate_photo"
    after_files = sorted(p.name for p in folder.iterdir())
    assert after_files == before_files


def _fail_commit_on_evidence(monkeypatch):
    """Raise SQLAlchemyError on commit() if an Evidence row was added in this tx, even after flush()."""
    real_add = OrmSession.add
    real_commit = OrmSession.commit
    real_rollback = OrmSession.rollback
    pending_sessions: set[int] = set()

    def tracked_add(self, instance, _warn=True):
        if isinstance(instance, Evidence):
            pending_sessions.add(id(self))
        return real_add(self, instance, _warn=_warn)

    def tracked_rollback(self):
        pending_sessions.discard(id(self))
        return real_rollback(self)

    def fail_commit(self):
        if id(self) in pending_sessions or any(isinstance(obj, Evidence) for obj in self.new):
            pending_sessions.discard(id(self))
            raise SQLAlchemyError("simulated commit failure")
        return real_commit(self)

    monkeypatch.setattr(OrmSession, "add", tracked_add)
    monkeypatch.setattr(OrmSession, "rollback", tracked_rollback)
    monkeypatch.setattr(OrmSession, "commit", fail_commit)
    return real_commit


def test_db_commit_failure_cleans_up_new_evidence_files(monkeypatch, env):
    client, tokens, info, TestingSession, uploads = env
    raw = _make_image_bytes("JPEG", color="olive")
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    db_before = TestingSession()
    try:
        pa_before = db_before.query(PriorityAssessment).filter_by(complaint_id=info["cid"]).count()
    finally:
        db_before.close()

    _fail_commit_on_evidence(monkeypatch)
    with pytest.raises(SQLAlchemyError):
        client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                    files={"photo": ("fail.jpg", raw, "image/jpeg")}, headers=tokens["off1"])
    folder = uploads / info["ref"]
    assert not folder.exists() or list(folder.iterdir()) == []
    db_after = TestingSession()
    try:
        assert db_after.query(Evidence).filter_by(complaint_id=info["cid"]).count() == 0
        assert db_after.query(EvidenceClaim).count() == 0
        assert db_after.query(PriorityAssessment).filter_by(complaint_id=info["cid"]).count() == pa_before
    finally:
        db_after.close()


def test_resolve_evidence_file_blocks_traversal_orig_missing_and_symlinks(monkeypatch, tmp_path):
    root = tmp_path / "uploads"
    root.mkdir()
    monkeypatch.setattr(evidence, "ROOT", root)
    outside = tmp_path / "secret"
    outside.write_bytes(b"top-secret")
    Path(f"{outside}.jpg").write_bytes(b"top-secret")

    valid_base = root / "GRV-1001" / "abc"
    valid_base.parent.mkdir(parents=True)
    Path(f"{valid_base}.orig").write_bytes(b"orig")
    Path(f"{valid_base}.jpg").write_bytes(b"staff")
    Path(f"{valid_base}.public.jpg").write_bytes(b"pub")

    assert evidence.resolve_evidence_file(str(valid_base), ".jpg") == Path(f"{valid_base}.jpg").resolve()
    assert evidence.resolve_evidence_file(str(valid_base), ".public.jpg") == Path(f"{valid_base}.public.jpg").resolve()

    for bad_prefix, bad_suffix in (
        (str(valid_base), ".orig"),
        (str(outside), ".jpg"),
        (str(root / ".." / "secret"), ".jpg"),
        (str(valid_base) + "\x00evil", ".jpg"),
        (str(root / "GRV-1001" / "missing"), ".jpg"),
        (None, ".jpg"),
    ):
        with pytest.raises(HTTPException) as exc:
            evidence.resolve_evidence_file(bad_prefix, bad_suffix)
        assert exc.value.status_code == 404

    link_base = root / "GRV-1001" / "link"
    try:
        os.symlink(f"{outside}.jpg", f"{link_base}.jpg")
    except (OSError, NotImplementedError):
        return  # Windows without symlink privilege
    with pytest.raises(HTTPException) as exc_link:
        evidence.resolve_evidence_file(str(link_base), ".jpg")
    assert exc_link.value.status_code == 404


def test_photo_endpoints_enforce_auth_separation_and_safe_headers(env):
    client, tokens, info, TestingSession, _ = env
    db = TestingSession()
    c = db.get(Complaint, info["cid"])
    c.sensitive = True
    c.human_reviewed = True
    db.commit()
    db.close()
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    assert client.post(
        f"/api/officer/{info['ref']}/evidence",
        data=form,
        files={"photo": ("ok.jpg", _make_image_bytes(color="purple"), "image/jpeg")},
        headers=tokens["off1"],
    ).status_code == 200

    # Verifier rejects out-of-range GPS and negative accuracy.
    bad_geo = client.post(
        f"/api/verifier/{info['ref']}/photo",
        data={**form, "latitude": 120},
        files={"photo": ("v.jpg", _make_image_bytes(color="gray"), "image/jpeg")},
        headers=tokens["ver"],
    )
    assert bad_geo.status_code == 422
    bad_acc = client.post(
        f"/api/verifier/{info['ref']}/photo",
        data={**form, "accuracy": -5},
        files={"photo": ("v.jpg", _make_image_bytes(color="gray"), "image/jpeg")},
        headers=tokens["ver"],
    )
    assert bad_acc.status_code == 422

    # Verifier cannot upload inspection photo while complaint is still In Progress (Gap 2).
    assert client.post(
        f"/api/verifier/{info['ref']}/photo",
        data=form,
        files={"photo": ("v_early.jpg", _make_image_bytes(color="orange"), "image/jpeg")},
        headers=tokens["ver"],
    ).status_code == 409

    # Move complaint to Resolution Under Verification, then upload valid inspection photo.
    assert client.post(
        f"/api/officer/{info['ref']}/submit",
        json={"text": "Completed pipe repair"},
        headers=tokens["off1"],
    ).status_code == 200

    # Valid inspection photo must never be publicly served.
    assert client.post(
        f"/api/verifier/{info['ref']}/photo",
        data=form,
        files={"photo": ("v.jpg", _make_image_bytes(color="orange"), "image/jpeg")},
        headers=tokens["ver"],
    ).status_code == 200

    db = TestingSession()
    try:
        ev_after = db.query(Evidence).filter_by(complaint_id=info["cid"], kind="after").one()
        ev_insp = db.query(Evidence).filter_by(complaint_id=info["cid"], kind="inspection").one()
        c = db.get(Complaint, info["cid"])
        c.status = "Resolved"
        c.visible = True
        c.public_photos = True
        db.commit()
        after_id, insp_id = ev_after.id, ev_insp.id
    finally:
        db.close()

    # Other officer cannot access assigned officer's staff evidence.
    assert client.get(f"/api/staff/photos/{after_id}", headers=tokens["off2"]).status_code == 404

    # Authorized officer receives strict no-store and inline filename headers.
    r_staff = client.get(f"/api/staff/photos/{after_id}", headers=tokens["off1"])
    assert r_staff.status_code == 200
    assert r_staff.headers["cache-control"] == "private, no-store"
    assert r_staff.headers["content-disposition"] == 'inline; filename="evidence.jpg"'
    assert r_staff.headers["x-content-type-options"] == "nosniff"

    # Public endpoint serves resolved visible photo with safe headers and blocks inspection photos.
    r_pub = client.get(f"/api/public/photos/{after_id}")
    assert r_pub.status_code == 200
    assert r_pub.headers["cache-control"] == "no-store"
    assert r_pub.headers["content-disposition"] == 'inline; filename="evidence.jpg"'
    assert r_pub.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"/api/public/photos/{insp_id}").status_code == 404

    # Unreviewed sensitive complaint blocks officer access to staff photo as well.
    db = TestingSession()
    try:
        c = db.get(Complaint, info["cid"])
        c.sensitive = True
        c.human_reviewed = False
        db.commit()
    finally:
        db.close()
    assert client.get(f"/api/staff/photos/{after_id}", headers=tokens["off1"]).status_code == 404
    assert client.get(f"/api/public/photos/{after_id}").status_code == 404


def test_write_exclusive_and_invalid_kind_and_metres_domain(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    target = tmp_path / "immutable.orig"
    evidence._write_exclusive(target, lambda fh: fh.write(b"first"))
    with pytest.raises(FileExistsError):
        evidence._write_exclusive(target, lambda fh: fh.write(b"overwrite"))
    assert target.read_bytes() == b"first"

    c = Complaint(id=1, title="t", description="d" * 15, area="W1")
    with pytest.raises(ValueError):
        evidence.save(_upload_obj(_make_image_bytes()), c, "invalid_kind")

    dist = evidence.metres(0.0, 0.0, 0.0, 180.0)
    assert dist > 0


def test_non_finite_gps_and_accuracy_rejected(env):
    client, tokens, info, _, _ = env
    raw = _make_image_bytes("JPEG", color="navy")
    base = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    for bad_acc in ("inf", "-inf", "nan"):
        r_off = client.post(f"/api/officer/{info['ref']}/evidence", data={**base, "accuracy": bad_acc},
                            files={"photo": ("a.jpg", raw, "image/jpeg")}, headers=tokens["off1"])
        assert r_off.status_code == 422, (bad_acc, r_off.text)
        r_ver = client.post(f"/api/verifier/{info['ref']}/photo", data={**base, "accuracy": bad_acc},
                            files={"photo": ("v.jpg", raw, "image/jpeg")}, headers=tokens["ver"])
        assert r_ver.status_code == 422, (bad_acc, r_ver.text)

    for bad_field, bad_val in (("latitude", "nan"), ("latitude", "inf"), ("longitude", "-inf")):
        r_bad = client.post(f"/api/officer/{info['ref']}/evidence", data={**base, bad_field: bad_val},
                            files={"photo": ("a.jpg", raw, "image/jpeg")}, headers=tokens["off1"])
        assert r_bad.status_code == 422

    # Direct evidence.save() also rejects non-finite GPS values.
    c = Complaint(id=info["cid"], title="t", description="d" * 15, area="W1", latitude=19.15, longitude=77.31)
    for lat, lng, acc in (
        (float("nan"), 77.31, 10),
        (19.15, float("inf"), 10),
        (19.15, 77.31, float("inf")),
        (19.15, 77.31, float("-inf")),
        (19.15, 77.31, float("nan")),
    ):
        with pytest.raises(HTTPException) as exc:
            evidence.save(_upload_obj(raw), c, "after", lat=lat, lng=lng, accuracy=acc)
        assert exc.value.status_code == 400
        assert exc.value.detail == "invalid_gps"


def test_concurrent_identical_officer_uploads(env):
    client, tokens, info, TestingSession, uploads = env
    raw = _make_image_bytes("JPEG", color="indigo")
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    workers = 4
    barrier = threading.Barrier(workers)

    def send(_):
        with TestClient(app) as tc:
            barrier.wait(timeout=5)
            return tc.post(
                f"/api/officer/{info['ref']}/evidence",
                data=form,
                files={"photo": ("dup.jpg", raw, "image/jpeg")},
                headers=tokens["off1"],
            )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        responses = list(pool.map(send, range(workers)))

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200] + [409] * (workers - 1), [(r.status_code, r.text) for r in responses]
    for r in responses:
        if r.status_code == 409:
            assert r.json()["detail"] == "duplicate_photo"

    db = TestingSession()
    try:
        assert db.query(Evidence).filter_by(complaint_id=info["cid"]).count() == 1
        assert db.query(EvidenceClaim).count() == 1
    finally:
        db.close()

    folder = uploads / info["ref"]
    assert len(list(folder.iterdir())) == 3


def test_symlinked_evidence_folder_rejected(monkeypatch, tmp_path):
    root = tmp_path / "uploads"
    root.mkdir()
    decoy = root / "decoy_inside_root"
    decoy.mkdir()
    monkeypatch.setattr(evidence, "ROOT", root)
    link_folder = root / "GRV-1001"
    try:
        os.symlink(decoy, link_folder, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation not permitted on this platform")

    c = Complaint(id=1, title="t", description="d" * 15, area="W1", latitude=19.15, longitude=77.31)
    with pytest.raises(HTTPException) as exc:
        evidence.save(_upload_obj(_make_image_bytes()), c, "citizen")
    assert exc.value.status_code == 400
    assert exc.value.detail == "invalid_path"
    assert list(decoy.iterdir()) == []


def test_existing_evidence_survives_failed_later_upload(monkeypatch, env):
    client, tokens, info, TestingSession, uploads = env
    raw_a = _make_image_bytes("JPEG", color="forestgreen")
    raw_b = _make_image_bytes("JPEG", color="maroon")
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    r_a = client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                      files={"photo": ("a.jpg", raw_a, "image/jpeg")}, headers=tokens["off1"])
    assert r_a.status_code == 200, r_a.text

    folder = uploads / info["ref"]
    existing_snapshot = {p.name: p.read_bytes() for p in folder.iterdir()}
    assert len(existing_snapshot) == 3

    db_before = TestingSession()
    try:
        pa_before = db_before.query(PriorityAssessment).filter_by(complaint_id=info["cid"]).count()
    finally:
        db_before.close()

    real_commit = _fail_commit_on_evidence(monkeypatch)
    with pytest.raises(SQLAlchemyError):
        client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                    files={"photo": ("b.jpg", raw_b, "image/jpeg")}, headers=tokens["off1"])

    # Pre-existing evidence files and DB row survive untouched; zero orphan files from failed upload.
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == existing_snapshot
    db = TestingSession()
    try:
        assert db.query(Evidence).filter_by(complaint_id=info["cid"]).count() == 1
        assert db.query(EvidenceClaim).count() == 1
        assert db.query(PriorityAssessment).filter_by(complaint_id=info["cid"]).count() == pa_before
    finally:
        db.close()

    # Because EvidenceClaim rolled back, retrying photo B succeeds after DB recovers.
    monkeypatch.setattr(OrmSession, "commit", real_commit)
    r_b = client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                      files={"photo": ("b.jpg", raw_b, "image/jpeg")}, headers=tokens["off1"])
    assert r_b.status_code == 200, r_b.text
    assert len(list(folder.iterdir())) == 6


def test_max_pixels_boundary_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    monkeypatch.setattr(evidence, "MAX_PIXELS", 10_000)

    exact = _make_image_bytes("PNG", size=(100, 100), color="blue")
    data, img = evidence.read_image(_upload_obj(exact, filename="ok.png", content_type="image/png"))
    assert data == exact
    assert img.size == (100, 100)

    over = _make_image_bytes("PNG", size=(101, 100), color="blue")
    with pytest.raises(HTTPException) as exc:
        evidence.read_image(_upload_obj(over, filename="over.png", content_type="image/png"))
    assert exc.value.status_code == 400
    assert exc.value.detail == "invalid_image"


def test_jpeg_exif_metadata_stripped_on_reencode(env):
    client, tokens, info, TestingSession, _ = env
    src = Image.new("RGB", (640, 480), "olive")
    exif = src.getexif()
    exif[274] = 1
    exif[305] = "SecretCamera 1.0"
    buf = io.BytesIO()
    src.save(buf, format="JPEG", exif=exif.tobytes())
    raw_with_exif = buf.getvalue()
    assert b"SecretCamera" in raw_with_exif

    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    r = client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                    files={"photo": ("exif.jpg", raw_with_exif, "image/jpeg")}, headers=tokens["off1"])
    assert r.status_code == 200, r.text

    db = TestingSession()
    try:
        ev = db.query(Evidence).filter_by(complaint_id=info["cid"]).one()
        for suffix in (".jpg", ".public.jpg"):
            out = Path(f"{ev.path}{suffix}")
            assert b"SecretCamera" not in out.read_bytes()
            with Image.open(out) as served:
                assert not served.getexif()
    finally:
        db.close()


def test_public_photo_denied_for_reopened_invisible_and_disabled_public_photos(env):
    client, tokens, info, TestingSession, _ = env
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    assert client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                       files={"photo": ("p.jpg", _make_image_bytes(color="teal"), "image/jpeg")},
                       headers=tokens["off1"]).status_code == 200
    db = TestingSession()
    try:
        eid = db.query(Evidence).filter_by(complaint_id=info["cid"]).one().id
        for status, visible, pub_photos, expected in (
            ("Resolved", True, True, 200),
            ("Reopened", True, True, 404),
            ("Resolved", False, True, 404),
            ("Resolved", True, False, 404),
        ):
            c = db.get(Complaint, info["cid"])
            c.status = status
            c.visible = visible
            c.public_photos = pub_photos
            db.commit()
            assert client.get(f"/api/public/photos/{eid}").status_code == expected, (status, visible, pub_photos)
    finally:
        db.close()


def test_admin_and_verifier_staff_photo_access_remains_functional(env):
    client, tokens, info, TestingSession, _ = env
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    assert client.post(f"/api/officer/{info['ref']}/evidence", data=form,
                       files={"photo": ("s.jpg", _make_image_bytes(color="gold"), "image/jpeg")},
                       headers=tokens["off1"]).status_code == 200
    db = TestingSession()
    try:
        eid = db.query(Evidence).filter_by(complaint_id=info["cid"]).one().id
        c = db.get(Complaint, info["cid"])
        c.sensitive = True
        c.human_reviewed = False
        db.commit()
    finally:
        db.close()

    # Unreviewed sensitive staff photos are restricted to Main Admin only;
    # officer and verifier get 404 until human review is completed (prevents pre-review photo leakage).
    assert client.get(f"/api/staff/photos/{eid}", headers=tokens["off1"]).status_code == 404
    assert client.get(f"/api/staff/photos/{eid}", headers=tokens["ver"]).status_code == 404
    r_adm = client.get(f"/api/staff/photos/{eid}", headers=tokens["adm"])
    assert r_adm.status_code == 200
    assert r_adm.headers["cache-control"] == "private, no-store"

    # Once Main Admin completes mandatory human review, verifier regains authorized photo access.
    r_ok = client.post(
        f"/api/admin/complaints/{info['ref']}/decide",
        json={"action": "review_ok", "text": "Human review completed safely"},
        headers=tokens["adm"],
    )
    assert r_ok.status_code == 200, r_ok.text
    r_ver = client.get(f"/api/staff/photos/{eid}", headers=tokens["ver"])
    assert r_ver.status_code == 200
    assert r_ver.headers["cache-control"] == "private, no-store"


def test_write_exclusive_cleans_up_partial_orig_and_keeps_existing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    existing = tmp_path / "existing.orig"
    existing.write_bytes(b"keep-me")
    with pytest.raises(FileExistsError):
        evidence._write_exclusive(existing, lambda fh: fh.write(b"overwrite"))
    assert existing.read_bytes() == b"keep-me"

    partial = tmp_path / "partial.orig"

    def fail_mid_write(fh):
        fh.write(b"half")
        raise OSError("simulated disk full")

    with pytest.raises(OSError):
        evidence._write_exclusive(partial, fail_mid_write)
    assert not partial.exists()

    # Failure during fsync also cleans up the newly created .orig file.
    real_fsync = os.fsync

    def fail_fsync(_fd):
        raise OSError("simulated fsync failure")

    monkeypatch.setattr(os, "fsync", fail_fsync)
    try:
        fsync_target = tmp_path / "fsync_fail.orig"
        with pytest.raises(OSError):
            evidence._write_exclusive(fsync_target, lambda fh: fh.write(b"data"))
        assert not fsync_target.exists()
        assert existing.read_bytes() == b"keep-me"
    finally:
        monkeypatch.setattr(os, "fsync", real_fsync)


def test_claim_sha_operational_error_fallback_returns_503(monkeypatch, env):
    client, tokens, info, TestingSession, uploads = env
    raw = _make_image_bytes("JPEG", color="silver")
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    real_flush = OrmSession.flush
    real_query = OrmSession.query
    state = {"triggered": False}

    def fail_claim_flush(self, objects=None):
        if any(isinstance(obj, EvidenceClaim) for obj in self.new):
            state["triggered"] = True
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        return real_flush(self, objects)

    def fail_fallback_query(self, *entities, **kwargs):
        if state["triggered"] and entities and entities[0] is Evidence:
            raise OperationalError("SELECT", {}, Exception("database is locked"))
        return real_query(self, *entities, **kwargs)

    monkeypatch.setattr(OrmSession, "flush", fail_claim_flush)
    monkeypatch.setattr(OrmSession, "query", fail_fallback_query)

    r = client.post(
        f"/api/officer/{info['ref']}/evidence",
        data=form,
        files={"photo": ("lock.jpg", raw, "image/jpeg")},
        headers=tokens["off1"],
    )
    assert r.status_code == 503, r.text
    assert r.json()["detail"] == "database_error"

    monkeypatch.setattr(OrmSession, "query", real_query)
    folder = uploads / info["ref"]
    assert not folder.exists() or list(folder.iterdir()) == []
    db = TestingSession()
    try:
        assert db.query(Evidence).filter_by(complaint_id=info["cid"]).count() == 0
        assert db.query(EvidenceClaim).count() == 0
    finally:
        db.close()


def test_officer_revocation_during_upload_processing_rejected(monkeypatch, env):
    client, tokens, info, TestingSession, uploads = env
    form = {
        "kind": "after",
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }

    # Case 1: Officer account deactivated during upload processing window.
    def deactivate_officer(lat, lng):
        s = TestingSession()
        try:
            u = s.get(User, info["off1_id"])
            u.active = False
            s.commit()
        finally:
            s.close()
        return f"{lat:.5f}, {lng:.5f}"

    monkeypatch.setattr(evidence, "geocode", deactivate_officer)
    r_deact = client.post(
        f"/api/officer/{info['ref']}/evidence",
        data=form,
        files={"photo": ("d.jpg", _make_image_bytes(color="brown"), "image/jpeg")},
        headers=tokens["off1"],
    )
    assert r_deact.status_code == 401, r_deact.text
    assert r_deact.json()["detail"] == "login_required"

    # Re-activate and test Case 2: token_version bumped during upload processing window.
    s = TestingSession()
    try:
        u = s.get(User, info["off1_id"])
        u.active = True
        s.commit()
    finally:
        s.close()

    def bump_token_version(lat, lng):
        s2 = TestingSession()
        try:
            u2 = s2.get(User, info["off1_id"])
            u2.token_version += 1
            s2.commit()
        finally:
            s2.close()
        return f"{lat:.5f}, {lng:.5f}"

    monkeypatch.setattr(evidence, "geocode", bump_token_version)
    r_tv = client.post(
        f"/api/officer/{info['ref']}/evidence",
        data=form,
        files={"photo": ("t.jpg", _make_image_bytes(color="pink"), "image/jpeg")},
        headers=tokens["off1"],
    )
    assert r_tv.status_code == 401, r_tv.text
    assert r_tv.json()["detail"] == "login_required"

    folder = uploads / info["ref"]
    assert not folder.exists() or list(folder.iterdir()) == []
    db = TestingSession()
    try:
        assert db.query(Evidence).filter_by(complaint_id=info["cid"]).count() == 0
        assert db.query(EvidenceClaim).count() == 0
    finally:
        db.close()


def test_init_db_backfills_legacy_duplicate_sha256_claims(monkeypatch, tmp_path):
    legacy_engine = create_engine(f"sqlite:///{tmp_path}/legacy.db", connect_args={"check_same_thread": False})
    try:
        Base.metadata.create_all(bind=legacy_engine)
        with legacy_engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO complaints (id, title, description, status) VALUES (1, 't', 'd', 'In Progress')"
            ))
            conn.execute(text(
                "INSERT INTO evidence (id, complaint_id, kind, path, sha256, received_at) VALUES "
                "(1, 1, 'after', 'p1', 'dup_hash', '2026-01-01 10:00:00'), "
                "(2, 1, 'after', 'p2', 'dup_hash', '2026-01-02 10:00:00'), "
                "(3, 1, 'citizen', 'p3', 'unique_hash', NULL), "
                "(4, 1, 'citizen', 'p4', '', '2026-01-03 10:00:00'), "
                "(5, 1, 'citizen', 'p5', NULL, '2026-01-04 10:00:00')"
            ))
        monkeypatch.setattr(database, "engine", legacy_engine)
        database.init_db()
        database.init_db()  # idempotent on repeat run

        with legacy_engine.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM evidence")).scalar() == 5
            claims = dict(conn.execute(text("SELECT sha256, created_at FROM evidence_claims")).fetchall())
        assert set(claims.keys()) == {"dup_hash", "unique_hash"}
        assert str(claims["dup_hash"]).startswith("2026-01-01 10:00:00")
        assert claims["unique_hash"] is not None
    finally:
        legacy_engine.dispose()
