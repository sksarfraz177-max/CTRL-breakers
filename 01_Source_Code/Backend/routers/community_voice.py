"""Community Voice Intelligence API: RBAC-scoped common grievance groups & consolidated work items."""
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from database import get_db
from models import Complaint, GrievanceGroup, GrievanceGroupMember, User
from routers.staff import visible_to
from security import current_user, limit, role
from services import community_voice, consolidated
from services.workflow import find

router = APIRouter(prefix="/community", tags=["Community Voice"])
admin = role("admin")
officer = role("officer")
verifier = role("verifier")


class GroupDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: str = Field(pattern="^(confirm|reject)$")
    note: str = Field(min_length=5, max_length=1000)


class WorkItemAssignIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    officer_id: int
    note: str = Field(default="", max_length=1000)


class WorkItemNoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=5, max_length=2000)


class WorkItemExcludeIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=5, max_length=1000)


class WorkItemReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    approve: bool
    quality: int = Field(default=3, ge=1, le=5)
    text: str = Field(min_length=5, max_length=2000)


class WorkItemFinalDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: str = Field(pattern="^(final_approve|return_rework)$")
    note: str = Field(min_length=5, max_length=2000)
    excluded_refs: list[str] = Field(default_factory=list, max_length=100)


@router.get("/groups")
def get_groups(
    status: str = Query("", max_length=30),
    category: str = Query("", max_length=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return community_voice.list_groups(
        db,
        user,
        status=status.strip() or None,
        category=category.strip() or None,
    )


@router.get("/groups/{group_code}")
def get_group_detail(
    group_code: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    g = db.query(GrievanceGroup).filter_by(group_code=group_code.strip().upper()).first()
    if not g:
        raise HTTPException(404, "not_found")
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
            raise HTTPException(404, "not_found")
    return community_voice.serialize_group(db, g, user)


@router.get("/complaints/{complaint_ref}")
def get_complaint_group(
    complaint_ref: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    c = visible_to(db, user, complaint_ref)
    if c.sensitive and c.human_reviewed is not True and user.role != "admin":
        return {"group": None}
    mem = (
        db.query(GrievanceGroupMember)
        .filter(
            GrievanceGroupMember.complaint_id == c.id,
            GrievanceGroupMember.match_status != "rejected",
        )
        .order_by(GrievanceGroupMember.id.desc())
        .first()
    )
    if not mem:
        return {"group": None}
    g = db.get(GrievanceGroup, mem.group_id)
    if not g:
        return {"group": None}
    return {"group": community_voice.serialize_group(db, g, user), "member_status": mem.match_status}


@router.post("/groups/{group_code}/members/{complaint_ref}/decision")
def decide_group_member(
    group_code: str,
    complaint_ref: str,
    body: GroupDecisionIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    return community_voice.decide_member(
        db,
        group_code=group_code,
        complaint_id=c.id,
        decision=body.decision,
        note=body.note,
        admin_user=a,
    )


@router.post("/groups/{group_code}/decision")
def decide_entire_group(
    group_code: str,
    body: GroupDecisionIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return community_voice.decide_group(
        db,
        group_code=group_code,
        decision=body.decision,
        note=body.note,
        admin_user=a,
    )


# ── Consolidated Work Items (one coordinated repair task per confirmed group) ──

@router.get("/work-items")
def list_work_items(
    status: str = Query("", max_length=40),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return consolidated.list_work_items(db, user, status=status.strip() or None)


@router.get("/work-items/{work_item_code}")
def get_work_item(
    work_item_code: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return consolidated.get_work_item_detail(db, work_item_code, user)


@router.post("/work-items/{work_item_code}/assign")
def assign_work_item(
    work_item_code: str,
    body: WorkItemAssignIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return consolidated.assign_officer(
        db,
        work_item_code=work_item_code,
        officer_id=body.officer_id,
        note=body.note,
        admin_user=a,
    )


@router.post("/work-items/{work_item_code}/members/{complaint_ref}/exclude")
def exclude_work_item_member(
    work_item_code: str,
    complaint_ref: str,
    body: WorkItemExcludeIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    return consolidated.exclude_member(
        db,
        work_item_code=work_item_code,
        complaint_id=c.id,
        reason=body.reason,
        admin_user=a,
    )


@router.post("/work-items/{work_item_code}/start")
def start_work_item(
    work_item_code: str,
    o: User = Depends(officer),
    db: Session = Depends(get_db),
):
    return consolidated.start_work(db, work_item_code=work_item_code, officer_user=o)


@router.post("/work-items/{work_item_code}/progress")
def progress_work_item(
    work_item_code: str,
    body: WorkItemNoteIn,
    o: User = Depends(officer),
    db: Session = Depends(get_db),
):
    return consolidated.add_progress(db, work_item_code=work_item_code, text=body.text, officer_user=o)


@router.post("/work-items/{work_item_code}/evidence")
def upload_work_item_evidence(
    work_item_code: str,
    kind: str = Form("after", pattern="^(before|after)$"),
    latitude: float | None = Form(None, ge=-90, le=90, allow_inf_nan=False),
    longitude: float | None = Form(None, ge=-180, le=180, allow_inf_nan=False),
    accuracy: float | None = Form(None, ge=0, allow_inf_nan=False),
    gps_available: bool = Form(True),
    captured_at: datetime = Form(...),
    photo: UploadFile = File(...),
    o: User = Depends(officer),
    db: Session = Depends(get_db),
):
    limit(f"cgevid:{o.id}", 30, 600)
    return consolidated.save_evidence(
        db,
        work_item_code=work_item_code,
        kind=kind,
        latitude=latitude,
        longitude=longitude,
        accuracy=accuracy,
        gps_available=gps_available,
        captured_at=captured_at,
        photo=photo,
        user=o,
    )


@router.post("/work-items/{work_item_code}/inspect-photo")
def upload_work_item_inspection_photo(
    work_item_code: str,
    latitude: float | None = Form(None, ge=-90, le=90, allow_inf_nan=False),
    longitude: float | None = Form(None, ge=-180, le=180, allow_inf_nan=False),
    accuracy: float | None = Form(None, ge=0, allow_inf_nan=False),
    gps_available: bool = Form(True),
    captured_at: datetime = Form(...),
    photo: UploadFile = File(...),
    v: User = Depends(verifier),
    db: Session = Depends(get_db),
):
    limit(f"cgvphoto:{v.id}", 30, 600)
    return consolidated.save_evidence(
        db,
        work_item_code=work_item_code,
        kind="inspection",
        latitude=latitude,
        longitude=longitude,
        accuracy=accuracy,
        gps_available=gps_available,
        captured_at=captured_at,
        photo=photo,
        user=v,
    )


@router.get("/work-items/evidence/{evidence_id}/photo")
def get_work_item_evidence_photo(
    evidence_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    file_path = consolidated.get_evidence_path(db, evidence_id, user)
    return FileResponse(
        file_path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": 'inline; filename="cg-evidence.jpg"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/work-items/{work_item_code}/submit")
def submit_work_item(
    work_item_code: str,
    body: WorkItemNoteIn,
    o: User = Depends(officer),
    db: Session = Depends(get_db),
):
    return consolidated.submit_resolution(db, work_item_code=work_item_code, text=body.text, officer_user=o)


@router.post("/work-items/{work_item_code}/review")
def review_work_item(
    work_item_code: str,
    body: WorkItemReviewIn,
    v: User = Depends(verifier),
    db: Session = Depends(get_db),
):
    return consolidated.verify_work_item(
        db,
        work_item_code=work_item_code,
        approve=body.approve,
        quality=body.quality,
        text=body.text,
        verifier_user=v,
    )


@router.post("/work-items/{work_item_code}/escalate")
def escalate_work_item_route(
    work_item_code: str,
    body: WorkItemNoteIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return consolidated.escalate_work_item(
        db,
        work_item_code=work_item_code,
        note=body.text,
        admin_user=a,
    )


@router.post("/work-items/{work_item_code}/final-decide")
def final_decide_work_item(
    work_item_code: str,
    body: WorkItemFinalDecisionIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    return consolidated.final_decide(
        db,
        work_item_code=work_item_code,
        action=body.action,
        note=body.note,
        excluded_refs=body.excluded_refs,
        admin_user=a,
    )
