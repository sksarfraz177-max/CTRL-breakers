"""Phase 3C: Proactive AI Follow-up Agent (Deterministic, Auditable & Safe).

Controlled workflow:
  Observe -> Analyze -> Recommend -> Draft -> Human Review -> Record Action

Safety guarantees:
- 100% deterministic templates (EN / HI / MR). Zero paid APIs required.
- Strictly factual messages built from verified DB state only — never invents progress,
  repair dates, evidence, or commitments.
- Never closes complaints, changes department ownership, or bypasses verification.
- Never falsely marks SMS/WhatsApp/email as sent or delivered without an active delivery
  confirmation mechanism.
- Excludes unreviewed sensitive complaints from proactive scanning and citizen exposure.
- Deduplicates follow-ups via deterministic `dedup_key` (DB-unique constraint).
"""
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    Audit,
    Complaint,
    DepartmentTask,
    DepartmentTaskHistory,
    FollowUpAction,
    User,
    now,
)
from security import audit
from services import coordination_intelligence
from services.workflow import ref

REPEAT_DELAY_HOURS = 24.0
SLA_WARNING_PCT = 0.75
SILENT_CLARIFICATION_HOURS = 48.0
SILENT_CLOSURE_HOURS = 72.0

_VALID_TRIGGERS = (
    "approaching_sla",
    "overdue_sla",
    "task_no_progress",
    "blocked_task",
    "missing_citizen_info",
    "repeated_delay",
    "unanswered_clarification",
    "unconfirmed_closure",
)

_TEMPLATES: dict[str, dict[str, str]] = {
    "approaching_sla": {
        "en": (
            "Follow-up for {ref} ({category}): current status is '{status}' with {department}. "
            "The SLA deadline is approaching ({sla_note}). No resolution has been confirmed yet."
        ),
        "hi": (
            "{ref} ({category}) के लिए फ़ॉलो-अप: वर्तमान स्थिति '{status}' है ({department})। "
            "SLA समय-सीमा निकट आ रही है ({sla_note})। अभी तक समाधान की पुष्टि नहीं हुई है।"
        ),
        "mr": (
            "{ref} ({category}) साठी पाठपुरावा: सध्याची स्थिती '{status}' आहे ({department}). "
            "SLA अंतिम मुदत जवळ येत आहे ({sla_note}). अद्याप निवारणाची पुष्टी झालेली नाही."
        ),
    },
    "overdue_sla": {
        "en": (
            "Follow-up for {ref} ({category}): current status is '{status}' with {department}. "
            "The SLA deadline has passed ({sla_note}). Please provide a factual status update."
        ),
        "hi": (
            "{ref} ({category}) के लिए फ़ॉलो-अप: वर्तमान स्थिति '{status}' है ({department})। "
            "SLA समय-सीमा पार हो चुकी है ({sla_note})। कृपया वास्तविक स्थिति अपडेट दें।"
        ),
        "mr": (
            "{ref} ({category}) साठी पाठपुरावा: सध्याची स्थिती '{status}' आहे ({department}). "
            "SLA अंतिम मुदत उलटून गेली आहे ({sla_note}). कृपया वास्तविक स्थिती अद्ययावत करा."
        ),
    },
    "task_no_progress": {
        "en": (
            "Follow-up for {ref} ({category}): department task for {department} is currently '{task_status}' "
            "with no recent recorded update ({sla_note}). Please record factual progress."
        ),
        "hi": (
            "{ref} ({category}) के लिए फ़ॉलो-अप: {department} का विभागीय कार्य वर्तमान में '{task_status}' है "
            "और हाल में कोई नया अपडेट दर्ज नहीं है ({sla_note})। कृपया वास्तविक प्रगति दर्ज करें।"
        ),
        "mr": (
            "{ref} ({category}) साठी पाठपुरावा: {department} चे विभागीय काम सध्या '{task_status}' आहे "
            "आणि अलीकडे कोणतीही नोंद झालेली नाही ({sla_note}). कृपया वास्तविक प्रगती नोंदवा."
        ),
    },
    "blocked_task": {
        "en": (
            "Follow-up for {ref} ({category}): department task for {department} is currently '{task_status}' "
            "due to unresolved blockers or dependencies ({sla_note}). Review is requested."
        ),
        "hi": (
            "{ref} ({category}) के लिए फ़ॉलो-अप: {department} का विभागीय कार्य अनसुलझे अवरोधों या निर्भरता "
            "के कारण '{task_status}' स्थिति में है ({sla_note})। कृपया समीक्षा करें।"
        ),
        "mr": (
            "{ref} ({category}) साठी पाठपुरावा: {department} चे विभागीय काम न सुटलेल्या अडथळ्यांमुळे किंवा "
            "अवलंबित्वामुळे '{task_status}' स्थितीत आहे ({sla_note}). कृपया आढावा घ्या."
        ),
    },
    "missing_citizen_info": {
        "en": (
            "Update for {ref} ({category}): current status is '{status}'. "
            "Additional factual details are needed to assist review ({sla_note}). No completion is confirmed."
        ),
        "hi": (
            "{ref} ({category}) के लिए सूचना: वर्तमान स्थिति '{status}' है। "
            "समीक्षा में सहायता हेतु अतिरिक्त वास्तविक जानकारी आवश्यक है ({sla_note})। समाधान अभी लंबित है।"
        ),
        "mr": (
            "{ref} ({category}) साठी सूचना: सध्याची स्थिती '{status}' आहे. "
            "पुनरावलोकनासाठी अतिरिक्त वास्तविक माहिती आवश्यक आहे ({sla_note}). निवारण अद्याप प्रलंबित आहे."
        ),
    },
    "repeated_delay": {
        "en": (
            "Follow-up #{followup_seq} for {ref} ({category}): status remains '{status}' with {department} "
            "after {prior_count} prior follow-up(s) ({sla_note}). Escalated review is requested."
        ),
        "hi": (
            "{ref} ({category}) के लिए फ़ॉलो-अप #{followup_seq}: {prior_count} पूर्व फ़ॉलो-अप के बाद भी "
            "स्थिति '{status}' ({department}) बनी हुई है ({sla_note})। कृपया समीक्षा करें।"
        ),
        "mr": (
            "{ref} ({category}) साठी पाठपुरावा #{followup_seq}: {prior_count} मागील पाठपुराव्यानंतरही "
            "स्थिती '{status}' ({department}) कायम आहे ({sla_note}). कृपया पुनरावलोकन करा."
        ),
    },
    "unanswered_clarification": {
        "en": (
            "Reminder draft for {ref} ({category}): a clarification request remains unanswered ({sla_note}). "
            "Silence is not treated as withdrawal or consent. No delivery channel has confirmed sending."
        ),
        "hi": (
            "{ref} ({category}) के लिए अनुस्मारक मसौदा: स्पष्टीकरण अनुरोध अभी तक अनुत्तरित है ({sla_note})। "
            "मौन को सहमति या शिकायत वापसी नहीं माना जाता। किसी माध्यम से भेजने की पुष्टि नहीं हुई है।"
        ),
        "mr": (
            "{ref} ({category}) साठी स्मरणपत्र मसुदा: स्पष्टीकरण विनंती अद्याप अनुत्तरित आहे ({sla_note}). "
            "शांतता ही संमती किंवा तक्रार माघार मानली जात नाही. कोणत्याही माध्यमातून पाठवण्याची पुष्टी नाही."
        ),
    },
    "unconfirmed_closure": {
        "en": (
            "Reminder draft for {ref} ({category}): resolution is marked '{status}' with no citizen confirmation "
            "or feedback ({sla_note}). Silence does not prove resolution or citizen consent."
        ),
        "hi": (
            "{ref} ({category}) के लिए अनुस्मारक मसौदा: शिकायत '{status}' चिह्नित है पर नागरिक पुष्टि/प्रतिक्रिया "
            "प्राप्त नहीं हुई ({sla_note})। मौन समाधान या सहमति का प्रमाण नहीं है।"
        ),
        "mr": (
            "{ref} ({category}) साठी स्मरणपत्र मसुदा: तक्रार '{status}' दर्शवली आहे परंतु नागरिकांची पुष्टी/प्रतिक्रिया "
            "मिळालेली नाही ({sla_note}). शांतता म्हणजे निवारण किंवा संमतीचा पुरावा नाही."
        ),
    },
}


_CAT_LABELS: dict[str, dict[str, str]] = {
    "water": {"en": "Water", "hi": "पानी", "mr": "पाणी"},
    "roads": {"en": "Roads", "hi": "सड़कें", "mr": "रस्ते"},
    "sanitation": {"en": "Sanitation", "hi": "स्वच्छता", "mr": "स्वच्छता"},
    "electricity": {"en": "Electricity", "hi": "बिजली", "mr": "वीज"},
    "health": {"en": "Health", "hi": "स्वास्थ्य", "mr": "आरोग्य"},
    "other": {"en": "Other", "hi": "अन्य", "mr": "इतर"},
}

_DEPT_LABELS: dict[str, dict[str, str]] = {
    "Water Supply": {"en": "Water Supply", "hi": "जल आपूर्ति विभाग", "mr": "पाणीपुरवठा विभाग"},
    "Public Works": {"en": "Public Works", "hi": "लोक निर्माण विभाग", "mr": "सार्वजनिक बांधकाम विभाग"},
    "Sanitation": {"en": "Sanitation", "hi": "स्वच्छता विभाग", "mr": "स्वच्छता विभाग"},
    "Electricity": {"en": "Electricity", "hi": "विद्युत विभाग", "mr": "वीज विभाग"},
    "Health": {"en": "Health", "hi": "स्वास्थ्य विभाग", "mr": "आरोग्य विभाग"},
    "General Administration": {"en": "General Administration", "hi": "सामान्य प्रशासन", "mr": "सामान्य प्रशासन"},
}

_STATUS_LABELS: dict[str, dict[str, str]] = {
    "Submitted": {"en": "Submitted", "hi": "दर्ज", "mr": "नोंदवले"},
    "Pending Verification": {"en": "Pending Verification", "hi": "सत्यापन लंबित", "mr": "पडताळणी प्रलंबित"},
    "Verified": {"en": "Verified", "hi": "सत्यापित", "mr": "पडताळले"},
    "Assigned": {"en": "Assigned", "hi": "नियुक्त", "mr": "नियुक्त"},
    "In Progress": {"en": "In Progress", "hi": "प्रगति पर", "mr": "प्रगतीपथावर"},
    "Resolution Submitted": {"en": "Resolution Submitted", "hi": "समाधान प्रस्तुत", "mr": "निवारण सादर"},
    "Resolution Under Verification": {"en": "Resolution Under Verification", "hi": "समाधान सत्यापन में", "mr": "निवारण पडताळणीखाली"},
    "Pending Admin Approval": {"en": "Pending Admin Approval", "hi": "एडमिन अंतिम स्वीकृति लंबित", "mr": "अ‍ॅडमिन अंतिम मंजुरी प्रलंबित"},
    "Resolved": {"en": "Resolved", "hi": "सुलझा", "mr": "निवारण झाले"},
    "Disputed": {"en": "Disputed", "hi": "विवादित", "mr": "वादग्रस्त"},
    "Reopened": {"en": "Reopened", "hi": "पुनः खोली गई", "mr": "पुन्हा उघडली"},
    "pending": {"en": "Pending", "hi": "लंबित", "mr": "प्रलंबित"},
    "assigned": {"en": "Assigned", "hi": "नियुक्त", "mr": "नियुक्त"},
    "in_progress": {"en": "In Progress", "hi": "प्रगति पर", "mr": "प्रगतीपथावर"},
    "blocked": {"en": "Blocked", "hi": "अवरुद्ध", "mr": "अवरोधित"},
    "completed": {"en": "Completed", "hi": "पूर्ण", "mr": "पूर्ण"},
    "cancelled": {"en": "Cancelled", "hi": "रद्द", "mr": "रद्द"},
}


def _localize_sla_note(sla_note: str, lang: str) -> str:
    note = (sla_note or "").strip()
    if not note:
        return {"en": "SLA monitored", "hi": "SLA निगरानी में", "mr": "SLA निरीक्षणाखाली"}[lang]
    if lang == "en":
        return note
    if note.startswith("+") and note.endswith("h overdue"):
        hrs = note[1:-len("h overdue")].strip()
        return f"{hrs} घंटे विलंबित" if lang == "hi" else f"{hrs} तास विलंबित"
    if note.endswith("h left"):
        hrs = note[:-len("h left")].strip()
        return f"{hrs} घंटे शेष" if lang == "hi" else f"{hrs} तास शिल्लक"
    if note.endswith("h waiting"):
        hrs = note[:-len("h waiting")].strip()
        return f"{hrs} घंटे से प्रतीक्षा" if lang == "hi" else f"{hrs} तासांपासून प्रतीक्षा"
    static_map = {
        "task overdue": {"hi": "कार्य विलंबित", "mr": "काम विलंबित"},
        "SLA >= 75%": {"hi": "SLA समय का 75%+ व्यतीत", "mr": "SLA वेळेपैकी 75%+ पूर्ण"},
        "blocked/dependency": {"hi": "अवरोधित/निर्भरता", "mr": "अवरोधित/अवलंबित्व"},
        "details requested": {"hi": "अतिरिक्त विवरण आवश्यक", "mr": "अतिरिक्त तपशील आवश्यक"},
    }
    if note in static_map:
        return static_map[note][lang]
    return note


def generate_message(
    *,
    trigger_type: str,
    language: str,
    complaint_ref: str,
    category: str,
    status: str,
    department: str,
    task_status: str | None = None,
    sla_note: str = "",
    prior_count: int = 0,
) -> str:
    """Build strictly factual localized follow-up message from verified DB state."""
    lang = language if language in ("en", "hi", "mr") else "en"
    tpl_map = _TEMPLATES.get(trigger_type, _TEMPLATES["approaching_sla"])
    tpl = tpl_map.get(lang, tpl_map["en"])
    cat_key = category or "other"
    dept_key = department or "General Administration"
    st_key = status or "Pending Verification"
    tst_key = task_status or st_key
    return tpl.format(
        ref=complaint_ref,
        category=_CAT_LABELS.get(cat_key, {}).get(lang, cat_key),
        status=_STATUS_LABELS.get(st_key, {}).get(lang, st_key),
        department=_DEPT_LABELS.get(dept_key, {}).get(lang, dept_key),
        task_status=_STATUS_LABELS.get(tst_key, {}).get(lang, tst_key),
        sla_note=_localize_sla_note(sla_note, lang),
        prior_count=prior_count,
        followup_seq=prior_count + 1,
    )


def _complaint_sla_state(c: Complaint, ref_now: datetime) -> tuple[str, str]:
    if c.status == "Resolved" or c.sla_due is None:
        return "none", ""
    if ref_now > c.sla_due:
        hrs = round((ref_now - c.sla_due).total_seconds() / 3600.0, 1)
        return "overdue", f"+{hrs}h overdue"
    created = c.created_at or ref_now
    total = (c.sla_due - created).total_seconds()
    if total > 0:
        elapsed = max(0.0, (ref_now - created).total_seconds()) / total
        if elapsed >= SLA_WARNING_PCT:
            left = round((c.sla_due - ref_now).total_seconds() / 3600.0, 1)
            return "at_risk", f"{left}h left"
    return "on_track", ""


def _needs_citizen_info(c: Complaint) -> bool:
    trace = c.ai_trace if isinstance(c.ai_trace, list) else []
    u_step = next((s for s in trace if isinstance(s, dict) and s.get("agent") == "understanding"), None)
    if not isinstance(u_step, dict):
        return False
    out = u_step.get("out") if isinstance(u_step.get("out"), dict) else {}
    return bool(out.get("clarification_required")) or bool(out.get("missing_information"))


def _build_dedup_key(trigger_type: str, complaint_id: int, task_id: int | None, prior_count: int = 0) -> str:
    scope = f"task-{task_id}" if task_id is not None else "complaint"
    if trigger_type == "repeated_delay":
        return f"{trigger_type}:{complaint_id}:{scope}:seq-{prior_count + 1}"
    return f"{trigger_type}:{complaint_id}:{scope}"


def observe_and_recommend(db: Session, ref_now: datetime | None = None) -> list[dict[str, Any]]:
    """Observe -> Analyze -> Recommend (read-only, zero DB mutation, excludes unreviewed sensitive)."""
    ts = ref_now or now()
    eligible_filter = or_(
        Complaint.sensitive.is_(False),
        Complaint.sensitive.is_(None),
        Complaint.human_reviewed.is_(True),
    )
    complaints = (
        db.query(Complaint)
        .filter(Complaint.status != "Resolved", eligible_filter)
        .order_by(Complaint.id.desc())
        .all()
    )
    if not complaints:
        return []

    existing_keys = {r[0] for r in db.query(FollowUpAction.dedup_key).all()}
    prior_by_c: dict[int, list[FollowUpAction]] = {}
    for row in db.query(FollowUpAction).filter(FollowUpAction.status == "approved").all():
        prior_by_c.setdefault(row.complaint_id, []).append(row)

    intel = coordination_intelligence.monitor_coordination(db, ref_now=ts)
    stalled_map = {s["complaint_id"]: s for s in intel["stalled_complaints"]}
    blocked_map = {b["task_id"]: b for b in intel["blocked_tasks"]}
    overdue_task_map = {o["task_id"]: o for o in intel["overdue_tasks"]}
    at_risk_task_map = {a["task_id"]: a for a in intel["at_risk_tasks"]}

    recs: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def add_rec(
        *,
        c: Complaint,
        trigger_type: str,
        audience: str,
        department: str,
        task_id: int | None = None,
        task_status: str | None = None,
        sla_note: str = "",
        prior_count: int = 0,
    ) -> None:
        key = _build_dedup_key(trigger_type, c.id, task_id, prior_count)
        if key in existing_keys or key in seen_keys:
            return
        seen_keys.add(key)
        lang = c.language if c.language in ("en", "hi", "mr") else "en"
        recs.append({
            "dedup_key": key,
            "ref": ref(c),
            "complaint_id": c.id,
            "task_id": task_id,
            "trigger_type": trigger_type,
            "audience": audience,
            "language": lang,
            "department": department,
            "status": c.status,
            "task_status": task_status,
            "sla_note": sla_note,
            "prior_followups": prior_count,
            "reason_key": f"followup.reason.{trigger_type}",
            "preview_message": generate_message(
                trigger_type=trigger_type,
                language=lang,
                complaint_ref=ref(c),
                category=c.category or "other",
                status=c.status,
                department=department,
                task_status=task_status,
                sla_note=sla_note,
                prior_count=prior_count,
            ),
            "auto_action_taken": False,
        })

    for c in complaints:
        dept = c.department or "General Administration"
        prior = prior_by_c.get(c.id, [])
        c_state, c_note = _complaint_sla_state(c, ts)

        # Repeated delay after previous approved follow-up (>= 24h elapsed and still delayed).
        if prior and c_state in ("overdue", "at_risk"):
            latest_at = max((p.approved_at or p.created_at for p in prior if (p.approved_at or p.created_at) is not None), default=None)
            if latest_at is not None and (ts - latest_at).total_seconds() / 3600.0 >= REPEAT_DELAY_HOURS:
                add_rec(
                    c=c,
                    trigger_type="repeated_delay",
                    audience="department",
                    department=dept,
                    sla_note=c_note,
                    prior_count=len(prior),
                )

        if c_state == "overdue":
            add_rec(c=c, trigger_type="overdue_sla", audience="department", department=dept, sla_note=c_note)
        elif c_state == "at_risk":
            add_rec(c=c, trigger_type="approaching_sla", audience="department", department=dept, sla_note=c_note)

        if _needs_citizen_info(c) and c.status in ("Pending Verification", "Submitted"):
            add_rec(c=c, trigger_type="missing_citizen_info", audience="citizen", department=dept, sla_note="details requested")
            age_h = (ts - (c.created_at or ts)).total_seconds() / 3600.0
            if age_h >= SILENT_CLARIFICATION_HOURS:
                add_rec(
                    c=c,
                    trigger_type="unanswered_clarification",
                    audience="officer" if (c.urgency == "high") else "citizen",
                    department=dept,
                    sla_note=f"{round(age_h, 1)}h waiting",
                )

        tasks = db.query(DepartmentTask).filter_by(complaint_id=c.id).all()
        for t in tasks:
            if t.status in ("completed", "cancelled"):
                continue
            if t.id in overdue_task_map:
                add_rec(
                    c=c,
                    trigger_type="overdue_sla",
                    audience="officer",
                    department=t.department,
                    task_id=t.id,
                    task_status=t.status,
                    sla_note="task overdue",
                )
            elif t.id in at_risk_task_map:
                add_rec(
                    c=c,
                    trigger_type="approaching_sla",
                    audience="officer",
                    department=t.department,
                    task_id=t.id,
                    task_status=t.status,
                    sla_note="SLA >= 75%",
                )
            if t.id in blocked_map:
                add_rec(
                    c=c,
                    trigger_type="blocked_task",
                    audience="department",
                    department=t.department,
                    task_id=t.id,
                    task_status=t.status,
                    sla_note="blocked/dependency",
                )
            elif c.id in stalled_map and t.id in stalled_map[c.id]["task_ids"]:
                hrs = stalled_map[c.id]["hours_waiting"]
                add_rec(
                    c=c,
                    trigger_type="task_no_progress",
                    audience="officer",
                    department=t.department,
                    task_id=t.id,
                    task_status=t.status,
                    sla_note=f"{hrs}h waiting",
                )

    # Silent-citizen unconfirmed closures (Resolved > 72h with NO Feedback; silence != consent).
    from models import Feedback
    resolved_rows = (
        db.query(Complaint)
        .filter(Complaint.status == "Resolved", eligible_filter)
        .order_by(Complaint.id.desc())
        .all()
    )
    if resolved_rows:
        fb_cids = {r[0] for r in db.query(Feedback.complaint_id).all()}
        for rc in resolved_rows:
            if rc.id in fb_cids or rc.resolved_at is None:
                continue
            elapsed_h = (ts - rc.resolved_at).total_seconds() / 3600.0
            if elapsed_h >= SILENT_CLOSURE_HOURS:
                add_rec(
                    c=rc,
                    trigger_type="unconfirmed_closure",
                    audience="citizen",
                    department=rc.department or "General Administration",
                    sla_note=f"{round(elapsed_h, 1)}h waiting",
                )

    return recs


def create_draft(
    db: Session,
    c: Complaint,
    *,
    trigger_type: str,
    audience: str,
    language: str,
    task_id: int | None,
    message_text: str | None,
    actor: str,
) -> FollowUpAction:
    if trigger_type not in _VALID_TRIGGERS:
        raise HTTPException(422, "invalid")
    if c.sensitive and c.human_reviewed is not True:
        raise HTTPException(409, "review_required")

    task = None
    if task_id is not None:
        task = db.get(DepartmentTask, task_id)
        if not task or task.complaint_id != c.id:
            raise HTTPException(404, "not_found")

    prior_count = db.query(FollowUpAction).filter_by(complaint_id=c.id, status="approved").count()
    dedup_key = _build_dedup_key(trigger_type, c.id, task_id, prior_count)
    if db.query(FollowUpAction).filter_by(dedup_key=dedup_key).first():
        raise HTTPException(409, "duplicate_followup")

    dept = task.department if task else (c.department or "General Administration")
    _, c_note = _complaint_sla_state(c, now())
    lang = language if language in ("en", "hi", "mr") else "en"
    body = (message_text or "").strip() or generate_message(
        trigger_type=trigger_type,
        language=lang,
        complaint_ref=ref(c),
        category=c.category or "other",
        status=c.status,
        department=dept,
        task_status=task.status if task else None,
        sla_note=c_note,
        prior_count=prior_count,
    )

    row = FollowUpAction(
        complaint_id=c.id,
        task_id=task_id,
        dedup_key=dedup_key,
        trigger_type=trigger_type,
        audience=audience,
        language=lang,
        message_text=body,
        reason_key=f"followup.reason.{trigger_type}",
        status="draft",
        delivery_status="not_sent",
        delivery_channel=None,
        created_by=actor,
        created_at=now(),
        updated_at=now(),
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "duplicate_followup")
    audit(
        db,
        actor,
        "followup_draft_created",
        ref(c),
        followup_id=row.id,
        trigger_type=trigger_type,
        audience=audience,
        language=lang,
        task_id=task_id,
    )
    db.commit()
    db.refresh(row)
    return row


def update_draft(
    db: Session,
    followup_id: int,
    *,
    message_text: str | None,
    review_note: str | None,
    mark_in_review: bool,
    actor: str,
) -> FollowUpAction:
    row = db.get(FollowUpAction, followup_id)
    if not row:
        raise HTTPException(404, "not_found")
    if row.status not in ("draft", "in_review"):
        raise HTTPException(409, "invalid_status")
    if message_text is not None and message_text.strip():
        row.message_text = message_text.strip()
    if review_note is not None:
        row.review_note = review_note.strip() or None
    if mark_in_review and row.status == "draft":
        row.status = "in_review"
    row.reviewed_by = actor
    row.updated_at = now()
    c = db.get(Complaint, row.complaint_id)
    audit(db, actor, "followup_reviewed", ref(c) if c else f"FU-{row.id}", followup_id=row.id, status=row.status)
    db.commit()
    db.refresh(row)
    return row


def approve_followup(db: Session, followup_id: int, *, actor: str, review_note: str | None = None) -> FollowUpAction:
    row = db.get(FollowUpAction, followup_id)
    if not row:
        raise HTTPException(404, "not_found")
    if row.status not in ("draft", "in_review"):
        raise HTTPException(409, "invalid_status")
    c = db.get(Complaint, row.complaint_id)
    if c and c.sensitive and c.human_reviewed is not True:
        raise HTTPException(409, "review_required")

    ts = now()
    row.status = "approved"
    # Truthfulness rule: never claim SMS/WhatsApp/email was sent without confirmed external delivery.
    if row.audience == "citizen":
        row.delivery_channel = "in_app_portal"
        row.delivery_status = "pending_channel"
    else:
        row.delivery_channel = "internal_note"
        row.delivery_status = "not_sent"
    row.sent_at = None
    if review_note is not None and review_note.strip():
        row.review_note = review_note.strip()
    row.reviewed_by = actor
    row.approved_at = ts
    row.updated_at = ts
    audit(
        db,
        actor,
        "followup_approved",
        ref(c) if c else f"FU-{row.id}",
        followup_id=row.id,
        audience=row.audience,
        delivery_status=row.delivery_status,
        delivery_channel=row.delivery_channel,
    )
    db.commit()
    db.refresh(row)
    return row


def dismiss_followup(db: Session, followup_id: int, *, actor: str, reason: str) -> FollowUpAction:
    row = db.get(FollowUpAction, followup_id)
    if not row:
        raise HTTPException(404, "not_found")
    if row.status not in ("draft", "in_review"):
        raise HTTPException(409, "invalid_status")
    row.status = "dismissed"
    row.review_note = reason.strip()
    row.reviewed_by = actor
    row.updated_at = now()
    c = db.get(Complaint, row.complaint_id)
    audit(db, actor, "followup_dismissed", ref(c) if c else f"FU-{row.id}", followup_id=row.id, reason=reason.strip())
    db.commit()
    db.refresh(row)
    return row


def officer_respond(db: Session, followup_id: int, *, officer: User, response_text: str) -> FollowUpAction:
    row = db.get(FollowUpAction, followup_id)
    if not row:
        raise HTTPException(404, "not_found")
    if row.audience == "citizen":
        raise HTTPException(403, "forbidden")
    c = db.get(Complaint, row.complaint_id)
    if not c:
        raise HTTPException(404, "not_found")
    if c.sensitive and c.human_reviewed is not True:
        raise HTTPException(409, "review_required")
    task = db.get(DepartmentTask, row.task_id) if row.task_id else None
    authorized = (c.officer_id == officer.id) or (task is not None and task.assigned_officer_id == officer.id)
    if not authorized:
        raise HTTPException(403, "forbidden")
    row.officer_response = response_text.strip()
    row.updated_at = now()
    audit(db, officer.login_id, "followup_officer_response", ref(c), followup_id=row.id)
    db.commit()
    db.refresh(row)
    return row


def serialize_staff(row: FollowUpAction) -> dict[str, Any]:
    return {
        "id": row.id,
        "complaint_id": row.complaint_id,
        "ref": f"GRV-{1000 + row.complaint_id}",
        "task_id": row.task_id,
        "dedup_key": row.dedup_key,
        "trigger_type": row.trigger_type,
        "audience": row.audience,
        "language": row.language,
        "message_text": row.message_text,
        "reason_key": row.reason_key,
        "status": row.status,
        "delivery_status": row.delivery_status,
        "delivery_channel": row.delivery_channel,
        "officer_response": row.officer_response,
        "review_note": row.review_note,
        "created_by": row.created_by,
        "reviewed_by": row.reviewed_by,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "approved_at": row.approved_at,
        "sent_at": row.sent_at,
    }


def citizen_followups(db: Session, complaint_id: int) -> list[dict[str, Any]]:
    """Strictly approved citizen-audience messages only; zero internal notes or staff drafts."""
    c = db.get(Complaint, complaint_id)
    if not c or (c.sensitive and c.human_reviewed is not True):
        return []
    rows = (
        db.query(FollowUpAction)
        .filter_by(complaint_id=complaint_id, status="approved", audience="citizen")
        .order_by(FollowUpAction.approved_at.asc(), FollowUpAction.id.asc())
        .all()
    )
    return [
        {
            "ref": f"GRV-{1000 + r.complaint_id}",
            "trigger_type": r.trigger_type,
            "message_text": r.message_text,
            "language": r.language,
            "approved_at": r.approved_at,
            "delivery_status": r.delivery_status,
            "delivery_channel": r.delivery_channel,
        }
        for r in rows
    ]
