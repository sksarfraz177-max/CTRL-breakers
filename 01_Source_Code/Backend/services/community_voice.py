"""Community Voice Intelligence: Multi-Citizen Common Grievance Aggregation.

Reuses existing Civic Memory, GPS distance, multilingual asset/symptom extraction,
and text-similarity logic. Never deletes, merges, or overwrites individual citizen
complaints, GPS metadata, evidence, or independent verification records.

Matching safety guarantees:
- Never merges complaints solely because categories match.
- Never combines complaints from different locations solely because text is similar.
- Distinguishes active continuous issues (<= 14 days, unresolved) from resolved/recurring issues.
- Strictly excludes unreviewed sensitive complaints.
- High-confidence (>= 0.78) and medium-confidence (0.55..0.77) matches are suggested for
  human review; low-confidence (< 0.55) matches remain separate.
- Distinct citizen count is deduplicated by phone hash/value so repeat submissions from the
  same number never inflate priority signals.
- Report count is exposed strictly as an advisory factor (`is_sole_priority_factor=False`)
  and NEVER proves a physical issue has been verified (`verified_physical_issue=False`).
"""
import math
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from models import Complaint, GrievanceGroup, GrievanceGroupMember, User, now
from security import audit
from services import civic_memory, understanding
from services.agents import similarity
from services.workflow import ref

MAX_GROUP_GPS_METRES = 300.0
HIGH_CONFIDENCE_THRESHOLD = 0.78
MEDIUM_CONFIDENCE_THRESHOLD = 0.55
ACTIVE_GROUP_WINDOW_HOURS = civic_memory.ACTIVE_DUPLICATE_WINDOW_DAYS * 24.0


def _utc_naive(dt: datetime | None) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo is not None else dt


def _eligible_complaint_filter():
    return or_(
        Complaint.sensitive.is_(False),
        Complaint.sensitive.is_(None),
        Complaint.human_reviewed.is_(True),
    )


def _is_unreviewed_sensitive(c: Complaint) -> bool:
    return bool(c.sensitive and c.human_reviewed is not True)


def _extract_concepts(c: Complaint) -> tuple[str | None, list[str]]:
    """Reuse ai_trace understanding signals, falling back to offline multilingual extractors."""
    asset, syms = civic_memory._extract_trace_signals(c.ai_trace)
    desc = f"{c.title or ''} {c.description or ''}".strip()
    if not asset and desc:
        asset = understanding.extract_affected_asset(desc)
    if not syms and desc:
        syms = understanding.extract_symptoms(desc)
    return asset, list(dict.fromkeys(syms))


def classify_confidence(score: float) -> str:
    if score >= HIGH_CONFIDENCE_THRESHOLD:
        return "high"
    if score >= MEDIUM_CONFIDENCE_THRESHOLD:
        return "medium"
    return "low"


def evaluate_pair(new_c: Complaint, cand_c: Complaint) -> dict[str, Any] | None:
    """Evaluate whether two active complaints may belong to the same common grievance.

    Returns a structured match assessment dict with confidence band & explanation,
    or None when safety rules reject pairing.
    """
    if new_c.id == cand_c.id:
        return None
    if _is_unreviewed_sensitive(new_c) or _is_unreviewed_sensitive(cand_c):
        return None
    # Resolved / previously resolved complaints are recurrences or closed cases — not one continuous active issue.
    if cand_c.status == "Resolved" or cand_c.resolved_at is not None:
        return None
    if new_c.status == "Resolved":
        return None

    # 1. Category & subcategory safety checks (never merge on category alone; reject mismatched subcategories unless same asset).
    cat_new = new_c.category or "other"
    cat_cand = cand_c.category or "other"
    if cat_new != cat_cand or cat_new == "other":
        return None

    sub_new = new_c.subcategory or "general"
    sub_cand = cand_c.subcategory or "general"
    same_sub = (sub_new == sub_cand and sub_new != "general")
    asset_new, syms_new = _extract_concepts(new_c)
    asset_cand, syms_cand = _extract_concepts(cand_c)
    same_asset = bool(asset_new and asset_cand and asset_new == asset_cand)
    shared_syms = sorted(set(syms_new) & set(syms_cand))

    if sub_new != "general" and sub_cand != "general" and sub_new != sub_cand and not same_asset:
        return None

    # 2. Temporal window check (distinguish continuous active issue from separate reporting periods).
    t_new = _utc_naive(new_c.created_at) or now()
    t_cand = _utc_naive(cand_c.created_at) or t_new
    hours_apart = round(abs((t_new - t_cand).total_seconds()) / 3600.0, 2)
    if hours_apart > ACTIVE_GROUP_WINDOW_HOURS:
        return None

    # 3. Geographic distance & landmark/locality safety checks.
    dist_m = civic_memory.haversine_metres(new_c.latitude, new_c.longitude, cand_c.latitude, cand_c.longitude)
    has_both_gps = dist_m is not None
    if has_both_gps and dist_m > MAX_GROUP_GPS_METRES:
        # Hard block: never combine complaints from different physical locations merely because descriptions match.
        return None

    aa = civic_memory.normalize_place(new_c.area)
    ab = civic_memory.normalize_place(cand_c.area)
    sa = civic_memory.normalize_place(new_c.street)
    sb = civic_memory.normalize_place(cand_c.street)
    la = civic_memory.normalize_place(new_c.landmark)
    lb = civic_memory.normalize_place(cand_c.landmark)
    wa = civic_memory.normalize_place(new_c.ward)
    wb = civic_memory.normalize_place(cand_c.ward)

    if aa and ab and aa != ab and (not has_both_gps or dist_m > civic_memory.GPS_PROXIMITY_METRES):
        return None
    if wa and wb and wa != wb and (not has_both_gps or dist_m > civic_memory.GPS_PROXIMITY_METRES):
        return None

    reasons: list[str] = ["same_category"]
    loc_score = 0.0
    if has_both_gps and dist_m <= 50.0:
        loc_score = 0.45
        reasons.append("gps_within_50m")
    elif has_both_gps and dist_m <= civic_memory.GPS_PROXIMITY_METRES:
        loc_score = 0.40
        reasons.append("gps_within_150m")
    elif has_both_gps and dist_m <= MAX_GROUP_GPS_METRES:
        loc_score = 0.20
        reasons.append("gps_within_300m")

    same_landmark = bool(la and lb and la == lb)
    same_street = bool(sa and sb and sa == sb)
    same_ward = bool(wa and wb and wa == wb)
    same_area = bool(aa and ab and aa == ab)

    if same_landmark:
        reasons.append("same_landmark")
        loc_score = min(0.45, loc_score + (0.20 if has_both_gps else 0.30))
    if same_street:
        reasons.append("same_street")
        loc_score = min(0.45, loc_score + (0.12 if has_both_gps else 0.25))
    if same_ward:
        reasons.append("same_ward")
        loc_score = min(0.45, loc_score + 0.06)
    elif same_area:
        reasons.append("same_area")
        loc_score = min(0.45, loc_score + 0.06)

    # Require specific spatial/place anchor (area or ward alone never qualifies).
    has_specific_loc = (
        (has_both_gps and dist_m <= MAX_GROUP_GPS_METRES)
        or same_landmark
        or same_street
    )
    if not has_specific_loc or loc_score <= 0.0:
        return None

    # 4. Semantic / cross-lingual problem similarity score.
    prob_score = 0.0
    if same_sub:
        prob_score += 0.22
        reasons.append("same_subcategory")
    if same_asset:
        prob_score += 0.15
        reasons.append("same_asset")
    if shared_syms:
        prob_score += min(0.16, 0.08 * len(shared_syms))
        reasons.append("shared_symptoms")

    text_sim = similarity(new_c.description or "", cand_c.description or "")
    if text_sim >= 0.35:
        prob_score += min(0.15, text_sim * 0.25)
        reasons.append("similar_text")

    lang_new = (new_c.language or "en").lower()
    lang_cand = (cand_c.language or "en").lower()
    cross_lingual = lang_new != lang_cand
    if cross_lingual and (same_asset or shared_syms or same_sub):
        reasons.append("cross_lingual_match")
        # Give modest cross-lingual credit when structured concepts match despite different scripts.
        if same_asset and shared_syms:
            prob_score = min(0.45, prob_score + 0.08)

    prob_score = min(0.45, prob_score)
    # Require substantive problem match (never merge purely on location + category).
    if not (same_sub or same_asset or shared_syms or text_sim >= 0.45) or prob_score < 0.22:
        return None

    # 5. Time proximity score (max 0.10).
    if hours_apart <= 24.0:
        time_score = 0.10
        reasons.append("within_24h")
    elif hours_apart <= 72.0:
        time_score = 0.07
        reasons.append("within_72h")
    elif hours_apart <= 168.0:
        time_score = 0.04
        reasons.append("within_7d")
    else:
        time_score = 0.01
        reasons.append("within_14d")

    total = round(min(1.0, loc_score + prob_score + time_score), 2)
    level = classify_confidence(total)
    if level == "low":
        # Low-confidence matches strictly remain separate.
        return None

    return {
        "candidate_id": cand_c.id,
        "candidate_ref": ref(cand_c),
        "score": total,
        "confidence_level": level,
        "requires_human_confirmation": True,  # Always preserve human confirmation workflow.
        "reasons": list(dict.fromkeys(reasons)),
        "distance_m": round(dist_m, 1) if dist_m is not None else None,
        "hours_apart": hours_apart,
        "cross_lingual": cross_lingual,
    }


def _next_group_code(db: Session, group_id: int) -> str:
    return f"GRP-{1000 + group_id}"


def _refresh_group_rollups(db: Session, group: GrievanceGroup) -> None:
    members = db.query(GrievanceGroupMember).filter_by(group_id=group.id).all()
    active_cids = [m.complaint_id for m in members if m.match_status != "rejected"]
    if not active_cids:
        return
    comps = db.query(Complaint).filter(Complaint.id.in_(active_cids)).all()
    dates = [_utc_naive(c.created_at) for c in comps if c.created_at is not None]
    if dates:
        group.first_reported_at = min(dates)
        group.latest_reported_at = max(dates)
    if not group.area_label:
        group.area_label = next((c.area for c in comps if c.area), None)
    if not group.landmark_label:
        group.landmark_label = next((c.landmark for c in comps if c.landmark), None)
    non_primary = [m for m in members if m.match_status != "primary"]
    if any(m.match_status == "confirmed" for m in non_primary):
        group.status = "confirmed"
    elif any(m.match_status == "suggested" for m in non_primary):
        group.status = "pending_review"
    elif non_primary and all(m.match_status == "rejected" for m in non_primary):
        group.status = "rejected"


def evaluate_and_link_complaint(db: Session, new_c: Complaint) -> dict[str, Any] | None:
    """Find best active common-grievance match for `new_c` and persist a suggested membership.

    Runs inside caller's atomic transaction (does NOT commit).
    Strictly skips unreviewed sensitive complaints.
    Returns a minimal non-PII citizen-safe summary or None if no medium/high match exists.
    """
    if _is_unreviewed_sensitive(new_c) or (new_c.category or "other") == "other":
        return None

    # Already a member of a non-rejected group? Avoid duplicate membership rows.
    existing_mem = (
        db.query(GrievanceGroupMember)
        .filter(
            GrievanceGroupMember.complaint_id == new_c.id,
            GrievanceGroupMember.match_status != "rejected",
        )
        .first()
    )
    if existing_mem:
        g = db.get(GrievanceGroup, existing_mem.group_id)
        if g:
            return _citizen_group_summary(db, g, existing_mem)

    candidates = (
        db.query(Complaint)
        .filter(
            Complaint.id != new_c.id,
            Complaint.category == new_c.category,
            Complaint.status != "Resolved",
            Complaint.resolved_at.is_(None),
            _eligible_complaint_filter(),
        )
        .order_by(Complaint.id.asc())
        .limit(500)
        .all()
    )
    best: dict[str, Any] | None = None
    best_cand: Complaint | None = None
    for cand in candidates:
        ev = evaluate_pair(new_c, cand)
        if ev is not None and (best is None or ev["score"] > best["score"]):
            best = ev
            best_cand = cand

    if best is None or best_cand is None:
        return None

    # Attach to existing active group containing `best_cand` if one exists; else create a new group.
    anchor_mem = (
        db.query(GrievanceGroupMember)
        .filter(
            GrievanceGroupMember.complaint_id == best_cand.id,
            GrievanceGroupMember.match_status.in_(("primary", "confirmed", "suggested")),
        )
        .order_by(GrievanceGroupMember.id.asc())
        .first()
    )
    group: GrievanceGroup | None = db.get(GrievanceGroup, anchor_mem.group_id) if anchor_mem else None
    if group is None or group.status == "rejected":
        group = GrievanceGroup(
            group_code=f"GRP-TMP-{new_c.id}",
            primary_complaint_id=best_cand.id,
            category=new_c.category,
            subcategory=new_c.subcategory,
            department=new_c.department,
            area_label=best_cand.area or new_c.area,
            landmark_label=best_cand.landmark or new_c.landmark,
            status="pending_review",
            confidence_level=best["confidence_level"],
            confidence_score=best["score"],
            explanation=best["reasons"],
            first_reported_at=min(filter(None, (_utc_naive(best_cand.created_at), _utc_naive(new_c.created_at)))),
            latest_reported_at=max(filter(None, (_utc_naive(best_cand.created_at), _utc_naive(new_c.created_at)))),
            created_by="system",
        )
        db.add(group)
        db.flush()
        group.group_code = _next_group_code(db, group.id)
        db.add(GrievanceGroupMember(
            group_id=group.id,
            complaint_id=best_cand.id,
            match_status="primary",
            match_score=1.0,
            confidence_level="high",
            match_reasons=["primary_report"],
            distance_m=0.0,
            hours_apart=0.0,
        ))
    else:
        # Update best explanation/confidence only upward when a stronger match joins.
        if best["score"] > (group.confidence_score or 0.0):
            group.confidence_score = best["score"]
            group.confidence_level = best["confidence_level"]
            group.explanation = best["reasons"]

    # Always add new complaint as 'suggested' so authorized human confirmation is preserved.
    new_mem = GrievanceGroupMember(
        group_id=group.id,
        complaint_id=new_c.id,
        match_status="suggested",
        match_score=best["score"],
        confidence_level=best["confidence_level"],
        match_reasons=best["reasons"],
        distance_m=best["distance_m"],
        hours_apart=best["hours_apart"],
    )
    db.add(new_mem)
    db.flush()
    _refresh_group_rollups(db, group)
    audit(
        db,
        "system",
        "community_group_suggested",
        group.group_code,
        complaint_ref=ref(new_c),
        primary_ref=ref(best_cand),
        confidence_level=best["confidence_level"],
        score=best["score"],
        reasons=best["reasons"],
    )
    return _citizen_group_summary(db, group, new_mem)


def _priority_signal(confirmed_count: int, suggested_count: int, distinct_citizens: int) -> dict[str, Any]:
    """Advisory priority factor derived from distinct reporting citizens (never sole factor)."""
    factor_base = max(0, distinct_citizens)
    report_factor = round(min(1.0, math.log1p(factor_base) / math.log1p(10)), 2) if factor_base > 1 else 0.0
    return {
        "confirmed_report_count": confirmed_count,
        "suggested_report_count": suggested_count,
        "distinct_citizen_count": distinct_citizens,
        "report_count_factor": report_factor,
        "is_sole_priority_factor": False,
        "auto_priority_inflated": False,
        "verified_physical_issue": False,
    }


def _citizen_group_summary(db: Session, group: GrievanceGroup, member: GrievanceGroupMember) -> dict[str, Any]:
    """Strictly non-PII, non-GPS common-grievance summary safe for citizen display."""
    from services import consolidated

    all_members = db.query(GrievanceGroupMember).filter_by(group_id=group.id).all()
    confirmed_cids = [m.complaint_id for m in all_members if m.match_status in ("primary", "confirmed")]
    confirmed_count = len(confirmed_cids)
    # Show confirmed count only when confirmed; never imply physical verification.
    out = {
        "group_code": group.group_code,
        "group_status": group.status,
        "member_status": member.match_status,
        "confirmed_report_count": confirmed_count,
        "independent_tracking": True,
        "verified_physical_issue": False,
    }
    wi_prog = consolidated.citizen_work_item_progress(db, group.id, member.complaint_id)
    if wi_prog:
        out["work_item"] = wi_prog
    return out


def citizen_group_for_complaint(db: Session, complaint: Complaint) -> dict[str, Any] | None:
    if _is_unreviewed_sensitive(complaint):
        return None
    mem = (
        db.query(GrievanceGroupMember)
        .filter(
            GrievanceGroupMember.complaint_id == complaint.id,
            GrievanceGroupMember.match_status != "rejected",
        )
        .order_by(GrievanceGroupMember.id.desc())
        .first()
    )
    if not mem:
        return None
    g = db.get(GrievanceGroup, mem.group_id)
    if not g or g.status == "rejected":
        return None
    return _citizen_group_summary(db, g, mem)


def serialize_group(db: Session, group: GrievanceGroup, user: User) -> dict[str, Any]:
    """RBAC-scoped serialization of a common grievance group."""
    members = (
        db.query(GrievanceGroupMember)
        .filter_by(group_id=group.id)
        .order_by(GrievanceGroupMember.id.asc())
        .all()
    )
    cids = [m.complaint_id for m in members]
    comps = {
        c.id: c
        for c in db.query(Complaint).filter(Complaint.id.in_(cids)).all()
    } if cids else {}

    # Filter out unreviewed sensitive complaints unless caller is admin.
    visible_members = []
    confirmed_phones: set[str] = set()
    confirmed_no_phone = 0
    confirmed_count = 0
    suggested_count = 0
    primary_c = comps.get(group.primary_complaint_id)

    for m in members:
        c = comps.get(m.complaint_id)
        if not c:
            continue
        if _is_unreviewed_sensitive(c) and user.role != "admin":
            continue
        if m.match_status in ("primary", "confirmed"):
            confirmed_count += 1
            if c.phone:
                confirmed_phones.add(c.phone)
            else:
                confirmed_no_phone += 1
        elif m.match_status == "suggested":
            suggested_count += 1

        # Officers only see detailed fields for their own assigned complaints (strict RBAC).
        can_inspect = (user.role in ("admin", "verifier")) or (user.role == "officer" and c.officer_id == user.id)
        if not can_inspect:
            continue
        visible_members.append({
            "complaint_ref": ref(c),
            "title": c.title,
            "language": c.language,
            "status": c.status,
            "verification_result": c.verification_result,
            "area": c.area,
            "landmark": c.landmark,
            "created_at": c.created_at,
            "gps_accuracy": c.gps_accuracy,
            "match_status": m.match_status,
            "match_score": m.match_score,
            "confidence_level": m.confidence_level,
            "match_reasons": list(m.match_reasons or []),
            "distance_m": m.distance_m,
            "hours_apart": m.hours_apart,
            "reviewed_by": m.reviewed_by,
            "reviewed_at": m.reviewed_at,
            "review_note": m.review_note,
        })

    from models import ConsolidatedWorkItem

    wi = db.query(ConsolidatedWorkItem).filter_by(group_id=group.id).first()
    wi_summary = None
    if wi and (user.role in ("admin", "verifier") or wi.assigned_officer_id == user.id):
        wi_summary = {
            "work_item_code": wi.work_item_code,
            "status": wi.status,
            "priority_level": wi.priority_level,
            "assigned_officer_id": wi.assigned_officer_id,
            "resolved_at": wi.resolved_at,
        }

    distinct_citizens = len(confirmed_phones) + confirmed_no_phone
    return {
        "id": group.id,
        "group_code": group.group_code,
        "primary_complaint_ref": ref(primary_c) if primary_c else None,
        "category": group.category,
        "subcategory": group.subcategory,
        "department": group.department,
        "area_label": group.area_label,
        "landmark_label": group.landmark_label,
        "status": group.status,
        "confidence_level": group.confidence_level,
        "confidence_score": group.confidence_score,
        "explanation": list(group.explanation or []),
        "first_reported_at": group.first_reported_at,
        "latest_reported_at": group.latest_reported_at,
        "confirmed_report_count": confirmed_count,
        "suggested_report_count": suggested_count,
        "distinct_citizen_count": distinct_citizens,
        "priority_signal": _priority_signal(confirmed_count, suggested_count, distinct_citizens),
        "work_item": wi_summary,
        "members": visible_members,
        "reviewed_by": group.reviewed_by,
        "reviewed_at": group.reviewed_at,
        "review_note": group.review_note,
        "verified_physical_issue": False,
    }


def list_groups(
    db: Session,
    user: User,
    *,
    status: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    q = db.query(GrievanceGroup)
    if status in ("pending_review", "confirmed", "rejected"):
        q = q.filter(GrievanceGroup.status == status)
    if category:
        q = q.filter(GrievanceGroup.category == category)
    groups = q.order_by(GrievanceGroup.updated_at.desc(), GrievanceGroup.id.desc()).all()

    out = []
    for g in groups:
        # Officers strictly see groups that contain at least one complaint assigned to them.
        if user.role == "officer":
            has_own = (
                db.query(GrievanceGroupMember.id)
                .join(Complaint, Complaint.id == GrievanceGroupMember.complaint_id)
                .filter(
                    GrievanceGroupMember.group_id == g.id,
                    GrievanceGroupMember.match_status != "rejected",
                    Complaint.officer_id == user.id,
                )
                .first()
            )
            if not has_own:
                continue
        out.append(serialize_group(db, g, user))
    return out


def decide_member(
    db: Session,
    *,
    group_code: str,
    complaint_id: int,
    decision: str,
    note: str,
    admin_user: User,
) -> dict[str, Any]:
    if decision not in ("confirm", "reject"):
        raise HTTPException(422, "invalid_decision")
    clean_note = note.strip()
    if len(clean_note) < 5:
        raise HTTPException(422, "invalid")
    g = db.query(GrievanceGroup).filter_by(group_code=group_code.strip().upper()).first()
    if not g:
        raise HTTPException(404, "not_found")
    mem = db.query(GrievanceGroupMember).filter_by(group_id=g.id, complaint_id=complaint_id).first()
    if not mem:
        raise HTTPException(404, "not_found")
    if mem.match_status == "primary":
        raise HTTPException(409, "invalid_status")

    mem.match_status = "confirmed" if decision == "confirm" else "rejected"
    mem.reviewed_by = admin_user.login_id
    mem.reviewed_at = now()
    mem.review_note = clean_note[:1000]
    g.reviewed_by = admin_user.login_id
    g.reviewed_at = mem.reviewed_at
    g.review_note = clean_note[:1000]
    _refresh_group_rollups(db, g)
    c = db.get(Complaint, complaint_id)
    audit(
        db,
        admin_user.login_id,
        f"community_group_member_{decision}ed",
        g.group_code,
        complaint_ref=ref(c) if c else str(complaint_id),
        group_status=g.status,
    )
    if decision == "confirm":
        from services import consolidated, severity_engine
        # SessionLocal runs with autoflush=False: flush updated match_status='confirmed'
        # before querying confirmed members for ConsolidatedWorkItem creation/sync.
        db.flush()
        consolidated.ensure_work_item_for_group(db, g, admin_user.login_id)
        active_mems = (
            db.query(GrievanceGroupMember)
            .filter(GrievanceGroupMember.group_id == g.id, GrievanceGroupMember.match_status.in_(("primary", "confirmed")))
            .all()
        )
        for am in active_mems:
            mc = db.get(Complaint, am.complaint_id)
            if mc is not None:
                severity_engine.assess_and_record(db, mc, trigger="community_group_confirmed", actor=admin_user.login_id)
    else:
        from services import consolidated
        db.flush()
        consolidated.sync_member_rejection(db, g.id, complaint_id, admin_user.login_id, clean_note)
    db.commit()
    return serialize_group(db, g, admin_user)


def decide_group(
    db: Session,
    *,
    group_code: str,
    decision: str,
    note: str,
    admin_user: User,
) -> dict[str, Any]:
    if decision not in ("confirm", "reject"):
        raise HTTPException(422, "invalid_decision")
    clean_note = note.strip()
    if len(clean_note) < 5:
        raise HTTPException(422, "invalid")
    g = db.query(GrievanceGroup).filter_by(group_code=group_code.strip().upper()).first()
    if not g:
        raise HTTPException(404, "not_found")
    ts = now()
    suggested = db.query(GrievanceGroupMember).filter_by(group_id=g.id, match_status="suggested").all()
    for m in suggested:
        m.match_status = "confirmed" if decision == "confirm" else "rejected"
        m.reviewed_by = admin_user.login_id
        m.reviewed_at = ts
        m.review_note = clean_note[:1000]
    g.status = "confirmed" if decision == "confirm" else "rejected"
    g.reviewed_by = admin_user.login_id
    g.reviewed_at = ts
    g.review_note = clean_note[:1000]
    _refresh_group_rollups(db, g)
    audit(
        db,
        admin_user.login_id,
        f"community_group_{decision}ed",
        g.group_code,
        updated_members=len(suggested),
        group_status=g.status,
    )
    if decision == "confirm":
        from services import consolidated, severity_engine
        # SessionLocal runs with autoflush=False: flush updated match_status='confirmed'
        # before querying confirmed members for ConsolidatedWorkItem creation/sync.
        db.flush()
        consolidated.ensure_work_item_for_group(db, g, admin_user.login_id)
        active_mems = (
            db.query(GrievanceGroupMember)
            .filter(GrievanceGroupMember.group_id == g.id, GrievanceGroupMember.match_status.in_(("primary", "confirmed")))
            .all()
        )
        for am in active_mems:
            mc = db.get(Complaint, am.complaint_id)
            if mc is not None:
                severity_engine.assess_and_record(db, mc, trigger="community_group_confirmed", actor=admin_user.login_id)
    else:
        from services import consolidated
        db.flush()
        for m in suggested:
            consolidated.sync_member_rejection(db, g.id, m.complaint_id, admin_user.login_id, clean_note)
    db.commit()
    return serialize_group(db, g, admin_user)
