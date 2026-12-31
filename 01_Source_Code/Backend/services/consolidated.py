"""Consolidated Grievance Work Item service built on Community Voice Intelligence.

One confirmed GrievanceGroup maps 1:1 (UNIQUE group_id) to ONE ConsolidatedWorkItem
(`CG-001`, `CG-002`, ...) so a Resolving Officer handles one coordinated repair task
instead of N duplicate cards.

Core integrity guarantees:
- All original complaints remain individually traceable with intact IDs, text, GPS,
  evidence, status history, and citizen tracking.
- Sensitive/unreviewed complaints are NEVER pulled into a work item.
- Complaints requiring unique/separate repair can be `excluded` and remain independently
  actionable.
- Duplicate Admin confirmation calls are strictly idempotent (never duplicate work items).
- Officer resolution MUST go through independent Verifier inspection AND final Admin
  approval before any linked complaint transitions to `Resolved`.
- Rejected verification returns the work item and eligible linked complaints to `In Progress`.
- Public visibility (`Complaint.visible`) is NEVER auto-published.
- Citizen views NEVER expose another citizen's phone, address, GPS, or private evidence.
"""
import hashlib
import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    Audit,
    Complaint,
    ConsolidatedWorkItem,
    ConsolidatedWorkItemEvidence,
    ConsolidatedWorkItemHistory,
    ConsolidatedWorkItemMember,
    ConsolidatedWorkItemReport,
    Evidence,
    GrievanceGroup,
    GrievanceGroupMember,
    Notification,
    Report,
    StatusHistory,
    User,
    now,
)
from security import audit
from services import civic_memory, evidence, injection_guard, severity_engine, truth_service
from services.workflow import ref

_PRIORITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}


def _is_unreviewed_sensitive(c: Complaint) -> bool:
    return bool(c.sensitive and c.human_reviewed is not True)


def _format_code(work_item_id: int) -> str:
    return f"CG-{work_item_id:03d}"


def _log_history(
    db: Session,
    wi: ConsolidatedWorkItem,
    *,
    previous_status: str | None,
    new_status: str | None,
    actor: str,
    actor_role: str,
    action: str,
    note: str = "",
) -> None:
    db.add(ConsolidatedWorkItemHistory(
        work_item_id=wi.id,
        previous_status=previous_status,
        new_status=new_status,
        actor=actor,
        actor_role=actor_role,
        action=action,
        note=(note or "")[:1000] or None,
        at=now(),
    ))


def _notify_user(db: Session, user_id: int | None, key: str, target_code: str) -> None:
    if not user_id:
        return
    db.add(Notification(user_id=user_id, key=key, ref=target_code))


def _notify_role(db: Session, role_name: str, key: str, target_code: str) -> None:
    for u in db.query(User).filter_by(role=role_name, active=True).all():
        db.add(Notification(user_id=u.id, key=key, ref=target_code))


def _highest_priority(comps: list[Complaint]) -> str:
    best = "medium"
    best_rank = 0
    for c in comps:
        lvl = (c.urgency or "medium").lower()
        r = _PRIORITY_RANK.get(lvl, 2)
        if r > best_rank:
            best_rank = r
            best = lvl if lvl in _PRIORITY_RANK else "medium"
    return best


def _build_location_label(group: GrievanceGroup, comps: list[Complaint]) -> str:
    parts: list[str] = []
    ward = next((c.ward for c in comps if c.ward), None)
    area = group.area_label or next((c.area for c in comps if c.area), None)
    street = next((c.street for c in comps if c.street), None)
    landmark = group.landmark_label or next((c.landmark for c in comps if c.landmark), None)
    for p in (ward, area, street, landmark):
        if p and p not in parts:
            parts.append(p)
    return ", ".join(parts)[:200] or "—"


def _has_pending_wi_escalation(db: Session, wi_id: int) -> bool:
    esc = (
        db.query(ConsolidatedWorkItemReport)
        .filter_by(work_item_id=wi_id, kind="decision", result="escalated_to_verifier")
        .order_by(ConsolidatedWorkItemReport.id.desc())
        .first()
    )
    if esc is None:
        return False
    later_review = (
        db.query(ConsolidatedWorkItemReport.id)
        .filter(
            ConsolidatedWorkItemReport.work_item_id == wi_id,
            ConsolidatedWorkItemReport.kind == "review",
            ConsolidatedWorkItemReport.user_id.is_not(None),
            ConsolidatedWorkItemReport.id > esc.id,
        )
        .first()
    )
    return later_review is None


def _has_ever_been_escalated_wi(db: Session, wi_id: int) -> bool:
    return (
        db.query(ConsolidatedWorkItemReport.id)
        .filter_by(work_item_id=wi_id, kind="decision", result="escalated_to_verifier")
        .first()
        is not None
    )


def _get_wi_escalation_info(db: Session, wi_id: int) -> dict[str, Any] | None:
    esc = (
        db.query(ConsolidatedWorkItemReport)
        .filter_by(work_item_id=wi_id, kind="decision", result="escalated_to_verifier")
        .order_by(ConsolidatedWorkItemReport.id.desc())
        .first()
    )
    if esc is None:
        return None
    u = db.get(User, esc.user_id) if esc.user_id else None
    return {
        "pending": _has_pending_wi_escalation(db, wi_id),
        "by": u.login_id if u else "admin",
        "reason": esc.text,
        "at": esc.at,
    }


def _parse_wi_ai_report(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) and "verdict" in parsed else None
    except (ValueError, TypeError):
        return None


def _get_latest_wi_ai_verification(db: Session, wi_id: int, wi_code: str) -> dict[str, Any] | None:
    row = (
        db.query(Audit)
        .filter_by(actor="ai_verifier", action="consolidated_ai_verification_completed", target=wi_code)
        .order_by(Audit.id.desc())
        .first()
    )
    if row is None or not isinstance(row.detail, dict) or "verdict" not in row.detail:
        return None
    return {**row.detail, "assessed_at": row.at}


def _find_wi(db: Session, code: str) -> ConsolidatedWorkItem:
    wi = (
        db.query(ConsolidatedWorkItem)
        .filter_by(work_item_code=(code or "").strip().upper())
        .first()
    )
    if not wi:
        raise HTTPException(404, "not_found")
    return wi


def _eligible_for_group_sync(c: Complaint | None) -> bool:
    """True if complaint may safely be synchronized with its consolidated work item."""
    if not c:
        return False
    if _is_unreviewed_sensitive(c):
        return False
    if c.status in ("Resolved", "Disputed"):
        return False
    return True


def _sync_complaint_status(
    db: Session,
    c: Complaint,
    new_status: str,
    actor: str,
    reason: str,
    *,
    allowed: tuple[str, ...] | None = None,
) -> bool:
    if not _eligible_for_group_sync(c):
        return False
    if allowed and c.status not in allowed:
        return False
    if c.status == new_status:
        return False
    db.add(StatusHistory(
        complaint_id=c.id,
        previous=c.status,
        new=new_status,
        actor=actor,
        reason=reason[:500],
    ))
    audit(db, actor, "status", ref(c), previous=c.status, new=new_status, via="consolidated_work_item")
    c.status = new_status
    return True


def ensure_work_item_for_group(db: Session, group: GrievanceGroup, actor: str) -> ConsolidatedWorkItem:
    """Idempotently create or synchronize the SINGLE ConsolidatedWorkItem for a confirmed group.

    Runs inside caller's transaction (does NOT commit).
    """
    # Defense in depth for sessions configured with autoflush=False.
    db.flush()
    wi = db.query(ConsolidatedWorkItem).filter_by(group_id=group.id).first()

    # Load confirmed/primary non-sensitive, non-resolved members of the group.
    gmems = (
        db.query(GrievanceGroupMember)
        .filter(
            GrievanceGroupMember.group_id == group.id,
            GrievanceGroupMember.match_status.in_(("primary", "confirmed")),
        )
        .order_by(GrievanceGroupMember.id.asc())
        .all()
    )
    eligible_comps: list[Complaint] = []
    for gm in gmems:
        c = db.get(Complaint, gm.complaint_id)
        if c and not _is_unreviewed_sensitive(c):
            eligible_comps.append(c)

    if wi is None:
        loc_label = _build_location_label(group, eligible_comps)
        sub_label = (group.subcategory or "general").replace("_", " ").title()
        cat_label = (group.category or "other").replace("_", " ").title()
        title = f"{loc_label} — {cat_label}: {sub_label}"[:200] if loc_label != "—" else f"{cat_label}: {sub_label}"[:200]
        wi = ConsolidatedWorkItem(
            work_item_code=f"CG-TMP-{group.id}",
            group_id=group.id,
            category=group.category,
            subcategory=group.subcategory,
            department=group.department,
            title=title,
            location_label=loc_label,
            priority_level=_highest_priority(eligible_comps),
            status="Pending Assignment",
            created_by=actor,
        )
        try:
            with db.begin_nested():
                db.add(wi)
                db.flush()
                wi.work_item_code = _format_code(wi.id)
                db.flush()
        except IntegrityError:
            wi = db.query(ConsolidatedWorkItem).filter_by(group_id=group.id).first()
            if wi is None:
                raise
        else:
            _log_history(
                db,
                wi,
                previous_status=None,
                new_status=wi.status,
                actor=actor,
                actor_role="admin",
                action="created_from_group",
                note=f"Created from confirmed group {group.group_code}",
            )
            audit(
                db,
                actor,
                "consolidated_work_item_created",
                wi.work_item_code,
                group_code=group.group_code,
                linked_count=len(eligible_comps),
            )
    else:
        # Refresh advisory priority and location if still open.
        if wi.status not in ("Resolved", "Cancelled") and eligible_comps:
            wi.priority_level = _highest_priority(eligible_comps)
            wi.location_label = _build_location_label(group, eligible_comps)

    # Sync member rows idempotently — never re-add explicitly `excluded` complaints.
    existing_mems = {
        m.complaint_id: m
        for m in db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id).all()
    }
    for c in eligible_comps:
        if c.id in existing_mems:
            continue
        if wi.status in ("Resolved", "Cancelled") or c.status == "Resolved":
            continue
        db.add(ConsolidatedWorkItemMember(
            work_item_id=wi.id,
            complaint_id=c.id,
            status="active",
        ))
        # If work item is already assigned/in progress, sync officer onto newly confirmed eligible complaint.
        if wi.assigned_officer_id and _eligible_for_group_sync(c):
            if c.status in ("Verified", "Reopened", "Assigned"):
                c.officer_id = wi.assigned_officer_id
                target_st = "In Progress" if wi.status == "In Progress" else "Assigned"
                _sync_complaint_status(
                    db,
                    c,
                    target_st,
                    actor,
                    f"Added to consolidated work item {wi.work_item_code}",
                    allowed=("Verified", "Reopened", "Assigned"),
                )
    db.flush()
    return wi


def sync_member_rejection(db: Session, group_id: int, complaint_id: int, actor: str, reason: str) -> None:
    """When Admin rejects a group member, mark it excluded on any linked work item (never deletes complaint)."""
    wi = db.query(ConsolidatedWorkItem).filter_by(group_id=group_id).first()
    if not wi:
        return
    mem = db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, complaint_id=complaint_id).first()
    if not mem or mem.status == "resolved_with_group":
        return
    if mem.status != "excluded":
        mem.status = "excluded"
        mem.exclusion_reason = (reason or "Rejected from group")[:1000]
        mem.excluded_by = actor
        mem.excluded_at = now()
        _log_history(
            db,
            wi,
            previous_status=wi.status,
            new_status=wi.status,
            actor=actor,
            actor_role="admin",
            action="member_excluded",
            note=f"GRV-{1000 + complaint_id}: {reason[:200]}",
        )


def exclude_member(
    db: Session,
    *,
    work_item_code: str,
    complaint_id: int,
    reason: str,
    admin_user: User,
) -> dict[str, Any]:
    """Detach a complaint with a unique/unresolved condition so it remains separately actionable."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise HTTPException(422, "invalid")
    wi = _find_wi(db, work_item_code)
    mem = db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, complaint_id=complaint_id).first()
    if not mem:
        raise HTTPException(404, "not_found")
    if mem.status == "resolved_with_group":
        raise HTTPException(409, "invalid_status")
    mem.status = "excluded"
    mem.exclusion_reason = clean_reason[:1000]
    mem.excluded_by = admin_user.login_id
    mem.excluded_at = now()
    c = db.get(Complaint, complaint_id)
    if c is not None:
        db.add(StatusHistory(
            complaint_id=c.id,
            previous=c.status,
            new=c.status,
            actor=admin_user.login_id,
            reason=f"Separated from {wi.work_item_code}: {clean_reason[:400]}",
        ))
    _log_history(
        db,
        wi,
        previous_status=wi.status,
        new_status=wi.status,
        actor=admin_user.login_id,
        actor_role="admin",
        action="member_excluded",
        note=f"{ref(c) if c else complaint_id}: {clean_reason[:400]}",
    )
    audit(
        db,
        admin_user.login_id,
        "consolidated_member_excluded",
        wi.work_item_code,
        complaint_ref=ref(c) if c else str(complaint_id),
    )
    db.commit()
    return serialize_work_item(db, wi, admin_user)


def assign_officer(
    db: Session,
    *,
    work_item_code: str,
    officer_id: int,
    note: str,
    admin_user: User,
) -> dict[str, Any]:
    """Assign ONE officer to a consolidated work item and sync eligible linked complaints."""
    wi = _find_wi(db, work_item_code)
    if wi.status in ("Resolved", "Cancelled"):
        raise HTTPException(409, "invalid_status")
    o = db.get(User, officer_id)
    if not o or o.role != "officer" or not o.active:
        raise HTTPException(400, "invalid_officer")

    prev = wi.status
    wi.assigned_officer_id = o.id
    wi.assigned_at = now()
    if wi.status == "Pending Assignment":
        wi.status = "Assigned"
    synced_count = 0
    active_mems = db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, status="active").all()
    for m in active_mems:
        c = db.get(Complaint, m.complaint_id)
        if not _eligible_for_group_sync(c):
            continue
        c.officer_id = o.id
        if _sync_complaint_status(
            db,
            c,
            "Assigned",
            admin_user.login_id,
            f"Assigned via consolidated task {wi.work_item_code} to {o.login_id}",
            allowed=("Verified", "Reopened", "Assigned"),
        ):
            synced_count += 1
        elif c.status == "In Progress" and wi.status == "In Progress":
            synced_count += 1

    _log_history(
        db,
        wi,
        previous_status=prev,
        new_status=wi.status,
        actor=admin_user.login_id,
        actor_role="admin",
        action="assigned",
        note=note.strip() or f"Assigned to {o.login_id} ({o.name})",
    )
    _notify_user(db, o.id, "n_assigned", wi.work_item_code)
    audit(
        db,
        admin_user.login_id,
        "consolidated_work_item_assigned",
        wi.work_item_code,
        officer=o.login_id,
        synced_complaints=synced_count,
    )
    db.commit()
    return serialize_work_item(db, wi, admin_user)


def start_work(db: Session, *, work_item_code: str, officer_user: User) -> dict[str, Any]:
    wi = _find_wi(db, work_item_code)
    if wi.assigned_officer_id != officer_user.id:
        raise HTTPException(404, "not_found")
    if wi.status != "Assigned":
        raise HTTPException(409, "invalid_status")

    prev = wi.status
    wi.status = "In Progress"
    wi.started_at = now()
    active_mems = db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, status="active").all()
    for m in active_mems:
        c = db.get(Complaint, m.complaint_id)
        if not _eligible_for_group_sync(c):
            continue
        _sync_complaint_status(
            db,
            c,
            "In Progress",
            officer_user.login_id,
            f"Work started on consolidated task {wi.work_item_code}",
            allowed=("Assigned", "Reopened", "Verified"),
        )
    _log_history(
        db,
        wi,
        previous_status=prev,
        new_status=wi.status,
        actor=officer_user.login_id,
        actor_role="officer",
        action="started",
        note="Officer accepted and started consolidated work item",
    )
    audit(db, officer_user.login_id, "consolidated_work_item_started", wi.work_item_code)
    db.commit()
    return serialize_work_item(db, wi, officer_user)


def add_progress(db: Session, *, work_item_code: str, text: str, officer_user: User) -> dict[str, Any]:
    clean = (text or "").strip()
    if len(clean) < 5:
        raise HTTPException(422, "invalid")
    wi = _find_wi(db, work_item_code)
    if wi.assigned_officer_id != officer_user.id:
        raise HTTPException(404, "not_found")
    if wi.status not in ("Assigned", "In Progress"):
        raise HTTPException(409, "invalid_status")

    db.add(ConsolidatedWorkItemReport(
        work_item_id=wi.id,
        user_id=officer_user.id,
        kind="progress",
        text=clean[:2000],
        at=now(),
    ))
    injection_guard.audit_if_suspected(db, officer_user.login_id, wi.work_item_code, clean, source="cg_progress")
    _log_history(
        db,
        wi,
        previous_status=wi.status,
        new_status=wi.status,
        actor=officer_user.login_id,
        actor_role="officer",
        action="progress_updated",
        note=clean[:400],
    )
    audit(db, officer_user.login_id, "consolidated_work_item_progress", wi.work_item_code)
    db.commit()
    return serialize_work_item(db, wi, officer_user)


def save_evidence(
    db: Session,
    *,
    work_item_code: str,
    kind: str,
    latitude: float | None,
    longitude: float | None,
    accuracy: float | None,
    captured_at: datetime,
    photo: UploadFile,
    user: User,
    gps_available: bool = True,
) -> dict[str, Any]:
    """Validate, EXIF-check, watermark, and store shared photo evidence for a work item.

    Never fabricates GPS coordinates: when browser geolocation is unavailable, stores
    NULL coordinates with explicit `gps_available=False`, `gps_status='unavailable'`,
    `gps_verified=False`, and `gps_missing` advisory flag.
    """
    if kind not in ("before", "after", "inspection"):
        raise HTTPException(400, "invalid_evidence_kind")
    wi = _find_wi(db, work_item_code)
    if kind in ("before", "after"):
        if user.role != "officer" or wi.assigned_officer_id != user.id:
            raise HTTPException(403, "forbidden")
        if wi.status != "In Progress":
            raise HTTPException(409, "invalid_status")
    else:
        if user.role != "verifier" or wi.assigned_officer_id == user.id or not _has_ever_been_escalated_wi(db, wi.id):
            raise HTTPException(403, "forbidden")
        if wi.status not in ("Resolution Under Verification", "Pending Admin Approval"):
            raise HTTPException(409, "invalid_status")

    # Reject partial coordinates (lat without lng or vice versa).
    if (latitude is None) != (longitude is None):
        raise HTTPException(400, "invalid_gps")
    has_gps = bool(gps_available and latitude is not None and longitude is not None)
    if has_gps:
        evidence._validate_gps(latitude, longitude, accuracy)
    else:
        latitude = None
        longitude = None
        accuracy = None

    received = datetime.now(timezone.utc)
    captured_utc = evidence._to_utc(captured_at)
    data, img, exif_meta, exif_flags = evidence.read_image_with_exif(
        photo,
        exif_ctx={
            "submitted_lat": latitude,
            "submitted_lng": longitude,
            "captured_utc": captured_utc,
            "received_utc": received,
        },
    )
    sha = hashlib.sha256(data).hexdigest()
    # Prevent reusing any photo already uploaded to an individual complaint or work item.
    if (
        db.query(ConsolidatedWorkItemEvidence.id).filter_by(sha256=sha).first() is not None
        or db.query(Evidence.id).filter_by(sha256=sha).first() is not None
    ):
        raise HTTPException(409, "duplicate_photo")

    dhash, dhash_informative = evidence.compute_dhash(img)
    exif_meta = dict(exif_meta or {})
    exif_meta["dhash_informative"] = dhash_informative
    exif_meta["gps_available"] = has_gps
    exif_meta["gps_status"] = "device_reported" if has_gps else "unavailable"
    exif_meta["gps_verified"] = False

    flags: list[str] = list(exif_flags)
    if abs((received - captured_utc).total_seconds()) > evidence.CLOCK_SKEW_SECONDS:
        flags.append("clock_mismatch")
    if has_gps:
        if accuracy and accuracy > 50:
            flags.append("low_gps_accuracy")
        loc_text = evidence.geocode(latitude, longitude)
    else:
        flags.append("gps_missing")
        loc_text = "Location unavailable / unverified"
    flags = list(dict.fromkeys(flags))

    evidence.ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    prefix = f"cg_{wi.id}_{kind}_{secrets.token_hex(8)}"
    full_prefix = evidence.ROOT / prefix
    stamped = evidence._stamp(img, evidence._watermark_lines(wi.work_item_code, received))
    try:
        evidence._write_exclusive(Path(f"{full_prefix}.orig"), lambda fh: fh.write(data))
        evidence._write_exclusive(Path(f"{full_prefix}.jpg"), lambda fh: stamped.save(fh, "JPEG", quality=85))
        row = ConsolidatedWorkItemEvidence(
            work_item_id=wi.id,
            user_id=user.id,
            kind=kind,
            path=prefix,
            sha256=sha,
            dhash=dhash,
            latitude=latitude,
            longitude=longitude,
            accuracy=accuracy,
            location_text=loc_text,
            captured_at=captured_utc.replace(tzinfo=None),
            received_at=received.replace(tzinfo=None),
            flags=flags,
            exif_meta=exif_meta,
        )
        db.add(row)
        _log_history(
            db,
            wi,
            previous_status=wi.status,
            new_status=wi.status,
            actor=user.login_id,
            actor_role=user.role,
            action=f"evidence_{kind}",
            note=(
                f"Uploaded {kind} proof (sha256 {sha[:12]}, gps=device_reported)"
                if has_gps
                else f"Uploaded {kind} proof (sha256 {sha[:12]}, location unavailable / unverified)"
            ),
        )
        audit(
            db,
            user.login_id,
            "consolidated_evidence_uploaded",
            wi.work_item_code,
            kind=kind,
            sha256=sha,
            flags=flags,
            gps_available=has_gps,
            gps_status=exif_meta["gps_status"],
        )
        db.commit()
        return {
            "ok": True,
            "id": row.id,
            "flags": flags,
            "gps_available": has_gps,
            "gps_status": exif_meta["gps_status"],
            "gps_verified": False,
            "location": loc_text,
        }
    except IntegrityError:
        db.rollback()
        evidence.cleanup_files(str(full_prefix))
        raise HTTPException(409, "duplicate_photo")
    except Exception:
        db.rollback()
        evidence.cleanup_files(str(full_prefix))
        raise


def submit_resolution(db: Session, *, work_item_code: str, text: str, officer_user: User) -> dict[str, Any]:
    """Submit shared resolution report for independent Verification Officer review."""
    clean = (text or "").strip()
    if len(clean) < 5:
        raise HTTPException(422, "invalid")
    wi = _find_wi(db, work_item_code)
    if wi.assigned_officer_id != officer_user.id:
        raise HTTPException(404, "not_found")
    if wi.status != "In Progress":
        raise HTTPException(409, "invalid_status")

    # Require a fresh `after` photo uploaded since the last assignment / rework return.
    last_reset = (
        db.query(ConsolidatedWorkItemHistory)
        .filter(
            ConsolidatedWorkItemHistory.work_item_id == wi.id,
            ConsolidatedWorkItemHistory.action.in_(("assigned", "started", "verifier_rejected", "admin_returned_rework")),
        )
        .order_by(ConsolidatedWorkItemHistory.id.desc())
        .first()
    )
    cutoff = last_reset.at if last_reset and last_reset.action in ("verifier_rejected", "admin_returned_rework") else (wi.assigned_at or wi.created_at)
    fresh_after = (
        db.query(ConsolidatedWorkItemEvidence.id)
        .filter(
            ConsolidatedWorkItemEvidence.work_item_id == wi.id,
            ConsolidatedWorkItemEvidence.user_id == officer_user.id,
            ConsolidatedWorkItemEvidence.kind == "after",
            ConsolidatedWorkItemEvidence.received_at >= (cutoff or datetime.min),
        )
        .first()
    )
    if not fresh_after:
        raise HTTPException(409, "photo_required")

    prev = wi.status
    wi.resolution_summary = clean[:2000]
    wi.submitted_at = now()
    db.add(ConsolidatedWorkItemReport(
        work_item_id=wi.id,
        user_id=officer_user.id,
        kind="resolution",
        text=clean[:2000],
        at=wi.submitted_at,
    ))
    injection_guard.audit_if_suspected(db, officer_user.login_id, wi.work_item_code, clean, source="cg_resolution")
    _log_history(
        db,
        wi,
        previous_status=prev,
        new_status="Resolution Submitted",
        actor=officer_user.login_id,
        actor_role="officer",
        action="resolution_submitted",
        note=clean[:400],
    )

    active_mems = db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, status="active").all()
    active_comps = [c for m in active_mems if (c := db.get(Complaint, m.complaint_id)) is not None]

    # If Admin explicitly escalated this work item to human verification, route to Verifier.
    if _has_pending_wi_escalation(db, wi.id):
        wi.status = "Resolution Under Verification"
        _log_history(
            db,
            wi,
            previous_status="Resolution Submitted",
            new_status="Resolution Under Verification",
            actor="system",
            actor_role="system",
            action="sent_for_verification",
            note="Escalated for mandatory human verification",
        )
        for c in active_comps:
            if _eligible_for_group_sync(c) and c.status == "In Progress":
                _sync_complaint_status(db, c, "Resolution Submitted", officer_user.login_id, f"Submitted via {wi.work_item_code}")
                _sync_complaint_status(db, c, "Resolution Under Verification", "system", f"Under verification via {wi.work_item_code}")
        _notify_role(db, "verifier", "n_review_resolution", wi.work_item_code)
        audit(db, officer_user.login_id, "consolidated_work_item_submitted", wi.work_item_code, route="human_verification")
        db.commit()
        return serialize_work_item(db, wi, officer_user)

    # AI-first verification for non-sensitive consolidated work items (reuses pure truth_engine).
    ev_rows = (
        db.query(ConsolidatedWorkItemEvidence)
        .filter_by(work_item_id=wi.id)
        .order_by(ConsolidatedWorkItemEvidence.id.asc())
        .all()
    )
    outcome = truth_service.assess_work_item_ai_verification(
        db,
        wi=wi,
        member_complaints=active_comps,
        ev_rows=ev_rows,
        resolution_text=clean,
        cutoff_at=cutoff,
        reused_sha_elsewhere=False,
    )
    audit(
        db,
        "ai_verifier",
        "consolidated_ai_verification_completed",
        wi.work_item_code,
        **outcome,
    )

    if outcome["verdict"] == "ai_rejected_rework":
        wi.status = "In Progress"
        wi.quality = None
        _log_history(
            db,
            wi,
            previous_status="Resolution Submitted",
            new_status="In Progress",
            actor="ai_verifier",
            actor_role="system",
            action="ai_returned_rework",
            note=outcome["summary"][:400],
        )
        for c in active_comps:
            if _eligible_for_group_sync(c) and c.status in ("In Progress", "Resolution Under Verification", "Pending Admin Approval"):
                _sync_complaint_status(
                    db,
                    c,
                    "In Progress",
                    "ai_verifier",
                    f"AI returned {wi.work_item_code} for rework: {outcome['summary'][:200]}",
                )
        _notify_user(db, wi.assigned_officer_id, "n_ai_rework_required", wi.work_item_code)
        _notify_role(db, "admin", "n_ai_flagged_rework", wi.work_item_code)
    else:
        wi.status = "Pending Admin Approval"
        _log_history(
            db,
            wi,
            previous_status="Resolution Submitted",
            new_status="Pending Admin Approval",
            actor="ai_verifier",
            actor_role="system",
            action="ai_verified_pending_admin",
            note=outcome["summary"][:400],
        )
        for c in active_comps:
            if _eligible_for_group_sync(c) and c.status == "In Progress":
                _sync_complaint_status(db, c, "Resolution Submitted", officer_user.login_id, f"Submitted via {wi.work_item_code}")
                _sync_complaint_status(db, c, "Pending Admin Approval", "ai_verifier", outcome["summary"][:200])
        _notify_role(
            db,
            "admin",
            "n_ai_verification_flagged" if outcome["verdict"] == "ai_needs_human_review" else "n_admin_approval",
            wi.work_item_code,
        )

    audit(db, officer_user.login_id, "consolidated_work_item_submitted", wi.work_item_code, route="ai_verification", verdict=outcome["verdict"])
    db.commit()
    return serialize_work_item(db, wi, officer_user)


def verify_work_item(
    db: Session,
    *,
    work_item_code: str,
    approve: bool,
    quality: int,
    text: str,
    verifier_user: User,
) -> dict[str, Any]:
    """Independent Verification Officer review. Approval goes to Admin; rejection returns to Officer."""
    clean = (text or "").strip()
    if len(clean) < 5:
        raise HTTPException(422, "invalid")
    wi = _find_wi(db, work_item_code)
    if not _has_ever_been_escalated_wi(db, wi.id):
        raise HTTPException(403, "forbidden")
    if wi.assigned_officer_id == verifier_user.id:
        raise HTTPException(403, "forbidden")
    if wi.status != "Resolution Under Verification":
        raise HTTPException(409, "invalid_status")

    prev = wi.status
    wi.verifier_id = verifier_user.id
    wi.last_verifier_note = clean[:2000]
    wi.verified_at = now()
    db.add(ConsolidatedWorkItemReport(
        work_item_id=wi.id,
        user_id=verifier_user.id,
        kind="review",
        result="approved" if approve else "rejected",
        text=clean[:2000],
        at=wi.verified_at,
    ))
    injection_guard.audit_if_suspected(db, verifier_user.login_id, wi.work_item_code, clean, source="cg_review")

    active_mems = db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, status="active").all()
    if approve:
        wi.quality = max(1, min(5, int(quality or 3)))
        wi.status = "Pending Admin Approval"
        _log_history(
            db,
            wi,
            previous_status=prev,
            new_status=wi.status,
            actor=verifier_user.login_id,
            actor_role="verifier",
            action="verifier_approved",
            note=clean[:400],
        )
        for m in active_mems:
            c = db.get(Complaint, m.complaint_id)
            if not _eligible_for_group_sync(c):
                continue
            if _sync_complaint_status(
                db,
                c,
                "Pending Admin Approval",
                verifier_user.login_id,
                f"Verified via {wi.work_item_code}: {clean[:200]}",
                allowed=("Resolution Under Verification",),
            ):
                c.quality = wi.quality
        _notify_role(db, "admin", "n_admin_approval", wi.work_item_code)
        audit(db, verifier_user.login_id, "consolidated_verifier_approved", wi.work_item_code, quality=wi.quality)
    else:
        wi.quality = None
        wi.status = "In Progress"
        _log_history(
            db,
            wi,
            previous_status=prev,
            new_status=wi.status,
            actor=verifier_user.login_id,
            actor_role="verifier",
            action="verifier_rejected",
            note=clean[:400],
        )
        for m in active_mems:
            c = db.get(Complaint, m.complaint_id)
            if not _eligible_for_group_sync(c):
                continue
            if _sync_complaint_status(
                db,
                c,
                "In Progress",
                verifier_user.login_id,
                f"Verification rejected via {wi.work_item_code}: {clean[:200]}",
                allowed=("Resolution Under Verification", "Pending Admin Approval"),
            ):
                c.quality = None
        _notify_user(db, wi.assigned_officer_id, "n_rejected", wi.work_item_code)
        _notify_role(db, "admin", "n_verifier_rejected", wi.work_item_code)
        audit(db, verifier_user.login_id, "consolidated_verifier_rejected", wi.work_item_code)

    db.commit()
    return serialize_work_item(db, wi, verifier_user)


def escalate_work_item(
    db: Session,
    *,
    work_item_code: str,
    note: str,
    admin_user: User,
) -> dict[str, Any]:
    """Explicit Admin escalation routing a consolidated work item to human verification."""
    clean = (note or "").strip()
    if len(clean) < 5:
        raise HTTPException(422, "invalid")
    wi = _find_wi(db, work_item_code)
    if _has_pending_wi_escalation(db, wi.id):
        raise HTTPException(409, "already_escalated")
    if wi.status not in ("Pending Admin Approval", "Resolution Under Verification", "In Progress"):
        raise HTTPException(409, "invalid_status")

    prev = wi.status
    ts = now()
    wi.status = "Resolution Under Verification"
    wi.quality = None
    wi.resolved_at = None
    db.add(ConsolidatedWorkItemReport(
        work_item_id=wi.id,
        user_id=admin_user.id,
        kind="decision",
        result="escalated_to_verifier",
        text=clean[:2000],
        at=ts,
    ))
    _log_history(
        db,
        wi,
        previous_status=prev,
        new_status=wi.status,
        actor=admin_user.login_id,
        actor_role="admin",
        action="admin_escalated_human_verification",
        note=clean[:400],
    )
    for m in db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, status="active").all():
        c = db.get(Complaint, m.complaint_id)
        if _eligible_for_group_sync(c) and c.status in ("Pending Admin Approval", "In Progress", "Resolution Under Verification"):
            _sync_complaint_status(
                db,
                c,
                "Resolution Under Verification",
                admin_user.login_id,
                f"Escalated for human verification via {wi.work_item_code}: {clean[:200]}",
                allowed=("Pending Admin Approval", "In Progress"),
            )
    _notify_role(db, "verifier", "n_escalated_verification", wi.work_item_code)
    audit(db, admin_user.login_id, "consolidated_admin_escalated_verification", wi.work_item_code)
    db.commit()
    return serialize_work_item(db, wi, admin_user)


def final_decide(
    db: Session,
    *,
    work_item_code: str,
    action: str,
    note: str,
    excluded_refs: list[str],
    admin_user: User,
) -> dict[str, Any]:
    """Final Main Admin decision: approve (updating eligible complaints) or return for rework."""
    if action not in ("final_approve", "return_rework"):
        raise HTTPException(422, "invalid_action")
    clean = (note or "").strip()
    if len(clean) < 5:
        raise HTTPException(422, "invalid")
    wi = _find_wi(db, work_item_code)
    if wi.status not in ("Pending Admin Approval", "Resolution Under Verification"):
        raise HTTPException(409, "invalid_status")

    ts = now()
    wi.last_admin_note = clean[:2000]
    db.add(ConsolidatedWorkItemReport(
        work_item_id=wi.id,
        user_id=admin_user.id,
        kind="decision",
        result=action,
        text=clean[:2000],
        at=ts,
    ))

    if action == "return_rework":
        prev = wi.status
        wi.status = "In Progress"
        wi.quality = None
        wi.resolved_at = None
        _log_history(
            db,
            wi,
            previous_status=prev,
            new_status=wi.status,
            actor=admin_user.login_id,
            actor_role="admin",
            action="admin_returned_rework",
            note=clean[:400],
        )
        for m in db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, status="active").all():
            c = db.get(Complaint, m.complaint_id)
            if _eligible_for_group_sync(c):
                if _sync_complaint_status(
                    db,
                    c,
                    "In Progress",
                    admin_user.login_id,
                    f"Returned for rework via {wi.work_item_code}: {clean[:200]}",
                    allowed=("Pending Admin Approval", "Resolution Under Verification"),
                ):
                    c.quality = None
                    c.resolved_at = None
        _notify_user(db, wi.assigned_officer_id, "n_rejected", wi.work_item_code)
        audit(db, admin_user.login_id, "consolidated_admin_returned_rework", wi.work_item_code)
        db.commit()
        return serialize_work_item(db, wi, admin_user)

    # action == "final_approve" strictly requires `Pending Admin Approval` AND no pending human escalation.
    if wi.status != "Pending Admin Approval":
        raise HTTPException(409, "invalid_status")
    if _has_pending_wi_escalation(db, wi.id):
        raise HTTPException(409, "human_verification_required")

    excl_norm = {r.strip().upper() for r in (excluded_refs or []) if isinstance(r, str) and r.strip()}
    active_mems = db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, status="active").all()
    resolved_count = 0
    excluded_count = 0
    for m in active_mems:
        c = db.get(Complaint, m.complaint_id)
        if not c:
            continue
        cref = ref(c)
        if cref in excl_norm:
            m.status = "excluded"
            m.exclusion_reason = f"Kept separate during final approval of {wi.work_item_code}: {clean[:400]}"
            m.excluded_by = admin_user.login_id
            m.excluded_at = ts
            excluded_count += 1
            db.add(StatusHistory(
                complaint_id=c.id,
                previous=c.status,
                new=c.status,
                actor=admin_user.login_id,
                reason=f"Not closed by {wi.work_item_code}; remains separately actionable",
            ))
            continue
        if not _eligible_for_group_sync(c):
            # Sensitive-unreviewed or disputed complaints stay untouched.
            continue
        c.resolved_at = ts
        if wi.quality is not None:
            c.quality = wi.quality
        db.add(StatusHistory(
            complaint_id=c.id,
            previous=c.status,
            new="Resolved",
            actor=admin_user.login_id,
            reason=f"Resolved via consolidated work item {wi.work_item_code}: {clean[:250]}",
        ))
        c.status = "Resolved"
        # Preserve Admin-controlled public visibility: NEVER auto-publish visible=True here.
        db.add(Report(
            complaint_id=c.id,
            user_id=admin_user.id,
            kind="decision",
            result="final_approve",
            text=f"[{wi.work_item_code}] {wi.resolution_summary or clean}"[:1500],
            at=ts,
        ))
        m.status = "resolved_with_group"
        m.resolved_at = ts
        resolved_count += 1
        civic_memory.refresh_pattern_for_complaint(db, c)
        severity_engine.assess_and_record(db, c, trigger="admin_final_approved", actor=admin_user.login_id)

    prev = wi.status
    wi.status = "Resolved"
    wi.resolved_at = ts
    _log_history(
        db,
        wi,
        previous_status=prev,
        new_status="Resolved",
        actor=admin_user.login_id,
        actor_role="admin",
        action="final_approved",
        note=f"{clean[:350]} (resolved={resolved_count}, excluded={excluded_count})",
    )
    _notify_user(db, wi.assigned_officer_id, "n_approved", wi.work_item_code)
    audit(
        db,
        admin_user.login_id,
        "consolidated_admin_final_approved",
        wi.work_item_code,
        resolved_complaints=resolved_count,
        excluded_complaints=excluded_count,
    )
    db.commit()
    return serialize_work_item(db, wi, admin_user)


def get_linked_work_item_map(db: Session, complaint_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Batch map complaint_id -> {work_item_code, status, member_status} for staff queue collapsing."""
    if not complaint_ids:
        return {}
    rows = (
        db.query(ConsolidatedWorkItemMember, ConsolidatedWorkItem)
        .join(ConsolidatedWorkItem, ConsolidatedWorkItem.id == ConsolidatedWorkItemMember.work_item_id)
        .filter(
            ConsolidatedWorkItemMember.complaint_id.in_(complaint_ids),
            ConsolidatedWorkItemMember.status.in_(("active", "resolved_with_group")),
        )
        .all()
    )
    out: dict[int, dict[str, Any]] = {}
    for mem, wi in rows:
        out[mem.complaint_id] = {
            "work_item_code": wi.work_item_code,
            "work_item_status": wi.status,
            "member_status": mem.status,
        }
    return out


def citizen_work_item_progress(db: Session, group_id: int, complaint_id: int) -> dict[str, Any] | None:
    """Strictly non-PII, non-GPS consolidated repair progress for citizen complaint tracking."""
    wi = db.query(ConsolidatedWorkItem).filter_by(group_id=group_id).first()
    if not wi:
        return None
    mem = db.query(ConsolidatedWorkItemMember).filter_by(work_item_id=wi.id, complaint_id=complaint_id).first()
    if not mem:
        return None
    linked_count = (
        db.query(ConsolidatedWorkItemMember.id)
        .filter(
            ConsolidatedWorkItemMember.work_item_id == wi.id,
            ConsolidatedWorkItemMember.status.in_(("active", "resolved_with_group")),
        )
        .count()
    )
    out: dict[str, Any] = {
        "work_item_code": wi.work_item_code,
        "work_item_status": wi.status,
        "member_status": mem.status,
        "linked_count": linked_count,
        "updated_at": wi.updated_at,
    }
    if wi.status == "Resolved" and mem.status == "resolved_with_group":
        out["resolution_summary"] = wi.resolution_summary
        out["resolved_at"] = wi.resolved_at
    return out


def serialize_work_item(db: Session, wi: ConsolidatedWorkItem, user: User) -> dict[str, Any]:
    group = db.get(GrievanceGroup, wi.group_id)
    members = (
        db.query(ConsolidatedWorkItemMember)
        .filter_by(work_item_id=wi.id)
        .order_by(ConsolidatedWorkItemMember.id.asc())
        .all()
    )
    cids = [m.complaint_id for m in members]
    comps = {c.id: c for c in db.query(Complaint).filter(Complaint.id.in_(cids)).all()} if cids else {}
    users_by_id = {u.id: u for u in db.query(User).all()}
    officer = users_by_id.get(wi.assigned_officer_id) if wi.assigned_officer_id else None
    verifier = users_by_id.get(wi.verifier_id) if wi.verifier_id else None

    active_phones: set[str] = set()
    active_no_phone = 0
    linked_count = 0
    excluded_count = 0
    member_rows = []
    locations: list[str] = []

    for m in members:
        c = comps.get(m.complaint_id)
        if not c:
            continue
        if _is_unreviewed_sensitive(c) and user.role != "admin":
            continue
        if m.status in ("active", "resolved_with_group"):
            linked_count += 1
            if c.phone:
                active_phones.add(c.phone)
            else:
                active_no_phone += 1
            loc_str = ", ".join(p for p in (c.ward, c.area, c.street, c.landmark) if p)
            if loc_str and loc_str not in locations:
                locations.append(loc_str)
        elif m.status == "excluded":
            excluded_count += 1

        member_rows.append({
            "complaint_ref": ref(c),
            "title": c.title,
            "status": c.status,
            "member_status": m.status,
            "area": c.area,
            "ward": c.ward,
            "street": c.street,
            "landmark": c.landmark,
            "urgency": c.urgency,
            "language": c.language,
            "exclusion_reason": m.exclusion_reason,
            "excluded_by": m.excluded_by,
            "excluded_at": m.excluded_at,
            "resolved_at": m.resolved_at,
            "phone_masked": f"******{c.phone[-4:]}" if c.phone and user.role == "admin" else "",
        })

    history = [
        {
            "previous_status": h.previous_status,
            "new_status": h.new_status,
            "actor": h.actor,
            "actor_role": h.actor_role,
            "action": h.action,
            "note": h.note,
            "at": h.at,
        }
        for h in db.query(ConsolidatedWorkItemHistory)
        .filter_by(work_item_id=wi.id)
        .order_by(ConsolidatedWorkItemHistory.id.asc())
        .all()
    ]
    reports = []
    for r in (
        db.query(ConsolidatedWorkItemReport)
        .filter_by(work_item_id=wi.id)
        .order_by(ConsolidatedWorkItemReport.id.asc())
        .all()
    ):
        txt = r.text
        if r.kind == "ai_verification":
            parsed = _parse_wi_ai_report(r.text)
            if parsed and isinstance(parsed.get("summary"), str):
                txt = parsed["summary"]
        reports.append({
            "id": r.id,
            "kind": r.kind,
            "result": r.result,
            "text": txt,
            "by": users_by_id[r.user_id].login_id if r.user_id in users_by_id else ("ai_verifier" if r.kind == "ai_verification" else "staff"),
            "at": r.at,
        })
    ev_rows = [
        {
            "id": e.id,
            "kind": e.kind,
            "by": users_by_id[e.user_id].login_id if e.user_id in users_by_id else "staff",
            "latitude": e.latitude,
            "longitude": e.longitude,
            "location": e.location_text or ("Location unavailable / unverified" if e.latitude is None else None),
            "gps_available": bool((e.exif_meta or {}).get("gps_available", e.latitude is not None and e.longitude is not None)),
            "gps_status": (e.exif_meta or {}).get("gps_status", "device_reported" if (e.latitude is not None and e.longitude is not None) else "unavailable"),
            "gps_verified": False,
            "captured_at": e.captured_at,
            "received_at": e.received_at,
            "sha256": e.sha256,
            "flags": list(e.flags or []),
        }
        for e in db.query(ConsolidatedWorkItemEvidence)
        .filter_by(work_item_id=wi.id)
        .order_by(ConsolidatedWorkItemEvidence.id.asc())
        .all()
    ]

    ai_ver = _get_latest_wi_ai_verification(db, wi.id, wi.work_item_code)
    esc_info = _get_wi_escalation_info(db, wi.id)
    return {
        "id": wi.id,
        "work_item_code": wi.work_item_code,
        "ai_verification_status": ai_ver["verdict"] if ai_ver else None,
        "ai_verification": ai_ver,
        "escalated_to_verifier": bool(esc_info and esc_info["pending"]),
        "escalation": esc_info,
        "group_code": group.group_code if group else None,
        "category": wi.category,
        "subcategory": wi.subcategory,
        "department": wi.department,
        "title": wi.title,
        "location_label": wi.location_label,
        "affected_locations": locations,
        "priority_level": wi.priority_level,
        "status": wi.status,
        "linked_complaint_count": linked_count,
        "excluded_complaint_count": excluded_count,
        "affected_citizen_count": len(active_phones) + active_no_phone,
        "confidence_level": group.confidence_level if group else None,
        "confidence_score": group.confidence_score if group else None,
        "grouping_reasons": list(group.explanation or []) if group else [],
        "assigned_officer_id": wi.assigned_officer_id,
        "assigned_officer_login": officer.login_id if officer else None,
        "assigned_officer_name": officer.name if officer else None,
        "verifier_login": verifier.login_id if verifier else None,
        "quality": wi.quality,
        "resolution_summary": wi.resolution_summary,
        "last_verifier_note": wi.last_verifier_note,
        "last_admin_note": wi.last_admin_note,
        "assigned_at": wi.assigned_at,
        "started_at": wi.started_at,
        "submitted_at": wi.submitted_at,
        "verified_at": wi.verified_at,
        "resolved_at": wi.resolved_at,
        "created_at": wi.created_at,
        "updated_at": wi.updated_at,
        "members": member_rows,
        "history": history,
        "reports": reports,
        "evidence": ev_rows,
    }


def list_work_items(
    db: Session,
    user: User,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    q = db.query(ConsolidatedWorkItem)
    if user.role == "officer":
        q = q.filter(ConsolidatedWorkItem.assigned_officer_id == user.id)
    if status:
        q = q.filter(ConsolidatedWorkItem.status == status)
    rows = q.order_by(ConsolidatedWorkItem.updated_at.desc(), ConsolidatedWorkItem.id.desc()).all()
    if user.role == "verifier":
        rows = [wi for wi in rows if _has_ever_been_escalated_wi(db, wi.id)]
    return [serialize_work_item(db, wi, user) for wi in rows]


def get_work_item_detail(db: Session, work_item_code: str, user: User) -> dict[str, Any]:
    wi = _find_wi(db, work_item_code)
    if user.role == "officer" and wi.assigned_officer_id != user.id:
        raise HTTPException(404, "not_found")
    if user.role == "verifier" and not _has_ever_been_escalated_wi(db, wi.id):
        raise HTTPException(404, "not_found")
    return serialize_work_item(db, wi, user)


def get_evidence_path(db: Session, evidence_id: int, user: User) -> Path:
    e = db.get(ConsolidatedWorkItemEvidence, evidence_id)
    if not e:
        raise HTTPException(404, "not_found")
    wi = db.get(ConsolidatedWorkItem, e.work_item_id)
    if not wi:
        raise HTTPException(404, "not_found")
    if user.role == "officer" and wi.assigned_officer_id != user.id:
        raise HTTPException(404, "not_found")
    if user.role == "verifier" and not _has_ever_been_escalated_wi(db, wi.id):
        raise HTTPException(404, "not_found")
    return evidence.resolve_evidence_file(e.path, ".jpg")
