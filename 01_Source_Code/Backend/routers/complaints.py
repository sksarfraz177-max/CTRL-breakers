"""Citizen and public endpoints. No account is ever needed."""
import hmac
import logging
import os
import re
import secrets
from datetime import date, datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from catalog import CATEGORIES
from config import dev_otp_enabled, max_gps_accuracy_metres
from database import get_db
from pydantic import BaseModel, ConfigDict, Field
from models import CitizenAccount, Complaint, Evidence, Feedback, FollowUpAction, OtpCode, Report, StatusHistory, now
from schemas import Analyze, Ask, ComplaintCreate, FeedbackIn, OtpSend, OtpVerify, Reopen, Track, UnderstandRequest
from security import audit, client_ip, consume_otp_token, current_citizen, is_otp_token_active, issue_otp_token, keyed_hash, limit, unsign, validate_otp_token
from services import agents, ai, assistant, civic_memory, community_voice, coordination, escalation_service, evidence, followup_agent, injection_guard, policy_service, root_cause, severity_engine, truth_service
from services.workflow import effective_sla, find, move, notify, ref

router = APIRouter(tags=["Citizen"])
OTP_TTL = 300


@router.get("/meta")
def meta(db: Session = Depends(get_db)):
    policy_ctx = policy_service.resolve_effective_policy(db)
    taxonomy = policy_service.extract_category_taxonomy(policy_ctx["policy_doc"])
    return {
        "categories": {
            k: {
                "department": v["department"],
                "subcategories": list(v["subcategories"]),
                "custom_fields": list(v.get("custom_fields") or []),
            }
            for k, v in taxonomy.items()
        },
        "policy_version": policy_ctx.get("version_number"),
        "server_stt": ai.stt_available(),
        "gemini": ai.enabled(),
        "max_gps_accuracy_m": max_gps_accuracy_metres(),
    }


@router.post("/otp/send")
def send_otp(body: OtpSend, request: Request, db: Session = Depends(get_db)):
    limit(f"otp:{body.phone}", 3, 600)
    limit(f"otpip:{client_ip(request)}", 20, 3600)
    dev = dev_otp_enabled()
    webhook = os.getenv("SMS_WEBHOOK_URL")
    if not dev and not webhook:
        raise HTTPException(503, "sms_not_configured")
    code = f"{secrets.randbelow(10**6):06d}"
    db.query(OtpCode).filter_by(phone=body.phone, used=False).update({"used": True})
    db.add(OtpCode(phone=body.phone, code_hash=keyed_hash(body.phone + code)))
    db.commit()
    if dev:
        logging.getLogger("otp").warning("DEV_OTP for ******%s: %s", body.phone[-4:], code)
        return {"sent": True, "dev_code": code}
    try:
        httpx.post(webhook, json={"phone": body.phone, "message": f"Your grievance OTP is {code}"}, timeout=10).raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(502, "sms_failed")
    return {"sent": True}


@router.post("/otp/verify")
def verify_otp(body: OtpVerify, request: Request, db: Session = Depends(get_db)):
    limit(f"otpverify_ip:{client_ip(request)}", 30, 600)
    limit(f"otpverify:{body.phone}", 10, 600)
    row = db.query(OtpCode).filter_by(phone=body.phone, used=False).order_by(OtpCode.id.desc()).first()
    if not row:
        raise HTTPException(400, "otp_expired")
    row_id = row.id
    created_at = row.created_at
    attempts = row.attempts
    code_hash = row.code_hash
    ts = now()
    if created_at < ts - timedelta(seconds=OTP_TTL) or attempts >= 5:
        raise HTTPException(400, "otp_expired")
    matches = hmac.compare_digest(code_hash, keyed_hash(body.phone + body.code))
    # End the read snapshot before the conditional UPDATE to avoid SQLite upgrade deadlocks.
    db.rollback()
    try:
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
                OtpCode.phone == body.phone,
                OtpCode.used.is_(False),
                OtpCode.attempts < 5,
                OtpCode.created_at >= now() - timedelta(seconds=OTP_TTL),
            )
            .update({"used": True, "attempts": OtpCode.attempts + 1}, synchronize_session=False)
        )
        if updated != 1:
            db.rollback()
            raise HTTPException(400, "otp_expired")
        otp_token = issue_otp_token(db, body.phone, body.purpose)
        db.commit()
        return {"otp_token": otp_token}
    except OperationalError:
        db.rollback()
        raise HTTPException(400, "otp_expired")


def _history(db):
    """Non-resolved, non-unreviewed-sensitive history for duplicate checks."""
    rows = (
        db.query(Complaint)
        .filter(
            Complaint.status != "Resolved",
            or_(
                Complaint.sensitive.is_(False),
                Complaint.sensitive.is_(None),
                Complaint.human_reviewed.is_(True),
            ),
        )
        .order_by(Complaint.id.desc())
        .limit(500)
    )
    return [(c.id, c.category, c.area, c.description, c.created_at) for c in rows]


def _preview_related(
    mem_history: list[dict],
    *,
    category: str,
    subcategory: str,
    area: str,
    street: str | None,
    landmark: str | None,
    ward: str | None,
    latitude: float | None,
    longitude: float | None,
    text: str,
    understanding_obj: dict | None,
    sensitive: bool,
) -> dict:
    if sensitive:
        return {"duplicates": [], "recurrences": [], "all": []}
    u_obj = understanding_obj or {}
    new_item = {
        "category": category,
        "subcategory": subcategory,
        "area": (area or "").strip(),
        "street": street,
        "landmark": landmark,
        "ward": ward,
        "latitude": latitude,
        "longitude": longitude,
        "text": text,
        "affected_asset": u_obj.get("affected_asset"),
        "symptoms": u_obj.get("symptoms") or [],
    }
    return civic_memory.find_related_complaints(new_item, mem_history)


@router.post("/ai/analyze")
def analyze(body: Analyze, request: Request, db: Session = Depends(get_db)):
    limit(f"analyze:{client_ip(request)}", 60, 600)
    policy_ctx = policy_service.resolve_effective_policy(db, deepcopy_doc=False)
    p_doc = policy_ctx["policy_doc"] if policy_ctx["source"] == "versioned" else None
    mem_history = civic_memory.load_history_items(db)
    r = agents.analyze(
        body.text,
        body.area,
        [],
        effective_sla_map=policy_service.extract_sla_map(policy_ctx["policy_doc"]),
        effective_dept_map=policy_service.extract_department_map(policy_ctx["policy_doc"]),
        policy_doc=p_doc,
    )
    u_obj = r.get("understanding") or {}
    u_loc = u_obj.get("location") or {}
    mem_matches = _preview_related(
        mem_history,
        category=r["category"],
        subcategory=r["subcategory"],
        area=body.area or u_loc.get("area") or "",
        street=u_loc.get("street"),
        landmark=u_loc.get("landmark"),
        ward=u_loc.get("ward"),
        latitude=body.latitude,
        longitude=body.longitude,
        text=body.text,
        understanding_obj=u_obj,
        sensitive=bool(r["sensitive"]),
    )
    keys = ("title", "language", "category", "subcategory", "department", "urgency", "sensitive",
            "missing", "confidence")
    # Only IDs and scores of possible duplicates: no other citizen's text leaks.
    return {
        **{k: r[k] for k in keys},
        "duplicates": [{"ref": m["ref"], "score": m["score"]} for m in mem_matches["duplicates"]],
    }


@router.post("/ai/understand")
def understand(body: UnderstandRequest, request: Request, db: Session = Depends(get_db)):
    limit(f"understand:{client_ip(request)}", 60, 600)
    overrides = {}
    if body.category:
        overrides["category"] = body.category
    if body.subcategory:
        overrides["subcategory"] = body.subcategory
    policy_ctx = policy_service.resolve_effective_policy(db, deepcopy_doc=False)
    p_doc = policy_ctx["policy_doc"] if policy_ctx["source"] == "versioned" else None
    mem_history = civic_memory.load_history_items(db)
    out = agents.understand_complaint(
        text=body.text,
        area=body.area,
        street=body.street,
        landmark=body.landmark,
        ward=body.ward,
        address=body.address,
        language_hint=body.language,
        clarification_answer=body.clarification_answer,
        asked_questions=body.asked_questions,
        overrides=overrides,
        history=[],
        effective_sla_map=policy_service.extract_sla_map(policy_ctx["policy_doc"]),
        effective_dept_map=policy_service.extract_department_map(policy_ctx["policy_doc"]),
        policy_doc=p_doc,
    )
    u_loc = out.get("location") or {}
    mem_matches = _preview_related(
        mem_history,
        category=out["category"],
        subcategory=out["subcategory"],
        area=body.area or out.get("area") or "",
        street=body.street or u_loc.get("street"),
        landmark=body.landmark or u_loc.get("landmark"),
        ward=body.ward or u_loc.get("ward"),
        latitude=body.latitude,
        longitude=body.longitude,
        text=body.text,
        understanding_obj=out,
        sensitive=bool(out.get("sensitive", False)),
    )
    inj = injection_guard.inspect_text(f"{body.text} {body.clarification_answer}")
    out["prompt_injection_suspected"] = bool(inj["suspected"])
    out["duplicates"] = [{"ref": m["ref"], "score": m["score"]} for m in mem_matches["duplicates"]]
    out["recurrences"] = [{"ref": m["ref"], "score": m["score"]} for m in mem_matches["recurrences"]]
    # Reflect live Civic Memory matches in pipeline stage 7 metadata without leaking private PII.
    for st in out.get("pipeline_stages") or []:
        if st.get("stage") == 7:
            st["status"] = "match_found" if (out["duplicates"] or out["recurrences"]) else "none"
            st["duplicates"] = len(out["duplicates"])
            st["recurrences"] = len(out["recurrences"])
    return out


@router.post("/ai/transcribe")
def transcribe(request: Request, audio: UploadFile = File(...), language: str = Form("")):
    limit(f"stt:{client_ip(request)}", 20, 600)
    raw_lang = (language or "").strip()
    lang_hint: str | None = None
    if raw_lang:
        lang_hint = ai.normalize_voice_language(raw_lang)
        if lang_hint is None:
            raise HTTPException(422, "unsupported_language")
    mime = ai.normalize_audio_mime(audio.content_type)
    if not mime:
        raise HTTPException(415, "unsupported_audio_type")
    data = audio.file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "file_too_large")
    if not data:
        raise HTTPException(400, "invalid_audio")
    if not ai.validate_audio_content(data, mime):
        raise HTTPException(415, "unsupported_audio_type")
    try:
        result = ai.transcribe_with_meta(data, mime, language_hint=lang_hint)
    except Exception:
        raise HTTPException(503, "stt_unavailable")
    if result is None:
        raise HTTPException(503, "stt_unavailable")
    return result


@router.post("/complaints/")
def create_complaint(
    body: ComplaintCreate,
    request: Request,
    citizen: CitizenAccount = Depends(current_citizen),
    db: Session = Depends(get_db),
):
    limit(f"create:{client_ip(request)}", 30, 3600)
    # Safe idempotent retry: if caller re-sends an already-succeeded submission with the same
    # idempotency_key AND belongs to the authenticated citizen (and matching submit OTP phone),
    # return the original complaint ref without creating a duplicate or re-exposing tracking_code.
    if body.idempotency_key:
        existing = db.query(Complaint).filter_by(idempotency_key=body.idempotency_key).first()
        if existing is not None:
            raw_sig = unsign(body.otp_token)
            if (
                raw_sig
                and raw_sig.get("typ") == "otp"
                and raw_sig.get("purpose") == "submit"
                and existing.phone
                and hmac.compare_digest(str(raw_sig.get("phone") or ""), existing.phone)
                and (existing.citizen_id == citizen.id or existing.citizen_id is None)
            ):
                return {
                    "ref": ref(existing),
                    "tracking_code": None,
                    "category": existing.category,
                    "department": existing.department,
                    "idempotent_replay": True,
                }
            raise HTTPException(409, "idempotency_conflict")
    tok_data = validate_otp_token(body.otp_token, expected_purpose="submit")
    if not tok_data:
        raise HTTPException(401, "otp_required")
    phone = tok_data["phone"]
    if not citizen.phone or not hmac.compare_digest(phone, citizen.phone):
        raise HTTPException(403, "forbidden")
    limit(f"create_phone:{phone}", 10, 86400)
    # Run read-only history fetch and AI analysis before acquiring the OTP write lock.
    manual_loc = {
        "area": body.area,
        "street": body.street,
        "landmark": body.landmark,
        "ward": body.ward,
        "exact_address": body.address,
    }
    overrides = {}
    if body.category:
        overrides["category"] = body.category
    if body.subcategory:
        overrides["subcategory"] = body.subcategory
    policy_ctx = policy_service.resolve_effective_policy(db)
    effective_taxonomy = policy_service.extract_category_taxonomy(policy_ctx["policy_doc"])
    sla_map = policy_service.extract_sla_map(policy_ctx["policy_doc"])
    dept_map = policy_service.extract_department_map(policy_ctx["policy_doc"])
    mem_history = civic_memory.load_history_items(db)
    r = agents.analyze(
        body.description,
        body.area,
        [],
        clarification_answer=body.clarification_answer,
        manual_location=manual_loc,
        overrides=overrides,
        effective_sla_map=sla_map,
        effective_dept_map=dept_map,
        policy_doc=policy_ctx["policy_doc"] if policy_ctx["source"] == "versioned" else None,
    )
    # End the read snapshot from load_history_items() before UPDATE otp_tokens to avoid SQLite upgrade deadlocks.
    db.rollback()
    # Validate category & subcategory against effective policy BEFORE consuming the OTP token.
    if body.category is not None and body.category not in effective_taxonomy:
        raise HTTPException(422, "invalid")
    category = body.category if body.category in effective_taxonomy else r["category"]
    if category not in effective_taxonomy:
        category = "other" if "other" in effective_taxonomy else next(iter(effective_taxonomy))
    cat_entry = effective_taxonomy[category]
    allowed_subs = cat_entry["subcategories"]
    if body.subcategory is not None:
        if body.subcategory not in allowed_subs and body.subcategory != "general":
            raise HTTPException(422, "invalid")
        subcategory = body.subcategory
    elif category == r["category"] and (r["subcategory"] in allowed_subs or r["subcategory"] == "general"):
        subcategory = r["subcategory"]
    else:
        subcategory = allowed_subs[0]
    eff_department = cat_entry["department"]
    eff_sla_hours = int(cat_entry["sla"])
    cf_values, cf_errors = policy_service.validate_custom_fields(
        cat_entry.get("custom_fields") or [],
        body.custom_fields,
    )
    if cf_errors:
        raise HTTPException(422, {"code": "invalid_custom_fields", "fields": cf_errors})
    token = consume_otp_token(db, body.otp_token, expected_purpose="submit", expected_phone=phone, commit=False)
    if not token:
        raise HTTPException(401, "otp_required")
    try:
        u_obj = r.get("understanding") or {}
        u_loc = u_obj.get("location") or {}
        eff_street = body.street or u_loc.get("street")
        eff_landmark = body.landmark or u_loc.get("landmark")
        eff_ward = body.ward or u_loc.get("ward")
        # Civic Memory matching (separates active duplicates vs post-resolution recurrences; skips unreviewed sensitive).
        mem_matches = _preview_related(
            mem_history,
            category=category,
            subcategory=subcategory,
            area=body.area,
            street=eff_street,
            landmark=eff_landmark,
            ward=eff_ward,
            latitude=body.latitude,
            longitude=body.longitude,
            text=body.description,
            understanding_obj=u_obj,
            sensitive=bool(r["sensitive"]),
        )
        dup_id = mem_matches["duplicates"][0]["id"] if mem_matches["duplicates"] else None
        rec_id = mem_matches["recurrences"][0]["id"] if mem_matches["recurrences"] else None
        rel_type = "recurrence" if rec_id else "duplicate" if dup_id else None
        code = secrets.token_urlsafe(9)
        created_ts = now()
        snapshot = policy_service.build_complaint_snapshot(
            policy_ctx,
            category=category,
            subcategory=subcategory,
            department=eff_department,
            sla_hours=eff_sla_hours,
            custom_field_values=cf_values,
            captured_at=created_ts,
        )
        linked_citizen = citizen
        c = Complaint(
            title=body.title, description=body.description, language=body.language, category=category,
            subcategory=subcategory,
            department=eff_department, area=body.area.strip(),
            street=eff_street,
            landmark=eff_landmark,
            ward=eff_ward,
            address=body.address, latitude=body.latitude,
            longitude=body.longitude,
            gps_accuracy=round(float(body.gps_accuracy), 2),
            gps_captured_at=body.gps_captured_at,
            phone=token["phone"],
            citizen_id=linked_citizen.id,
            tracking_code=keyed_hash(code), urgency=r["urgency"],
            sensitive=r["sensitive"], ai_trace=r["trace"], created_at=created_ts,
            sla_due=created_ts + timedelta(hours=eff_sla_hours),
            duplicate_of=dup_id, recurrence_of=rec_id, relation_type=rel_type,
            policy_version_id=policy_ctx["policy_version_id"], policy_snapshot=snapshot,
            idempotency_key=body.idempotency_key)
        db.add(c)
        db.flush()
        if mem_matches["all"]:
            civic_memory.record_links(db, c.id, mem_matches["all"])
        common_group = community_voice.evaluate_and_link_complaint(db, c)
        severity_engine.assess_and_record(db, c, trigger="intake", actor="system")
        db.add(StatusHistory(complaint_id=c.id, previous="", new="Submitted", actor="citizen", reason=""))
        # Privacy-safe AI audit records (no raw complaint text, phone, OTP, or auth tokens).
        audit(
            db,
            "system",
            "ai_classified",
            ref(c),
            category=c.category,
            subcategory=c.subcategory,
            department=c.department,
            urgency=c.urgency,
            sensitive=bool(c.sensitive),
            llm_failed=bool(r.get("llm_failed", False)),
            duplicate_count=len(mem_matches["duplicates"]),
            recurrence_count=len(mem_matches["recurrences"]),
            gps_recorded=True,
            gps_accuracy_m=round(float(body.gps_accuracy), 1),
        )
        if r.get("llm_failed"):
            audit(db, "system", "ai_fallback", ref(c), reason="llm_unavailable_or_invalid")
        inj = injection_guard.inspect_text(f"{body.title} {body.description} {body.clarification_answer}")
        if inj["suspected"]:
            audit(
                db,
                "system",
                "prompt_injection_suspected",
                ref(c),
                source="citizen_submission",
                codes=inj["codes"],
                obfuscation_detected=inj["obfuscation_detected"],
            )
        if body.category in effective_taxonomy and body.category != r["category"]:
            audit(db, "citizen", "ai_category_overridden", ref(c), suggested=r["category"], selected=body.category)
        if c.sensitive:
            move(db, c, "Pending Verification", "system")
            notify(db, "n_new_verification", c, role="verifier")
            notify(db, "n_needs_review", c, role="admin")
        else:
            # Option A AI-first intake: validate non-sensitive complaints automatically
            # and route directly to Verified so Main Admin can assign without verifier queue noise.
            move(db, c, "Verified", "ai_verifier", "AI intake validation passed (non-sensitive)")
            c.verification_result = "ai_intake_verified"
            db.add(Report(
                complaint_id=c.id,
                user_id=None,
                kind="ai_verification",
                result="ai_intake_verified",
                text="AI initial validation completed for non-sensitive complaint. Ready for Admin assignment.",
            ))
            audit(db, "ai_verifier", "ai_intake_verified", ref(c), category=c.category, department=c.department)
            notify(db, "n_assign", c, role="admin")
            if c.duplicate_of or c.recurrence_of:
                notify(db, "n_needs_review", c, role="admin")
        civic_memory.refresh_pattern_for_complaint(db, c)
        db.commit()
        resp_payload = {"ref": ref(c), "tracking_code": code, "category": category, "department": c.department}
        if common_group:
            resp_payload["common_grievance"] = common_group
        return resp_payload
    except IntegrityError:
        db.rollback()
        if body.idempotency_key:
            existing = db.query(Complaint).filter_by(idempotency_key=body.idempotency_key).first()
            if existing is not None and existing.phone and hmac.compare_digest(existing.phone, phone):
                return {
                    "ref": ref(existing),
                    "tracking_code": None,
                    "category": existing.category,
                    "department": existing.department,
                    "idempotent_replay": True,
                }
        raise HTTPException(409, "duplicate_submission")
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")
    except Exception:
        db.rollback()
        raise


def _lock_complaint(db: Session, cid: int) -> Complaint | None:
    q = db.query(Complaint).filter(Complaint.id == cid)
    if db.get_bind().dialect.name != "sqlite":
        q = q.with_for_update()
    return q.first()


def _owned(db: Session, body: Track, purpose: str = "track", check=None, commit_token: bool = True) -> Complaint:
    """Verify ownership via tracking code (reusable) or single-use purpose-bound OTP.

    When using an OTP token, ends any prior read snapshot before executing the
    conditional UPDATE on otp_tokens (avoiding SQLite DEFERRED upgrade deadlocks).
    Business precondition `check(c)` is verified both before consuming the token
    and again inside the same write transaction after the UPDATE.
    """
    c = find(db, body.complaint_id)
    by_code = bool(body.tracking_code and c.tracking_code and hmac.compare_digest(keyed_hash(body.tracking_code), c.tracking_code))
    if by_code:
        if check:
            check(c)
        return c
    if not (c.phone and body.otp_token):
        raise HTTPException(404, "not_found")
    if not is_otp_token_active(db, body.otp_token, expected_purpose=purpose, expected_phone=c.phone):
        raise HTTPException(404, "not_found")
    if check:
        check(c)
    cid, c_phone = c.id, c.phone
    # Release the read snapshot so UPDATE otp_tokens starts a fresh write transaction.
    db.rollback()
    if not consume_otp_token(db, body.otp_token, expected_purpose=purpose, expected_phone=c_phone, commit=False):
        raise HTTPException(404, "not_found")
    try:
        fresh = _lock_complaint(db, cid)
        if not fresh or not fresh.phone or not hmac.compare_digest(fresh.phone, c_phone):
            db.rollback()
            raise HTTPException(404, "not_found")
        if check:
            check(fresh)
        if commit_token:
            db.commit()
        return fresh
    except HTTPException:
        db.rollback()
        raise
    except OperationalError:
        db.rollback()
        raise HTTPException(404, "not_found")


@router.post("/complaints/{complaint_ref}/photo")
def citizen_photo(complaint_ref: str, request: Request, tracking_code: str = Form(...), photo: UploadFile = File(...), db: Session = Depends(get_db)):
    limit(f"cphoto:{client_ip(request)}", 20, 600)
    c = _owned(db, Track(complaint_id=complaint_ref, tracking_code=tracking_code))
    if db.query(Evidence).filter_by(complaint_id=c.id, kind="citizen").count() >= 3:
        raise HTTPException(409, "photo_limit")
    e = evidence.save(photo, c, "citizen")
    try:
        evidence.apply_near_duplicate_flag(db, e)
        db.add(e)
        audit(db, "citizen", "evidence", ref(c), kind="citizen", sha256=e.sha256, flags=e.flags)
        db.commit()
    except Exception:
        db.rollback()
        evidence.cleanup_files(e.path)
        raise
    return {"ok": True}


@router.post("/complaints/track")
def track(body: Track, request: Request, db: Session = Depends(get_db)):
    limit(f"track:{client_ip(request)}", 60, 600)
    c = _owned(db, body, purpose="track")
    history = db.query(StatusHistory).filter_by(complaint_id=c.id).order_by(StatusHistory.id)
    fb = db.query(Feedback).filter_by(complaint_id=c.id).first()
    ai_ver = truth_service.get_latest_ai_verification(db, c.id)
    esc_info = truth_service.get_escalation_info(db, c.id)
    ver_mode = "human_verifier" if (c.sensitive or (esc_info and esc_info["pending"])) else "ai_verification"
    return {"ref": ref(c), "title": c.title, "description": c.description, "category": c.category,
            "subcategory": c.subcategory, "department": c.department, "area": c.area, "status": c.status,
            "created_at": c.created_at, "resolved_at": c.resolved_at,
            "verification_mode": ver_mode,
            "ai_verification_status": ai_ver["verdict"] if (ai_ver and not c.sensitive) else None,
            "history": [{"status": h.new, "at": h.at} for h in history],
            "feedback": fb.rating if fb else None,
            "coordination": coordination.citizen_progress(db, c.id),
            "followups": followup_agent.citizen_followups(db, c.id),
            "clarification_replies": [
                {"text": r.text, "at": r.at}
                for r in db.query(Report).filter_by(complaint_id=c.id, kind="clarification").order_by(Report.id.asc())
            ],
            "common_grievance": community_voice.citizen_group_for_complaint(db, c),
            "priority_summary": severity_engine.citizen_priority_summary(db, c)}


class ClarifyIn(Track):
    text: str = Field(min_length=5, max_length=1000)


@router.post("/complaints/clarify")
def clarify(body: ClarifyIn, request: Request, db: Session = Depends(get_db)):
    limit(f"clarify:{client_ip(request)}", 20, 600)

    def check_requested(comp: Complaint):
        has_followup = db.query(FollowUpAction.id).filter(
            FollowUpAction.complaint_id == comp.id,
            FollowUpAction.status == "approved",
            FollowUpAction.audience == "citizen",
            FollowUpAction.trigger_type.in_(("missing_citizen_info", "unanswered_clarification")),
        ).first() is not None
        trace = comp.ai_trace if isinstance(comp.ai_trace, list) else []
        u_step = next((s for s in trace if isinstance(s, dict) and s.get("agent") == "understanding"), None)
        has_trace = bool(isinstance(u_step, dict) and isinstance(u_step.get("out"), dict) and u_step["out"].get("clarification_required"))
        if not (has_followup or has_trace):
            raise HTTPException(409, "clarification_not_requested")

    c = _owned(db, body, purpose="track", check=check_requested, commit_token=False)
    try:
        rep = Report(complaint_id=c.id, kind="clarification", result="citizen_reply", text=body.text.strip())
        db.add(rep)
        audit(db, "citizen", "citizen_clarification", ref(c), length=len(body.text.strip()))
        injection_guard.audit_if_suspected(db, "citizen", ref(c), body.text, source="citizen_clarification")
        notify(db, "n_needs_review", c, role="admin")
        if c.officer_id:
            notify(db, "n_assigned", c, user_id=c.officer_id)
        db.commit()
        return {"ok": True, "at": rep.at}
    except OperationalError:
        db.rollback()
        raise HTTPException(404, "not_found")


@router.post("/complaints/feedback")
def feedback(body: FeedbackIn, request: Request, db: Session = Depends(get_db)):
    limit(f"feedback:{client_ip(request)}", 30, 600)

    def check_ready(comp: Complaint):
        if comp.status != "Resolved":
            raise HTTPException(409, "invalid_status")
        if db.query(Feedback).filter_by(complaint_id=comp.id).first():
            raise HTTPException(409, "already_done")

    c = _owned(db, body, purpose="feedback", check=check_ready, commit_token=False)
    try:
        fb = Feedback(complaint_id=c.id, rating=body.rating, comment=body.comment)
        db.add(fb)
        audit(db, "citizen", "feedback", ref(c), rating=body.rating)
        truth_service.record_snapshot(db, c, trigger="feedback", actor="citizen", feedback_override=fb, use_savepoint=False)
        db.commit()
    except OperationalError:
        db.rollback()
        raise HTTPException(404, "not_found")
    return {"ok": True}


@router.post("/complaints/reopen")
def reopen(body: Reopen, request: Request, db: Session = Depends(get_db)):
    limit(f"reopen:{client_ip(request)}", 20, 600)

    def check_ready(comp: Complaint):
        if comp.status != "Resolved":
            raise HTTPException(409, "invalid_status")

    c = _owned(db, body, purpose="reopen", check=check_ready, commit_token=False)
    try:
        # Capture pre-reopen assessment snapshot BEFORE deleting Feedback or clearing resolved_at/quality.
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
        db.commit()
    except OperationalError:
        db.rollback()
        raise HTTPException(404, "not_found")
    return {"ok": True}


_PUBLIC_PHOTO_KINDS = frozenset({"citizen", "before", "after"})


def public_view(db: Session, c: Complaint) -> dict:
    photos = []
    if c.public_photos and c.status == "Resolved":
        for kind in ("citizen", "before", "after"):
            e = db.query(Evidence).filter_by(complaint_id=c.id, kind=kind).order_by(Evidence.id.desc()).first()
            if e:
                photos.append({"id": e.id, "kind": kind})
    return {"ref": ref(c), "category": c.category, "subcategory": c.subcategory, "area": c.area,
            "status": c.status, "created_at": c.created_at, "resolved_at": c.resolved_at,
            "note": c.public_note, "photos": photos}


def _public_complaints_query(db: Session):
    """Visible complaints eligible for public display (never unreviewed sensitive, disputed, or false)."""
    return db.query(Complaint).filter(
        Complaint.visible.is_(True),
        Complaint.status != "Disputed",
        or_(
            Complaint.verification_result.is_(None),
            Complaint.verification_result != "false_report",
        ),
        or_(
            Complaint.sensitive.is_(False),
            Complaint.sensitive.is_(None),
            Complaint.human_reviewed.is_(True),
        ),
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/public/complaints")
def public_list(q: str = "", category: str = "", area: str = "", status: str = "", date_from: date | None = None,
                date_to: date | None = None, order: str = "latest",
                limit: int = Query(200, ge=1, le=200), offset: int = Query(0, ge=0),
                db: Session = Depends(get_db)):
    query = _public_complaints_query(db)
    if category:
        query = query.filter(Complaint.category == category)
    if status == "pending":
        query = query.filter(Complaint.status.notin_(["Resolved", "In Progress"]))
    elif status:
        query = query.filter(Complaint.status == status)
    if area:
        query = query.filter(Complaint.area.ilike(f"%{_escape_like(area)}%", escape="\\"))
    if date_from:
        query = query.filter(Complaint.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        if date_to < date.max:
            query = query.filter(Complaint.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
        else:
            query = query.filter(Complaint.created_at <= datetime.max)
    if order == "oldest":
        query = query.order_by(Complaint.created_at.asc(), Complaint.id.asc())
    else:
        query = query.order_by(Complaint.created_at.desc(), Complaint.id.desc())

    q_up = q.strip().upper()
    if not q_up:
        rows = query.offset(offset).limit(limit).all()
        return [public_view(db, c) for c in rows]

    exact_ref = re.fullmatch(r"GRV-(\d+)", q_up)
    if exact_ref:
        target_id = int(exact_ref.group(1)) - 1000
        if target_id < 1:
            return []
        rows = query.filter(Complaint.id == target_id).offset(offset).limit(limit).all()
        return [public_view(db, c) for c in rows]

    out = []
    skipped = 0
    chunk_offset = 0
    chunk_size = 200
    while len(out) < limit:
        batch = query.offset(chunk_offset).limit(chunk_size).all()
        if not batch:
            break
        chunk_offset += len(batch)
        for c in batch:
            if q_up in ref(c):
                if skipped < offset:
                    skipped += 1
                    continue
                out.append(public_view(db, c))
                if len(out) >= limit:
                    break
        if len(batch) < chunk_size:
            break
    return out


@router.get("/public/stats")
def stats(db: Session = Depends(get_db)):
    rows = _public_complaints_query(db).all()
    resolved = sum(c.status == "Resolved" for c in rows)
    return {"total": len(rows), "resolved": resolved, "in_progress": sum(c.status == "In Progress" for c in rows),
            "pending": len(rows) - resolved - sum(c.status == "In Progress" for c in rows)}


@router.get("/public/hotspots")
def public_hotspots(
    days: int = Query(90, ge=0, le=3650),
    category: str = Query("", max_length=100),
    db: Session = Depends(get_db),
):
    """Aggregated ward/area × category hotspot counts (zero precise GPS or PII)."""
    return root_cause.aggregated_hotspots(
        db, public_only=True, days=days or None, category=category or None
    )


@router.get("/public/photos/{evidence_id}")
def public_photo(evidence_id: int, db: Session = Depends(get_db)):
    e = db.get(Evidence, evidence_id)
    c = db.get(Complaint, e.complaint_id) if e else None
    if (
        not c
        or not (c.visible is True and c.public_photos is True and c.status == "Resolved")
        or c.verification_result == "false_report"
        or (c.sensitive and c.human_reviewed is not True)
        or e.kind not in _PUBLIC_PHOTO_KINDS
    ):
        raise HTTPException(404, "not_found")
    file_path = evidence.resolve_evidence_file(e.path, ".public.jpg")
    return FileResponse(
        file_path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'inline; filename="evidence.jpg"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/ai/citizen")
def citizen_ai(body: Ask, request: Request, db: Session = Depends(get_db)):
    limit(f"ai:{client_ip(request)}", 30, 600)
    own = _owned(db, Track(complaint_id=body.complaint_id, tracking_code=body.tracking_code)) if body.tracking_code else None
    return {"answer": assistant.answer(db, None, body.question, body.language, own)}
