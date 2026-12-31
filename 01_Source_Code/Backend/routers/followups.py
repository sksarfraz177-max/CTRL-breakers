"""Phase 3C: Proactive AI Follow-up Agent API endpoints.

Strict RBAC & truthfulness guarantees:
- Admin: observe recommendations, draft, edit/review, approve, dismiss, view full history.
- Officer: view/respond strictly to assigned officer/department follow-ups (no sensitive leakage).
- Confirm-delivery endpoint fails closed with HTTP 409 when no external delivery integration exists.
"""
import os

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database import get_db
from models import Complaint, DepartmentTask, FollowUpAction, User
from pydantic import BaseModel, ConfigDict, Field
from schemas import FollowUpDismissIn, FollowUpDraftIn, FollowUpOfficerResponseIn, FollowUpUpdateIn
from security import audit, role
from services import agents, followup_agent, injection_guard, policy_service
from services.workflow import find

router = APIRouter(tags=["Follow-up Agent"])
admin = role("admin")
officer = role("officer")


@router.get("/admin/followups/recommendations")
def admin_followup_recommendations(a: User = Depends(admin), db: Session = Depends(get_db)):
    return followup_agent.observe_and_recommend(db)


@router.get("/admin/followups")
def admin_list_followups(
    status: str | None = Query(None),
    complaint_ref: str | None = Query(None),
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    q = db.query(FollowUpAction).order_by(FollowUpAction.id.desc())
    if status:
        q = q.filter(FollowUpAction.status == status)
    if complaint_ref:
        c = find(db, complaint_ref)
        q = q.filter(FollowUpAction.complaint_id == c.id)
    return [followup_agent.serialize_staff(r) for r in q.limit(200).all()]


@router.post("/admin/followups/drafts")
def admin_create_followup_draft(body: FollowUpDraftIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    c = find(db, body.complaint_ref)
    row = followup_agent.create_draft(
        db,
        c,
        trigger_type=body.trigger_type,
        audience=body.audience,
        language=body.language,
        task_id=body.task_id,
        message_text=body.message_text,
        actor=a.login_id,
    )
    return followup_agent.serialize_staff(row)


@router.patch("/admin/followups/{followup_id}")
def admin_update_followup(
    followup_id: int,
    body: FollowUpUpdateIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    row = followup_agent.update_draft(
        db,
        followup_id,
        message_text=body.message_text,
        review_note=body.review_note,
        mark_in_review=body.mark_in_review,
        actor=a.login_id,
    )
    return followup_agent.serialize_staff(row)


@router.post("/admin/followups/{followup_id}/approve")
def admin_approve_followup(
    followup_id: int,
    body: FollowUpUpdateIn = FollowUpUpdateIn(),
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    row = followup_agent.approve_followup(db, followup_id, actor=a.login_id, review_note=body.review_note)
    return followup_agent.serialize_staff(row)


@router.post("/admin/followups/{followup_id}/dismiss")
def admin_dismiss_followup(
    followup_id: int,
    body: FollowUpDismissIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    row = followup_agent.dismiss_followup(db, followup_id, actor=a.login_id, reason=body.reason)
    return followup_agent.serialize_staff(row)


@router.post("/admin/followups/{followup_id}/confirm-delivery")
def admin_confirm_delivery(followup_id: int, a: User = Depends(admin), db: Session = Depends(get_db)):
    row = db.get(FollowUpAction, followup_id)
    if not row:
        raise HTTPException(404, "not_found")
    # Never fabricate SMS/WhatsApp/email delivery when no external delivery integration exists.
    if not os.getenv("FOLLOWUP_DELIVERY_WEBHOOK_URL", "").strip():
        raise HTTPException(409, "delivery_channel_unconfigured")
    raise HTTPException(409, "delivery_channel_unconfigured")


@router.get("/officer/followups")
def officer_list_followups(user: User = Depends(officer), db: Session = Depends(get_db)):
    assigned_task_ids = [
        t[0] for t in db.query(DepartmentTask.id).filter_by(assigned_officer_id=user.id).all()
    ]
    conditions = [Complaint.officer_id == user.id]
    if assigned_task_ids:
        conditions.append(FollowUpAction.task_id.in_(assigned_task_ids))
    rows = (
        db.query(FollowUpAction)
        .join(Complaint, Complaint.id == FollowUpAction.complaint_id)
        .filter(
            FollowUpAction.audience.in_(("officer", "department")),
            FollowUpAction.status.in_(("draft", "in_review", "approved")),
            or_(
                Complaint.sensitive.is_(False),
                Complaint.sensitive.is_(None),
                Complaint.human_reviewed.is_(True),
            ),
            or_(*conditions),
        )
        .order_by(FollowUpAction.id.desc())
        .all()
    )
    out = []
    for r in rows:
        item = followup_agent.serialize_staff(r)
        item.pop("review_note", None)  # keep admin review notes private from officers
        out.append(item)
    return out


@router.post("/officer/followups/{followup_id}/respond")
def officer_respond_followup(
    followup_id: int,
    body: FollowUpOfficerResponseIn,
    user: User = Depends(officer),
    db: Session = Depends(get_db),
):
    row = followup_agent.officer_respond(db, followup_id, officer=user, response_text=body.response)
    inj = injection_guard.audit_if_suspected(
        db, user.login_id, f"GRV-{1000 + row.complaint_id}", body.response, source="officer_followup_response"
    )
    if inj["suspected"]:
        db.commit()
    item = followup_agent.serialize_staff(row)
    item.pop("review_note", None)
    return item


class SmsSimulateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=5, max_length=500)
    area: str = Field("", max_length=120)
    language: str = Field("en", pattern="^(en|hi|mr)$")


@router.post("/admin/intake/sms-simulate")
def admin_simulate_sms_intake(
    body: SmsSimulateIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    """Admin-only local SMS-format parser simulation (NEVER receives real SMS or creates complaints)."""
    policy_ctx = policy_service.resolve_effective_policy(db)
    parsed = agents.understand_complaint(
        text=body.message,
        area=body.area,
        language_hint=body.language,
        effective_sla_map=policy_service.extract_sla_map(policy_ctx["policy_doc"]),
        effective_dept_map=policy_service.extract_department_map(policy_ctx["policy_doc"]),
        policy_doc=policy_ctx["policy_doc"] if policy_ctx["source"] == "versioned" else None,
    )
    audit(db, a.login_id, "sms_intake_simulated", "simulated_local", category=parsed["category"])
    db.commit()
    return {
        "channel": "simulated_local",
        "real_sms_sent": False,
        "real_sms_received": False,
        "complaint_created": False,
        "notice": "Local simulation only. No external SMS gateway is connected and no grievance was registered.",
        "preview": {
            "category": parsed["category"],
            "subcategory": parsed["subcategory"],
            "department": parsed["department"],
            "area": parsed.get("area") or "",
            "urgency": parsed.get("urgency") or ("high" if parsed.get("sensitive") or parsed.get("urgency_indicators") else "medium"),
            "sensitive": bool(parsed.get("sensitive")),
            "language": parsed["language"],
            "clarification_required": bool(parsed.get("clarification_required")),
        },
    }
