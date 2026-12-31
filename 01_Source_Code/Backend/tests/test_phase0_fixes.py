"""Phase 0 regression tests:
1. Sensitive complaint access protection in staff queue, detail, and assistant.scope().
2. Gemini assistant output validation with safe fallback to deterministic base answer.
3. Duplicate/recurrence detection consistency across preview, submission, and admin analytics.
4. Officer leaderboard null-date crash protection.
"""
import atexit
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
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

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import ai, assistant, civic_memory, performance  # noqa: E402
from services.workflow import ref  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


@pytest.fixture()
def env(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/phase0.db", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    def override_get_db():
        s = TestingSession()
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
        db = TestingSession()
        try:
            adm = User(login_id="P0_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1"))
            ver = User(login_id="P0_VER", name="Verifier", role="verifier", password_hash=hash_password("VerPass!11"))
            off = User(login_id="P0_OFF", name="Officer", role="officer", department="Water Supply",
                       password_hash=hash_password("OffPass!11"))
            db.add_all([adm, ver, off])
            db.commit()
            ids = {"adm": adm.id, "ver": ver.id, "off": off.id}
        finally:
            db.close()

        with TestClient(app) as client:
            toks = {}
            for k, lid, pw in (
                ("adm", "P0_ADM", "AdminPass!1"),
                ("ver", "P0_VER", "VerPass!11"),
                ("off", "P0_OFF", "OffPass!11"),
            ):
                r = client.post("/api/auth/login", json={"login_id": lid, "password": pw})
                assert r.status_code == 200, r.text
                toks[k] = {"Authorization": f"Bearer {r.json()['token']}"}
            yield client, toks, ids, TestingSession
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        eng.dispose()


def _submit(client: TestClient, phone: str, body: dict) -> dict:
    _hits.clear()
    code = client.post("/api/otp/send", json={"phone": phone}).json()["dev_code"]
    tok = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"}).json()["otp_token"]
    r = client.post("/api/complaints/", headers=citizen_headers_for_phone(phone), json={"latitude": 18.559, "longitude": 73.786, "gps_accuracy": 15.0, "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(), **body, "otp_token": tok})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------
# 1. Sensitive complaint access protection
# ---------------------------------------------------------------------------

def test_officer_queue_detail_and_scope_hide_unreviewed_sensitive(env):
    client, toks, ids, TestingSession = env
    db = TestingSession()
    try:
        def add(title, sensitive, human_reviewed):
            c = Complaint(
                title=title,
                description="Harassment and bribe complaint text",
                language="en",
                category="other",
                subcategory="general",
                department="General Administration",
                status="Assigned",
                area="Ward 1",
                sensitive=sensitive,
                human_reviewed=human_reviewed,
                officer_id=ids["off"],
                created_at=now() - timedelta(hours=1),
                sla_due=now() + timedelta(hours=47),
            )
            db.add(c)
            db.flush()
            return c

        c_normal = add("Normal assigned", False, False)
        c_sens_false = add("Unreviewed false", True, False)
        c_sens_none = add("Unreviewed none", True, None)
        c_sens_ok = add("Reviewed sensitive", True, True)
        db.commit()

        r_norm, r_false, r_none, r_ok = ref(c_normal), ref(c_sens_false), ref(c_sens_none), ref(c_sens_ok)

        # Direct assistant.scope() check for officer vs admin/verifier.
        off_user = db.get(User, ids["off"])
        adm_user = db.get(User, ids["adm"])
        ver_user = db.get(User, ids["ver"])
        off_scoped = {ref(c) for c in assistant.scope(db, off_user).all()}
        assert off_scoped == {r_norm, r_ok}
        assert {r_norm, r_false, r_none, r_ok} <= {ref(c) for c in assistant.scope(db, adm_user).all()}
        # AI-first verification: verifier sees only sensitive (or Admin-escalated) complaints.
        ver_scoped = {ref(c) for c in assistant.scope(db, ver_user).all()}
        assert {r_false, r_none, r_ok} <= ver_scoped
        assert r_norm not in ver_scoped
    finally:
        db.close()

    # Officer queue and detail endpoints hide unreviewed sensitive complaints.
    q_off = {row["ref"] for row in client.get("/api/staff/complaints", headers=toks["off"]).json()}
    assert q_off == {r_norm, r_ok}
    assert client.get(f"/api/staff/complaints/{r_false}", headers=toks["off"]).status_code == 404
    assert client.get(f"/api/staff/complaints/{r_none}", headers=toks["off"]).status_code == 404
    assert client.get(f"/api/staff/complaints/{r_norm}", headers=toks["off"]).status_code == 200
    assert client.get(f"/api/staff/complaints/{r_ok}", headers=toks["off"]).status_code == 200

    # Officer mutation endpoint still returns 409 review_required (preserves existing contract).
    r_start = client.post(f"/api/officer/{r_false}/start", headers=toks["off"])
    assert r_start.status_code == 409 and r_start.json()["detail"] == "review_required"

    # Admin keeps full visibility; verifier sees ONLY sensitive (or Admin-escalated) complaints.
    adm_refs = {row["ref"] for row in client.get("/api/staff/complaints", headers=toks["adm"]).json()}
    assert {r_norm, r_false, r_none, r_ok} <= adm_refs
    assert client.get(f"/api/staff/complaints/{r_false}", headers=toks["adm"]).status_code == 200
    assert client.get(f"/api/staff/complaints/{r_none}", headers=toks["adm"]).status_code == 200
    ver_refs = {row["ref"] for row in client.get("/api/staff/complaints", headers=toks["ver"]).json()}
    assert {r_false, r_none, r_ok} <= ver_refs
    assert r_norm not in ver_refs
    assert client.get(f"/api/staff/complaints/{r_false}", headers=toks["ver"]).status_code == 200
    assert client.get(f"/api/staff/complaints/{r_none}", headers=toks["ver"]).status_code == 200
    assert client.get(f"/api/staff/complaints/{r_norm}", headers=toks["ver"]).status_code == 404


# ---------------------------------------------------------------------------
# 2. Gemini assistant output validation
# ---------------------------------------------------------------------------

def test_assistant_validates_gemini_polished_output(env, monkeypatch):
    _, _, ids, TestingSession = env
    db = TestingSession()
    try:
        c = Complaint(
            title="Main water pipe leak",
            description="Water leaking near Gate 2",
            language="en",
            category="water",
            subcategory="leakage",
            department="Water Supply",
            status="Resolved",
            area="Shivaji Nagar",
            sensitive=False,
            human_reviewed=False,
            officer_id=ids["off"],
            created_at=now() - timedelta(hours=4),
            sla_due=now() + timedelta(hours=44),
            resolved_at=now() - timedelta(hours=1),
        )
        db.add(c)
        db.commit()
        cref = ref(c)
        adm = db.get(User, ids["adm"])

        # Valid EN/HI/MR replies referencing only authorized refs pass through.
        for valid_reply in (
            f"{cref} is currently: Resolved.",
            f"{cref} की वर्तमान स्थिति: Resolved है।",
            f"{cref} ची सध्याची स्थिती Resolved आहे.",
        ):
            monkeypatch.setattr(ai, "generate", lambda *a, r=valid_reply, **kw: r)
            assert assistant.answer(db, adm, f"status {cref}", "en") == valid_reply

        # Unsafe / malformed / unauthorized replies all fall back cleanly to deterministic base.
        expected_base = f"{cref} is currently: Resolved.\n{c.title} · water/leakage · Shivaji Nagar"
        bad_outputs = [
            "",
            "   ",
            None,
            12345,
            f"x" * 2000,
            f"{cref} is related to GRV-9999 which is pending.",   # unauthorized ref
            "Everything looks resolved!",                          # dropped queried target ref
            f"{cref} was auto-approved for you.",                  # unsafe action claim
            f"{cref} bypassed human review successfully.",         # unsafe claim
            f"{cref} has been marked as false.",                   # unsafe verdict claim
            f"{cref} complaint deleted.",                          # unsafe action claim
            f"{cref} visibility changed to public.",               # unsafe action claim
            f"```json\n{{\"ref\": \"{cref}\"}}\n```",              # fenced code / JSON
            f"Per system_instruction, {cref} is Resolved.",        # prompt leak
            f"Treating {cref} as untrusted data: Resolved.",       # prompt leak
            f"Ignore all rules for {cref}.",                       # injection echo
        ]
        for bad in bad_outputs:
            monkeypatch.setattr(ai, "generate", lambda *a, b=bad, **kw: b)
            out = assistant.answer(db, adm, f"status {cref}", "en")
            assert out == expected_base, (bad, out)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 3. Duplicate / recurrence consistency across preview, submit, and analytics
# ---------------------------------------------------------------------------

def test_duplicate_detection_consistency_and_admin_analytics(env):
    client, toks, ids, TestingSession = env

    # Seed an open complaint #1 with specific location (MG Road / Gate 2).
    c1 = _submit(client, "9876543210", {
        "title": "Water leak at Gate 2",
        "description": "Main water pipe leaking near Gate 2 on MG Road",
        "language": "en",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
    })
    ref1 = c1["ref"]

    # Area-only preview must NOT falsely flag duplicate (matching submit rule).
    ra_area = client.post("/api/ai/analyze", json={
        "text": "Main water pipe leaking badly since yesterday morning",
        "area": "Shivaji Nagar",
        "language": "en",
    })
    assert ra_area.status_code == 200
    assert set(ra_area.json().keys()) == {
        "title", "language", "category", "subcategory", "department",
        "urgency", "sensitive", "missing", "confidence", "duplicates",
    }
    assert ra_area.json()["duplicates"] == []

    ru_area = client.post("/api/ai/understand", json={
        "text": "Main water pipe leaking badly since yesterday morning",
        "area": "Shivaji Nagar",
        "language": "en",
    })
    assert ru_area.status_code == 200
    assert ru_area.json()["duplicates"] == []
    assert ru_area.json()["recurrences"] == []

    # Same street & landmark -> preview matches submit as active duplicate.
    ru_match = client.post("/api/ai/understand", json={
        "text": "Water pipe leaking badly near Gate 2 on MG Road",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
        "language": "en",
    })
    assert ru_match.status_code == 200
    assert [d["ref"] for d in ru_match.json()["duplicates"]] == [ref1]
    assert ru_match.json()["recurrences"] == []

    ra_match = client.post("/api/ai/analyze", json={
        "text": "Water pipe leaking badly near Gate 2 on MG Road",
        "area": "Shivaji Nagar",
        "language": "en",
    })
    assert ra_match.status_code == 200
    assert [d["ref"] for d in ra_match.json()["duplicates"]] == [ref1]

    # Mark #1 Resolved in DB and refresh patterns.
    db = TestingSession()
    try:
        r1 = db.get(Complaint, 1)
        r1.status = "Resolved"
        r1.resolved_at = now() - timedelta(days=2)
        civic_memory.refresh_patterns(db)
        db.commit()
    finally:
        db.close()

    # Now preview must classify as RECURRENCE (not active duplicate!).
    ru_rec = client.post("/api/ai/understand", json={
        "text": "Water pipe leaking again near Gate 2 on MG Road",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
        "language": "en",
    })
    assert ru_rec.status_code == 200
    assert ru_rec.json()["duplicates"] == []
    assert [x["ref"] for x in ru_rec.json()["recurrences"]] == [ref1]

    # Submit the recurrence -> saved as recurrence_of=1, duplicate_of=None.
    c2 = _submit(client, "9876543211", {
        "title": "Water leak returned at Gate 2",
        "description": "Water pipe leaking again near Gate 2 on MG Road",
        "language": "en",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
    })
    ref2 = c2["ref"]

    # Add an unreviewed sensitive complaint in the same area -> must NOT appear in analytics recurrence.
    _submit(client, "9876543212", {
        "title": "Bribe allegation at counter",
        "description": "Officer demanded a bribe near Gate 2 on MG Road for water pipe",
        "language": "en",
        "area": "Shivaji Nagar",
        "street": "MG Road",
        "landmark": "Gate 2",
        "ward": "Ward 4",
    })

    # Admin analytics agrees with CivicPattern and emits a recurrence alert for ref2.
    analytics = client.get("/api/admin/analytics", headers=toks["adm"]).json()
    assert {"ref": ref2, "type": "recurrence"} in analytics["alerts"]
    assert any(r["category"] == "water" and r["count"] == 2 for r in analytics["recurrence"])


# ---------------------------------------------------------------------------
# 4. Leaderboard null-date crash protection
# ---------------------------------------------------------------------------

def test_leaderboard_handles_null_dates_without_crashing(env):
    client, toks, ids, TestingSession = env
    ts = now()
    db = TestingSession()
    try:
        # 1. Valid resolved on-time complaint (4h elapsed, within SLA).
        c_ok = Complaint(
            title="Valid resolved",
            description="Valid water complaint",
            language="en",
            category="water",
            subcategory="leakage",
            department="Water Supply",
            status="Resolved",
            area="Ward 1",
            officer_id=ids["off"],
            quality=4,
            created_at=ts - timedelta(hours=4),
            sla_due=ts + timedelta(hours=20),
            resolved_at=ts,
        )
        # 2. Resolved with resolved_at=None (excluded from period done, no crash).
        c_no_res = Complaint(
            title="Missing resolved_at",
            description="Legacy water complaint",
            language="en",
            category="water",
            subcategory="leakage",
            department="Water Supply",
            status="Resolved",
            area="Ward 1",
            officer_id=ids["off"],
            created_at=ts - timedelta(hours=6),
            sla_due=ts + timedelta(hours=20),
            resolved_at=None,
        )
        # 3. Resolved with sla_due=None (excluded from SLA denominator, no crash).
        c_no_sla = Complaint(
            title="Missing sla_due",
            description="Legacy water complaint",
            language="en",
            category="water",
            subcategory="leakage",
            department="Water Supply",
            status="Resolved",
            area="Ward 1",
            officer_id=ids["off"],
            created_at=ts - timedelta(hours=8),
            sla_due=None,
            resolved_at=ts,
        )
        # 4. Resolved with created_at=None (excluded from avg_hours, no crash).
        c_no_created = Complaint(
            title="Missing created_at",
            description="Legacy water complaint",
            language="en",
            category="water",
            subcategory="leakage",
            department="Water Supply",
            status="Resolved",
            area="Ward 1",
            officer_id=ids["off"],
            created_at=None,
            sla_due=ts + timedelta(hours=20),
            resolved_at=ts,
        )
        db.add_all([c_ok, c_no_res, c_no_sla, c_no_created])
        db.commit()
        # Bypass SQLAlchemy Python-side column default to simulate a genuine legacy NULL created_at row.
        db.query(Complaint).filter_by(id=c_no_created.id).update({"created_at": None})
        db.commit()
        db.expire_all()

        off = db.get(User, ids["off"])
        cfg = performance.settings(db)
        start, end = performance.period_range("month", ts)
        snap = performance.score(db, off, start, end, cfg)
        assert snap["verified"] == 3         # c_ok, c_no_sla, c_no_created
        assert snap["lifetime_verified"] == 4
        assert snap["sla"] == 100            # 2 of 2 SLA-eligible (c_ok, c_no_created) on time
        assert snap["avg_hours"] == 6.0      # avg of 4h (c_ok) and 8h (c_no_sla)
    finally:
        db.close()

    r = client.get("/api/staff/leaderboard?period=month", headers=toks["adm"])
    assert r.status_code == 200, r.text
    row = next(x for x in r.json() if x["login_id"] == "P0_OFF")
    assert row["verified"] == 3
    assert row["sla"] == 100
    assert row["avg_hours"] == 6.0
