# LokSphere — Deployment Guide (SQLite Local Dev & Self-Hosted Production)

Zero paid APIs or cloud services are required.

## 1. Local Development & Demo (SQLite, default)
```powershell
cd backend
pip install -r requirements.txt
copy .env.example .env    # set ENV=development (and DEV_OTP=1 only for local testing)
python seed.py --demo     # creates accounts; never triggers app startup side effects
uvicorn main:app --reload
```
- When `REDIS_URL` is unset in local dev, rate limiting uses the built-in bounded in-memory limiter automatically.
- Frontend demo bundle (cross-platform on Windows, macOS, Linux):
```powershell
cd frontend
npm run build:demo        # builds dist-demo/ and updates ../demo.html
```

## 2. Optional Self-Hosted Production Stack (PostgreSQL + Redis + Gunicorn)
Install the optional production bundle (`psycopg[binary]`, `redis`, `gunicorn`):
```bash
pip install -r backend/requirements-prod.txt
```
Required environment variables (see `backend/.env.example`):
```env
ENV=production
DATABASE_URL=postgresql+psycopg://jansetu:<password>@127.0.0.1:5432/jansetu
SECRET_KEY=<at least 32 random chars>
DEV_OTP=0
CORS_ORIGINS=https://jansetu.example.org
UPLOAD_DIR=/var/lib/jansetu/uploads

# Reverse proxy safety: enable ONLY when Nginx/Caddy/etc. strips spoofed headers
# and direct origin access is firewalled.
TRUST_PROXY_HEADERS=1
TRUSTED_PROXY_IPS=127.0.0.1,10.0.0.0/8

# Shared multi-worker rate limiting (self-hosted Redis)
REDIS_URL=redis://127.0.0.1:6379/0
REDIS_FAIL_CLOSED=1

# PostgreSQL connection pool tuning (ignored on SQLite)
DB_POOL_SIZE=5
DB_MAX_OVERFLOW=10
DB_POOL_RECYCLE=1800
```

### Redis Unavailable Behavior
- When `REDIS_URL` is configured and Redis becomes unreachable:
  - In **production** (default `REDIS_FAIL_CLOSED=1`) and for **all auth/OTP/create endpoints**, LokSphere **fails closed with HTTP `503` (`rate_limit_unavailable`)** so brute-force and OTP protections are never silently disabled.
  - Non-auth endpoints only fall back to the in-memory limiter if `REDIS_FAIL_CLOSED=0` is explicitly set.

### Database Migrations & Startup Order
1. Back up the database first (see `backend/MIGRATION_PROCEDURE.md`).
2. Run migrations **explicitly before starting workers** (never auto-migrated in production):
   ```bash
   cd backend && alembic upgrade head
   ```
3. Verify schema readiness:
   - Liveness probe: `GET /api/health` → `200 {"status":"ok"}`
   - Readiness probe: `GET /api/health/ready` → `200` only when DB connects, Alembic revision is at head (`0015_consolidated_work_items`), and Redis (if configured) responds to `PING`; otherwise `503` with non-sensitive component statuses (also reports `escalation_scheduler`).
4. Start multi-worker server:
   ```bash
   gunicorn main:app -w 4 -k uvicorn.workers.UvicornWorker --bind 127.0.0.1:8000
   ```
