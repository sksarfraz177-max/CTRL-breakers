"""Task 4 – Phase 4: DB adapter & snapshot persistence for the Resolution Truth Engine.

Keeps `services/truth_engine.py` 100% pure (zero SQLAlchemy imports).
Guarantees:
- Never mutates Complaint status, quality, resolved_at, visible, or human_reviewed.
- Never stores PII, raw complaint/report/reopen text, private addresses, GPS coordinates,
  evidence file paths, or SHA-256 hashes inside TruthAssessment snapshots or Audit logs.
- Enforces strict officer isolation (`officer_id == user.id`) on pattern context.
- Resolves historical officer assignees and full `login_id` role map for separation of duties.
- Uses `with db.no_autoflush:` so read-only assessments and snapshots never prematurely flush
  unrelated pending writes inside outer atomic transactions.
"""
from sqlalchemy import or_
from sqlalchemy.orm import Session

from models import (
    CivicPattern,
    Complaint,
    ComplaintLink,
    Evidence,
    EvidenceDisposition,
    Feedback,
    GrievanceGroup,
    GrievanceGroupMember,
    Report,
    StatusHistory,
    TruthAssessment,
    User,
    now,
)
from services import civic_memory, truth_engine
from services.workflow import ref

_IN_CHUNK = 400


def _chunked(seq: list, size: int = _IN_CHUNK):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _load_complaint_records(db: Session, c: Complaint, include_pending: bool = False):
    ev_rows = db.query(Evidence).filter_by(complaint_id=c.id).order_by(Evidence.id.asc()).all()
    disp_rows = (
        db.query(EvidenceDisposition)
        .filter_by(complaint_id=c.id)
        .order_by(EvidenceDisposition.id.asc())
        .all()
    )
    reports = db.query(Report).filter_by(complaint_id=c.id).order_by(Report.id.asc()).all()
    history = db.query(StatusHistory).filter_by(complaint_id=c.id).order_by(StatusHistory.id.asc()).all()
    fb = db.query(Feedback).filter_by(complaint_id=c.id).first()

    if include_pending:
        ev_ids = {id(x) for x in ev_rows}
        disp_ids = {id(x) for x in disp_rows}
        rep_ids = {id(x) for x in reports}
        hist_ids = {id(x) for x in history}
        for obj in db.new:
            if isinstance(obj, Evidence) and obj.complaint_id == c.id and id(obj) not in ev_ids:
                ev_rows.append(obj)
            elif isinstance(obj, EvidenceDisposition) and obj.complaint_id == c.id and id(obj) not in disp_ids:
                disp_rows.append(obj)
            elif isinstance(obj, Report) and obj.complaint_id == c.id and id(obj) not in rep_ids:
                reports.append(obj)
            elif isinstance(obj, StatusHistory) and obj.complaint_id == c.id and id(obj) not in hist_ids:
                history.append(obj)
            elif isinstance(obj, Feedback) and obj.complaint_id == c.id and fb is None:
                fb = obj
    return ev_rows, disp_rows, reports, history, fb


def _load_roles_and_historical_officers(
    db: Session,
    c: Complaint,
    ev_rows: list[Evidence],
    reports: list[Report],
    history: list[StatusHistory],
) -> tuple[dict[int, dict], set[int]]:
    """Build {user_id: {'role': ..., 'login_id': ...}} and complete historical officer-side ID set."""
    uids: set[int] = set()
    assigned_logins: set[str] = set()
    hist_officers: set[int] = set()

    if isinstance(c.officer_id, int) and not isinstance(c.officer_id, bool):
        uids.add(c.officer_id)
        hist_officers.add(c.officer_id)

    for e in ev_rows:
        if isinstance(e.user_id, int) and not isinstance(e.user_id, bool):
            uids.add(e.user_id)
            if e.kind in ("before", "after"):
                hist_officers.add(e.user_id)

    for r in reports:
        if isinstance(r.user_id, int) and not isinstance(r.user_id, bool):
            uids.add(r.user_id)
            if r.kind == "progress":
                hist_officers.add(r.user_id)

    for h in history:
        if h.new == "Assigned" and isinstance(h.reason, str) and h.reason.strip():
            assigned_logins.add(h.reason.strip().upper())
        if h.new == "Verified" and isinstance(h.actor, str) and h.actor.strip():
            assigned_logins.add(h.actor.strip().upper())

    roles_map: dict[int, dict] = {}
    if uids:
        for chunk in _chunked(sorted(uids)):
            for u in db.query(User).filter(User.id.in_(chunk)).all():
                roles_map[u.id] = {"role": u.role, "login_id": u.login_id}

    if assigned_logins:
        for chunk in _chunked(sorted(assigned_logins)):
            for u in db.query(User).filter(User.login_id.in_(chunk)).all():
                roles_map[u.id] = {"role": u.role, "login_id": u.login_id}

    login_to_uid = {meta["login_id"].upper(): uid for uid, meta in roles_map.items()}
    for h in history:
        if h.new == "Assigned" and isinstance(h.reason, str):
            lid = h.reason.strip().upper()
            if lid in login_to_uid:
                hist_officers.add(login_to_uid[lid])

    return roles_map, hist_officers


def is_officer_side_user(db: Session, c: Complaint, user_id: int) -> bool:
    """True if user_id is the current officer, a historical assignee, or a before/after/progress actor."""
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return True  # fail closed
    if c.officer_id == user_id:
        return True
    with db.no_autoflush:
        ev_rows, _, reports, history, _ = _load_complaint_records(db, c, include_pending=False)
        _, hist_officers = _load_roles_and_historical_officers(db, c, ev_rows, reports, history)
    return user_id in hist_officers


def _load_safe_links(db: Session, c: Complaint, viewer: User | None) -> list[ComplaintLink]:
    links = db.query(ComplaintLink).filter_by(complaint_id=c.id).all()
    if not links:
        return []
    rel_ids = list({lnk.related_complaint_id for lnk in links})
    allowed_ids: set[int] = set()
    for chunk in _chunked(rel_ids):
        q = db.query(Complaint.id).filter(
            Complaint.id.in_(chunk),
            or_(
                Complaint.sensitive.is_(False),
                Complaint.sensitive.is_(None),
                Complaint.human_reviewed.is_(True),
            ),
        )
        if viewer is not None and viewer.role == "officer":
            q = q.filter(Complaint.officer_id == viewer.id)
        allowed_ids.update(cid for (cid,) in q.all())
    return [lnk for lnk in links if lnk.related_complaint_id in allowed_ids]


def _load_safe_pattern_summary(db: Session, c: Complaint, viewer: User | None) -> dict | None:
    """Return aggregate-only CivicPattern counts without leaking peer-officer data."""
    loc_key = civic_memory.build_location_key(c.area, c.ward, c.street, c.landmark, c.latitude, c.longitude)
    if loc_key == "unknown":
        return None
    cat = c.category or "other"
    sub = c.subcategory or "general"

    if viewer is not None and viewer.role == "officer":
        # Strict officer isolation: compute counts ONLY from complaints assigned to viewer.id.
        gps_anchors: dict[tuple[str, str], list[tuple[float, float, str]]] = {}
        members = []
        for batch in civic_memory._iter_eligible_complaints(db, category=cat, subcategory=sub):
            for row in batch:
                rk = civic_memory._assign_pattern_key(row, cat, sub, gps_anchors)
                if rk == loc_key and row.officer_id == viewer.id:
                    members.append(row)
        if not members:
            return None
        ref_dt = now()
        recurred = sum(1 for m in members if civic_memory._is_post_res_recurrence(m))
        reopened = sum(int(m.reopen_count or 0) for m in members)
        breached = sum(1 for m in members if civic_memory._complaint_is_breached(m, ref_dt))
        _, risk_level, _ = civic_memory.compute_heuristic_risk(len(members), recurred, reopened, breached, None, None)
        return {
            "complaint_count": len(members),
            "recurred_after_resolution_count": recurred,
            "reopen_count": reopened,
            "sla_breach_count": breached,
            "risk_level": risk_level,
        }

    p = db.query(CivicPattern).filter_by(location_key=loc_key, category=cat, subcategory=sub).first()
    if not p:
        return None
    return {
        "complaint_count": p.complaint_count,
        "recurred_after_resolution_count": p.recurred_after_resolution_count,
        "reopen_count": p.reopen_count,
        "sla_breach_count": p.sla_breach_count,
        "risk_level": p.risk_level,
    }


def _has_reused_sha_elsewhere(db: Session, c: Complaint, ev_rows: list[Evidence]) -> bool:
    shas = list({
        e.sha256 for e in ev_rows
        if e.kind == "after" and isinstance(e.sha256, str) and e.sha256
    })
    if not shas:
        return False
    for chunk in _chunked(shas):
        hit = (
            db.query(Evidence.id)
            .filter(Evidence.sha256.in_(chunk), Evidence.complaint_id != c.id)
            .first()
        )
        if hit is not None:
            return True
    return False


def _load_confirmed_community_context(
    db: Session,
    c: Complaint,
    history: list[StatusHistory],
) -> dict | None:
    """Return aggregate, privacy-safe context from CONFIRMED Community Voice groups only.

    Strictly excludes suggested, rejected, pending_review groups and unreviewed sensitive complaints.
    Never exposes phone numbers, raw GPS, hashes, evidence paths, or other citizens' PII.
    """
    mem = (
        db.query(GrievanceGroupMember)
        .filter(
            GrievanceGroupMember.complaint_id == c.id,
            GrievanceGroupMember.match_status.in_(("primary", "confirmed")),
        )
        .order_by(GrievanceGroupMember.id.desc())
        .first()
    )
    if not mem:
        return None
    group = db.get(GrievanceGroup, mem.group_id)
    if not group or group.status != "confirmed":
        return None

    confirmed_mems = (
        db.query(GrievanceGroupMember)
        .filter(
            GrievanceGroupMember.group_id == group.id,
            GrievanceGroupMember.match_status.in_(("primary", "confirmed")),
        )
        .all()
    )
    cids = sorted({m.complaint_id for m in confirmed_mems})
    if not cids:
        return None

    eligible_rows: list[Complaint] = []
    for chunk in _chunked(cids):
        rows = (
            db.query(Complaint)
            .filter(
                Complaint.id.in_(chunk),
                or_(
                    Complaint.sensitive.is_(False),
                    Complaint.sensitive.is_(None),
                    Complaint.human_reviewed.is_(True),
                ),
            )
            .all()
        )
        eligible_rows.extend(rows)
    if not eligible_rows:
        return None

    # Compute distinct citizen count without exposing any phone string.
    distinct_phones: set[str] = set()
    no_phone_count = 0
    for row in eligible_rows:
        if row.phone:
            distinct_phones.add(row.phone)
        else:
            no_phone_count += 1
    distinct_citizens = len(distinct_phones) + no_phone_count

    # Post-approval recurrence count: confirmed sibling complaints created at/after
    # this complaint entered Pending Admin Approval or Resolved.
    ref_times = [
        h.at for h in history
        if h.new in ("Pending Admin Approval", "Resolved") and h.at is not None
    ]
    if c.resolved_at is not None:
        ref_times.append(c.resolved_at)
    ref_dt = min(ref_times) if ref_times else None
    post_approval_reports = 0
    if ref_dt is not None:
        for row in eligible_rows:
            if row.id != c.id and row.created_at is not None and row.created_at >= ref_dt:
                post_approval_reports += 1

    return {
        "group_code": group.group_code,
        "group_status": "confirmed",
        "confirmed_member_count": len(eligible_rows),
        "distinct_confirmed_citizens": distinct_citizens,
        "post_approval_report_count": post_approval_reports,
        "context_only": True,
        "verified_physical_issue": False,
    }


def _unresolved_disposition_complaint_ids(db: Session, cids: list[int]) -> set[int]:
    """Return complaint IDs whose latest EvidenceDisposition on any evidence row is escalated/reinspection."""
    if not cids:
        return set()
    latest_by_ev: dict[int, tuple[int, str]] = {}
    for chunk in _chunked(cids):
        rows = (
            db.query(EvidenceDisposition)
            .filter(EvidenceDisposition.complaint_id.in_(chunk))
            .order_by(EvidenceDisposition.id.asc())
            .all()
        )
        for d in rows:
            latest_by_ev[d.evidence_id] = (d.complaint_id, d.disposition)
    return {
        cid
        for cid, disp in latest_by_ev.values()
        if disp in ("escalated_suspicious", "needs_reinspection")
    }


def assess_complaint(
    db: Session,
    c: Complaint,
    viewer: User | None = None,
    feedback_override=None,
    include_pending: bool = False,
) -> dict:
    """Read-only live Truth Assessment for one complaint (never mutates DB or flushes pending writes)."""
    with db.no_autoflush:
        if c.sensitive and c.human_reviewed is not True:
            return truth_engine.evaluate_resolution(c, assessed_at=now())

        ev_rows, disp_rows, reports, history, fb = _load_complaint_records(db, c, include_pending=include_pending)
        if feedback_override is not None:
            fb = feedback_override
        roles_map, hist_officers = _load_roles_and_historical_officers(db, c, ev_rows, reports, history)
        links = _load_safe_links(db, c, viewer)
        pattern_summary = _load_safe_pattern_summary(db, c, viewer)
        reused_elsewhere = _has_reused_sha_elsewhere(db, c, ev_rows)
        community_ctx = _load_confirmed_community_context(db, c, history)
        disp_payload = [
            {
                "evidence_id": d.evidence_id,
                "disposition": d.disposition,
                "at": d.at,
            }
            for d in disp_rows
        ]

        out = truth_engine.evaluate_resolution(
            complaint=c,
            evidence_rows=ev_rows,
            reports=reports,
            status_history=history,
            feedback_row=fb,
            user_roles_map=roles_map,
            historical_officer_ids=hist_officers,
            complaint_links=links,
            pattern_summary=pattern_summary,
            reused_sha_elsewhere=reused_elsewhere,
            dispositions=disp_payload,
            assessed_at=now(),
        )
        # Attach privacy-safe read-only context signals (never mutates status or priority).
        if isinstance(out.get("citizen_feedback_status"), dict):
            out["citizen_feedback_status"]["community_group_context"] = community_ctx
        out["severity_context"] = {
            "priority_level": str(c.urgency or "medium"),
            "context_only": True,
            "mutates_status_or_priority": False,
        }
        return out


def snapshot_history(db: Session, complaint_id: int, limit_rows: int = 10) -> list[dict]:
    rows = (
        db.query(TruthAssessment)
        .filter_by(complaint_id=complaint_id)
        .order_by(TruthAssessment.id.desc())
        .limit(limit_rows)
        .all()
    )
    return [
        {
            "id": r.id,
            "cycle_number": r.cycle_number,
            "trigger": r.trigger,
            "assessment_status": r.assessment_status,
            "basis_level": r.basis_level,
            "contradiction_codes": list(r.contradiction_codes or []),
            "recommended_action_key": r.recommended_action_key,
            "created_at": r.created_at,
        }
        for r in rows
    ]


def record_snapshot(
    db: Session,
    c: Complaint,
    trigger: str,
    actor: str = "system",
    feedback_override=None,
    use_savepoint: bool = False,
    write_audit: bool = True,
) -> TruthAssessment:
    """Append an immutable, privacy-safe TruthAssessment snapshot (caller commits)."""
    from security import audit

    out = assess_complaint(
        db,
        c,
        viewer=None,
        feedback_override=feedback_override,
        include_pending=True,
    )
    contradiction_codes = [x["code"] for x in (out.get("contradictions") or []) if isinstance(x, dict) and "code" in x]
    row = TruthAssessment(
        complaint_id=c.id,
        cycle_number=int(out.get("cycle_number") or 1),
        trigger=trigger,
        assessment_status=out["assessment_status"],
        basis_level=out["basis_level"],
        contradiction_codes=contradiction_codes,
        recommended_action_key=out.get("recommended_action_key"),
        snapshot=out,
        created_at=now(),
    )

    if use_savepoint:
        with db.begin_nested():
            db.add(row)
            if write_audit:
                audit(
                    db,
                    actor,
                    "truth_assessed",
                    ref(c),
                    trigger=trigger,
                    cycle_number=row.cycle_number,
                    assessment_status=row.assessment_status,
                    basis_level=row.basis_level,
                    contradiction_codes=contradiction_codes,
                )
    else:
        db.add(row)
        if write_audit:
            audit(
                db,
                actor,
                "truth_assessed",
                ref(c),
                trigger=trigger,
                cycle_number=row.cycle_number,
                assessment_status=row.assessment_status,
                basis_level=row.basis_level,
                contradiction_codes=contradiction_codes,
            )
    return row


def admin_summary(db: Session) -> dict:
    """Admin-only overview of latest TruthAssessment snapshot per eligible complaint."""
    eligible_rows = (
        db.query(Complaint.id, Complaint.status)
        .filter(
            or_(
                Complaint.sensitive.is_(False),
                Complaint.sensitive.is_(None),
                Complaint.human_reviewed.is_(True),
            )
        )
        .all()
    )
    eligible_ids = {cid for cid, _ in eligible_rows}
    pending_admin_ids = sorted(cid for cid, st in eligible_rows if st == "Pending Admin Approval")
    if not eligible_ids:
        return {
            "counts": {},
            "contradictory_refs": [],
            "total_assessed": 0,
            "pending_admin_approval_flagged": 0,
        }

    latest_by_cid: dict[int, TruthAssessment] = {}
    for chunk in _chunked(sorted(eligible_ids)):
        for ta in (
            db.query(TruthAssessment)
            .filter(TruthAssessment.complaint_id.in_(chunk))
            .order_by(TruthAssessment.id.asc())
            .all()
        ):
            latest_by_cid[ta.complaint_id] = ta

    unresolved_disp_ids = _unresolved_disposition_complaint_ids(db, pending_admin_ids)
    flagged_statuses = {"contradictory_needs_review", "partially_supported", "insufficient_evidence"}
    pending_admin_flagged = sum(
        1
        for cid in pending_admin_ids
        if cid in unresolved_disp_ids
        or (cid in latest_by_cid and latest_by_cid[cid].assessment_status in flagged_statuses)
    )

    counts: dict[str, int] = {}
    contradictory: list[dict] = []
    for cid, ta in sorted(latest_by_cid.items(), key=lambda kv: -kv[1].id):
        counts[ta.assessment_status] = counts.get(ta.assessment_status, 0) + 1
        if ta.assessment_status == "contradictory_needs_review" and len(contradictory) < 20:
            contradictory.append({
                "ref": f"GRV-{1000 + cid}",
                "cycle_number": ta.cycle_number,
                "basis_level": ta.basis_level,
                "contradiction_codes": list(ta.contradiction_codes or []),
                "assessed_at": ta.created_at,
            })

    return {
        "counts": counts,
        "contradictory_refs": contradictory,
        "total_assessed": len(latest_by_cid),
        "pending_admin_approval_flagged": pending_admin_flagged,
    }


def has_pending_escalation(db: Session, complaint_id: int) -> bool:
    """True when Admin escalated this complaint to human verification and no verifier review followed."""
    esc = (
        db.query(Report)
        .filter_by(complaint_id=complaint_id, kind="escalation", result="escalated_to_verifier")
        .order_by(Report.id.desc())
        .first()
    )
    if esc is None:
        return False
    later_review = (
        db.query(Report.id)
        .filter(
            Report.complaint_id == complaint_id,
            Report.kind.in_(("review", "inspection")),
            Report.user_id.is_not(None),
            Report.id > esc.id,
        )
        .first()
    )
    return later_review is None


def has_ever_been_escalated(db: Session, complaint_id: int) -> bool:
    """True if Admin has ever explicitly escalated this complaint to human verification."""
    return (
        db.query(Report.id)
        .filter_by(complaint_id=complaint_id, kind="escalation", result="escalated_to_verifier")
        .first()
        is not None
    )


def get_escalation_info(db: Session, complaint_id: int) -> dict | None:
    """Return latest Admin escalation metadata for UI/audit display."""
    esc = (
        db.query(Report)
        .filter_by(complaint_id=complaint_id, kind="escalation", result="escalated_to_verifier")
        .order_by(Report.id.desc())
        .first()
    )
    if esc is None:
        return None
    u = db.get(User, esc.user_id) if esc.user_id else None
    return {
        "pending": has_pending_escalation(db, complaint_id),
        "by": u.login_id if u else "admin",
        "reason": esc.text,
        "at": esc.at,
    }


def is_verifier_eligible_complaint(db: Session, c: Complaint) -> bool:
    """Independent Verification Officer may access ONLY sensitive or Admin-escalated complaints."""
    return bool(c.sensitive) or has_ever_been_escalated(db, c.id)


def has_current_cycle_human_verifier_approval(db: Session, c: Complaint) -> bool:
    """True if an independent human verifier approved the current resolution cycle.

    Strictly checks:
    - Report kind='review', result='approved'
    - Reviewer is an active/existing user with role == 'verifier'
    - Reviewer is NOT an officer-side user on this complaint
    - Report occurred after the latest escalation (if escalated) and latest rework/reopen/assign reset
    """
    reviews = (
        db.query(Report)
        .filter_by(complaint_id=c.id, kind="review", result="approved")
        .order_by(Report.id.desc())
        .all()
    )
    if not reviews:
        return False

    esc = (
        db.query(Report)
        .filter_by(complaint_id=c.id, kind="escalation", result="escalated_to_verifier")
        .order_by(Report.id.desc())
        .first()
    )
    last_reset = (
        db.query(StatusHistory)
        .filter(
            StatusHistory.complaint_id == c.id,
            StatusHistory.new.in_(("Assigned", "Reopened", "In Progress")),
        )
        .order_by(StatusHistory.id.desc())
        .first()
    )
    for r in reviews:
        if r.user_id is None:
            continue
        if esc is not None and r.id <= esc.id:
            continue
        if last_reset is not None and last_reset.at is not None and r.at is not None and r.at < last_reset.at:
            continue
        u = db.get(User, r.user_id)
        if not u or u.role != "verifier":
            continue
        if is_officer_side_user(db, c, u.id):
            continue
        return True
    return False


def get_latest_ai_verification(db: Session, complaint_id: int) -> dict | None:
    """Return latest structured AI-first verification assessment snapshot for a complaint."""
    ta = (
        db.query(TruthAssessment)
        .filter_by(complaint_id=complaint_id, trigger="ai_verification")
        .order_by(TruthAssessment.id.desc())
        .first()
    )
    if ta is None or not isinstance(ta.snapshot, dict):
        return None
    out = ta.snapshot.get("ai_verification")
    if isinstance(out, dict):
        return {**out, "snapshot_id": ta.id, "assessed_at": ta.created_at}
    return None


def run_ai_verification(db: Session, c: Complaint, actor: str = "ai_verifier") -> dict:
    """Execute AI-first verification using the existing Resolution Truth Engine.

    Persists an immutable TruthAssessment snapshot (`trigger='ai_verification'`),
    a privacy-safe `Report(kind='ai_verification')`, and an Audit record.
    NEVER modifies Complaint.status or resolves a complaint.
    """
    from security import audit

    row = record_snapshot(
        db,
        c,
        trigger="ai_verification",
        actor=actor,
        use_savepoint=False,
        write_audit=True,
    )
    outcome = truth_engine.build_ai_verification_outcome(
        row.snapshot or {},
        complaint_sensitive=bool(c.sensitive),
    )
    # Attach structured verdict inside the immutable snapshot JSON without storing PII/raw text/GPS.
    snap = dict(row.snapshot or {})
    snap["ai_verification"] = outcome
    row.snapshot = snap
    db.add(Report(
        complaint_id=c.id,
        user_id=None,
        kind="ai_verification",
        result=outcome["verdict"],
        text=outcome["summary"][:1000],
        at=now(),
    ))
    audit(
        db,
        actor,
        "ai_verification_completed",
        ref(c),
        verdict=outcome["verdict"],
        basis_level=outcome["basis_level"],
        hard_failures=outcome["hard_failures"],
        soft_warnings=outcome["soft_warnings"],
        can_auto_resolve=False,
    )
    return outcome


def assess_work_item_ai_verification(
    db: Session,
    *,
    wi,
    member_complaints: list[Complaint],
    ev_rows: list,
    resolution_text: str,
    cutoff_at,
    reused_sha_elsewhere: bool = False,
) -> dict:
    """Reuse pure truth_engine functions to evaluate a ConsolidatedWorkItem submission.

    Never duplicates verification rules, never mutates status, never claims GPS is verified.
    """
    from types import SimpleNamespace

    # Build a lightweight read-only complaint-like proxy from the work item & highest-urgency member.
    synth_complaint = SimpleNamespace(
        id=wi.id,
        category=wi.category or "other",
        subcategory=wi.subcategory or "general",
        sensitive=False,
        human_reviewed=True,
        created_at=wi.assigned_at or wi.created_at,
        resolved_at=None,
        reopen_count=0,
        status=wi.status,
        officer_id=wi.assigned_officer_id,
        ai_trace=None,
        latitude=next((c.latitude for c in member_complaints if c.latitude is not None), None),
        longitude=next((c.longitude for c in member_complaints if c.longitude is not None), None),
    )
    synth_reports = []
    if (resolution_text or "").strip():
        synth_reports.append(SimpleNamespace(
            kind="progress",
            text=resolution_text.strip(),
            user_id=wi.assigned_officer_id,
            at=now(),
            result=None,
        ))
    synth_history = []
    if cutoff_at is not None:
        synth_history.append(SimpleNamespace(
            previous="Pending Assignment",
            new="Assigned",
            actor="admin",
            reason="",
            at=cutoff_at,
        ))
    roles_map = {}
    if wi.assigned_officer_id:
        roles_map[wi.assigned_officer_id] = {"role": "officer", "login_id": "officer"}

    tr = truth_engine.evaluate_resolution(
        complaint=synth_complaint,
        evidence_rows=ev_rows,
        reports=synth_reports,
        status_history=synth_history,
        feedback_row=None,
        user_roles_map=roles_map,
        historical_officer_ids={wi.assigned_officer_id} if wi.assigned_officer_id else set(),
        complaint_links=[],
        pattern_summary=None,
        reused_sha_elsewhere=reused_sha_elsewhere,
        dispositions=[],
        assessed_at=now(),
    )
    outcome = truth_engine.build_ai_verification_outcome(tr, complaint_sensitive=False)
    outcome["ref"] = wi.work_item_code
    return outcome
