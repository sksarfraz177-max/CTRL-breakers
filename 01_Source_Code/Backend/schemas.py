from datetime import datetime, timedelta, timezone
import math
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from catalog import CATEGORIES
from config import max_gps_accuracy_metres

PHONE = r"^[6-9]\d{9}$"
_WS_RE = re.compile(r"\s+")
_GPS_MAX_AGE = timedelta(hours=24)
_GPS_MAX_FUTURE = timedelta(minutes=10)


def _reject_bool_number(value):
    if isinstance(value, bool):
        raise ValueError("invalid_gps")
    return value


def _validate_gps_timestamp(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("invalid_gps_timestamp")
    ts = value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo is not None else value
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    if ts > now_utc + _GPS_MAX_FUTURE or ts < now_utc - _GPS_MAX_AGE:
        raise ValueError("invalid_gps_timestamp")
    return ts


class OtpSend(BaseModel):
    phone: str = Field(pattern=PHONE)


class OtpVerify(OtpSend):
    code: str = Field(pattern=r"^\d{6}$")
    purpose: str = Field("submit", pattern="^(submit|track|feedback|reopen)$")


class ComplaintCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=4000)
    language: str = Field("en", pattern="^(en|hi|mr)$")
    category: str | None = None
    subcategory: str | None = None
    area: str = Field("", max_length=120)
    street: str = Field("", max_length=160)
    landmark: str = Field("", max_length=160)
    ward: str = Field("", max_length=40)
    address: str = Field("", max_length=500)
    clarification_answer: str = Field("", max_length=1000)
    latitude: float = Field(..., ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(..., ge=-180, le=180, allow_inf_nan=False)
    gps_accuracy: float = Field(..., gt=0, allow_inf_nan=False)
    gps_captured_at: datetime
    otp_token: str
    idempotency_key: str | None = Field(None, min_length=16, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    custom_fields: dict[str, str | int | float | bool | None] | None = None

    @field_validator("latitude", "longitude", "gps_accuracy", mode="before")
    @classmethod
    def _reject_bool_gps(cls, value):
        if value is None:
            raise ValueError("gps_required")
        return _reject_bool_number(value)

    @field_validator("gps_accuracy")
    @classmethod
    def _check_gps_accuracy(cls, value: float):
        if not math.isfinite(value) or value <= 0:
            raise ValueError("invalid_gps")
        if value > max_gps_accuracy_metres():
            raise ValueError("gps_accuracy_too_low")
        return value

    @field_validator("gps_captured_at")
    @classmethod
    def _check_gps_captured_at(cls, value: datetime):
        return _validate_gps_timestamp(value)

    @field_validator("title", "description")
    @classmethod
    def _min_non_whitespace(cls, value: str, info):
        mins = {"title": 3, "description": 10}
        if len(_WS_RE.sub("", value)) < mins[info.field_name]:
            raise ValueError(f"{info.field_name} must contain at least {mins[info.field_name]} non-whitespace characters")
        return value

    @model_validator(mode="after")
    def _validate_location_and_taxonomy(self):
        loc_vals = (self.area, self.street, self.landmark, self.ward, self.address)
        if not any(len(_WS_RE.sub("", v)) >= 2 for v in loc_vals):
            raise ValueError("Provide at least one location detail (area, street, landmark, ward, or address)")
        if self.category is not None:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", self.category):
                raise ValueError(f"Invalid category: {self.category}")
            if self.category in CATEGORIES and self.subcategory is not None:
                allowed = CATEGORIES[self.category]["subs"]
                if self.subcategory not in allowed and self.subcategory != "general":
                    raise ValueError(f"Invalid subcategory '{self.subcategory}' for category '{self.category}'")
            elif self.subcategory is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", self.subcategory):
                raise ValueError(f"Invalid subcategory: {self.subcategory}")
        return self


class Analyze(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    text: str = Field(min_length=3, max_length=4000)
    language: str = "en"
    area: str = ""
    latitude: float | None = Field(None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(None, ge=-180, le=180, allow_inf_nan=False)

    @field_validator("latitude", "longitude", mode="before")
    @classmethod
    def _reject_bool_opt_gps(cls, value):
        return _reject_bool_number(value) if value is not None else None

    @field_validator("text")
    @classmethod
    def _text_not_blank(cls, value: str):
        if not value:
            raise ValueError("text must not be empty or whitespace-only")
        return value


class UnderstandRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    text: str = Field(min_length=3, max_length=4000)
    language: str = Field("en", pattern="^(en|hi|mr)$")
    area: str = Field("", max_length=120)
    street: str = Field("", max_length=160)
    landmark: str = Field("", max_length=160)
    ward: str = Field("", max_length=40)
    address: str = Field("", max_length=500)
    latitude: float | None = Field(None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(None, ge=-180, le=180, allow_inf_nan=False)
    clarification_answer: str = Field("", max_length=1000)
    asked_questions: list[str] = Field(default_factory=list, max_length=12)
    category: str | None = Field(None, max_length=100)
    subcategory: str | None = Field(None, max_length=100)

    @field_validator("latitude", "longitude", mode="before")
    @classmethod
    def _reject_bool_opt_gps_u(cls, value):
        return _reject_bool_number(value) if value is not None else None

    @field_validator("text")
    @classmethod
    def _understand_text_not_blank(cls, value: str):
        if not value:
            raise ValueError("text must not be empty or whitespace-only")
        return value

    @model_validator(mode="after")
    def _validate_understand_taxonomy(self):
        if self.category is not None:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", self.category):
                raise ValueError(f"Invalid category: {self.category}")
            if self.category in CATEGORIES and self.subcategory is not None:
                allowed = CATEGORIES[self.category]["subs"]
                if self.subcategory not in allowed and self.subcategory != "general":
                    raise ValueError(f"Invalid subcategory '{self.subcategory}' for category '{self.category}'")
            elif self.subcategory is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", self.subcategory):
                raise ValueError(f"Invalid subcategory: {self.subcategory}")
        return self


class Track(BaseModel):
    complaint_id: str
    tracking_code: str = ""
    otp_token: str = ""


class FeedbackIn(Track):
    rating: int = Field(ge=1, le=5)
    comment: str = Field("", max_length=1000)


class Reopen(Track):
    reason: str = Field(min_length=5, max_length=1000)


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    language: str = "en"
    complaint_id: str = ""
    tracking_code: str = ""


class Login(BaseModel):
    login_id: str
    password: str


class Forgot(BaseModel):
    login_id: str


class Password(BaseModel):
    old: str
    new: str = Field(min_length=8)


class Note(BaseModel):
    text: str = Field(min_length=5, max_length=2000)


class Inspection(Note):
    result: str = Field(pattern="^(genuine|not_found|false_report|disputed)$")


class Review(Note):
    approve: bool
    quality: int = Field(3, ge=1, le=5)


class NewUser(BaseModel):
    login_id: str = Field(min_length=3, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=100)
    role: str = Field(pattern="^(officer|verifier|supervisor|senior_officer)$")  # there is no way to create another admin
    department: str = ""
    password: str = Field(min_length=8)


class UserPatch(BaseModel):
    active: bool | None = None
    password: str | None = Field(None, min_length=8)


class Assign(BaseModel):
    officer_id: int


class Visibility(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)
    visible: bool
    public_note: str | None = Field(None, max_length=1000)
    public_photos: bool = False


class Decision(Note):
    action: str = Field(pattern="^(accept|uphold_false|reinspect|review_ok|final_approve|return_rework|escalate_verification)$")


class SettingsIn(BaseModel):
    milestones: list[int] = Field(min_length=1)
    milestone_rewards: list[int] = Field(min_length=1)
    monthly_amount: int = Field(ge=0)
    min_resolutions: int = Field(ge=1)
    weights: dict[str, float]

    @field_validator("milestones")
    @classmethod
    def _positive_milestones(cls, values: list[int]):
        if any(v <= 0 for v in values):
            raise ValueError("milestone thresholds must be positive integers")
        return values

    @field_validator("milestone_rewards")
    @classmethod
    def _non_negative_rewards(cls, values: list[int]):
        if any(v < 0 for v in values):
            raise ValueError("milestone rewards must be non-negative integers")
        return values

    @field_validator("weights")
    @classmethod
    def _finite_non_negative_weights(cls, values: dict[str, float]):
        for k, v in values.items():
            if isinstance(v, bool) or not math.isfinite(v) or v < 0:
                raise ValueError(f"weight '{k}' must be a finite non-negative number")
        return values


class Approve(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    officer_id: int


class SlaPolicyIn(BaseModel):
    overrides: dict[str, int | None]

    @field_validator("overrides", mode="before")
    @classmethod
    def _validate_sla_overrides(cls, values):
        if not isinstance(values, dict):
            raise ValueError("overrides must be an object mapping category keys to hours or null")
        for k, v in values.items():
            if k not in CATEGORIES:
                raise ValueError(f"Unknown category: {k}")
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, int) or v < 1 or v > 2160:
                raise ValueError(f"SLA override for '{k}' must be an integer between 1 and 2160 hours")
        return values


class ConflictAckIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: str = Field(min_length=1, max_length=100)
    path: str = Field(min_length=1, max_length=240)
    reason: str = Field(min_length=5, max_length=500)


class PolicyCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(None, max_length=1000)
    policy_document: dict | None = None
    base_policy_id: int | None = Field(None, ge=1)


class DepartmentTaskCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    department: str = Field(min_length=2, max_length=100)
    role: str = Field("supporting", pattern="^(lead|supporting)$")
    assigned_officer_id: int | None = Field(None, ge=1)
    notes: str | None = Field(None, max_length=2000)
    sla_hours: int | None = Field(None, ge=1, le=2160)
    depends_on_task_ids: list[int] = Field(default_factory=list, max_length=20)


class DepartmentTaskUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role: str | None = Field(None, pattern="^(lead|supporting)$")
    status: str | None = Field(None, pattern="^(pending|assigned|in_progress|blocked|completed|cancelled)$")
    assigned_officer_id: int | None = Field(None, ge=1)
    clear_officer: bool = False
    notes: str | None = Field(None, max_length=2000)
    sla_hours: int | None = Field(None, ge=1, le=2160)
    reason: str | None = Field(None, max_length=500)


class DepartmentTaskDependencyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    depends_on_task_id: int = Field(ge=1)


class OfficerTaskUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: str | None = Field(None, pattern="^(pending|assigned|in_progress|blocked|completed|cancelled)$")
    notes: str | None = Field(None, max_length=2000)
    reason: str | None = Field(None, max_length=500)


class CoordinationDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dedup_key: str = Field(min_length=3, max_length=200)
    complaint_ref: str = Field(min_length=4, max_length=30)
    recommendation_type: str = Field(
        pattern="^(department_escalation|admin_intervention|dependency_resolution|reassignment_review)$"
    )
    decision: str = Field(pattern="^(approve|escalate|dismiss)$")
    reason: str = Field(min_length=5, max_length=500)


class FollowUpDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    complaint_ref: str = Field(min_length=4, max_length=30)
    trigger_type: str = Field(
        pattern="^(approaching_sla|overdue_sla|task_no_progress|blocked_task|missing_citizen_info|repeated_delay)$"
    )
    audience: str = Field("citizen", pattern="^(citizen|officer|department)$")
    language: str = Field("en", pattern="^(en|hi|mr)$")
    task_id: int | None = Field(None, ge=1)
    message_text: str | None = Field(None, max_length=2000)


class FollowUpUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message_text: str | None = Field(None, max_length=2000)
    review_note: str | None = Field(None, max_length=500)
    mark_in_review: bool = False


class FollowUpDismissIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=5, max_length=500)


class FollowUpOfficerResponseIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    response: str = Field(min_length=5, max_length=2000)


class PolicyUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(None, min_length=2, max_length=120)
    description: str | None = Field(None, max_length=1000)
    policy_document: dict | None = None


class PolicyReturnIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=5, max_length=1000)


class PolicyArchiveIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str | None = Field(None, max_length=1000)


class PolicyPublishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effective_from: datetime | None = None
    acknowledgements: list[ConflictAckIn] = Field(default_factory=list, max_length=100)


class PolicyRollbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=5, max_length=1000)
    effective_from: datetime | None = None
    acknowledgements: list[ConflictAckIn] = Field(default_factory=list, max_length=100)
