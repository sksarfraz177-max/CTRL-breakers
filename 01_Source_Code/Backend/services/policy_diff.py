"""Phase 2B: Deterministic Policy Change Visualizer & SQL-backed Impact Analysis.

- Pure `diff_policies()` compares two PolicyVersion / policy dicts deterministically.
- `analyze_impact()` executes targeted SQL aggregate queries (COUNT / COUNT DISTINCT)
  strictly scoped to changed categories, excluding unreviewed sensitive complaints,
  and returning zero PII, raw text, addresses, phone numbers, or GPS coordinates.
"""
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from catalog import normalize_for_classification
from models import Complaint, PolicyVersion
from services.policy_conflicts import extract_policy_document

_IMPACT_NOTE = (
    "Existing complaints retain their original handling, department, and SLA deadline. "
    "Proposed policy changes apply only to future complaints unless a later approved "
    "feature explicitly specifies otherwise."
)


def _change(
    path: str,
    area: str,
    change_type: str,
    previous: Any,
    new: Any,
    explanation: str,
    *,
    explanation_key: str | None = None,
    explanation_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "path": path,
        "area": area,
        "change_type": change_type,
        "previous": previous,
        "new": new,
        "explanation": explanation,
    }
    if explanation_key is not None:
        out["explanation_key"] = explanation_key
        out["explanation_params"] = explanation_params or {}
    return out


def _norm_kw_map(raw: Any) -> dict[str, str]:
    """Map normalized keyword -> representative display string deterministically."""
    if not isinstance(raw, list):
        return {}
    out: dict[str, str] = {}
    for item in raw:
        if not isinstance(item, str):
            continue
        norm = normalize_for_classification(item)
        if norm and norm not in out:
            out[norm] = item.strip()
    return out


def _tier_map(raw: Any) -> dict[str, dict[str, Any]]:
    """Index escalation tiers by `after_pct` (fallback to position for malformed entries)."""
    if not isinstance(raw, list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for idx, tier in enumerate(raw):
        if not isinstance(tier, dict):
            key = f"invalid_{idx}"
            out[key] = {"raw": repr(tier)}
            continue
        pct = tier.get("after_pct")
        key = str(pct) if isinstance(pct, int) and not isinstance(pct, bool) else f"invalid_{idx}"
        if key in out:
            key = f"{key}_{idx}"
        out[key] = {
            "after_pct": pct,
            "target_role": tier.get("target_role"),
            "action": tier.get("action"),
        }
    return out


def _diff_keyword_list(
    changes: list[dict[str, Any]],
    base_path: str,
    area: str,
    label: str,
    prev_raw: Any,
    new_raw: Any,
) -> bool:
    prev_map = _norm_kw_map(prev_raw)
    new_map = _norm_kw_map(new_raw)
    changed = False
    for norm in sorted(set(new_map) - set(prev_map)):
        val = new_map[norm]
        changes.append(_change(
            f"{base_path}.{norm}",
            area,
            "added",
            None,
            val,
            f"Added {label} keyword '{val}'.",
            explanation_key="policy.diff.explain.keyword_added",
            explanation_params={"label": label, "value": val},
        ))
        changed = True
    for norm in sorted(set(prev_map) - set(new_map)):
        val = prev_map[norm]
        changes.append(_change(
            f"{base_path}.{norm}",
            area,
            "removed",
            val,
            None,
            f"Removed {label} keyword '{val}'.",
            explanation_key="policy.diff.explain.keyword_removed",
            explanation_params={"label": label, "value": val},
        ))
        changed = True
    return changed


def diff_policies(
    previous_policy: PolicyVersion | dict[str, Any] | Any,
    next_policy: PolicyVersion | dict[str, Any] | Any,
) -> dict[str, Any]:
    """Compare two policy documents and return deterministically ordered structured changes."""
    prev_doc = extract_policy_document(previous_policy)
    next_doc = extract_policy_document(next_policy)

    if not isinstance(prev_doc, dict) or not isinstance(next_doc, dict):
        return {
            "valid": False,
            "error": "invalid_policy_document",
            "changes": [],
            "summary": {
                "total": 0,
                "added": 0,
                "removed": 0,
                "modified": 0,
                "by_area": {},
                "changed_categories": [],
                "sla_changed_categories": [],
                "department_changed_categories": [],
            },
        }

    prev_cats = prev_doc.get("categories") if isinstance(prev_doc.get("categories"), dict) else {}
    next_cats = next_doc.get("categories") if isinstance(next_doc.get("categories"), dict) else {}

    changes: list[dict[str, Any]] = []
    changed_cats: set[str] = set()
    sla_changed_cats: set[str] = set()
    dept_changed_cats: set[str] = set()

    for cat in sorted(set(prev_cats) | set(next_cats)):
        in_prev = cat in prev_cats and isinstance(prev_cats[cat], dict)
        in_next = cat in next_cats and isinstance(next_cats[cat], dict)
        cat_path = f"categories.{cat}"

        if not in_prev and in_next:
            nc = next_cats[cat]
            changes.append(_change(
                cat_path,
                "category",
                "added",
                None,
                {"department": nc.get("department"), "sla_hours": nc.get("sla_hours"), "enabled": nc.get("enabled", True)},
                f"Added category '{cat}' (department: {nc.get('department')}, SLA: {nc.get('sla_hours')}h).",
                explanation_key="policy.diff.explain.category_added",
                explanation_params={"category": cat, "department": nc.get("department"), "sla_hours": nc.get("sla_hours")},
            ))
            changed_cats.add(cat)
            if nc.get("sla_hours") is not None:
                sla_changed_cats.add(cat)
            if nc.get("department"):
                dept_changed_cats.add(cat)
            continue

        if in_prev and not in_next:
            pc = prev_cats[cat]
            changes.append(_change(
                cat_path,
                "category",
                "removed",
                {"department": pc.get("department"), "sla_hours": pc.get("sla_hours"), "enabled": pc.get("enabled", True)},
                None,
                f"Removed category '{cat}'.",
                explanation_key="policy.diff.explain.category_removed",
                explanation_params={"category": cat},
            ))
            changed_cats.add(cat)
            continue

        if not in_prev and not in_next:
            continue

        pc = prev_cats[cat]
        nc = next_cats[cat]

        # Enabled flag.
        p_en = pc.get("enabled", True)
        n_en = nc.get("enabled", True)
        if p_en != n_en:
            changes.append(_change(
                f"{cat_path}.enabled",
                "category",
                "modified",
                p_en,
                n_en,
                f"Category '{cat}' {'enabled' if n_en else 'disabled'}.",
                explanation_key="policy.diff.explain.category_enabled" if n_en else "policy.diff.explain.category_disabled",
                explanation_params={"category": cat},
            ))
            changed_cats.add(cat)

        # Department mapping.
        p_dept = pc.get("department")
        n_dept = nc.get("department")
        if p_dept != n_dept:
            changes.append(_change(
                f"{cat_path}.department",
                "department",
                "modified",
                p_dept,
                n_dept,
                f"Category '{cat}' department changed from '{p_dept}' to '{n_dept}'.",
                explanation_key="policy.diff.explain.department_changed",
                explanation_params={"category": cat, "previous": p_dept, "new": n_dept},
            ))
            changed_cats.add(cat)
            dept_changed_cats.add(cat)

        # SLA hours.
        p_sla = pc.get("sla_hours")
        n_sla = nc.get("sla_hours")
        if p_sla != n_sla:
            if (
                isinstance(p_sla, int) and not isinstance(p_sla, bool)
                and isinstance(n_sla, int) and not isinstance(n_sla, bool)
            ):
                delta = n_sla - p_sla
                sign = "+" if delta > 0 else ""
                delta_str = f"{sign}{delta}"
                expl = f"Category '{cat}' SLA changed from {p_sla}h to {n_sla}h ({delta_str}h)."
                expl_key = "policy.diff.explain.sla_changed_delta"
                expl_params = {"category": cat, "previous": p_sla, "new": n_sla, "delta": delta_str}
            else:
                expl = f"Category '{cat}' SLA changed from {p_sla!r} to {n_sla!r}."
                expl_key = "policy.diff.explain.sla_changed_raw"
                expl_params = {"category": cat, "previous": repr(p_sla), "new": repr(n_sla)}
            changes.append(_change(
                f"{cat_path}.sla_hours",
                "sla",
                "modified",
                p_sla,
                n_sla,
                expl,
                explanation_key=expl_key,
                explanation_params=expl_params,
            ))
            changed_cats.add(cat)
            sla_changed_cats.add(cat)

        # Generic category keywords.
        if _diff_keyword_list(
            changes,
            f"{cat_path}.generic_keywords",
            "keyword",
            f"category '{cat}' generic",
            pc.get("generic_keywords"),
            nc.get("generic_keywords"),
        ):
            changed_cats.add(cat)

        # Subcategories & subcategory keywords.
        p_subs = pc.get("subcategories") if isinstance(pc.get("subcategories"), dict) else {}
        n_subs = nc.get("subcategories") if isinstance(nc.get("subcategories"), dict) else {}
        for sub in sorted(set(p_subs) | set(n_subs)):
            sub_in_p = sub in p_subs and isinstance(p_subs[sub], dict)
            sub_in_n = sub in n_subs and isinstance(n_subs[sub], dict)
            sub_path = f"{cat_path}.subcategories.{sub}"
            if not sub_in_p and sub_in_n:
                ns = n_subs[sub]
                changes.append(_change(
                    sub_path,
                    "subcategory",
                    "added",
                    None,
                    {"enabled": ns.get("enabled", True), "keyword_count": len(ns.get("keywords") or []) if isinstance(ns.get("keywords"), list) else 0},
                    f"Added subcategory '{cat}/{sub}'.",
                    explanation_key="policy.diff.explain.subcategory_added",
                    explanation_params={"category": cat, "subcategory": sub},
                ))
                changed_cats.add(cat)
                continue
            if sub_in_p and not sub_in_n:
                ps = p_subs[sub]
                changes.append(_change(
                    sub_path,
                    "subcategory",
                    "removed",
                    {"enabled": ps.get("enabled", True), "keyword_count": len(ps.get("keywords") or []) if isinstance(ps.get("keywords"), list) else 0},
                    None,
                    f"Removed subcategory '{cat}/{sub}'.",
                    explanation_key="policy.diff.explain.subcategory_removed",
                    explanation_params={"category": cat, "subcategory": sub},
                ))
                changed_cats.add(cat)
                continue
            if not sub_in_p and not sub_in_n:
                continue

            ps = p_subs[sub]
            ns = n_subs[sub]
            if ps.get("enabled", True) != ns.get("enabled", True):
                changes.append(_change(
                    f"{sub_path}.enabled",
                    "subcategory",
                    "modified",
                    ps.get("enabled", True),
                    ns.get("enabled", True),
                    f"Subcategory '{cat}/{sub}' {'enabled' if ns.get('enabled', True) else 'disabled'}.",
                    explanation_key="policy.diff.explain.subcategory_enabled" if ns.get("enabled", True) else "policy.diff.explain.subcategory_disabled",
                    explanation_params={"category": cat, "subcategory": sub},
                ))
                changed_cats.add(cat)
            if _diff_keyword_list(
                changes,
                f"{sub_path}.keywords",
                "keyword",
                f"'{cat}/{sub}'",
                ps.get("keywords"),
                ns.get("keywords"),
            ):
                changed_cats.add(cat)

        # Escalation rules.
        p_tiers = _tier_map(pc.get("escalation_tiers"))
        n_tiers = _tier_map(nc.get("escalation_tiers"))
        for key in sorted(set(p_tiers) | set(n_tiers)):
            t_path = f"{cat_path}.escalation_tiers.{key}"
            if key not in p_tiers:
                changes.append(_change(
                    t_path,
                    "escalation",
                    "added",
                    None,
                    n_tiers[key],
                    f"Added escalation tier at {key}% for category '{cat}'.",
                    explanation_key="policy.diff.explain.escalation_added",
                    explanation_params={"category": cat, "threshold": key},
                ))
                changed_cats.add(cat)
            elif key not in n_tiers:
                changes.append(_change(
                    t_path,
                    "escalation",
                    "removed",
                    p_tiers[key],
                    None,
                    f"Removed escalation tier at {key}% for category '{cat}'.",
                    explanation_key="policy.diff.explain.escalation_removed",
                    explanation_params={"category": cat, "threshold": key},
                ))
                changed_cats.add(cat)
            elif p_tiers[key] != n_tiers[key]:
                changes.append(_change(
                    t_path,
                    "escalation",
                    "modified",
                    p_tiers[key],
                    n_tiers[key],
                    f"Modified escalation tier at {key}% for category '{cat}'.",
                    explanation_key="policy.diff.explain.escalation_modified",
                    explanation_params={"category": cat, "threshold": key},
                ))
                changed_cats.add(cat)

        # V2-V4 dynamic custom intake fields diff.
        p_cf = {
            f["key"]: f for f in (pc.get("custom_fields") or [])
            if isinstance(f, dict) and isinstance(f.get("key"), str)
        }
        n_cf = {
            f["key"]: f for f in (nc.get("custom_fields") or [])
            if isinstance(f, dict) and isinstance(f.get("key"), str)
        }
        for fk in sorted(set(p_cf) | set(n_cf)):
            f_path = f"categories.{cat}.custom_fields.{fk}"
            if fk not in p_cf:
                changes.append(_change(
                    f_path, "schema", "added", None, n_cf[fk],
                    f"Added intake field '{fk}' ({n_cf[fk].get('type')}) for category '{cat}'.",
                ))
                changed_cats.add(cat)
            elif fk not in n_cf:
                changes.append(_change(
                    f_path, "schema", "removed", p_cf[fk], None,
                    f"Removed intake field '{fk}' from category '{cat}'.",
                ))
                changed_cats.add(cat)
            elif p_cf[fk] != n_cf[fk]:
                changes.append(_change(
                    f_path, "schema", "modified", p_cf[fk], n_cf[fk],
                    f"Modified intake field '{fk}' for category '{cat}'.",
                ))
                changed_cats.add(cat)

    # Sensitivity settings.
    p_prot = prev_doc.get("sensitive_protect_baseline", True)
    n_prot = next_doc.get("sensitive_protect_baseline", True)
    if p_prot != n_prot:
        changes.append(_change(
            "sensitive_protect_baseline",
            "sensitivity",
            "modified",
            p_prot,
            n_prot,
            f"Baseline sensitive-term protection changed from {p_prot!r} to {n_prot!r}.",
            explanation_key="policy.diff.explain.sensitivity_protection_changed",
            explanation_params={"previous": repr(p_prot), "new": repr(n_prot)},
        ))
    _diff_keyword_list(
        changes,
        "extra_sensitive_keywords",
        "sensitivity",
        "extra sensitive",
        prev_doc.get("extra_sensitive_keywords"),
        next_doc.get("extra_sensitive_keywords"),
    )
    _diff_keyword_list(
        changes,
        "urgent_keywords",
        "urgent",
        "urgent",
        prev_doc.get("urgent_keywords"),
        next_doc.get("urgent_keywords"),
    )

    changes.sort(key=lambda c: (c["path"], c["change_type"]))
    by_area: dict[str, int] = {}
    type_counts = {"added": 0, "removed": 0, "modified": 0}
    for c in changes:
        type_counts[c["change_type"]] += 1
        by_area[c["area"]] = by_area.get(c["area"], 0) + 1

    return {
        "valid": True,
        "changes": changes,
        "summary": {
            "total": len(changes),
            **type_counts,
            "by_area": dict(sorted(by_area.items())),
            "changed_categories": sorted(changed_cats),
            "sla_changed_categories": sorted(sla_changed_cats),
            "department_changed_categories": sorted(dept_changed_cats),
        },
    }


def _utc_naive_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def analyze_impact(
    db: Session,
    previous_policy: PolicyVersion | dict[str, Any] | Any,
    next_policy: PolicyVersion | dict[str, Any] | Any,
    *,
    recent_days: int = 30,
) -> dict[str, Any]:
    """Compute real SQL-backed complaint impact statistics for a proposed policy diff.

    - Strictly excludes unreviewed sensitive complaints (`sensitive=True AND human_reviewed!=True`).
    - Returns aggregate counts only (zero PII, raw complaint text, addresses, or GPS).
    - Queries only changed categories (avoids unnecessary full-table scans).
    """
    diff = diff_policies(previous_policy, next_policy)
    changed_cats: list[str] = diff["summary"]["changed_categories"]
    sla_cats = set(diff["summary"]["sla_changed_categories"])
    dept_cats = set(diff["summary"]["department_changed_categories"])
    days = max(1, min(int(recent_days), 3650))
    cutoff = _utc_naive_now() - timedelta(days=days)

    base_return = {
        "valid": diff["valid"],
        "estimate_type": "historical_sql_counts",
        "excluded_unreviewed_sensitive": True,
        "recent_window_days": days,
        "note": _IMPACT_NOTE,
        "by_category": [],
        "totals": {
            "affected_categories": len(changed_cats),
            "total_complaints": 0,
            "pending_complaints": 0,
            "recent_complaints": 0,
            "assigned_officers": 0,
            "potentially_affected_by_sla": 0,
            "potentially_affected_by_department": 0,
        },
    }
    if not diff["valid"] or not changed_cats:
        return base_return

    eligible = or_(
        Complaint.sensitive.is_(False),
        Complaint.sensitive.is_(None),
        Complaint.human_reviewed.is_(True),
    )

    rows = (
        db.query(
            Complaint.category,
            func.count(Complaint.id),
            func.sum(case((Complaint.status != "Resolved", 1), else_=0)),
            func.sum(case((Complaint.created_at >= cutoff, 1), else_=0)),
            func.count(func.distinct(case((Complaint.status != "Resolved", Complaint.officer_id), else_=None))),
        )
        .filter(eligible, Complaint.category.in_(changed_cats))
        .group_by(Complaint.category)
        .all()
    )
    by_cat_map = {
        cat: {
            "total": int(total or 0),
            "pending": int(pending or 0),
            "recent": int(recent or 0),
            "officers": int(officers or 0),
        }
        for cat, total, pending, recent, officers in rows
    }

    distinct_officers_total = int(
        db.query(func.count(func.distinct(Complaint.officer_id)))
        .filter(eligible, Complaint.category.in_(changed_cats), Complaint.status != "Resolved", Complaint.officer_id.is_not(None))
        .scalar()
        or 0
    )

    by_category: list[dict[str, Any]] = []
    tot_all = 0
    tot_pending = 0
    tot_recent = 0
    tot_sla = 0
    tot_dept = 0
    for cat in changed_cats:
        stats = by_cat_map.get(cat, {"total": 0, "pending": 0, "recent": 0, "officers": 0})
        sla_affected = stats["pending"] if cat in sla_cats else 0
        dept_affected = stats["pending"] if cat in dept_cats else 0
        by_category.append({
            "category": cat,
            "total_complaints": stats["total"],
            "pending_complaints": stats["pending"],
            "recent_complaints": stats["recent"],
            "assigned_officers": stats["officers"],
            "sla_changed": cat in sla_cats,
            "department_changed": cat in dept_cats,
            "potentially_affected_by_sla": sla_affected,
            "potentially_affected_by_department": dept_affected,
        })
        tot_all += stats["total"]
        tot_pending += stats["pending"]
        tot_recent += stats["recent"]
        tot_sla += sla_affected
        tot_dept += dept_affected

    base_return["by_category"] = by_category
    base_return["totals"] = {
        "affected_categories": len(changed_cats),
        "total_complaints": tot_all,
        "pending_complaints": tot_pending,
        "recent_complaints": tot_recent,
        "assigned_officers": distinct_officers_total,
        "potentially_affected_by_sla": tot_sla,
        "potentially_affected_by_department": tot_dept,
    }
    return base_return
