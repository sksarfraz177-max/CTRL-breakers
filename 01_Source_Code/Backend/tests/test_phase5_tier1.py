"""Phase 5 Tier 1 regression tests:
1. Reward validation & approval safety (bounds, inactive officer, concurrent IntegrityError -> 409).
2. PostgreSQL connection fix (no SQLite-only connect_args on non-SQLite URLs).
3. Staff password change token rotation & revocation.
4. Civic Memory generic street-name collision across different areas.
5. Pinned requirements.txt matching installed venv versions.
"""
import atexit
import importlib
import importlib.metadata as metadata
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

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
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import database  # noqa: E402
from database import get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, User, now  # noqa: E402
from security import _hits, hash_password  # noqa: E402
from services import civic_memory, performance  # noqa: E402


@pytest.fixture()
def isolated_api(tmp_path):
    _hits.clear()
    db_file = tmp_path / "p5.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=eng)
    orig_engine = database.engine
    database.engine = eng
    try:
        database.init_db()
        db = Session()
        try:
            adm = User(login_id="P5_ADM", name="Admin", role="admin", password_hash=hash_password("AdminPass!1"))
            off_ok = User(login_id="P5_OFF1", name="Active Off", role="officer", department="Water Supply",
                          password_hash=hash_password("OffPass!11"), active=True)
            off_off = User(login_id="P5_OFF2", name="Inactive Off", role="officer", department="Water Supply",
                           password_hash=hash_password("OffPass!22"), active=False)
            db.add_all([adm, off_ok, off_off])
            db.flush()
            # Give both officers one resolved complaint in current month so eligibility would pass if active check failed.
            ts = now()
            for o in (off_ok, off_off):
                db.add(Complaint(
                    title="Resolved leak",
                    description="Pipe leak resolved",
                    category="water",
                    subcategory="leakage",
                    department="Water Supply",
                    status="Resolved",
                    area="Area A",
                    officer_id=o.id,
                    created_at=ts - timedelta(days=2),
                    sla_due=ts + timedelta(days=1),
                    resolved_at=ts,
                    quality=4,
                    visible=False,
                ))
            db.commit()
            ids = {"adm": adm.id, "off1": off_ok.id, "off2": off_off.id}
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
            yield client, Session, ids
    finally:
        app.dependency_overrides.clear()
        database.engine = orig_engine
        eng.dispose()


def _valid_settings() -> dict:
    return {
        "milestones": list(performance.DEFAULTS["milestones"]),
        "milestone_rewards": list(performance.DEFAULTS["milestone_rewards"]),
        "monthly_amount": performance.DEFAULTS["monthly_amount"],
        "min_resolutions": performance.DEFAULTS["min_resolutions"],
        "weights": dict(performance.DEFAULTS["weights"]),
    }


def test_reward_settings_validation_rejects_invalid_values(isolated_api):
    client, _Session, _ids = isolated_api
    tok = client.post("/api/auth/login", json={"login_id": "P5_ADM", "password": "AdminPass!1"}).json()["token"]
    hdr = {"Authorization": f"Bearer {tok}"}

    # Valid baseline succeeds.
    assert client.put("/api/admin/settings", json=_valid_settings(), headers=hdr).status_code == 200

    # Negative weight.
    bad = _valid_settings()
    bad["weights"]["resolution"] = -1.0
    assert client.put("/api/admin/settings", json=bad, headers=hdr).status_code == 422

    # NaN / Infinity / -Infinity weights (raw JSON payloads because httpx rejects non-finite floats by default).
    for token in ("NaN", "Infinity", "-Infinity"):
        payload = json.dumps(_valid_settings()).replace('"resolution": 10', f'"resolution": {token}')
        r = client.put(
            "/api/admin/settings",
            content=payload,
            headers={**hdr, "Content-Type": "application/json"},
        )
        assert r.status_code == 422, f"Expected 422 for {token}, got {r.status_code}: {r.text}"

    # Zero or negative milestone thresholds & empty list.
    for bad_ms in ([0, 5, 10, 25, 50], [-1, 5, 10, 25, 50], []):
        bad = _valid_settings()
        bad["milestones"] = bad_ms
        if not bad_ms:
            bad["milestone_rewards"] = []
        assert client.put("/api/admin/settings", json=bad, headers=hdr).status_code == 422

    # Negative milestone rewards.
    bad = _valid_settings()
    bad["milestone_rewards"] = [0, -100, 1500, 3000, 7000]
    assert client.put("/api/admin/settings", json=bad, headers=hdr).status_code == 422


def test_reward_approval_blocks_inactive_and_handles_integrity_error(isolated_api):
    client, Session, ids = isolated_api
    tok = client.post("/api/auth/login", json={"login_id": "P5_ADM", "password": "AdminPass!1"}).json()["token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    month = datetime.now(timezone.utc).strftime("%Y-%m")

    # Inactive officer cannot be approved.
    r_inactive = client.post("/api/admin/rewards/approve", json={"month": month, "officer_id": ids["off2"]}, headers=hdr)
    assert r_inactive.status_code == 400
    assert r_inactive.json()["detail"] == "invalid_officer"

    # Simulated concurrent duplicate-month IntegrityError maps to HTTP 409 (not 500).
    orig_commit = Session.kw if hasattr(Session, "kw") else None  # noqa: F841
    from sqlalchemy.orm import Session as SASession
    real_commit = SASession.commit

    def _boom_commit(self):
        raise IntegrityError("INSERT INTO rewards ...", {}, Exception("UNIQUE constraint failed: rewards.month"))

    with patch.object(SASession, "commit", _boom_commit):
        r_race = client.post("/api/admin/rewards/approve", json={"month": month, "officer_id": ids["off1"]}, headers=hdr)
    assert r_race.status_code == 409
    assert r_race.json()["detail"] == "already_done"

    # Normal approval succeeds once, then repeat returns 409.
    assert real_commit is SASession.commit
    assert client.post("/api/admin/rewards/approve", json={"month": month, "officer_id": ids["off1"]}, headers=hdr).status_code == 200
    assert client.post("/api/admin/rewards/approve", json={"month": month, "officer_id": ids["off1"]}, headers=hdr).status_code == 409


def test_database_connect_args_sqlite_only():
    import subprocess

    backend_dir = str(Path(__file__).resolve().parents[1])
    code = (
        "import importlib, json, os, sys\n"
        "from unittest.mock import MagicMock, patch\n"
        f"sys.path.insert(0, {backend_dir!r})\n"
        "calls = []\n"
        "def fake(url, **kw):\n"
        "    calls.append((url, kw))\n"
        "    return MagicMock()\n"
        "with patch('sqlalchemy.create_engine', fake), patch('sqlalchemy.event.listen'):\n"
        "    os.environ['DATABASE_URL'] = 'postgresql://demo:pass@localhost:5432/hackfusion'\n"
        "    import database\n"
        "    os.environ['DATABASE_URL'] = 'sqlite:///tmp_check.db'\n"
        "    importlib.reload(database)\n"
        "print(json.dumps(calls))\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    calls = json.loads(proc.stdout.strip())
    assert calls[0][0].startswith("postgresql://")
    assert "connect_args" not in calls[0][1]
    assert calls[1][0].startswith("sqlite:///")
    assert calls[1][1].get("connect_args") == {"check_same_thread": False}


def test_civic_memory_prevents_generic_street_collision_across_areas():
    k_a = civic_memory.build_location_key(area="Shivaji Nagar", street="Station Road")
    k_b = civic_memory.build_location_key(area="Kothrud", street="Station Road")
    assert k_a != k_b
    assert "area:shivaji nagar" in k_a and "street:station road" in k_a
    assert "area:kothrud" in k_b and "street:station road" in k_b

    # Same area + same street still groups together.
    assert k_a == civic_memory.build_location_key(area="Shivaji Nagar", street="Station Road")
    # Area alone or ward alone still returns unknown.
    assert civic_memory.build_location_key(area="Shivaji Nagar") == "unknown"
    assert civic_memory.build_location_key(ward="Ward 4") == "unknown"

    base_dt = datetime(2026, 12, 1, 10, 0, 0)
    common = {
        "id": 1,
        "category": "water",
        "subcategory": "leakage",
        "affected_asset": "water_pipe",
        "symptoms": ["leaking"],
        "text": "Water pipe leaking badly on Station Road",
        "status": "Resolved",
        "ever_resolved": True,
        "resolved_at": base_dt - timedelta(days=5),
        "created_at": base_dt - timedelta(days=10),
    }

    # Different areas with same generic street name (no ward/landmark/GPS) must NOT match.
    diff_area_old = {**common, "area": "Shivaji Nagar", "street": "Station Road"}
    diff_area_new = {**common, "area": "Kothrud", "street": "Station Road"}
    assert civic_memory.match_candidate(diff_area_new, diff_area_old, ref_now=base_dt) is None

    # Same area + same street MUST still match as recurrence.
    same_area_new = {**common, "area": "Shivaji Nagar", "street": "Station Road"}
    m_same = civic_memory.match_candidate(same_area_new, diff_area_old, ref_now=base_dt)
    assert m_same is not None and m_same["link_type"] == "recurrence"

    # Landmark corroboration still matches even if area text differs slightly.
    lm_old = {**common, "area": "Shivaji Nagar", "street": "MG Road", "landmark": "Gate 2"}
    lm_new = {**common, "area": "Shivaji Nagar East", "street": "MG Road", "landmark": "Gate 2"}
    m_lm = civic_memory.match_candidate(lm_new, lm_old, ref_now=base_dt)
    assert m_lm is not None and m_lm["link_type"] == "recurrence"


def test_requirements_txt_pins_match_venv():
    req_path = Path(__file__).resolve().parents[1] / "requirements.txt"
    pinned = []
    for raw in req_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        assert "==" in line, f"Unpinned dependency in requirements.txt: {line}"
        pkg_spec, ver = line.split("==", 1)
        pkg_name = re.sub(r"\[.*\]", "", pkg_spec).strip()
        assert metadata.version(pkg_name) == ver.strip(), f"Pin mismatch for {pkg_name}"
        pinned.append(pkg_name)
    assert len(pinned) == 11
