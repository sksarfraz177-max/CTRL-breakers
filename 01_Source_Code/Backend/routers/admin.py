"""Main Admin only. Every route depends on the admin role."""
import math
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from catalog import CATEGORIES
from database import get_db
from models import Audit, CivicPattern, Complaint, Report, Reward, Setting, User, now
from pydantic import BaseModel, ConfigDict, Field
from schemas import Approve, Assign, Decision, NewUser, SettingsIn, SlaPolicyIn, UserPatch, Visibility
from security import audit, hash_password, limit, role
from services import civic_memory, coordination, performance, policy_service, root_cause, truth_service
from services.workflow import find, get_sla_overrides, move, notify, ref, require_human_review, staff_view

router = APIRouter(prefix="/admin", tags=["Main Admin"])
admin = role("admin")


@router.get("/users")
def users(a: User = Depends(admin), db: Session = Depends(get_db)):
    return [{"id": u.id, "login_id": u.login_id, "name": u.name, "role": u.role, "department": u.department,
             "active": u.active, "reset_requested": u.reset_requested} for u in db.query(User)]


@router.post("/users")
def add_user(body: NewUser, a: User = Depends(admin), db: Session = Depends(get_db)):
    login_id = body.login_id.upper()
    if db.query(User).filter_by(login_id=login_id).first():
        raise HTTPException(409, "id_taken")
    db.add(User(login_id=login_id, name=body.name, role=body.role, department=body.department,
                password_hash=hash_password(body.password)))
    audit(db, a.login_id, "user_created", login_id, role=body.role)
    db.commit()
    return {"ok": True}


@router.patch("/users/{user_id}")
def patch_user(user_id: int, body: UserPatch, a: User = Depends(admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u or u.role == "admin":
        raise HTTPException(404, "not_found")
    if body.active is not None:
        u.active = body.active
    if body.password:
        u.password_hash = hash_password(body.password)
        u.reset_requested = False
    u.token_version += 1
    audit(db, a.login_id, "user_updated", u.login_id, active=body.active, password_reset=bool(body.password))
    db.commit()
    return {"ok": True}


@router.post("/complaints/{complaint_ref}/assign")
def assign(complaint_ref: str, body: Assign, a: User = Depends(admin), db: Session = Depends(get_db)):
    c = find(db, complaint_ref)
    o = db.get(User, body.officer_id)
    if not o or o.role != "officer" or not o.active:
        raise HTTPException(400, "invalid_officer")
    require_human_review(c)
    move(db, c, "Assigned", a.login_id, o.login_id, allowed=["Verified", "Reopened", "Assigned", "In Progress"])
    c.officer_id = o.id
    notify(db, "n_assigned", c, user_id=o.id)
    db.commit()
    return {"ok": True}


@router.post("/complaints/{complaint_ref}/decide")
def decide(complaint_ref: str, body: Decision, a: User = Depends(admin), db: Session = Depends(get_db)):
    c = find(db, complaint_ref)
    if body.action == "review_ok":
        was_reviewed = c.human_reviewed is True
        c.human_reviewed = True
        audit(db, a.login_id, "human_review", ref(c), note=body.text)
        if not was_reviewed:
            db.flush()
            civic_memory.refresh_pattern_for_complaint(db, c)
    else:
        require_human_review(c)
        if body.action == "accept":
            move(db, c, "Verified", a.login_id, body.text, allowed=["Disputed", "Pending Verification"])
            c.verification_result = "genuine"
        elif body.action == "final_approve":
            if c.status != "Pending Admin Approval":
                raise HTTPException(409, "invalid_status")
            # Mandatory human verification gate: sensitive or actively escalated complaints
            # cannot bypass independent Verification Officer approval.
            if (c.sensitive and not truth_service.has_current_cycle_human_verifier_approval(db, c)) or truth_service.has_pending_escalation(db, c.id):
                raise HTTPException(409, "human_verification_required")
            coordination.require_tasks_complete(db, c.id)
            c.resolved_at = now()
            move(db, c, "Resolved", a.login_id, body.text, allowed=["Pending Admin Approval"])
            audit(db, a.login_id, "admin_final_approved", ref(c), note=body.text)
            if c.officer_id is not None:
                notify(db, "n_approved", c, user_id=c.officer_id)
            officer_user = db.get(User, c.officer_id) if c.officer_id is not None else None
            db.flush()
            if officer_user is not None:
                cfg = performance.settings(db)
                if performance.score(db, officer_user, *performance.period_range("month"), cfg)["lifetime_verified"] in cfg["milestones"]:
                    notify(db, "n_milestone", c, user_id=officer_user.id)
            civic_memory.refresh_pattern_for_complaint(db, c)
        elif body.action == "escalate_verification":
            if truth_service.has_pending_escalation(db, c.id):
                raise HTTPException(409, "already_escalated")
            allowed_esc = ["Pending Admin Approval", "Resolution Under Verification", "In Progress", "Verified", "Pending Verification"]
            if c.status not in allowed_esc:
                raise HTTPException(409, "invalid_status")
            target_st = "Pending Verification" if c.status in ("Verified", "Pending Verification") else "Resolution Under Verification"
            c.resolved_at = None
            c.quality = None
            move(db, c, target_st, a.login_id, body.text, allowed=allowed_esc)
            db.add(Report(
                complaint_id=c.id,
                user_id=a.id,
                kind="escalation",
                result="escalated_to_verifier",
                text=body.text,
            ))
            audit(db, a.login_id, "admin_escalated_human_verification", ref(c), target_status=target_st)
            notify(db, "n_escalated_verification", c, role="verifier")
        elif body.action == "return_rework":
            move(
                db,
                c,
                "In Progress",
                a.login_id,
                body.text,
                allowed=["Pending Admin Approval", "Resolution Under Verification"],
            )
            c.resolved_at = None
            c.quality = None
            audit(db, a.login_id, "admin_returned_rework", ref(c), note=body.text)
            if c.officer_id is not None:
                notify(db, "n_rejected", c, user_id=c.officer_id)
        elif body.action == "reinspect":
            move(
                db,
                c,
                "Pending Verification",
                a.login_id,
                body.text,
                allowed=["Disputed", "Pending Verification", "Resolution Under Verification", "Pending Admin Approval"],
            )
            c.resolved_at = None
            c.quality = None
            audit(db, a.login_id, "admin_requested_reinspect", ref(c), note=body.text)
            notify(db, "n_new_verification", c, role="verifier")
        else:
            if c.status != "Disputed":
                raise HTTPException(409, "invalid_status")
            c.verification_result = "false_report"
            audit(db, a.login_id, "false_report_upheld", ref(c), note=body.text)
    db.add(Report(complaint_id=c.id, user_id=a.id, kind="decision", result=body.action, text=body.text))
    truth_service.record_snapshot(db, c, trigger="admin_decision", actor=a.login_id, use_savepoint=False)
    db.commit()
    return {"ok": True}


@router.post("/visibility")
def visibility(body: Visibility, a: User = Depends(admin), db: Session = Depends(get_db)):
    unique_ids = list(dict.fromkeys(body.ids))
    targets = []
    for cid in unique_ids:
        c = db.get(Complaint, cid)
        if not c:
            raise HTTPException(404, "not_found")
        if body.visible:
            require_human_review(c)
            if c.status == "Disputed" or c.verification_result == "false_report":
                raise HTTPException(409, "invalid_status")
        targets.append(c)
    try:
        for c in targets:
            c.visible = body.visible
            if body.visible:
                c.public_photos = bool(body.public_photos and c.status == "Resolved")
                if body.public_note is not None:
                    c.public_note = body.public_note.strip()
            else:
                c.public_photos = False
                c.public_note = None
            audit(db, a.login_id, "visibility", ref(c), visible=body.visible, photos=bool(c.public_photos))
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(500, "database_error")
    return {"ok": True}


@router.get("/analytics")
def analytics(a: User = Depends(admin), db: Session = Depends(get_db)):
    rows = db.query(Complaint).all()
    views = [staff_view(c) for c in rows]
    depts: dict = {}
    for c, v in zip(rows, views):
        d = depts.setdefault(c.department or "—", {"department": c.department or "—", "total": 0, "resolved": 0, "breached": 0})
        d["total"] += 1
        d["resolved"] += c.status == "Resolved"
        d["breached"] += v["breach_risk"] == "breached"
    cutoff = now() - timedelta(days=90)
    patterns = (
        db.query(CivicPattern)
        .filter(
            or_(
                CivicPattern.complaint_count >= 2,
                CivicPattern.recurred_after_resolution_count > 0,
            ),
            or_(
                CivicPattern.last_seen_at.is_(None),
                CivicPattern.last_seen_at >= cutoff,
            ),
        )
        .order_by(CivicPattern.complaint_count.desc(), CivicPattern.id.asc())
        .all()
    )
    recurrence = [
        {"area": p.area_label or p.location_key, "category": p.category, "count": p.complaint_count}
        for p in patterns
    ]
    alerts = []
    for c, v in zip(rows, views):
        if c.duplicate_of:
            alerts.append({"ref": v["ref"], "type": "duplicate"})
        if c.recurrence_of:
            alerts.append({"ref": v["ref"], "type": "recurrence"})
        if c.sensitive and not c.human_reviewed:
            alerts.append({"ref": v["ref"], "type": "sensitive"})
        if c.verification_result in ("false_report", "not_found"):
            alerts.append({"ref": v["ref"], "type": c.verification_result})
    by_phone: dict = {}
    for c in rows:
        if c.phone and (now() - c.created_at).days < 1:
            by_phone.setdefault(c.phone, []).append(ref(c))
    alerts += [{"ref": ", ".join(r), "type": "burst"} for r in by_phone.values() if len(r) >= 5]
    return {"departments": list(depts.values()), "alerts": alerts,
            "recurrence": recurrence,
            "at_risk": [v["ref"] for v in views if v["status"] != "Resolved" and v["breach_risk"] != "low"]}


@router.get("/audit")
def audit_log(a: User = Depends(admin), db: Session = Depends(get_db)):
    return [{"actor": r.actor, "action": r.action, "target": r.target, "detail": r.detail, "at": r.at}
            for r in db.query(Audit).order_by(Audit.id.desc()).limit(300)]


@router.get("/categories")
def categories(a: User = Depends(admin), db: Session = Depends(get_db)):
    overrides = get_sla_overrides(db)
    return [
        {
            "key": key,
            "department": info["dept"],
            "subcategories": list(info["subs"]),
            "default_sla": int(info["sla"]),
            "override_sla": overrides.get(key),
            "effective_sla": overrides.get(key, int(info["sla"])),
        }
        for key, info in CATEGORIES.items()
    ]


@router.put("/categories/sla")
def put_category_sla(body: SlaPolicyIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    if policy_service.get_active_policy(db) is not None:
        raise HTTPException(409, "policy_managed_sla")
    cleaned = get_sla_overrides(db)
    for key, hours in body.overrides.items():
        if key not in CATEGORIES:
            raise HTTPException(422, "invalid_category")
        if hours is None:
            cleaned.pop(key, None)
        elif isinstance(hours, bool) or not isinstance(hours, int) or hours < 1 or hours > 2160:
            raise HTTPException(422, "invalid_sla")
        else:
            cleaned[key] = hours
    db.merge(Setting(key="category_sla", value=cleaned))
    audit(db, a.login_id, "sla_policy_updated", "category_sla", overrides=cleaned)
    db.commit()
    return {"ok": True, "overrides": cleaned}


@router.get("/settings")
def get_settings(a: User = Depends(admin), db: Session = Depends(get_db)):
    return performance.settings(db)


@router.put("/settings")
def put_settings(body: SettingsIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    if (
        not body.milestones
        or any(m <= 0 for m in body.milestones)
        or any(r < 0 for r in body.milestone_rewards)
        or body.milestones != sorted(set(body.milestones))
        or len(body.milestones) != len(body.milestone_rewards)
        or set(body.weights) != set(performance.DEFAULTS["weights"])
        or any(not math.isfinite(v) or v < 0 for v in body.weights.values())
    ):
        raise HTTPException(422, "invalid_settings")
    for k, v in body.model_dump().items():
        db.merge(Setting(key=k, value=v))
    audit(db, a.login_id, "settings", "rewards", **body.model_dump())
    db.commit()
    return {"ok": True}


@router.get("/rewards")
def rewards(a: User = Depends(admin), db: Session = Depends(get_db)):
    names = {u.id: u.name for u in db.query(User)}
    return [{"month": r.month, "name": names.get(r.officer_id), "amount": r.amount, "snapshot": r.snapshot}
            for r in db.query(Reward).order_by(Reward.month.desc())]


@router.post("/rewards/approve")
def approve(body: Approve, a: User = Depends(admin), db: Session = Depends(get_db)):
    from datetime import datetime
    if db.query(Reward).filter_by(month=body.month).first():
        raise HTTPException(409, "already_done")
    try:
        start = datetime.strptime(body.month, "%Y-%m")
    except ValueError:
        raise HTTPException(422, "invalid_period")
    cfg = performance.settings(db)
    o = db.get(User, body.officer_id)
    if not o or o.role != "officer" or not o.active:
        raise HTTPException(400, "invalid_officer")
    snap = performance.score(db, o, *performance.period_range("month", start), cfg)
    if not snap["eligible"]:
        raise HTTPException(409, "not_eligible")
    try:
        db.add(Reward(month=body.month, officer_id=o.id, amount=cfg["monthly_amount"], snapshot=snap))
        audit(db, a.login_id, "reward_approved", o.login_id, month=body.month, amount=cfg["monthly_amount"])
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "already_done")
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")
    return {"ok": True}


@router.post("/memory/rebuild")
def rebuild_memory(a: User = Depends(admin), db: Session = Depends(get_db)):
    limit(f"memory_rebuild:{a.id}", 10, 600)
    try:
        count = civic_memory.refresh_patterns(db)
        audit(db, a.login_id, "memory_rebuilt", "civic_patterns", count=count)
        db.commit()
        return {"ok": True, "patterns": count}
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


@router.get("/truth/summary")
def truth_summary(a: User = Depends(admin), db: Session = Depends(get_db)):
    limit(f"truth:{a.id}", 60, 600)
    return truth_service.admin_summary(db)


class PreventiveDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    pattern_key: str = Field(min_length=3, max_length=240)
    locality_label: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=100)
    subcategory: str = Field(min_length=1, max_length=100)
    possible_cause_key: str = Field(min_length=1, max_length=100)
    preventive_action_key: str = Field(min_length=1, max_length=100)
    decision: str = Field(pattern="^(approved|dismissed)$")
    note: str = Field(min_length=5, max_length=1000)
    evidence_refs: list[str] = Field(default_factory=list, max_length=15)
    report_count: int = Field(0, ge=0)


@router.post("/memory/root-causes/decision")
def decide_preventive_action(
    body: PreventiveDecisionIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    row = root_cause.record_preventive_decision(
        db,
        pattern_key=body.pattern_key,
        locality_label=body.locality_label,
        category=body.category,
        subcategory=body.subcategory,
        possible_cause_key=body.possible_cause_key,
        preventive_action_key=body.preventive_action_key,
        decision=body.decision,
        note=body.note,
        evidence_refs=body.evidence_refs,
        report_count=body.report_count,
        admin_login=a.login_id,
    )
    return {
        "ok": True,
        "id": row.id,
        "pattern_key": row.pattern_key,
        "decision": row.decision,
        "decided_by": row.decided_by,
        "decided_at": row.decided_at,
        "auto_executed": False,
    }


@router.get("/memory/preventive-actions")
def get_preventive_actions(a: User = Depends(admin), db: Session = Depends(get_db)):
    return root_cause.list_preventive_actions(db)
