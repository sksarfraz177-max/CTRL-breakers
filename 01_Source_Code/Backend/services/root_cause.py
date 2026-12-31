"""Phase 4 / Extension 6: Deterministic possible root-cause & offline ward hotspot intelligence.

Safety & epistemic guarantees:
- Reuses `civic_memory.normalize_place()`, `haversine_metres()`, and `GPS_PROXIMITY_METRES` (150m)
  while preserving strict area/ward disambiguation (never merges distinct localities).
- Purely deterministic historical heuristics (`estimate_type='historical_heuristic'`,
  `hypothesis_type='possible_root_cause'`, never presented as confirmed engineering diagnosis).
- Integrates `TruthAssessment` high contradictions into failed-repair evidence.
- Explicitly separates multi-report clusters of ONE active incident (same location within 14d,
  duplicate links) from RECURRING incidents over time (resolved then recurred / reopened).
- Preventive action decisions require explicit authorized Admin approval/dismissal, are fully
  audited, and never auto-execute work orders or auto-close complaints.
- Never exposes citizen phone numbers, names, private addresses, or precise home GPS publicly.
- Excludes unreviewed sensitive complaints; strictly scopes officers to `officer_id == user.id`.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from catalog import CATEGORIES
from models import Complaint, Feedback, PreventiveAction, Report, TruthAssessment, now
from services.workflow import ref
from security import audit
from services import civic_memory

_FAILED_REPAIR_CONTRADICTIONS = frozenset({
    "resolution_scope_mismatch",
    "generic_report_on_recurring_issue",
    "verifier_high_vs_citizen_low",
    "duplicate_evidence_reuse",
    "approved_with_negative_feedback",
    "current_cycle_approved_then_reopened",
})

_SYMPTOM_CAUSE_RULES: dict[tuple[str, str], dict[str, Any]] = {
    ("water", "leakage"): {
        "cause_key": "aging_pipeline_or_joint_failure",
        "action_key": "inspect_pressure_valves_and_pipe_joints",
        "symptoms": ("leak", "burst", "seep", "pressure", "crack", "गळती", "रिसाव", "फुट"),
    },
    ("water", "contaminated"): {
        "cause_key": "cross_connection_or_drain_intrusion",
        "action_key": "inspect_water_line_near_drain_and_test_quality",
        "symptoms": ("dirty", "smell", "muddy", "brown", "sewage", "गंदे", "दुर्गंध", "गढूळ"),
    },
    ("water", "no_supply"): {
        "cause_key": "feeder_valve_or_supply_schedule_bottleneck",
        "action_key": "inspect_feeder_valve_and_tail_end_pressure",
        "symptoms": ("no water", "dry", "low pressure", "band", "पाणी नाही", "बंद"),
    },
    ("roads", "pothole"): {
        "cause_key": "subbase_drainage_or_patch_quality_failure",
        "action_key": "inspect_road_subbase_drainage_and_compaction",
        "symptoms": ("pothole", "water", "rain", "crack", "khadda", "gaddha", "खड्डे", "गड्ढा"),
    },
    ("roads", "damaged"): {
        "cause_key": "heavy_traffic_wear_or_utility_trench_reinstatement",
        "action_key": "inspect_surface_resurfacing_and_utility_cuts",
        "symptoms": ("broken", "damaged", "caved", "sink", "collapse", "उखड", "तूट"),
    },
    ("sanitation", "drainage"): {
        "cause_key": "silt_buildup_or_undersized_drain_capacity",
        "action_key": "schedule_desilting_and_inspect_downstream_outfall",
        "symptoms": ("overflow", "blocked", "choked", "gutter", "nali", "तुंब", "ओवरफ्लो"),
    },
    ("sanitation", "garbage"): {
        "cause_key": "collection_frequency_gap_or_dumping_hotspot",
        "action_key": "review_collection_route_and_bin_capacity",
        "symptoms": ("garbage", "waste", "dump", "smell", "kachra", "कचरा", "कूड़ा"),
    },
    ("electricity", "streetlight"): {
        "cause_key": "feeder_timer_or_wiring_fault_on_pole_line",
        "action_key": "inspect_pole_line_insulation_and_timer_box",
        "symptoms": ("dark", "flicker", "bulb", "pole", "batti", "दिवा", "बत्ती"),
    },
    ("electricity", "outage"): {
        "cause_key": "transformer_overload_or_local_cable_fault",
        "action_key": "inspect_transformer_load_and_underground_joints",
        "symptoms": ("power", "cut", "outage", "trip", "bijli", "वीज", "बिजली"),
    },
    ("electricity", "hazard"): {
        "cause_key": "exposed_wiring_or_insulation_degradation",
        "action_key": "priority_safety_isolation_and_insulation_check",
        "symptoms": ("spark", "shock", "hanging", "wire", "शॉर्ट", "तार"),
    },
    ("health", "mosquito"): {
        "cause_key": "stagnant_water_breeding_linked_to_drainage",
        "action_key": "coordinate_fogging_with_stagnant_water_removal",
        "symptoms": ("mosquito", "stagnant", "dengue", "malaria", "मच्छर", "डास"),
    },
}


def _utc_naive(dt: datetime | None) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo is not None else dt


def _group_locality_key(
    c: Complaint,
    gps_anchors: list[tuple[float, float, str, str]],
) -> tuple[str, str]:
    """Build normalized locality key reusing civic_memory.normalize_place() and 150m GPS clustering.

    Preserves strict area/ward disambiguation so e.g. 'Baner Rd' == 'Baner Road',
    'Ward No. 12' == 'Prabhag 12', while 'Station Road' in two distinct areas stays separate.
    """
    ward = civic_memory.normalize_place(c.ward)
    area = civic_memory.normalize_place(c.area)
    street = civic_memory.normalize_place(c.street)
    landmark = civic_memory.normalize_place(c.landmark)

    # First try 150m GPS clustering ONLY if area/ward do not explicitly conflict.
    if c.latitude is not None and c.longitude is not None:
        for alat, alon, akey, alabel in gps_anchors:
            dist = civic_memory.haversine_metres(c.latitude, c.longitude, alat, alon)
            if dist is not None and dist <= civic_memory.GPS_PROXIMITY_METRES:
                # Reject merge if both specify non-matching areas.
                if area and f"|area:{area}" not in akey and "area:" in akey and "area:unspecified" not in akey:
                    continue
                return akey, alabel

    if ward:
        label = c.ward.strip()
        if c.area and c.area.strip():
            label = f"{c.area.strip()} ({c.ward.strip()})"
        key = f"ward:{ward}|area:{area or 'unspecified'}"
    elif street or landmark:
        parts = [p.strip() for p in (c.area, c.street, c.landmark) if p and p.strip()]
        label = ", ".join(parts[:2])
        key = f"area:{area or 'unspecified'}|street:{street}|lm:{landmark}"
    elif area:
        label = c.area.strip()
        key = f"area:{area}"
    else:
        return "unspecified", "Unspecified locality"

    if c.latitude is not None and c.longitude is not None:
        gps_anchors.append((float(c.latitude), float(c.longitude), key, label))
    return key, label


def _extract_assets_and_symptoms(c: Complaint) -> tuple[str | None, list[str]]:
    trace = c.ai_trace if isinstance(c.ai_trace, list) else []
    asset = None
    syms: list[str] = []
    for step in trace:
        if isinstance(step, dict) and step.get("agent") == "understanding":
            out = step.get("out") or {}
            if isinstance(out.get("affected_asset"), str) and out["affected_asset"].strip():
                asset = out["affected_asset"].strip().lower()
            syms.extend(str(s).lower() for s in (out.get("symptoms") or []) if isinstance(s, str))
    return asset, syms


def _classify_cluster_temporal(members: list[Complaint]) -> tuple[str, int, int]:
    """Separate multi-report single incident from recurring incidents over time."""
    sorted_m = sorted(members, key=lambda x: (_utc_naive(x.created_at) or datetime.min, x.id))
    reopen_or_rec = any(
        (m.reopen_count or 0) > 0 or m.recurrence_of is not None or m.relation_type == "recurrence"
        for m in sorted_m
    )
    dates = [_utc_naive(m.created_at) for m in sorted_m if m.created_at is not None]
    day_span = (max(dates) - min(dates)).days if len(dates) >= 2 else 0

    dup_linked = sum(1 for m in sorted_m if m.duplicate_of is not None)
    distinct_incidents = max(1, len(sorted_m) - dup_linked)

    if reopen_or_rec:
        return "recurring_incidents_over_time", day_span, distinct_incidents
    if len(sorted_m) >= 2 and day_span <= 14 and (dup_linked > 0 or distinct_incidents < len(sorted_m)):
        return "single_incident_multiple_reports", day_span, distinct_incidents
    if len(sorted_m) >= 2 and day_span > 14:
        return "recurring_incidents_over_time", day_span, distinct_incidents
    return "single_incident_multiple_reports", day_span, distinct_incidents


def _latest_truth_contradictions(db: Session, cids: list[int]) -> dict[int, list[str]]:
    """Return latest non-blocked TruthAssessment high-signal contradiction codes per complaint."""
    if not cids:
        return {}
    rows = (
        db.query(TruthAssessment)
        .filter(
            TruthAssessment.complaint_id.in_(cids),
            TruthAssessment.assessment_status != "blocked_human_review",
        )
        .order_by(TruthAssessment.complaint_id.asc(), TruthAssessment.id.desc())
        .all()
    )
    out: dict[int, list[str]] = {}
    for row in rows:
        if row.complaint_id in out:
            continue
        raw_codes = row.contradiction_codes if isinstance(row.contradiction_codes, list) else []
        matched = sorted({str(code) for code in raw_codes if str(code) in _FAILED_REPAIR_CONTRADICTIONS})
        out[row.complaint_id] = matched
    return out


def _has_failed_repair_signal(
    c: Complaint,
    reports_by_cid: dict[int, list[Report]],
    fb_by_cid: dict[int, Feedback],
    truth_by_cid: dict[int, list[str]],
) -> bool:
    if (c.reopen_count or 0) > 0:
        return True
    if any(r.kind == "review" and r.result == "rejected" for r in reports_by_cid.get(c.id, [])):
        return True
    fb = fb_by_cid.get(c.id)
    if fb is not None and fb.rating is not None and fb.rating <= 2:
        return True
    if truth_by_cid.get(c.id):
        return True
    return False


def _latest_decisions_map(db: Session, pattern_keys: list[str]) -> dict[str, PreventiveAction]:
    if not pattern_keys:
        return {}
    rows = (
        db.query(PreventiveAction)
        .filter(PreventiveAction.pattern_key.in_(pattern_keys))
        .order_by(PreventiveAction.id.desc())
        .all()
    )
    out: dict[str, PreventiveAction] = {}
    for row in rows:
        if row.pattern_key not in out:
            out[row.pattern_key] = row
    return out


def infer_possible_root_causes(
    db: Session,
    user=None,
    *,
    days: int | None = 90,
    category: str | None = None,
) -> dict[str, Any]:
    """Deterministic possible root-cause hypotheses with explicit uncertainty & citations.

    Excludes unreviewed sensitive complaints. Officers strictly see clusters from their
    own assigned complaints (`officer_id == user.id`). Zero PII or precise home GPS exposed.
    """
    ref_dt = now()
    is_admin = user is not None and getattr(user, "role", None) == "admin"
    q = db.query(Complaint).filter(
        or_(
            Complaint.sensitive.is_(False),
            Complaint.sensitive.is_(None),
            Complaint.human_reviewed.is_(True),
        )
    )
    if user is not None and getattr(user, "role", None) == "officer":
        q = q.filter(Complaint.officer_id == user.id)
    if days is not None and days > 0:
        q = q.filter(Complaint.created_at >= ref_dt - timedelta(days=days))

    all_rows = q.order_by(Complaint.created_at.asc(), Complaint.id.asc()).all()
    if not all_rows:
        return {
            "hypothesis_type": "possible_root_cause",
            "estimate_type": "historical_heuristic",
            "disclaimer_key": "root_cause.disclaimer",
            "period_days": days if days is not None and days > 0 else 0,
            "hypotheses": [],
        }

    cids = [r.id for r in all_rows]
    reports_by_cid: dict[int, list[Report]] = defaultdict(list)
    for rep in db.query(Report).filter(Report.complaint_id.in_(cids)).all():
        reports_by_cid[rep.complaint_id].append(rep)
    fb_by_cid: dict[int, Feedback] = {
        fb.complaint_id: fb for fb in db.query(Feedback).filter(Feedback.complaint_id.in_(cids)).all()
    }
    truth_by_cid = _latest_truth_contradictions(db, cids)

    # Group strictly by normalized locality + 150m GPS clustering (never merging distinct areas).
    gps_anchors: list[tuple[float, float, str, str]] = []
    by_loc: dict[str, list[Complaint]] = defaultdict(list)
    loc_labels: dict[str, str] = {}
    for c in all_rows:
        lk, label = _group_locality_key(c, gps_anchors)
        if lk == "unspecified":
            continue
        by_loc[lk].append(c)
        loc_labels.setdefault(lk, label)

    filter_cat = category if category and category in CATEGORIES else None
    hypotheses: list[dict[str, Any]] = []
    for lk, loc_rows in sorted(by_loc.items()):
        by_cat_sub: dict[tuple[str, str], list[Complaint]] = defaultdict(list)
        cats_present: Counter = Counter()
        refs_by_cat: dict[str, list[str]] = defaultdict(list)
        for c in loc_rows:
            cat = c.category or "other"
            sub = c.subcategory or "general"
            by_cat_sub[(cat, sub)].append(c)
            cats_present[cat] += 1
            refs_by_cat[cat].append(f"GRV-{1000 + c.id}")

        for (cat, sub), members in sorted(by_cat_sub.items()):
            if filter_cat and cat != filter_cat:
                continue
            reopen_sum = sum(int(m.reopen_count or 0) for m in members)
            rec_count = sum(1 for m in members if m.recurrence_of is not None or m.relation_type == "recurrence")
            breach_flags = {
                m.id: bool((m.cycle_sla_due or m.sla_due) is not None and ((m.resolved_at or ref_dt) > (m.cycle_sla_due or m.sla_due)))
                for m in members
            }
            breach_count = sum(1 for v in breach_flags.values() if v)
            failed_flags = {
                m.id: _has_failed_repair_signal(m, reports_by_cid, fb_by_cid, truth_by_cid)
                for m in members
            }
            failed_repairs = sum(1 for v in failed_flags.values() if v)
            truth_contradiction_count = sum(1 for m in members if truth_by_cid.get(m.id))

            if len(members) < 2 and reopen_sum == 0 and rec_count == 0 and failed_repairs == 0:
                continue

            pattern_kind, day_span, distinct_incidents = _classify_cluster_temporal(members)
            rule = _SYMPTOM_CAUSE_RULES.get((cat, sub), {
                "cause_key": "unspecified_localized_pattern",
                "action_key": "conduct_joint_field_inspection",
                "symptoms": (),
            })
            matched_symptoms: set[str] = set()
            assets: set[str] = set()
            for m in members:
                asset, syms = _extract_assets_and_symptoms(m)
                if asset:
                    assets.add(asset)
                blob = f"{m.title or ''} {m.description or ''} {' '.join(syms)}".lower()
                for tok in rule["symptoms"]:
                    if tok in blob:
                        matched_symptoms.add(tok)

            cross_cats = sorted(k for k in cats_present.keys() if k != cat and k != "other")
            cross_note = None
            cross_refs: list[str] = []
            if ("sanitation" in cats_present and "roads" in cats_present) and cat in ("sanitation", "roads"):
                cross_note = "drainage_waterlogging_may_accelerate_road_damage"
                other_k = "roads" if cat == "sanitation" else "sanitation"
                cross_refs = refs_by_cat[other_k][:5]
            elif ("sanitation" in cats_present and "health" in cats_present) and cat in ("sanitation", "health"):
                cross_note = "drainage_or_waste_may_correlate_with_mosquito_complaints"
                other_k = "health" if cat == "sanitation" else "sanitation"
                cross_refs = refs_by_cat[other_k][:5]
            elif ("water" in cats_present and "roads" in cats_present) and cat in ("water", "roads"):
                cross_note = "underground_water_leak_may_correlate_with_road_damage"
                other_k = "roads" if cat == "water" else "water"
                cross_refs = refs_by_cat[other_k][:5]

            evidence_points = (
                (2 if pattern_kind == "recurring_incidents_over_time" else 0)
                + (2 if failed_repairs >= 1 else 0)
                + (1 if truth_contradiction_count >= 1 else 0)
                + (1 if breach_count >= 1 else 0)
                + (1 if len(members) >= 3 else 0)
                + (1 if matched_symptoms else 0)
                + (1 if cross_note else 0)
            )
            strength = "strong" if evidence_points >= 4 else "moderate" if evidence_points >= 2 else "weak"
            uncertainty_reasons = ["historical_heuristic_not_confirmed_diagnosis"]
            if strength == "weak":
                uncertainty_reasons.append("limited_sample_or_single_cycle")
            if pattern_kind == "single_incident_multiple_reports":
                uncertainty_reasons.append("multiple_reports_may_be_one_unfixed_incident")
            if not any(m.latitude is not None and m.longitude is not None for m in members):
                uncertainty_reasons.append("no_gps_coordinates_text_locality_only")
            if truth_contradiction_count >= 1:
                uncertainty_reasons.append("truth_assessment_contradiction_present")

            citations = [
                {
                    "ref": f"GRV-{1000 + m.id}",
                    "created_date": _utc_naive(m.created_at).strftime("%Y-%m-%d") if m.created_at else None,
                    "status": m.status,
                    "relation_type": m.relation_type,
                    "reopen_count": int(m.reopen_count or 0),
                    "sla_breached": breach_flags[m.id],
                    "failed_repair": failed_flags[m.id],
                    "truth_contradictions": truth_by_cid.get(m.id, []),
                }
                for m in members[-10:]
            ]

            pattern_key = f"{lk}|{cat}|{sub}"[:240]
            hypotheses.append({
                "pattern_key": pattern_key,
                "locality_key": lk,
                "locality_label": loc_labels[lk],
                "category": cat,
                "subcategory": sub,
                "hypothesis_type": "possible_root_cause",
                "estimate_type": "historical_heuristic",
                "confidence_note": "not_confirmed_engineering_diagnosis",
                "pattern_kind": pattern_kind,
                "report_count": len(members),
                "distinct_incident_estimate": distinct_incidents,
                "day_span": day_span,
                "reopen_total": reopen_sum,
                "recurrence_count": rec_count,
                "sla_breach_count": breach_count,
                "failed_repair_count": failed_repairs,
                "truth_contradiction_count": truth_contradiction_count,
                "affected_assets": sorted(assets)[:5],
                "matched_symptoms": sorted(matched_symptoms)[:6],
                "cross_category_links": cross_cats,
                "cross_category_hypothesis": cross_note,
                "cross_category_refs": cross_refs,
                "possible_cause_key": rule["cause_key"],
                "preventive_action_key": rule["action_key"],
                "evidence_strength": strength,
                "uncertainty_reasons": uncertainty_reasons,
                "citations": citations,
                "preventive_decision": None,
            })

    # Attach latest human-reviewed preventive decision (non-sensitive summary for officers).
    dec_map = _latest_decisions_map(db, [h["pattern_key"] for h in hypotheses])
    for h in hypotheses:
        pa = dec_map.get(h["pattern_key"])
        if pa is not None:
            h["preventive_decision"] = {
                "id": pa.id,
                "decision": pa.decision,
                "decided_at": pa.decided_at,
                "stale_after_new_reports": h["report_count"] > (pa.report_count_at_decision or 0),
                "uncertainty_note": pa.uncertainty_note,
                **({"note": pa.note, "decided_by": pa.decided_by, "evidence_refs": list(pa.evidence_refs or [])} if is_admin else {}),
            }

    hypotheses.sort(key=lambda h: (
        0 if h["pattern_kind"] == "recurring_incidents_over_time" else 1,
        -h["report_count"],
        -h["failed_repair_count"],
        h["locality_label"],
    ))
    return {
        "hypothesis_type": "possible_root_cause",
        "estimate_type": "historical_heuristic",
        "disclaimer_key": "root_cause.disclaimer",
        "period_days": days if days is not None and days > 0 else 0,
        "hypotheses": hypotheses[:30],
    }


def record_preventive_decision(
    db: Session,
    *,
    pattern_key: str,
    locality_label: str,
    category: str,
    subcategory: str,
    possible_cause_key: str,
    preventive_action_key: str,
    decision: str,
    note: str,
    evidence_refs: list[str],
    report_count: int,
    admin_login: str,
) -> PreventiveAction:
    """Persist an advisory human decision (never auto-executes work orders or closes cases)."""
    if decision not in ("approved", "dismissed"):
        raise HTTPException(422, "invalid_decision")
    clean_note = note.strip()
    if len(clean_note) < 5:
        raise HTTPException(422, "invalid")
    safe_refs = [r for r in evidence_refs if isinstance(r, str) and r.startswith("GRV-")][:15]
    row = PreventiveAction(
        pattern_key=pattern_key.strip()[:240],
        locality_label=locality_label.strip()[:200],
        category=category.strip()[:100],
        subcategory=subcategory.strip()[:100],
        possible_cause_key=possible_cause_key.strip()[:100],
        preventive_action_key=preventive_action_key.strip()[:100],
        decision=decision,
        note=clean_note[:1000],
        evidence_refs=safe_refs,
        report_count_at_decision=max(0, int(report_count)),
        uncertainty_note="historical_heuristic_not_confirmed_diagnosis",
        decided_by=admin_login,
        decided_at=now(),
    )
    db.add(row)
    db.flush()
    audit(
        db,
        admin_login,
        "preventive_action_decided",
        row.category,
        preventive_action_id=row.id,
        pattern_key=row.pattern_key,
        decision=row.decision,
        evidence_count=len(safe_refs),
        auto_executed=False,
    )
    db.commit()
    db.refresh(row)
    return row


def list_preventive_actions(db: Session, *, limit: int = 100) -> list[dict[str, Any]]:
    rows = db.query(PreventiveAction).order_by(PreventiveAction.id.desc()).limit(limit).all()
    return [
        {
            "id": r.id,
            "pattern_key": r.pattern_key,
            "locality_label": r.locality_label,
            "category": r.category,
            "subcategory": r.subcategory,
            "possible_cause_key": r.possible_cause_key,
            "preventive_action_key": r.preventive_action_key,
            "decision": r.decision,
            "note": r.note,
            "evidence_refs": list(r.evidence_refs or []),
            "report_count_at_decision": r.report_count_at_decision,
            "uncertainty_note": r.uncertainty_note,
            "decided_by": r.decided_by,
            "decided_at": r.decided_at,
        }
        for r in rows
    ]


def aggregated_hotspots(
    db: Session,
    *,
    public_only: bool = True,
    days: int | None = 90,
    category: str | None = None,
    officer_id: int | None = None,
) -> dict[str, Any]:
    """Return offline-compatible aggregated ward/area × category hotspot counts.

    NEVER exposes precise citizen home coordinates, phone numbers, descriptions, or PII.
    """
    ref_dt = now()
    q = db.query(Complaint).filter(
        or_(
            Complaint.sensitive.is_(False),
            Complaint.sensitive.is_(None),
            Complaint.human_reviewed.is_(True),
        )
    )
    if public_only:
        q = q.filter(
            Complaint.visible.is_(True),
            Complaint.status != "Disputed",
            or_(
                Complaint.verification_result.is_(None),
                Complaint.verification_result != "false_report",
            ),
        )
    if officer_id is not None:
        q = q.filter(Complaint.officer_id == officer_id)
    if category and category in CATEGORIES:
        q = q.filter(Complaint.category == category)
    if days is not None and days > 0:
        q = q.filter(Complaint.created_at >= ref_dt - timedelta(days=days))

    buckets: dict[str, dict[str, Any]] = {}
    for c in q.all():
        zone = (c.ward or c.area or "").strip()
        if not zone:
            continue
        key = civic_memory.normalize_place(zone) or zone.lower()
        b = buckets.setdefault(key, {
            "zone": zone,
            "total": 0,
            "open": 0,
            "resolved": 0,
            "breached": 0,
            "categories": Counter(),
            "lats": [],
            "lngs": [],
            "refs": [],
            "first_seen": None,
            "last_seen": None,
        })
        b["total"] += 1
        if c.status == "Resolved":
            b["resolved"] += 1
        else:
            b["open"] += 1
        due = c.cycle_sla_due or c.sla_due
        if due is not None and (c.resolved_at or ref_dt) > due:
            b["breached"] += 1
        b["categories"][c.category or "other"] += 1
        if not public_only:
            if c.latitude is not None and c.longitude is not None:
                b["lats"].append(float(c.latitude))
                b["lngs"].append(float(c.longitude))
            if len(b["refs"]) < 10:
                b["refs"].append(ref(c))
        if c.created_at is not None:
            if b["first_seen"] is None or c.created_at < b["first_seen"]:
                b["first_seen"] = c.created_at
            if b["last_seen"] is None or c.created_at > b["last_seen"]:
                b["last_seen"] = c.created_at

    zones = []
    any_coarse = False
    for b in buckets.values():
        entry: dict[str, Any] = {
            "zone": b["zone"],
            "total": b["total"],
            "open": b["open"],
            "resolved": b["resolved"],
            "breached": b["breached"],
            "categories": dict(b["categories"].most_common()),
            "first_seen": b["first_seen"],
            "last_seen": b["last_seen"],
        }
        # Only expose coarse rounded cluster centroid (≈110m cell) to authorized staff
        # when >=2 complaints exist in the zone so single-citizen home GPS is never exposed.
        if not public_only and len(b["lats"]) >= 2:
            entry["center_lat"] = round(sum(b["lats"]) / len(b["lats"]), 3)
            entry["center_lng"] = round(sum(b["lngs"]) / len(b["lngs"]), 3)
            entry["refs"] = b["refs"]
            any_coarse = True
        zones.append(entry)
    zones.sort(key=lambda z: (-z["total"], -z["open"], z["zone"].lower()))
    max_total = max((z["total"] for z in zones), default=1)
    for z in zones:
        ratio = z["total"] / max_total
        z["intensity"] = "high" if ratio >= 0.7 else "medium" if ratio >= 0.35 else "low"
    return {
        "granularity": "coarse_cluster_centroid" if any_coarse else "aggregated_zone_only",
        "coordinates_exposed": False,
        "coarse_centroids_available": any_coarse,
        "period_days": days if days is not None and days > 0 else 0,
        "category": category if category and category in CATEGORIES else None,
        "zones": zones[:40],
    }
