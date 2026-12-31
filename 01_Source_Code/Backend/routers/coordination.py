"""Phase 3A: Multi-Department Coordination API endpoints.

Strict RBAC isolation:
- Admin: full coordination management, suggestions review, assignment/reassignment, dependencies, history.
- Verifier: read-only task overview inside complaint detail; cannot alter ownership or bypass verification.
- Officer: sees ONLY their own assigned departmental tasks and updates ONLY their own assigned tasks.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database import get_db
from models import Complaint, DepartmentTask, User
from schemas import (
    CoordinationDecisionIn,
    DepartmentTaskCreateIn,
    DepartmentTaskDependencyIn,
    DepartmentTaskUpdateIn,
    OfficerTaskUpdateIn,
)
from security import audit, current_user, role
from services import coordination, coordination_intelligence
from services.workflow import find, ref

router = APIRouter(tags=["Department Coordination"])
admin = role("admin")
officer = role("officer")


@router.get("/admin/coordination/departments")
def list_valid_departments(a: User = Depends(admin), db: Session = Depends(get_db)):
    return [{"department": d, "default_sla_hours": h} for d, h in coordination.valid_departments(db).items()]


@router.get("/admin/complaints/{complaint_ref}/tasks")
def admin_get_tasks(complaint_ref: str, a: User = Depends(admin), db: Session = Depends(get_db)):
    c = find(db, complaint_ref)
    return coordination.list_complaint_tasks(db, c, viewer=a)


@router.post("/admin/complaints/{complaint_ref}/tasks")
def admin_create_task(
    complaint_ref: str,
    body: DepartmentTaskCreateIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    t = coordination.create_task(
        db,
        c,
        department=body.department,
        role=body.role,
        assigned_officer_id=body.assigned_officer_id,
        notes=body.notes,
        sla_hours=body.sla_hours,
        depends_on_task_ids=body.depends_on_task_ids,
        actor=a.login_id,
    )
    return coordination.serialize_task(db, t)


@router.patch("/admin/complaints/{complaint_ref}/tasks/{task_id}")
def admin_update_task(
    complaint_ref: str,
    task_id: int,
    body: DepartmentTaskUpdateIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    t = coordination.update_task_admin(
        db,
        c,
        task_id,
        role=body.role,
        status=body.status,
        assigned_officer_id=body.assigned_officer_id,
        clear_officer=body.clear_officer,
        notes=body.notes,
        sla_hours=body.sla_hours,
        reason=body.reason,
        actor=a.login_id,
    )
    return coordination.serialize_task(db, t)


@router.post("/admin/complaints/{complaint_ref}/tasks/{task_id}/dependencies")
def admin_add_dependency(
    complaint_ref: str,
    task_id: int,
    body: DepartmentTaskDependencyIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    coordination.add_dependency(db, c, task_id, body.depends_on_task_id, a.login_id)
    return {"ok": True}


@router.delete("/admin/complaints/{complaint_ref}/tasks/{task_id}/dependencies/{depends_on_task_id}")
def admin_remove_dependency(
    complaint_ref: str,
    task_id: int,
    depends_on_task_id: int,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    coordination.remove_dependency(db, c, task_id, depends_on_task_id, a.login_id)
    return {"ok": True}


@router.get("/staff/complaints/{complaint_ref}/tasks")
def staff_get_tasks(complaint_ref: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = find(db, complaint_ref)
    if user.role in ("officer", "verifier") and c.sensitive and c.human_reviewed is not True:
        raise HTTPException(404, "not_found")
    if user.role == "officer":
        has_task = (
            db.query(DepartmentTask.id)
            .filter_by(complaint_id=c.id, assigned_officer_id=user.id)
            .first()
            is not None
        )
        if c.officer_id != user.id and not has_task:
            raise HTTPException(404, "not_found")
    return coordination.list_complaint_tasks(db, c, viewer=user)


@router.get("/officer/tasks")
def officer_list_tasks(user: User = Depends(officer), db: Session = Depends(get_db)):
    rows = (
        db.query(DepartmentTask, Complaint)
        .join(Complaint, Complaint.id == DepartmentTask.complaint_id)
        .filter(
            DepartmentTask.assigned_officer_id == user.id,
            or_(
                Complaint.sensitive.is_(False),
                Complaint.sensitive.is_(None),
                Complaint.human_reviewed.is_(True),
            ),
        )
        .order_by(DepartmentTask.id.desc())
        .all()
    )
    users_map = {user.id: user}
    out = []
    for task, complaint in rows:
        item = coordination.serialize_task(db, task, users_map=users_map)
        item["complaint_title"] = complaint.title
        item["complaint_status"] = complaint.status
        item["complaint_area"] = complaint.area
        out.append(item)
    return out


@router.patch("/officer/tasks/{task_id}")
def officer_update_task(
    task_id: int,
    body: OfficerTaskUpdateIn,
    user: User = Depends(officer),
    db: Session = Depends(get_db),
):
    t = coordination.update_task_officer(
        db,
        task_id,
        officer=user,
        status=body.status,
        notes=body.notes,
        reason=body.reason,
    )
    return coordination.serialize_task(db, t, users_map={user.id: user})


@router.get("/admin/coordination/intelligence")
def admin_coordination_intelligence(a: User = Depends(admin), db: Session = Depends(get_db)):
    return coordination_intelligence.monitor_coordination(db)


@router.get("/admin/complaints/{complaint_ref}/intelligence")
def admin_complaint_intelligence(complaint_ref: str, a: User = Depends(admin), db: Session = Depends(get_db)):
    c = find(db, complaint_ref)
    return coordination_intelligence.monitor_coordination(db, complaint_id=c.id)


@router.post("/admin/coordination/intelligence/decision")
def admin_coordination_decision(
    body: CoordinationDecisionIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, body.complaint_ref)
    audit(
        db,
        a.login_id,
        "coord_intel_decision",
        ref(c),
        dedup_key=body.dedup_key,
        recommendation_type=body.recommendation_type,
        decision=body.decision,
        reason=body.reason,
        auto_executed=False,
    )
    db.commit()
    return {"ok": True, "recorded_action": "coord_intel_decision"}


@router.get("/officer/tasks/{task_id}/alerts")
def officer_single_task_alert(task_id: int, user: User = Depends(officer), db: Session = Depends(get_db)):
    task = db.get(DepartmentTask, task_id)
    if not task:
        raise HTTPException(404, "not_found")
    if task.assigned_officer_id != user.id:
        raise HTTPException(403, "forbidden")
    c = db.get(Complaint, task.complaint_id)
    if not c or (c.sensitive and c.human_reviewed is not True):
        raise HTTPException(404, "not_found")
    return coordination_intelligence.officer_task_alert(db, task)
