"""Admin-protected escalation runner & role-safe complaint SLA cycle/escalation endpoints."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from database import get_db
from models import User
from security import current_user, role
from services import escalation_service
from services.workflow import find

router = APIRouter(tags=["Escalations"])
admin = role("admin")
oversight = role("admin", "supervisor", "senior_officer")
_ACK_SCOPE = {
    "supervisor": frozenset({"officer", "supervisor"}),
    "senior_officer": frozenset({"officer", "supervisor", "senior_officer"}),
    "admin": frozenset({"officer", "verifier", "supervisor", "senior_officer", "admin"}),
}


class EscalationConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repeat_reopen_threshold: int = Field(ge=1, le=20)


class EscalationAckIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str = Field("", max_length=500)


@router.get("/admin/escalations")
def admin_list_escalations(
    status: str = Query("", max_length=30),
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return {
        "config": escalation_service.get_escalation_config(db),
        "events": escalation_service.list_events(db, status=status or None),
    }


@router.post("/admin/escalations/run")
def admin_run_escalations(
    dry_run: bool = Query(False),
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return escalation_service.evaluate_and_execute_escalations(db, actor=a.login_id, dry_run=dry_run)


@router.post("/admin/escalations/{event_id}/acknowledge")
def admin_ack_escalation(
    event_id: int,
    body: EscalationAckIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return escalation_service.acknowledge_event(db, event_id, admin_login=a.login_id, note=body.note)


@router.get("/admin/escalations/config")
def admin_get_escalation_config(a: User = Depends(admin), db: Session = Depends(get_db)):
    return escalation_service.get_escalation_config(db)


@router.get("/admin/escalations/scheduler")
def admin_scheduler_health(a: User = Depends(oversight), db: Session = Depends(get_db)):
    from services import scheduler as escalation_scheduler
    return escalation_scheduler.get_scheduler_health(db)


@router.get("/staff/escalations")
def staff_list_escalations(
    status: str = Query("", max_length=30),
    user: User = Depends(oversight),
    db: Session = Depends(get_db),
):
    from models import Complaint
    events = escalation_service.list_events(db, status=status or None)
    if user.role != "admin":
        allowed_roles = _ACK_SCOPE.get(user.role, frozenset())
        filtered = []
        for ev in events:
            c = db.get(Complaint, ev["complaint_id"])
            if c is None or (c.sensitive and c.human_reviewed is not True):
                continue
            if ev["target_role"] in allowed_roles:
                filtered.append(ev)
        events = filtered
    return {
        "role": user.role,
        "config": escalation_service.get_escalation_config(db),
        "events": events,
    }


@router.post("/staff/escalations/{event_id}/acknowledge")
def staff_ack_escalation(
    event_id: int,
    body: EscalationAckIn,
    user: User = Depends(oversight),
    db: Session = Depends(get_db),
):
    from models import Complaint, EscalationEvent
    ev = db.get(EscalationEvent, event_id)
    if not ev:
        raise HTTPException(404, "not_found")
    if user.role != "admin":
        c = db.get(Complaint, ev.complaint_id)
        if c is None or (c.sensitive and c.human_reviewed is not True):
            raise HTTPException(404, "not_found")
        if ev.target_role not in _ACK_SCOPE.get(user.role, frozenset()):
            raise HTTPException(403, "forbidden")
    return escalation_service.acknowledge_event(db, event_id, admin_login=user.login_id, note=body.note)


@router.put("/admin/escalations/config")
def admin_put_escalation_config(
    body: EscalationConfigIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return escalation_service.set_escalation_config(
        db, repeat_reopen_threshold=body.repeat_reopen_threshold, admin_login=a.login_id
    )


@router.get("/staff/complaints/{complaint_ref}/escalations")
def staff_complaint_escalations(
    complaint_ref: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    if user.role == "officer" and c.officer_id != user.id:
        raise HTTPException(404, "not_found")
    if user.role in ("officer", "verifier", "supervisor", "senior_officer") and c.sensitive and c.human_reviewed is not True:
        raise HTTPException(404, "not_found")
    cycles = escalation_service.list_cycles(db, c.id)
    if user.role != "admin":
        # Hide internal reopen reason notes from non-admin views if sensitive.
        cycles = [{**cy, "reopen_reason": None if c.sensitive else cy["reopen_reason"]} for cy in cycles]
    return {
        "active_cycle_number": int(c.active_cycle_number or 1),
        "original_sla_due": c.sla_due,
        "cycle_sla_due": c.cycle_sla_due,
        "cycles": cycles,
        "events": escalation_service.list_events(db, complaint_id=c.id),
    }
