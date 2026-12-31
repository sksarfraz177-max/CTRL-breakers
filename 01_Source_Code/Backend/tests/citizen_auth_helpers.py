"""Shared test helper for real CitizenAccount Bearer authentication in pytest.

Never bypasses or weakens `current_citizen`: creates a real CitizenAccount row in the
active FastAPI `get_db` override database and signs a genuine `typ='citizen'` token.
"""
import secrets

from database import get_db
from main import app
from models import CitizenAccount, now
from security import hash_password, sign


def citizen_headers_for_phone(phone: str, *, session_factory=None) -> dict[str, str]:
    """Return real `Authorization: Bearer <citizen_token>` headers for `phone`."""
    if session_factory is not None:
        db = session_factory()
        try:
            return _headers_in_session(db, phone)
        finally:
            db.close()

    override = app.dependency_overrides.get(get_db)
    if override is None:
        raise RuntimeError("No get_db override active; pass session_factory explicitly")
    gen = override()
    db = next(gen)
    try:
        return _headers_in_session(db, phone)
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def _headers_in_session(db, phone: str) -> dict[str, str]:
    acc = db.query(CitizenAccount).filter_by(phone=phone).first()
    if acc is None:
        suffix = phone[-6:] if len(phone) >= 6 else secrets.token_hex(3)
        acc = CitizenAccount(
            citizen_code=f"TMP-{secrets.token_hex(6)}",
            phone=phone,
            login_id=f"testcit_{suffix}",
            password_hash=hash_password("TestCit!123"),
            address="Test Address",
            display_name="Test Citizen",
            active=True,
            token_version=0,
            created_at=now(),
            last_login_at=now(),
        )
        db.add(acc)
        db.flush()
        acc.citizen_code = f"CIT-{1000 + acc.id}"
        db.commit()
    elif not acc.active:
        acc.active = True
        db.commit()
    tok = sign({"typ": "citizen", "cid": acc.id, "v": acc.token_version}, 24 * 3600)
    return {"Authorization": f"Bearer {tok}"}
