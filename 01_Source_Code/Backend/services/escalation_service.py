"""Extensions 1 & 7: Executable policy escalation tiers & resolution-cycle SLA management.

Guarantees:
- Original complaint `created_at`, `sla_due`, ID, evidence, and Truth snapshots are NEVER overwritten.
- Reopening creates a separate `sla_cycles` record and updates `cycle_sla_due` without resetting
  original case age or erasing historical SLA deadlines.
- Repeated reopens at/above `repeat_reopen_threshold` emit a supervisor review recommendation.
- Policy `escalation_tiers` execute deterministically and idempotently (unique `dedup_key`).
- Existing complaints honor their captured `policy_snapshot` (or bound `policy_version_id`);
  unpinned complaints resolve the currently active effective policy (respecting future `effective_from`).
- Invalid/malformed escalation tier config is skipped safely without crashing.
- Missing target roles (`supervisor`, `senior_officer`) are explicitly recorded (`missing_role=True`)
  and safely escalated to active `admin` fallback notifications.
- Never auto-closes or falsely resolves any complaint.
"""
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    Complaint,
    EscalationEvent,
    Notification,
    PolicyVersion,
    Setting,
    SlaCycle,
    StatusHistory,
    User,
    now,
)
from security import audit
from services import policy_service
from services.workflow import effective_sla, ref

DEFAULT_REPEAT_REOPEN_THRESHOLD = 2
MIN_REPEAT_REOPEN_THRESHOLD = 1
MAX_REPEAT_REOPEN_THRESHOLD = 20

VALID_TIER_ROLES = frozenset({"officer", "verifier", "admin", "supervisor", "senior_officer"})
SENIOR_ROLES = frozenset({"senior_officer", "admin"})


def get_escalation_config(db: Session) -> dict[str, Any]:
    row = db.get(Setting, "escalation_config")
    raw = row.value if row and isinstance(row.value, dict) else {}
    thr = raw.get("repeat_reopen_threshold", DEFAULT_REPEAT_REOPEN_THRESHOLD)
    if isinstance(thr, bool) or not isinstance(thr, int) or not (MIN_REPEAT_REOPEN_THRESHOLD <= thr <= MAX_REPEAT_REOPEN_THRESHOLD):
        thr = DEFAULT_REPEAT_REOPEN_THRESHOLD
    return {"repeat_reopen_threshold": thr}


def set_escalation_config(db: Session, *, repeat_reopen_threshold: int, admin_login: str) -> dict[str, Any]:
    if (
        isinstance(repeat_reopen_threshold, bool)
        or not isinstance(repeat_reopen_threshold, int)
        or not (MIN_REPEAT_REOPEN_THRESHOLD <= repeat_reopen_threshold <= MAX_REPEAT_REOPEN_THRESHOLD)
    ):
        raise HTTPException(422, "invalid_settings")
    cfg = {"repeat_reopen_threshold": repeat_reopen_threshold}
    db.merge(Setting(key="escalation_config", value=cfg))
    audit(db, admin_login, "escalation_config_updated", "escalation_config", **cfg)
    db.commit()
    return cfg


def sanitize_escalation_tiers(raw_tiers: Any) -> list[dict[str, Any]]:
    """Return validated, monotonically ordered escalation tiers, safely skipping malformed entries."""
    if not isinstance(raw_tiers, list):
        return []
    valid: list[dict[str, Any]] = []
    seen_pcts: set[int] = set()
    for idx, tier in enumerate(raw_tiers):
        if not isinstance(tier, dict):
            continue
        pct = tier.get("after_pct")
        role = tier.get("target_role")
        action = tier.get("action")
        if isinstance(pct, bool) or not isinstance(pct, int) or not (1 <= pct <= 200):
            continue
        if not isinstance(role, str) or role.strip() not in VALID_TIER_ROLES:
            continue
        if not isinstance(action, str) or not action.strip():
            continue
        if pct in seen_pcts:
            continue
        seen_pcts.add(pct)
        valid.append({
            "index": idx,
            "after_pct": pct,
            "target_role": role.strip(),
            "action": action.strip()[:120],
        })
    valid.sort(key=lambda t: t["after_pct"])
    return valid


def resolve_complaint_escalation_tiers(db: Session, c: Complaint, *, at: datetime | None = None) -> tuple[list[dict[str, Any]], int | None]:
    """Resolve effective escalation tiers for a complaint, preserving historical snapshots."""
    snap = c.policy_snapshot if isinstance(c.policy_snapshot, dict) else {}
    if "escalation_tiers" in snap:
        return sanitize_escalation_tiers(snap.get("escalation_tiers")), c.policy_version_id

    cat = c.category or "other"
    if c.policy_version_id is not None:
        pv = db.get(PolicyVersion, c.policy_version_id)
        if pv is not None and isinstance(pv.policy_document, dict):
            cats = pv.policy_document.get("categories")
            if isinstance(cats, dict) and isinstance(cats.get(cat), dict):
                return sanitize_escalation_tiers(cats[cat].get("escalation_tiers")), pv.id
        return [], c.policy_version_id

    active = policy_service.get_active_policy(db, at=at)
    if active is not None and isinstance(active.policy_document, dict):
        cats = active.policy_document.get("categories")
        if isinstance(cats, dict) and isinstance(cats.get(cat), dict):
            return sanitize_escalation_tiers(cats[cat].get("escalation_tiers")), active.id
    return [], None


def current_cycle_window(db: Session, c: Complaint) -> tuple[int, datetime | None, datetime | None]:
    """Return (cycle_number, cycle_opened_at, cycle_sla_due) without mutating original SLA fields."""
    cycle_num = int(c.active_cycle_number or 1)
    if c.cycle_sla_due is not None:
        row = db.query(SlaCycle).filter_by(complaint_id=c.id, cycle_number=cycle_num).first()
        if row is not None:
            return cycle_num, row.opened_at, row.sla_due
        reopen_hist = (
            db.query(StatusHistory)
            .filter_by(complaint_id=c.id, new="Reopened")
            .order_by(StatusHistory.id.desc())
            .first()
        )
        return cycle_num, (reopen_hist.at if reopen_hist else c.created_at), c.cycle_sla_due
    return cycle_num, c.created_at, c.sla_due


def cycle_sla_snapshot(c: Complaint) -> dict[str, Any]:
    """Pure, no-DB active-cycle SLA computation for staff views and redaction helpers."""
    ref_dt = now()
    end_dt = c.resolved_at or ref_dt
    cycle_num = int(c.active_cycle_number or 1)
    eff_due = c.cycle_sla_due or c.sla_due
    if c.cycle_sla_due is not None:
        # Derive active-cycle total length from the complaint's captured SLA snapshot (never old expired sla_due).
        snap = c.policy_snapshot if isinstance(c.policy_snapshot, dict) else {}
        snap_hours = snap.get("sla_hours")
        if isinstance(snap_hours, int) and not isinstance(snap_hours, bool) and snap_hours > 0:
            total = snap_hours * 3600.0
        elif c.sla_due and c.created_at and c.sla_due > c.created_at:
            total = (c.sla_due - c.created_at).total_seconds()
        else:
            total = 0.0
    else:
        total = (c.sla_due - c.created_at).total_seconds() if (c.sla_due and c.created_at) else 0.0

    left = (eff_due - end_dt) if eff_due else None
    used = (1 - left.total_seconds() / total) if (left is not None and total > 0) else 0.0
    return {
        "active_cycle_number": cycle_num,
        "original_sla_due": c.sla_due,
        "cycle_sla_due": c.cycle_sla_due,
        "sla_hours_left": round(left / timedelta(hours=1), 1) if left is not None else None,
        "breach_risk": "breached" if used >= 1 else "high" if used >= 0.75 else "low",
    }


def _emit_escalation_event(
    db: Session,
    c: Complaint,
    *,
    cycle_number: int,
    dedup_key: str,
    trigger_type: str,
    target_role: str,
    action: str,
    reason: str,
    actor: str,
    ts: datetime,
    tier_index: int | None = None,
    after_pct: int | None = None,
    policy_version_id: int | None = None,
    deadline_at: datetime | None = None,
    status: str = "open",
    dry_run: bool = False,
) -> EscalationEvent | None:
    if db.query(EscalationEvent.id).filter_by(dedup_key=dedup_key).first() is not None:
        return None

    case_age = round(max(0.0, (ts - c.created_at).total_seconds() / 3600.0), 1) if c.created_at else None
    recipient_ids: list[int] = []
    missing_role = False

    if target_role == "officer":
        if c.officer_id is not None:
            u = db.get(User, c.officer_id)
            if u and u.active:
                recipient_ids = [u.id]
        if not recipient_ids:
            missing_role = True
            recipient_ids = [u.id for u in db.query(User).filter_by(role="admin", active=True)]
    else:
        matched = [u.id for u in db.query(User).filter_by(role=target_role, active=True)]
        if matched:
            recipient_ids = matched
        else:
            missing_role = True
            recipient_ids = [u.id for u in db.query(User).filter_by(role="admin", active=True)]

    ev = EscalationEvent(
        complaint_id=c.id,
        cycle_number=cycle_number,
        dedup_key=dedup_key,
        trigger_type=trigger_type,
        tier_index=tier_index,
        after_pct=after_pct,
        target_role=target_role,
        action=action,
        policy_version_id=policy_version_id,
        previous_owner_id=c.officer_id,
        deadline_at=deadline_at,
        case_age_hours=case_age,
        status=status,
        reason=reason,
        missing_role=missing_role,
        created_by=actor,
        created_at=ts,
    )
    if dry_run:
        return ev

    try:
        with db.begin_nested():
            db.add(ev)
            db.flush()
    except IntegrityError:
        return None

    notif_key = (
        "n_supervisor_review" if trigger_type == "repeat_reopen"
        else "n_escalation_intervention" if trigger_type == "senior_deadline_missed"
        else "n_sla_escalated"
    )
    for uid in dict.fromkeys(recipient_ids):
        db.add(Notification(user_id=uid, key=notif_key, ref=ref(c)))

    # Privacy-safe audit entry (NO raw description, phone, address, or citizen PII).
    audit(
        db,
        actor,
        "escalation_triggered",
        ref(c),
        trigger_type=trigger_type,
        cycle_number=cycle_number,
        target_role=target_role,
        tier_action=action,
        after_pct=after_pct,
        missing_role=missing_role,
        policy_version_id=policy_version_id,
        case_age_hours=case_age,
        status=status,
    )
    if trigger_type in ("sla_tier", "repeat_reopen", "senior_deadline_missed"):
        from services import severity_engine
        severity_engine.assess_and_record(db, c, trigger="escalation", actor=actor)
    return ev


def record_reopen_cycle(
    db: Session,
    c: Complaint,
    *,
    reason: str,
    actor: str,
    reopened_at: datetime | None = None,
) -> dict[str, Any]:
    """Open a fresh resolution-cycle SLA deadline while preserving original submission & SLA history."""
    ts = reopened_at or now()
    existing_max = db.query(func.max(SlaCycle.cycle_number)).filter_by(complaint_id=c.id).scalar()
    prev_cycle = int(existing_max or c.active_cycle_number or 1)

    # Ensure cycle 1 row exists capturing original created_at & sla_due untouched.
    cycle1 = db.query(SlaCycle).filter_by(complaint_id=c.id, cycle_number=1).first()
    if cycle1 is None:
        cycle1 = SlaCycle(
            complaint_id=c.id,
            cycle_number=1,
            opened_at=c.created_at or ts,
            sla_due=c.sla_due,
            closed_at=ts if prev_cycle == 1 else None,
            source="initial",
        )
        db.add(cycle1)
    elif prev_cycle == 1 and cycle1.closed_at is None:
        cycle1.closed_at = ts

    if prev_cycle > 1:
        prev_row = db.query(SlaCycle).filter_by(complaint_id=c.id, cycle_number=prev_cycle).first()
        if prev_row is not None and prev_row.closed_at is None:
            prev_row.closed_at = ts

    new_cycle_num = prev_cycle + 1
    snap = c.policy_snapshot if isinstance(c.policy_snapshot, dict) else {}
    snap_sla = snap.get("sla_hours")
    if isinstance(snap_sla, int) and not isinstance(snap_sla, bool) and 1 <= snap_sla <= 2160:
        cycle_hours = snap_sla
    else:
        cycle_hours = effective_sla(db, c.category or "other")
    new_due = ts + timedelta(hours=cycle_hours)

    db.add(SlaCycle(
        complaint_id=c.id,
        cycle_number=new_cycle_num,
        opened_at=ts,
        sla_due=new_due,
        reopen_reason=reason,
        source="reopen",
    ))
    c.active_cycle_number = new_cycle_num
    c.cycle_sla_due = new_due  # original c.sla_due & c.created_at remain strictly untouched!
    db.flush()

    audit(
        db,
        actor,
        "reopen_cycle_started",
        ref(c),
        cycle_number=new_cycle_num,
        reopen_count=int(c.reopen_count or 0),
        cycle_sla_hours=cycle_hours,
        original_sla_preserved=True,
    )

    # Configurable repeat-reopen threshold -> supervisor review recommendation (never auto-close).
    cfg = get_escalation_config(db)
    reopen_total = int(c.reopen_count or 0)
    rec_ev = None
    if reopen_total >= cfg["repeat_reopen_threshold"]:
        rec_ev = _emit_escalation_event(
            db,
            c,
            cycle_number=new_cycle_num,
            dedup_key=f"repeat_reopen:{c.id}:count{reopen_total}",
            trigger_type="repeat_reopen",
            target_role="supervisor",
            action="supervisor_review_recommended",
            reason=f"Repeated reopen count ({reopen_total}) reached threshold ({cfg['repeat_reopen_threshold']}). Human supervisor review recommended.",
            actor="system",
            ts=ts,
            policy_version_id=c.policy_version_id,
            deadline_at=new_due,
            status="open",
        )
    return {
        "cycle_number": new_cycle_num,
        "cycle_sla_due": new_due,
        "original_sla_due": c.sla_due,
        "supervisor_review_recommended": rec_ev is not None,
    }


def evaluate_and_execute_escalations(
    db: Session,
    *,
    actor: str,
    at: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Evaluate active complaints against effective escalation tiers & repeat-reopen thresholds.

    Idempotent: re-running with the same state creates zero duplicate escalations.
    Never modifies complaint status, created_at, sla_due, or officer_id.
    """
    ts = at or now()
    cfg = get_escalation_config(db)
    open_rows = (
        db.query(Complaint)
        .filter(Complaint.status != "Resolved")
        .order_by(Complaint.id.asc())
        .all()
    )
    created: list[dict[str, Any]] = []
    skipped_existing = 0

    for c in open_rows:
        # Unreviewed sensitive complaints stay gated behind Admin human review.
        if c.sensitive and c.human_reviewed is not True:
            continue

        cycle_num, opened_at, due_at = current_cycle_window(db, c)
        reopen_total = int(c.reopen_count or 0)

        # 1) Repeat-reopen recommendation check (backstop for rows reopened before threshold changes).
        if reopen_total >= cfg["repeat_reopen_threshold"]:
            dkey = f"repeat_reopen:{c.id}:count{reopen_total}"
            ev = _emit_escalation_event(
                db, c,
                cycle_number=cycle_num,
                dedup_key=dkey,
                trigger_type="repeat_reopen",
                target_role="supervisor",
                action="supervisor_review_recommended",
                reason=f"Repeated reopen count ({reopen_total}) reached threshold ({cfg['repeat_reopen_threshold']}).",
                actor=actor,
                ts=ts,
                policy_version_id=c.policy_version_id,
                deadline_at=due_at,
                status="open",
                dry_run=dry_run,
            )
            if ev is not None:
                created.append(_serialize_event(ev, c))
            else:
                skipped_existing += 1

        # 2) Executable policy escalation_tiers check.
        if opened_at is None or due_at is None or due_at <= opened_at:
            continue
        total_sec = (due_at - opened_at).total_seconds()
        elapsed_pct = max(0.0, (ts - opened_at).total_seconds() / total_sec * 100.0)
        tiers, pol_ver_id = resolve_complaint_escalation_tiers(db, c, at=ts)
        if not tiers:
            continue

        for tier in tiers:
            if elapsed_pct < tier["after_pct"]:
                continue
            dkey = f"sla:{c.id}:c{cycle_num}:t{tier['index']}:{tier['after_pct']}:{tier['target_role']}"
            ev = _emit_escalation_event(
                db, c,
                cycle_number=cycle_num,
                dedup_key=dkey,
                trigger_type="sla_tier",
                tier_index=tier["index"],
                after_pct=tier["after_pct"],
                target_role=tier["target_role"],
                action=tier["action"],
                reason=f"Active cycle {cycle_num} reached {round(elapsed_pct, 1)}% of SLA (tier threshold {tier['after_pct']}%).",
                actor=actor,
                ts=ts,
                policy_version_id=pol_ver_id,
                deadline_at=due_at,
                status="open",
                dry_run=dry_run,
            )
            if ev is not None:
                created.append(_serialize_event(ev, c))
            else:
                skipped_existing += 1

        # 3) Senior deadline missed -> human intervention required (never auto-close).
        senior_tiers = [t for t in tiers if t["target_role"] in SENIOR_ROLES]
        top_senior = max(senior_tiers, key=lambda t: t["after_pct"]) if senior_tiers else None
        if top_senior is not None and elapsed_pct >= max(100, top_senior["after_pct"]):
            # Trigger intervention only once the senior tier's deadline window itself has expired (strictly past due_at & past tier).
            if ts > due_at and elapsed_pct > top_senior["after_pct"]:
                dkey = f"senior_missed:{c.id}:c{cycle_num}:t{top_senior['index']}"
                ev = _emit_escalation_event(
                    db, c,
                    cycle_number=cycle_num,
                    dedup_key=dkey,
                    trigger_type="senior_deadline_missed",
                    tier_index=top_senior["index"],
                    after_pct=top_senior["after_pct"],
                    target_role="admin",
                    action="human_intervention_required",
                    reason=(
                        f"Senior escalation deadline missed on cycle {cycle_num} "
                        f"({round(elapsed_pct, 1)}% elapsed). Human intervention required; complaint will not auto-close."
                    ),
                    actor=actor,
                    ts=ts,
                    policy_version_id=pol_ver_id,
                    deadline_at=due_at,
                    status="intervention_required",
                    dry_run=dry_run,
                )
                if ev is not None:
                    created.append(_serialize_event(ev, c))
                else:
                    skipped_existing += 1

    if not dry_run:
        audit(
            db,
            actor,
            "escalation_run_completed",
            "escalations",
            evaluated=len(open_rows),
            created_count=len(created),
            skipped_existing=skipped_existing,
        )
        db.commit()

    return {
        "dry_run": dry_run,
        "evaluated": len(open_rows),
        "created_count": len(created),
        "skipped_existing": skipped_existing,
        "events": created,
    }


def _serialize_event(ev: EscalationEvent, c: Complaint | None = None) -> dict[str, Any]:
    return {
        "id": ev.id,
        "complaint_id": ev.complaint_id,
        "ref": ref(c) if c is not None else f"GRV-{1000 + ev.complaint_id}",
        "cycle_number": ev.cycle_number,
        "trigger_type": ev.trigger_type,
        "tier_index": ev.tier_index,
        "after_pct": ev.after_pct,
        "target_role": ev.target_role,
        "action": ev.action,
        "policy_version_id": ev.policy_version_id,
        "previous_owner_id": ev.previous_owner_id,
        "deadline_at": ev.deadline_at,
        "case_age_hours": ev.case_age_hours,
        "status": ev.status,
        "reason": ev.reason,
        "missing_role": bool(ev.missing_role),
        "created_by": ev.created_by,
        "created_at": ev.created_at,
        "acknowledged_by": ev.acknowledged_by,
        "acknowledged_at": ev.acknowledged_at,
    }


def list_events(db: Session, *, complaint_id: int | None = None, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    q = db.query(EscalationEvent)
    if complaint_id is not None:
        q = q.filter_by(complaint_id=complaint_id)
    if status:
        q = q.filter_by(status=status)
    rows = q.order_by(EscalationEvent.id.desc()).limit(limit).all()
    return [_serialize_event(ev) for ev in rows]


def list_cycles(db: Session, complaint_id: int) -> list[dict[str, Any]]:
    rows = db.query(SlaCycle).filter_by(complaint_id=complaint_id).order_by(SlaCycle.cycle_number.asc()).all()
    return [
        {
            "cycle_number": r.cycle_number,
            "opened_at": r.opened_at,
            "sla_due": r.sla_due,
            "closed_at": r.closed_at,
            "reopen_reason": r.reopen_reason,
            "source": r.source,
        }
        for r in rows
    ]


def acknowledge_event(db: Session, event_id: int, *, admin_login: str, note: str = "") -> dict[str, Any]:
    ev = db.get(EscalationEvent, event_id)
    if not ev:
        raise HTTPException(404, "not_found")
    if ev.status == "acknowledged":
        return _serialize_event(ev)
    ev.status = "acknowledged"
    ev.acknowledged_by = admin_login
    ev.acknowledged_at = now()
    audit(
        db,
        admin_login,
        "escalation_acknowledged",
        f"GRV-{1000 + ev.complaint_id}",
        event_id=ev.id,
        trigger_type=ev.trigger_type,
        note_len=len(note.strip()),
    )
    db.commit()
    db.refresh(ev)
    return _serialize_event(ev)
