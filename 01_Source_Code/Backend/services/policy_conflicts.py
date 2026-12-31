"""Phase 2B: Deterministic, explainable Policy Conflict Detector.

Zero AI calls, zero raw user-string regex compilation, zero fabricated warnings.
All keyword comparisons use normalized literal strings (`catalog.normalize_for_classification`).
Critical conflicts always block publication; High conflicts block publication unless
explicitly acknowledged with admin identity, reason, and timestamp.
"""
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from catalog import CATEGORIES, SENSITIVE, URGENT, normalize_for_classification
from models import PolicyVersion, User

MIN_SLA_HOURS = 1
MAX_SLA_HOURS = 2160
MIN_ESC_PCT = 1
MAX_ESC_PCT = 200
VALID_ROLES = frozenset({"officer", "verifier", "admin", "supervisor", "senior_officer"})
VALID_CUSTOM_FIELD_TYPES = frozenset({"text", "number", "select", "boolean", "date"})
VALID_SEVERITIES = ("critical", "high", "medium", "warning")
_SEVERITY_RANK = {s: i for i, s in enumerate(VALID_SEVERITIES)}
_SENSITIVE_NORMALIZED = frozenset(
    norm for t in SENSITIVE if (norm := normalize_for_classification(t))
)


def baseline_policy_document(sla_overrides: dict[str, int] | None = None) -> dict[str, Any]:
    """Construct canonical baseline policy document from immutable catalog.py."""
    categories: dict[str, Any] = {}
    for cat_key, info in CATEGORIES.items():
        sla = int(info["sla"])
        if isinstance(sla_overrides, dict) and cat_key in sla_overrides:
            ov = sla_overrides[cat_key]
            if isinstance(ov, int) and not isinstance(ov, bool) and MIN_SLA_HOURS <= ov <= MAX_SLA_HOURS:
                sla = ov
        categories[cat_key] = {
            "department": info["dept"],
            "sla_hours": sla,
            "enabled": True,
            "generic_keywords": list(info["words"]),
            "subcategories": {
                sub_key: {"keywords": list(kws), "enabled": True}
                for sub_key, kws in info["subs"].items()
            },
            "escalation_tiers": [],
        }
    return {
        "categories": categories,
        "urgent_keywords": list(URGENT),
        "sensitive_protect_baseline": True,
        "extra_sensitive_keywords": [],
    }


def extract_policy_document(policy_or_doc: PolicyVersion | dict | Any) -> Any:
    """Accept either a Phase 2A PolicyVersion model or a raw policy document dict."""
    if isinstance(policy_or_doc, PolicyVersion):
        return policy_or_doc.policy_document
    return policy_or_doc


def _is_valid_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _conflict(
    code: str,
    severity: str,
    path: str,
    details: dict[str, Any],
    *,
    blocking: bool,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "path": path,
        "details": details,
        "reason_key": f"policy.conflict.reason.{code}",
        "suggestion_key": f"policy.conflict.suggest.{code}",
        "blocking": blocking,
    }


def _normalize_ack(raw: Any) -> dict[str, str] | None:
    """Validate an acknowledgement record requiring admin identity, reason, and timestamp."""
    if not isinstance(raw, dict):
        return None
    code = raw.get("code")
    path = raw.get("path")
    admin_id = raw.get("admin_id")
    reason = raw.get("reason")
    ack_at = raw.get("acknowledged_at")
    if not (isinstance(code, str) and code.strip() and isinstance(path, str) and path.strip()):
        return None
    if not (isinstance(admin_id, str) and admin_id.strip()):
        return None
    if not (isinstance(reason, str) and len(reason.strip()) >= 5):
        return None
    if isinstance(ack_at, datetime):
        ts_str = ack_at.isoformat()
    elif isinstance(ack_at, str) and ack_at.strip():
        try:
            datetime.fromisoformat(ack_at.replace("Z", "+00:00"))
        except ValueError:
            return None
        ts_str = ack_at.strip()
    else:
        return None
    return {
        "code": code.strip(),
        "path": path.strip(),
        "admin_id": admin_id.strip(),
        "reason": reason.strip(),
        "acknowledged_at": ts_str,
    }


def _build_ack_index(acknowledgements: list[dict[str, Any]] | None) -> dict[tuple[str, str], dict[str, str]]:
    out: dict[tuple[str, str], dict[str, str]] = {}
    if not isinstance(acknowledgements, list):
        return out
    for raw in acknowledgements:
        ack = _normalize_ack(raw)
        if ack is not None:
            out[(ack["code"], ack["path"])] = {
                "admin_id": ack["admin_id"],
                "reason": ack["reason"],
                "acknowledged_at": ack["acknowledged_at"],
            }
    return out


def _validate_escalation_tiers(
    cat_key: str,
    tiers: Any,
    conflicts: list[dict[str, Any]],
) -> None:
    if tiers is None:
        return
    if not isinstance(tiers, list):
        conflicts.append(_conflict(
            "conflicting_escalation_rules",
            "critical",
            f"categories.{cat_key}.escalation_tiers",
            {"category": cat_key, "reason": "must_be_list"},
            blocking=True,
        ))
        return

    seen_pcts: set[int] = set()
    prev_pct: int | None = None
    for idx, tier in enumerate(tiers):
        t_path = f"categories.{cat_key}.escalation_tiers[{idx}]"
        if not isinstance(tier, dict):
            conflicts.append(_conflict(
                "conflicting_escalation_rules",
                "critical",
                t_path,
                {"category": cat_key, "index": idx, "reason": "tier_must_be_object"},
                blocking=True,
            ))
            continue
        pct = tier.get("after_pct")
        role = tier.get("target_role")
        action = tier.get("action")
        if not _is_valid_int(pct) or not (MIN_ESC_PCT <= pct <= MAX_ESC_PCT):
            conflicts.append(_conflict(
                "conflicting_escalation_rules",
                "critical",
                f"{t_path}.after_pct",
                {"category": cat_key, "index": idx, "value": repr(pct), "min": MIN_ESC_PCT, "max": MAX_ESC_PCT},
                blocking=True,
            ))
        else:
            if pct in seen_pcts:
                conflicts.append(_conflict(
                    "conflicting_escalation_rules",
                    "critical",
                    f"{t_path}.after_pct",
                    {"category": cat_key, "index": idx, "after_pct": pct, "reason": "duplicate_threshold"},
                    blocking=True,
                ))
            elif prev_pct is not None and pct < prev_pct:
                conflicts.append(_conflict(
                    "conflicting_escalation_rules",
                    "critical",
                    f"{t_path}.after_pct",
                    {"category": cat_key, "index": idx, "after_pct": pct, "previous_pct": prev_pct, "reason": "not_monotonic"},
                    blocking=True,
                ))
            seen_pcts.add(pct)
            prev_pct = pct

        if not isinstance(role, str) or role.strip() not in VALID_ROLES:
            conflicts.append(_conflict(
                "conflicting_escalation_rules",
                "critical",
                f"{t_path}.target_role",
                {"category": cat_key, "index": idx, "value": repr(role), "allowed": sorted(VALID_ROLES)},
                blocking=True,
            ))
        if not isinstance(action, str) or not action.strip():
            conflicts.append(_conflict(
                "conflicting_escalation_rules",
                "critical",
                f"{t_path}.action",
                {"category": cat_key, "index": idx, "reason": "empty_action"},
                blocking=True,
            ))


def _apply_acknowledgements(
    conflicts: list[dict[str, Any]],
    ack_index: dict[tuple[str, str], dict[str, str]],
) -> None:
    """Only `high` conflicts may be unblocked by a validated acknowledgement; `critical` never can."""
    for c in conflicts:
        if c["severity"] != "high":
            continue
        ack = ack_index.get((c["code"], c["path"]))
        if ack is not None:
            c["blocking"] = False
            c["acknowledged"] = True
            c["acknowledgement"] = ack


def summarize_conflicts(conflicts: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {sev: 0 for sev in VALID_SEVERITIES}
    blocking_count = 0
    for c in conflicts:
        sev = c.get("severity")
        if sev in counts:
            counts[sev] += 1
        if c.get("blocking"):
            blocking_count += 1
    return {
        "total": len(conflicts),
        "blocking_count": blocking_count,
        "by_severity": counts,
        "can_publish": blocking_count == 0,
    }


def detect_conflicts(
    policy_or_doc: PolicyVersion | dict[str, Any] | Any,
    *,
    db: Session | None = None,
    sla_overrides: dict[str, int] | None = None,
    acknowledgements: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate a policy document deterministically and return explainable conflicts + summary."""
    doc = extract_policy_document(policy_or_doc)
    conflicts: list[dict[str, Any]] = []

    if not isinstance(doc, dict):
        conflicts.append(_conflict(
            "invalid_policy_structure",
            "critical",
            "$",
            {"reason": "policy_document_must_be_object"},
            blocking=True,
        ))
        return {"conflicts": conflicts, "summary": summarize_conflicts(conflicts)}

    categories = doc.get("categories")
    if not isinstance(categories, dict) or not categories:
        conflicts.append(_conflict(
            "invalid_policy_structure",
            "critical",
            "categories",
            {"reason": "categories_must_be_non_empty_object"},
            blocking=True,
        ))
        return {"conflicts": conflicts, "summary": summarize_conflicts(conflicts)}

    # Protected sensitive baseline terms cannot be disabled/removed.
    protect_flag = doc.get("sensitive_protect_baseline", True)
    if protect_flag is not True:
        conflicts.append(_conflict(
            "sensitive_baseline_removal_blocked",
            "critical",
            "sensitive_protect_baseline",
            {"value": repr(protect_flag)},
            blocking=True,
        ))

    extra_sensitive_raw = doc.get("extra_sensitive_keywords", [])
    protected_sensitive: set[str] = set(_SENSITIVE_NORMALIZED)
    if not isinstance(extra_sensitive_raw, list):
        conflicts.append(_conflict(
            "invalid_policy_structure",
            "critical",
            "extra_sensitive_keywords",
            {"reason": "must_be_list"},
            blocking=True,
        ))
    else:
        for item in extra_sensitive_raw:
            if isinstance(item, str):
                norm = normalize_for_classification(item)
                if norm:
                    protected_sensitive.add(norm)

    # Track normalized category keys (for multi-department conflicts) and keyword maps.
    norm_cat_depts: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    kw_to_categories: dict[str, set[str]] = defaultdict(set)
    kw_to_paths: dict[str, list[str]] = defaultdict(list)
    enabled_departments: set[str] = set()
    active_categories: set[str] = set()

    for raw_cat_key in sorted(categories.keys(), key=lambda x: str(x)):
        cat_info = categories[raw_cat_key]
        cat_path = f"categories.{raw_cat_key}"
        if not isinstance(raw_cat_key, str) or not raw_cat_key.strip() or not isinstance(cat_info, dict):
            conflicts.append(_conflict(
                "invalid_policy_structure",
                "critical",
                cat_path,
                {"category": str(raw_cat_key), "reason": "category_entry_invalid"},
                blocking=True,
            ))
            continue

        enabled = cat_info.get("enabled", True)
        if not isinstance(enabled, bool):
            conflicts.append(_conflict(
                "invalid_policy_structure",
                "critical",
                f"{cat_path}.enabled",
                {"category": raw_cat_key, "value": repr(enabled)},
                blocking=True,
            ))
            enabled = True
        if not enabled:
            continue

        active_categories.add(raw_cat_key)

        # SLA validation.
        sla = cat_info.get("sla_hours")
        if not _is_valid_int(sla) or not (MIN_SLA_HOURS <= sla <= MAX_SLA_HOURS):
            conflicts.append(_conflict(
                "invalid_sla_value",
                "critical",
                f"{cat_path}.sla_hours",
                {"category": raw_cat_key, "value": repr(sla), "min": MIN_SLA_HOURS, "max": MAX_SLA_HOURS},
                blocking=True,
            ))
        elif isinstance(sla_overrides, dict) and raw_cat_key in sla_overrides:
            ov = sla_overrides[raw_cat_key]
            if _is_valid_int(ov) and ov != sla:
                conflicts.append(_conflict(
                    "conflicting_sla_override",
                    "warning",
                    f"{cat_path}.sla_hours",
                    {"category": raw_cat_key, "policy_sla_hours": sla, "legacy_override_hours": ov},
                    blocking=False,
                ))

        # Department mapping & multi-department conflict detection.
        dept = cat_info.get("department")
        dept_list = cat_info.get("departments")
        clean_dept = dept.strip() if isinstance(dept, str) else ""
        distinct_depts: set[str] = set()
        if clean_dept:
            distinct_depts.add(clean_dept)
        if isinstance(dept_list, list):
            for d in dept_list:
                if isinstance(d, str) and d.strip():
                    distinct_depts.add(d.strip())
        elif dept_list is not None:
            conflicts.append(_conflict(
                "invalid_policy_structure",
                "critical",
                f"{cat_path}.departments",
                {"category": raw_cat_key, "reason": "must_be_list"},
                blocking=True,
            ))

        if not distinct_depts:
            conflicts.append(_conflict(
                "missing_department_mapping",
                "critical",
                f"{cat_path}.department",
                {"category": raw_cat_key},
                blocking=True,
            ))
        else:
            enabled_departments.update(distinct_depts)
            if len(distinct_depts) > 1:
                conflicts.append(_conflict(
                    "multi_department_same_category",
                    "critical",
                    f"{cat_path}.department",
                    {"category": raw_cat_key, "departments": sorted(distinct_depts)},
                    blocking=True,
                ))
            norm_cat_key = normalize_for_classification(raw_cat_key)
            for d in distinct_depts:
                norm_cat_depts[norm_cat_key][d].add(raw_cat_key)

        # Escalation tier validation.
        _validate_escalation_tiers(raw_cat_key, cat_info.get("escalation_tiers"), conflicts)

        # Optional V2-V4 dynamic custom intake fields validation.
        custom_fields_raw = cat_info.get("custom_fields")
        if custom_fields_raw is not None:
            if not isinstance(custom_fields_raw, list):
                conflicts.append(_conflict(
                    "invalid_policy_structure",
                    "critical",
                    f"{cat_path}.custom_fields",
                    {"category": raw_cat_key, "reason": "must_be_list"},
                    blocking=True,
                ))
            else:
                seen_cf_keys: set[str] = set()
                cf_keys_all = {
                    f.get("key") for f in custom_fields_raw
                    if isinstance(f, dict) and isinstance(f.get("key"), str) and f.get("key").strip()
                }
                for idx, cf in enumerate(custom_fields_raw):
                    cf_path = f"{cat_path}.custom_fields[{idx}]"
                    if not isinstance(cf, dict):
                        conflicts.append(_conflict(
                            "invalid_policy_structure",
                            "critical",
                            cf_path,
                            {"category": raw_cat_key, "reason": "custom_field_must_be_object"},
                            blocking=True,
                        ))
                        continue
                    fkey = cf.get("key")
                    ftype = cf.get("type")
                    label = cf.get("label")
                    if not isinstance(fkey, str) or not fkey.strip() or not fkey.replace("_", "").isalnum():
                        conflicts.append(_conflict(
                            "invalid_custom_field",
                            "critical",
                            f"{cf_path}.key",
                            {"category": raw_cat_key, "value": repr(fkey), "reason": "invalid_key"},
                            blocking=True,
                        ))
                        continue
                    if fkey in seen_cf_keys:
                        conflicts.append(_conflict(
                            "duplicate_custom_field_key",
                            "critical",
                            f"{cf_path}.key",
                            {"category": raw_cat_key, "key": fkey},
                            blocking=True,
                        ))
                        continue
                    seen_cf_keys.add(fkey)
                    if not isinstance(ftype, str) or ftype not in VALID_CUSTOM_FIELD_TYPES:
                        conflicts.append(_conflict(
                            "invalid_custom_field",
                            "critical",
                            f"{cf_path}.type",
                            {"category": raw_cat_key, "key": fkey, "value": repr(ftype)},
                            blocking=True,
                        ))
                    if not isinstance(label, str) or not label.strip():
                        conflicts.append(_conflict(
                            "invalid_custom_field",
                            "critical",
                            f"{cf_path}.label",
                            {"category": raw_cat_key, "key": fkey, "reason": "label_required"},
                            blocking=True,
                        ))
                    if ftype == "select":
                        opts = cf.get("options")
                        if not isinstance(opts, list) or not opts or not all(isinstance(o, str) and o.strip() for o in opts):
                            conflicts.append(_conflict(
                                "invalid_custom_field",
                                "critical",
                                f"{cf_path}.options",
                                {"category": raw_cat_key, "key": fkey, "reason": "select_options_required"},
                                blocking=True,
                            ))
                    if ftype == "number":
                        fmin, fmax = cf.get("min"), cf.get("max")
                        if fmin is not None and (isinstance(fmin, bool) or not isinstance(fmin, (int, float))):
                            conflicts.append(_conflict(
                                "invalid_custom_field", "critical", f"{cf_path}.min",
                                {"category": raw_cat_key, "key": fkey}, blocking=True,
                            ))
                        if fmax is not None and (isinstance(fmax, bool) or not isinstance(fmax, (int, float))):
                            conflicts.append(_conflict(
                                "invalid_custom_field", "critical", f"{cf_path}.max",
                                {"category": raw_cat_key, "key": fkey}, blocking=True,
                            ))
                        if (
                            isinstance(fmin, (int, float)) and not isinstance(fmin, bool)
                            and isinstance(fmax, (int, float)) and not isinstance(fmax, bool)
                            and fmin > fmax
                        ):
                            conflicts.append(_conflict(
                                "invalid_custom_field", "critical", f"{cf_path}.min",
                                {"category": raw_cat_key, "key": fkey, "reason": "min_gt_max"}, blocking=True,
                            ))
                    sw = cf.get("show_when")
                    if sw is not None:
                        if not isinstance(sw, dict) or sw.get("field") not in cf_keys_all or sw.get("field") == fkey:
                            conflicts.append(_conflict(
                                "invalid_custom_field", "critical", f"{cf_path}.show_when",
                                {"category": raw_cat_key, "key": fkey, "reason": "invalid_condition_target"}, blocking=True,
                            ))

        # Generic keywords (safe literal normalization — never compiled as regex).
        generic_kws = cat_info.get("generic_keywords", [])
        if generic_kws is not None and not isinstance(generic_kws, list):
            conflicts.append(_conflict(
                "invalid_policy_structure",
                "critical",
                f"{cat_path}.generic_keywords",
                {"category": raw_cat_key, "reason": "must_be_list"},
                blocking=True,
            ))
            generic_kws = []
        for kw in (generic_kws or []):
            if not isinstance(kw, str):
                continue
            norm_kw = normalize_for_classification(kw)
            if not norm_kw:
                continue
            kw_to_categories[norm_kw].add(raw_cat_key)
            kw_to_paths[norm_kw].append(f"{cat_path}.generic_keywords")
            if norm_kw in protected_sensitive:
                conflicts.append(_conflict(
                    "contradictory_keyword_with_sensitive",
                    "high",
                    f"{cat_path}.generic_keywords",
                    {"category": raw_cat_key, "keyword": norm_kw},
                    blocking=True,
                ))

        # Subcategory validation & within-category duplicate keyword detection.
        subs = cat_info.get("subcategories")
        if not isinstance(subs, dict):
            conflicts.append(_conflict(
                "missing_category_or_subcategory",
                "critical",
                f"{cat_path}.subcategories",
                {"category": raw_cat_key, "reason": "subcategories_missing"},
                blocking=True,
            ))
            continue

        enabled_subs = 0
        cat_sub_kws: dict[str, set[str]] = defaultdict(set)
        for raw_sub_key in sorted(subs.keys(), key=lambda x: str(x)):
            sub_info = subs[raw_sub_key]
            sub_path = f"{cat_path}.subcategories.{raw_sub_key}"
            if not isinstance(raw_sub_key, str) or not raw_sub_key.strip() or not isinstance(sub_info, dict):
                conflicts.append(_conflict(
                    "invalid_policy_structure",
                    "critical",
                    sub_path,
                    {"category": raw_cat_key, "subcategory": str(raw_sub_key), "reason": "subcategory_entry_invalid"},
                    blocking=True,
                ))
                continue
            sub_enabled = sub_info.get("enabled", True)
            if not isinstance(sub_enabled, bool):
                conflicts.append(_conflict(
                    "invalid_policy_structure",
                    "critical",
                    f"{sub_path}.enabled",
                    {"category": raw_cat_key, "subcategory": raw_sub_key, "value": repr(sub_enabled)},
                    blocking=True,
                ))
                sub_enabled = True
            if not sub_enabled:
                continue
            enabled_subs += 1

            sub_kws = sub_info.get("keywords", [])
            if sub_kws is not None and not isinstance(sub_kws, list):
                conflicts.append(_conflict(
                    "invalid_policy_structure",
                    "critical",
                    f"{sub_path}.keywords",
                    {"category": raw_cat_key, "subcategory": raw_sub_key, "reason": "must_be_list"},
                    blocking=True,
                ))
                continue
            seen_in_sub: set[str] = set()
            for kw in (sub_kws or []):
                if not isinstance(kw, str):
                    continue
                norm_kw = normalize_for_classification(kw)
                if not norm_kw or norm_kw in seen_in_sub:
                    continue
                seen_in_sub.add(norm_kw)
                cat_sub_kws[norm_kw].add(raw_sub_key)
                kw_to_categories[norm_kw].add(raw_cat_key)
                kw_to_paths[norm_kw].append(f"{sub_path}.keywords")
                if norm_kw in protected_sensitive:
                    conflicts.append(_conflict(
                        "contradictory_keyword_with_sensitive",
                        "high",
                        f"{sub_path}.keywords",
                        {"category": raw_cat_key, "subcategory": raw_sub_key, "keyword": norm_kw},
                        blocking=True,
                    ))

        if enabled_subs == 0:
            conflicts.append(_conflict(
                "missing_category_or_subcategory",
                "critical",
                f"{cat_path}.subcategories",
                {"category": raw_cat_key, "reason": "no_enabled_subcategories"},
                blocking=True,
            ))

        for norm_kw in sorted(cat_sub_kws):
            sub_set = cat_sub_kws[norm_kw]
            if len(sub_set) >= 2:
                conflicts.append(_conflict(
                    "duplicate_keyword_cross_subcategory",
                    "medium",
                    f"{cat_path}.subcategories",
                    {"category": raw_cat_key, "keyword": norm_kw, "subcategories": sorted(sub_set)},
                    blocking=False,
                ))

    # Ensure fallback category `other` / `general` remains enabled.
    other_info = categories.get("other")
    other_sub = other_info.get("subcategories", {}).get("general") if isinstance(other_info, dict) and isinstance(other_info.get("subcategories"), dict) else None
    if (
        "other" not in active_categories
        or not isinstance(other_sub, dict)
        or other_sub.get("enabled", True) is False
    ):
        conflicts.append(_conflict(
            "missing_category_or_subcategory",
            "critical",
            "categories.other.subcategories.general",
            {"reason": "fallback_other_general_required"},
            blocking=True,
        ))

    # Normalized category keys mapped to conflicting departments.
    for norm_cat in sorted(norm_cat_depts):
        dept_map = norm_cat_depts[norm_cat]
        if len(dept_map) >= 2:
            raw_keys = sorted({rk for rks in dept_map.values() for rk in rks})
            conflicts.append(_conflict(
                "multi_department_same_category",
                "critical",
                f"categories.{raw_keys[0]}",
                {"normalized_category": norm_cat, "categories": raw_keys, "departments": sorted(dept_map.keys())},
                blocking=True,
            ))

    # Cross-category duplicate keywords.
    for norm_kw in sorted(kw_to_categories):
        cats = kw_to_categories[norm_kw]
        if len(cats) >= 2:
            conflicts.append(_conflict(
                "duplicate_keyword_cross_category",
                "high",
                f"keywords.{norm_kw}",
                {"keyword": norm_kw, "categories": sorted(cats), "paths": sorted(set(kw_to_paths[norm_kw]))},
                blocking=True,
            ))

    # DB-backed check: active officers assigned to departments missing from enabled categories.
    if db is not None:
        dept_rows = (
            db.query(User.department, func.count(User.id))
            .filter(User.role == "officer", User.active.is_(True), User.department.is_not(None))
            .group_by(User.department)
            .all()
        )
        enabled_norm = {normalize_for_classification(d) for d in enabled_departments}
        for raw_dept, count in sorted(dept_rows, key=lambda pair: str(pair[0] or "")):
            clean = (raw_dept or "").strip()
            if not clean:
                continue
            if normalize_for_classification(clean) not in enabled_norm:
                conflicts.append(_conflict(
                    "orphan_officer_department",
                    "warning",
                    f"departments.{clean}",
                    {"department": clean, "active_officers": int(count)},
                    blocking=False,
                ))

    _apply_acknowledgements(conflicts, _build_ack_index(acknowledgements))
    conflicts.sort(key=lambda c: (_SEVERITY_RANK.get(c["severity"], 99), c["code"], c["path"]))
    return {"conflicts": conflicts, "summary": summarize_conflicts(conflicts)}
