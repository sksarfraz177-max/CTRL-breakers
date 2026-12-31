"""Task 3: Offline-first Civic Memory & Recurrence Intelligence engine.

Lightweight, zero extra dependencies (8 GB RAM safe).
- Clearly distinguishes: active duplicates, new recurrences after resolution, and reopened originals.
- Never merges or links complaints based only on area or ward (requires street, landmark, or close GPS).
- Never fabricates missing verifier quality, citizen feedback, or resolution timestamps.
- Strictly excludes unreviewed sensitive complaints from all patterns and links.
- Enforces officer_id == user.id isolation for resolving officers (matching assistant.scope / visible_to).
- Preserves stable CivicPattern.id values via key-based upsert (never full-table DELETE+reinsert).
- Marks every risk score and confidence estimate explicitly as historical_heuristic.
"""
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from catalog import CATEGORIES, normalize_for_classification
from models import CivicPattern, Complaint, ComplaintLink, Feedback, StatusHistory, now
from services.agents import similarity

ACTIVE_DUPLICATE_WINDOW_DAYS = 14
GPS_PROXIMITY_METRES = 150.0
_BATCH_SIZE = 500
_IN_CHUNK_SIZE = 400
_MAX_EVIDENCE_REFS = 10

_ABBR_MAP = (
    (re.compile(r"\brd\b", re.IGNORECASE), "road"),
    (re.compile(r"\bst\b", re.IGNORECASE), "street"),
    (re.compile(r"\bln\b", re.IGNORECASE), "lane"),
    (re.compile(r"\bmarg\b", re.IGNORECASE), "road"),
    (re.compile(r"\bprabhag\b", re.IGNORECASE), "ward"),
    (re.compile(r"\bopp\b", re.IGNORECASE), "opposite"),
    (re.compile(r"\bward\s+(?:no|num|number|kr|cr)\s+(?=\d)", re.IGNORECASE), "ward "),
)

_RECOMMENDATIONS: dict[tuple[str, str], str] = {
    ("water", "leakage"): "rec_water_leakage",
    ("water", "no_supply"): "rec_water_no_supply",
    ("water", "contaminated"): "rec_water_contaminated",
    ("roads", "pothole"): "rec_roads_pothole",
    ("roads", "damaged"): "rec_roads_damaged",
    ("sanitation", "garbage"): "rec_sanitation_garbage",
    ("sanitation", "drainage"): "rec_sanitation_drainage",
    ("electricity", "streetlight"): "rec_electricity_streetlight",
    ("electricity", "outage"): "rec_electricity_outage",
    ("electricity", "hazard"): "rec_electricity_hazard",
    ("health", "mosquito"): "rec_health_mosquito",
    ("health", "facility"): "rec_health_facility",
}


def _chunked(seq: list, size: int = _IN_CHUNK_SIZE):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _utc_naive(dt: datetime | None) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    return dt.replace(tzinfo=timezone.utc).replace(tzinfo=None) if dt.tzinfo is not None else dt


def _ref(cid: int) -> str:
    return f"GRV-{1000 + cid}"


def _valid_gps(lat: float | None, lon: float | None) -> bool:
    if lat is None or lon is None:
        return False
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return math.isfinite(la) and math.isfinite(lo) and -90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0


def _eligible_filter():
    """Exclude unreviewed sensitive complaints (sensitive=True and human_reviewed is not True)."""
    return or_(
        Complaint.sensitive.is_(False),
        Complaint.sensitive.is_(None),
        Complaint.human_reviewed.is_(True),
    )


def _is_post_res_recurrence(c: Complaint) -> bool:
    """True only for a new complaint returning after prior resolution (never reopened originals)."""
    return bool(c.recurrence_of is not None or c.relation_type == "recurrence")


def normalize_place(value: str | None) -> str:
    """Normalize location text, road/ward abbreviations, and 'Ward No. N' without inventing data."""
    if not isinstance(value, str) or not value.strip():
        return ""
    norm = normalize_for_classification(value)
    for pat, repl in _ABBR_MAP:
        norm = pat.sub(repl, norm)
    return " ".join(norm.split())


def haversine_metres(lat1: float | None, lon1: float | None, lat2: float | None, lon2: float | None) -> float | None:
    if not (_valid_gps(lat1, lon1) and _valid_gps(lat2, lon2)):
        return None
    r = 6_371_000.0
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp = math.radians(float(lat2) - float(lat1))
    dl = math.radians(float(lon2) - float(lon1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def build_location_key(
    area: str | None = None,
    ward: str | None = None,
    street: str | None = None,
    landmark: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> str:
    """Build a canonical Civic Memory key requiring specific location evidence.

    Never creates a pattern key from area or ward alone (returns 'unknown').
    Accepts street, landmark, or valid GPS coordinates.
    """
    w = normalize_place(ward)
    s = normalize_place(street)
    lm = normalize_place(landmark)
    a = normalize_place(area)
    has_gps = _valid_gps(latitude, longitude)
    has_text_specific = bool(s or lm)
    if has_text_specific:
        parts = []
        if w:
            parts.append(f"ward:{w}")
        elif s and not lm and not has_gps and a:
            # Disambiguate generic street names (e.g. "Station Road") across different areas.
            parts.append(f"area:{a}")
        if s:
            parts.append(f"street:{s}")
        if lm:
            parts.append(f"landmark:{lm}")
        return "|".join(parts)[:200]
    if has_gps:
        return f"gps:{round(float(latitude), 3):.3f},{round(float(longitude), 3):.3f}"
    return "unknown"


def _assign_pattern_key(
    c: Complaint,
    cat: str,
    sub: str,
    gps_anchors: dict[tuple[str, str], list[tuple[float, float, str]]],
) -> str:
    """Assign a stable location_key, clustering GPS-proximate complaints (<=150m) within the same (cat, sub)."""
    has_gps = _valid_gps(c.latitude, c.longitude)
    if has_gps:
        anchors = gps_anchors.setdefault((cat, sub), [])
        for alat, alon, akey in anchors:
            dist = haversine_metres(c.latitude, c.longitude, alat, alon)
            if dist is not None and dist <= GPS_PROXIMITY_METRES:
                return akey
    loc_key = build_location_key(c.area, c.ward, c.street, c.landmark, c.latitude, c.longitude)
    if loc_key != "unknown" and has_gps:
        gps_anchors.setdefault((cat, sub), []).append((float(c.latitude), float(c.longitude), loc_key))
    return loc_key


def _extract_trace_signals(ai_trace) -> tuple[str | None, list[str]]:
    if not isinstance(ai_trace, list):
        return None, []
    for step in ai_trace:
        if isinstance(step, dict) and step.get("agent") == "understanding":
            out = step.get("out") or {}
            asset = out.get("affected_asset") if isinstance(out.get("affected_asset"), str) else None
            syms = [str(x) for x in (out.get("symptoms") or []) if isinstance(x, str)]
            return asset, syms
    return None, []


def _location_match_details(loc_a: dict, loc_b: dict) -> tuple[float, list[str]]:
    """Compute location similarity score and explainable match reasons."""
    score = 0.0
    reasons: list[str] = []

    sa, sb = normalize_place(loc_a.get("street")), normalize_place(loc_b.get("street"))
    la, lb = normalize_place(loc_a.get("landmark")), normalize_place(loc_b.get("landmark"))
    wa, wb = normalize_place(loc_a.get("ward")), normalize_place(loc_b.get("ward"))
    aa, ab = normalize_place(loc_a.get("area")), normalize_place(loc_b.get("area"))

    if sa and sb and sa == sb:
        score += 0.35
        reasons.append("same_street")
    if la and lb and la == lb:
        score += 0.35
        reasons.append("same_landmark")
    dist = haversine_metres(loc_a.get("latitude"), loc_a.get("longitude"), loc_b.get("latitude"), loc_b.get("longitude"))
    if dist is not None and dist <= GPS_PROXIMITY_METRES:
        score += 0.40
        reasons.append("gps_within_150m")
    if wa and wb and wa == wb:
        score += 0.20
        reasons.append("same_ward")
    if aa and ab and aa == ab:
        score += 0.20
        reasons.append("same_area")

    return min(score, 0.70), reasons


def match_candidate(new_item: dict, hist_item: dict, ref_now: datetime | None = None) -> dict | None:
    """Compare a new complaint against one historical record.

    Returns a typed match dict (`duplicate` or `recurrence`) or None.
    - Never matches unrelated categories/subcategories (GPS cannot override problem type).
    - Never matches on area or ward alone (requires same street, same landmark, or GPS <= 150m).
    - Classifies any match against a previously resolved complaint as `recurrence` even if recently reopened.
    """
    ref_dt = _utc_naive(ref_now) or now()
    new_cat = new_item.get("category") or "other"
    old_cat = hist_item.get("category") or "other"
    if new_cat != old_cat or new_cat == "other":
        return None

    new_sub = new_item.get("subcategory") or "general"
    old_sub = hist_item.get("subcategory") or "general"
    same_sub = (new_sub == old_sub and new_sub != "general")

    new_asset = new_item.get("affected_asset")
    old_asset = hist_item.get("affected_asset")
    same_asset = bool(new_asset and old_asset and new_asset == old_asset)

    new_syms = set(new_item.get("symptoms") or [])
    old_syms = set(hist_item.get("symptoms") or [])
    shared_syms = new_syms & old_syms

    # GPS is supporting evidence only: reject different specific subcategories unless exact same asset.
    if new_sub != "general" and old_sub != "general" and new_sub != old_sub and not same_asset:
        return None

    loc_score, loc_reasons = _location_match_details(new_item, hist_item)
    # Strict anti-merge rule: area or ward alone NEVER creates a duplicate or recurrence link.
    has_specific_loc = any(r in loc_reasons for r in ("same_street", "same_landmark", "gps_within_150m"))
    if not has_specific_loc or loc_score <= 0.0:
        return None
    # Prevent generic street-name collisions across different areas when uncorroborated.
    has_strong_loc = any(r in loc_reasons for r in ("same_landmark", "gps_within_150m", "same_ward"))
    if not has_strong_loc:
        aa = normalize_place(new_item.get("area"))
        ab = normalize_place(hist_item.get("area"))
        if aa and ab and aa != ab:
            return None

    # Require substantive problem equivalence (never match on location alone).
    problem_score = 0.0
    reasons = ["same_category"]
    if same_sub:
        problem_score += 0.35
        reasons.append("same_subcategory")
    if same_asset:
        problem_score += 0.25
        reasons.append("same_asset")
    if shared_syms:
        problem_score += min(0.20, 0.10 * len(shared_syms))
        reasons.append("shared_symptoms")

    text_sim = similarity(new_item.get("text") or "", hist_item.get("text") or "")
    if text_sim >= 0.35:
        problem_score += min(0.30, text_sim * 0.40)
        reasons.append("similar_text")

    total_score = round(min(1.0, loc_score + problem_score), 3)
    if problem_score < 0.35 or total_score < 0.60:
        return None

    reasons.extend(loc_reasons)
    old_status = hist_item.get("status") or ""
    ever_resolved = bool(hist_item.get("ever_resolved") or old_status == "Resolved" or hist_item.get("resolved_at"))
    old_created = _utc_naive(hist_item.get("created_at"))
    age_days = (ref_dt - old_created).total_seconds() / 86400.0 if old_created else 999.0

    # Prior resolution ALWAYS takes precedence over active-duplicate window, even if recently reopened.
    if ever_resolved:
        link_type = "recurrence"
        reasons.append("returned_after_resolution" if old_status == "Resolved" else "previously_resolved_problem")
    elif age_days <= ACTIVE_DUPLICATE_WINDOW_DAYS:
        link_type = "duplicate"
        reasons.append("active_open_duplicate")
    else:
        return None

    return {
        "id": hist_item["id"],
        "ref": _ref(hist_item["id"]),
        "link_type": link_type,
        "score": round(total_score, 2),
        "reasons": list(dict.fromkeys(reasons)),
        "prior_status": old_status,
        "prior_resolved_at": _utc_naive(hist_item.get("resolved_at")),
    }


def find_related_complaints(new_item: dict, history_items: list[dict], ref_now: datetime | None = None) -> dict:
    """Split matched historical complaints into active duplicates vs post-resolution recurrences."""
    matches = []
    for h in history_items:
        if new_item.get("id") and h.get("id") == new_item.get("id"):
            continue
        m = match_candidate(new_item, h, ref_now=ref_now)
        if m:
            matches.append(m)
    matches.sort(key=lambda x: (-x["score"], -x["id"]))
    duplicates = [m for m in matches if m["link_type"] == "duplicate"][:3]
    recurrences = [m for m in matches if m["link_type"] == "recurrence"][:3]
    return {"duplicates": duplicates, "recurrences": recurrences, "all": matches[:5]}


def recommendation_key_for(category: str, subcategory: str, complaint_count: int, recurred_count: int, reopen_count: int) -> str | None:
    if complaint_count < 2 and recurred_count < 1 and reopen_count < 1:
        return None
    return _RECOMMENDATIONS.get((category, subcategory), "rec_general_inspection")


def compute_heuristic_risk(
    complaint_count: int,
    recurred_count: int,
    reopen_count: int,
    sla_breach_count: int,
    avg_quality: float | None,
    avg_feedback: float | None,
) -> tuple[float, str, float]:
    """Return explicitly heuristic (risk_score, risk_level, confidence).

    Never assigns 'high' risk from fewer than 3 historical complaints.
    """
    raw = (
        min(complaint_count, 6) * 0.08
        + min(recurred_count, 4) * 0.16
        + min(reopen_count, 4) * 0.12
        + min(sla_breach_count, 4) * 0.10
    )
    if avg_quality is not None and avg_quality < 3.0:
        raw += 0.08
    if avg_feedback is not None and avg_feedback < 3.0:
        raw += 0.08
    risk_score = round(min(1.0, max(0.0, raw)), 2)
    risk_level = "high" if risk_score >= 0.60 else "medium" if risk_score >= 0.30 else "low"
    if complaint_count < 3 and risk_level == "high":
        risk_level = "medium"
    confidence = round(min(0.90, max(0.20, complaint_count / 5.0)), 2)
    return risk_score, risk_level, confidence


def _latest_resolved_dates(db: Session, ids: list[int]) -> dict[int, datetime]:
    """Recover latest historical 'Resolved' timestamp from StatusHistory using chunked IN queries."""
    out: dict[int, datetime] = {}
    for chunk in _chunked(ids):
        for cid, at in (
            db.query(StatusHistory.complaint_id, StatusHistory.at)
            .filter(StatusHistory.complaint_id.in_(chunk), StatusHistory.new == "Resolved")
            .order_by(StatusHistory.at.asc(), StatusHistory.id.asc())
            .all()
        ):
            ts = _utc_naive(at)
            if ts is not None:
                out[cid] = ts
    return out


def _feedback_ratings(db: Session, ids: list[int]) -> dict[int, int]:
    """Load feedback ratings using chunked IN queries (safe for SQLite parameter limits)."""
    out: dict[int, int] = {}
    for chunk in _chunked(ids):
        for f in db.query(Feedback).filter(Feedback.complaint_id.in_(chunk)).all():
            if f.rating is not None:
                out[f.complaint_id] = f.rating
    return out


def _iter_eligible_complaints(db: Session, category: str | None = None, subcategory: str | None = None, officer_id: int | None = None, since: datetime | None = None):
    """Yield eligible complaints in deterministic id ASC batches to avoid unbounded memory loads."""
    last_id = None
    while True:
        q = db.query(Complaint).filter(_eligible_filter())
        if last_id is not None:
            q = q.filter(Complaint.id > last_id)
        if category:
            q = q.filter(Complaint.category == category)
        if subcategory:
            q = q.filter(Complaint.subcategory == subcategory)
        if officer_id is not None:
            q = q.filter(Complaint.officer_id == officer_id)
        if since is not None:
            q = q.filter(Complaint.created_at >= since)
        batch = q.order_by(Complaint.id.asc()).limit(_BATCH_SIZE).all()
        if not batch:
            break
        yield batch
        last_id = batch[-1].id
        if len(batch) < _BATCH_SIZE:
            break


def load_history_items(db: Session, limit_rows: int = 500, exclude_id: int | None = None) -> list[dict]:
    """Load eligible (non-unreviewed-sensitive) active AND resolved complaints for Civic Memory."""
    q = db.query(Complaint).filter(_eligible_filter())
    if exclude_id is not None:
        q = q.filter(Complaint.id != exclude_id)
    rows = q.order_by(Complaint.id.desc()).limit(limit_rows).all()
    if not rows:
        return []
    ids = [c.id for c in rows]
    res_dates = _latest_resolved_dates(db, ids)
    items = []
    for c in rows:
        asset, syms = _extract_trace_signals(c.ai_trace)
        hist_res = _utc_naive(c.resolved_at) or res_dates.get(c.id)
        items.append({
            "id": c.id,
            "category": c.category,
            "subcategory": c.subcategory,
            "area": c.area,
            "street": c.street,
            "landmark": c.landmark,
            "ward": c.ward,
            "latitude": c.latitude,
            "longitude": c.longitude,
            "text": c.description,
            "status": c.status,
            "created_at": c.created_at,
            "resolved_at": hist_res,
            "ever_resolved": (c.id in res_dates) or c.status == "Resolved" or c.resolved_at is not None,
            "affected_asset": asset,
            "symptoms": syms,
        })
    return items


def record_links(db: Session, complaint_id: int, matches: list[dict]) -> None:
    """Persist typed ComplaintLink rows idempotently (caller commits)."""
    for m in matches:
        exists = (
            db.query(ComplaintLink.id)
            .filter_by(complaint_id=complaint_id, related_complaint_id=m["id"], link_type=m["link_type"])
            .first()
        )
        if not exists:
            db.add(ComplaintLink(
                complaint_id=complaint_id,
                related_complaint_id=m["id"],
                link_type=m["link_type"],
                match_score=float(m["score"]),
                match_reasons=list(m.get("reasons") or []),
            ))


def _complaint_is_breached(c: Complaint, ref_dt: datetime) -> bool:
    if not c.sla_due:
        return False
    end = _utc_naive(c.resolved_at) or ref_dt
    return end > _utc_naive(c.sla_due)


def _compute_group_metrics(
    loc_key: str,
    cat: str,
    sub: str,
    members: list[Complaint],
    fb_by_cid: dict[int, int],
    res_dates_by_cid: dict[int, datetime],
    ref_dt: datetime,
) -> dict:
    sample = members[-1]
    qualities = [c.quality for c in members if c.quality is not None]
    feedbacks = [fb_by_cid[c.id] for c in members if c.id in fb_by_cid]
    avg_q = round(sum(qualities) / len(qualities), 2) if qualities else None
    avg_f = round(sum(feedbacks) / len(feedbacks), 2) if feedbacks else None
    recurred_cnt = sum(1 for c in members if _is_post_res_recurrence(c))
    reopen_cnt = sum(int(c.reopen_count or 0) for c in members)
    breached_cnt = sum(1 for c in members if _complaint_is_breached(c, ref_dt))
    open_cnt = sum(1 for c in members if c.status != "Resolved")
    res_cnt = sum(1 for c in members if c.status == "Resolved")
    res_times = [t for c in members if (t := _utc_naive(c.resolved_at) or res_dates_by_cid.get(c.id)) is not None]
    created_times = [_utc_naive(c.created_at) for c in members if c.created_at is not None]
    risk_score, risk_level, conf = compute_heuristic_risk(
        len(members), recurred_cnt, reopen_cnt, breached_cnt, avg_q, avg_f
    )
    rec_key = recommendation_key_for(cat, sub, len(members), recurred_cnt, reopen_cnt)
    dept = CATEGORIES.get(cat, {}).get("dept", sample.department or "General Administration")
    return {
        "location_key": loc_key,
        "area_label": next((c.area for c in reversed(members) if c.area), None),
        "ward": next((c.ward for c in reversed(members) if c.ward), None),
        "street": next((c.street for c in reversed(members) if c.street), None),
        "landmark": next((c.landmark for c in reversed(members) if c.landmark), None),
        "category": cat,
        "subcategory": sub,
        "department": dept,
        "complaint_count": len(members),
        "open_count": open_cnt,
        "resolved_count": res_cnt,
        "recurred_after_resolution_count": recurred_cnt,
        "reopen_count": reopen_cnt,
        "sla_breach_count": breached_cnt,
        "avg_quality": avg_q,
        "avg_feedback": avg_f,
        "risk_level": risk_level,
        "risk_score": risk_score,
        "confidence": conf,
        "estimate_type": "historical_heuristic",
        "first_seen_at": min(created_times) if created_times else None,
        "last_seen_at": max(created_times) if created_times else None,
        "last_resolved_at": max(res_times) if res_times else None,
        "recommended_action_key": rec_key,
        "evidence_refs": [_ref(c.id) for c in members[-_MAX_EVIDENCE_REFS:]],
        "updated_at": ref_dt,
    }


def _upsert_groups(
    db: Session,
    groups: dict[tuple[str, str, str], list[Complaint]],
    fb_by_cid: dict[int, int],
    res_dates_by_cid: dict[int, datetime],
    ref_dt: datetime,
    scope_category: str | None = None,
    scope_subcategory: str | None = None,
) -> int:
    """Upsert CivicPattern rows in place by (location_key, category, subcategory) to preserve IDs."""
    ex_q = db.query(CivicPattern)
    if scope_category is not None:
        ex_q = ex_q.filter(CivicPattern.category == scope_category)
    if scope_subcategory is not None:
        ex_q = ex_q.filter(CivicPattern.subcategory == scope_subcategory)
    existing = {(p.location_key, p.category, p.subcategory): p for p in ex_q.all()}

    seen_keys = set()
    for (loc_key, cat, sub), members in groups.items():
        seen_keys.add((loc_key, cat, sub))
        vals = _compute_group_metrics(loc_key, cat, sub, members, fb_by_cid, res_dates_by_cid, ref_dt)
        row = existing.get((loc_key, cat, sub))
        if row is not None:
            for k, v in vals.items():
                setattr(row, k, v)
        else:
            db.add(CivicPattern(**vals))

    # Delete only obsolete pattern keys within the refreshed scope.
    for key, row in existing.items():
        if key not in seen_keys:
            db.delete(row)
    return len(seen_keys)


def refresh_patterns(
    db: Session,
    category: str | None = None,
    subcategory: str | None = None,
    use_savepoint: bool = True,
) -> int:
    """Idempotently upsert civic_patterns using batched scans.

    Caller commits. Preserves existing CivicPattern.id values for unchanged keys.
    Uses a nested savepoint by default (`use_savepoint=True`); hot write paths that
    already wrap the full unit of work in one atomic transaction pass `use_savepoint=False`
    so pending Audit rows stay unflushed until final commit.
    Never modifies complaints, deletes historical records, or invents missing metrics.
    """
    ref_dt = now()
    gps_anchors: dict[tuple[str, str], list[tuple[float, float, str]]] = {}
    groups: dict[tuple[str, str, str], list[Complaint]] = {}
    fb_by_cid: dict[int, int] = {}
    res_dates_by_cid: dict[int, datetime] = {}

    with db.no_autoflush:
        for batch in _iter_eligible_complaints(db, category=category, subcategory=subcategory):
            batch_ids = [c.id for c in batch]
            fb_by_cid.update(_feedback_ratings(db, batch_ids))
            res_dates_by_cid.update(_latest_resolved_dates(db, batch_ids))
            for c in batch:
                cat = c.category or "other"
                sub = c.subcategory or "general"
                loc_key = _assign_pattern_key(c, cat, sub, gps_anchors)
                if loc_key == "unknown":
                    continue
                groups.setdefault((loc_key, cat, sub), []).append(c)

    if use_savepoint:
        with db.begin_nested():
            return _upsert_groups(
                db, groups, fb_by_cid, res_dates_by_cid, ref_dt,
                scope_category=category, scope_subcategory=subcategory,
            )
    with db.no_autoflush:
        return _upsert_groups(
            db, groups, fb_by_cid, res_dates_by_cid, ref_dt,
            scope_category=category, scope_subcategory=subcategory,
        )


def refresh_pattern_for_complaint(db: Session, c: Complaint) -> int:
    """Targeted hot-path refresh scoped to one complaint's (category, subcategory).

    Runs within the caller's outer atomic transaction (`use_savepoint=False`) so
    caller rollback undoes all Complaint, Audit, and CivicPattern changes together.
    """
    return refresh_patterns(
        db,
        category=c.category or "other",
        subcategory=c.subcategory or "general",
        use_savepoint=False,
    )


def pattern_view(p: CivicPattern) -> dict:
    return {
        "id": p.id,
        "location_key": p.location_key,
        "area": p.area_label,
        "ward": p.ward,
        "street": p.street,
        "landmark": p.landmark,
        "category": p.category,
        "subcategory": p.subcategory,
        "department": p.department,
        "complaint_count": p.complaint_count,
        "open_count": p.open_count,
        "resolved_count": p.resolved_count,
        "recurred_after_resolution_count": p.recurred_after_resolution_count,
        "reopen_count": p.reopen_count,
        "sla_breach_count": p.sla_breach_count,
        "avg_quality": p.avg_quality,
        "avg_feedback": p.avg_feedback,
        "risk_level": p.risk_level,
        "risk_score": p.risk_score,
        "confidence": p.confidence,
        "estimate_type": "historical_heuristic",
        "first_seen_at": p.first_seen_at,
        "last_seen_at": p.last_seen_at,
        "last_resolved_at": p.last_resolved_at,
        "recommended_action_key": p.recommended_action_key,
        "evidence_refs": list(p.evidence_refs or []),
    }


def _collect_scoped_groups(
    db: Session,
    category: str | None,
    officer_id: int | None,
    since: datetime | None,
    ref_dt: datetime,
) -> tuple[list[dict], Counter, dict[str, dict]]:
    """Build consistent pattern dicts, category counts, and monthly trends from one eligible slice."""
    gps_anchors: dict[tuple[str, str], list[tuple[float, float, str]]] = {}
    groups: dict[tuple[str, str, str], list[Complaint]] = {}
    fb_by_cid: dict[int, int] = {}
    res_dates_by_cid: dict[int, datetime] = {}
    cat_counts: Counter = Counter()
    monthly: dict[str, dict] = {}

    # Always assign GPS-cluster keys using full eligible (cat, sub) anchor order (id ASC)
    # so filtered views (days=30, officer_id=X) map to the exact same canonical CivicPattern.id.
    for batch in _iter_eligible_complaints(db, category=category):
        included: list[Complaint] = []
        for c in batch:
            cat = c.category or "other"
            sub = c.subcategory or "general"
            loc_key = _assign_pattern_key(c, cat, sub, gps_anchors)
            if officer_id is not None and c.officer_id != officer_id:
                continue
            if since is not None:
                c_dt = _utc_naive(c.created_at)
                if c_dt is None or c_dt < since:
                    continue
            included.append(c)
            cat_counts[cat] += 1
            mk = (_utc_naive(c.created_at) or ref_dt).strftime("%Y-%m")
            b = monthly.setdefault(mk, {"month": mk, "total": 0, "resolved": 0, "recurred": 0, "reopened": 0, "sla_breached": 0})
            b["total"] += 1
            if c.status == "Resolved":
                b["resolved"] += 1
            if _is_post_res_recurrence(c):
                b["recurred"] += 1
            if (c.reopen_count or 0) > 0:
                b["reopened"] += 1
            if _complaint_is_breached(c, ref_dt):
                b["sla_breached"] += 1
            if loc_key == "unknown":
                continue
            groups.setdefault((loc_key, cat, sub), []).append(c)
        if included:
            inc_ids = [c.id for c in included]
            fb_by_cid.update(_feedback_ratings(db, inc_ids))
            res_dates_by_cid.update(_latest_resolved_dates(db, inc_ids))

    if not groups:
        return [], cat_counts, monthly

    # Map real persisted CivicPattern IDs so clicking View evidence opens the stable row.
    cat_keys = list({cat for _, cat, _ in groups})
    id_map: dict[tuple[str, str, str], int] = {}
    for chunk in _chunked(cat_keys):
        for p in db.query(CivicPattern.id, CivicPattern.location_key, CivicPattern.category, CivicPattern.subcategory).filter(CivicPattern.category.in_(chunk)).all():
            id_map[(p.location_key, p.category, p.subcategory)] = p.id

    patterns: list[dict] = []
    for (loc_key, cat, sub), members in groups.items():
        pid = id_map.get((loc_key, cat, sub))
        if pid is None:
            continue
        vals = _compute_group_metrics(loc_key, cat, sub, members, fb_by_cid, res_dates_by_cid, ref_dt)
        vals["id"] = pid
        vals["area"] = vals.pop("area_label")
        vals.pop("updated_at", None)
        patterns.append(vals)

    patterns.sort(key=lambda x: (-x["risk_score"], -x["complaint_count"], x["id"]))
    return patterns, cat_counts, monthly


def memory_summary(
    db: Session,
    user,
    days: int | None = 90,
    category: str | None = None,
    risk_level: str | None = None,
) -> dict:
    """Role-scoped Civic Memory dashboard summary (no PII, no unreviewed sensitive cases).

    - Officers strictly see metrics computed from complaints where officer_id == user.id.
    - Admin sees all eligible (non-unreviewed-sensitive) records.
    - `days` applies consistently across stats, recurring locations, categories, trends, and recommendations.
    """
    ref_dt = now()
    valid_cat = category if category and category in CATEGORIES else None
    officer_id = user.id if user.role == "officer" else None
    since = ref_dt - timedelta(days=days) if days is not None and days > 0 else None

    if officer_id is None and since is None:
        # Fast path for Admin all-time view: read persisted CivicPattern rows + batched trends.
        pq = db.query(CivicPattern)
        if valid_cat:
            pq = pq.filter(CivicPattern.category == valid_cat)
        if risk_level in ("low", "medium", "high"):
            pq = pq.filter(CivicPattern.risk_level == risk_level)
        patterns = [pattern_view(p) for p in pq.order_by(CivicPattern.risk_score.desc(), CivicPattern.complaint_count.desc()).all()]
        cat_counts: Counter = Counter()
        monthly: dict[str, dict] = {}
        for batch in _iter_eligible_complaints(db, category=valid_cat):
            for c in batch:
                cat_counts[c.category or "other"] += 1
                mk = (_utc_naive(c.created_at) or ref_dt).strftime("%Y-%m")
                b = monthly.setdefault(mk, {"month": mk, "total": 0, "resolved": 0, "recurred": 0, "reopened": 0, "sla_breached": 0})
                b["total"] += 1
                if c.status == "Resolved":
                    b["resolved"] += 1
                if _is_post_res_recurrence(c):
                    b["recurred"] += 1
                if (c.reopen_count or 0) > 0:
                    b["reopened"] += 1
                if _complaint_is_breached(c, ref_dt):
                    b["sla_breached"] += 1
    else:
        patterns, cat_counts, monthly = _collect_scoped_groups(db, valid_cat, officer_id, since, ref_dt)
        if risk_level in ("low", "medium", "high"):
            patterns = [p for p in patterns if p["risk_level"] == risk_level]

    recurring_locations = [
        p for p in patterns
        if p["complaint_count"] >= 2 or p["recurred_after_resolution_count"] > 0 or p["reopen_count"] > 0
    ]
    recurring_after_resolution = [
        p for p in patterns if p["recurred_after_resolution_count"] > 0
    ]
    reopened_patterns = [
        p for p in patterns if p["reopen_count"] > 0
    ]
    recommendations = [
        {
            "pattern_id": p["id"],
            "location_key": p["location_key"],
            "area": p["area"],
            "ward": p["ward"],
            "street": p["street"],
            "landmark": p["landmark"],
            "category": p["category"],
            "subcategory": p["subcategory"],
            "action_key": p["recommended_action_key"],
            "risk_level": p["risk_level"],
            "risk_score": p["risk_score"],
            "confidence": p["confidence"],
            "estimate_type": "historical_heuristic",
            "evidence_count": p["complaint_count"],
            "evidence_refs": list(p["evidence_refs"] or []),
            "truncated": p["complaint_count"] > len(p["evidence_refs"] or []),
        }
        for p in patterns
        if p["recommended_action_key"]
    ]

    return {
        "estimate_type": "historical_heuristic",
        "period_days": days if days is not None and days > 0 else 0,
        "stats": {
            "total_patterns": len(patterns),
            "recurring_locations": len(recurring_locations),
            "recurred_after_resolution": len(recurring_after_resolution),
            "reopened_patterns": len(reopened_patterns),
            "high_risk_patterns": sum(1 for p in patterns if p["risk_level"] == "high"),
            "total_sla_breaches": sum(p["sla_breach_count"] for p in patterns),
        },
        "recurring_locations": recurring_locations[:20],
        "top_categories": [{"category": k, "count": v} for k, v in cat_counts.most_common(6)],
        "trends": [monthly[k] for k in sorted(monthly.keys())],
        "recurring_after_resolution": recurring_after_resolution[:20],
        "recommendations": recommendations[:20],
    }


def pattern_detail(db: Session, user, pattern_id: int) -> dict | None:
    """Return pattern detail and history timeline strictly scoped to the caller's visibility."""
    p = db.get(CivicPattern, pattern_id)
    if not p:
        return None
    ref_dt = now()
    officer_id = user.id if user.role == "officer" else None

    gps_anchors: dict[tuple[str, str], list[tuple[float, float, str]]] = {}
    members: list[Complaint] = []
    for batch in _iter_eligible_complaints(db, category=p.category, subcategory=p.subcategory):
        for c in batch:
            lk = _assign_pattern_key(c, p.category, p.subcategory, gps_anchors)
            if lk != p.location_key:
                continue
            if officer_id is not None and c.officer_id != officer_id:
                continue
            members.append(c)

    if not members:
        return None

    member_ids = [c.id for c in members]
    fb_map = _feedback_ratings(db, member_ids)
    res_dates = _latest_resolved_dates(db, member_ids)

    vals = _compute_group_metrics(p.location_key, p.category, p.subcategory, members, fb_map, res_dates, ref_dt)
    vals["id"] = p.id
    vals["area"] = vals.pop("area_label")
    vals.pop("updated_at", None)

    recent_members = list(reversed(members[-_MAX_EVIDENCE_REFS:]))
    return {
        **vals,
        "total_evidence_count": len(members),
        "truncated": len(members) > len(recent_members),
        "history": [
            {
                "ref": _ref(c.id),
                "title": c.title,
                "status": c.status,
                "relation_type": c.relation_type,
                "created_at": c.created_at,
                "resolved_at": _utc_naive(c.resolved_at) or res_dates.get(c.id),
                "reopen_count": c.reopen_count or 0,
                "quality": c.quality,
                "feedback_rating": fb_map.get(c.id),
                "feedback_lost_on_reopen": bool((c.reopen_count or 0) > 0 and c.id not in fb_map),
            }
            for c in recent_members
        ],
    }


def complaint_memory(db: Session, user, complaint: Complaint) -> dict:
    """Return active duplicates, post-resolution recurrences, and reopen status for one complaint.

    Officers strictly see links to complaints assigned to them (officer_id == user.id).
    Unreviewed sensitive complaints are always excluded.
    """
    links = db.query(ComplaintLink).filter_by(complaint_id=complaint.id).order_by(ComplaintLink.match_score.desc()).all()
    related_ids = list({lnk.related_complaint_id for lnk in links})
    rel_map: dict[int, Complaint] = {}
    res_dates: dict[int, datetime] = {}
    if related_ids:
        for chunk in _chunked(related_ids):
            rq = db.query(Complaint).filter(Complaint.id.in_(chunk), _eligible_filter())
            if user.role == "officer":
                rq = rq.filter(Complaint.officer_id == user.id)
            found = rq.all()
            for c in found:
                rel_map[c.id] = c
        res_dates = _latest_resolved_dates(db, list(rel_map.keys()))

    items = []
    for lnk in links:
        rc = rel_map.get(lnk.related_complaint_id)
        if not rc:
            continue
        items.append({
            "ref": _ref(rc.id),
            "link_type": lnk.link_type,
            "match_score": lnk.match_score,
            "match_reasons": list(lnk.match_reasons or []),
            "status": rc.status,
            "resolved_at": _utc_naive(rc.resolved_at) or res_dates.get(rc.id),
            "quality": rc.quality,
            "reopen_count": rc.reopen_count or 0,
        })

    return {
        "ref": _ref(complaint.id),
        "relation_type": complaint.relation_type,
        "reopen_count": complaint.reopen_count or 0,
        "duplicates": [x for x in items if x["link_type"] == "duplicate"],
        "recurrences": [x for x in items if x["link_type"] == "recurrence"],
        "estimate_type": "historical_heuristic",
    }


def infer_possible_root_causes(
    db: Session,
    user=None,
    *,
    days: int | None = 90,
    category: str | None = None,
) -> dict:
    """Deterministic possible root-cause engine (re-exported from services.root_cause)."""
    from services.root_cause import infer_possible_root_causes as _infer
    return _infer(db, user, days=days, category=category)
