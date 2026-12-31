"""Integration and reliability regression tests for Task 12."""
import atexit
import json
import os
import re
import shutil
import sqlite3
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
os.environ.setdefault("GEMINI_API_KEY", "")
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

import pytest  # noqa: E402
from sqlalchemy import create_engine, event, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

import database  # noqa: E402
from main import app  # noqa: E402


def test_sqlite_foreign_keys_are_enforced(tmp_path):
    db_path = tmp_path / "fk.db"
    eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    try:
        database.Base.metadata.create_all(bind=eng)
        with eng.begin() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text(
                    "INSERT INTO evidence (complaint_id, kind, path, sha256) VALUES (99999, 'after', 'x', 'abc')"
                ))
    finally:
        eng.dispose()


def test_i18n_parity_and_complete_backend_error_code_coverage():
    i18n_dir = REPO_ROOT / "frontend" / "src" / "i18n"
    dicts = {lang: json.loads((i18n_dir / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "hi", "mr")}
    all_keys = set(dicts["en"]) | set(dicts["hi"]) | set(dicts["mr"])
    for lang in ("en", "hi", "mr"):
        assert set(dicts[lang]) == all_keys, f"Parity mismatch in {lang}"

    err_codes = set()
    for p in (list((BACKEND_DIR / "routers").glob("*.py")) + list((BACKEND_DIR / "services").glob("*.py")) + [BACKEND_DIR / "security.py"]):
        for m in re.finditer(r'HTTPException\(\s*\d+\s*,\s*"([^"]+)"\s*\)', p.read_text(encoding="utf-8")):
            err_codes.add(m.group(1))
    for code in sorted(err_codes):
        for lang in ("en", "hi", "mr"):
            assert f"e.{code}" in dicts[lang], f"Missing e.{code} in {lang}.json"

    for m in re.finditer(r'flags\.append\("([^"]+)"\)', (BACKEND_DIR / "services" / "evidence.py").read_text(encoding="utf-8")):
        flag = m.group(1)
        for lang in ("en", "hi", "mr"):
            assert f"f.{flag}" in dicts[lang], f"Missing f.{flag} in {lang}.json"


def test_registered_fastapi_routes_match_all_frontend_api_calls():
    registered = set()
    # Use OpenAPI schema because FastAPI >=0.168 wraps include_router entries as _IncludedRouter in app.routes.
    for path, ops in app.openapi().get("paths", {}).items():
        if path.startswith("/api/"):
            norm = re.sub(r"\{[^}]+\}", "{p}", path)
            for method in ops:
                upper = method.upper()
                if upper in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                    registered.add((upper, norm))

    expected = {
        ("GET", "/api/public/stats"),
        ("GET", "/api/public/complaints"),
        ("GET", "/api/public/photos/{p}"),
        ("GET", "/api/meta"),
        ("POST", "/api/ai/transcribe"),
        ("POST", "/api/otp/send"),
        ("POST", "/api/otp/verify"),
        ("POST", "/api/ai/analyze"),
        ("POST", "/api/complaints/"),
        ("POST", "/api/complaints/{p}/photo"),
        ("POST", "/api/complaints/track"),
        ("POST", "/api/complaints/feedback"),
        ("POST", "/api/complaints/reopen"),
        ("POST", "/api/ai/citizen"),
        ("POST", "/api/auth/login"),
        ("POST", "/api/auth/logout"),
        ("POST", "/api/auth/forgot"),
        ("POST", "/api/auth/password"),
        ("PUT", "/api/auth/language/{p}"),
        ("GET", "/api/staff/notifications"),
        ("POST", "/api/staff/notifications/read"),
        ("GET", "/api/staff/complaints"),
        ("GET", "/api/staff/complaints/{p}"),
        ("GET", "/api/staff/photos/{p}"),
        ("POST", "/api/ai/staff"),
        ("GET", "/api/staff/leaderboard"),
        ("POST", "/api/officer/{p}/start"),
        ("POST", "/api/officer/{p}/progress"),
        ("POST", "/api/officer/{p}/evidence"),
        ("POST", "/api/officer/{p}/submit"),
        ("POST", "/api/verifier/{p}/photo"),
        ("POST", "/api/verifier/{p}/inspect"),
        ("POST", "/api/verifier/{p}/review"),
        ("GET", "/api/admin/users"),
        ("POST", "/api/admin/users"),
        ("PATCH", "/api/admin/users/{p}"),
        ("POST", "/api/admin/complaints/{p}/assign"),
        ("POST", "/api/admin/complaints/{p}/decide"),
        ("POST", "/api/admin/visibility"),
        ("GET", "/api/admin/analytics"),
        ("GET", "/api/admin/audit"),
        ("GET", "/api/admin/settings"),
        ("PUT", "/api/admin/settings"),
        ("GET", "/api/admin/rewards"),
        ("POST", "/api/admin/rewards/approve"),
    }
    missing = expected - registered
    assert not missing, f"Missing routes: {sorted(missing)}"


def test_sqlite_pragma_helper_enables_fk_on_stdlib_connection():
    conn = sqlite3.connect(":memory:")
    try:
        database._enable_sqlite_foreign_keys(conn, None)
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()
