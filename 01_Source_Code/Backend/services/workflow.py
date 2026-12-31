from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from catalog import CATEGORIES
from models import Complaint, Notification, Setting, StatusHistory, User
from security import audit


def get_sla_overrides(db: Session) -> dict[str, int]:
    """Return validated per-category SLA-hour overrides from the Setting table."""
    row = db.get(Setting, "category_sla")
    raw = row.value if row and isinstance(row.value, dict) else {}
    out: dict[str, int] = {}
    for k, v in raw.items():
        if k in CATEGORIES and isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 2160:
            out[k] = v
    return out


def effective_sla(db: Session, category: str) -> int:
    """Return active versioned policy SLA if published, else legacy override, else catalog default."""
    from services import policy_service

    active = policy_service.get_active_policy(db)
    if active is not None:
        sla_map = policy_service.extract_sla_map(active.policy_document)
        if category in sla_map:
            return sla_map[category]
    overrides = get_sla_overrides(db)
    if category in overrides:
        return overrides[category]
    return int(CATEGORIES[category]["sla"])


def ref(c) -> str:
    return f"GRV-{1000 + c.id}"


def find(db: Session, complaint_id) -> Complaint:
    digits = str(complaint_id).upper().removeprefix("GRV-")
    c = db.get(Complaint, int(digits) - 1000) if digits.isdigit() and len(digits) < 12 else None
    if not c:
        raise HTTPException(404, "not_found")
    return c


def require_human_review(c: Complaint):
    """Fail closed for sensitive complaints until Main Admin completes human review."""
    if c.sensitive and c.human_reviewed is not True:
        raise HTTPException(409, "review_required")


def move(db: Session, c: Complaint, new: str, actor: str, reason: str = "", allowed=None):
    if allowed and c.status not in allowed:
        raise HTTPException(409, "invalid_status")
    db.add(StatusHistory(complaint_id=c.id, previous=c.status, new=new, actor=actor, reason=reason))
    audit(db, actor, "status", ref(c), previous=c.status, new=new)
    c.status = new


def notify(db: Session, key: str, c: Complaint, user_id=None, role=None):
    ids = [user_id] if user_id else [u.id for u in db.query(User).filter_by(role=role, active=True)]
    for uid in ids:
        db.add(Notification(user_id=uid, key=key, ref=ref(c)))


def staff_view(c: Complaint) -> dict:
    """Everything staff may see. The phone number is masked for every role."""
    from services.escalation_service import cycle_sla_snapshot
    out = {k: getattr(c, k) for k in (
        "title", "description", "language", "category", "subcategory", "department", "status", "created_at",
        "area", "street", "landmark", "ward", "address", "latitude", "longitude", "gps_accuracy", "gps_captured_at", "urgency", "sensitive", "human_reviewed", "duplicate_of", "recurrence_of", "relation_type",
        "verification_result", "officer_id", "sla_due", "resolved_at", "quality", "reopen_count", "visible",
        "public_note", "public_photos", "ai_trace")}
    sla_info = cycle_sla_snapshot(c)
    out.update(id=c.id, ref=ref(c), phone=f"******{c.phone[-4:]}" if c.phone else "",
               gps_trusted=False,
               sla_hours_left=sla_info["sla_hours_left"],
               breach_risk=sla_info["breach_risk"],
               active_cycle_number=sla_info["active_cycle_number"],
               original_sla_due=sla_info["original_sla_due"],
               cycle_sla_due=sla_info["cycle_sla_due"])
    return out


def redacted_sensitive_view(c: Complaint) -> dict:
    """Minimal safe stub for verifiers before Main Admin completes human review.

    Preserves the queue/detail blocked-pending-review workflow while withholding
    raw text, title, phone, private address, street/landmark/ward, area, GPS, and ai_trace.
    """
    from services.escalation_service import cycle_sla_snapshot
    sla_info = cycle_sla_snapshot(c)
    return {
        "id": c.id,
        "ref": ref(c),
        "title": "Sensitive complaint — pending Admin review",
        "description": "",
        "language": c.language,
        "category": c.category,
        "subcategory": c.subcategory,
        "department": c.department,
        "status": c.status,
        "created_at": c.created_at,
        "phone": "",
        "area": "",
        "street": None,
        "landmark": None,
        "ward": None,
        "address": None,
        "latitude": None,
        "longitude": None,
        "gps_accuracy": None,
        "gps_captured_at": None,
        "gps_trusted": False,
        "urgency": c.urgency,
        "sensitive": True,
        "human_reviewed": False,
        "duplicate_of": None,
        "recurrence_of": None,
        "relation_type": None,
        "verification_result": None,
        "officer_id": None,
        "sla_due": c.sla_due,
        "resolved_at": None,
        "quality": None,
        "reopen_count": 0,
        "visible": False,
        "public_note": None,
        "public_photos": False,
        "ai_trace": None,
        "sla_hours_left": sla_info["sla_hours_left"],
        "breach_risk": sla_info["breach_risk"],
        "active_cycle_number": sla_info["active_cycle_number"],
        "original_sla_due": sla_info["original_sla_due"],
        "cycle_sla_due": sla_info["cycle_sla_due"],
    }
