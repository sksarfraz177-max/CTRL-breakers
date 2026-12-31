# LokSphere — Database Migration Procedure (Pre-Alembic → `0009_evidence_dispositions`)

> **Status:** Tested on **isolated temporary copies** of both `backend/hackfusion.db` and `backend/demo.db`.
> **NOT executed against live database files.** Never run migrations while the FastAPI server is serving traffic.

## 1. Safe Startup Behavior & Environment Configuration

`backend/main.py` now calls `database.startup_db()` instead of unconditionally running `init_db()`:

| Mode | Condition (`config.is_production()`) | Startup Behavior |
| --- | --- | --- |
| **Development / Local / Test** | `ENV` (or `APP_ENV`) is explicitly `dev`, `development`, `local`, or `test` **and** `CORS_ORIGINS` contains only localhost origins (`localhost`, `127.0.0.1`, `::1`) **and** no hosting env var (`RENDER`, `RAILWAY_ENVIRONMENT`, `FLY_APP_NAME`, `DYNO`, `K_SERVICE`) is set. | Calls `database.init_db()` so fresh local/test SQLite databases initialize automatically and existing compatibility tests continue working. |
| **Production (fail-closed default)** | Any other environment (including unset `ENV`, `ENV=production`, non-localhost `CORS_ORIGINS`, or cloud hosting env vars). | Calls `database.verify_production_schema(engine)` — **strictly read-only**. Never calls `create_all()`, `ALTER TABLE`, `alembic stamp`, or `alembic upgrade`. If `alembic_version` is missing/empty/not at head or any required table/column is missing, startup **fails fast** with an actionable `RuntimeError`. |

### Required Production Environment Variables
```env
ENV=production
DATABASE_URL=sqlite:///C:/path/to/migrated.db   # or postgresql://...
SECRET_KEY=<at least 32 random characters>
CORS_ORIGINS=https://your-production-domain.example
DEV_OTP=0
```

### Development Startup
```powershell
Set-Location backend
$env:ENV = "development"
$env:DEV_OTP = "1"
$env:CORS_ORIGINS = "http://localhost:5173"
.\.venv\Scripts\python.exe -m uvicorn main:app --reload
```
On a fresh dev database, `startup_db()` automatically creates all tables via `init_db()`.

### Production Migration & Startup Sequence
1. **Do NOT** boot the updated app against an unmigrated database — it will fail fast with a read-only schema error.
2. Stop the previous server instance.
3. Back up the live database (Section 2) and verify backup SHA-256 hashes.
4. Run pre-migration checks (Section 3) and verify Alembic revision order (Section 4).
5. Run the Alembic migration against a **copy** first, then against the target database (Section 5).
6. Run post-migration checks (Section 6).
7. Start the production server with `ENV=production`, valid `SECRET_KEY` (≥32 chars), and `CORS_ORIGINS` set. `startup_db()` will pass `verify_production_schema()` read-only and serve traffic.

> **Legacy DB warning:** Both `backend/hackfusion.db` and `backend/demo.db` currently sit on the **pre-Alembic 16-table schema** without `alembic_version`, `policy_versions`, `complaints.policy_version_id`, `complaints.policy_snapshot`, or migration `0002`'s self-referencing FKs and indexes. Do not run `init_db()` on a production database; use Alembic (`stamp 0001_baseline` → `upgrade head`) after backing up.

---

## 2. Backup Procedure

1. Stop the backend server cleanly (so SQLite closes WAL/journal files).
2. Record pre-migration file sizes, timestamps, and SHA-256 hashes (Windows PowerShell):
   ```powershell
   Set-Location backend
   Get-FileHash hackfusion.db, demo.db -Algorithm SHA256
   Get-Item hackfusion.db, demo.db | Select-Object Name, Length, LastWriteTime
   ```
3. Create timestamped immutable backups outside the `backend/` folder:
   ```powershell
   $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
   New-Item -ItemType Directory -Force "..\db_backups\$stamp" | Out-Null
   Copy-Item hackfusion.db "..\db_backups\$stamp\hackfusion.db"
   Copy-Item demo.db "..\db_backups\$stamp\demo.db"
   Get-FileHash "..\db_backups\$stamp\*.db" -Algorithm SHA256
   ```
4. Verify backup SHA-256 hashes match the originals byte-for-byte before proceeding.

---

## 3. Pre-Migration Checks

Run against the target database (or a copy first):

1. Confirm SQLite integrity and foreign-key cleanliness:
   ```sql
   PRAGMA integrity_check;        -- must return: ok
   PRAGMA foreign_key_check;      -- must return: 0 rows
   ```
2. Confirm no orphan self-references exist (migration `0002` also enforces this and aborts safely if found):
   ```sql
   SELECT id, duplicate_of FROM complaints
   WHERE duplicate_of IS NOT NULL AND duplicate_of NOT IN (SELECT id FROM complaints);

   SELECT id, recurrence_of FROM complaints
   WHERE recurrence_of IS NOT NULL AND recurrence_of NOT IN (SELECT id FROM complaints);
   ```
3. Confirm whether `alembic_version` exists:
   ```sql
   SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_version';
   ```
   - If absent AND schema has the 16 baseline tables (without `policy_versions` or `complaints.policy_version_id`), proceed with `stamp 0001_baseline`.
   - If `policy_versions` or `policy_version_id` already exists without `alembic_version`, **STOP** and inspect manually (likely `init_db()` already ran).
4. Record pre-migration row counts for every table so post-migration counts can be compared exactly.

---

## 4. Alembic Revision Verification & Migration Order

Expected linear revision chain:

1. `0001_baseline` — Represents the original 16-table schema.
2. `0002_complaint_self_fks_and_indexes` — Orphan preflight + batch rebuild adding `NO ACTION` self-FKs and indexes for `complaints.duplicate_of` and `complaints.recurrence_of`.
3. `0003_policy_versions_and_snapshots` — Creates `policy_versions` (with status check constraint and unique `version_number` index) + nullable `complaints.policy_version_id` (FK → `policy_versions.id`, indexed) and `complaints.policy_snapshot` (JSON).

Verify history before running:
```powershell
.\.venv\Scripts\python.exe -m alembic history --verbose
```

---

## 5. Execution Procedure (Test on a Copy First!)

Always run against a **copy** first, passing `-x db_url=...` (never relying implicitly on default env paths):

```powershell
# Example targeting a specific SQLite file path (forward slashes required)
$url = "sqlite:///C:/path/to/target.db"

# Step 1: Stamp legacy 16-table DB at baseline (do NOT re-run 0001 DDL on existing tables)
.\.venv\Scripts\python.exe -m alembic -x "db_url=$url" stamp 0001_baseline

# Step 2: Upgrade through 0002 and 0003
.\.venv\Scripts\python.exe -m alembic -x "db_url=$url" upgrade head

# Step 3: Confirm current head
.\.venv\Scripts\python.exe -m alembic -x "db_url=$url" current
# Expected: 0003_policy_versions_and_snapshots (head)
```

`migrations/env.py` automatically:
- Turns `PRAGMA foreign_keys=OFF` in autocommit mode prior to SQLite batch table rebuilds.
- Runs `PRAGMA foreign_key_check` inside the migration transaction before committing.
- Re-enables `PRAGMA foreign_keys=ON` in a `finally` block.
- Never imports `main.py` (no `init_db()` side effects).

---

## 6. Post-Migration Verification

1. Confirm `alembic_version` equals `0003_policy_versions_and_snapshots`.
2. Confirm table count increased from **16 → 18** (`alembic_version` and `policy_versions`).
3. Verify all pre-existing table row counts are **identical** (`policy_versions` has `0` rows).
4. Run `PRAGMA foreign_key_check` → **0 violations**.
5. Verify `complaints` has all **4 foreign keys** (`officer_id`, `policy_version_id`, `duplicate_of`, `recurrence_of`, all `NO ACTION`) and all **10 indexes** (including `ix_complaints_duplicate_of`, `ix_complaints_recurrence_of`, `ix_complaints_policy_version_id`).
6. Verify `GET /api/health` returns `{"status": "ok"}`, and smoke-test `/api/public/stats`, `/api/admin/policies/active` (returns `baseline_fallback`), and staff login.

> **Note on `alembic check`:** On SQLite, `alembic check` currently reports cosmetic `UniqueConstraint` naming diffs on `feedback.complaint_id`, `rewards.month`, `users.login_id`, and `policy_versions.version_number` because legacy tables used unnamed inline `UNIQUE` constraints while SQLAlchemy metadata declares `NAMING_CONVENTION`. Uniqueness is still enforced by SQLite autoindexes / `ix_policy_versions_version_number`. Do **not** blindly generate and apply autogenerated constraint-rename migrations.

---

## 7. Rollback Limitations

- **Downgrading `0003 → 0002`** drops `policy_versions`, `complaints.policy_version_id`, and `complaints.policy_snapshot`. Any **versioned policies** and **policy snapshots on new complaints** created after `0003` are **permanently lost** upon downgrade (existing pre-`0003` complaints and other tables remain intact).
- **Downgrading `0002 → 0001`** removes the self-referencing FKs and indexes on `duplicate_of` and `recurrence_of` without altering row data.
- **No automated downgrade** should be run once live versioned policies or policy snapshots exist in production; restore from backup instead.

---

## 8. Recovery Procedure

If any migration step fails or fails post-migration checks:

1. Stop the backend server immediately.
2. Preserve the failed database file for diagnostics (`Move-Item hackfusion.db hackfusion.db.failed`).
3. Restore the verified pre-migration backup (`Copy-Item ..\db_backups\<stamp>\hackfusion.db hackfusion.db`).
4. Verify the restored file's SHA-256 hash matches the recorded pre-migration hash.
5. Roll back application code to the matching pre-migration release before restarting.
6. Investigate the failure on an isolated copy before retrying.
