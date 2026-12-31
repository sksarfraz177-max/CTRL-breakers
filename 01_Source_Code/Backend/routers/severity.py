"""Civic Severity Intelligence (CSI) API: explainable priority assessment & Admin overrides."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from database import get_db
from models import User
from routers.staff import visible_to
from security import current_user, role
from services import severity_engine
from services.workflow import find

router = APIRouter(prefix="/severity", tags=["Civic Severity Intelligence"])
admin = role("admin")


class PriorityOverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    priority_level: str = Field(pattern="^(critical|high|medium|low)$")
    reason: str = Field(min_length=5, max_length=1000)


class ThresholdsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    critical: int = Field(ge=30, le=100)
    high: int = Field(ge=20, le=99)
    medium: int = Field(ge=10, le=98)


@router.get("/complaints/{complaint_ref}")
def get_severity(
    complaint_ref: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    c = visible_to(db, user, complaint_ref)
    return severity_engine.get_complaint_severity(db, c, user)


@router.post("/complaints/{complaint_ref}/override")
def override_severity(
    complaint_ref: str,
    body: PriorityOverrideIn,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    return severity_engine.admin_override(
        db,
        c,
        priority_level=body.priority_level,
        reason=body.reason,
        admin_user=a,
    )


@router.post("/complaints/{complaint_ref}/recalculate")
def recalculate_severity(
    complaint_ref: str,
    clear_override: bool = False,
    a: User = Depends(admin),
    db: Session = Depends(get_db),
):
    c = find(db, complaint_ref)
    severity_engine.assess_and_record(
        db,
        c,
        trigger="manual_recalc",
        actor=a.login_id,
        clear_override=clear_override,
    )
    db.commit()
    return severity_engine.get_complaint_severity(db, c, a)


@router.get("/thresholds")
def get_thresholds(a: User = Depends(admin), db: Session = Depends(get_db)):
    return severity_engine.get_thresholds(db)


@router.put("/thresholds")
def put_thresholds(body: ThresholdsIn, a: User = Depends(admin), db: Session = Depends(get_db)):
    return severity_engine.set_thresholds(
        db,
        critical=body.critical,
        high=body.high,
        medium=body.medium,
        admin_login=a.login_id,
    )
