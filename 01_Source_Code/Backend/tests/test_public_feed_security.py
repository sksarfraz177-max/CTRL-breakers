"""Security regression tests for Main Admin-only publishing and public feed restrictions."""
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
os.environ.setdefault("GEMINI_API_KEY", "")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402
from sqlalchemy.orm import Session as OrmSession, sessionmaker  # noqa: E402

from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Audit, Complaint, Evidence, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import assistant, evidence  # noqa: E402
from services.workflow import ref  # noqa: E402


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/pub_sec.db", connect_args={"check_same_thread": False})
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
            adm = User(login_id="PB_ADM", name="Admin", role="admin", password_hash=hash_password("password123"))
            off = User(login_id="PB_OFF", name="Officer", role="officer", password_hash=hash_password("password123"))
            ver = User(login_id="PB_VER", name="Verifier", role="verifier", password_hash=hash_password("password123"))
            db.add_all([adm, off, ver])
            db.flush()

            def add_case(title, status="Resolved", visible=False, sensitive=False, human_reviewed=False,
                         verification_result="genuine", public_photos=False, area="Ward 4", category="water"):
                c = Complaint(
                    title=title,
                    description="PRIVATE_DESCRIPTION_DO_NOT_LEAK",
                    language="en",
                    category=category,
                    subcategory="leakage",
                    department="Water Supply",
                    status=status,
                    area=area,
                    address="PRIVATE_ADDRESS_123",
                    latitude=19.15,
                    longitude=77.31,
                    phone="9876543210",
                    tracking_code="secret_hash",
                    sensitive=sensitive,
                    human_reviewed=human_reviewed,
                    verification_result=verification_result,
                    officer_id=off.id,
                    visible=visible,
                    public_photos=public_photos,
                    created_at=now() - timedelta(hours=2),
                    sla_due=now() + timedelta(hours=46),
                    resolved_at=now() if status == "Resolved" else None,
                )
                db.add(c)
                db.flush()
                return c

            c_ok = add_case("Resolved normal", status="Resolved", visible=False)
            c_hidden = add_case("Hidden normal", status="Resolved", visible=False, area="Ward 7")
            c_unrev_false = add_case("Unrev false", status="Resolved", visible=True, sensitive=True, human_reviewed=False, public_photos=True)
            c_unrev_none = add_case("Unrev none", status="Resolved", visible=True, sensitive=True, human_reviewed=None, public_photos=True)
            c_disputed = add_case("Disputed case", status="Disputed", visible=True, verification_result="disputed", public_photos=True)
            c_false = add_case("False report", status="Resolved", visible=True, verification_result="false_report", public_photos=True)
            c_pub = add_case("Published ok", status="Resolved", visible=True, public_photos=True, area="Ward 4")
            db.commit()

            uploads = tmp_path / "uploads"
            uploads.mkdir()

            def add_ev(c, kind, color_pub="green", color_staff="red"):
                base = uploads / f"ev_{c.id}_{kind}"
                Image.new("RGB", (32, 32), color_pub).save(f"{base}.public.jpg", "JPEG")
                Image.new("RGB", (32, 32), color_staff).save(f"{base}.jpg", "JPEG")
                Path(f"{base}.orig").write_bytes(b"SECRET_ORIG_BYTES")
                e = Evidence(complaint_id=c.id, kind=kind, path=str(base), sha256=f"sha_{c.id}_{kind}")
                db.add(e)
                db.flush()
                return e.id

            ev_pub_after = add_ev(c_pub, "after")
            ev_pub_insp = add_ev(c_pub, "inspection")
            ev_pub_internal = add_ev(c_pub, "internal")
            ev_unrev = add_ev(c_unrev_false, "after")
            ev_disputed = add_ev(c_disputed, "after")
            ev_false = add_ev(c_false, "after")
            db.commit()

            ids = {
                "ok": (c_ok.id, ref(c_ok)),
                "hidden": (c_hidden.id, ref(c_hidden)),
                "unrev_false": (c_unrev_false.id, ref(c_unrev_false)),
                "unrev_none": (c_unrev_none.id, ref(c_unrev_none)),
                "disputed": (c_disputed.id, ref(c_disputed)),
                "false": (c_false.id, ref(c_false)),
                "pub": (c_pub.id, ref(c_pub)),
                "ev_pub_after": ev_pub_after,
                "ev_pub_insp": ev_pub_insp,
                "ev_pub_internal": ev_pub_internal,
                "ev_unrev": ev_unrev,
                "ev_disputed": ev_disputed,
                "ev_false": ev_false,
            }
        finally:
            db.close()

        with TestClient(app) as client:
            headers = {}
            for key, lid in (("adm", "PB_ADM"), ("off", "PB_OFF"), ("ver", "PB_VER")):
                r = client.post("/api/auth/login", json={"login_id": lid, "password": "password123"})
                assert r.status_code == 200, r.text
                headers[key] = {"Authorization": f"Bearer {r.json()['token']}"}
            yield client, headers, ids, TestingSession
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_only_main_admin_can_change_public_visibility(env):
    client, h, ids, _ = env
    payload = {"ids": [ids["ok"][0]], "visible": True, "public_photos": True, "public_note": "ok"}

    assert client.post("/api/admin/visibility", json=payload).status_code == 401
    assert client.post("/api/admin/visibility", json=payload, headers=h["off"]).status_code == 403
    assert client.post("/api/admin/visibility", json=payload, headers=h["ver"]).status_code == 403
    assert client.post("/api/admin/visibility", json=payload, headers=h["adm"]).status_code == 200


def test_ineligible_complaints_cannot_be_published_and_unpublish_clears_public_photos(env):
    client, h, ids, TestingSession = env

    for key in ("unrev_false", "unrev_none", "disputed", "false"):
        r = client.post(
            "/api/admin/visibility",
            json={"ids": [ids[key][0]], "visible": True, "public_photos": True, "public_note": "bad"},
            headers=h["adm"],
        )
        assert r.status_code == 409, (key, r.status_code, r.text)

    # Publish with a note first, then unpublish and verify both public_photos and public_note are cleared.
    r_pub = client.post(
        "/api/admin/visibility",
        json={"ids": [ids["pub"][0]], "visible": True, "public_photos": True, "public_note": "Old note"},
        headers=h["adm"],
    )
    assert r_pub.status_code == 200

    # Unpublishing (takedown) remains allowed and immediately clears public_photos and public_note.
    r_hide = client.post(
        "/api/admin/visibility",
        json={"ids": [ids["pub"][0]], "visible": False, "public_photos": True, "public_note": "Should not save"},
        headers=h["adm"],
    )
    assert r_hide.status_code == 200
    db = TestingSession()
    try:
        c = db.get(Complaint, ids["pub"][0])
        assert c.visible is False
        assert c.public_photos is False
        assert c.public_note is None
    finally:
        db.close()
    assert client.get(f"/api/public/photos/{ids['ev_pub_after']}").status_code == 404

    # Republishing without a new public_note must NOT restore the previous note.
    r_repub = client.post(
        "/api/admin/visibility",
        json={"ids": [ids["pub"][0]], "visible": True, "public_photos": False},
        headers=h["adm"],
    )
    assert r_repub.status_code == 200
    db = TestingSession()
    try:
        c = db.get(Complaint, ids["pub"][0])
        assert c.visible is True
        assert c.public_photos is False
        assert c.public_note is None
    finally:
        db.close()
    pub_row = client.get("/api/public/complaints", params={"q": ids["pub"][1]}).json()[0]
    assert pub_row["note"] is None


def test_bulk_visibility_is_atomic_deduplicates_ids_and_caps_batch_size(env):
    client, h, ids, TestingSession = env

    # Mixing valid with disputed/false/unreviewed/missing produces zero updates and zero audits.
    for bad_key in ("disputed", "false", "unrev_false"):
        r = client.post(
            "/api/admin/visibility",
            json={"ids": [ids["ok"][0], ids[bad_key][0]], "visible": True, "public_note": "bulk"},
            headers=h["adm"],
        )
        assert r.status_code == 409, bad_key

    assert client.post(
        "/api/admin/visibility",
        json={"ids": [ids["ok"][0], 999999], "visible": True, "public_note": "bulk"},
        headers=h["adm"],
    ).status_code == 404

    assert client.post(
        "/api/admin/visibility",
        json={"ids": list(range(1, 202)), "visible": True},
        headers=h["adm"],
    ).status_code == 422

    db = TestingSession()
    try:
        assert db.get(Complaint, ids["ok"][0]).visible is False
        assert db.query(Audit).filter_by(action="visibility").count() == 0
    finally:
        db.close()

    # Duplicate IDs in a single request are deduplicated to one audit record.
    ok_id = ids["ok"][0]
    assert client.post(
        "/api/admin/visibility",
        json={"ids": [ok_id, ok_id], "visible": True, "public_note": "  Cleaned  "},
        headers=h["adm"],
    ).status_code == 200
    db = TestingSession()
    try:
        assert db.query(Audit).filter_by(action="visibility", target=ids["ok"][1]).count() == 1
        assert db.get(Complaint, ok_id).public_note == "Cleaned"
    finally:
        db.close()


def test_public_list_stats_filters_and_pii_restrictions(env):
    client, _, ids, _ = env
    r = client.get("/api/public/complaints")
    assert r.status_code == 200
    rows = r.json()
    refs = {row["ref"] for row in rows}
    assert refs == {ids["pub"][1]}

    # Exact allowlisted public schema: no PII, phone, OTP, title/description, GPS, staff ID, or paths.
    expected_keys = {"ref", "category", "subcategory", "area", "status", "created_at", "resolved_at", "note", "photos"}
    assert set(rows[0].keys()) == expected_keys
    raw_text = r.text
    for secret_val in ("9876543210", "PRIVATE_DESCRIPTION", "PRIVATE_ADDRESS", "secret_hash", "PB_OFF", "19.15"):
        assert secret_val not in raw_text

    # Stats count only eligible public complaints.
    st = client.get("/api/public/stats").json()
    assert st == {"total": 1, "resolved": 1, "in_progress": 0, "pending": 0}

    # LIKE wildcard in area must be treated literally (must not match "Ward 4").
    assert client.get("/api/public/complaints", params={"area": "%"}).json() == []
    assert client.get("/api/public/complaints", params={"area": "Ward_4"}).json() == []
    assert len(client.get("/api/public/complaints", params={"area": "Ward 4"}).json()) == 1

    # Direct search by ref for hidden/disputed/false/unreviewed returns empty.
    for key in ("hidden", "unrev_false", "unrev_none", "disputed", "false"):
        assert client.get("/api/public/complaints", params={"q": ids[key][1]}).json() == []


def test_public_photo_allowlist_and_ineligible_cases(env):
    client, _, ids, _ = env
    r_ok = client.get(f"/api/public/photos/{ids['ev_pub_after']}")
    assert r_ok.status_code == 200
    assert r_ok.headers["cache-control"] == "no-store"
    assert r_ok.headers["content-disposition"] == 'inline; filename="evidence.jpg"'
    assert r_ok.headers["x-content-type-options"] == "nosniff"
    assert b"SECRET_ORIG_BYTES" not in r_ok.content

    for blocked_ev in ("ev_pub_insp", "ev_pub_internal", "ev_unrev", "ev_disputed", "ev_false"):
        assert client.get(f"/api/public/photos/{ids[blocked_ev]}").status_code == 404, blocked_ev


def test_citizen_assistant_scope_excludes_ineligible_complaints(env):
    _, _, ids, TestingSession = env
    db = TestingSession()
    try:
        refs = {ref(c) for c in assistant.scope(db, None).all()}
        assert refs == {ids["pub"][1]}
    finally:
        db.close()


def test_visibility_commit_failure_rolls_back_all_targets(monkeypatch, env):
    client, h, ids, TestingSession = env
    real_commit = OrmSession.commit

    def fail_commit(self):
        raise SQLAlchemyError("simulated commit error")

    monkeypatch.setattr(OrmSession, "commit", fail_commit)
    r = client.post(
        "/api/admin/visibility",
        json={"ids": [ids["ok"][0], ids["hidden"][0]], "visible": True, "public_note": "atomic"},
        headers=h["adm"],
    )
    assert r.status_code == 500
    assert r.json()["detail"] == "database_error"

    monkeypatch.setattr(OrmSession, "commit", real_commit)
    db = TestingSession()
    try:
        assert db.get(Complaint, ids["ok"][0]).visible is False
        assert db.get(Complaint, ids["hidden"][0]).visible is False
        assert db.query(Audit).filter_by(action="visibility").count() == 0
    finally:
        db.close()


def test_public_list_date_overflow_and_pagination(env):
    client, _, ids, TestingSession = env

    # Max date boundary must not raise OverflowError (HTTP 500) and remains inclusive.
    r_max = client.get("/api/public/complaints", params={"date_from": "2000-01-01", "date_to": "9999-12-31"})
    assert r_max.status_code == 200
    assert [row["ref"] for row in r_max.json()] == [ids["pub"][1]]

    # Pagination bounds validation.
    assert client.get("/api/public/complaints", params={"limit": 201}).status_code == 422
    assert client.get("/api/public/complaints", params={"limit": 0}).status_code == 422
    assert client.get("/api/public/complaints", params={"offset": -1}).status_code == 422

    # Insert 3 more eligible public complaints with distinct timestamps.
    db = TestingSession()
    try:
        extra_refs = []
        base_time = now() - timedelta(days=3)
        for i in range(3):
            c = Complaint(
                title=f"Extra {i}",
                description="Eligible public row",
                language="en",
                category="water",
                subcategory="leakage",
                department="Water Supply",
                status="Resolved",
                area="Ward 4",
                visible=True,
                sensitive=False,
                verification_result="genuine",
                created_at=base_time + timedelta(hours=i),
                sla_due=base_time + timedelta(hours=48 + i),
                resolved_at=base_time + timedelta(hours=10 + i),
            )
            db.add(c)
            db.flush()
            extra_refs.append(ref(c))
        db.commit()
    finally:
        db.close()

    # Oldest and latest ordering with deterministic pagination and no ineligible leakage.
    p1 = client.get("/api/public/complaints", params={"order": "oldest", "limit": 2, "offset": 0}).json()
    p2 = client.get("/api/public/complaints", params={"order": "oldest", "limit": 2, "offset": 2}).json()
    oldest_refs = [r["ref"] for r in p1 + p2]
    assert len(oldest_refs) == 4
    assert len(set(oldest_refs)) == 4
    assert oldest_refs[:3] == extra_refs
    assert oldest_refs[3] == ids["pub"][1]

    latest_refs = [r["ref"] for r in client.get("/api/public/complaints", params={"order": "latest", "limit": 4}).json()]
    assert latest_refs == list(reversed(oldest_refs))

    # Partial q search with pagination works without leaking ineligible complaints.
    q_page = client.get("/api/public/complaints", params={"q": "GRV-", "order": "oldest", "limit": 2, "offset": 1}).json()
    assert [r["ref"] for r in q_page] == oldest_refs[1:3]
