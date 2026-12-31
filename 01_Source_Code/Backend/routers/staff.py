"""Login, shared staff views, resolving officer and verification officer."""
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from database import get_db
from models import Complaint, Evidence, EvidenceClaim, EvidenceDisposition, Feedback, Notification, Report, StatusHistory, User, now
from schemas import Ask, Forgot, Inspection, Login, Note, Password, Review
from security import audit, check_password, client_ip, current_user, hash_password, limit, role, sign
from services import assistant, civic_memory, coordination, evidence, injection_guard, performance, root_cause, severity_engine, truth_service
from services.workflow import find, move, notify, redacted_sensitive_view, ref, require_human_review, staff_view

router = APIRouter(tags=["Staff"])


def profile(u: User):
    return {"id": u.id, "login_id": u.login_id, "name": u.name, "role": u.role, "department": u.department, "language": u.language}


@router.post("/auth/login")
def login(body: Login, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    limit(f"login_ip:{ip}", 30, 300)
    limit(f"login:{ip}:{body.login_id.upper()}", 8, 300)
    u = db.query(User).filter_by(login_id=body.login_id.upper()).first()
    if not u or not u.active or not check_password(body.password, u.password_hash):
        audit(db, body.login_id[:30], "login_failed")
        db.commit()
        raise HTTPException(401, "bad_credentials")
    audit(db, u.login_id, "login")
    db.commit()
    return {"token": sign({"typ": "staff", "uid": u.id, "v": u.token_version}, 8 * 3600), "user": profile(u)}


@router.post("/auth/forgot")
def forgot(body: Forgot, request: Request, db: Session = Depends(get_db)):
    """No mail service on a zero-budget stack: the Main Admin issues a new password."""
    limit(f"forgot:{client_ip(request)}", 5, 3600)
    u = db.query(User).filter_by(login_id=body.login_id.upper()).first()
    if u and u.role != "admin":
        u.reset_requested = True
        audit(db, u.login_id, "password_reset_requested")
        db.commit()
    return {"ok": True}  # same answer either way, so IDs cannot be probed


@router.post("/auth/logout")
def logout(user: User = Depends(current_user), db: Session = Depends(get_db)):
    uid, login_id, current_v = user.id, user.login_id, user.token_version
    # Release the read snapshot from current_user() before starting the write transaction.
    db.rollback()
    try:
        updated = (
            db.query(User)
            .filter(User.id == uid, User.active.is_(True), User.token_version == current_v)
            .update({"token_version": current_v + 1}, synchronize_session=False)
        )
        if updated != 1:
            db.rollback()
            raise HTTPException(401, "login_required")
        audit(db, login_id, "logout")
        db.commit()
        return {"ok": True}
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


@router.post("/auth/password")
def change_password(body: Password, user: User = Depends(current_user), db: Session = Depends(get_db)):
    uid, login_id, pw_hash, current_v = user.id, user.login_id, user.password_hash, user.token_version
    limit(f"pw:{uid}", 5, 600)
    # Release the read snapshot from current_user() before verifying/writing.
    db.rollback()
    try:
        if not check_password(body.old, pw_hash):
            audit(db, login_id, "password_change_failed")
            db.commit()
            raise HTTPException(400, "bad_credentials")
        new_hash = hash_password(body.new)
        new_v = current_v + 1
        updated = (
            db.query(User)
            .filter(User.id == uid, User.active.is_(True), User.token_version == current_v)
            .update(
                {"password_hash": new_hash, "token_version": new_v},
                synchronize_session=False,
            )
        )
        if updated != 1:
            db.rollback()
            raise HTTPException(401, "login_required")
        audit(db, login_id, "password_changed")
        db.commit()
        return {"token": sign({"typ": "staff", "uid": uid, "v": new_v}, 8 * 3600)}
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


@router.put("/auth/language/{lang}")
def set_language(lang: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if lang in ("en", "hi", "mr"):
        user.language = lang
        db.commit()
    return {"ok": True}


def visible_to(db, user: User, ref_: str) -> Complaint:
    c = find(db, ref_)
    if user.role == "officer" and c.officer_id != user.id:
        raise HTTPException(404, "not_found")
    if user.role in ("supervisor", "senior_officer") and c.sensitive and c.human_reviewed is not True:
        raise HTTPException(404, "not_found")
    if user.role == "verifier" and not truth_service.is_verifier_eligible_complaint(db, c):
        raise HTTPException(404, "not_found")
    return c


@router.get("/staff/complaints")
def queue(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from services import consolidated

    rows = assistant.scope(db, user).order_by(Complaint.id.desc()).all()
    wi_map = consolidated.get_linked_work_item_map(db, [c.id for c in rows])
    out = []
    for c in rows:
        item = (
            redacted_sensitive_view(c)
            if (user.role == "verifier" and c.sensitive and c.human_reviewed is not True)
            else staff_view(c)
        )
        link = wi_map.get(c.id)
        if link and not (c.sensitive and c.human_reviewed is not True):
            item["consolidated_work_item_code"] = link["work_item_code"]
            item["consolidated_work_item_status"] = link["work_item_status"]
            item["consolidated_member_status"] = link["member_status"]
        if not (user.role == "verifier" and c.sensitive and c.human_reviewed is not True):
            ai_ver = truth_service.get_latest_ai_verification(db, c.id)
            esc_info = truth_service.get_escalation_info(db, c.id)
            item["ai_verification_status"] = ai_ver["verdict"] if ai_ver else None
            item["escalated_to_verifier"] = bool(esc_info and esc_info["pending"])
            item["human_verifier_required"] = bool(c.sensitive) or bool(esc_info and esc_info["pending"])
        out.append(item)
    return out


@router.get("/staff/complaints/{complaint_ref}")
def detail(complaint_ref: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = visible_to(db, user, complaint_ref)
    if user.role in ("officer", "supervisor", "senior_officer") and c.sensitive and c.human_reviewed is not True:
        raise HTTPException(404, "not_found")
    if user.role == "verifier" and c.sensitive and c.human_reviewed is not True:
        return {
            **redacted_sensitive_view(c),
            "history": [],
            "reports": [],
            "evidence": [],
            "feedback": None,
        }
    names = {u.id: u.login_id for u in db.query(User)}
    q = lambda m: db.query(m).filter_by(complaint_id=c.id).order_by(m.id)
    fb = q(Feedback).first()
    ev_rows = list(q(Evidence))
    all_hashed = evidence.load_candidate_hashes(db, complaint_id=c.id) if any(e.dhash for e in ev_rows) else []
    ev_payload = []
    for e in ev_rows:
        near = []
        if e.dhash and all_hashed and (e.exif_meta or {}).get("dhash_informative", True):
            for m in evidence.find_near_duplicates(e.dhash, all_hashed, exclude_sha=e.sha256):
                if m["evidence_id"] == e.id:
                    continue
                target_c = db.get(Complaint, m["complaint_id"]) if m["complaint_id"] else None
                if user.role == "officer" and (target_c is None or target_c.officer_id != user.id):
                    near.append({"kind": m["kind"], "distance": m["distance"], "threshold": m["threshold"], "same_complaint": m["complaint_id"] == c.id})
                elif target_c and target_c.sensitive and target_c.human_reviewed is not True and user.role != "admin":
                    near.append({"kind": m["kind"], "distance": m["distance"], "threshold": m["threshold"], "same_complaint": m["complaint_id"] == c.id})
                else:
                    near.append({
                        "evidence_id": m["evidence_id"],
                        "ref": ref(target_c) if target_c else None,
                        "kind": m["kind"],
                        "distance": m["distance"],
                        "threshold": m["threshold"],
                        "same_complaint": m["complaint_id"] == c.id,
                    })
        advisory = list(dict.fromkeys([*(e.flags or []), *((e.exif_meta or {}).get("advisory_flags") or [])]))
        disps = [
            {
                "id": d.id,
                "disposition": d.disposition,
                "reason": d.reason,
                "flags_snapshot": list(d.flags_snapshot or []),
                "actor": d.actor,
                "actor_role": d.actor_role,
                "at": d.at,
            }
            for d in db.query(EvidenceDisposition).filter_by(evidence_id=e.id).order_by(EvidenceDisposition.id.desc()).all()
        ]
        ev_payload.append({
            "id": e.id, "kind": e.kind, "by": names.get(e.user_id, "citizen"), "latitude": e.latitude,
            "longitude": e.longitude, "location": e.location_text, "captured_at": e.captured_at,
            "captured_at_trusted": False, "received_at": e.received_at, "sha256": e.sha256,
            "dhash": e.dhash, "exif_meta": e.exif_meta, "advisory_flags": advisory,
            "near_duplicate_matches": near, "dispositions": disps, "flags": e.flags,
        })
    ai_ver = truth_service.get_latest_ai_verification(db, c.id)
    esc_info = truth_service.get_escalation_info(db, c.id)
    latest_before = next((e for e in reversed(ev_rows) if e.kind == "before"), None)
    latest_after = next((e for e in reversed(ev_rows) if e.kind == "after"), None)
    ev_comparison = evidence.compare_before_after(latest_before, latest_after) if (latest_before or latest_after) else None
    return {**staff_view(c),
            "ai_verification_status": ai_ver["verdict"] if ai_ver else None,
            "ai_verification": ai_ver,
            "evidence_comparison": ev_comparison,
            "escalated_to_verifier": bool(esc_info and esc_info["pending"]),
            "escalation": esc_info,
            "human_verifier_required": bool(c.sensitive) or bool(esc_info and esc_info["pending"]),
            "history": [{"previous": h.previous, "new": h.new, "actor": h.actor, "reason": h.reason, "at": h.at} for h in q(StatusHistory)],
            "reports": [{"kind": r.kind, "result": r.result, "text": r.text, "by": names.get(r.user_id, "ai_verifier" if r.kind == "ai_verification" else "citizen"), "at": r.at} for r in q(Report)],
            "evidence": ev_payload,
            "feedback": {"rating": fb.rating, "comment": fb.comment} if fb else None}


@router.get("/staff/photos/{evidence_id}")
def photo(evidence_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    e = db.get(Evidence, evidence_id)
    if not e:
        raise HTTPException(404, "not_found")
    c = visible_to(db, user, f"GRV-{1000 + e.complaint_id}")
    if user.role != "admin" and c.sensitive and c.human_reviewed is not True:
        raise HTTPException(404, "not_found")
    file_path = evidence.resolve_evidence_file(e.path, ".jpg")
    return FileResponse(
        file_path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": 'inline; filename="evidence.jpg"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/staff/notifications")
def notifications(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(Notification).filter_by(user_id=user.id).order_by(Notification.id.desc()).limit(30)
    return [{"key": n.key, "ref": n.ref, "read": n.read, "at": n.at} for n in rows]


@router.post("/staff/notifications/read")
def read_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(Notification).filter_by(user_id=user.id).update({"read": True})
    db.commit()
    return {"ok": True}


@router.post("/ai/staff")
def staff_ai(body: Ask, user: User = Depends(current_user), db: Session = Depends(get_db)):
    limit(f"ai:{user.id}", 60, 600)
    q = f"{body.question} {body.complaint_id}".strip()
    return {"answer": assistant.answer(db, user, q, body.language)}


@router.get("/staff/leaderboard")
def leaderboard(period: str = "month", user: User = Depends(role("officer", "supervisor", "senior_officer", "admin")), db: Session = Depends(get_db)):
    if period not in ("month", "quarter", "year"):
        raise HTTPException(422, "invalid_period")
    rows = performance.leaderboard(db, period)
    if user.role == "officer":
        # Officers see only their own individual metrics plus aggregate department stats.
        # Single-officer peer departments are excluded so individual peers cannot be inferred.
        mine = next((r for r in rows if r["officer_id"] == user.id), None)
        by_dept: dict[str, list[dict]] = {}
        for r in rows:
            dept = r.get("department") or "General Administration"
            by_dept.setdefault(dept, []).append(r)
        own_dept = user.department or "General Administration"
        departments = []
        for dept, drows in sorted(by_dept.items()):
            n = len(drows)
            if dept != own_dept and n < 2:
                continue
            departments.append({
                "department": dept,
                "officer_count": n,
                "verified": sum(x["verified"] for x in drows),
                "avg_quality": round(sum(x["quality"] for x in drows) / n, 2) if n else 0,
                "avg_sla": round(sum(x["sla"] for x in drows) / n) if n else 0,
                "avg_hours": round(sum(x["avg_hours"] for x in drows) / n, 1) if n else 0,
                "avg_score": round(sum(x["score"] for x in drows) / n, 1) if n else 0,
            })
        return {"scope": "officer", "mine": mine, "departments": departments}
    return rows


@router.get("/staff/memory/summary")
def memory_summary(
    days: int = 90,
    category: str = "",
    risk_level: str = "",
    user: User = Depends(role("admin", "officer", "supervisor", "senior_officer")),
    db: Session = Depends(get_db),
):
    limit(f"memory:{user.id}", 60, 600)
    if days < 0 or days > 3650:
        raise HTTPException(422, "invalid_period")
    return civic_memory.memory_summary(
        db, user, days=days or None, category=category or None, risk_level=risk_level or None
    )


@router.get("/staff/memory/patterns/{pattern_id}")
def memory_pattern_detail(pattern_id: int, user: User = Depends(role("admin", "officer", "supervisor", "senior_officer")), db: Session = Depends(get_db)):
    limit(f"memory:{user.id}", 60, 600)
    out = civic_memory.pattern_detail(db, user, pattern_id)
    if not out:
        raise HTTPException(404, "not_found")
    return out


@router.get("/staff/memory/root-causes")
def memory_root_causes(
    days: int = 90,
    category: str = "",
    user: User = Depends(role("admin", "officer", "supervisor", "senior_officer")),
    db: Session = Depends(get_db),
):
    limit(f"memory:{user.id}", 60, 600)
    if days < 0 or days > 3650:
        raise HTTPException(422, "invalid_period")
    return root_cause.infer_possible_root_causes(db, user, days=days or None, category=category or None)


@router.get("/staff/memory/hotspots")
def memory_hotspots(
    days: int = 90,
    category: str = "",
    user: User = Depends(role("admin", "officer", "supervisor", "senior_officer")),
    db: Session = Depends(get_db),
):
    limit(f"memory:{user.id}", 60, 600)
    if days < 0 or days > 3650:
        raise HTTPException(422, "invalid_period")
    return root_cause.aggregated_hotspots(
        db,
        public_only=False,
        days=days or None,
        category=category or None,
        officer_id=user.id if user.role == "officer" else None,
    )


@router.get("/staff/complaints/{complaint_ref}/memory")
def complaint_memory_view(complaint_ref: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    limit(f"memory:{user.id}", 60, 600)
    c = visible_to(db, user, complaint_ref)
    if user.role in ("officer", "supervisor", "senior_officer") and c.sensitive and c.human_reviewed is not True:
        raise HTTPException(404, "not_found")
    return civic_memory.complaint_memory(db, user, c)


@router.get("/staff/complaints/{complaint_ref}/truth")
def complaint_truth_view(complaint_ref: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    limit(f"truth:{user.id}", 60, 600)
    c = visible_to(db, user, complaint_ref)
    if user.role in ("officer", "supervisor", "senior_officer") and c.sensitive and c.human_reviewed is not True:
        raise HTTPException(404, "not_found")
    live = truth_service.assess_complaint(db, c, viewer=user)
    if c.sensitive and c.human_reviewed is not True:
        return {**live, "snapshots": []}
    return {**live, "snapshots": truth_service.snapshot_history(db, c.id)}


@router.post("/staff/complaints/{complaint_ref}/truth/assess")
def complaint_truth_assess(complaint_ref: str, user: User = Depends(role("admin", "verifier")), db: Session = Depends(get_db)):
    limit(f"truth:{user.id}", 30, 600)
    c = find(db, complaint_ref)
    if user.role == "verifier" and not truth_service.is_verifier_eligible_complaint(db, c):
        raise HTTPException(403, "forbidden")
    require_human_review(c)
    try:
        row = truth_service.record_snapshot(db, c, trigger="manual", actor=user.login_id, use_savepoint=True)
        db.commit()
        return {**row.snapshot, "snapshot_id": row.id, "snapshots": truth_service.snapshot_history(db, c.id)}
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


officer = role("officer")
verifier = role("verifier")


@router.post("/officer/{complaint_ref}/start")
def start(complaint_ref: str, user: User = Depends(officer), db: Session = Depends(get_db)):
    c = visible_to(db, user, complaint_ref)
    require_human_review(c)
    move(db, c, "In Progress", user.login_id, allowed=["Assigned", "Reopened"])
    db.commit()
    return {"ok": True}


@router.post("/officer/{complaint_ref}/progress")
def progress(complaint_ref: str, body: Note, user: User = Depends(officer), db: Session = Depends(get_db)):
    c = visible_to(db, user, complaint_ref)
    require_human_review(c)
    db.add(Report(complaint_id=c.id, user_id=user.id, kind="progress", text=body.text))
    audit(db, user.login_id, "progress", ref(c))
    injection_guard.audit_if_suspected(db, user.login_id, ref(c), body.text, source="officer_progress")
    db.commit()
    return {"ok": True}


@router.post("/officer/{complaint_ref}/evidence")
def upload(complaint_ref: str, kind: str = Form("after", pattern="^(before|after)$"),
           latitude: float = Form(..., ge=-90, le=90, allow_inf_nan=False),
           longitude: float = Form(..., ge=-180, le=180, allow_inf_nan=False),
           accuracy: float = Form(0, ge=0, allow_inf_nan=False),
           captured_at: datetime = Form(...),
           photo: UploadFile = File(...), user: User = Depends(officer), db: Session = Depends(get_db)):
    limit(f"oevid:{user.id}", 30, 600)
    c = visible_to(db, user, complaint_ref)
    require_human_review(c)
    if c.status != "In Progress":
        raise HTTPException(409, "invalid_status")
    cid, uid, login_id, cref, expected_tv = c.id, user.id, user.login_id, ref(c), user.token_version

    def claim_sha(digest: str) -> bool:
        # Release the prior read snapshot so the claim INSERT starts a clean write transaction
        # and avoids SQLite DEFERRED read-to-write upgrade deadlocks across workers.
        db.rollback()
        try:
            fresh_user = db.get(User, uid)
            if not fresh_user or not fresh_user.active or fresh_user.token_version != expected_tv:
                db.rollback()
                raise HTTPException(401, "login_required")
            fresh = db.get(Complaint, cid)
            if not fresh or fresh.officer_id != uid:
                db.rollback()
                raise HTTPException(404, "not_found")
            require_human_review(fresh)
            if fresh.status != "In Progress":
                db.rollback()
                raise HTTPException(409, "invalid_status")
            if db.query(Evidence).filter_by(sha256=digest).first() is not None:
                db.rollback()
                return True
            db.add(EvidenceClaim(sha256=digest))
            db.flush()
            return False
        except IntegrityError:
            db.rollback()
            return True
        except OperationalError:
            db.rollback()
            try:
                if db.query(Evidence).filter_by(sha256=digest).first() is not None:
                    return True
            except OperationalError:
                db.rollback()
                raise HTTPException(503, "database_error")
            raise HTTPException(503, "database_error")

    try:
        e = evidence.save(photo, c, kind, user, latitude, longitude, accuracy, captured_at, check_duplicate=claim_sha)
    except Exception:
        db.rollback()
        raise
    try:
        evidence.apply_near_duplicate_flag(db, e)
        db.add(e)
        audit(db, login_id, "evidence", cref, kind=kind, sha256=e.sha256, flags=e.flags)
        db.flush()
        severity_engine.assess_and_record(db, c, trigger="evidence_added", actor=login_id)
        truth_service.record_snapshot(db, c, trigger="evidence_added", actor=login_id, use_savepoint=False)
        db.commit()
    except IntegrityError:
        db.rollback()
        evidence.cleanup_files(e.path)
        raise HTTPException(409, "duplicate_photo")
    except Exception:
        db.rollback()
        evidence.cleanup_files(e.path)
        raise
    return {"ok": True, "flags": e.flags}


@router.post("/officer/{complaint_ref}/submit")
def submit(complaint_ref: str, body: Note, user: User = Depends(officer), db: Session = Depends(get_db)):
    c = visible_to(db, user, complaint_ref)
    require_human_review(c)
    if c.status != "In Progress":
        raise HTTPException(409, "invalid_status")
    # A fresh "after" photo is needed for every attempt.
    last = db.query(StatusHistory).filter(StatusHistory.complaint_id == c.id, StatusHistory.new.in_(["Assigned", "Reopened", "Resolution Under Verification", "Pending Admin Approval"])).order_by(StatusHistory.id.desc()).first()
    fresh = db.query(Evidence).filter(Evidence.complaint_id == c.id, Evidence.user_id == user.id, Evidence.kind == "after",
                                      Evidence.received_at > (last.at if last else c.created_at)).first()
    if not fresh:
        raise HTTPException(409, "photo_required")
    db.add(Report(complaint_id=c.id, user_id=user.id, kind="progress", text=body.text))
    injection_guard.audit_if_suspected(db, user.login_id, ref(c), body.text, source="officer_resolution")
    move(db, c, "Resolution Submitted", user.login_id, body.text)

    requires_human = bool(c.sensitive) or truth_service.has_pending_escalation(db, c.id)
    if requires_human:
        move(db, c, "Resolution Under Verification", "system")
        notify(db, "n_review_resolution", c, role="verifier")
        truth_service.record_snapshot(db, c, trigger="submit", actor=user.login_id, use_savepoint=False)
        db.commit()
        return {"ok": True, "route": "human_verification"}

    # AI-first verification for non-sensitive, non-escalated complaints (never auto-resolves).
    outcome = truth_service.run_ai_verification(db, c, actor="ai_verifier")
    if outcome["verdict"] == "ai_rejected_rework":
        move(db, c, "In Progress", "ai_verifier", outcome["summary"][:500])
        notify(db, "n_ai_rework_required", c, user_id=c.officer_id)
        notify(db, "n_ai_flagged_rework", c, role="admin")
    else:
        move(db, c, "Pending Admin Approval", "ai_verifier", outcome["summary"][:500])
        notify(
            db,
            "n_ai_verification_flagged" if outcome["verdict"] == "ai_needs_human_review" else "n_admin_approval",
            c,
            role="admin",
        )
    db.commit()
    return {"ok": True, "route": "ai_verification", "ai_verification": outcome}


@router.post("/verifier/{complaint_ref}/photo")
def inspection_photo(complaint_ref: str,
                     latitude: float = Form(..., ge=-90, le=90, allow_inf_nan=False),
                     longitude: float = Form(..., ge=-180, le=180, allow_inf_nan=False),
                     accuracy: float = Form(0, ge=0, allow_inf_nan=False),
                     captured_at: datetime = Form(...), photo: UploadFile = File(...),
                     user: User = Depends(verifier), db: Session = Depends(get_db)):
    limit(f"vphoto:{user.id}", 30, 600)
    c = find(db, complaint_ref)
    if not truth_service.is_verifier_eligible_complaint(db, c):
        raise HTTPException(403, "forbidden")
    if c.officer_id == user.id or truth_service.is_officer_side_user(db, c, user.id):
        raise HTTPException(403, "forbidden")
    require_human_review(c)
    if c.status not in ("Pending Verification", "Resolution Under Verification"):
        raise HTTPException(409, "invalid_status")
    e = evidence.save(photo, c, "inspection", user, latitude, longitude, accuracy, captured_at)
    try:
        evidence.apply_near_duplicate_flag(db, e)
        db.add(e)
        audit(db, user.login_id, "inspection_photo", ref(c), sha256=e.sha256, flags=e.flags)
        db.flush()
        severity_engine.assess_and_record(db, c, trigger="evidence_added", actor=user.login_id)
        truth_service.record_snapshot(db, c, trigger="inspection_photo", actor=user.login_id, use_savepoint=False)
        db.commit()
    except Exception:
        db.rollback()
        evidence.cleanup_files(e.path)
        raise
    return {"ok": True}


@router.post("/verifier/{complaint_ref}/inspect")
def inspect_(complaint_ref: str, body: Inspection, user: User = Depends(verifier), db: Session = Depends(get_db)):
    c = find(db, complaint_ref)
    if not truth_service.is_verifier_eligible_complaint(db, c):
        raise HTTPException(403, "forbidden")
    if c.officer_id == user.id or truth_service.is_officer_side_user(db, c, user.id):
        raise HTTPException(403, "forbidden")
    require_human_review(c)
    if c.status != "Pending Verification":
        raise HTTPException(409, "invalid_status")
    db.add(Report(complaint_id=c.id, user_id=user.id, kind="inspection", result=body.result, text=body.text))
    injection_guard.audit_if_suspected(db, user.login_id, ref(c), body.text, source="verifier_inspection")
    c.verification_result = body.result
    if body.result == "genuine":
        move(db, c, "Verified", user.login_id, body.text)
        notify(db, "n_assign", c, role="admin")
    elif body.result in ("false_report", "disputed"):
        move(db, c, "Disputed", user.login_id, body.text)
        notify(db, "n_disputed", c, role="admin")
    else:  # one failed visit never marks a complaint as fake
        audit(db, user.login_id, "further_investigation", ref(c))
        notify(db, "n_not_found", c, role="admin")
    db.commit()
    return {"ok": True}


@router.post("/verifier/{complaint_ref}/review")
def review(complaint_ref: str, body: Review, user: User = Depends(verifier), db: Session = Depends(get_db)):
    c = find(db, complaint_ref)
    if not truth_service.is_verifier_eligible_complaint(db, c):
        raise HTTPException(403, "forbidden")
    if c.officer_id == user.id or truth_service.is_officer_side_user(db, c, user.id):
        raise HTTPException(403, "forbidden")
    require_human_review(c)
    if c.status != "Resolution Under Verification":
        raise HTTPException(409, "invalid_status")
    db.add(Report(complaint_id=c.id, user_id=user.id, kind="review", result="approved" if body.approve else "rejected", text=body.text))
    injection_guard.audit_if_suspected(db, user.login_id, ref(c), body.text, source="verifier_review")
    if body.approve:
        coordination.require_tasks_complete(db, c.id)
        # Strict Option A gate: independent verifier approval moves to Pending Admin Approval;
        # only Main Admin can give final approval and transition the complaint to Resolved.
        c.quality = body.quality
        move(db, c, "Pending Admin Approval", user.login_id, body.text)
        audit(db, user.login_id, "verifier_approved_pending_admin", ref(c), quality=body.quality)
        notify(db, "n_admin_approval", c, role="admin")
    else:
        c.quality = None
        move(db, c, "In Progress", user.login_id, body.text)
        if c.officer_id is not None:
            notify(db, "n_rejected", c, user_id=c.officer_id)
        notify(db, "n_verifier_rejected", c, role="admin")
    civic_memory.refresh_pattern_for_complaint(db, c)
    truth_service.record_snapshot(db, c, trigger="review", actor=user.login_id, use_savepoint=False)
    db.commit()
    return {"ok": True}


class EvidenceDispositionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    disposition: str = Field(pattern="^(cleared_as_benign|escalated_suspicious|needs_reinspection)$")
    reason: str = Field(min_length=5, max_length=1000)


@router.post("/staff/evidence/{evidence_id}/disposition")
def record_evidence_disposition(
    evidence_id: int,
    body: EvidenceDispositionIn,
    user: User = Depends(role("admin", "verifier")),
    db: Session = Depends(get_db),
):
    """Append-only human review disposition for flagged evidence (never alters original flags)."""
    e = db.get(Evidence, evidence_id)
    if not e:
        raise HTTPException(404, "not_found")
    c = db.get(Complaint, e.complaint_id)
    if not c:
        raise HTTPException(404, "not_found")
    require_human_review(c)
    # Separation of duties: reviewers cannot clear evidence they uploaded or officer-side complaints.
    if e.user_id == user.id:
        raise HTTPException(403, "forbidden")
    if user.role == "verifier":
        if not truth_service.is_verifier_eligible_complaint(db, c):
            raise HTTPException(403, "forbidden")
        if truth_service.is_officer_side_user(db, c, user.id):
            raise HTTPException(403, "forbidden")

    snap = list(dict.fromkeys([*(e.flags or []), *((e.exif_meta or {}).get("advisory_flags") or [])]))
    row = EvidenceDisposition(
        evidence_id=e.id,
        complaint_id=c.id,
        disposition=body.disposition,
        reason=body.reason,
        flags_snapshot=snap,
        actor=user.login_id,
        actor_role=user.role,
        at=now(),
    )
    db.add(row)
    db.flush()
    audit(
        db,
        user.login_id,
        "evidence_disposition_recorded",
        ref(c),
        evidence_id=e.id,
        disposition=body.disposition,
        flags_snapshot=snap,
        actor_role=user.role,
    )
    injection_guard.audit_if_suspected(db, user.login_id, ref(c), body.reason, source="evidence_disposition_reason")
    truth_service.record_snapshot(db, c, trigger="evidence_disposition_recorded", actor=user.login_id, use_savepoint=False)
    db.commit()
    db.refresh(row)
    return {
        "ok": True,
        "id": row.id,
        "evidence_id": row.evidence_id,
        "disposition": row.disposition,
        "reason": row.reason,
        "flags_snapshot": list(row.flags_snapshot or []),
        "actor": row.actor,
        "actor_role": row.actor_role,
        "at": row.at,
    }
