# LokSphere — Environment Configuration Guide

Copy `01_Source_Code/Backend/.env.example` to `01_Source_Code/Backend/.env` and customize values locally. **Never commit `.env`, `.secret_key`, real passwords, API keys, or citizen records to Git.**

| Variable | Default / Placeholder | Purpose |
|---|---|---|
| `ENV` | `development` | Runtime mode (`development`/`dev`/`local`/`test` or `production`). Unknown/missing values fail closed to `production`. |
| `DEV_OTP` | `0` (`1` locally only) | Enables local dev OTP responses for testing without an SMS gateway. **Forbidden (`403`/startup error) in production.** |
| `SECRET_KEY` | *(empty locally; ≥32 chars prod)* | Signing key for auth/OTP tokens. Locally auto-generated into `.secret_key` if omitted. |
| `DATABASE_URL` | `sqlite:///./local_app.db` | SQLAlchemy DB URL (SQLite locally or PostgreSQL `postgresql+psycopg://...` in production). |
| `UPLOAD_DIR` | `.\local_uploads` | Directory where watermarked evidence photos and originals are stored outside Git. |
| `CORS_ORIGINS` | `http://localhost:5173` | Comma-separated allowed browser origins. |
| `ENABLE_DOCS` | *(auto: on in dev, off in prod)* | Enables `/docs`, `/redoc`, `/openapi.json`. |
| `ESCALATION_SCHEDULER_ENABLED` | `1` (`0` in pytest) | Controls background multi-worker-safe SLA escalation scheduler. |
| `ESCALATION_SCHEDULER_INTERVAL_SECONDS` | `300` | Scheduler tick interval in seconds (`15`–`86400`). |
| `WHISPER_MODEL` | `tiny` | Local `faster-whisper` speech-to-text model size (`tiny`, `base`, etc.). |
| `WHISPER_COMPUTE_TYPE` | `int8` | CPU inference precision for `faster-whisper`. |
| `SMS_WEBHOOK_URL` | *(optional)* | External SMS gateway webhook accepting `{phone, message}` when `DEV_OTP=0`. |
| `GEMINI_API_KEY` | *(optional)* | Enables optional Gemini classification/understanding refinement. Core app works offline without it. |
| `GOOGLE_MAPS_API_KEY` | *(optional)* | Enables optional reverse geocoding of GPS coordinates to street addresses. |
| `REDIS_URL` | *(optional)* | Shared Redis rate limiter for multi-worker deployments (falls back to in-memory locally). |
| `REDIS_FAIL_CLOSED` | *(auto: true in prod)* | Rejects requests with `503` if configured Redis becomes unreachable in production. |
| `TRUST_PROXY_HEADERS` | `0` | Set `1` **only** behind a trusted reverse proxy that strips spoofed forwarding headers. |
| `TRUSTED_PROXY_IPS` | *(optional)* | Comma-separated trusted proxy IPs/CIDRs. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_RECYCLE` | `5` / `10` / `1800` | PostgreSQL connection pool tuning (ignored on SQLite). |
| `EVIDENCE_DHASH_THRESHOLD` | `5` | Advisory Hamming-distance threshold (`0`–`20`) for near-duplicate photo flagging. |

## Frontend Environment Variable (Optional)
- `VITE_API_URL`: Override API origin when frontend is hosted on a different origin from FastAPI (leave unset during local Vite dev, which proxies `/api` to `http://127.0.0.1:8000`).
