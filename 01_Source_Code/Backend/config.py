"""Centralized environment, path, and production-safety configuration."""
import ipaddress
import os
from pathlib import Path
from urllib.parse import urlparse

BACKEND_DIR = Path(__file__).resolve().parent
MIN_PROD_SECRET_LEN = 32
DEFAULT_CORS_ORIGINS = "http://localhost:5173"
DEV_ENVS = frozenset({"dev", "development", "local", "test"})
HOSTING_ENV_VARS = ("RENDER", "RAILWAY_ENVIRONMENT", "FLY_APP_NAME", "DYNO", "K_SERVICE")


def load_env(env_path: Path | None = None) -> None:
    """Load key=value pairs from backend/.env (independent of CWD)."""
    f = env_path if env_path is not None else BACKEND_DIR / ".env"
    if not f.exists():
        return
    for raw in f.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        val = v.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if val:
            os.environ.setdefault(k.strip(), val)


def parse_cors_origins(raw: str | None = None) -> list[str]:
    """Parse comma-separated CORS origins, trimming whitespace and dropping blanks."""
    source = os.getenv("CORS_ORIGINS", DEFAULT_CORS_ORIGINS) if raw is None else raw
    origins = [item.strip() for item in source.split(",") if item.strip()]
    return origins or [DEFAULT_CORS_ORIGINS]


def _is_local_origin(origin: str) -> bool:
    if origin == "*":
        return False
    parsed = urlparse(origin)
    host = (parsed.hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1")


def is_production() -> bool:
    """Fail closed to production unless explicitly in a local dev/test environment."""
    if any(os.getenv(var, "").strip() for var in HOSTING_ENV_VARS):
        return True
    env_val = os.getenv("ENV")
    app_env_val = os.getenv("APP_ENV")
    env_norm = env_val.strip().lower() if env_val is not None else ""
    app_env_norm = app_env_val.strip().lower() if app_env_val is not None else ""
    if env_val is not None and app_env_val is not None and env_norm != app_env_norm:
        return True
    env_name = env_norm or app_env_norm
    if env_name not in DEV_ENVS:
        return True
    return any(not _is_local_origin(origin) for origin in parse_cors_origins())


def dev_otp_enabled() -> bool:
    """Allow DEV_OTP only outside production mode."""
    if is_production():
        return False
    return os.getenv("DEV_OTP", "").strip() == "1"


def docs_enabled() -> bool:
    """Control OpenAPI/Swagger UI exposure via ENABLE_DOCS (defaults to non-prod only)."""
    flag = os.getenv("ENABLE_DOCS", "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    if flag in ("0", "false", "no", "off"):
        return False
    return not is_production()


def validate_runtime_config() -> None:
    """Fail fast when unsafe development defaults are active in production."""
    if not is_production():
        return
    if os.getenv("DEV_OTP", "").strip() == "1":
        raise RuntimeError("DEV_OTP=1 is forbidden in production or non-localhost deployments")
    secret = os.getenv("SECRET_KEY", "").strip()
    if len(secret) < MIN_PROD_SECRET_LEN:
        raise RuntimeError(
            f"SECRET_KEY must be explicitly set to at least {MIN_PROD_SECRET_LEN} characters in production"
        )


def parse_trusted_proxies(raw: str | None = None) -> tuple:
    """Parse comma-separated trusted proxy IPs/CIDRs; invalid entries are safely ignored."""
    source = os.getenv("TRUSTED_PROXY_IPS", "") if raw is None else raw
    nets = []
    for item in source.split(","):
        token = item.strip()
        if not token:
            continue
        try:
            nets.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            continue
    return tuple(nets)


def _positive_int_env(name: str, default: int, *, minimum: int = 1, maximum: int = 1000) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        return val if minimum <= val <= maximum else default
    except ValueError:
        return default


def db_pool_settings() -> dict[str, int]:
    """Return bounded PostgreSQL/non-SQLite connection pool parameters from environment."""
    return {
        "pool_size": _positive_int_env("DB_POOL_SIZE", 5, minimum=1, maximum=100),
        "max_overflow": _positive_int_env("DB_MAX_OVERFLOW", 10, minimum=0, maximum=200),
        "pool_recycle": _positive_int_env("DB_POOL_RECYCLE", 1800, minimum=60, maximum=86400),
    }


def redis_fail_closed() -> bool:
    """Default fail-closed in production when REDIS_URL is set so auth/OTP limits never silently vanish."""
    flag = os.getenv("REDIS_FAIL_CLOSED", "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    if flag in ("0", "false", "no", "off"):
        return False
    return is_production()


MAX_GPS_ACCURACY_METRES = 100.0


def max_gps_accuracy_metres() -> float:
    """Maximum accepted citizen device-reported GPS accuracy radius in metres."""
    raw = os.getenv("MAX_GPS_ACCURACY_METRES", "").strip()
    if not raw:
        return MAX_GPS_ACCURACY_METRES
    try:
        val = float(raw)
        if 10.0 <= val <= 5000.0:
            return val
    except ValueError:
        pass
    return MAX_GPS_ACCURACY_METRES
