"""Security regression tests for staff AI assistant authorization scoping."""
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
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, Report, User, now  # noqa: E402
from security import hash_password  # noqa: E402
from services.workflow import ref  # noqa: E402


@pytest.fixture()
def env():
    tmp = tempfile.mkdtemp()
    engine = create_engine(f"sqlite:///{tmp}/scope.db", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    had_prev = get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(get_db)
    db = None

    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        db = TestingSession()

        def make_user(login_id, role, dept="Water Supply"):
            u = User(login_id=login_id, name=login_id, role=role, department=dept, password_hash=hash_password("password123"))
            db.add(u)
            db.flush()
            return u

        off_a = make_user("SCOPE_OFF_A", "officer")
        off_b = make_user("SCOPE_OFF_B", "officer")
        admin = make_user("SCOPE_ADM", "admin", "")
        verifier = make_user("SCOPE_VER", "verifier", "")

        def make_complaint(title, desc, officer_id, status="In Progress", sensitive=False, human_reviewed=False, note=None):
            c = Complaint(
                title=title,
                description=desc,
                language="en",
                category="water",
                subcategory="leakage",
                department="Water Supply",
                status=status,
                area="Ward 4",
                urgency="high" if sensitive else "medium",
                sensitive=sensitive,
                human_reviewed=human_reviewed,
                officer_id=officer_id,
                created_at=now() - timedelta(hours=2),
                sla_due=now() + timedelta(hours=46),
                resolved_at=now() if status == "Resolved" else None,
            )
            db.add(c)
            db.flush()
            if note:
                db.add(Report(complaint_id=c.id, user_id=officer_id, kind="progress", text=note))
                db.flush()
            return c

        c_a1 = make_complaint(
            "Officer A main leak",
            "Major water pipe leakage near main junction causing flooding",
            off_a.id,
            status="In Progress",
        )
        c_a2 = make_complaint(
            "Officer A resolved leak",
            "Major water pipe leakage near market gate causing flooding",
            off_a.id,
            status="Resolved",
            note="OFF_A_PRIVATE_RESOLUTION_NOTE",
        )
        c_b1 = make_complaint(
            "Officer B secret leak",
            "Major water pipe leakage near main junction causing flooding",
            off_b.id,
            status="Resolved",
            note="OFF_B_PRIVATE_RESOLUTION_NOTE",
        )
        c_sens_unreviewed_a = make_complaint(
            "Sensitive unreviewed case A",
            "Major water pipe leakage with bribe demand and threat",
            off_a.id,
            status="Resolved",
            sensitive=True,
            human_reviewed=False,
            note="SENSITIVE_UNREVIEWED_NOTE_A",
        )
        c_sens_unreviewed_b = make_complaint(
            "Sensitive unreviewed case B",
            "Major water pipe leakage with harassment threat at junction",
            off_b.id,
            status="Resolved",
            sensitive=True,
            human_reviewed=False,
            note="SENSITIVE_UNREVIEWED_NOTE_B",
        )
        c_sens_reviewed_a = make_complaint(
            "Sensitive reviewed case A",
            "Major water pipe leakage after review completed at junction",
            off_a.id,
            status="Resolved",
            sensitive=True,
            human_reviewed=True,
            note="SENSITIVE_REVIEWED_NOTE_A",
        )
        db.commit()

        refs = {
            "a1": ref(c_a1),
            "a2": ref(c_a2),
            "b1": ref(c_b1),
            "sens_u_a": ref(c_sens_unreviewed_a),
            "sens_u_b": ref(c_sens_unreviewed_b),
            "sens_r_a": ref(c_sens_reviewed_a),
        }
        login_ids = {
            "a": off_a.login_id,
            "b": off_b.login_id,
            "admin": admin.login_id,
            "verifier": verifier.login_id,
        }
        db.close()
        db = None

        with TestClient(app) as client:
            def auth(login_id):
                r = client.post("/api/auth/login", json={"login_id": login_id, "password": "password123"})
                assert r.status_code == 200, r.text
                return {"Authorization": "Bearer " + r.json()["token"]}

            headers = {k: auth(v) for k, v in login_ids.items()}
            yield client, headers, refs
    finally:
        if db is not None:
            db.close()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        shutil.rmtree(tmp, ignore_errors=True)


def ask(client, header, question, complaint_id=""):
    r = client.post("/api/ai/staff", json={"question": question, "language": "en", "complaint_id": complaint_id}, headers=header)
    assert r.status_code == 200, r.text
    return r.json()["answer"]


def test_officer_a_cannot_retrieve_officer_b_complaints(env):
    client, h, refs = env
    similar = ask(client, h["a"], "similar cases", refs["a1"])
    assert refs["b1"] not in similar
    assert "OFF_B_PRIVATE_RESOLUTION_NOTE" not in similar
    assert refs["sens_u_b"] not in similar
    assert "SENSITIVE_UNREVIEWED_NOTE_B" not in similar

    direct = ask(client, h["a"], f"status {refs['b1']}")
    assert refs["b1"] not in direct
    assert "could not find" in direct.lower()


def test_officer_b_cannot_retrieve_officer_a_complaints(env):
    client, h, refs = env
    similar = ask(client, h["b"], "similar cases", refs["b1"])
    assert refs["a1"] not in similar
    assert refs["a2"] not in similar
    assert "OFF_A_PRIVATE_RESOLUTION_NOTE" not in similar
    assert refs["sens_r_a"] not in similar
    assert "SENSITIVE_REVIEWED_NOTE_A" not in similar

    direct = ask(client, h["b"], f"status {refs['a1']}")
    assert refs["a1"] not in direct
    assert "could not find" in direct.lower()


def test_authorized_assigned_complaints_remain_accessible(env):
    client, h, refs = env
    status = ask(client, h["a"], f"status {refs['a1']}")
    assert refs["a1"] in status
    assert "In Progress" in status

    similar = ask(client, h["a"], "similar cases", refs["a1"])
    assert refs["a2"] in similar
    assert "OFF_A_PRIVATE_RESOLUTION_NOTE" in similar
    assert refs["sens_r_a"] in similar
    assert "SENSITIVE_REVIEWED_NOTE_A" in similar


def test_unreviewed_sensitive_complaints_are_excluded(env):
    client, h, refs = env
    # Excluded for the assigned officer across similar, direct status, and summary.
    similar_a = ask(client, h["a"], "similar cases", refs["a1"])
    assert refs["sens_u_a"] not in similar_a
    assert "SENSITIVE_UNREVIEWED_NOTE_A" not in similar_a

    direct_a = ask(client, h["a"], f"status {refs['sens_u_a']}")
    assert refs["sens_u_a"] not in direct_a
    assert "could not find" in direct_a.lower()

    summary_a = ask(client, h["a"], "summary")
    assert summary_a.startswith("3 complaints")  # a1, a2, sens_r_a only

    # Excluded from similar-case suggestions for admin and verifier too.
    for role_key in ("admin", "verifier"):
        sim = ask(client, h[role_key], "similar cases", refs["a1"])
        assert refs["sens_u_a"] not in sim
        assert refs["sens_u_b"] not in sim
        assert "SENSITIVE_UNREVIEWED_NOTE_A" not in sim
        assert "SENSITIVE_UNREVIEWED_NOTE_B" not in sim


def test_admin_and_verifier_permissions_preserved(env):
    client, h, refs = env
    # Admin retains full visibility across all complaints and similar cases.
    assert refs["a1"] in ask(client, h["admin"], f"status {refs['a1']}")
    assert refs["b1"] in ask(client, h["admin"], f"status {refs['b1']}")
    assert refs["sens_u_a"] in ask(client, h["admin"], f"status {refs['sens_u_a']}")
    q_adm = client.get("/api/staff/complaints", headers=h["admin"])
    assert q_adm.status_code == 200
    adm_ids = {c["ref"] for c in q_adm.json()}
    assert {refs["a1"], refs["a2"], refs["b1"], refs["sens_u_a"], refs["sens_u_b"], refs["sens_r_a"]} <= adm_ids
    sim_adm = ask(client, h["admin"], "similar cases", refs["a1"])
    assert refs["b1"] in sim_adm
    assert "OFF_B_PRIVATE_RESOLUTION_NOTE" in sim_adm

    # AI-first verification rule: verifier sees ONLY sensitive (or Admin-escalated) complaints.
    q_ver = client.get("/api/staff/complaints", headers=h["verifier"])
    assert q_ver.status_code == 200
    ver_ids = {c["ref"] for c in q_ver.json()}
    assert {refs["sens_u_a"], refs["sens_u_b"], refs["sens_r_a"]} <= ver_ids
    assert refs["a1"] not in ver_ids and refs["a2"] not in ver_ids and refs["b1"] not in ver_ids
    assert refs["sens_u_a"] in ask(client, h["verifier"], f"status {refs['sens_u_a']}")
    assert "could not find" in ask(client, h["verifier"], f"status {refs['a1']}").lower()
