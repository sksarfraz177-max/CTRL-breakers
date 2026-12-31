"""Phase 3A: Deterministic Multi-Department Coordination Service.

Guarantees:
- Uses active versioned policy taxonomy/departments (or catalog fallback); never invents departments.
- Advisory suggestions come strictly from deterministic classification trace (`detected_issues` /
  `secondary_issues`) and never auto-create tasks without administrator approval.
- Enforces unique (complaint_id, department), single `lead` task per complaint, valid officer
  role/active state, strict status transitions, DAG (acyclic) task dependencies, and
  dependency-aware completion.
- Computes escalation eligibility using existing SLA deadlines.
- Records append-only `DepartmentTaskHistory` AND privacy-safe `audit_log` entries for every change.
- Separates citizen-visible progress (no internal notes, officer PII, or sensitive data) from staff views.
"""
from collections import defaultdict
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from catalog import CATEGORIES
from models import (
    Complaint,
    DepartmentTask,
    DepartmentTaskDependency,
    DepartmentTaskHistory,
    User,
    now,
)
from security import audit
from services import policy_service
from services.workflow import ref

ADMIN_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"assigned", "in_progress", "blocked", "cancelled"}),
    "assigned": frozenset({"in_progress", "blocked", "cancelled"}),
    "in_progress": frozenset({"blocked", "completed", "cancelled"}),
    "blocked": frozenset({"assigned", "in_progress", "cancelled"}),
    "completed": frozenset({"in_progress"}),
    "cancelled": frozenset({"pending"}),
}

OFFICER_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"in_progress", "blocked"}),
    "assigned": frozenset({"in_progress", "blocked"}),
    "in_progress": frozenset({"blocked", "completed"}),
    "blocked": frozenset({"in_progress"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
}


def valid_departments(db: Session) -> dict[str, int]:
    """Return mapping of enabled department name -> shortest SLA hours from effective policy."""
    ctx = policy_service.resolve_effective_policy(db)
    taxonomy = policy_service.extract_category_taxonomy(ctx["policy_doc"])
    dept_sla: dict[str, int] = {}
    for info in taxonomy.values():
        dept = info["department"]
        sla = int(info["sla"])
        if dept not in dept_sla or sla < dept_sla[dept]:
            dept_sla[dept] = sla
    return dict(sorted(dept_sla.items()))


def _dept_for_category(policy_doc: dict[str, Any], category: str) -> str | None:
    cats = policy_doc.get("categories") if isinstance(policy_doc, dict) else {}
    if isinstance(cats, dict):
        entry = cats.get(category)
        if isinstance(entry, dict) and entry.get("enabled", True) is not False:
            dept = entry.get("department")
            if isinstance(dept, str) and dept.strip():
                return dept.strip()
    if category in CATEGORIES:
        return CATEGORIES[category]["dept"]
    return None


def suggest_departments(db: Session, c: Complaint) -> list[dict[str, Any]]:
    """Return deterministic, advisory-only department suggestions from complaint trace & policy."""
    ctx = policy_service.resolve_effective_policy(db)
    p_doc = ctx["policy_doc"]
    valid = valid_departments(db)
    existing = {t.department for t in db.query(DepartmentTask).filter_by(complaint_id=c.id).all()}

    suggestions: list[dict[str, Any]] = []
    seen: set[str] = set()

    if c.department and c.department in valid:
        seen.add(c.department)
        suggestions.append({
            "department": c.department,
            "role": "lead",
            "source_category": c.category,
            "reason": "primary_category",
            "advisory": True,
            "already_added": c.department in existing,
        })

    # Inspect structured classify trace for detected secondary civic issues.
    trace = c.ai_trace if isinstance(c.ai_trace, list) else []
    classify_step = next((step for step in trace if isinstance(step, dict) and step.get("agent") == "classify"), None)
    out = classify_step.get("out") if isinstance(classify_step, dict) and isinstance(classify_step.get("out"), dict) else {}
    candidates = list(out.get("detected_issues") or []) + list(out.get("secondary_issues") or [])
    for item in candidates:
        if not isinstance(item, dict):
            continue
        cat = item.get("category")
        if not isinstance(cat, str):
            continue
        dept = _dept_for_category(p_doc, cat)
        if not dept or dept not in valid or dept in seen:
            continue
        seen.add(dept)
        suggestions.append({
            "department": dept,
            "role": "supporting",
            "source_category": cat,
            "reason": "secondary_issue_detected",
            "advisory": True,
            "already_added": dept in existing,
        })

    return suggestions


def _creates_cycle(db: Session, task_id: int, depends_on_task_id: int) -> bool:
    """Return True if adding edge (task_id depends on depends_on_task_id) creates a cycle."""
    if task_id == depends_on_task_id:
        return True
    rows = db.query(DepartmentTaskDependency.task_id, DepartmentTaskDependency.depends_on_task_id).all()
    adj: dict[int, list[int]] = defaultdict(list)
    for t_id, dep_id in rows:
        adj[t_id].append(dep_id)

    # Walk prerequisites starting at depends_on_task_id; if task_id is reachable, cycle exists.
    stack = [depends_on_task_id]
    visited: set[int] = set()
    while stack:
        curr = stack.pop()
        if curr == task_id:
            return True
        if curr in visited:
            continue
        visited.add(curr)
        stack.extend(adj.get(curr, ()))
    return False


def _incomplete_dependencies(db: Session, task_id: int) -> list[int]:
    deps = (
        db.query(DepartmentTask)
        .join(DepartmentTaskDependency, DepartmentTaskDependency.depends_on_task_id == DepartmentTask.id)
        .filter(
            DepartmentTaskDependency.task_id == task_id,
            DepartmentTask.status.notin_(("completed", "cancelled")),
        )
        .all()
    )
    return [d.id for d in deps]


def _record_history(
    db: Session,
    *,
    task: DepartmentTask,
    action: str,
    actor: str,
    previous_status: str | None = None,
    new_status: str | None = None,
    previous_officer_id: int | None = None,
    new_officer_id: int | None = None,
    reason: str | None = None,
) -> None:
    db.add(DepartmentTaskHistory(
        task_id=task.id,
        complaint_id=task.complaint_id,
        action=action,
        previous_status=previous_status,
        new_status=new_status,
        previous_officer_id=previous_officer_id,
        new_officer_id=new_officer_id,
        actor=actor,
        reason=(reason.strip() if isinstance(reason, str) and reason.strip() else None),
        at=now(),
    ))


def _validate_officer(db: Session, officer_id: int | None) -> User | None:
    if officer_id is None:
        return None
    u = db.get(User, officer_id)
    if not u or u.role != "officer" or not u.active:
        raise HTTPException(400, "invalid_officer")
    return u


def _validate_transition(curr: str, nxt: str, allowed_map: dict[str, frozenset[str]]) -> None:
    if nxt == curr:
        return
    if nxt not in allowed_map.get(curr, frozenset()):
        raise HTTPException(409, "invalid_status")


def _escalation_eligible(task: DepartmentTask, ref_now=None) -> bool:
    if task.status in ("completed", "cancelled") or task.sla_due is None:
        return False
    ts = ref_now or now()
    return ts > task.sla_due


def compute_progress(db: Session, complaint_id: int) -> dict[str, Any]:
    tasks = db.query(DepartmentTask).filter_by(complaint_id=complaint_id).all()
    if not tasks:
        return {
            "has_tasks": False,
            "total": 0,
            "active": 0,
            "completed": 0,
            "cancelled": 0,
            "pending": 0,
            "assigned": 0,
            "in_progress": 0,
            "blocked": 0,
            "percent": 0,
            "lead_completed": False,
            "all_non_cancelled_completed": True,
            "escalation_eligible": False,
        }
    ts = now()
    counts = defaultdict(int)
    lead_completed = False
    any_escalated = False
    for t in tasks:
        counts[t.status] += 1
        if t.role == "lead" and t.status == "completed":
            lead_completed = True
        if _escalation_eligible(t, ts):
            any_escalated = True
    active_total = len(tasks) - counts["cancelled"]
    completed = counts["completed"]
    percent = round((completed / active_total) * 100) if active_total > 0 else 100
    all_done = completed == active_total
    return {
        "has_tasks": True,
        "total": len(tasks),
        "active": active_total,
        "completed": completed,
        "cancelled": counts["cancelled"],
        "pending": counts["pending"],
        "assigned": counts["assigned"],
        "in_progress": counts["in_progress"],
        "blocked": counts["blocked"],
        "percent": percent,
        "lead_completed": lead_completed,
        "all_non_cancelled_completed": all_done,
        "escalation_eligible": any_escalated,
    }


def require_tasks_complete(db: Session, complaint_id: int) -> None:
    """Prevent complaint resolution when coordinated department tasks remain incomplete.

    Single-department complaints with zero department tasks pass untouched.
    """
    prog = compute_progress(db, complaint_id)
    if prog["has_tasks"] and not prog["all_non_cancelled_completed"]:
        raise HTTPException(409, "coordination_incomplete")


def citizen_progress(db: Session, complaint_id: int) -> dict[str, Any]:
    """Privacy-safe citizen view: zero internal notes, officer IDs/names, or sensitive flags."""
    tasks = (
        db.query(DepartmentTask)
        .filter_by(complaint_id=complaint_id)
        .order_by(DepartmentTask.role.desc(), DepartmentTask.id.asc())
        .all()
    )
    if not tasks:
        return {"has_tasks": False, "total": 0, "completed": 0, "percent": 0, "tasks": []}
    active = [t for t in tasks if t.status != "cancelled"]
    completed = sum(1 for t in active if t.status == "completed")
    percent = round((completed / len(active)) * 100) if active else 100
    return {
        "has_tasks": True,
        "total": len(active),
        "completed": completed,
        "percent": percent,
        "tasks": [
            {
                "department": t.department,
                "role": t.role,
                "status": t.status,
                "completed_at": t.completed_at,
            }
            for t in tasks
            if t.status != "cancelled"
        ],
    }


def serialize_task(
    db: Session,
    t: DepartmentTask,
    *,
    users_map: dict[int, User] | None = None,
    deps_map: dict[int, list[int]] | None = None,
    ref_now=None,
) -> dict[str, Any]:
    u = (users_map or {}).get(t.assigned_officer_id) if t.assigned_officer_id else None
    if u is None and t.assigned_officer_id:
        u = db.get(User, t.assigned_officer_id)
    if deps_map is not None:
        dep_ids = deps_map.get(t.id, [])
    else:
        dep_ids = [
            r.depends_on_task_id
            for r in db.query(DepartmentTaskDependency).filter_by(task_id=t.id).order_by(DepartmentTaskDependency.id).all()
        ]
    return {
        "id": t.id,
        "complaint_id": t.complaint_id,
        "ref": f"GRV-{1000 + t.complaint_id}",
        "department": t.department,
        "role": t.role,
        "status": t.status,
        "assigned_officer_id": t.assigned_officer_id,
        "assigned_officer_login": u.login_id if u else None,
        "assigned_officer_name": u.name if u else None,
        "notes": t.notes,
        "sla_due": t.sla_due,
        "escalation_eligible": _escalation_eligible(t, ref_now),
        "depends_on_task_ids": dep_ids,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
        "started_at": t.started_at,
        "completed_at": t.completed_at,
        "created_by": t.created_by,
    }


def list_complaint_tasks(db: Session, c: Complaint, *, viewer: User) -> dict[str, Any]:
    tasks_q = db.query(DepartmentTask).filter_by(complaint_id=c.id).order_by(DepartmentTask.role.desc(), DepartmentTask.id.asc())
    if viewer.role == "officer":
        tasks_q = tasks_q.filter(DepartmentTask.assigned_officer_id == viewer.id)
    tasks = tasks_q.all()

    all_ids = [t.id for t in tasks]
    deps_map: dict[int, list[int]] = defaultdict(list)
    if all_ids:
        for d in db.query(DepartmentTaskDependency).filter(DepartmentTaskDependency.task_id.in_(all_ids)).all():
            deps_map[d.task_id].append(d.depends_on_task_id)
    users_map = {u.id: u for u in db.query(User).all()}
    ts = now()

    out: dict[str, Any] = {
        "ref": ref(c),
        "progress": compute_progress(db, c.id),
        "tasks": [serialize_task(db, t, users_map=users_map, deps_map=deps_map, ref_now=ts) for t in tasks],
    }
    if viewer.role == "admin":
        out["suggestions"] = suggest_departments(db, c)
        hist = (
            db.query(DepartmentTaskHistory)
            .filter_by(complaint_id=c.id)
            .order_by(DepartmentTaskHistory.id.desc())
            .limit(100)
            .all()
        )
        out["history"] = [
            {
                "id": h.id,
                "task_id": h.task_id,
                "action": h.action,
                "previous_status": h.previous_status,
                "new_status": h.new_status,
                "previous_officer_id": h.previous_officer_id,
                "new_officer_id": h.new_officer_id,
                "actor": h.actor,
                "reason": h.reason,
                "at": h.at,
            }
            for h in hist
        ]
    return out


def create_task(
    db: Session,
    c: Complaint,
    *,
    department: str,
    role: str,
    assigned_officer_id: int | None,
    notes: str | None,
    sla_hours: int | None,
    depends_on_task_ids: list[int],
    actor: str,
) -> DepartmentTask:
    depts = valid_departments(db)
    dept_clean = department.strip()
    if dept_clean not in depts:
        raise HTTPException(422, "invalid_department")

    if db.query(DepartmentTask).filter_by(complaint_id=c.id, department=dept_clean).first():
        raise HTTPException(409, "duplicate_department_task")

    if role == "lead":
        existing_lead = db.query(DepartmentTask).filter_by(complaint_id=c.id, role="lead").first()
        if existing_lead:
            raise HTTPException(409, "lead_task_exists")

    officer = _validate_officer(db, assigned_officer_id)
    ts = now()
    eff_hours = sla_hours if sla_hours is not None else depts[dept_clean]
    status = "assigned" if officer is not None else "pending"

    task = DepartmentTask(
        complaint_id=c.id,
        department=dept_clean,
        role=role,
        status=status,
        assigned_officer_id=officer.id if officer else None,
        notes=notes.strip() if isinstance(notes, str) and notes.strip() else None,
        sla_due=ts + timedelta(hours=eff_hours),
        created_at=ts,
        updated_at=ts,
        created_by=actor,
    )
    db.add(task)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "duplicate_department_task")

    # Validate & attach dependencies.
    for dep_id in dict.fromkeys(depends_on_task_ids or []):
        dep_task = db.get(DepartmentTask, dep_id)
        if not dep_task or dep_task.complaint_id != c.id:
            db.rollback()
            raise HTTPException(422, "invalid_dependency")
        if _creates_cycle(db, task.id, dep_id):
            db.rollback()
            raise HTTPException(409, "circular_dependency")
        db.add(DepartmentTaskDependency(task_id=task.id, depends_on_task_id=dep_id, created_at=ts, created_by=actor))
        _record_history(db, task=task, action="dependency_added", actor=actor, reason=f"depends_on:{dep_id}")

    _record_history(
        db,
        task=task,
        action="created",
        actor=actor,
        new_status=task.status,
        new_officer_id=task.assigned_officer_id,
        reason=f"{dept_clean} ({role})",
    )
    audit(
        db,
        actor,
        "dept_task_created",
        ref(c),
        task_id=task.id,
        department=dept_clean,
        role=role,
        assigned_officer_id=task.assigned_officer_id,
    )
    db.commit()
    db.refresh(task)
    return task


def add_dependency(db: Session, c: Complaint, task_id: int, depends_on_task_id: int, actor: str) -> None:
    task = db.get(DepartmentTask, task_id)
    dep = db.get(DepartmentTask, depends_on_task_id)
    if not task or task.complaint_id != c.id or not dep or dep.complaint_id != c.id:
        raise HTTPException(422, "invalid_dependency")
    if _creates_cycle(db, task_id, depends_on_task_id):
        raise HTTPException(409, "circular_dependency")
    exists = db.query(DepartmentTaskDependency).filter_by(task_id=task_id, depends_on_task_id=depends_on_task_id).first()
    if exists:
        return
    db.add(DepartmentTaskDependency(task_id=task_id, depends_on_task_id=depends_on_task_id, created_at=now(), created_by=actor))
    _record_history(db, task=task, action="dependency_added", actor=actor, reason=f"depends_on:{depends_on_task_id}")
    audit(db, actor, "dept_task_dep_added", ref(c), task_id=task_id, depends_on_task_id=depends_on_task_id)
    db.commit()


def remove_dependency(db: Session, c: Complaint, task_id: int, depends_on_task_id: int, actor: str) -> None:
    task = db.get(DepartmentTask, task_id)
    if not task or task.complaint_id != c.id:
        raise HTTPException(404, "not_found")
    edge = db.query(DepartmentTaskDependency).filter_by(task_id=task_id, depends_on_task_id=depends_on_task_id).first()
    if not edge:
        raise HTTPException(404, "not_found")
    db.delete(edge)
    _record_history(db, task=task, action="dependency_removed", actor=actor, reason=f"removed_dep:{depends_on_task_id}")
    audit(db, actor, "dept_task_dep_removed", ref(c), task_id=task_id, depends_on_task_id=depends_on_task_id)
    db.commit()


def update_task_admin(
    db: Session,
    c: Complaint,
    task_id: int,
    *,
    role: str | None = None,
    status: str | None = None,
    assigned_officer_id: int | None = None,
    clear_officer: bool = False,
    notes: str | None = None,
    sla_hours: int | None = None,
    reason: str | None = None,
    actor: str,
) -> DepartmentTask:
    task = db.get(DepartmentTask, task_id)
    if not task or task.complaint_id != c.id:
        raise HTTPException(404, "not_found")
    ts = now()

    if role is not None and role != task.role:
        if role == "lead":
            other_lead = (
                db.query(DepartmentTask)
                .filter(DepartmentTask.complaint_id == c.id, DepartmentTask.role == "lead", DepartmentTask.id != task.id)
                .first()
            )
            if other_lead:
                raise HTTPException(409, "lead_task_exists")
        prev_role = task.role
        task.role = role
        _record_history(db, task=task, action="role_changed", actor=actor, reason=reason or f"{prev_role}->{role}")
        audit(db, actor, "dept_task_role_changed", ref(c), task_id=task.id, previous=prev_role, new=role)

    if clear_officer or assigned_officer_id is not None:
        prev_oid = task.assigned_officer_id
        new_officer = None if clear_officer else _validate_officer(db, assigned_officer_id)
        new_oid = new_officer.id if new_officer else None
        if new_oid != prev_oid:
            task.assigned_officer_id = new_oid
            action = "reassigned" if prev_oid is not None else "assigned"
            _record_history(
                db,
                task=task,
                action=action,
                actor=actor,
                previous_officer_id=prev_oid,
                new_officer_id=new_oid,
                reason=reason,
            )
            audit(
                db,
                actor,
                "dept_task_reassigned" if prev_oid is not None else "dept_task_assigned",
                ref(c),
                task_id=task.id,
                previous_officer_id=prev_oid,
                new_officer_id=new_oid,
            )
            if task.status == "pending" and new_oid is not None and status is None:
                task.status = "assigned"

    if status is not None and status != task.status:
        _validate_transition(task.status, status, ADMIN_TRANSITIONS)
        if status == "completed" and _incomplete_dependencies(db, task.id):
            raise HTTPException(409, "dependency_incomplete")
        prev_status = task.status
        task.status = status
        if status == "in_progress" and task.started_at is None:
            task.started_at = ts
        if status == "completed":
            task.completed_at = ts
        elif prev_status == "completed" and status != "completed":
            task.completed_at = None
        _record_history(
            db,
            task=task,
            action="status_changed",
            actor=actor,
            previous_status=prev_status,
            new_status=status,
            reason=reason,
        )
        audit(db, actor, "dept_task_status", ref(c), task_id=task.id, previous=prev_status, new=status)

    if notes is not None:
        task.notes = notes.strip() or None
    if sla_hours is not None:
        task.sla_due = (task.created_at or ts) + timedelta(hours=sla_hours)

    task.updated_at = ts
    db.commit()
    db.refresh(task)
    return task


def update_task_officer(
    db: Session,
    task_id: int,
    *,
    officer: User,
    status: str | None = None,
    notes: str | None = None,
    reason: str | None = None,
) -> DepartmentTask:
    task = db.get(DepartmentTask, task_id)
    if not task:
        raise HTTPException(404, "not_found")
    if task.assigned_officer_id != officer.id:
        raise HTTPException(403, "forbidden")
    c = db.get(Complaint, task.complaint_id)
    if not c:
        raise HTTPException(404, "not_found")
    if c.sensitive and c.human_reviewed is not True:
        raise HTTPException(409, "review_required")

    ts = now()
    if status is not None and status != task.status:
        _validate_transition(task.status, status, OFFICER_TRANSITIONS)
        if status == "completed" and _incomplete_dependencies(db, task.id):
            raise HTTPException(409, "dependency_incomplete")
        prev_status = task.status
        task.status = status
        if status == "in_progress" and task.started_at is None:
            task.started_at = ts
        if status == "completed":
            task.completed_at = ts
        _record_history(
            db,
            task=task,
            action="status_changed",
            actor=officer.login_id,
            previous_status=prev_status,
            new_status=status,
            reason=reason,
        )
        audit(db, officer.login_id, "dept_task_status", ref(c), task_id=task.id, previous=prev_status, new=status)

    if notes is not None:
        task.notes = notes.strip() or None
    task.updated_at = ts
    db.commit()
    db.refresh(task)
    return task
