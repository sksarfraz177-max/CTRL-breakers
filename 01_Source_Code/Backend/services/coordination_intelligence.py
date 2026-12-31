"""Phase 3B: Deterministic Coordination Monitoring, Department Loop Detection & Escalation Advisory.

Guarantees:
- 100% deterministic, explainable rules (zero AI calls, zero paid APIs).
- Zero automatic task reassignment, zero automatic complaint closure, zero verification bypass.
- Uses active versioned policy SLA values (via `coordination.valid_departments` / task `sla_due`).
- Deduplicates alerts & recommendations deterministically via `dedup_key`.
- Strictly excludes unreviewed sensitive complaints from aggregate monitoring and exposes zero PII.
- Prevents false positives on normal linear workflows and single hand-offs.
"""
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from models import (
    Audit,
    Complaint,
    DepartmentTask,
    DepartmentTaskDependency,
    DepartmentTaskHistory,
    User,
    now,
)
from services import coordination
from services.workflow import ref

SLA_WARNING_PCT = 0.75
STALLED_MAX_HOURS = 24.0


def _dept_of_officer(officer_id: int | None, users_map: dict[int, User]) -> str | None:
    if officer_id is None:
        return None
    u = users_map.get(officer_id)
    if u and u.department and u.department.strip():
        return u.department.strip()
    return None


def _compact_history_event(h: DepartmentTaskHistory, users_map: dict[int, User]) -> dict[str, Any]:
    return {
        "task_id": h.task_id,
        "action": h.action,
        "previous_status": h.previous_status,
        "new_status": h.new_status,
        "previous_department": _dept_of_officer(h.previous_officer_id, users_map),
        "new_department": _dept_of_officer(h.new_officer_id, users_map),
        "actor": h.actor,
        "at": h.at,
    }


def _has_ping_pong(depts: list[str]) -> bool:
    """Detect A -> B -> A oscillation (at least one return to an earlier dept after moving away)."""
    if len(depts) < 3:
        return False
    compressed = [depts[0]]
    for d in depts[1:]:
        if d != compressed[-1]:
            compressed.append(d)
    if len(compressed) < 3:
        return False
    seen: set[str] = {compressed[0]}
    for d in compressed[1:]:
        if d in seen:
            return True
        seen.add(d)
    return False


def _sla_state(task: DepartmentTask, ref_now: datetime) -> tuple[str, float | None]:
    """Return ('completed'|'overdue'|'at_risk'|'on_track', elapsed_fraction)."""
    if task.status in ("completed", "cancelled"):
        return "completed", None
    if task.sla_due is None:
        return "on_track", None
    if ref_now > task.sla_due:
        return "overdue", 1.0
    created = task.created_at or ref_now
    total = (task.sla_due - created).total_seconds()
    if total <= 0:
        return "at_risk", 1.0
    elapsed = max(0.0, (ref_now - created).total_seconds()) / total
    if elapsed >= SLA_WARNING_PCT:
        return "at_risk", round(elapsed, 3)
    return "on_track", round(elapsed, 3)


def detect_complaint_loops(
    db: Session,
    c: Complaint,
    *,
    tasks: list[DepartmentTask] | None = None,
    history: list[DepartmentTaskHistory] | None = None,
    deps: list[DepartmentTaskDependency] | None = None,
    users_map: dict[int, User] | None = None,
    ref_now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Run deterministic loop & bottleneck detection on a single complaint."""
    ts = ref_now or now()
    if tasks is None:
        tasks = db.query(DepartmentTask).filter_by(complaint_id=c.id).order_by(DepartmentTask.id.asc()).all()
    if not tasks:
        return []
    if history is None:
        history = (
            db.query(DepartmentTaskHistory)
            .filter_by(complaint_id=c.id)
            .order_by(DepartmentTaskHistory.at.asc(), DepartmentTaskHistory.id.asc())
            .all()
        )
    task_map = {t.id: t for t in tasks}
    if deps is None:
        deps = (
            db.query(DepartmentTaskDependency)
            .filter(DepartmentTaskDependency.task_id.in_(list(task_map.keys())))
            .all()
        )
    if users_map is None:
        users_map = {u.id: u for u in db.query(User).all()}

    dep_map: dict[int, list[int]] = defaultdict(list)
    for edge in deps:
        dep_map[edge.task_id].append(edge.depends_on_task_id)

    hist_by_task: dict[int, list[DepartmentTaskHistory]] = defaultdict(list)
    for h in history:
        hist_by_task[h.task_id].append(h)

    loops: dict[str, dict[str, Any]] = {}
    cref = ref(c)

    # 1. Ping-pong department hand-offs per task & across complaint history (A -> B -> A).
    complaint_dept_seq: list[str] = []
    complaint_handoffs: list[DepartmentTaskHistory] = []
    for h in history:
        if h.action in ("assigned", "reassigned"):
            prev_d = _dept_of_officer(h.previous_officer_id, users_map)
            new_d = _dept_of_officer(h.new_officer_id, users_map)
            if h.action == "reassigned":
                complaint_handoffs.append(h)
            if prev_d and (not complaint_dept_seq or complaint_dept_seq[-1] != prev_d):
                complaint_dept_seq.append(prev_d)
            if new_d and (not complaint_dept_seq or complaint_dept_seq[-1] != new_d):
                complaint_dept_seq.append(new_d)

    for task in tasks:
        if task.status in ("completed", "cancelled"):
            continue
        t_hist = hist_by_task.get(task.id, [])
        t_reassigned = [h for h in t_hist if h.action == "reassigned"]

        # Build per-task department sequence.
        t_depts: list[str] = []
        for h in t_hist:
            if h.action in ("assigned", "reassigned"):
                pd = _dept_of_officer(h.previous_officer_id, users_map)
                nd = _dept_of_officer(h.new_officer_id, users_map)
                if pd and (not t_depts or t_depts[-1] != pd):
                    t_depts.append(pd)
                if nd and (not t_depts or t_depts[-1] != nd):
                    t_depts.append(nd)

        if _has_ping_pong(t_depts):
            depts_inv = sorted(set(t_depts) | {task.department})
            key = f"ping_pong_department_handoff:{c.id}:task-{task.id}"
            loops[key] = {
                "dedup_key": key,
                "loop_detected": True,
                "loop_type": "ping_pong_department_handoff",
                "severity": "high",
                "ref": cref,
                "complaint_id": c.id,
                "task_ids": [task.id],
                "departments_involved": depts_inv,
                "handoff_history": [_compact_history_event(h, users_map) for h in t_reassigned[-8:]],
                "reason_key": "coord.intel.loop.ping_pong_department_handoff",
                "recommended_action_key": "coord.intel.rec.admin_intervention",
                "auto_action_taken": False,
            }

        # 2. Repeated reassignment on the same task without completion (>= 3 reassignments).
        has_completed_after = any(h.new_status == "completed" for h in t_hist)
        if len(t_reassigned) >= 3 and not has_completed_after:
            depts_inv = sorted({
                task.department,
                *{d for h in t_reassigned for d in (_dept_of_officer(h.previous_officer_id, users_map), _dept_of_officer(h.new_officer_id, users_map)) if d},
            })
            key = f"repeated_reassignment_no_progress:{c.id}:task-{task.id}"
            loops[key] = {
                "dedup_key": key,
                "loop_detected": True,
                "loop_type": "repeated_reassignment_no_progress",
                "severity": "high",
                "ref": cref,
                "complaint_id": c.id,
                "task_ids": [task.id],
                "departments_involved": depts_inv,
                "handoff_history": [_compact_history_event(h, users_map) for h in t_reassigned[-8:]],
                "reason_key": "coord.intel.loop.repeated_reassignment_no_progress",
                "recommended_action_key": "coord.intel.rec.reassignment_review",
                "auto_action_taken": False,
            }

        # 3. Repeatedly rejecting / blocking responsibility on the same task (>= 2 blocked transitions).
        blocked_events = [h for h in t_hist if h.action == "status_changed" and h.new_status == "blocked"]
        if len(blocked_events) >= 2:
            key = f"repeated_rejection_responsibility:{c.id}:task-{task.id}"
            loops[key] = {
                "dedup_key": key,
                "loop_detected": True,
                "loop_type": "repeated_rejection_responsibility",
                "severity": "high",
                "ref": cref,
                "complaint_id": c.id,
                "task_ids": [task.id],
                "departments_involved": [task.department],
                "handoff_history": [_compact_history_event(h, users_map) for h in blocked_events[-8:]],
                "reason_key": "coord.intel.loop.repeated_rejection_responsibility",
                "recommended_action_key": "coord.intel.rec.admin_intervention",
                "auto_action_taken": False,
            }

        # 4. Dependency block bottleneck (waiting on blocked/overdue prerequisite OR chain depth >= 2).
        prereq_ids = dep_map.get(task.id, [])
        if prereq_ids:
            incomplete_prereqs = [
                task_map[pid] for pid in prereq_ids
                if pid in task_map and task_map[pid].status not in ("completed", "cancelled")
            ]
            if incomplete_prereqs:
                stalled_prereqs = [
                    pt for pt in incomplete_prereqs
                    if pt.status == "blocked" or _sla_state(pt, ts)[0] in ("overdue", "at_risk")
                ]
                multi_hop = any(
                    any(
                        gp_id in task_map and task_map[gp_id].status not in ("completed", "cancelled")
                        for gp_id in dep_map.get(pt.id, [])
                    )
                    for pt in incomplete_prereqs
                )
                if task.status == "blocked" or stalled_prereqs or multi_hop:
                    involved_tasks = [task] + incomplete_prereqs
                    depts_inv = sorted({t.department for t in involved_tasks})
                    key = f"dependency_block_bottleneck:{c.id}:task-{task.id}"
                    loops[key] = {
                        "dedup_key": key,
                        "loop_detected": True,
                        "loop_type": "dependency_block_bottleneck",
                        "severity": "high",
                        "ref": cref,
                        "complaint_id": c.id,
                        "task_ids": [t.id for t in involved_tasks],
                        "departments_involved": depts_inv,
                        "handoff_history": [_compact_history_event(h, users_map) for h in t_hist[-6:]],
                        "reason_key": "coord.intel.loop.dependency_block_bottleneck",
                        "recommended_action_key": "coord.intel.rec.dependency_resolution",
                        "auto_action_taken": False,
                    }

    # 5. Complaint-level repeated hand-offs across >= 2 departments (>= 3 reassignments without completion).
    distinct_handoff_depts = set(complaint_dept_seq)
    any_task_done = any(t.status == "completed" for t in tasks)
    if (
        len(complaint_handoffs) >= 3
        and len(distinct_handoff_depts) >= 2
        and not any_task_done
        and not any(v["loop_type"] == "ping_pong_department_handoff" for v in loops.values())
    ):
        key = f"repeated_department_handoff:{c.id}:complaint"
        loops[key] = {
            "dedup_key": key,
            "loop_detected": True,
            "loop_type": "repeated_department_handoff",
            "severity": "medium",
            "ref": cref,
            "complaint_id": c.id,
            "task_ids": sorted({h.task_id for h in complaint_handoffs}),
            "departments_involved": sorted(distinct_handoff_depts),
            "handoff_history": [_compact_history_event(h, users_map) for h in complaint_handoffs[-8:]],
            "reason_key": "coord.intel.loop.repeated_department_handoff",
            "recommended_action_key": "coord.intel.rec.reassignment_review",
            "auto_action_taken": False,
        }

    return sorted(loops.values(), key=lambda x: (0 if x["severity"] == "high" else 1, x["dedup_key"]))


def _build_recommendations(
    loops: list[dict[str, Any]],
    overdue_tasks: list[dict[str, Any]],
    at_risk_tasks: list[dict[str, Any]],
    blocked_tasks: list[dict[str, Any]],
    stalled_complaints: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    recs: dict[str, dict[str, Any]] = {}

    for lp in loops:
        rec_type = lp["recommended_action_key"].split(".")[-1]
        key = f"rec:{rec_type}:{lp['ref']}:{lp['dedup_key']}"
        recs[key] = {
            "dedup_key": key,
            "type": rec_type,
            "severity": lp["severity"],
            "ref": lp["ref"],
            "departments_involved": lp["departments_involved"],
            "task_ids": lp["task_ids"],
            "reason_key": lp["reason_key"],
            "recommended_action_key": lp["recommended_action_key"],
            "supporting_history": lp["handoff_history"],
            "requires_admin_approval": True,
            "auto_executed": False,
        }

    for t in overdue_tasks:
        key = f"rec:department_escalation:{t['ref']}:task-{t['task_id']}"
        recs.setdefault(key, {
            "dedup_key": key,
            "type": "department_escalation",
            "severity": "high",
            "ref": t["ref"],
            "departments_involved": [t["department"]],
            "task_ids": [t["task_id"]],
            "reason_key": "coord.intel.reason.overdue_sla",
            "recommended_action_key": "coord.intel.rec.department_escalation",
            "supporting_history": [{"task_id": t["task_id"], "status": t["status"], "sla_due": t["sla_due"]}],
            "requires_admin_approval": True,
            "auto_executed": False,
        })

    for t in blocked_tasks:
        key = f"rec:dependency_resolution:{t['ref']}:task-{t['task_id']}"
        if not any(t["task_id"] in r["task_ids"] and r["type"] == "dependency_resolution" for r in recs.values()):
            recs[key] = {
                "dedup_key": key,
                "type": "dependency_resolution",
                "severity": "medium",
                "ref": t["ref"],
                "departments_involved": [t["department"]],
                "task_ids": [t["task_id"]],
                "reason_key": "coord.intel.reason.blocked_task",
                "recommended_action_key": "coord.intel.rec.dependency_resolution",
                "supporting_history": [{"task_id": t["task_id"], "depends_on": t["depends_on_task_ids"]}],
                "requires_admin_approval": True,
                "auto_executed": False,
            }

    for s in stalled_complaints:
        key = f"rec:reassignment_review:{s['ref']}:stalled"
        recs.setdefault(key, {
            "dedup_key": key,
            "type": "reassignment_review",
            "severity": "medium",
            "ref": s["ref"],
            "departments_involved": s["departments"],
            "task_ids": s["task_ids"],
            "reason_key": "coord.intel.reason.stalled_waiting",
            "recommended_action_key": "coord.intel.rec.reassignment_review",
            "supporting_history": [{"hours_waiting": s["hours_waiting"]}],
            "requires_admin_approval": True,
            "auto_executed": False,
        })

    for t in at_risk_tasks:
        key = f"rec:department_escalation:{t['ref']}:atrisk-{t['task_id']}"
        recs.setdefault(key, {
            "dedup_key": key,
            "type": "department_escalation",
            "severity": "medium",
            "ref": t["ref"],
            "departments_involved": [t["department"]],
            "task_ids": [t["task_id"]],
            "reason_key": "coord.intel.reason.approaching_sla",
            "recommended_action_key": "coord.intel.rec.department_escalation",
            "supporting_history": [{"task_id": t["task_id"], "sla_elapsed_pct": round((t["elapsed_pct"] or 0) * 100)}],
            "requires_admin_approval": True,
            "auto_executed": False,
        })

    return sorted(recs.values(), key=lambda r: (0 if r["severity"] == "high" else 1, r["ref"], r["type"], r["dedup_key"]))


def monitor_coordination(
    db: Session,
    *,
    complaint_id: int | None = None,
    ref_now: datetime | None = None,
) -> dict[str, Any]:
    """Compute complete coordination intelligence (excludes unreviewed sensitive complaints)."""
    ts = ref_now or now()
    dept_sla = coordination.valid_departments(db)

    eligible_filter = or_(
        Complaint.sensitive.is_(False),
        Complaint.sensitive.is_(None),
        Complaint.human_reviewed.is_(True),
    )
    cq = db.query(Complaint).filter(eligible_filter)
    if complaint_id is not None:
        cq = cq.filter(Complaint.id == complaint_id)
    complaints = cq.order_by(Complaint.id.desc()).all()
    if not complaints:
        return _empty_result()

    c_ids = [c.id for c in complaints]
    tasks = (
        db.query(DepartmentTask)
        .filter(DepartmentTask.complaint_id.in_(c_ids))
        .order_by(DepartmentTask.id.asc())
        .all()
    )
    if not tasks:
        return _empty_result()

    t_ids = [t.id for t in tasks]
    history = (
        db.query(DepartmentTaskHistory)
        .filter(DepartmentTaskHistory.complaint_id.in_(c_ids))
        .order_by(DepartmentTaskHistory.at.asc(), DepartmentTaskHistory.id.asc())
        .all()
    )
    deps = (
        db.query(DepartmentTaskDependency)
        .filter(DepartmentTaskDependency.task_id.in_(t_ids))
        .all()
    )
    users_map = {u.id: u for u in db.query(User).all()}

    tasks_by_c: dict[int, list[DepartmentTask]] = defaultdict(list)
    for t in tasks:
        tasks_by_c[t.complaint_id].append(t)
    hist_by_c: dict[int, list[DepartmentTaskHistory]] = defaultdict(list)
    for h in history:
        hist_by_c[h.complaint_id].append(h)
    dep_map: dict[int, list[int]] = defaultdict(list)
    for d in deps:
        dep_map[d.task_id].append(d.depends_on_task_id)
    task_map = {t.id: t for t in tasks}

    all_loops: list[dict[str, Any]] = []
    overdue_tasks: dict[str, dict[str, Any]] = {}
    at_risk_tasks: dict[str, dict[str, Any]] = {}
    blocked_tasks: dict[str, dict[str, Any]] = {}
    stalled_complaints: dict[str, dict[str, Any]] = {}
    dept_pressure: dict[str, int] = defaultdict(int)

    for c in complaints:
        c_tasks = tasks_by_c.get(c.id, [])
        if not c_tasks:
            continue
        c_hist = hist_by_c.get(c.id, [])
        c_deps = [d for d in deps if d.task_id in {t.id for t in c_tasks}]
        cref = ref(c)

        all_loops.extend(detect_complaint_loops(
            db, c, tasks=c_tasks, history=c_hist, deps=c_deps, users_map=users_map, ref_now=ts
        ))

        active_tasks = [t for t in c_tasks if t.status not in ("completed", "cancelled")]
        for t in active_tasks:
            state, elapsed = _sla_state(t, ts)
            incomplete_deps = [
                did for did in dep_map.get(t.id, [])
                if did in task_map and task_map[did].status not in ("completed", "cancelled")
            ]
            item = {
                "dedup_key": f"task:{state}:{t.id}",
                "task_id": t.id,
                "ref": cref,
                "complaint_id": c.id,
                "department": t.department,
                "role": t.role,
                "status": t.status,
                "sla_due": t.sla_due,
                "elapsed_pct": elapsed,
                "depends_on_task_ids": incomplete_deps,
            }
            if state == "overdue":
                overdue_tasks[item["dedup_key"]] = item
                dept_pressure[t.department] += 1
            elif state == "at_risk":
                at_risk_tasks[item["dedup_key"]] = item
            if t.status == "blocked" or incomplete_deps:
                bkey = f"task:blocked:{t.id}"
                blocked_tasks[bkey] = {**item, "dedup_key": bkey}
                if t.status == "blocked":
                    dept_pressure[t.department] += 1

        # Stalled complaint check: active pending/assigned tasks waiting too long vs policy SLA.
        waiting_tasks = [t for t in active_tasks if t.status in ("pending", "assigned")]
        if waiting_tasks:
            last_event = max((h.at for h in c_hist if h.at is not None), default=None)
            oldest_created = min((t.created_at for t in waiting_tasks if t.created_at is not None), default=None)
            since = last_event or oldest_created
            if since is not None:
                hours_waiting = max(0.0, (ts - since).total_seconds() / 3600.0)
                min_policy_sla = min(dept_sla.get(t.department, 48) for t in waiting_tasks)
                threshold = min(STALLED_MAX_HOURS, max(1.0, min_policy_sla * 0.5))
                if hours_waiting >= threshold:
                    skey = f"stalled:{c.id}"
                    stalled_complaints[skey] = {
                        "dedup_key": skey,
                        "ref": cref,
                        "complaint_id": c.id,
                        "departments": sorted({t.department for t in waiting_tasks}),
                        "task_ids": [t.id for t in waiting_tasks],
                        "hours_waiting": round(hours_waiting, 1),
                        "threshold_hours": round(threshold, 1),
                    }

    bottlenecks = [
        {"department": dept, "pressure_count": cnt}
        for dept, cnt in sorted(dept_pressure.items(), key=lambda pair: (-pair[1], pair[0]))
        if cnt >= 2
    ]

    overdue_list = sorted(overdue_tasks.values(), key=lambda x: (x["ref"], x["task_id"]))
    at_risk_list = sorted(at_risk_tasks.values(), key=lambda x: (x["ref"], x["task_id"]))
    blocked_list = sorted(blocked_tasks.values(), key=lambda x: (x["ref"], x["task_id"]))
    stalled_list = sorted(stalled_complaints.values(), key=lambda x: (-x["hours_waiting"], x["ref"]))
    recommendations = _build_recommendations(all_loops, overdue_list, at_risk_list, blocked_list, stalled_list)

    recent_decisions = [
        {
            "id": a.id,
            "actor": a.actor,
            "target": a.target,
            "detail": a.detail,
            "at": a.at,
        }
        for a in db.query(Audit).filter_by(action="coord_intel_decision").order_by(Audit.id.desc()).limit(25).all()
    ]

    return {
        "summary": {
            "active_loops": len(all_loops),
            "overdue_tasks": len(overdue_list),
            "at_risk_tasks": len(at_risk_list),
            "blocked_tasks": len(blocked_list),
            "stalled_complaints": len(stalled_list),
            "bottlenecks": len(bottlenecks),
            "recommendations": len(recommendations),
        },
        "loops": all_loops,
        "overdue_tasks": overdue_list,
        "at_risk_tasks": at_risk_list,
        "blocked_tasks": blocked_list,
        "stalled_complaints": stalled_list,
        "bottlenecks": bottlenecks,
        "recommendations": recommendations,
        "recent_decisions": recent_decisions,
    }


def officer_task_alert(db: Session, task: DepartmentTask, ref_now: datetime | None = None) -> dict[str, Any]:
    """Minimal officer-scoped alert for their OWN assigned task (zero confidential admin recs)."""
    ts = ref_now or now()
    sla_status, elapsed = _sla_state(task, ts)
    incomplete_deps = coordination._incomplete_dependencies(db, task.id)
    return {
        "task_id": task.id,
        "sla_status": sla_status,
        "elapsed_pct": elapsed,
        "blocked_by_task_ids": incomplete_deps,
    }


def _empty_result() -> dict[str, Any]:
    return {
        "summary": {
            "active_loops": 0,
            "overdue_tasks": 0,
            "at_risk_tasks": 0,
            "blocked_tasks": 0,
            "stalled_complaints": 0,
            "bottlenecks": 0,
            "recommendations": 0,
        },
        "loops": [],
        "overdue_tasks": [],
        "at_risk_tasks": [],
        "blocked_tasks": [],
        "stalled_complaints": [],
        "bottlenecks": [],
        "recommendations": [],
        "recent_decisions": [],
    }
