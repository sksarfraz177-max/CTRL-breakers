"""Phase 2C: Admin-only Backend Policy Management API endpoints.

All routes require the existing `role("admin")` dependency.
No citizen PII is ever exposed through policy endpoints.
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database import get_db
from models import PolicyVersion, User
from schemas import (
    PolicyArchiveIn,
    PolicyCreateIn,
    PolicyPublishIn,
    PolicyReturnIn,
    PolicyRollbackIn,
    PolicyUpdateIn,
)
from security import role
from services import policy_service

router = APIRouter(prefix="/admin/policies", tags=["Policy Management"])
admin = role("admin")


@router.get("")
def list_policies(a: User = Depends(admin), db: Session = Depends(get_db)):
    rows = db.query(PolicyVersion).order_by(PolicyVersion.version_number.desc(), PolicyVersion.id.desc()).all()
    active = policy_service.get_active_policy(db)
    return {
        "active_policy_id": active.id if active else None,
        "active_version_number": active.version_number if active else None,
        "policies": [policy_service.serialize_policy(r) for r in rows],
    }


@router.get("/active")
def active_policy(a: User = Depends(admin), db: Session = Depends(get_db)):
    return policy_service.resolve_effective_policy(db)


@router.get("/{policy_id}")
def get_policy(policy_id: int, a: User = Depends(admin), db: Session = Depends(get_db)):
    pv = policy_service._get_or_404(db, policy_id)
    return policy_service.serialize_policy(pv, include_document=True)


@router.post("")
def create_policy_draft(body: PolicyCreateIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    pv = policy_service.create_draft(
        db,
        name=body.name,
        description=body.description,
        policy_document=body.policy_document,
        admin_login=a.login_id,
        base_policy_id=body.base_policy_id,
    )
    return policy_service.serialize_policy(pv, include_document=True)


@router.put("/{policy_id}")
def update_policy_draft(policy_id: int, body: PolicyUpdateIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    pv = policy_service.update_draft(
        db,
        policy_id,
        admin_login=a.login_id,
        name=body.name,
        description=body.description,
        policy_document=body.policy_document,
    )
    return policy_service.serialize_policy(pv, include_document=True)


@router.post("/{policy_id}/submit-review")
def submit_policy_review(policy_id: int, a: User = Depends(admin), db: Session = Depends(get_db)):
    pv = policy_service.submit_for_review(db, policy_id, admin_login=a.login_id)
    return policy_service.serialize_policy(pv)


@router.post("/{policy_id}/return")
def return_policy(policy_id: int, body: PolicyReturnIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    pv = policy_service.return_to_draft(db, policy_id, admin_login=a.login_id, reason=body.reason)
    return policy_service.serialize_policy(pv)


@router.get("/{policy_id}/conflicts")
def policy_conflicts_view(policy_id: int, a: User = Depends(admin), db: Session = Depends(get_db)):
    return policy_service.get_policy_conflicts(db, policy_id)


@router.get("/{policy_id}/diff")
def policy_diff_view(
    policy_id: int,
    against: int | None = Query(None, ge=1),
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return policy_service.get_policy_diff(db, policy_id, against_id=against)


@router.post("/{policy_id}/publish")
def publish_policy(policy_id: int, body: PolicyPublishIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    pv, report, superseded_ids = policy_service.publish_policy(
        db,
        policy_id,
        admin_login=a.login_id,
        effective_from=body.effective_from,
        acknowledgements=[ack.model_dump() for ack in body.acknowledgements],
    )
    return {
        "policy": policy_service.serialize_policy(pv),
        "superseded_ids": superseded_ids,
        "conflict_summary": report["summary"],
    }


@router.post("/{policy_id}/rollback")
def rollback_policy(policy_id: int, body: PolicyRollbackIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    new_pv, report, superseded_ids = policy_service.rollback_policy(
        db,
        policy_id,
        admin_login=a.login_id,
        reason=body.reason,
        effective_from=body.effective_from,
        acknowledgements=[ack.model_dump() for ack in body.acknowledgements],
    )
    return {
        "policy": policy_service.serialize_policy(new_pv, include_document=True),
        "superseded_ids": superseded_ids,
        "conflict_summary": report["summary"],
    }


@router.post("/{policy_id}/archive")
def archive_policy(
    policy_id: int,
    body: PolicyArchiveIn = PolicyArchiveIn(),
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    pv = policy_service.archive_draft(db, policy_id, admin_login=a.login_id, reason=body.reason)
    return policy_service.serialize_policy(pv)
