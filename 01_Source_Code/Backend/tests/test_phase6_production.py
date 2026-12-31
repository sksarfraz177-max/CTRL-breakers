"""Phase 6 production readiness tests: trusted proxy IP, Redis limiter, PG pool kwargs, readiness probe, seed env loading, and asset hygiene."""
import ast
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

_TMP_ROOT = tempfile.mkdtemp(prefix="hf_phase6_")
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP_ROOT, 'phase6_boot.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", str(Path(_TMP_ROOT, "uploads_boot")))
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-phase6-secret")
os.environ.setdefault("GEMINI_API_KEY", "")

from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine

import database
from main import app
import security


def _alembic_cfg(db_path: Path) -> Config:
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


class _FakeHeaders:
    def __init__(self, xff: list[str] | None = None):
        self._xff = list(xff or [])

    def getlist(self, key: str):
        return self._xff if key.lower() == "x-forwarded-for" else []

    def get(self, key: str, default=""):
        if key.lower() == "x-forwarded-for" and self._xff:
            return self._xff[-1]
        return default


def _req(peer: str, xff: list[str] | None = None):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=_FakeHeaders(xff))


# ---------------- Task 1: Trusted Proxy IP Handling ----------------

def test_client_ip_disabled_untrusted_malformed_and_trusted_proxy(monkeypatch):
    # Disabled (default): ignores X-Forwarded-For even from loopback.
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "0")
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1")
    assert security.client_ip(_req("127.0.0.1", ["203.0.113.10"])) == "127.0.0.1"

    # Enabled, but TRUSTED_PROXY_IPS empty -> fail closed to peer.
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "")
    assert security.client_ip(_req("127.0.0.1", ["203.0.113.10"])) == "127.0.0.1"

    # Enabled with trusted proxy CIDR: untrusted direct peer cannot spoof X-Forwarded-For.
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1,10.0.0.0/8")
    assert security.client_ip(_req("198.51.100.7", ["203.0.113.10"])) == "198.51.100.7"

    # Trusted proxy + multi-hop: skips trusted 10.x proxy and returns rightmost untrusted IP.
    assert security.client_ip(_req("127.0.0.1", ["198.51.100.1, 203.0.113.42, 10.1.2.3"])) == "203.0.113.42"

    # Malformed header -> safely falls back to peer IP.
    assert security.client_ip(_req("127.0.0.1", ["not-an-ip, 203.0.113.42"])) == "127.0.0.1"
    assert security.client_ip(_req("127.0.0.1", ["203.0.113.999"])) == "127.0.0.1"


# ---------------- Task 2: Optional Redis-Backed Rate Limiting ----------------

class _FakePipeline:
    def __init__(self, store: dict, fail: bool = False):
        self._store = store
        self._fail = fail
        self._ops = []

    def incr(self, key: str):
        self._ops.append(("incr", key))
        return self

    def expire(self, key: str, ttl: int):
        self._ops.append(("expire", key, ttl))
        return self

    def execute(self):
        if self._fail:
            raise ConnectionError("redis down")
        out = []
        for op in self._ops:
            if op[0] == "incr":
                self._store[op[1]] = self._store.get(op[1], 0) + 1
                out.append(self._store[op[1]])
            else:
                out.append(True)
        return out


class _FakeRedis:
    def __init__(self, fail: bool = False):
        self.store: dict[str, int] = {}
        self.fail = fail

    def pipeline(self, transaction: bool = True):
        return _FakePipeline(self.store, fail=self.fail)

    def ping(self):
        if self.fail:
            raise ConnectionError("redis down")
        return True


def test_rate_limiter_in_memory_redis_shared_and_failure_handling(monkeypatch):
    security._hits.clear()
    security.set_redis_client_for_test(None)
    monkeypatch.setenv("REDIS_URL", "")

    # Local dev in-memory fallback.
    security.limit("test_mem:1", 2, 60)
    security.limit("test_mem:1", 2, 60)
    with pytest.raises(HTTPException) as exc:
        security.limit("test_mem:1", 2, 60)
    assert exc.value.status_code == 429

    # Shared Redis backend enforces exact limit across callers.
    fake = _FakeRedis(fail=False)
    security.set_redis_client_for_test(fake)
    try:
        security.limit("test_redis:1", 2, 60)
        security.limit("test_redis:1", 2, 60)
        with pytest.raises(HTTPException) as exc2:
            security.limit("test_redis:1", 2, 60)
        assert exc2.value.status_code == 429
        assert len(fake.store) == 1

        # Redis failure on sensitive auth/OTP prefix ALWAYS fails closed with 503.
        fake.fail = True
        monkeypatch.setenv("REDIS_FAIL_CLOSED", "0")
        with pytest.raises(HTTPException) as exc3:
            security.limit("otp:9876543210", 3, 600)
        assert exc3.value.status_code == 503
        assert exc3.value.detail == "rate_limit_unavailable"

        # Non-auth key with explicit REDIS_FAIL_CLOSED=0 falls back cleanly to in-memory.
        security.limit("analyze:testfallback", 2, 60)

        # Explicit REDIS_FAIL_CLOSED=1 fails closed on ALL keys.
        monkeypatch.setenv("REDIS_FAIL_CLOSED", "1")
        with pytest.raises(HTTPException) as exc4:
            security.limit("analyze:testclosed", 2, 60)
        assert exc4.value.status_code == 503
    finally:
        security.set_redis_client_for_test(None)


# ---------------- Task 3: PostgreSQL Pool Configuration ----------------

def test_database_engine_kwargs_sqlite_vs_postgresql(monkeypatch):
    sq = database.build_engine_kwargs("sqlite:///./local.db")
    assert sq == {"connect_args": {"check_same_thread": False}}

    monkeypatch.setenv("DB_POOL_SIZE", "8")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "16")
    monkeypatch.setenv("DB_POOL_RECYCLE", "900")
    pg = database.build_engine_kwargs("postgresql+psycopg://user:pass@localhost:5432/jansetu")
    assert pg["pool_pre_ping"] is True
    assert pg["pool_size"] == 8
    assert pg["max_overflow"] == 16
    assert pg["pool_recycle"] == 900

    # Invalid pool env strings fall back safely to sensible defaults.
    monkeypatch.setenv("DB_POOL_SIZE", "not-a-number")
    pg2 = database.build_engine_kwargs("postgresql://user:pass@localhost:5432/jansetu")
    assert pg2["pool_size"] == 5


# ---------------- Task 5: Readiness Probe ----------------

def test_health_ready_healthy_outdated_unavailable_and_redis(tmp_path, monkeypatch):
    # 1) Migrated DB at head -> 200 ready.
    ok_db = tmp_path / "ready_ok.db"
    command.upgrade(_alembic_cfg(ok_db), "head")
    ok_eng = create_engine(f"sqlite:///{ok_db.as_posix()}")
    old_eng = database.engine
    monkeypatch.setattr(database, "engine", ok_eng)
    monkeypatch.setenv("REDIS_URL", "")
    security.set_redis_client_for_test(None)
    try:
        with TestClient(app) as client:
            assert client.get("/api/health").json() == {"status": "ok"}
            r = client.get("/api/health/ready")
            assert r.status_code == 200
            assert r.json()["status"] == "ready"
            assert r.json()["checks"] == {
                "database": "ok",
                "schema": "ok",
                "redis": "in_memory_fallback",
                "escalation_scheduler": "disabled",
            }

            # 2) Unhealthy Redis -> 503 not_ready (no secret/exception text leaked).
            security.set_redis_client_for_test(_FakeRedis(fail=True))
            r_red = client.get("/api/health/ready")
            assert r_red.status_code == 503
            assert r_red.json()["checks"]["redis"] == "unavailable"
            assert "redis down" not in r_red.text.lower()
            security.set_redis_client_for_test(None)

        # 3) Outdated schema DB (0008 instead of head 0009) -> 503 not_ready.
        old_db = tmp_path / "ready_old.db"
        command.upgrade(_alembic_cfg(old_db), "0008_preventive_actions")
        old_schema_eng = create_engine(f"sqlite:///{old_db.as_posix()}")
        monkeypatch.setattr(database, "engine", old_schema_eng)
        with TestClient(app) as client:
            r2 = client.get("/api/health/ready")
            assert r2.status_code == 503
            assert r2.json()["checks"]["schema"] == "outdated"
        old_schema_eng.dispose()

        # 4) Unavailable DB -> 503 without exposing internal exception strings or connection URLs.
        class _BrokenEngine:
            def connect(self):
                raise RuntimeError("secret-db-password-leak")

        monkeypatch.setattr(database, "engine", _BrokenEngine())
        with TestClient(app) as client:
            r3 = client.get("/api/health/ready")
            assert r3.status_code == 503
            assert r3.json()["checks"]["database"] == "unavailable"
            assert "secret-db-password-leak" not in r3.text
    finally:
        security.set_redis_client_for_test(None)
        monkeypatch.setattr(database, "engine", old_eng)
        ok_eng.dispose()


# ---------------- Task 6 & 7: seed.py Clean Import & PWA Asset Hygiene ----------------

def test_seed_imports_load_env_from_config_not_main():
    seed_path = Path(__file__).resolve().parent.parent / "seed.py"
    tree = ast.parse(seed_path.read_text(encoding="utf-8"))
    imports = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert "config" in imports
    assert "main" not in imports


def test_pwa_assets_cleaned_and_sw_cache_bumped():
    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    assert (frontend_dir / "public" / "icon.svg").is_file()
    assert not (frontend_dir / "public" / "icons.svg").exists()
    assert not (frontend_dir / "public" / "favicon.svg").exists()
    sw = (frontend_dir / "public" / "sw.js").read_text(encoding="utf-8")
    assert "loksphere-shell-v3" in sw
    html = (frontend_dir / "index.html").read_text(encoding="utf-8")
    assert 'href="/icon.svg"' in html
    assert "LokSphere" in html
