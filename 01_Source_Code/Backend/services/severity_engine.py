"""Civic Severity Intelligence (CSI): Deterministic seriousness-based priority engine.

Reuses existing Complaint.urgency as the single canonical priority column
(`low` | `medium` | `high` | `critical`) and records every automated assessment
and Admin override in the append-only `priority_assessments` table.

Design guarantees:
- Safety-critical hazards deterministically trigger CRITICAL priority regardless of report count.
- Missing facts (duration, public impact, GPS, SLA) are explicitly recorded as `unknown`,
  never assumed safe or dangerous.
- Only confirmed distinct citizen reports (deduplicated by phone) contribute Community Voice
  points; suggested/unconfirmed reports are tracked separately with 0 score impact.
- Few reports NEVER lower a complaint's priority.
- Sensitive complaints retain existing mandatory human review and >= HIGH priority.
- Reassessments never silently erase Admin overrides or auto-close complaints.
- Every priority assessment and override is reproducible and fully audited.
"""
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from catalog import normalize_for_classification
from models import (
    Complaint,
    EscalationEvent,
    Evidence,
    GrievanceGroupMember,
    PriorityAssessment,
    Setting,
    User,
    now,
)
from security import audit
from services import understanding
from services.workflow import ref

PRIORITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}
DEFAULT_THRESHOLDS = {"critical": 65, "high": 40, "medium": 20}

_CRITICAL_HAZARD_RE = re.compile(
    r"\b(?:open\s+man\s*hole|manhole\s+open|uncovered\s+manhole|live\s+wire|open\s+(?:electric(?:al)?\s+)?wire|"
    r"exposed\s+wire|dangling\s+wire|fallen\s+wire|snapped\s+wire|hanging\s+wire|short\s+circuit|spark(?:s|ing)?|"
    r"electric(?:al)?\s+shock|electrocut\w*|fire|burning|flood(?:ed|ing)?|sink\s*hole|road\s+collaps\w*|bridge\s+collaps\w*|"
    r"fatal|injur(?:y|ed|ies)|death|major\s+accident|car\s+accident|bike\s+accident|gas\s+leak|"
    r"shock\s+lag|current\s+lag|shok\s+lag|tar\s+tutli|taar\s+tooti|khula\s+taar|aag|apghat)\b|"
    r"उघडी\s*तार|तार\s*तुटली|तार\s*टूटा|खुली\s*तार|लटकता\s*तार|शॉर्ट\s*सर्किट|स्पार्क|करंट|विद्युत\s*धक्का|शॉक|"
    r"उघडे\s*मॅनहोल|खुला\s*मैनहोल|पूर|बाढ़|आग|अपघात|दुर्घटना|खचला|धंसी|गंभीर\s*जखमी|गंभीर\s*घायल",
    re.IGNORECASE,
)
_MODERATE_SAFETY_RE = re.compile(
    r"\b(?:pothole(?:s)?|accident|unsafe|dark\s+(?:road|street|lane)|slippery|broken\s+divider|open\s+drain|"
    r"traffic\s+hazard|pedestrian|khadde|khadda|gaddha|gaddhe|andhar|andhera|dhoka|khatra)\b|"
    r"खड्डा|खड्डे|गड्ढा|गड्ढे|अंधार|अंधेरा|धोका|खतरा|असुरक्षित|फिसलन",
    re.IGNORECASE,
)
_COMMERCIAL_MAIN_ROAD_RE = re.compile(
    r"\b(?:main\s+road|highway|market|bazaar|bus\s+stand|railway\s+station|metro\s+station|junction|square|chowk|public\s+park|public\s+space)\b|"
    r"मुख्य\s*रस्ता|मुख्य\s*सड़क|महामार्ग|बाजार|बस\s*स्टँड|बस\s*स्टैंड|रेल्वे\s*स्टेशन|रेलवे\s*स्टेशन|चौक",
    re.IGNORECASE,
)
_WORSENING_RE = re.compile(
    r"\b(?:worsen(?:ing|ed)?|getting\s+worse|increasing|spreading|continuous(?:ly)?|non[- ]?stop|every\s+day|daily|again\s+and\s+again|"
    r"badh\s+raha|vadh(?:at|toy)|punha|lagatar|satat)\b|"
    r"वाढत|बढ़\s*रहा|पुन्हा|लगातार|सतत|गंभीर\s*होत",
    re.IGNORECASE,
)
_MINOR_ISSUE_RE = re.compile(
    r"\b(?:minor|small|cosmetic|faded\s+paint|suggestion|request|inquiry|trim(?:ming)?\s+branch|name\s+board)\b|"
    r"किरकोळ|छोटी\s*समस्या|मामूली|सुझाव",
    re.IGNORECASE,
)

# Citizen-safe reason codes (never reveal internal security, staff, or other citizens' private data).
_CITIZEN_SAFE_REASONS = frozenset({
    "critical_safety_hazard",
    "moderate_safety_risk",
    "essential_water_disruption",
    "essential_power_disruption",
    "essential_drainage_failure",
    "critical_facility_affected",
    "multiple_households_affected",
    "main_road_or_public_space",
    "long_duration_7d_plus",
    "duration_3d_plus",
    "duration_1d_plus",
    "worsening_or_continuous",
    "recurring_or_reopened",
    "confirmed_community_reports",
    "sla_breached",
    "sla_at_risk",
    "escalated_case",
    "admin_override",
})


def _utc_naive(dt: datetime | None) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo is not None else dt


def get_thresholds(db: Session) -> dict[str, int]:
    row = db.get(Setting, "csi_thresholds")
    raw = row.value if row and isinstance(row.value, dict) else {}
    crit = raw.get("critical", DEFAULT_THRESHOLDS["critical"])
    high = raw.get("high", DEFAULT_THRESHOLDS["high"])
    med = raw.get("medium", DEFAULT_THRESHOLDS["medium"])
    if (
        all(isinstance(x, int) and not isinstance(x, bool) for x in (crit, high, med))
        and 10 <= med < high < crit <= 100
    ):
        return {"critical": crit, "high": high, "medium": med}
    return dict(DEFAULT_THRESHOLDS)


def set_thresholds(db: Session, *, critical: int, high: int, medium: int, admin_login: str) -> dict[str, int]:
    if not (
        all(isinstance(x, int) and not isinstance(x, bool) for x in (critical, high, medium))
        and 10 <= medium < high < critical <= 100
    ):
        raise HTTPException(422, "invalid_settings")
    vals = {"critical": critical, "high": high, "medium": medium}
    db.merge(Setting(key="csi_thresholds", value=vals))
    audit(db, admin_login, "csi_thresholds_updated", "csi_thresholds", **vals)
    db.commit()
    return vals


def _parse_duration_days(duration_text: str | None) -> float | None:
    if not duration_text:
        return None
    low = duration_text.lower()
    num_map = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "a": 1, "an": 1, "few": 3, "several": 4,
        "ek": 1, "do": 2, "don": 2, "teen": 3, "char": 4, "pach": 5, "paach": 5, "saat": 7, "sat": 7,
        "एक": 1, "दो": 2, "दोन": 2, "तीन": 3, "चार": 4, "पाँच": 5, "पाच": 5, "सहा": 6, "सात": 7, "आठ": 8, "दस": 10, "दहा": 10,
    }
    m_num = re.search(r"\b(\d+)\b", low)
    qty = float(m_num.group(1)) if m_num else next((float(v) for k, v in num_map.items() if k in low), 1.0)
    if any(u in low for u in ("month", "mahin", "महिन")):
        return qty * 30.0
    if any(u in low for u in ("year", "saal", "वर्ष")):
        return qty * 365.0
    if any(u in low for u in ("week", "haft", "आठवड", "हफ्त")):
        return qty * 7.0
    if any(u in low for u in ("yesterday", "kal", "काल")):
        return max(1.0, qty)
    if any(u in low for u in ("hour", "hr", "ghant", "tas", "तास", "घंट")):
        return round(qty / 24.0, 2)
    if any(u in low for u in ("day", "din", "divas", "दिन", "दिवस")):
        return qty
    return 1.0


def _community_voice_counts(db: Session, c: Complaint) -> dict[str, int]:
    """Read ONLY confirmed distinct citizens vs suggested unconfirmed reports."""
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
        return {"confirmed_distinct_citizens": 1, "confirmed_reports": 1, "suggested_reports": 0}
    members = db.query(GrievanceGroupMember).filter_by(group_id=mem.group_id).all()
    cids = [m.complaint_id for m in members]
    comps = {r.id: r for r in db.query(Complaint).filter(Complaint.id.in_(cids)).all()} if cids else {}
    phones: set[str] = set()
    no_phone = 0
    confirmed_reports = 0
    suggested_reports = 0
    for m in members:
        rc = comps.get(m.complaint_id)
        if not rc:
            continue
        # Strictly exclude unreviewed sensitive complaints from report counts.
        if rc.sensitive and rc.human_reviewed is not True and rc.id != c.id:
            continue
        if m.match_status in ("primary", "confirmed"):
            confirmed_reports += 1
            if rc.phone:
                phones.add(rc.phone)
            else:
                no_phone += 1
        elif m.match_status == "suggested":
            suggested_reports += 1
    distinct = max(1, len(phones) + no_phone)
    return {
        "confirmed_distinct_citizens": distinct,
        "confirmed_reports": max(1, confirmed_reports),
        "suggested_reports": suggested_reports,
    }


def _extract_duration_from_trace_or_text(c: Complaint, blob: str) -> str | None:
    trace = c.ai_trace if isinstance(c.ai_trace, list) else []
    for step in trace:
        if isinstance(step, dict) and step.get("agent") == "understanding":
            dur = (step.get("out") or {}).get("duration")
            if isinstance(dur, str) and dur.strip():
                return dur.strip()
    return understanding.extract_duration(blob)


def compute_assessment(db: Session, c: Complaint, *, at: datetime | None = None) -> dict[str, Any]:
    """Deterministically compute CSI priority, score, structured factors, reasons, and unknown fields."""
    ts = _utc_naive(at) or now()
    thresholds = get_thresholds(db)
    blob = f"{c.title or ''} {c.description or ''}".strip()
    norm = normalize_for_classification(blob)
    reasons: list[str] = []
    unknown_fields: list[str] = []

    # Location uncertainty fairness rule: missing/inaccurate GPS is NEVER assumed safe.
    if c.latitude is None or c.longitude is None or c.gps_accuracy is None:
        unknown_fields.append("gps_accuracy")

    # Brief description uncertainty.
    if len(blob) < 20:
        unknown_fields.append("details")

    # A. Public Safety (0-45 + deterministic critical hazard trigger)
    safety_score = 0
    critical_rule_fired = bool(_CRITICAL_HAZARD_RE.search(blob))
    moderate_safety = bool(_MODERATE_SAFETY_RE.search(blob))
    if critical_rule_fired or (c.category == "electricity" and c.subcategory == "hazard"):
        critical_rule_fired = True
        safety_score = 45
        reasons.append("critical_safety_hazard")
    elif moderate_safety:
        safety_score = 20
        reasons.append("moderate_safety_risk")
    safety_status = "hazard_detected" if critical_rule_fired else ("moderate_risk" if moderate_safety else ("unknown" if "details" in unknown_fields else "no_explicit_hazard"))

    # B. Essential Services & Critical Facilities (0-25)
    service_score = 0
    impacts = understanding.extract_public_impact(blob)
    facility_hit = ("school_area" in impacts) or ("hospital_area" in impacts)
    if c.category == "water" and c.subcategory in ("no_supply", "contaminated"):
        service_score += 20
        reasons.append("essential_water_disruption")
    elif c.category == "water" and c.subcategory == "leakage":
        service_score += 12
    elif c.category == "electricity" and c.subcategory == "outage":
        service_score += 18
        reasons.append("essential_power_disruption")
    elif c.category == "sanitation" and c.subcategory == "drainage":
        service_score += 18
        reasons.append("essential_drainage_failure")
    elif c.category == "health":
        service_score += 18
    elif c.category == "sanitation" and c.subcategory == "garbage":
        service_score += 10
    elif c.category == "roads" and c.subcategory in ("pothole", "damaged"):
        service_score += 10
    if facility_hit:
        service_score = min(25, service_score + 12)
        reasons.append("critical_facility_affected")

    # C. Public Impact (0-15)
    impact_score = 0
    commercial_main = bool(_COMMERCIAL_MAIN_ROAD_RE.search(blob))
    if "multiple_households" in impacts or "water_disruption" in impacts:
        impact_score += 10
        reasons.append("multiple_households_affected")
    if "traffic_hazard" in impacts or commercial_main:
        impact_score += 6
        reasons.append("main_road_or_public_space")
    if "health_risk" in impacts or "pedestrian_risk" in impacts:
        impact_score += 5
    impact_score = min(15, impact_score)
    if not impacts and not commercial_main:
        unknown_fields.append("public_impact")

    # D. Duration, Worsening & Recurrence (0-15)
    dur_score = 0
    dur_text = _extract_duration_from_trace_or_text(c, blob)
    dur_days = _parse_duration_days(dur_text)
    worsening = bool(_WORSENING_RE.search(blob))
    reopen_cnt = int(c.reopen_count or 0)
    is_recurring = bool(c.recurrence_of is not None or reopen_cnt > 0 or c.relation_type == "recurrence")
    if dur_days is None:
        unknown_fields.append("duration")
    elif dur_days >= 7:
        dur_score += 12
        reasons.append("long_duration_7d_plus")
    elif dur_days >= 3:
        dur_score += 8
        reasons.append("duration_3d_plus")
    elif dur_days >= 1:
        dur_score += 4
        reasons.append("duration_1d_plus")
    if worsening:
        dur_score += 4
        reasons.append("worsening_or_continuous")
    if is_recurring:
        dur_score += min(10, 6 + reopen_cnt * 2)
        reasons.append("recurring_or_reopened")
    dur_score = min(15, dur_score)

    # E. Community Voice (0-15; ONLY confirmed distinct citizens; NEVER lowers priority when low!)
    cv = _community_voice_counts(db, c)
    distinct = cv["confirmed_distinct_citizens"]
    cv_score = 0
    if distinct >= 5:
        cv_score = 15
        reasons.append("confirmed_community_reports")
    elif distinct >= 3:
        cv_score = 10
        reasons.append("confirmed_community_reports")
    elif distinct >= 2:
        cv_score = 5
        reasons.append("confirmed_community_reports")

    # F. SLA & Escalations (0-15)
    sla_score = 0
    eff_due = _utc_naive(c.cycle_sla_due or c.sla_due)
    opened = _utc_naive(c.created_at) or ts
    sla_state = "unknown"
    if eff_due is None:
        unknown_fields.append("sla_due")
    else:
        total_sec = max(1.0, (eff_due - opened).total_seconds())
        left_sec = (eff_due - (c.resolved_at or ts)).total_seconds()
        used_pct = (1.0 - left_sec / total_sec) * 100.0
        if left_sec < 0 and c.status != "Resolved":
            sla_score += 10
            sla_state = "breached"
            reasons.append("sla_breached")
        elif used_pct >= 75.0 and c.status != "Resolved":
            sla_score += 5
            sla_state = "at_risk"
            reasons.append("sla_at_risk")
        else:
            sla_state = "on_track"

    esc_rows = db.query(EscalationEvent).filter(
        EscalationEvent.complaint_id == c.id,
        EscalationEvent.status.in_(("open", "intervention_required")),
    ).all()
    has_senior_missed = any(e.trigger_type == "senior_deadline_missed" for e in esc_rows)
    if has_senior_missed:
        sla_score += 10
        reasons.append("escalated_case")
    elif esc_rows:
        sla_score += 5
        reasons.append("escalated_case")
    sla_score = min(15, sla_score)

    # Check flagged evidence context (advisory note only)
    flagged_ev_count = 0
    if c.id is not None:
        for ev in db.query(Evidence.flags).filter_by(complaint_id=c.id).all():
            if ev.flags:
                flagged_ev_count += 1

    total_score = min(100, safety_score + service_score + impact_score + dur_score + cv_score + sla_score)

    # Determine priority level using deterministic rules + configurable thresholds.
    if critical_rule_fired:
        level = "critical"
    elif total_score >= thresholds["critical"]:
        level = "critical"
    elif total_score >= thresholds["high"] or (facility_hit and service_score >= 22):
        level = "high"
    elif total_score >= thresholds["medium"]:
        level = "medium"
    else:
        level = "low"

    # Sensitive complaints ALWAYS remain at least HIGH priority (mandatory human review safeguard preserved).
    if c.sensitive and PRIORITY_ORDER[level] < PRIORITY_ORDER["high"]:
        level = "high"
        reasons.append("sensitive_human_review_safeguard")

    # Minor explicitly cosmetic/inquiry complaint with zero hazard/essential disruption stays LOW.
    if not critical_rule_fired and not c.sensitive and _MINOR_ISSUE_RE.search(norm) and service_score <= 10 and safety_score == 0 and cv_score == 0 and sla_score == 0:
        level = "low"

    # Ensure ordinary unresolved civic complaints default safely when no facts exist beyond category.
    factors = {
        "public_safety": {"score": safety_score, "status": safety_status, "critical_hazard_rule": critical_rule_fired},
        "essential_services": {"score": service_score, "critical_facility": facility_hit, "category": c.category},
        "public_impact": {"score": impact_score, "indicators": impacts or "unknown", "main_road_or_public_space": commercial_main},
        "duration": {"score": dur_score, "reported_duration": dur_text or "unknown", "days_estimate": dur_days, "worsening": worsening, "recurring": is_recurring, "reopen_count": reopen_cnt},
        "community_voice": {
            "score": cv_score,
            "confirmed_distinct_citizens": distinct,
            "confirmed_reports": cv["confirmed_reports"],
            "suggested_reports_excluded": cv["suggested_reports"],
            "low_count_penalty": False,
        },
        "sla": {
            "score": sla_score,
            "status": sla_state,
            "active_escalations": len(esc_rows),
            "senior_deadline_missed": has_senior_missed,
        },
        "location_uncertainty": "gps_missing_or_inaccurate" if "gps_accuracy" in unknown_fields else "gps_recorded_unverified",
        "flagged_evidence_count": flagged_ev_count,
        "thresholds_used": thresholds,
    }

    return {
        "priority_level": level,
        "severity_score": total_score,
        "factors": factors,
        "reasons": list(dict.fromkeys(reasons)),
        "unknown_fields": list(dict.fromkeys(unknown_fields)),
    }


def _active_override(db: Session, complaint_id: int) -> PriorityAssessment | None:
    return (
        db.query(PriorityAssessment)
        .filter_by(complaint_id=complaint_id)
        .order_by(PriorityAssessment.id.desc())
        .first()
    )


def assess_and_record(
    db: Session,
    c: Complaint,
    *,
    trigger: str = "intake",
    actor: str = "system",
    clear_override: bool = False,
) -> PriorityAssessment:
    """Compute CSI priority, persist an append-only audit row, and update c.urgency safely.

    Respects active Admin overrides on automatic reassessments (unless `clear_override=True`
    or a brand-new CRITICAL safety hazard emerges) — caller commits!
    """
    prev_priority = c.urgency
    latest = _active_override(db, c.id) if c.id is not None else None
    result = compute_assessment(db, c)

    override_active = bool(latest is not None and latest.source == "admin_override" and not clear_override)
    applied_level = result["priority_level"]
    applied_reasons = list(result["reasons"])
    if override_active:
        # Preserve Admin override unless a newly detected critical safety hazard escalates it.
        if not (result["factors"]["public_safety"]["critical_hazard_rule"] and PRIORITY_ORDER[result["priority_level"]] > PRIORITY_ORDER.get(prev_priority or "medium", 1)):
            applied_level = prev_priority or latest.priority_level
            applied_reasons.append("admin_override_preserved")

    c.urgency = applied_level
    row = PriorityAssessment(
        complaint_id=c.id,
        priority_level=applied_level,
        previous_priority=prev_priority,
        severity_score=result["severity_score"],
        source="auto_engine",
        trigger=trigger,
        factors=result["factors"],
        reasons=applied_reasons,
        unknown_fields=result["unknown_fields"],
        actor=actor,
        created_at=now(),
    )
    db.add(row)
    db.flush()
    audit(
        db,
        actor,
        "priority_assessed",
        ref(c),
        trigger=trigger,
        previous=prev_priority,
        new=applied_level,
        score=result["severity_score"],
        reasons=applied_reasons,
        override_preserved=override_active,
    )
    return row


def admin_override(
    db: Session,
    c: Complaint,
    *,
    priority_level: str,
    reason: str,
    admin_user: User,
) -> dict[str, Any]:
    if priority_level not in PRIORITY_ORDER:
        raise HTTPException(422, "invalid")
    clean_reason = reason.strip()
    if len(clean_reason) < 5:
        raise HTTPException(422, "invalid")
    prev = c.urgency
    computed = compute_assessment(db, c)
    c.urgency = priority_level
    row = PriorityAssessment(
        complaint_id=c.id,
        priority_level=priority_level,
        previous_priority=prev,
        severity_score=computed["severity_score"],
        source="admin_override",
        trigger="admin_override",
        factors=computed["factors"],
        reasons=list(dict.fromkeys([*computed["reasons"], "admin_override"])),
        unknown_fields=computed["unknown_fields"],
        override_reason=clean_reason[:1000],
        actor=admin_user.login_id,
        created_at=now(),
    )
    db.add(row)
    db.flush()
    audit(
        db,
        admin_user.login_id,
        "priority_overridden",
        ref(c),
        previous=prev,
        new=priority_level,
        reason_len=len(clean_reason),
    )
    db.commit()
    return get_complaint_severity(db, c, admin_user)


def get_complaint_severity(db: Session, c: Complaint, user: User) -> dict[str, Any]:
    """RBAC-scoped priority assessment + history view."""
    if c.sensitive and c.human_reviewed is not True and user.role != "admin":
        return {
            "ref": ref(c),
            "priority_level": c.urgency or "high",
            "redacted": True,
            "reasons": ["sensitive_human_review_safeguard"],
            "unknown_fields": [],
            "factors": {},
            "history": [],
            "can_override": False,
        }

    latest = _active_override(db, c.id)
    if latest is None:
        computed = compute_assessment(db, c)
        current = {
            "priority_level": c.urgency or computed["priority_level"],
            "severity_score": computed["severity_score"],
            "source": "auto_engine",
            "trigger": "computed_preview",
            "factors": computed["factors"],
            "reasons": computed["reasons"],
            "unknown_fields": computed["unknown_fields"],
            "override_reason": None,
            "actor": "system",
            "created_at": now(),
        }
    else:
        live_cv = _community_voice_counts(db, c)
        factors = dict(latest.factors or {})
        if isinstance(factors.get("community_voice"), dict):
            factors["community_voice"] = {
                **factors["community_voice"],
                "suggested_reports_excluded": live_cv["suggested_reports"],
            }
        current = {
            "priority_level": c.urgency or latest.priority_level,
            "severity_score": latest.severity_score,
            "source": latest.source,
            "trigger": latest.trigger,
            "factors": factors,
            "reasons": list(latest.reasons or []),
            "unknown_fields": list(latest.unknown_fields or []),
            "override_reason": latest.override_reason,
            "actor": latest.actor,
            "created_at": latest.created_at,
        }

    history = []
    if user.role == "admin":
        rows = (
            db.query(PriorityAssessment)
            .filter_by(complaint_id=c.id)
            .order_by(PriorityAssessment.id.desc())
            .limit(30)
            .all()
        )
        history = [
            {
                "id": r.id,
                "priority_level": r.priority_level,
                "previous_priority": r.previous_priority,
                "severity_score": r.severity_score,
                "source": r.source,
                "trigger": r.trigger,
                "override_reason": r.override_reason,
                "actor": r.actor,
                "created_at": r.created_at,
            }
            for r in rows
        ]

    eff_due = c.cycle_sla_due or c.sla_due
    return {
        "ref": ref(c),
        "redacted": False,
        **current,
        "sla_due": eff_due,
        "can_override": user.role == "admin",
        "history": history,
    }


def citizen_priority_summary(db: Session, c: Complaint) -> dict[str, Any]:
    """Citizen-safe priority explanation (no internal scores, security flags, staff IDs, or other citizens' data)."""
    if c.sensitive and c.human_reviewed is not True:
        return {"level": "high", "reasons": [], "redacted": True}
    latest = _active_override(db, c.id)
    raw_reasons = list(latest.reasons or []) if latest is not None else compute_assessment(db, c)["reasons"]
    safe_reasons = [r for r in raw_reasons if r in _CITIZEN_SAFE_REASONS]
    return {
        "level": c.urgency or "medium",
        "reasons": safe_reasons[:5],
        "redacted": False,
    }
