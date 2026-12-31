from contextlib import asynccontextmanager
import math
import os

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from config import BACKEND_DIR, docs_enabled, load_env, parse_cors_origins, validate_runtime_config

load_env()
validate_runtime_config()

from database import startup_db  # noqa: E402
from routers import admin, citizen_auth, community_voice, complaints, coordination, escalations, followups, policies, severity, staff  # noqa: E402
from services import scheduler as escalation_scheduler  # noqa: E402


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    escalation_scheduler.start_scheduler()
    try:
        yield
    finally:
        escalation_scheduler.stop_scheduler()

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

_docs = docs_enabled()
app = FastAPI(
    title="LokSphere API",
    description="Multilingual Agentic Grievance Redressal System",
    version="2.0.0",
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
    lifespan=_lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=parse_cors_origins(),
    allow_methods=["GET", "POST", "PUT", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(RequestValidationError)
async def safe_validation_error(_request: Request, exc: RequestValidationError):
    """Return HTTP 422 even when invalid JSON inputs contain NaN or Infinity."""
    def _sanitize(val):
        if isinstance(val, float) and not math.isfinite(val):
            return str(val)
        if isinstance(val, dict):
            return {k: _sanitize(v) for k, v in val.items()}
        if isinstance(val, list):
            return [_sanitize(v) for v in val]
        if isinstance(val, tuple):
            return [_sanitize(v) for v in val]
        return val

    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(_sanitize(exc.errors()))})


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if not (_docs and request.url.path in ("/docs", "/redoc")):
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    # Only trust X-Forwarded-Proto when explicitly enabled behind a reverse proxy
    # that overwrites/sanitizes forwarded headers and blocks direct origin access.
    # Use the rightmost entry of the last header line (nearest trusted proxy).
    proto_headers = request.headers.getlist("x-forwarded-proto")
    forwarded_proto = proto_headers[-1].split(",")[-1].strip().lower() if proto_headers else ""
    is_https = request.url.scheme == "https" or (
        os.getenv("TRUST_PROXY_HEADERS") == "1"
        and forwarded_proto == "https"
    )
    if is_https:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


startup_db()


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/health/ready")
def health_ready():
    """Readiness probe: checks DB connectivity, Alembic head, and optional Redis.

    Never exposes credentials, connection strings, filesystem paths, PII, or stack traces.
    """
    from sqlalchemy import inspect as sa_inspect, text as sa_text
    import database as _db_mod
    import security as _sec_mod

    checks: dict[str, str] = {}
    ok = True

    try:
        eng = _db_mod.engine
        with eng.connect() as conn:
            conn.execute(sa_text("SELECT 1")).scalar()
        checks["database"] = "ok"
        try:
            tables = set(sa_inspect(eng).get_table_names())
            expected_heads = _db_mod._expected_alembic_heads()
            if "alembic_version" not in tables:
                checks["schema"] = "unmigrated"
                ok = False
            else:
                with eng.connect() as conn:
                    current_revs = {
                        r[0] for r in conn.execute(sa_text("SELECT version_num FROM alembic_version")).fetchall()
                    }
                if current_revs == expected_heads:
                    checks["schema"] = "ok"
                else:
                    checks["schema"] = "outdated"
                    ok = False
        except Exception:
            checks["schema"] = "error"
            ok = False
    except Exception:
        checks["database"] = "unavailable"
        checks["schema"] = "unknown"
        ok = False

    if os.getenv("REDIS_URL", "").strip() or _sec_mod._redis_override is not None:
        rclient = _sec_mod.get_redis_client()
        if rclient is None:
            checks["redis"] = "unavailable"
            ok = False
        else:
            try:
                rclient.ping()
                checks["redis"] = "ok"
            except Exception:
                checks["redis"] = "unavailable"
                ok = False
    else:
        checks["redis"] = "in_memory_fallback"

    sched_health = escalation_scheduler.get_scheduler_health()
    checks["escalation_scheduler"] = sched_health["state"]

    return JSONResponse(
        status_code=200 if ok else 503,
        content={"status": "ready" if ok else "not_ready", "checks": checks},
    )


for r in (complaints.router, citizen_auth.router, staff.router, admin.router, policies.router, coordination.router, followups.router, escalations.router, community_voice.router, severity.router):
    app.include_router(r, prefix="/api")

# After `npm run build`, one server gives both the website and the API.
dist = BACKEND_DIR.parent / "frontend" / "dist"
if dist.exists():
    app.mount("/", StaticFiles(directory=dist, html=True))
else:
    @app.get("/")
    def home():
        return {"message": "LokSphere Backend is Running!", "status": "success"}
