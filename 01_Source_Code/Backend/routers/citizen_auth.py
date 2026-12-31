"""Citizen Authentication & Dashboard API.

Supports:
1. Full Citizen Registration with Login ID + scrypt password + mandatory mobile OTP verification.
2. Citizen Login via normalized Login ID + password (issues isolated `typ='citizen'` token).
3. Secure Forgot Password / OTP-verified password recovery (revokes all old sessions).
4. Legacy passwordless OTP Sign In preserved for backward compatibility with Step 5 accounts.

Completely separate from staff authentication (`/api/auth/login`, `typ='staff'`).
"""
import hmac
import logging
import os
import re
import secrets
from datetime import timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from config import dev_otp_enabled
from database import get_db
from models import CitizenAccount, Complaint, Feedback, FollowUpAction, OtpCode, Report, StatusHistory, now
from schemas import PHONE, OtpSend
from security import audit, check_password, client_ip, current_citizen, hash_password, keyed_hash, limit, sign
from services import civic_memory, community_voice, coordination, escalation_service, followup_agent, injection_guard, severity_engine, truth_service
from services.workflow import find, move, notify, ref

router = APIRouter(prefix="/citizen", tags=["Citizen Auth"])

OTP_TTL = 300
OTP_RESEND_COOLDOWN = 30
CITIZEN_TOKEN_TTL = 24 * 3600

_LOGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{3,39}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(PHONE)


class CitizenOtpVerify(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    phone: str = Field(pattern=PHONE)
    code: str = Field(pattern=r"^\d{6}$")
    display_name: str | None = Field(None, max_length=100)


class CitizenRegisterOtpIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    full_name: str = Field(min_length=2, max_length=100)
    phone: str = Field(pattern=PHONE)
    email: str | None = Field(None, max_length=160)
    address: str = Field(min_length=3, max_length=500)
    login_id: str = Field(min_length=4, max_length=40)
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)


class CitizenRegisterCompleteIn(CitizenRegisterOtpIn):
    code: str = Field(pattern=r"^\d{6}$")


class CitizenLoginIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    login_id: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class CitizenForgotOtpIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    identifier: str = Field(min_length=4, max_length=60)


class CitizenForgotResetIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    identifier: str = Field(min_length=4, max_length=60)
    code: str = Field(pattern=r"^\d{6}$")
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)


def _mask_phone(phone: str) -> str:
    return f"******{phone[-4:]}" if phone and len(phone) >= 4 else "******"


def _normalize_login_id(raw: str) -> str:
    norm = (raw or "").strip().lower()
    if not _LOGIN_ID_RE.fullmatch(norm):
        raise HTTPException(422, "invalid_login_id")
    return norm


def _validate_email(raw: str | None) -> str | None:
    clean = (raw or "").strip()
    if not clean:
        return None
    if len(clean) > 160 or not _EMAIL_RE.fullmatch(clean):
        raise HTTPException(422, "invalid_email")
    return clean.lower()


def _validate_password_policy(password: str, confirm_password: str) -> None:
    if password != confirm_password:
        raise HTTPException(422, "password_mismatch")
    if (
        len(password) < 8
        or len(password) > 128
        or not any(ch.isupper() for ch in password)
        or not any(ch.islower() for ch in password)
        or not any(ch.isdigit() for ch in password)
        or not any(not ch.isalnum() for ch in password)
    ):
        raise HTTPException(422, "weak_password")


def _citizen_profile(acc: CitizenAccount) -> dict:
    return {
        "citizen_code": acc.citizen_code,
        "login_id": acc.login_id or None,
        "phone_masked": _mask_phone(acc.phone),
        "display_name": acc.display_name or None,
        "email": acc.email or None,
        "address": acc.address or None,
        "has_password": bool(acc.password_hash),
        "created_at": acc.created_at,
    }


def _issue_otp_for_phone(db: Session, phone: str, *, log_label: str) -> dict:
    """Shared OTP generator with 30s resend cooldown and hashed persistence."""
    ts = now()
    latest = (
        db.query(OtpCode)
        .filter_by(phone=phone, used=False)
        .order_by(OtpCode.id.desc())
        .first()
    )
    if latest and latest.created_at and latest.created_at > ts - timedelta(seconds=OTP_RESEND_COOLDOWN):
        raise HTTPException(429, "otp_cooldown")

    dev = dev_otp_enabled()
    webhook = os.getenv("SMS_WEBHOOK_URL")
    if not dev and not webhook:
        raise HTTPException(503, "sms_not_configured")

    code = f"{secrets.randbelow(10**6):06d}"
    db.query(OtpCode).filter_by(phone=phone, used=False).update({"used": True})
    db.add(OtpCode(phone=phone, code_hash=keyed_hash(phone + code), created_at=ts))
    db.commit()

    if dev:
        logging.getLogger("otp").warning("DEV_OTP %s for %s: %s", log_label, _mask_phone(phone), code)
        return {"sent": True, "resend_after": OTP_RESEND_COOLDOWN, "dev_code": code}

    try:
        httpx.post(
            webhook,
            json={"phone": phone, "message": f"Your LokSphere OTP is {code}"},
            timeout=10,
        ).raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(502, "sms_failed")
    return {"sent": True, "resend_after": OTP_RESEND_COOLDOWN}


def _consume_otp_for_phone(db: Session, phone: str, code: str) -> None:
    """Verify and atomically consume an OTP code (300s TTL, 5 max attempts)."""
    row = db.query(OtpCode).filter_by(phone=phone, used=False).order_by(OtpCode.id.desc()).first()
    if not row:
        raise HTTPException(400, "otp_expired")
    row_id = row.id
    created_at = row.created_at
    attempts = row.attempts
    code_hash = row.code_hash
    ts = now()
    if created_at < ts - timedelta(seconds=OTP_TTL) or attempts >= 5:
        raise HTTPException(400, "otp_expired")

    matches = hmac.compare_digest(code_hash, keyed_hash(phone + code))
    # End read snapshot before conditional UPDATE to avoid SQLite upgrade deadlocks.
    db.rollback()
    if not matches:
        db.query(OtpCode).filter(
            OtpCode.id == row_id,
            OtpCode.used.is_(False),
            OtpCode.attempts < 5,
        ).update({"attempts": OtpCode.attempts + 1}, synchronize_session=False)
        db.commit()
        raise HTTPException(400, "otp_wrong")

    updated = (
        db.query(OtpCode)
        .filter(
            OtpCode.id == row_id,
            OtpCode.phone == phone,
            OtpCode.used.is_(False),
            OtpCode.attempts < 5,
            OtpCode.created_at >= now() - timedelta(seconds=OTP_TTL),
        )
        .update({"used": True, "attempts": OtpCode.attempts + 1}, synchronize_session=False)
    )
    if updated != 1:
        db.rollback()
        raise HTTPException(400, "otp_expired")


def _lookup_account_by_identifier(db: Session, identifier: str) -> CitizenAccount | None:
    raw = (identifier or "").strip()
    if _PHONE_RE.fullmatch(raw):
        return db.query(CitizenAccount).filter_by(phone=raw).first()
    norm = raw.lower()
    if _LOGIN_ID_RE.fullmatch(norm):
        return db.query(CitizenAccount).filter_by(login_id=norm).first()
    return None


@router.get("/auth/check-login-id")
def check_login_id(
    request: Request,
    login_id: str = Query(..., min_length=4, max_length=40),
    db: Session = Depends(get_db),
):
    """Check whether a normalized citizen Login ID is valid and available."""
    limit(f"citizen_reg_ip:{client_ip(request)}", 40, 600)
    norm = _normalize_login_id(login_id)
    exists = db.query(CitizenAccount.id).filter_by(login_id=norm).first() is not None
    return {"login_id": norm, "available": not exists}


@router.post("/auth/register/otp")
def citizen_register_send_otp(body: CitizenRegisterOtpIn, request: Request, db: Session = Depends(get_db)):
    """Validate registration payload and send mobile OTP WITHOUT creating any account yet."""
    limit(f"citizen_reg_ip:{client_ip(request)}", 20, 600)
    limit(f"citizen_otp:{body.phone}", 3, 600)
    limit(f"citizen_otp_ip:{client_ip(request)}", 20, 3600)

    norm_login = _normalize_login_id(body.login_id)
    _validate_email(body.email)
    _validate_password_policy(body.password, body.confirm_password)

    if db.query(CitizenAccount.id).filter_by(login_id=norm_login).first() is not None:
        raise HTTPException(409, "login_id_taken")

    existing_phone = db.query(CitizenAccount).filter_by(phone=body.phone).first()
    if existing_phone is not None and existing_phone.password_hash is not None:
        raise HTTPException(409, "phone_already_registered")

    return _issue_otp_for_phone(db, body.phone, log_label="citizen register")


@router.post("/auth/register/complete")
def citizen_register_complete(body: CitizenRegisterCompleteIn, request: Request, db: Session = Depends(get_db)):
    """Verify OTP and create (or upgrade legacy OTP-only) citizen account with scrypt password.

    Does NOT issue a session token — redirects citizen cleanly to the Login screen.
    """
    limit(f"citizen_verify_ip:{client_ip(request)}", 30, 600)
    limit(f"citizen_verify:{body.phone}", 10, 600)

    norm_login = _normalize_login_id(body.login_id)
    clean_email = _validate_email(body.email)
    _validate_password_policy(body.password, body.confirm_password)
    clean_name = body.full_name.strip()[:100]
    clean_addr = body.address.strip()[:500]

    # Pre-check uniqueness before consuming the OTP so user can fix without losing code unnecessarily.
    if db.query(CitizenAccount.id).filter_by(login_id=norm_login).first() is not None:
        raise HTTPException(409, "login_id_taken")
    existing_phone = db.query(CitizenAccount).filter_by(phone=body.phone).first()
    if existing_phone is not None and existing_phone.password_hash is not None:
        raise HTTPException(409, "phone_already_registered")

    try:
        _consume_otp_for_phone(db, body.phone, body.code)

        # Re-check inside write transaction to guard against concurrent registrations.
        if db.query(CitizenAccount.id).filter_by(login_id=norm_login).first() is not None:
            db.rollback()
            raise HTTPException(409, "login_id_taken")
        acc = db.query(CitizenAccount).filter_by(phone=body.phone).first()
        ts = now()
        pw_hash = hash_password(body.password)

        if acc is not None:
            if acc.password_hash is not None:
                db.rollback()
                raise HTTPException(409, "phone_already_registered")
            # Safe upgrade of legacy OTP-only account: preserve citizen_code and owned complaints.
            acc.login_id = norm_login
            acc.password_hash = pw_hash
            acc.display_name = clean_name
            acc.email = clean_email
            acc.address = clean_addr
            acc.active = True
            action = "citizen_credentials_added"
        else:
            acc = CitizenAccount(
                citizen_code=f"TMP-{secrets.token_hex(6)}",
                phone=body.phone,
                login_id=norm_login,
                password_hash=pw_hash,
                email=clean_email,
                address=clean_addr,
                display_name=clean_name,
                active=True,
                token_version=0,
                created_at=ts,
                last_login_at=ts,
            )
            db.add(acc)
            db.flush()
            acc.citizen_code = f"CIT-{1000 + acc.id}"
            action = "citizen_registered"

        # Link ONLY unowned complaints whose stored phone matches the OTP-verified phone.
        linked_count = (
            db.query(Complaint)
            .filter(Complaint.phone == body.phone, Complaint.citizen_id.is_(None))
            .update({"citizen_id": acc.id}, synchronize_session=False)
        )
        audit(
            db,
            "citizen",
            action,
            acc.citizen_code,
            linked_existing_count=int(linked_count or 0),
        )
        db.commit()
        return {
            "registered": True,
            "citizen": _citizen_profile(acc),
            "linked_complaints": int(linked_count or 0),
        }
    except HTTPException:
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "login_id_taken")
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


@router.post("/auth/login")
def citizen_login(body: CitizenLoginIn, request: Request, db: Session = Depends(get_db)):
    """Authenticate citizen using normalized Login ID + scrypt password.

    Always returns generic 401 `bad_credentials` on unknown ID, wrong password,
    legacy OTP-only account without a password, or inactive account.
    """
    ip = client_ip(request)
    norm_login = (body.login_id or "").strip().lower()
    limit(f"citizen_login_ip:{ip}", 30, 300)
    limit(f"citizen_login:{ip}:{norm_login[:40]}", 8, 300)

    acc = db.query(CitizenAccount).filter_by(login_id=norm_login).first() if _LOGIN_ID_RE.fullmatch(norm_login) else None
    if not acc or not acc.active or not acc.password_hash or not check_password(body.password, acc.password_hash):
        audit(db, "citizen", "citizen_login_failed", norm_login[:30])
        db.commit()
        raise HTTPException(401, "bad_credentials")

    acc.last_login_at = now()
    token = sign({"typ": "citizen", "cid": acc.id, "v": acc.token_version}, CITIZEN_TOKEN_TTL)
    audit(db, "citizen", "citizen_login", acc.citizen_code)
    db.commit()
    return {
        "token": token,
        "citizen": _citizen_profile(acc),
    }


@router.post("/auth/forgot/otp")
def citizen_forgot_send_otp(body: CitizenForgotOtpIn, request: Request, db: Session = Depends(get_db)):
    """Send password-reset OTP without revealing whether an account exists."""
    ip = client_ip(request)
    limit(f"citizen_forgot_ip:{ip}", 10, 3600)
    limit(f"citizen_forgot:{body.identifier.strip().lower()[:40]}", 3, 3600)

    acc = _lookup_account_by_identifier(db, body.identifier)
    if not acc or not acc.active:
        # Uniform response prevents account enumeration.
        return {"sent": True, "resend_after": OTP_RESEND_COOLDOWN}

    return _issue_otp_for_phone(db, acc.phone, log_label="citizen reset")


@router.post("/auth/forgot/reset")
def citizen_forgot_reset(body: CitizenForgotResetIn, request: Request, db: Session = Depends(get_db)):
    """Verify OTP and reset citizen password; revokes ALL prior citizen sessions."""
    ip = client_ip(request)
    limit(f"citizen_reset_ip:{ip}", 20, 600)
    limit(f"citizen_reset:{body.identifier.strip().lower()[:40]}", 10, 600)
    _validate_password_policy(body.new_password, body.confirm_password)

    acc = _lookup_account_by_identifier(db, body.identifier)
    if not acc or not acc.active:
        raise HTTPException(400, "otp_expired")

    try:
        _consume_otp_for_phone(db, acc.phone, body.code)
        acc = db.get(CitizenAccount, acc.id)
        if not acc or not acc.active:
            db.rollback()
            raise HTTPException(400, "otp_expired")
        acc.password_hash = hash_password(body.new_password)
        acc.token_version = int(acc.token_version or 0) + 1
        audit(db, "citizen", "citizen_password_reset", acc.citizen_code)
        db.commit()
        return {"ok": True}
    except HTTPException:
        raise
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


# ---------------- Legacy Passwordless OTP Auth (Preserved for Step 5 Compatibility) ----------------

@router.post("/auth/otp/send")
def citizen_send_otp(body: OtpSend, request: Request, db: Session = Depends(get_db)):
    """Send a 6-digit OTP for legacy OTP-only citizen sign-in/sign-up."""
    limit(f"citizen_otp:{body.phone}", 3, 600)
    limit(f"citizen_otp_ip:{client_ip(request)}", 20, 3600)
    return _issue_otp_for_phone(db, body.phone, log_label="citizen auth")


@router.post("/auth/otp/verify")
def citizen_verify_otp(body: CitizenOtpVerify, request: Request, db: Session = Depends(get_db)):
    """Verify OTP and sign in (existing phone) or register (first-time verified phone)."""
    limit(f"citizen_verify_ip:{client_ip(request)}", 30, 600)
    limit(f"citizen_verify:{body.phone}", 10, 600)

    try:
        _consume_otp_for_phone(db, body.phone, body.code)
        acc = db.query(CitizenAccount).filter_by(phone=body.phone).first()
        is_new_account = False
        login_ts = now()
        clean_name = (body.display_name or "").strip()[:100] or None

        if acc is None:
            is_new_account = True
            acc = CitizenAccount(
                citizen_code=f"TMP-{secrets.token_hex(6)}",
                phone=body.phone,
                display_name=clean_name,
                active=True,
                token_version=0,
                created_at=login_ts,
                last_login_at=login_ts,
            )
            db.add(acc)
            db.flush()
            acc.citizen_code = f"CIT-{1000 + acc.id}"
        else:
            if not acc.active:
                db.rollback()
                raise HTTPException(401, "login_required")
            acc.last_login_at = login_ts
            if clean_name and not acc.display_name:
                acc.display_name = clean_name

        linked_count = (
            db.query(Complaint)
            .filter(Complaint.phone == body.phone, Complaint.citizen_id.is_(None))
            .update({"citizen_id": acc.id}, synchronize_session=False)
        )

        token = sign({"typ": "citizen", "cid": acc.id, "v": acc.token_version}, CITIZEN_TOKEN_TTL)
        audit(
            db,
            "citizen",
            "citizen_registered" if is_new_account else "citizen_login",
            acc.citizen_code,
            linked_existing_count=int(linked_count or 0),
        )
        db.commit()
        return {
            "token": token,
            "is_new_account": is_new_account,
            "citizen": _citizen_profile(acc),
            "linked_complaints": int(linked_count or 0),
        }
    except HTTPException:
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "duplicate_submission")
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


@router.post("/auth/logout")
def citizen_logout(citizen: CitizenAccount = Depends(current_citizen), db: Session = Depends(get_db)):
    """Revoke all active sessions for this citizen account by incrementing token_version."""
    db.query(CitizenAccount).filter_by(id=citizen.id).update(
        {"token_version": CitizenAccount.token_version + 1},
        synchronize_session=False,
    )
    audit(db, "citizen", "citizen_logout", citizen.citizen_code)
    db.commit()
    return {"ok": True}


@router.get("/me")
def citizen_me(citizen: CitizenAccount = Depends(current_citizen), db: Session = Depends(get_db)):
    """Return the authenticated citizen's profile and complaint count."""
    count = db.query(Complaint).filter_by(citizen_id=citizen.id).count()
    return {**_citizen_profile(citizen), "complaint_count": count}


@router.get("/complaints")
def citizen_complaints(citizen: CitizenAccount = Depends(current_citizen), db: Session = Depends(get_db)):
    """List ONLY complaints owned by the authenticated citizen account."""
    rows = (
        db.query(Complaint)
        .filter(Complaint.citizen_id == citizen.id)
        .order_by(Complaint.id.desc())
        .limit(200)
        .all()
    )
    return [
        {
            "ref": ref(c),
            "title": c.title,
            "category": c.category,
            "subcategory": c.subcategory,
            "department": c.department,
            "area": c.area,
            "status": c.status,
            "created_at": c.created_at,
            "resolved_at": c.resolved_at,
            "priority_summary": severity_engine.citizen_priority_summary(db, c),
            "common_grievance": community_voice.citizen_group_for_complaint(db, c),
        }
        for c in rows
    ]


@router.get("/complaints/{complaint_ref}")
def citizen_complaint_detail(
    complaint_ref: str,
    citizen: CitizenAccount = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    """Return safe tracking details for a single complaint owned by the citizen."""
    c = find(db, complaint_ref)
    if c.citizen_id != citizen.id:
        raise HTTPException(404, "not_found")
    history = db.query(StatusHistory).filter_by(complaint_id=c.id).order_by(StatusHistory.id)
    fb = db.query(Feedback).filter_by(complaint_id=c.id).first()
    has_followup_clarify = db.query(FollowUpAction.id).filter(
        FollowUpAction.complaint_id == c.id,
        FollowUpAction.status == "approved",
        FollowUpAction.audience == "citizen",
        FollowUpAction.trigger_type.in_(("missing_citizen_info", "unanswered_clarification")),
    ).first() is not None
    trace = c.ai_trace if isinstance(c.ai_trace, list) else []
    u_step = next((s for s in trace if isinstance(s, dict) and s.get("agent") == "understanding"), None)
    has_trace_clarify = bool(isinstance(u_step, dict) and isinstance(u_step.get("out"), dict) and u_step["out"].get("clarification_required"))
    return {
        "ref": ref(c),
        "title": c.title,
        "description": c.description,
        "category": c.category,
        "subcategory": c.subcategory,
        "department": c.department,
        "area": c.area,
        "status": c.status,
        "created_at": c.created_at,
        "resolved_at": c.resolved_at,
        "history": [{"status": h.new, "at": h.at} for h in history],
        "feedback": fb.rating if fb else None,
        "feedback_detail": {"rating": fb.rating, "comment": fb.comment or "", "at": fb.at} if fb else None,
        "reopen_history": [
            {"text": r.text, "at": r.at}
            for r in db.query(Report).filter_by(complaint_id=c.id, kind="reopen").order_by(Report.id.asc())
        ],
        "clarification_requested": bool(has_followup_clarify or has_trace_clarify),
        "coordination": coordination.citizen_progress(db, c.id),
        "followups": followup_agent.citizen_followups(db, c.id),
        "clarification_replies": [
            {"text": r.text, "at": r.at}
            for r in db.query(Report).filter_by(complaint_id=c.id, kind="clarification").order_by(Report.id.asc())
        ],
        "common_grievance": community_voice.citizen_group_for_complaint(db, c),
        "priority_summary": severity_engine.citizen_priority_summary(db, c),
    }


class CitizenFeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    rating: int = Field(ge=1, le=5)
    comment: str = Field("", max_length=1000)


class CitizenReopenIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=5, max_length=1000)


class CitizenClarifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=5, max_length=1000)


def _owned_by_citizen(db: Session, complaint_ref: str, citizen: CitizenAccount) -> Complaint:
    c = find(db, complaint_ref)
    if c.citizen_id != citizen.id:
        raise HTTPException(404, "not_found")
    return c


@router.post("/complaints/{complaint_ref}/feedback")
def citizen_submit_feedback(
    complaint_ref: str,
    body: CitizenFeedbackIn,
    request: Request,
    citizen: CitizenAccount = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    limit(f"cit_fb:{client_ip(request)}:{citizen.id}", 30, 600)
    c = _owned_by_citizen(db, complaint_ref, citizen)
    if c.status != "Resolved":
        raise HTTPException(409, "invalid_status")
    if db.query(Feedback).filter_by(complaint_id=c.id).first():
        raise HTTPException(409, "already_done")
    try:
        fb = Feedback(complaint_id=c.id, rating=body.rating, comment=body.comment)
        db.add(fb)
        audit(db, citizen.citizen_code, "feedback", ref(c), rating=body.rating)
        truth_service.record_snapshot(db, c, trigger="feedback", actor="citizen", feedback_override=fb, use_savepoint=False)
        db.commit()
        return {"ok": True, "feedback_detail": {"rating": fb.rating, "comment": fb.comment or "", "at": fb.at}}
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "already_done")
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


@router.post("/complaints/{complaint_ref}/reopen")
def citizen_reopen_complaint(
    complaint_ref: str,
    body: CitizenReopenIn,
    request: Request,
    citizen: CitizenAccount = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    limit(f"cit_reopen:{client_ip(request)}:{citizen.id}", 20, 600)
    c = _owned_by_citizen(db, complaint_ref, citizen)
    if c.status != "Resolved":
        raise HTTPException(409, "invalid_status")
    try:
        pre_fb = db.query(Feedback).filter_by(complaint_id=c.id).first()
        truth_service.record_snapshot(db, c, trigger="pre_reopen", actor="citizen", feedback_override=pre_fb, use_savepoint=False)
        move(db, c, "Reopened", "citizen", body.reason, allowed=["Resolved"])
        db.add(Report(complaint_id=c.id, kind="reopen", result="reopened", text=body.reason))
        c.reopen_count = (c.reopen_count or 0) + 1
        if c.recurrence_of is None and c.relation_type != "recurrence":
            c.relation_type = "reopened"
        c.resolved_at, c.quality = None, None
        db.query(Feedback).filter_by(complaint_id=c.id).delete()
        escalation_service.record_reopen_cycle(db, c, reason=body.reason, actor="citizen")
        severity_engine.assess_and_record(db, c, trigger="reopen", actor="citizen")
        notify(db, "n_reopened", c, role="admin")
        if c.officer_id:
            notify(db, "n_reopened", c, user_id=c.officer_id)
        civic_memory.refresh_pattern_for_complaint(db, c)
        truth_service.record_snapshot(db, c, trigger="reopen", actor="citizen", use_savepoint=False)
        audit(db, citizen.citizen_code, "citizen_reopen", ref(c), reopen_count=c.reopen_count)
        db.commit()
        return {"ok": True, "status": "Reopened"}
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


@router.post("/complaints/{complaint_ref}/clarify")
def citizen_clarify_complaint(
    complaint_ref: str,
    body: CitizenClarifyIn,
    request: Request,
    citizen: CitizenAccount = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    limit(f"cit_clarify:{client_ip(request)}:{citizen.id}", 20, 600)
    c = _owned_by_citizen(db, complaint_ref, citizen)
    has_followup = db.query(FollowUpAction.id).filter(
        FollowUpAction.complaint_id == c.id,
        FollowUpAction.status == "approved",
        FollowUpAction.audience == "citizen",
        FollowUpAction.trigger_type.in_(("missing_citizen_info", "unanswered_clarification")),
    ).first() is not None
    trace = c.ai_trace if isinstance(c.ai_trace, list) else []
    u_step = next((s for s in trace if isinstance(s, dict) and s.get("agent") == "understanding"), None)
    has_trace = bool(isinstance(u_step, dict) and isinstance(u_step.get("out"), dict) and u_step["out"].get("clarification_required"))
    if not (has_followup or has_trace):
        raise HTTPException(409, "clarification_not_requested")
    try:
        rep = Report(complaint_id=c.id, kind="clarification", result="citizen_reply", text=body.text)
        db.add(rep)
        audit(db, citizen.citizen_code, "citizen_clarification", ref(c), length=len(body.text))
        injection_guard.audit_if_suspected(db, citizen.citizen_code, ref(c), body.text, source="citizen_clarification")
        notify(db, "n_needs_review", c, role="admin")
        if c.officer_id:
            notify(db, "n_assigned", c, user_id=c.officer_id)
        db.commit()
        return {"ok": True, "at": rep.at}
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")
