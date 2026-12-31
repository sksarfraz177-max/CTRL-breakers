"""Phase 2D backend hardening regression tests:
1. Legacy SLA endpoint (`PUT /api/admin/categories/sla`) fallback vs HTTP 409 rejection.
2. Custom category/subcategory offline classification using literal policy keywords
   (EN + Devanagari), regex metacharacter safety, ambiguous tie handling, disabled
   baseline category handling, protected sensitive baseline preservation,
   extra_sensitive_keywords, and end-to-end analyze/understand/submit consistency.

Uses strictly isolated temporary SQLite databases (never touches hackfusion.db or demo.db).
"""
import atexit
import copy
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
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, PolicyVersion, Setting, User  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import agents, policy_conflicts  # noqa: E402
from tests.citizen_auth_helpers import citizen_headers_for_phone


@pytest.fixture()
def env(tmp_path):
    eng = create_engine(
        f"sqlite:///{tmp_path}/p2d.db",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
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
            db.add_all([
                User(login_id="P2D_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1")),
                User(login_id="P2D_OFF", name="Officer", role="officer", department="Water Supply",
                     password_hash=hash_password("OffPass!11")),
            ])
            db.commit()
        finally:
            db.close()

        with TestClient(app) as client:
            r = client.post("/api/auth/login", json={"login_id": "P2D_ADM", "password": "AdminPass!1"})
            assert r.status_code == 200, r.text
            adm = {"Authorization": f"Bearer {r.json()['token']}"}
            yield client, adm, TestingSession
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[database.get_db] = prev
        else:
            app.dependency_overrides.pop(database.get_db, None)
        eng.dispose()


def _otp_token(client: TestClient, phone: str = "9876500099") -> str:
    s = client.post("/api/otp/send", json={"phone": phone})
    assert s.status_code == 200, s.text
    code = s.json()["dev_code"]
    v = client.post("/api/otp/verify", json={"phone": phone, "code": code, "purpose": "submit"})
    assert v.status_code == 200, v.text
    return v.json()["otp_token"]


def _publish_doc(client: TestClient, adm: dict, name: str, doc: dict, effective_from: str | None = None) -> int:
    c = client.post("/api/admin/policies", headers=adm, json={"name": name, "policy_document": doc})
    assert c.status_code == 200, c.text
    pid = c.json()["id"]
    sr = client.post(f"/api/admin/policies/{pid}/submit-review", headers=adm)
    assert sr.status_code == 200, sr.text
    payload: dict = {"acknowledgements": []}
    if effective_from is not None:
        payload["effective_from"] = effective_from
    pub = client.post(f"/api/admin/policies/{pid}/publish", headers=adm, json=payload)
    assert pub.status_code == 200, pub.text
    return pid


def test_legacy_sla_fallback_then_409_when_policy_active(env):
    client, adm, Session = env

    # 1. No versioned policies -> fallback works.
    r1 = client.put("/api/admin/categories/sla", headers=adm, json={"overrides": {"water": 36}})
    assert r1.status_code == 200, r1.text
    assert r1.json() == {"ok": True, "overrides": {"water": 36}}

    # 2. Draft & in_review policies do NOT block legacy SLA.
    doc = policy_conflicts.baseline_policy_document()
    d = client.post("/api/admin/policies", headers=adm, json={"name": "Draft Only", "policy_document": doc})
    assert d.status_code == 200
    did = d.json()["id"]
    assert client.post(f"/api/admin/policies/{did}/submit-review", headers=adm).status_code == 200
    r2 = client.put("/api/admin/categories/sla", headers=adm, json={"overrides": {"water": 40}})
    assert r2.status_code == 200, r2.text
    assert r2.json()["overrides"]["water"] == 40

    # 3. Future-scheduled policy (not yet effective) does NOT block legacy SLA either.
    future_iso = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    pub_future = client.post(
        f"/api/admin/policies/{did}/publish",
        headers=adm,
        json={"effective_from": future_iso, "acknowledgements": []},
    )
    assert pub_future.status_code == 200, pub_future.text
    r3 = client.put("/api/admin/categories/sla", headers=adm, json={"overrides": {"water": 44}})
    assert r3.status_code == 200, r3.text
    assert r3.json()["overrides"]["water"] == 44

    # 4. Immediate active published policy -> HTTP 409 policy_managed_sla and NO mutation.
    _publish_doc(client, adm, "Active v2", doc)
    r4 = client.put("/api/admin/categories/sla", headers=adm, json={"overrides": {"water": 12}})
    assert r4.status_code == 409, r4.text
    assert r4.json()["detail"] == "policy_managed_sla"

    db = Session()
    try:
        setting = db.get(Setting, "category_sla")
        assert setting is not None and setting.value["water"] == 44
        assert db.query(PolicyVersion).count() == 2
    finally:
        db.close()


def test_custom_category_literal_multilingual_classification():
    doc = policy_conflicts.baseline_policy_document()
    doc["categories"]["parks"] = {
        "department": "Parks & Gardens",
        "sla_hours": 96,
        "enabled": True,
        "generic_keywords": ["garden", "park", "उद्यान", "बगीचा"],
        "subcategories": {
            "maintenance": {
                "keywords": ["broken bench", "park swing", "उद्यानातील बाक", "(a+)+$"],
                "enabled": True,
            },
            "trees": {
                "keywords": ["fallen tree", "dead tree", "झाड पडले"],
                "enabled": True,
            },
        },
        "escalation_tiers": [],
    }

    # Baseline unchanged when policy_doc is None.
    base_res = agents._offline_classify("Big water pipe leakage in our street")
    assert base_res["category"] == "water"
    assert base_res["subcategory"] == "leakage"

    # English custom category match.
    en_res = agents._offline_classify("There is a broken bench in our neighborhood garden", policy_doc=doc)
    assert en_res["category"] == "parks"
    assert en_res["subcategory"] == "maintenance"
    assert en_res["uncertain"] is False

    # Marathi/Devanagari custom category match.
    mr_res = agents._offline_classify("आमच्या परिसरात झाड पडले आहे आणि रस्ता बंद झाला", policy_doc=doc)
    assert mr_res["category"] == "parks"
    assert mr_res["subcategory"] == "trees"

    # Regex metacharacters never crash or behave as regex wildcards.
    regex_safe = agents._offline_classify("aaaaaaaaaaaaaaaaaaaaaaaaaaa!", policy_doc=doc)
    assert regex_safe["category"] == "other"
    assert regex_safe["uncertain"] is True

    # Baseline water classification remains intact alongside custom category.
    still_water = agents._offline_classify("Main water pipeline burst and leaking heavily", policy_doc=doc)
    assert still_water["category"] == "water"
    assert still_water["subcategory"] == "leakage"


def test_ambiguous_custom_tie_and_disabled_category():
    doc = policy_conflicts.baseline_policy_document()
    doc["categories"]["parks"] = {
        "department": "Parks & Gardens",
        "sla_hours": 96,
        "enabled": True,
        "generic_keywords": [],
        "subcategories": {
            "seating": {"keywords": ["seating"], "enabled": True},
        },
        "escalation_tiers": [],
    }
    doc["categories"]["markets"] = {
        "department": "Municipal Markets",
        "sla_hours": 72,
        "enabled": True,
        "generic_keywords": [],
        "subcategories": {
            "stalls": {"keywords": ["stalls"], "enabled": True},
        },
        "escalation_tiers": [],
    }

    # Exact score tie between two custom categories -> uncertain other/general.
    tie = agents._offline_classify("seating stalls", policy_doc=doc)
    assert tie["category"] == "other"
    assert tie["subcategory"] == "general"
    assert tie["uncertain"] is True
    assert tie["reason"] in ("ambiguous_tie", "multiple_issues_ambiguous")

    # Disabled baseline category is skipped cleanly.
    doc_disabled = copy.deepcopy(doc)
    doc_disabled["categories"]["health"]["enabled"] = False
    res = agents._offline_classify("No doctor available at clinic and fogging needed", policy_doc=doc_disabled)
    assert res["category"] != "health"


def test_sensitive_protection_cannot_be_overridden_by_custom_category():
    doc = policy_conflicts.baseline_policy_document()
    doc["categories"]["parks"] = {
        "department": "Parks & Gardens",
        "sla_hours": 96,
        "enabled": True,
        "generic_keywords": ["park"],
        "subcategories": {
            "maintenance": {"keywords": ["broken bench"], "enabled": True},
        },
        "escalation_tiers": [],
    }
    doc["extra_sensitive_keywords"] = ["illegal dumping syndicate"]

    # Baseline protected sensitive term + custom category match -> MUST remain sensitive=True, urgency=high.
    r1 = agents.analyze(
        "Officer demanded a bribe near the broken bench in the park",
        "Ward 4",
        [],
        policy_doc=doc,
        effective_dept_map={"parks": "Parks & Gardens"},
        effective_sla_map={"parks": 96},
    )
    assert r1["category"] == "parks"
    assert r1["sensitive"] is True
    assert r1["urgency"] == "high"
    assert r1["understanding"]["human_review_required"] is True

    # Extra policy sensitive keyword also flags sensitive=True, urgency=high.
    r2 = agents.analyze(
        "Saw an illegal dumping syndicate operating near the park",
        "Ward 4",
        [],
        policy_doc=doc,
        effective_dept_map={"parks": "Parks & Gardens"},
        effective_sla_map={"parks": 96},
    )
    assert r2["sensitive"] is True
    assert r2["urgency"] == "high"


def test_end_to_end_custom_category_preview_and_submit_consistency(env):
    client, adm, Session = env
    doc = policy_conflicts.baseline_policy_document()
    doc["categories"]["parks"] = {
        "department": "Parks & Gardens",
        "sla_hours": 60,
        "enabled": True,
        "generic_keywords": ["park", "garden"],
        "subcategories": {
            "maintenance": {"keywords": ["broken bench", "park swing"], "enabled": True},
        },
        "escalation_tiers": [],
    }
    pid = _publish_doc(client, adm, "Parks Policy v1", doc)

    text = "There is a broken bench and damaged park swing in Central Park near Sector 5."
    # /api/ai/analyze keeps exact 10 keys and classifies custom category.
    a = client.post("/api/ai/analyze", json={"text": text, "area": "Sector 5"})
    assert a.status_code == 200, a.text
    a_json = a.json()
    assert set(a_json.keys()) == {
        "title", "language", "category", "subcategory", "department",
        "urgency", "sensitive", "missing", "confidence", "duplicates",
    }
    assert a_json["category"] == "parks"
    assert a_json["subcategory"] == "maintenance"
    assert a_json["department"] == "Parks & Gardens"

    # /api/ai/understand agrees with analyze.
    u = client.post("/api/ai/understand", json={"text": text, "area": "Sector 5", "language": "en"})
    assert u.status_code == 200, u.text
    u_json = u.json()
    assert u_json["category"] == "parks"
    assert u_json["subcategory"] == "maintenance"
    assert u_json["department"] == "Parks & Gardens"

    # Submission routes consistently with policy snapshot and SLA trace.
    tok = _otp_token(client)
    sub = client.post(
        "/api/complaints/",
        headers=citizen_headers_for_phone("9876500099"),
        json={
            "otp_token": tok,
            "title": "Broken bench in park",
            "description": text,
            "area": "Sector 5",
            "language": "en",
            "latitude": 18.559,
            "longitude": 73.786,
            "gps_accuracy": 15.0,
            "gps_captured_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        },
    )
    assert sub.status_code == 200, sub.text

    db = Session()
    try:
        c = db.query(Complaint).order_by(Complaint.id.desc()).first()
        assert c is not None
        assert c.category == "parks"
        assert c.subcategory == "maintenance"
        assert c.department == "Parks & Gardens"
        assert c.policy_version_id == pid
        assert c.policy_snapshot["sla_hours"] == 60
        assert c.policy_snapshot["department"] == "Parks & Gardens"
        routing_entries = [t for t in (c.ai_trace or []) if t.get("agent") == "routing"]
        assert routing_entries and routing_entries[0]["out"]["sla_hours"] == 60
    finally:
        db.close()
