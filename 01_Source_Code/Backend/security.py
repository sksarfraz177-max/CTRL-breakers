import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import stat
import threading
import time
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from config import BACKEND_DIR, MIN_PROD_SECRET_LEN, is_production, parse_trusted_proxies, redis_fail_closed
from database import get_db
from models import Audit, CitizenAccount, OtpToken, User, now

OTP_PURPOSES = frozenset({"submit", "track", "feedback", "reopen", "auth"})
OTP_TOKEN_TTL = 900


def _read_secret_file(path: Path) -> bytes:
    """Safely read and validate an existing .secret_key file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise RuntimeError(f"Unable to open secret key file {path.name}: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RuntimeError(f"Secret key file {path.name} must be a regular file")
        if os.name == "posix" and hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            val = fh.read().strip()
    finally:
        if fd >= 0:
            os.close(fd)
    if len(val) < MIN_PROD_SECRET_LEN:
        raise RuntimeError(
            f"Secret key file {path.name} is empty or shorter than {MIN_PROD_SECRET_LEN} characters"
        )
    return val.encode()


def _secret() -> bytes:
    key = os.getenv("SECRET_KEY", "").strip()
    if is_production():
        if len(key) < MIN_PROD_SECRET_LEN:
            raise RuntimeError(
                f"SECRET_KEY must be explicitly set to at least {MIN_PROD_SECRET_LEN} characters in production"
            )
        return key.encode()
    if key:
        return key.encode()
    f = BACKEND_DIR / ".secret_key"
    if not f.exists() and not f.is_symlink():
        tmp_path = BACKEND_DIR / f".secret_key.{os.getpid()}.{secrets.token_hex(8)}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(tmp_path), flags, 0o600)
        try:
            if os.name == "posix" and hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fd = -1
                fh.write(secrets.token_hex(32))
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.link(tmp_path, f)
            except FileExistsError:
                pass
        finally:
            if fd >= 0:
                os.close(fd)
            try:
                tmp_path.unlink()
            except FileNotFoundError:
                pass
    return _read_secret_file(f)


SECRET = _secret()


def keyed_hash(value: str) -> str:
    return hmac.new(SECRET, value.encode(), hashlib.sha256).hexdigest()


def sign(data: dict, ttl: int) -> str:
    body = base64.urlsafe_b64encode(json.dumps({**data, "exp": time.time() + ttl}).encode()).decode()
    return f"{body}.{keyed_hash(body)}"


def unsign(token: str) -> dict | None:
    if not isinstance(token, str) or not token:
        return None
    try:
        body, mac = token.split(".")
        if not hmac.compare_digest(mac, keyed_hash(body)):
            return None
        data = json.loads(base64.urlsafe_b64decode(body))
        if not isinstance(data, dict):
            return None
        exp = data.get("exp")
        if not isinstance(exp, (int, float)) or isinstance(exp, bool):
            return None
        return data if exp > time.time() else None
    except (ValueError, KeyError, TypeError):
        return None


def issue_otp_token(db: Session, phone: str, purpose: str, ttl: int = OTP_TOKEN_TTL) -> str:
    """Create a single-use, purpose-bound OTP token. Caller commits the DB session."""
    if purpose not in OTP_PURPOSES:
        raise ValueError("invalid_otp_purpose")
    jti = secrets.token_urlsafe(24)
    db.add(OtpToken(
        jti_hash=keyed_hash(jti),
        phone=phone,
        purpose=purpose,
        expires_at=now() + timedelta(seconds=ttl),
        consumed=False,
    ))
    return sign({"typ": "otp", "jti": jti, "phone": phone, "purpose": purpose}, ttl)


def validate_otp_token(
    token: str,
    expected_purpose: str,
    expected_phone: str | None = None,
) -> dict | None:
    """Stateless validation of OTP token signature, expiry, type, purpose, and phone."""
    if expected_purpose not in OTP_PURPOSES:
        return None
    data = unsign(token)
    if not data or data.get("typ") != "otp":
        return None
    jti = data.get("jti")
    phone = data.get("phone")
    if not isinstance(jti, str) or len(jti) < 16:
        return None
    if not isinstance(phone, str) or not phone:
        return None
    if data.get("purpose") != expected_purpose:
        return None
    if expected_phone is not None and not hmac.compare_digest(phone, expected_phone):
        return None
    return data


def is_otp_token_active(
    db: Session,
    token: str,
    expected_purpose: str,
    expected_phone: str | None = None,
) -> bool:
    """Read-only DB check that an OTP token exists, is unconsumed, and is unexpired.

    Used before precondition checks so consumed/untracked tokens cannot probe
    complaint state (e.g. 409 invalid_status/already_done). Callers must still
    perform atomic conditional consumption via consume_otp_token().
    """
    data = validate_otp_token(token, expected_purpose, expected_phone)
    if not data:
        return False
    try:
        row = (
            db.query(OtpToken.id)
            .filter(
                OtpToken.jti_hash == keyed_hash(data["jti"]),
                OtpToken.phone == data["phone"],
                OtpToken.purpose == expected_purpose,
                OtpToken.consumed.is_(False),
                OtpToken.expires_at > now(),
            )
            .first()
        )
        return row is not None
    except OperationalError:
        db.rollback()
        return False


def consume_otp_token(
    db: Session,
    token: str,
    expected_purpose: str,
    expected_phone: str | None = None,
    commit: bool = True,
) -> dict | None:
    """Validate and atomically consume a single-use, purpose-bound OTP token.

    Fails closed (rollback + None) on any OperationalError so callers return a
    controlled auth error instead of HTTP 500.
    """
    data = validate_otp_token(token, expected_purpose, expected_phone)
    if not data:
        return None
    jti = data["jti"]
    phone = data["phone"]
    ts = now()
    try:
        updated = (
            db.query(OtpToken)
            .filter(
                OtpToken.jti_hash == keyed_hash(jti),
                OtpToken.phone == phone,
                OtpToken.purpose == expected_purpose,
                OtpToken.consumed.is_(False),
                OtpToken.expires_at > ts,
            )
            .update({"consumed": True, "consumed_at": ts}, synchronize_session=False)
        )
        if updated != 1:
            db.rollback()
            return None
        if commit:
            db.commit()
        return data
    except OperationalError:
        db.rollback()
        return None


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def check_password(pw: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex(), digest)


_hits: dict[str, list[float]] = {}
_hits_lock = threading.Lock()
_MAX_HIT_KEYS = 10_000
_CLEANUP_THRESHOLD = 1024
_CLEANUP_INTERVAL = 60.0
_max_window = 86400.0
_last_sweep = 0.0

# Stateless prefix -> TTL mapping (seconds) so expired short-window keys are
# swept promptly without maintaining a mutable auxiliary dictionary that could
# drift when callers invoke `_hits.clear()`. Unknown prefixes fall back to the
# conservative global `_max_window` so active timestamps are never dropped early.
_KEY_WINDOWS: tuple[tuple[str, float], ...] = (
    ("login_ip:", 300.0),
    ("login:", 300.0),
    ("citizen_login_ip:", 300.0),
    ("citizen_login:", 300.0),
    ("citizen_reg_ip:", 600.0),
    ("citizen_forgot_ip:", 3600.0),
    ("citizen_forgot:", 3600.0),
    ("citizen_reset_ip:", 600.0),
    ("citizen_reset:", 600.0),
    ("citizen_verify_ip:", 600.0),
    ("citizen_verify:", 600.0),
    ("citizen_otp_ip:", 3600.0),
    ("citizen_otp:", 600.0),
    ("otpverify_ip:", 600.0),
    ("otpverify:", 600.0),
    ("otpip:", 3600.0),
    ("otp:", 600.0),
    ("analyze:", 600.0),
    ("understand:", 600.0),
    ("memory_rebuild:", 600.0),
    ("memory:", 600.0),
    ("truth:", 600.0),
    ("stt:", 600.0),
    ("cphoto:", 600.0),
    ("track:", 600.0),
    ("feedback:", 600.0),
    ("reopen:", 600.0),
    ("ai:", 600.0),
    ("pw:", 600.0),
    ("oevid:", 600.0),
    ("vphoto:", 600.0),
    ("forgot:", 3600.0),
    ("create_phone:", 86400.0),
    ("create:", 3600.0),
)


def _key_window(key: str) -> float:
    for prefix, window in _KEY_WINDOWS:
        if key.startswith(prefix):
            return window
    return _max_window


def _sweep_expired_locked(now_m: float) -> None:
    """Remove empty keys and keys whose newest hit is older than their TTL."""
    global _last_sweep
    _last_sweep = now_m
    stale = [k for k, ts in _hits.items() if not ts or max(ts) <= now_m - _key_window(k)]
    for k in stale:
        del _hits[k]


_redis_lock = threading.Lock()
_redis_client = None
_redis_url_loaded = ""
_redis_override = None
_AUTH_SENSITIVE_PREFIXES = ("login", "otp", "citizen_", "forgot", "pw:", "create")
_log_rl = logging.getLogger("ratelimit")


def set_redis_client_for_test(client) -> None:
    """Inject a fake/test Redis client (or None to clear) for isolated unit tests."""
    global _redis_override
    _redis_override = client


def get_redis_client():
    """Return active Redis client if REDIS_URL is configured (or test override is set), else None."""
    global _redis_client, _redis_url_loaded
    if _redis_override is not None:
        return _redis_override
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return None
    with _redis_lock:
        if _redis_client is not None and _redis_url_loaded == url:
            return _redis_client
        try:
            import redis  # optional production dependency
            _redis_client = redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2, decode_responses=True)
            _redis_url_loaded = url
            return _redis_client
        except Exception:
            _log_rl.warning("REDIS_URL is configured but redis client could not be initialized")
            return None


def _redis_limit(client, key: str, times: int, seconds: int) -> None:
    """Atomic Redis fixed-window counter shared across multiple workers."""
    window_id = int(time.time() // max(1, seconds))
    rkey = f"jansetu:rl:{key}:{window_id}"
    pipe = client.pipeline(transaction=True)
    pipe.incr(rkey)
    pipe.expire(rkey, max(1, seconds) + 5)
    count, _ = pipe.execute()
    if int(count) > times:
        raise HTTPException(429, "too_many_requests")


def _in_memory_limit(key: str, times: int, seconds: int) -> None:
    """Thread-safe, memory-bounded in-memory limiter for one server process."""
    global _max_window
    with _hits_lock:
        now_m = time.monotonic()
        cutoff = now_m - seconds
        if seconds > _max_window:
            _max_window = float(seconds)
        if len(_hits) >= _CLEANUP_THRESHOLD and (
            now_m - _last_sweep >= _CLEANUP_INTERVAL or now_m < _last_sweep
        ):
            _sweep_expired_locked(now_m)

        existing = _hits.get(key)
        if existing is not None:
            recent = [t for t in existing if t > cutoff]
            if not recent:
                del _hits[key]
            else:
                _hits[key] = recent
                if len(recent) >= times:
                    raise HTTPException(429, "too_many_requests")
                recent.append(now_m)
                return

        if len(_hits) >= _MAX_HIT_KEYS:
            _sweep_expired_locked(now_m)
            if len(_hits) >= _MAX_HIT_KEYS:
                raise HTTPException(429, "too_many_requests")

        if times <= 0:
            raise HTTPException(429, "too_many_requests")
        _hits[key] = [now_m]


def limit(key: str, times: int, seconds: int):
    """Apply shared Redis rate limit when REDIS_URL is configured; else bounded in-memory limiter.

    When REDIS_URL is set and Redis fails:
    - In production (or REDIS_FAIL_CLOSED=1) and for sensitive auth/OTP prefixes, fails closed
      with HTTP 503 (`rate_limit_unavailable`) so protections are never silently disabled.
    - Otherwise logs a warning and falls back to the in-memory limiter.
    """
    url_configured = bool(os.getenv("REDIS_URL", "").strip()) or (_redis_override is not None)
    if url_configured:
        rclient = get_redis_client()
        if rclient is None:
            if redis_fail_closed() or key.startswith(_AUTH_SENSITIVE_PREFIXES):
                raise HTTPException(503, "rate_limit_unavailable")
            _in_memory_limit(key, times, seconds)
            return
        try:
            _redis_limit(rclient, key, times, seconds)
            return
        except HTTPException:
            raise
        except Exception:
            _log_rl.warning("Redis rate limiter error on key prefix; fail_closed=%s", redis_fail_closed())
            if redis_fail_closed() or key.startswith(_AUTH_SENSITIVE_PREFIXES):
                raise HTTPException(503, "rate_limit_unavailable")
            _in_memory_limit(key, times, seconds)
            return
    _in_memory_limit(key, times, seconds)


def _is_trusted_proxy_ip(raw_ip: str, trusted_nets: tuple) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    return any(addr in net for net in trusted_nets)


def client_ip(request: Request) -> str:
    """Resolve client IP safely without blindly trusting spoofed X-Forwarded-For headers.

    Only honors X-Forwarded-For when BOTH `TRUST_PROXY_HEADERS=1` AND the immediate
    connecting peer IP matches `TRUSTED_PROXY_IPS`. Walks hops right-to-left, rejecting
    malformed entries, and returns the rightmost untrusted IP address.
    """
    peer = request.client.host if request.client and request.client.host else "unknown"
    if os.getenv("TRUST_PROXY_HEADERS", "").strip() != "1":
        return peer
    trusted_nets = parse_trusted_proxies()
    if not trusted_nets or not _is_trusted_proxy_ip(peer, trusted_nets):
        return peer
    xff_lines = request.headers.getlist("x-forwarded-for") if hasattr(request.headers, "getlist") else []
    if not xff_lines:
        raw_single = request.headers.get("x-forwarded-for", "")
        if raw_single:
            xff_lines = [raw_single]
    if not xff_lines:
        return peer
    hops: list[str] = []
    for line in xff_lines:
        for part in line.split(","):
            tok = part.strip()
            if not tok:
                continue
            try:
                hops.append(str(ipaddress.ip_address(tok)))
            except ValueError:
                # Reject malformed/spoofed X-Forwarded-For header safely.
                return peer
    if not hops:
        return peer
    for hop in reversed(hops):
        if not _is_trusted_proxy_ip(hop, trusted_nets):
            return hop
    return hops[0]


def current_user(authorization: str = Header(""), db: Session = Depends(get_db)) -> User:
    data = unsign(authorization.removeprefix("Bearer "))
    uid = data.get("uid") if data else None
    ver = data.get("v") if data else None
    valid_staff = bool(
        data
        and data.get("typ") == "staff"
        and isinstance(uid, int)
        and not isinstance(uid, bool)
        and isinstance(ver, int)
        and not isinstance(ver, bool)
    )
    user = db.get(User, uid) if valid_staff else None
    if not user or not user.active or ver != user.token_version:
        raise HTTPException(401, "login_required")
    return user


def current_citizen(authorization: str = Header(""), db: Session = Depends(get_db)) -> CitizenAccount:
    """Authenticate a citizen account strictly via a `typ='citizen'` signed token.

    Completely isolated from staff `current_user()` tokens: a staff token cannot
    authenticate citizen endpoints and a citizen token cannot authenticate staff ones.
    """
    data = unsign(authorization.removeprefix("Bearer "))
    cid = data.get("cid") if data else None
    ver = data.get("v") if data else None
    valid_citizen = bool(
        data
        and data.get("typ") == "citizen"
        and isinstance(cid, int)
        and not isinstance(cid, bool)
        and isinstance(ver, int)
        and not isinstance(ver, bool)
    )
    acc = db.get(CitizenAccount, cid) if valid_citizen else None
    if not acc or not acc.active or ver != acc.token_version:
        raise HTTPException(401, "login_required")
    return acc


def optional_citizen(authorization: str = Header(""), db: Session = Depends(get_db)) -> CitizenAccount | None:
    """Return the authenticated citizen account if a valid citizen token is sent, else None."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    data = unsign(authorization.removeprefix("Bearer "))
    cid = data.get("cid") if data else None
    ver = data.get("v") if data else None
    if not (
        data
        and data.get("typ") == "citizen"
        and isinstance(cid, int)
        and not isinstance(cid, bool)
        and isinstance(ver, int)
        and not isinstance(ver, bool)
    ):
        return None
    acc = db.get(CitizenAccount, cid)
    if not acc or not acc.active or ver != acc.token_version:
        return None
    return acc


def role(*roles):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "forbidden")
        return user
    return dep


def audit(db: Session, actor: str, action: str, target: str = "", **detail):
    db.add(Audit(actor=actor, action=action, target=target, detail=detail))
