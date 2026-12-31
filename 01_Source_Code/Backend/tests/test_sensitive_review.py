"""Security regression tests for mandatory human review of sensitive complaints."""
import atexit
import io
import os
import shutil
import sys
import tempfile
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
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402
from sqlalchemy.orm import Session as OrmSession, sessionmaker  # noqa: E402

from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Audit, Complaint, Evidence, Report, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import evidence  # noqa: E402
from services.workflow import ref, require_human_review  # noqa: E402


def _make_jpeg(color="blue") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture()
def env():
    tmp = tempfile.mkdtemp()
    engine = create_engine(
        f"sqlite:///{tmp}/sensitive.db",
        connect_args={"check_same_thread": False},
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    had_prev = get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(get_db)
    _hits.clear()
    db = None

    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        db = TestingSession()

        def make_user(login_id, role, dept=""):
            u = User(
                login_id=login_id,
                name=login_id,
                role=role,
                department=dept,
                password_hash=hash_password("password123"),
            )
            db.add(u)
            db.flush()
            return u

        admin = make_user("SENS_ADM", "admin")
        verifier = make_user("SENS_VER", "verifier")
        officer = make_user("SENS_OFF", "officer", "General Administration")

        def make_complaint(title, status="Pending Verification", sensitive=False, human_reviewed=False, officer_id=None, visible=False):
            c = Complaint(
                title=title,
                description="Harassment and bribe demand reported during inspection",
                language="en",
                category="other",
                subcategory="general",
                department="General Administration",
                status=status,
                area="Ward 4",
                urgency="high" if sensitive else "medium",
                sensitive=sensitive,
                human_reviewed=human_reviewed,
                officer_id=officer_id,
                visible=visible,
                created_at=now() - timedelta(hours=1),
                sla_due=now() + timedelta(hours=119),
            )
            db.add(c)
            db.flush()
            return c

        c_false = make_complaint("Sensitive false", status="Pending Verification", sensitive=True, human_reviewed=False)
        c_none = make_complaint("Sensitive none", status="Pending Verification", sensitive=True, human_reviewed=None)
        c_disputed = make_complaint("Sensitive disputed", status="Disputed", sensitive=True, human_reviewed=False)
        c_under_review = make_complaint(
            "Sensitive resolution unreviewed",
            status="Resolution Under Verification",
            sensitive=True,
            human_reviewed=None,
            officer_id=officer.id,
        )
        c_normal = make_complaint("Normal resolved", status="Resolved", sensitive=False, human_reviewed=False)
        c_exposed = make_complaint(
            "Sensitive already visible",
            status="Pending Verification",
            sensitive=True,
            human_reviewed=False,
            visible=True,
        )
        db.commit()

        ids = {
            "false": (c_false.id, ref(c_false)),
            "none": (c_none.id, ref(c_none)),
            "disputed": (c_disputed.id, ref(c_disputed)),
            "under_review": (c_under_review.id, ref(c_under_review)),
            "normal": (c_normal.id, ref(c_normal)),
            "exposed": (c_exposed.id, ref(c_exposed)),
            "officer_id": officer.id,
        }
        logins = {
            "admin": admin.login_id,
            "verifier": verifier.login_id,
            "officer": officer.login_id,
        }
        db.close()
        db = None

        with TestClient(app) as client:
            def auth(login_id):
                r = client.post("/api/auth/login", json={"login_id": login_id, "password": "password123"})
                assert r.status_code == 200, r.text
                return {"Authorization": "Bearer " + r.json()["token"]}

            headers = {k: auth(v) for k, v in logins.items()}
            yield client, headers, ids, TestingSession
    finally:
        if db is not None:
            db.close()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        shutil.rmtree(tmp, ignore_errors=True)
        _hits.clear()


def test_shared_guard_treats_false_and_none_as_unreviewed():
    for val in (False, None):
        c = Complaint(title="t", description="d", sensitive=True, human_reviewed=val)
        with pytest.raises(Exception) as exc:
            require_human_review(c)
        assert getattr(exc.value, "status_code", None) == 409
        assert getattr(exc.value, "detail", None) == "review_required"

    # Reviewed sensitive and non-sensitive complaints pass.
    require_human_review(Complaint(title="t", description="d", sensitive=True, human_reviewed=True))
    require_human_review(Complaint(title="t", description="d", sensitive=False, human_reviewed=None))
    require_human_review(Complaint(title="t", description="d", sensitive=None, human_reviewed=False))


def test_admin_blocked_until_human_review_completed(env):
    client, h, ids, TestingSession = env
    for key in ("false", "none"):
        cid, cref = ids[key]
        for action in ("accept", "reinspect"):
            r = client.post(
                f"/api/admin/complaints/{cref}/decide",
                json={"action": action, "text": "Trying before review"},
                headers=h["admin"],
            )
            assert r.status_code == 409 and r.json()["detail"] == "review_required", (key, action, r.text)

        r_assign = client.post(
            f"/api/admin/complaints/{cref}/assign",
            json={"officer_id": ids["officer_id"]},
            headers=h["admin"],
        )
        assert r_assign.status_code == 409 and r_assign.json()["detail"] == "review_required"

        r_pub = client.post(
            "/api/admin/visibility",
            json={"ids": [cid], "visible": True, "public_note": "Attempt publish"},
            headers=h["admin"],
        )
        assert r_pub.status_code == 409 and r_pub.json()["detail"] == "review_required"

    # uphold_false must also be blocked on unreviewed disputed sensitive complaint.
    _, disp_ref = ids["disputed"]
    r_uphold = client.post(
        f"/api/admin/complaints/{disp_ref}/decide",
        json={"action": "uphold_false", "text": "Trying to uphold false"},
        headers=h["admin"],
    )
    assert r_uphold.status_code == 409 and r_uphold.json()["detail"] == "review_required"

    # Confirm statuses, verification_result, visible flags, audits, and reports remain unchanged.
    db = TestingSession()
    try:
        for key in ("false", "none"):
            c = db.get(Complaint, ids[key][0])
            assert c.status == "Pending Verification"
            assert c.visible is False
            assert c.officer_id is None
            assert db.query(Report).filter_by(complaint_id=c.id).count() == 0
            assert db.query(Audit).filter_by(target=ids[key][1]).count() == 0
        disp = db.get(Complaint, ids["disputed"][0])
        assert disp.verification_result is None
        assert db.query(Report).filter_by(complaint_id=disp.id).count() == 0
        assert db.query(Audit).filter_by(target=disp_ref).count() == 0
    finally:
        db.close()


def test_bulk_visibility_is_atomic_when_any_complaint_fails(env):
    client, h, ids, TestingSession = env
    normal_id = ids["normal"][0]
    unreviewed_id = ids["none"][0]

    # Mix valid normal complaint with unreviewed sensitive complaint -> zero changes.
    r = client.post(
        "/api/admin/visibility",
        json={"ids": [normal_id, unreviewed_id], "visible": True, "public_note": "Bulk publish"},
        headers=h["admin"],
    )
    assert r.status_code == 409 and r.json()["detail"] == "review_required"

    # Mix valid normal complaint with nonexistent ID -> zero changes.
    r_missing = client.post(
        "/api/admin/visibility",
        json={"ids": [normal_id, 999999], "visible": True, "public_note": "Bulk missing"},
        headers=h["admin"],
    )
    assert r_missing.status_code == 404

    db = TestingSession()
    try:
        assert db.get(Complaint, normal_id).visible is False
        assert db.get(Complaint, normal_id).public_note is None
        assert db.get(Complaint, unreviewed_id).visible is False
        assert db.query(Audit).filter_by(action="visibility").count() == 0
    finally:
        db.close()

    # Emergency takedown (visible=False) remains allowed to protect sensitive cases.
    exposed_id = ids["exposed"][0]
    r_hide = client.post(
        "/api/admin/visibility",
        json={"ids": [exposed_id], "visible": False},
        headers=h["admin"],
    )
    assert r_hide.status_code == 200
    db = TestingSession()
    try:
        assert db.get(Complaint, exposed_id).visible is False
    finally:
        db.close()


def test_verifier_blocked_on_unreviewed_sensitive_complaints(env):
    client, h, ids, TestingSession = env
    for key in ("false", "none"):
        _, cref = ids[key]
        for result in ("genuine", "not_found", "false_report", "disputed"):
            r = client.post(
                f"/api/verifier/{cref}/inspect",
                json={"result": result, "text": "Verifier attempt before review"},
                headers=h["verifier"],
            )
            assert r.status_code == 409 and r.json()["detail"] == "review_required", (key, result, r.text)

    _, ur_ref = ids["under_review"]
    for approve in (True, False):
        r = client.post(
            f"/api/verifier/{ur_ref}/review",
            json={"approve": approve, "quality": 4, "text": "Resolution attempt before review"},
            headers=h["verifier"],
        )
        assert r.status_code == 409 and r.json()["detail"] == "review_required"

    db = TestingSession()
    try:
        assert db.query(Report).filter(Report.kind.in_(["inspection", "review"])).count() == 0
        assert db.query(Audit).filter(Audit.target.in_([ids["false"][1], ids["none"][1], ur_ref])).count() == 0
        assert db.get(Complaint, ids["under_review"][0]).status == "Resolution Under Verification"
    finally:
        db.close()


def test_review_ok_audit_logged_and_unlocks_authorized_workflow(env):
    client, h, ids, TestingSession = env
    cid, cref = ids["none"]

    # Non-admin roles cannot complete human review.
    for role_key in ("verifier", "officer"):
        r_forbid = client.post(
            f"/api/admin/complaints/{cref}/decide",
            json={"action": "review_ok", "text": "Unauthorized review"},
            headers=h[role_key],
        )
        assert r_forbid.status_code == 403

    # Authorized Main Admin completes human review -> audit entry recorded.
    r_rev = client.post(
        f"/api/admin/complaints/{cref}/decide",
        json={"action": "review_ok", "text": "Human review completed safely"},
        headers=h["admin"],
    )
    assert r_rev.status_code == 200, r_rev.text

    db = TestingSession()
    try:
        c = db.get(Complaint, cid)
        assert c.human_reviewed is True
        aud = db.query(Audit).filter_by(action="human_review", target=cref).first()
        assert aud is not None and aud.actor == "SENS_ADM"
    finally:
        db.close()

    # Now verifier inspection, admin assign, and admin visibility all work.
    assert client.post(
        f"/api/verifier/{cref}/inspect",
        json={"result": "genuine", "text": "Confirmed after admin review"},
        headers=h["verifier"],
    ).status_code == 200
    assert client.post(
        f"/api/admin/complaints/{cref}/assign",
        json={"officer_id": ids["officer_id"]},
        headers=h["admin"],
    ).status_code == 200
    assert client.post(
        "/api/admin/visibility",
        json={"ids": [cid], "visible": True, "public_note": "Approved after human review"},
        headers=h["admin"],
    ).status_code == 200

    # Admin reinspect and uphold_false also work after human review.
    _, disp_ref = ids["disputed"]
    assert client.post(
        f"/api/admin/complaints/{disp_ref}/decide",
        json={"action": "review_ok", "text": "Reviewed disputed case"},
        headers=h["admin"],
    ).status_code == 200
    assert client.post(
        f"/api/admin/complaints/{disp_ref}/decide",
        json={"action": "uphold_false", "text": "Upheld after human review"},
        headers=h["admin"],
    ).status_code == 200
    assert client.post(
        f"/api/admin/complaints/{disp_ref}/decide",
        json={"action": "reinspect", "text": "Reinspect after human review"},
        headers=h["admin"],
    ).status_code == 200

    # Verifier resolution review works after human review.
    _, ur_ref = ids["under_review"]
    assert client.post(
        f"/api/admin/complaints/{ur_ref}/decide",
        json={"action": "review_ok", "text": "Reviewed before closing"},
        headers=h["admin"],
    ).status_code == 200
    assert client.post(
        f"/api/verifier/{ur_ref}/review",
        json={"approve": True, "quality": 4, "text": "Verified resolution after review"},
        headers=h["verifier"],
    ).status_code == 200

    # review_ok on other complaints must NOT unlock unrelated unreviewed complaint ids["false"].
    false_id, false_ref = ids["false"]
    db = TestingSession()
    try:
        assert db.get(Complaint, false_id).human_reviewed is False
    finally:
        db.close()
    assert client.post(
        f"/api/admin/complaints/{false_ref}/decide",
        json={"action": "accept", "text": "Should remain locked"},
        headers=h["admin"],
    ).status_code == 409

    # admin accept succeeds on a reviewed sensitive complaint.
    assert client.post(
        f"/api/admin/complaints/{false_ref}/decide",
        json={"action": "review_ok", "text": "Review sibling case"},
        headers=h["admin"],
    ).status_code == 200
    r_accept = client.post(
        f"/api/admin/complaints/{false_ref}/decide",
        json={"action": "accept", "text": "Accept after review"},
        headers=h["admin"],
    )
    assert r_accept.status_code == 200, r_accept.text
    db = TestingSession()
    try:
        c_false = db.get(Complaint, false_id)
        assert c_false.status == "Verified"
        assert c_false.verification_result == "genuine"
    finally:
        db.close()


def test_public_endpoints_never_expose_unreviewed_sensitive_complaints(monkeypatch, env, tmp_path):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    client, _, ids, TestingSession = env
    db = TestingSession()
    try:
        def add_pub(title, status, sensitive, human_reviewed, visible=True, public_photos=True):
            c = Complaint(
                title=title,
                description="Public visibility check",
                language="en",
                category="other",
                subcategory="general",
                department="General Administration",
                status=status,
                area="Ward 4",
                sensitive=sensitive,
                human_reviewed=human_reviewed,
                visible=visible,
                public_photos=public_photos,
                created_at=now() - timedelta(hours=1),
                sla_due=now() + timedelta(hours=119),
                resolved_at=now() if status == "Resolved" else None,
            )
            db.add(c)
            db.flush()
            photo_base = tmp_path / f"pub_{c.id}"
            Image.new("RGB", (64, 64), "green").save(f"{photo_base}.public.jpg", "JPEG")
            e = Evidence(complaint_id=c.id, kind="after", path=str(photo_base), sha256=f"hash_{c.id}")
            db.add(e)
            db.flush()
            return c.id, ref(c), e.id

        _, r_false, e_false = add_pub("Unreviewed false", "Resolved", True, False)
        _, r_none, e_none = add_pub("Unreviewed none", "Resolved", True, None)
        _, r_reviewed, e_reviewed = add_pub("Reviewed sensitive", "Resolved", True, True)
        _, r_normal, e_normal = add_pub("Normal resolved", "Resolved", False, False)
        db.commit()
    finally:
        db.close()

    # ids["normal"] and ids["exposed"] exist too: ids["normal"] is visible=False, ids["exposed"] is sensitive+unreviewed.
    pub_refs = {row["ref"] for row in client.get("/api/public/complaints").json()}
    assert r_false not in pub_refs
    assert r_none not in pub_refs
    assert ids["exposed"][1] not in pub_refs
    assert r_reviewed in pub_refs
    assert r_normal in pub_refs

    st = client.get("/api/public/stats").json()
    assert st["total"] == 2 and st["resolved"] == 2

    assert client.get(f"/api/public/photos/{e_false}").status_code == 404
    assert client.get(f"/api/public/photos/{e_none}").status_code == 404
    assert client.get(f"/api/public/photos/{e_reviewed}").status_code == 200
    assert client.get(f"/api/public/photos/{e_normal}").status_code == 200


def test_verifier_photo_and_officer_routes_reject_unreviewed_sensitive(env):
    client, h, ids, TestingSession = env
    db = TestingSession()
    try:
        assigned_ids = {}
        for hr_val in (False, None):
            c = Complaint(
                title=f"Pre-assigned sensitive {hr_val}",
                description="Sensitive complaint with pre-existing officer_id",
                language="en",
                category="other",
                subcategory="general",
                department="General Administration",
                status="Assigned",
                area="Ward 4",
                sensitive=True,
                human_reviewed=hr_val,
                officer_id=ids["officer_id"],
                created_at=now() - timedelta(hours=1),
                sla_due=now() + timedelta(hours=119),
            )
            db.add(c)
            db.flush()
            assigned_ids[hr_val] = (c.id, ref(c))
        db.commit()
    finally:
        db.close()

    raw = _make_jpeg("purple")
    form = {
        "latitude": 19.15,
        "longitude": 77.31,
        "accuracy": 10,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }

    for hr_val in (False, None):
        cid, cref = assigned_ids[hr_val]
        checks = [
            client.post(
                f"/api/verifier/{cref}/photo",
                data=form,
                files={"photo": ("v.jpg", raw, "image/jpeg")},
                headers=h["verifier"],
            ),
            client.post(f"/api/officer/{cref}/start", headers=h["officer"]),
            client.post(
                f"/api/officer/{cref}/progress",
                json={"text": "Attempting progress before review"},
                headers=h["officer"],
            ),
            client.post(
                f"/api/officer/{cref}/evidence",
                data={**form, "kind": "after"},
                files={"photo": ("o.jpg", raw, "image/jpeg")},
                headers=h["officer"],
            ),
            client.post(
                f"/api/officer/{cref}/submit",
                json={"text": "Attempting submit before review"},
                headers=h["officer"],
            ),
        ]
        for r in checks:
            assert r.status_code == 409 and r.json()["detail"] == "review_required", (hr_val, r.status_code, r.text)

        db = TestingSession()
        try:
            assert db.get(Complaint, cid).status == "Assigned"
            assert db.query(Evidence).filter_by(complaint_id=cid).count() == 0
            assert db.query(Report).filter_by(complaint_id=cid).count() == 0
            assert db.query(Audit).filter_by(target=cref).count() == 0
        finally:
            db.close()


def test_visibility_rolls_back_cleanly_on_database_error(env, monkeypatch):
    client, h, ids, TestingSession = env
    normal_id = ids["normal"][0]
    rolled_back = []
    real_commit = OrmSession.commit
    real_rollback = OrmSession.rollback

    def failing_commit(self):
        raise SQLAlchemyError("simulated commit failure")

    def track_rollback(self):
        rolled_back.append(True)
        return real_rollback(self)

    with monkeypatch.context() as mp:
        mp.setattr(OrmSession, "commit", failing_commit)
        mp.setattr(OrmSession, "rollback", track_rollback)
        r = client.post(
            "/api/admin/visibility",
            json={"ids": [normal_id], "visible": True, "public_note": "Should roll back"},
            headers=h["admin"],
        )
        assert r.status_code == 500 and r.json()["detail"] == "database_error"
        assert len(rolled_back) >= 1

    # Restore original commit and confirm zero persisted changes.
    assert OrmSession.commit is real_commit
    db = TestingSession()
    try:
        c = db.get(Complaint, normal_id)
        assert c.visible is False
        assert c.public_note is None
        assert db.query(Audit).filter_by(action="visibility").count() == 0
    finally:
        db.close()
