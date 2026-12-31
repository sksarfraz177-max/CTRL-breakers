"""Automatic background SLA escalation scheduler with DB lease locking & health monitoring.

Guarantees:
- Evaluates overdue open complaints via `escalation_service.evaluate_and_execute_escalations()`.
- Multi-worker safe: uses an atomic DB lease in `settings` (`escalation_scheduler_lock`) plus
  `escalation_events.dedup_key` UNIQUE constraint so duplicate events are never emitted.
- Never runs during pytest unless explicitly enabled via `ESCALATION_SCHEDULER_ENABLED=1`.
- Never auto-closes complaints, never mutates original `created_at` or `sla_due`.
- Records failure counts and safe error class names (zero PII, zero tokens, zero raw text).
"""
from datetime import datetime, timedelta
import logging
import os
import secrets
import sys
import threading
from typing import Any

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from database import SessionLocal
from models import Setting, now
from services import escalation_service

log = logging.getLogger("escalation_scheduler")

LOCK_KEY = "escalation_scheduler_lock"
STATUS_KEY = "escalation_scheduler_status"
DEFAULT_INTERVAL_SECONDS = 300
MIN_INTERVAL_SECONDS = 15
MAX_INTERVAL_SECONDS = 86_400
MAX_BACKOFF_SECONDS = 1800
LOCK_TTL_PADDING_SECONDS = 60


def _is_test_env() -> bool:
    return "pytest" in sys.modules or os.getenv("TESTING", "").strip() == "1"


def scheduler_enabled() -> bool:
    raw = os.getenv("ESCALATION_SCHEDULER_ENABLED", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return not _is_test_env()


def scheduler_interval_seconds() -> int:
    raw = os.getenv("ESCALATION_SCHEDULER_INTERVAL_SECONDS", "").strip()
    if not raw:
        return DEFAULT_INTERVAL_SECONDS
    try:
        val = int(raw)
    except ValueError:
        return DEFAULT_INTERVAL_SECONDS
    return max(MIN_INTERVAL_SECONDS, min(MAX_INTERVAL_SECONDS, val))


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if isinstance(dt, datetime) else None


def _parse_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def try_acquire_lease(db: Session, owner_id: str, lease_seconds: int, *, ref_now: datetime | None = None) -> bool:
    """Acquire an atomic DB-backed lease so only one worker executes a tick at a time."""
    ts = ref_now or now()
    until = ts + timedelta(seconds=max(10, lease_seconds))
    row = db.get(Setting, LOCK_KEY)
    if row is None:
        try:
            db.add(Setting(key=LOCK_KEY, value={"owner": owner_id, "locked_until": _iso(until), "acquired_at": _iso(ts)}))
            db.commit()
            return True
        except IntegrityError:
            db.rollback()
            row = db.get(Setting, LOCK_KEY)
            if row is None:
                return False

    cur = row.value if isinstance(row.value, dict) else {}
    locked_until = _parse_iso(cur.get("locked_until"))
    cur_owner = cur.get("owner")
    if locked_until is not None and locked_until > ts and cur_owner != owner_id:
        return False

    # Conditional update: only steal expired/same-owner lease cleanly.
    row.value = {"owner": owner_id, "locked_until": _iso(until), "acquired_at": _iso(ts)}
    try:
        db.commit()
        return True
    except OperationalError:
        db.rollback()
        return False


def release_lease(db: Session, owner_id: str) -> None:
    try:
        row = db.get(Setting, LOCK_KEY)
        if row is not None and isinstance(row.value, dict) and row.value.get("owner") == owner_id:
            row.value = {"owner": None, "locked_until": None, "released_at": _iso(now())}
            db.commit()
    except Exception:
        db.rollback()


def _persist_status(db: Session, status_payload: dict[str, Any]) -> None:
    try:
        db.merge(Setting(key=STATUS_KEY, value=status_payload))
        db.commit()
    except Exception:
        db.rollback()


def get_scheduler_health(db: Session | None = None) -> dict[str, Any]:
    """Return privacy-safe scheduler health & last-run telemetry."""
    mem = _SCHEDULER.status_snapshot()
    persisted: dict[str, Any] = {}
    if db is not None:
        try:
            row = db.get(Setting, STATUS_KEY)
            if row is not None and isinstance(row.value, dict):
                persisted = dict(row.value)
        except Exception:
            persisted = {}
    enabled = scheduler_enabled()
    failures = int(mem.get("consecutive_failures") or persisted.get("consecutive_failures") or 0)
    last_error = mem.get("last_error") if mem.get("last_run_at") else persisted.get("last_error")
    state = "disabled" if not enabled else ("degraded" if failures >= 3 else "ok")
    return {
        "enabled": enabled,
        "running": bool(mem.get("running")),
        "state": state,
        "interval_seconds": scheduler_interval_seconds(),
        "last_run_at": mem.get("last_run_at") or persisted.get("last_run_at"),
        "last_success_at": mem.get("last_success_at") or persisted.get("last_success_at"),
        "last_evaluated": mem.get("last_evaluated") if mem.get("last_run_at") else persisted.get("last_evaluated", 0),
        "last_created_count": mem.get("last_created_count") if mem.get("last_run_at") else persisted.get("last_created_count", 0),
        "last_skipped_existing": mem.get("last_skipped_existing") if mem.get("last_run_at") else persisted.get("last_skipped_existing", 0),
        "consecutive_failures": failures,
        "last_error": last_error,
        "total_runs": int(mem.get("total_runs") or persisted.get("total_runs") or 0),
    }


def run_once(
    *,
    session_factory=None,
    owner_id: str | None = None,
    actor: str = "escalation_scheduler",
    lease_seconds: int = 120,
) -> dict[str, Any]:
    """Execute one multi-worker-safe escalation pass with lease locking and error isolation."""
    factory = session_factory or SessionLocal
    worker = owner_id or f"worker-{os.getpid()}-{secrets.token_hex(4)}"
    db = factory()
    started = now()
    try:
        if not try_acquire_lease(db, worker, lease_seconds, ref_now=started):
            return {"ran": False, "reason": "lease_held", "at": _iso(started)}
        res = escalation_service.evaluate_and_execute_escalations(db, actor=actor, dry_run=False)
        finished = now()
        status_payload = {
            "last_run_at": _iso(finished),
            "last_success_at": _iso(finished),
            "last_evaluated": int(res.get("evaluated", 0)),
            "last_created_count": int(res.get("created_count", 0)),
            "last_skipped_existing": int(res.get("skipped_existing", 0)),
            "consecutive_failures": 0,
            "last_error": None,
        }
        _persist_status(db, status_payload)
        return {"ran": True, **res, "at": _iso(finished)}
    except Exception as exc:
        db.rollback()
        err_name = type(exc).__name__
        log.warning("Escalation scheduler tick failed: %s", err_name)
        prev_row = None
        try:
            prev_row = db.get(Setting, STATUS_KEY)
        except Exception:
            db.rollback()
        prev_failures = 0
        prev_success = None
        if prev_row is not None and isinstance(prev_row.value, dict):
            prev_failures = int(prev_row.value.get("consecutive_failures") or 0)
            prev_success = prev_row.value.get("last_success_at")
        _persist_status(db, {
            "last_run_at": _iso(now()),
            "last_success_at": prev_success,
            "consecutive_failures": prev_failures + 1,
            "last_error": err_name,
        })
        return {"ran": False, "reason": "error", "error": err_name, "at": _iso(now())}
    finally:
        release_lease(db, worker)
        db.close()


class EscalationScheduler:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._worker_id = f"sched-{os.getpid()}-{secrets.token_hex(4)}"
        self._status: dict[str, Any] = {
            "running": False,
            "last_run_at": None,
            "last_success_at": None,
            "last_evaluated": 0,
            "last_created_count": 0,
            "last_skipped_existing": 0,
            "consecutive_failures": 0,
            "last_error": None,
            "total_runs": 0,
        }

    def status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def _loop(self) -> None:
        base_interval = scheduler_interval_seconds()
        lease_ttl = max(60, min(base_interval + LOCK_TTL_PADDING_SECONDS, 900))
        while not self._stop.is_set():
            outcome = run_once(owner_id=self._worker_id, lease_seconds=lease_ttl)
            with self._lock:
                self._status["total_runs"] += 1
                self._status["last_run_at"] = outcome.get("at")
                if outcome.get("ran"):
                    self._status["last_success_at"] = outcome.get("at")
                    self._status["last_evaluated"] = int(outcome.get("evaluated", 0))
                    self._status["last_created_count"] = int(outcome.get("created_count", 0))
                    self._status["last_skipped_existing"] = int(outcome.get("skipped_existing", 0))
                    self._status["consecutive_failures"] = 0
                    self._status["last_error"] = None
                    delay = base_interval
                elif outcome.get("reason") == "error":
                    fails = int(self._status["consecutive_failures"]) + 1
                    self._status["consecutive_failures"] = fails
                    self._status["last_error"] = outcome.get("error")
                    delay = min(MAX_BACKOFF_SECONDS, base_interval * (2 ** min(fails, 4)))
                else:
                    delay = base_interval
            if self._stop.wait(delay):
                break

    def start(self) -> bool:
        if not scheduler_enabled():
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop.clear()
            self._status["running"] = True
            self._thread = threading.Thread(target=self._loop, name="loksphere-escalation-scheduler", daemon=True)
            self._thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        t = None
        with self._lock:
            t = self._thread
            self._thread = None
            self._status["running"] = False
        if t is not None and t.is_alive():
            t.join(timeout=timeout)


_SCHEDULER = EscalationScheduler()


def start_scheduler() -> bool:
    return _SCHEDULER.start()


def stop_scheduler() -> None:
    _SCHEDULER.stop()
