from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, CheckConstraint, Column, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, event, inspect

from database import Base


def now():
    """Naive UTC, so SQLite round-trips compare cleanly."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Complaint(Base):
    __tablename__ = "complaints"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=False)  # original text, never overwritten
    language = Column(String(20), default="en")
    category = Column(String(100), index=True)
    subcategory = Column(String(100))
    department = Column(String(100), index=True)
    status = Column(String(50), default="Submitted", index=True)
    created_at = Column(DateTime, default=now)
    phone = Column(String(15), index=True)
    citizen_id = Column(Integer, ForeignKey("citizen_accounts.id"), index=True)
    tracking_code = Column(String(64))
    area = Column(String(120))        # public, general location
    street = Column(String(160))      # optional street/road
    landmark = Column(String(160))    # optional nearby landmark
    ward = Column(String(40))         # optional ward number
    address = Column(Text)            # private
    latitude = Column(Float)
    longitude = Column(Float)
    gps_accuracy = Column(Float)          # device-reported accuracy in metres (unverified)
    gps_captured_at = Column(DateTime)    # device-reported capture time UTC (unverified)
    urgency = Column(String(20), default="medium")
    sensitive = Column(Boolean, default=False)
    human_reviewed = Column(Boolean, default=False)
    duplicate_of = Column(Integer, ForeignKey("complaints.id"), index=True)
    recurrence_of = Column(Integer, ForeignKey("complaints.id"), index=True)       # most recent previously Resolved matching complaint
    relation_type = Column(String(30))    # duplicate | recurrence | reopened | None
    verification_result = Column(String(60))
    officer_id = Column(Integer, ForeignKey("users.id"), index=True)
    sla_due = Column(DateTime)
    resolved_at = Column(DateTime)
    quality = Column(Integer)         # verifier rating of the resolution, 1-5
    reopen_count = Column(Integer, default=0)
    visible = Column(Boolean, default=False, index=True)
    public_note = Column(Text)
    public_photos = Column(Boolean, default=False)
    ai_trace = Column(JSON)
    policy_version_id = Column(Integer, ForeignKey("policy_versions.id"), index=True)
    policy_snapshot = Column(JSON)
    active_cycle_number = Column(Integer, default=1)
    cycle_sla_due = Column(DateTime)
    idempotency_key = Column(String(80), unique=True, index=True)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    login_id = Column(String(30), unique=True, nullable=False)
    name = Column(String(100), nullable=False)
    role = Column(String(20), nullable=False)  # officer | verifier | admin
    department = Column(String(100))
    password_hash = Column(String(200), nullable=False)
    language = Column(String(5), default="en")
    active = Column(Boolean, default=True)
    reset_requested = Column(Boolean, default=False)
    token_version = Column(Integer, default=0)


class OtpCode(Base):
    __tablename__ = "otp_codes"
    id = Column(Integer, primary_key=True)
    phone = Column(String(15), index=True)
    code_hash = Column(String(64))
    created_at = Column(DateTime, default=now)
    attempts = Column(Integer, default=0)
    used = Column(Boolean, default=False)


class OtpToken(Base):
    """Server-side tracking for single-use, purpose-bound citizen OTP tokens."""
    __tablename__ = "otp_tokens"
    id = Column(Integer, primary_key=True)
    jti_hash = Column(String(64), unique=True, nullable=False, index=True)
    phone = Column(String(15), nullable=False, index=True)
    purpose = Column(String(20), nullable=False)  # submit | track | feedback | reopen
    expires_at = Column(DateTime, nullable=False)
    consumed = Column(Boolean, nullable=False, default=False)
    consumed_at = Column(DateTime)
    created_at = Column(DateTime, default=now)


class StatusHistory(Base):
    __tablename__ = "status_history"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), index=True)
    previous = Column(String(50))
    new = Column(String(50))
    actor = Column(String(30))
    reason = Column(Text)
    at = Column(DateTime, default=now)


class Report(Base):
    """Inspection reports, work reports and resolution reviews."""
    __tablename__ = "reports"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    kind = Column(String(20))  # inspection | progress | review
    result = Column(String(60))
    text = Column(Text)
    at = Column(DateTime, default=now)


class Evidence(Base):
    """Rows and files are only ever added, so replacements stay auditable."""
    __tablename__ = "evidence"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), index=True)
    user_id = Column(Integer, ForeignKey("users.id"))  # null = citizen
    kind = Column(String(20))  # citizen | inspection | before | after
    path = Column(String(300))
    sha256 = Column(String(64), index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    accuracy = Column(Float)
    location_text = Column(String(300))
    captured_at = Column(DateTime)
    received_at = Column(DateTime, default=now)
    flags = Column(JSON, default=list)
    dhash = Column(String(16), index=True)
    exif_meta = Column(JSON)


class EvidenceClaim(Base):
    """Cross-worker unique claim table for officer evidence SHA-256 deduplication."""
    __tablename__ = "evidence_claims"
    sha256 = Column(String(64), primary_key=True)
    created_at = Column(DateTime, default=now)


class Feedback(Base):
    __tablename__ = "feedback"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), unique=True)
    rating = Column(Integer)
    comment = Column(Text)
    at = Column(DateTime, default=now)


class Audit(Base):
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True)
    actor = Column(String(30))
    action = Column(String(60), index=True)
    target = Column(String(60))
    detail = Column(JSON)
    at = Column(DateTime, default=now)


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    key = Column(String(40))  # translated by the frontend
    ref = Column(String(40))
    read = Column(Boolean, default=False)
    at = Column(DateTime, default=now)


class Setting(Base):
    __tablename__ = "settings"
    key = Column(String(40), primary_key=True)
    value = Column(JSON)


class Reward(Base):
    __tablename__ = "rewards"
    id = Column(Integer, primary_key=True)
    month = Column(String(7), unique=True)
    officer_id = Column(Integer, ForeignKey("users.id"))
    amount = Column(Integer)
    snapshot = Column(JSON)  # full calculation at approval time
    at = Column(DateTime, default=now)


class CivicPattern(Base):
    """Civic Memory pattern aggregated per normalized location x category x subcategory."""
    __tablename__ = "civic_patterns"
    __table_args__ = (
        UniqueConstraint("location_key", "category", "subcategory", name="uq_civic_pattern_loc_cat_sub"),
    )
    id = Column(Integer, primary_key=True, index=True)
    location_key = Column(String(200), nullable=False, index=True)
    area_label = Column(String(160))
    ward = Column(String(40))
    street = Column(String(160))
    landmark = Column(String(160))
    category = Column(String(100), nullable=False, index=True)
    subcategory = Column(String(100), nullable=False, index=True)
    department = Column(String(100), index=True)
    complaint_count = Column(Integer, nullable=False, default=0)
    open_count = Column(Integer, nullable=False, default=0)
    resolved_count = Column(Integer, nullable=False, default=0)
    recurred_after_resolution_count = Column(Integer, nullable=False, default=0)
    reopen_count = Column(Integer, nullable=False, default=0)
    sla_breach_count = Column(Integer, nullable=False, default=0)
    avg_quality = Column(Float)   # nullable when no verifier ratings exist
    avg_feedback = Column(Float)  # nullable when no citizen ratings exist
    risk_level = Column(String(20), nullable=False, default="low", index=True)
    risk_score = Column(Float, nullable=False, default=0.0)
    confidence = Column(Float, nullable=False, default=0.0)
    estimate_type = Column(String(40), nullable=False, default="historical_heuristic")
    first_seen_at = Column(DateTime)
    last_seen_at = Column(DateTime)
    last_resolved_at = Column(DateTime)
    recommended_action_key = Column(String(80))
    evidence_refs = Column(JSON, default=list)
    updated_at = Column(DateTime, default=now)


class ComplaintLink(Base):
    """Typed link between complaints: active duplicate, post-resolution recurrence, or reopened."""
    __tablename__ = "complaint_links"
    __table_args__ = (
        UniqueConstraint("complaint_id", "related_complaint_id", "link_type", name="uq_complaint_link_triple"),
    )
    id = Column(Integer, primary_key=True, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    related_complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    link_type = Column(String(30), nullable=False, index=True)  # duplicate | recurrence | reopened
    match_score = Column(Float, nullable=False, default=0.0)
    match_reasons = Column(JSON, default=list)
    created_at = Column(DateTime, default=now)


class TruthAssessment(Base):
    """Append-only Resolution Truth Engine assessment snapshot (no PII, raw text, or GPS)."""
    __tablename__ = "truth_assessments"
    id = Column(Integer, primary_key=True, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    cycle_number = Column(Integer, nullable=False, default=1)
    trigger = Column(String(30), nullable=False)  # submit | review | admin_decision | reopen | feedback | manual
    assessment_status = Column(String(40), nullable=False, index=True)
    basis_level = Column(String(20), nullable=False, default="low")  # low | medium | high (qualitative)
    contradiction_codes = Column(JSON, default=list)
    recommended_action_key = Column(String(80))
    snapshot = Column(JSON, default=dict)  # structured metadata only; never raw text, phone, address, or GPS
    created_at = Column(DateTime, default=now)


POLICY_VERSION_STATUSES = ("draft", "in_review", "published", "superseded", "archived")
_IMMUTABLE_POLICY_FIELDS = (
    "version_number",
    "name",
    "description",
    "policy_document",
    "effective_from",
    "created_at",
    "created_by",
    "reviewed_by",
    "reviewed_at",
    "published_at",
    "rollback_reason",
)


class PolicyVersion(Base):
    """Versioned civic policy document with draft/review/published lifecycle.

    Published and superseded versions are immutable except for transitioning
    `published` -> `superseded` (and updating `updated_at`).
    """
    __tablename__ = "policy_versions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'in_review', 'published', 'superseded', 'archived')",
            name="status",
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    version_number = Column(Integer, nullable=False, unique=True, index=True)
    name = Column(String(120), nullable=False)
    description = Column(Text)
    policy_document = Column(JSON, nullable=False)
    status = Column(String(20), nullable=False, default="draft", index=True)
    effective_from = Column(DateTime)
    created_at = Column(DateTime, default=now)
    updated_at = Column(DateTime, default=now, onupdate=now)
    created_by = Column(String(30), nullable=False)
    reviewed_by = Column(String(30))
    reviewed_at = Column(DateTime)
    published_at = Column(DateTime)
    rollback_reason = Column(Text)


@event.listens_for(PolicyVersion, "before_update")
def _protect_published_policy_update(_mapper, _connection, target: PolicyVersion) -> None:
    state = inspect(target)
    status_hist = state.attrs.status.history
    prev_status = status_hist.deleted[0] if status_hist.deleted else target.status
    if prev_status in ("published", "superseded"):
        for field in _IMMUTABLE_POLICY_FIELDS:
            if state.attrs[field].history.has_changes():
                raise ValueError(f"PolicyVersion {target.version_number} is {prev_status} and immutable (cannot change '{field}')")
        if target.status != prev_status and not (prev_status == "published" and target.status == "superseded"):
            raise ValueError(f"Invalid status transition from '{prev_status}' to '{target.status}' on immutable PolicyVersion")


@event.listens_for(PolicyVersion, "before_delete")
def _protect_published_policy_delete(_mapper, _connection, target: PolicyVersion) -> None:
    if target.status in ("published", "superseded"):
        raise ValueError(f"PolicyVersion {target.version_number} is {target.status} and cannot be deleted")


DEPARTMENT_TASK_ROLES = ("lead", "supporting")
DEPARTMENT_TASK_STATUSES = ("pending", "assigned", "in_progress", "blocked", "completed", "cancelled")


class DepartmentTask(Base):
    """Independently tracked departmental task linked to a single complaint."""
    __tablename__ = "department_tasks"
    __table_args__ = (
        UniqueConstraint("complaint_id", "department", name="uq_department_tasks_complaint_department"),
        CheckConstraint("role IN ('lead', 'supporting')", name="role"),
        CheckConstraint(
            "status IN ('pending', 'assigned', 'in_progress', 'blocked', 'completed', 'cancelled')",
            name="status",
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    department = Column(String(100), nullable=False, index=True)
    role = Column(String(20), nullable=False, default="supporting")
    status = Column(String(30), nullable=False, default="pending", index=True)
    assigned_officer_id = Column(Integer, ForeignKey("users.id"), index=True)
    notes = Column(Text)  # internal staff note only — never exposed to citizens
    sla_due = Column(DateTime)
    created_at = Column(DateTime, default=now)
    updated_at = Column(DateTime, default=now, onupdate=now)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    created_by = Column(String(30), nullable=False)


class DepartmentTaskDependency(Base):
    """Directed dependency edge: `task_id` depends on `depends_on_task_id`."""
    __tablename__ = "department_task_dependencies"
    __table_args__ = (
        UniqueConstraint("task_id", "depends_on_task_id", name="uq_dept_task_deps_pair"),
        CheckConstraint("task_id != depends_on_task_id", name="not_self"),
    )
    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey("department_tasks.id"), nullable=False, index=True)
    depends_on_task_id = Column(Integer, ForeignKey("department_tasks.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=now)
    created_by = Column(String(30), nullable=False)


class DepartmentTaskHistory(Base):
    """Append-only audit trail for every departmental task change."""
    __tablename__ = "department_task_history"
    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey("department_tasks.id"), nullable=False, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    action = Column(String(40), nullable=False, index=True)
    previous_status = Column(String(30))
    new_status = Column(String(30))
    previous_officer_id = Column(Integer, ForeignKey("users.id"))
    new_officer_id = Column(Integer, ForeignKey("users.id"))
    actor = Column(String(30), nullable=False)
    reason = Column(Text)
    at = Column(DateTime, default=now)


class FollowUpAction(Base):
    """Auditable proactive follow-up draft/review/approval record.

    Delivery status is strictly truthful: `sent_confirmed` / `delivered_confirmed` are never
    written without actual confirmation from an active delivery mechanism.
    """
    __tablename__ = "followup_actions"
    __table_args__ = (
        CheckConstraint("audience IN ('citizen', 'officer', 'department')", name="audience"),
        CheckConstraint("language IN ('en', 'hi', 'mr')", name="language"),
        CheckConstraint(
            "status IN ('draft', 'in_review', 'approved', 'dismissed', 'recorded_internal')",
            name="status",
        ),
        CheckConstraint(
            "delivery_status IN ('not_sent', 'pending_channel', 'sent_confirmed', 'delivered_confirmed')",
            name="delivery_status",
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    task_id = Column(Integer, ForeignKey("department_tasks.id"), index=True)
    dedup_key = Column(String(160), nullable=False, unique=True, index=True)
    trigger_type = Column(String(40), nullable=False, index=True)
    audience = Column(String(20), nullable=False, default="citizen")
    language = Column(String(5), nullable=False, default="en")
    message_text = Column(Text, nullable=False)
    reason_key = Column(String(100), nullable=False)
    status = Column(String(30), nullable=False, default="draft", index=True)
    delivery_status = Column(String(30), nullable=False, default="not_sent")
    delivery_channel = Column(String(30))
    officer_response = Column(Text)
    review_note = Column(Text)  # internal admin note — never exposed to citizens
    created_by = Column(String(30), nullable=False)
    reviewed_by = Column(String(30))
    created_at = Column(DateTime, default=now)
    updated_at = Column(DateTime, default=now, onupdate=now)
    approved_at = Column(DateTime)
    sent_at = Column(DateTime)


class SlaCycle(Base):
    """Append-only resolution-cycle SLA history preserving original submission deadlines."""
    __tablename__ = "sla_cycles"
    __table_args__ = (
        UniqueConstraint("complaint_id", "cycle_number", name="uq_sla_cycles_complaint_cycle"),
        CheckConstraint("source IN ('initial', 'reopen')", name="source"),
    )
    id = Column(Integer, primary_key=True, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    cycle_number = Column(Integer, nullable=False)
    opened_at = Column(DateTime, nullable=False)
    sla_due = Column(DateTime)
    closed_at = Column(DateTime)
    reopen_reason = Column(Text)
    source = Column(String(20), nullable=False, default="initial")


class EscalationEvent(Base):
    """Idempotent audit-backed escalation records (SLA tiers, repeat reopens, senior deadline missed).

    Never alters original case age, deletes history, or auto-closes complaints.
    """
    __tablename__ = "escalation_events"
    __table_args__ = (
        CheckConstraint(
            "trigger_type IN ('sla_tier', 'repeat_reopen', 'senior_deadline_missed')",
            name="trigger_type",
        ),
        CheckConstraint(
            "status IN ('open', 'acknowledged', 'intervention_required')",
            name="status",
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    cycle_number = Column(Integer, nullable=False, default=1)
    dedup_key = Column(String(160), nullable=False, unique=True, index=True)
    trigger_type = Column(String(40), nullable=False, index=True)
    tier_index = Column(Integer)
    after_pct = Column(Integer)
    target_role = Column(String(30), nullable=False)
    action = Column(String(120), nullable=False)
    policy_version_id = Column(Integer, ForeignKey("policy_versions.id"))
    previous_owner_id = Column(Integer, ForeignKey("users.id"))
    deadline_at = Column(DateTime)
    case_age_hours = Column(Float)
    status = Column(String(30), nullable=False, default="open", index=True)
    reason = Column(Text)
    missing_role = Column(Boolean, nullable=False, default=False)
    created_by = Column(String(30), nullable=False)
    created_at = Column(DateTime, default=now)
    acknowledged_by = Column(String(30))
    acknowledged_at = Column(DateTime)


class PreventiveAction(Base):
    """Advisory human-reviewed preventive inspection decision linked to a recurring root-cause pattern.

    Never auto-executes work orders, auto-creates complaints, or auto-closes grievances.
    """
    __tablename__ = "preventive_actions"
    __table_args__ = (
        CheckConstraint("decision IN ('approved', 'dismissed')", name="decision"),
    )
    id = Column(Integer, primary_key=True, index=True)
    pattern_key = Column(String(240), nullable=False, index=True)
    locality_label = Column(String(200), nullable=False)
    category = Column(String(100), nullable=False, index=True)
    subcategory = Column(String(100), nullable=False)
    possible_cause_key = Column(String(100), nullable=False)
    preventive_action_key = Column(String(100), nullable=False)
    decision = Column(String(20), nullable=False, index=True)
    note = Column(Text, nullable=False)
    evidence_refs = Column(JSON, default=list)
    report_count_at_decision = Column(Integer, nullable=False, default=0)
    uncertainty_note = Column(String(200), nullable=False, default="historical_heuristic_not_confirmed_diagnosis")
    decided_by = Column(String(30), nullable=False)
    decided_at = Column(DateTime, default=now)


class EvidenceDisposition(Base):
    """Append-only human review disposition history for flagged evidence.

    Never overwrites original `Evidence.flags` and never uses AI to declare fraud or repair.
    """
    __tablename__ = "evidence_dispositions"
    __table_args__ = (
        CheckConstraint(
            "disposition IN ('cleared_as_benign', 'escalated_suspicious', 'needs_reinspection')",
            name="disposition",
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    evidence_id = Column(Integer, ForeignKey("evidence.id"), nullable=False, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    disposition = Column(String(30), nullable=False, index=True)
    reason = Column(Text, nullable=False)
    flags_snapshot = Column(JSON, default=list)
    actor = Column(String(30), nullable=False)
    actor_role = Column(String(20), nullable=False)
    at = Column(DateTime, default=now)


class GrievanceGroup(Base):
    """Common grievance group aggregating multiple related individual citizen reports.

    Never deletes, merges, or overwrites individual citizen complaints, descriptions,
    GPS metadata, evidence, or independent verification records.
    """
    __tablename__ = "grievance_groups"
    __table_args__ = (
        CheckConstraint("status IN ('pending_review', 'confirmed', 'rejected')", name="status"),
        CheckConstraint("confidence_level IN ('high', 'medium', 'low')", name="confidence_level"),
    )
    id = Column(Integer, primary_key=True, index=True)
    group_code = Column(String(30), unique=True, nullable=False, index=True)
    primary_complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    category = Column(String(100), nullable=False, index=True)
    subcategory = Column(String(100))
    department = Column(String(100), index=True)
    area_label = Column(String(160))
    landmark_label = Column(String(160))
    status = Column(String(30), nullable=False, default="pending_review", index=True)
    confidence_level = Column(String(20), nullable=False, default="medium")
    confidence_score = Column(Float, nullable=False, default=0.0)
    explanation = Column(JSON, default=list)
    first_reported_at = Column(DateTime)
    latest_reported_at = Column(DateTime)
    created_by = Column(String(30), nullable=False, default="system")
    reviewed_by = Column(String(30))
    reviewed_at = Column(DateTime)
    review_note = Column(Text)
    created_at = Column(DateTime, default=now)
    updated_at = Column(DateTime, default=now, onupdate=now)


class GrievanceGroupMember(Base):
    """Individual complaint membership inside a common grievance group."""
    __tablename__ = "grievance_group_members"
    __table_args__ = (
        UniqueConstraint("group_id", "complaint_id", name="uq_grievance_group_member_pair"),
        CheckConstraint("match_status IN ('primary', 'suggested', 'confirmed', 'rejected')", name="match_status"),
    )
    id = Column(Integer, primary_key=True, index=True)
    group_id = Column(Integer, ForeignKey("grievance_groups.id"), nullable=False, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    match_status = Column(String(20), nullable=False, default="suggested", index=True)
    match_score = Column(Float, nullable=False, default=0.0)
    confidence_level = Column(String(20), nullable=False, default="medium")
    match_reasons = Column(JSON, default=list)
    distance_m = Column(Float)
    hours_apart = Column(Float)
    reviewed_by = Column(String(30))
    reviewed_at = Column(DateTime)
    review_note = Column(Text)
    created_at = Column(DateTime, default=now)


CONSOLIDATED_WORK_ITEM_STATUSES = (
    "Pending Assignment",
    "Assigned",
    "In Progress",
    "Resolution Submitted",
    "Resolution Under Verification",
    "Pending Admin Approval",
    "Resolved",
    "Cancelled",
)


class ConsolidatedWorkItem(Base):
    """Single coordinated operational work item created after Admin confirms a GrievanceGroup.

    UNIQUE(group_id) enforces idempotency so duplicate confirmation requests never create
    duplicate work items. All linked individual complaints remain preserved and traceable.
    """
    __tablename__ = "consolidated_work_items"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Pending Assignment', 'Assigned', 'In Progress', "
            "'Resolution Submitted', 'Resolution Under Verification', "
            "'Pending Admin Approval', 'Resolved', 'Cancelled')",
            name="status",
        ),
        CheckConstraint("priority_level IN ('critical', 'high', 'medium', 'low')", name="priority_level"),
    )
    id = Column(Integer, primary_key=True, index=True)
    work_item_code = Column(String(30), unique=True, nullable=False, index=True)
    group_id = Column(Integer, ForeignKey("grievance_groups.id"), unique=True, nullable=False, index=True)
    category = Column(String(100), nullable=False, index=True)
    subcategory = Column(String(100))
    department = Column(String(100), index=True)
    title = Column(String(200), nullable=False)
    location_label = Column(String(200))
    priority_level = Column(String(20), nullable=False, default="medium")
    status = Column(String(40), nullable=False, default="Pending Assignment", index=True)
    assigned_officer_id = Column(Integer, ForeignKey("users.id"), index=True)
    verifier_id = Column(Integer, ForeignKey("users.id"))
    quality = Column(Integer)
    resolution_summary = Column(Text)
    last_verifier_note = Column(Text)
    last_admin_note = Column(Text)
    created_by = Column(String(30), nullable=False, default="system")
    assigned_at = Column(DateTime)
    started_at = Column(DateTime)
    submitted_at = Column(DateTime)
    verified_at = Column(DateTime)
    resolved_at = Column(DateTime)
    created_at = Column(DateTime, default=now)
    updated_at = Column(DateTime, default=now, onupdate=now)


class ConsolidatedWorkItemMember(Base):
    """Tracks per-complaint participation in a ConsolidatedWorkItem.

    Complaints needing separate repair/unique handling can be marked `excluded`
    without deleting the complaint or blocking the shared repair task.
    """
    __tablename__ = "consolidated_work_item_members"
    __table_args__ = (
        UniqueConstraint("work_item_id", "complaint_id", name="uq_cwi_member_pair"),
        CheckConstraint("status IN ('active', 'excluded', 'resolved_with_group')", name="status"),
    )
    id = Column(Integer, primary_key=True, index=True)
    work_item_id = Column(Integer, ForeignKey("consolidated_work_items.id"), nullable=False, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    status = Column(String(30), nullable=False, default="active", index=True)
    exclusion_reason = Column(Text)
    excluded_by = Column(String(30))
    excluded_at = Column(DateTime)
    resolved_at = Column(DateTime)
    created_at = Column(DateTime, default=now)


class ConsolidatedWorkItemHistory(Base):
    """Append-only audit trail for every consolidated work item status/action transition."""
    __tablename__ = "consolidated_work_item_history"
    id = Column(Integer, primary_key=True, index=True)
    work_item_id = Column(Integer, ForeignKey("consolidated_work_items.id"), nullable=False, index=True)
    previous_status = Column(String(40))
    new_status = Column(String(40))
    actor = Column(String(30), nullable=False)
    actor_role = Column(String(20), nullable=False)
    action = Column(String(50), nullable=False, index=True)
    note = Column(Text)
    at = Column(DateTime, default=now)


class ConsolidatedWorkItemReport(Base):
    """Append-only progress, resolution, verification review, and admin decision notes."""
    __tablename__ = "consolidated_work_item_reports"
    __table_args__ = (
        CheckConstraint("kind IN ('progress', 'resolution', 'review', 'decision')", name="kind"),
    )
    id = Column(Integer, primary_key=True, index=True)
    work_item_id = Column(Integer, ForeignKey("consolidated_work_items.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    kind = Column(String(20), nullable=False)
    result = Column(String(60))
    text = Column(Text, nullable=False)
    at = Column(DateTime, default=now)


class ConsolidatedWorkItemEvidence(Base):
    """Shared before/after/inspection photo evidence linked to a ConsolidatedWorkItem."""
    __tablename__ = "consolidated_work_item_evidence"
    __table_args__ = (
        CheckConstraint("kind IN ('before', 'after', 'inspection')", name="kind"),
    )
    id = Column(Integer, primary_key=True, index=True)
    work_item_id = Column(Integer, ForeignKey("consolidated_work_items.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    kind = Column(String(20), nullable=False)
    path = Column(String(300), nullable=False)
    sha256 = Column(String(64), unique=True, nullable=False, index=True)
    dhash = Column(String(16), index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    accuracy = Column(Float)
    location_text = Column(String(300))
    captured_at = Column(DateTime)
    received_at = Column(DateTime, default=now)
    flags = Column(JSON, default=list)
    exif_meta = Column(JSON)


class PriorityAssessment(Base):
    """Append-only Civic Severity Intelligence (CSI) priority assessment & override history.

    Complaint.urgency remains the single canonical priority column (low|medium|high|critical).
    """
    __tablename__ = "priority_assessments"
    __table_args__ = (
        CheckConstraint("priority_level IN ('critical', 'high', 'medium', 'low')", name="priority_level"),
        CheckConstraint("source IN ('auto_engine', 'admin_override')", name="source"),
    )
    id = Column(Integer, primary_key=True, index=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    priority_level = Column(String(20), nullable=False, index=True)
    previous_priority = Column(String(20))
    severity_score = Column(Integer, nullable=False, default=0)
    source = Column(String(30), nullable=False, default="auto_engine", index=True)
    trigger = Column(String(40), nullable=False, default="intake")
    factors = Column(JSON, default=dict)
    reasons = Column(JSON, default=list)
    unknown_fields = Column(JSON, default=list)
    override_reason = Column(Text)
    actor = Column(String(30), nullable=False, default="system")
    created_at = Column(DateTime, default=now)


class CitizenAccount(Base):
    """Citizen account supporting Login ID + scrypt password and legacy verified OTP sign-in.

    Completely separate from staff `User` accounts. New credential fields are nullable
    so existing OTP-only accounts remain preserved without invented passwords.
    """
    __tablename__ = "citizen_accounts"
    id = Column(Integer, primary_key=True, index=True)
    citizen_code = Column(String(30), unique=True, nullable=False, index=True)
    phone = Column(String(15), unique=True, nullable=False, index=True)
    login_id = Column(String(40), unique=True, nullable=True, index=True)
    password_hash = Column(String(200), nullable=True)
    email = Column(String(160), nullable=True)
    address = Column(Text, nullable=True)
    display_name = Column(String(100))
    active = Column(Boolean, nullable=False, default=True)
    token_version = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=now)
    last_login_at = Column(DateTime, default=now)
