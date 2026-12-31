"""Regression tests for production config, secret management, security headers, CORS, and docs control."""
import atexit
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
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
from sqlalchemy.orm import sessionmaker  # noqa: E402

import config  # noqa: E402
import security  # noqa: E402
from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from models import Complaint, Evidence, User  # noqa: E402
from security import hash_password  # noqa: E402
from services import evidence  # noqa: E402


def test_env_example_defaults_dev_otp_to_zero():
    env_example = (config.BACKEND_DIR / ".env.example").read_text(encoding="utf-8")
    assert "DEV_OTP=0" in env_example
    assert "DEV_OTP=1" not in env_example


def test_load_env_handles_quotes_and_ignores_cwd(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text('# comment\nHF_TEST_A="hello world"\nHF_TEST_B=raw\nHF_TEST_EMPTY=\n', encoding="utf-8")
    monkeypatch.delenv("HF_TEST_A", raising=False)
    monkeypatch.delenv("HF_TEST_B", raising=False)
    monkeypatch.delenv("HF_TEST_EMPTY", raising=False)
    other_cwd = tmp_path / "elsewhere"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)

    config.load_env(env_file)
    assert os.environ["HF_TEST_A"] == "hello world"
    assert os.environ["HF_TEST_B"] == "raw"
    assert "HF_TEST_EMPTY" not in os.environ


def test_parse_cors_origins_trims_and_drops_blanks():
    assert config.parse_cors_origins(" http://localhost:5173 , , https://app.example.com  ") == [
        "http://localhost:5173",
        "https://app.example.com",
    ]
    assert config.parse_cors_origins("   ,  ") == [config.DEFAULT_CORS_ORIGINS]


def test_dev_otp_and_production_startup_guards(monkeypatch):
    # Local development allows explicit DEV_OTP=1.
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("DEV_OTP", "1")
    monkeypatch.setenv("SECRET_KEY", "short-local-key")
    assert config.is_production() is False
    assert config.dev_otp_enabled() is True
    assert config.docs_enabled() is True
    config.validate_runtime_config()

    # ENV=production forbids DEV_OTP=1 and short SECRET_KEY, disables docs by default.
    monkeypatch.setenv("ENV", "production")
    assert config.is_production() is True
    assert config.dev_otp_enabled() is False
    assert config.docs_enabled() is False
    with pytest.raises(RuntimeError):
        config.validate_runtime_config()

    monkeypatch.setenv("DEV_OTP", "0")
    with pytest.raises(RuntimeError):
        config.validate_runtime_config()

    monkeypatch.setenv("SECRET_KEY", "x" * 32)
    config.validate_runtime_config()

    # Non-localhost CORS origin also triggers production safety mode.
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("CORS_ORIGINS", "https://grievance.example.gov.in")
    monkeypatch.setenv("DEV_OTP", "1")
    assert config.is_production() is True
    assert config.dev_otp_enabled() is False
    with pytest.raises(RuntimeError):
        config.validate_runtime_config()

    # Wildcard CORS origin is treated as non-local.
    monkeypatch.setenv("CORS_ORIGINS", "*")
    assert config.is_production() is True


def test_unknown_missing_env_and_hosting_indicators_fail_closed(monkeypatch):
    for var in config.HOSTING_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")

    # Missing ENV and APP_ENV fail closed to production even with default localhost CORS.
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    assert config.is_production() is True

    # Unknown or misspelled environments fail closed to production.
    for bad in ("staging", "producton", "prod-ish", "dev2", "development staging"):
        monkeypatch.setenv("ENV", bad)
        assert config.is_production() is True, bad

    # Explicit local/dev/test names remain non-production when CORS is local.
    for ok in ("dev", "development", "local", "test"):
        monkeypatch.setenv("ENV", ok)
        assert config.is_production() is False, ok

    # APP_ENV is honored when ENV is unset.
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    assert config.is_production() is False

    # Common hosting indicators force production even if ENV=development.
    monkeypatch.setenv("ENV", "development")
    for var in config.HOSTING_ENV_VARS:
        monkeypatch.setenv(var, "1")
        assert config.is_production() is True, var
        monkeypatch.delenv(var, raising=False)


def test_conflicting_env_and_app_env_fail_closed(monkeypatch):
    for var in config.HOSTING_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")

    for env_val, app_env_val in (
        ("development", "production"),
        ("production", "development"),
        ("dev", "development"),
        ("", "development"),
    ):
        monkeypatch.setenv("ENV", env_val)
        monkeypatch.setenv("APP_ENV", app_env_val)
        assert config.is_production() is True, (env_val, app_env_val)

    # Matching normalized values remain non-production when CORS is local.
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("APP_ENV", " DEVELOPMENT ")
    assert config.is_production() is False


def test_secret_empty_or_short_file_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(security, "BACKEND_DIR", tmp_path)
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    for var in config.HOSTING_ENV_VARS:
        monkeypatch.delenv(var, raising=False)

    secret_file = tmp_path / ".secret_key"
    for content in ("", "   \n", "too-short-secret"):
        secret_file.write_text(content, encoding="utf-8")
        with pytest.raises(RuntimeError):
            security._secret()


def test_secret_concurrent_creation_returns_same_full_secret(monkeypatch, tmp_path):
    monkeypatch.setattr(security, "BACKEND_DIR", tmp_path)
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    for var in config.HOSTING_ENV_VARS:
        monkeypatch.delenv(var, raising=False)

    workers = 8
    barrier = threading.Barrier(workers)

    def run_secret(_):
        barrier.wait(timeout=5)
        return security._secret()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(run_secret, range(workers)))

    assert len(set(results)) == 1
    assert len(results[0]) == 64
    assert list(tmp_path.glob("*.tmp")) == []


def test_production_docs_endpoints_return_404(tmp_path):
    db_url = f"sqlite:///{(tmp_path / 'docs.db').as_posix()}"
    mig = subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"db_url={db_url}", "upgrade", "head"],
        cwd=config.BACKEND_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    assert mig.returncode == 0, mig.stderr or mig.stdout
    env = os.environ.copy()
    env.pop("ENABLE_DOCS", None)
    for var in config.HOSTING_ENV_VARS:
        env.pop(var, None)
    env.update({
        "ENV": "production",
        "DEV_OTP": "0",
        "SECRET_KEY": "p" * 32,
        "CORS_ORIGINS": "https://grievance.example.gov.in",
        "DATABASE_URL": db_url,
        "UPLOAD_DIR": str(tmp_path / "up"),
        "PYTHONPATH": str(config.BACKEND_DIR),
    })
    script = (
        "from fastapi.testclient import TestClient\n"
        "from main import app\n"
        "with TestClient(app) as c:\n"
        "    codes = {p: c.get(p).status_code for p in ('/docs', '/redoc', '/openapi.json')}\n"
        "assert codes == {'/docs': 404, '/redoc': 404, '/openapi.json': 404}, codes\n"
    )
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_production_otp_send_hides_dev_code_and_logs_nothing(monkeypatch, tmp_path, caplog):
    engine = create_engine(f"sqlite:///{tmp_path}/otp.db", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    had_prev = get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(get_db)
    for var in config.HOSTING_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("DEV_OTP", "1")
    monkeypatch.delenv("SMS_WEBHOOK_URL", raising=False)
    security._hits.clear()
    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        with caplog.at_level("DEBUG"):
            with TestClient(app) as client:
                r = client.post("/api/otp/send", json={"phone": "9876543210"})
                assert config.dev_otp_enabled() is False
                assert r.status_code == 503
                assert "dev_code" not in r.json()
                assert re.search(r"\b\d{6}\b", caplog.text) is None

                # Configured webhook path in production must also omit dev_code and avoid logging OTP.
                calls = []

                class _FakeResp:
                    def raise_for_status(self):
                        return None

                def fake_post(url, json, timeout):
                    calls.append((url, json, timeout))
                    return _FakeResp()

                monkeypatch.setenv("SMS_WEBHOOK_URL", "https://sms.invalid/send")
                monkeypatch.setattr("routers.complaints.httpx.post", fake_post)
                r_hook = client.post("/api/otp/send", json={"phone": "9876543211"})
                assert r_hook.status_code == 200
                assert r_hook.json() == {"sent": True}
                assert "dev_code" not in r_hook.json()
                assert len(calls) == 1
                assert calls[0][0] == "https://sms.invalid/send"
                assert calls[0][1]["phone"] == "9876543211"
                assert re.search(r"\b\d{6}\b", caplog.text) is None
    finally:
        security._hits.clear()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_cors_preflight_allows_configured_origin_and_rejects_delete():
    with TestClient(app) as client:
        ok = client.options(
            "/api/meta",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, Authorization",
            },
        )
        assert ok.status_code == 200
        assert ok.headers["access-control-allow-origin"] == "http://localhost:5173"
        assert "DELETE" not in ok.headers.get("access-control-allow-methods", "")

        bad = client.options(
            "/api/meta",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "DELETE",
            },
        )
        assert bad.status_code == 400


def test_database_and_upload_paths_stable_across_cwd(tmp_path):
    other_cwd = tmp_path / "other_dir"
    other_cwd.mkdir()
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env.pop("UPLOAD_DIR", None)
    env["PYTHONPATH"] = str(config.BACKEND_DIR)
    script = (
        "import config, database\n"
        "from services import evidence\n"
        "expected_db = f\"sqlite:///{(config.BACKEND_DIR / 'hackfusion.db').as_posix()}\"\n"
        "expected_up = (config.BACKEND_DIR / 'uploads').resolve()\n"
        "assert database.DATABASE_URL == expected_db, (database.DATABASE_URL, expected_db)\n"
        "assert evidence.ROOT.resolve() == expected_up, (evidence.ROOT, expected_up)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(other_cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_secret_generation_anchored_and_forbidden_in_production(monkeypatch, tmp_path):
    for var in config.HOSTING_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(security, "BACKEND_DIR", tmp_path)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("CORS_ORIGINS", "https://grievance.example.gov.in")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        security._secret()
    assert not (tmp_path / ".secret_key").exists()

    # Local mode generates .secret_key inside BACKEND_DIR, not CWD.
    other_cwd = tmp_path / "cwd"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    sec = security._secret()
    assert len(sec) == 64
    assert (tmp_path / ".secret_key").exists()
    assert not (other_cwd / ".secret_key").exists()
    if os.name == "posix":
        mode = stat.S_IMODE((tmp_path / ".secret_key").stat().st_mode)
        assert mode == 0o600


def test_docs_enabled_respects_explicit_flag(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv("ENABLE_DOCS", raising=False)
    assert config.docs_enabled() is False
    monkeypatch.setenv("ENABLE_DOCS", "true")
    assert config.docs_enabled() is True
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("ENABLE_DOCS", "0")
    assert config.docs_enabled() is False


def test_security_headers_and_hsts(monkeypatch):
    with TestClient(app) as client:
        r = client.get("/api/meta")
        assert r.status_code == 200
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert "default-src 'self'" in r.headers["content-security-policy"]
        assert "strict-transport-security" not in r.headers

        # Untrusted x-forwarded-proto must NOT enable HSTS unless TRUST_PROXY_HEADERS=1.
        monkeypatch.setenv("TRUST_PROXY_HEADERS", "0")
        r_untrusted = client.get("/api/meta", headers={"x-forwarded-proto": "https"})
        assert "strict-transport-security" not in r_untrusted.headers

        monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
        r_https = client.get("/api/meta", headers={"x-forwarded-proto": "https"})
        assert r_https.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"

        # Spoofed leftmost https must NOT enable HSTS when the nearest trusted proxy reports http.
        r_spoofed = client.get("/api/meta", headers={"x-forwarded-proto": "https, http"})
        assert "strict-transport-security" not in r_spoofed.headers

        # Nearest trusted proxy reporting https enables HSTS.
        r_chain_https = client.get("/api/meta", headers={"x-forwarded-proto": "http, https"})
        assert r_chain_https.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"


def test_repeated_forwarded_proto_headers_use_nearest_proxy(monkeypatch):
    with TestClient(app) as client:
        monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")

        # Repeated header lines with spoofed first https and nearest proxy http -> NO HSTS.
        r_spoofed = client.get(
            "/api/meta",
            headers=[("x-forwarded-proto", "https"), ("x-forwarded-proto", "http")],
        )
        assert "strict-transport-security" not in r_spoofed.headers

        # Repeated header lines where nearest proxy reports https -> HSTS emitted.
        r_https = client.get(
            "/api/meta",
            headers=[("x-forwarded-proto", "http"), ("x-forwarded-proto", "https")],
        )
        assert r_https.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"

        # Repeated + comma-separated where rightmost value of last header is http -> NO HSTS.
        r_mixed_http = client.get(
            "/api/meta",
            headers=[("x-forwarded-proto", "https"), ("x-forwarded-proto", "https, http")],
        )
        assert "strict-transport-security" not in r_mixed_http.headers

        # Disabled proxy-header trust ignores repeated headers entirely.
        monkeypatch.setenv("TRUST_PROXY_HEADERS", "0")
        r_untrusted = client.get(
            "/api/meta",
            headers=[("x-forwarded-proto", "http"), ("x-forwarded-proto", "https")],
        )
        assert "strict-transport-security" not in r_untrusted.headers


def test_staff_photo_sets_private_no_store_cache_control(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    engine = create_engine(f"sqlite:///{tmp_path}/photo.db", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    had_prev = get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(get_db)
    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        db = TestingSession()
        try:
            adm = User(login_id="HDR_ADM", name="Admin", role="admin", password_hash=hash_password("password123"))
            db.add(adm)
            db.flush()
            c = Complaint(title="t", description="d" * 15, area="Ward 1", status="In Progress")
            db.add(c)
            db.flush()
            base = tmp_path / "img"
            Image.new("RGB", (64, 64), "red").save(f"{base}.jpg", "JPEG")
            e = Evidence(complaint_id=c.id, kind="after", path=str(base), sha256="abc123")
            db.add(e)
            db.commit()
            eid = e.id
        finally:
            db.close()

        with TestClient(app) as client:
            tok = client.post("/api/auth/login", json={"login_id": "HDR_ADM", "password": "password123"}).json()["token"]
            r = client.get(f"/api/staff/photos/{eid}", headers={"Authorization": f"Bearer {tok}"})
            assert r.status_code == 200
            assert r.headers["cache-control"] == "private, no-store"
    finally:
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()
