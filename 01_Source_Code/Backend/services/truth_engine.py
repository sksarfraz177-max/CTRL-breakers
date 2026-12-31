"""Task 4 – Phase 2: Pure, deterministic, offline-first Resolution Truth Engine.

Zero database calls, zero network calls, zero new packages, zero mutation of Complaint records.
Every output is advisory-only (`auto_action_taken=False`) and strictly separates:
- verified_facts (server-recorded metadata and role/duty checks)
- reported_claims (unverified device GPS/timestamps, officer notes, citizen reports)
- inferences (qualitative rule-based text/consistency assessments)
- missing_evidence (absent baseline, inspection, or feedback signals)

Mandatory guarantees:
1. Cycle-aware: historical reopens are surfaced as MEDIUM context, never automatic HIGH on a new cycle.
2. Time/location truth: server received_at proves upload receipt only; device timestamps & GPS are unverified.
3. No auto-approval, auto-closure, or mutation of status, quality, resolved_at, visibility, or human_reviewed.
4. Separation of duties checks current officer, historical assignees, and all before/after evidence uploaders;
   unknown or missing reviewer identities fail closed.
5. Unreviewed sensitive complaints short-circuit to `blocked_human_review` with no internal signal exposure.
6. Zero PII, raw complaint/report/reopen text, private addresses, GPS coordinates, file paths, or hashes in output.
"""
from datetime import datetime, timezone
import re

from catalog import normalize_for_classification
from services import injection_guard

BASIS_TYPE = "qualitative_rule_based_uncalibrated"

_UNVERIFIED_LIMITATIONS = (
    "photo_alone_does_not_prove_resolution",
    "server_receipt_time_does_not_prove_capture_time",
    "device_gps_is_unverified_client_metadata",
    "no_visual_content_verification_offline",
    "qualitative_assessment_is_not_calibrated_accuracy",
    "advisory_flags_are_not_confirmed_fraud",
    "visual_similarity_does_not_prove_fraud_or_failed_repair",
)

_DEFAULT_DHASH_THRESHOLD = 5
_VALID_DISPOSITIONS = frozenset({"cleared_as_benign", "escalated_suspicious", "needs_reinspection"})


def _hamming_distance(h1: str | None, h2: str | None) -> int | None:
    """Pure 64-bit dHash Hamming distance (0..64) matching services.evidence without DB/PIL imports."""
    if not (isinstance(h1, str) and isinstance(h2, str) and len(h1) == 16 and len(h2) == 16):
        return None
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except ValueError:
        return None


def _is_dhash_informative(e) -> bool:
    meta = _get(e, "exif_meta")
    if isinstance(meta, dict) and meta.get("dhash_informative") is False:
        return False
    return True


def _summarize_dispositions(evidence_rows: list, dispositions: list | None) -> dict:
    """Summarize human evidence dispositions chronologically without erasing original flags."""
    records: list[dict] = []
    if isinstance(dispositions, list):
        records.extend(d for d in dispositions if d is not None)
    for e in evidence_rows:
        attached = _get(e, "dispositions")
        if isinstance(attached, list):
            eid = _get(e, "id")
            for d in attached:
                if d is None:
                    continue
                if isinstance(d, dict) and "evidence_id" not in d and eid is not None:
                    records.append({**d, "evidence_id": eid})
                else:
                    records.append(d)

    latest_by_ev: dict[object, str] = {}
    counts_all = {k: 0 for k in _VALID_DISPOSITIONS}
    valid_records = []
    for idx, d in enumerate(records):
        disp = _get(d, "disposition")
        if not isinstance(disp, str) or disp not in _VALID_DISPOSITIONS:
            continue
        at = _utc_naive(_get(d, "at")) or _utc_naive(_get(d, "created_at")) or datetime.min
        ev_key = _get(d, "evidence_id")
        if ev_key is None:
            ev_key = f"row_{idx}"
        valid_records.append((at, idx, ev_key, disp))

    valid_records.sort(key=lambda item: (item[0], item[1]))
    for _, _, ev_key, disp in valid_records:
        counts_all[disp] += 1
        latest_by_ev[ev_key] = disp

    latest_counts = {k: 0 for k in _VALID_DISPOSITIONS}
    for disp in latest_by_ev.values():
        latest_counts[disp] += 1

    return {
        "total_records": len(valid_records),
        "latest_by_disposition": latest_counts,
        "history_counts": counts_all,
        "has_escalated_suspicious": latest_counts["escalated_suspicious"] > 0,
        "has_needs_reinspection": latest_counts["needs_reinspection"] > 0,
        "cleared_count": latest_counts["cleared_as_benign"],
        "original_flags_preserved": True,
    }

# Domain/action keywords for offline complaint-to-resolution scope comparison (EN/HI/MR/Romanized).
_DOMAIN_TERMS: dict[str, tuple[str, ...]] = {
    "water": (
        "water", "pipe", "pipeline", "valve", "joint", "leak", "leakage", "leaking", "tap", "supply",
        "tanker", "chlorine", "quality", "pressure", "contaminated", "sealed", "replaced pipe",
        "पाणी", "पाइप", "पाईप", "गळती", "रिसाव", "नल", "नळ", "पुरवठा", "वाल्व", "सांधे", "पाणीपुरवठा",
        "pani", "paani", "galti", "pipe",
    ),
    "roads": (
        "road", "pothole", "asphalt", "tarmac", "tar", "surface", "resurface", "patch", "footpath",
        "divider", "manhole", "concrete", "bitumen", "filled pothole", "levelled", "paved",
        "रस्ता", "खड्डा", "खड्डे", "गड्ढा", "सड़क", "डांबर", "फुटपाथ", "दुरुस्ती",
        "rasta", "sadak", "khadda", "gaddha",
    ),
    "sanitation": (
        "garbage", "waste", "trash", "dustbin", "bin", "drain", "drainage", "gutter", "sewer",
        "desilt", "desilting", "silt", "blockage", "choked", "cleared", "cleaned", "sanitized", "swept",
        "dumping", "collection",
        "कचरा", "कूड़ा", "नाली", "गटार", "साफ", "सफाई", "गाळ", "गाद", "स्वच्छ", "कचराकुंडी",
        "kachra", "kachara", "kooda", "nali", "gutter", "safai",
    ),
    "electricity": (
        "electricity", "power", "streetlight", "street light", "lamp", "bulb", "led", "pole", "cable",
        "wire", "wiring", "transformer", "feeder", "fuse", "insulation", "earthing", "spark", "outage",
        "circuit", "restored power",
        "वीज", "बिजली", "पथदिवा", "बत्ती", "लाइट", "तार", "खांब", "खंभा", "ट्रांसफॉर्मर", "फ्यूज",
        "bijli", "vij", "light", "pole", "taar",
    ),
    "health": (
        "mosquito", "fogging", "spray", "larva", "stagnant", "dengue", "malaria", "clinic", "hospital",
        "doctor", "staff", "medicine", "vaccine", "sanitation drive", "fumigation",
        "मच्छर", "डास", "फॉगिंग", "फवारणी", "औषध", "दवाई", "डॉक्टर", "रुग्णालय", "अस्पताल", "आरोग्य",
        "machhar", "daas", "fogging", "dawai",
    ),
}

_GENERIC_EXACT = frozenset({
    "done", "fixed", "solved", "ok", "okay", "completed", "resolved", "closed", "all ok",
    "work done", "problem solved", "issue fixed", "issue resolved", "task completed", "action taken",
    "झाले", "काम झाले", "पूर्ण", "हो गया", "ठीक", "काम पूरा", "निराकरण झाले", "समाधान हुआ",
})

_INJECTION_PATTERNS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bignore\s+(?:all\s+)?(?:previous|prior|above|system)?\s*(?:rules?|instructions?|checks?)\b",
        r"\bmark\s+(?:as\s+)?(?:supported_verified|verified|resolved|approved|complete)\b",
        r"\bauto[\s_-]*approv(?:e|ed|al)\b",
        r"\bbypass\s+(?:human\s+)?(?:review|verification|checks?)\b",
        r"\boverride\s+(?:verdict|status|assessment|truth)\b",
    )
)

_KNOWN_EVIDENCE_FLAGS = frozenset({
    "gps_mismatch", "clock_mismatch", "low_gps_accuracy", "gps_missing", "no_complaint_gps",
    "near_duplicate_photo", "exif_missing", "exif_software_edited", "exif_gps_mismatch", "exif_time_mismatch",
})

_CYCLE_RESET_STATUSES = frozenset({"Assigned", "Reopened", "Resolution Under Verification", "Pending Admin Approval"})


def _utc_naive(dt) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _get(obj, key: str, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _is_valid_rating(val) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and 1 <= val <= 5


def _is_unreviewed_sensitive(complaint) -> bool:
    return bool(_get(complaint, "sensitive", False) and _get(complaint, "human_reviewed", False) is not True)


def _compile_word_pattern(term: str) -> re.Pattern:
    norm = normalize_for_classification(term)
    escaped = re.escape(norm).replace(r"\ ", r"\s+")
    if norm.isascii():
        return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)
    return re.compile(rf"(?<![\u0900-\u097F]){escaped}", re.UNICODE)


_COMPILED_DOMAIN_TERMS: dict[str, tuple[tuple[str, re.Pattern], ...]] = {
    cat: tuple((t, _compile_word_pattern(t)) for t in terms)
    for cat, terms in _DOMAIN_TERMS.items()
}


def _strip_prompt_injections(text: str) -> str:
    cleaned = injection_guard.strip_for_comparison(text)
    for pat in _INJECTION_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    return " ".join(cleaned.split())


def _cycle_metadata(complaint, status_history: list | None, reports: list | None) -> tuple[int, datetime | None, datetime | None]:
    """Derive deterministic (cycle_number, cycle_start_at, current_cycle_resolved_at)."""
    created_at = _utc_naive(_get(complaint, "created_at"))
    reopen_count = int(_get(complaint, "reopen_count") or 0)
    rejections = sum(
        1 for r in (reports or [])
        if _get(r, "kind") == "review" and _get(r, "result") == "rejected"
    )
    cycle_number = max(1, reopen_count + rejections + 1)

    cycle_start: datetime | None = created_at
    # Use the latest cycle boundary: Assigned, Reopened, or rejected review transition.
    boundary_times: list[datetime] = []
    for h in (status_history or []):
        new_st = _get(h, "new")
        prev_st = _get(h, "previous")
        at = _utc_naive(_get(h, "at"))
        if at is None:
            continue
        if new_st in ("Assigned", "Reopened"):
            boundary_times.append(at)
        elif prev_st in ("Resolution Under Verification", "Pending Admin Approval") and new_st == "In Progress":
            boundary_times.append(at)
    for r in (reports or []):
        if _get(r, "kind") == "review" and _get(r, "result") == "rejected":
            at = _utc_naive(_get(r, "at"))
            if at is not None:
                boundary_times.append(at)
    if boundary_times:
        cycle_start = max(boundary_times)

    # Current-cycle resolved timestamp (strictly >= cycle_start if available).
    curr_resolved: datetime | None = None
    c_res = _utc_naive(_get(complaint, "resolved_at"))
    if c_res is not None and (cycle_start is None or c_res >= cycle_start):
        curr_resolved = c_res
    else:
        res_times = [
            at for h in (status_history or [])
            if _get(h, "new") == "Resolved" and (at := _utc_naive(_get(h, "at"))) is not None
            and (cycle_start is None or at >= cycle_start)
        ]
        if res_times:
            curr_resolved = max(res_times)

    return cycle_number, cycle_start, curr_resolved


def _role_of(uid, user_roles_map: dict | None) -> str | None:
    if uid is None or not isinstance(user_roles_map, dict) or uid not in user_roles_map:
        return None
    val = user_roles_map[uid]
    if isinstance(val, str):
        return val
    if isinstance(val, dict) and isinstance(val.get("role"), str):
        return val["role"]
    return None


def _extract_understanding_signals(complaint) -> dict:
    cat = _get(complaint, "category") or "other"
    sub = _get(complaint, "subcategory") or "general"
    asset = None
    symptoms: list[str] = []
    secondary_issues: list[dict] = []
    trace = _get(complaint, "ai_trace")
    if isinstance(trace, list):
        for step in trace:
            if not isinstance(step, dict):
                continue
            out = step.get("out") or {}
            if not isinstance(out, dict):
                continue
            if step.get("agent") == "understanding":
                if isinstance(out.get("affected_asset"), str):
                    asset = out["affected_asset"]
                symptoms = [str(s) for s in (out.get("symptoms") or []) if isinstance(s, str)]
            elif step.get("agent") == "classify":
                secondary_issues = [
                    d for d in (out.get("secondary_issues") or [])
                    if isinstance(d, dict) and isinstance(d.get("category"), str)
                ]
    return {
        "category": cat,
        "subcategory": sub,
        "affected_asset": asset,
        "symptoms": symptoms,
        "secondary_issues": secondary_issues,
    }


def assess_evidence(
    complaint,
    evidence_rows: list | None = None,
    cycle_start_at: datetime | None = None,
    reused_sha_elsewhere: bool = False,
    dispositions: list | None = None,
    dhash_threshold: int = _DEFAULT_DHASH_THRESHOLD,
) -> dict:
    """Component 1: Evidence Assessment Agent (artifacts, freshness, integrity flags, timing truth).

    Never treats server received_at as capture time, device GPS as verified location,
    advisory flags as confirmed fraud, or visual similarity as proof of fraud/failed repair.
    Never exposes raw paths, coordinates, or SHA-256 values.
    """
    rows = list(evidence_rows or [])
    start_dt = _utc_naive(cycle_start_at) or _utc_naive(_get(complaint, "created_at"))

    has_citizen = False
    has_inspection = False
    has_before = False
    fresh_after_rows: list[dict] = []
    all_after_rows: list[dict] = []
    baseline_rows: list = []
    before_times: list[datetime] = []
    before_or_citizen_hashes: set[str] = set()
    active_flags: list[str] = []
    advisory_flags: list[str] = []
    missing_metadata = False

    for e in rows:
        kind = _get(e, "kind")
        uid = _get(e, "user_id")
        rec_at = _utc_naive(_get(e, "received_at"))
        raw_flags = _get(e, "flags")
        exif_meta = _get(e, "exif_meta")
        raw_advisory = exif_meta.get("advisory_flags") if isinstance(exif_meta, dict) else None
        sha = _get(e, "sha256")
        sha_str = sha if isinstance(sha, str) and sha else None

        if rec_at is None or (raw_flags is not None and not isinstance(raw_flags, list)):
            missing_metadata = True

        if kind == "citizen":
            has_citizen = True
            baseline_rows.append(e)
            if sha_str:
                before_or_citizen_hashes.add(sha_str)
        elif kind == "inspection":
            has_inspection = True
        elif kind == "before":
            has_before = True
            baseline_rows.append(e)
            if rec_at is not None:
                before_times.append(rec_at)
            if sha_str:
                before_or_citizen_hashes.add(sha_str)
        elif kind == "after":
            all_after_rows.append(e)
            # Only staff-uploaded (non-citizen) photos received after cycle start count as fresh after proof.
            is_fresh = uid is not None and rec_at is not None and (start_dt is None or rec_at > start_dt)
            if is_fresh:
                fresh_after_rows.append(e)
                if isinstance(raw_flags, list):
                    for fl in raw_flags:
                        if isinstance(fl, str) and fl in _KNOWN_EVIDENCE_FLAGS:
                            active_flags.append(fl)
                if isinstance(raw_advisory, list):
                    for fl in raw_advisory:
                        if isinstance(fl, str) and fl in _KNOWN_EVIDENCE_FLAGS:
                            advisory_flags.append(fl)
                            active_flags.append(fl)

    # Check intra-complaint exact reuse & advisory perceptual before/after similarity (dHash only; zero file access).
    intra_duplicate_reuse = False
    after_before_baseline = False
    min_before = min(before_times) if before_times else None
    threshold = dhash_threshold if (isinstance(dhash_threshold, int) and not isinstance(dhash_threshold, bool) and 0 <= dhash_threshold <= 20) else _DEFAULT_DHASH_THRESHOLD
    comparable_pairs = 0
    ba_matches: list[dict] = []

    for e in fresh_after_rows:
        sha = _get(e, "sha256")
        if isinstance(sha, str) and sha and sha in before_or_citizen_hashes:
            intra_duplicate_reuse = True
        rec_at = _utc_naive(_get(e, "received_at"))
        if min_before is not None and rec_at is not None and rec_at < min_before:
            after_before_baseline = True
        after_dhash = _get(e, "dhash")
        if isinstance(after_dhash, str) and len(after_dhash) == 16 and _is_dhash_informative(e):
            for base in baseline_rows:
                base_sha = _get(base, "sha256")
                if isinstance(sha, str) and isinstance(base_sha, str) and sha and sha == base_sha:
                    continue  # exact reuse already tracked via intra_duplicate_reuse
                base_dhash = _get(base, "dhash")
                if isinstance(base_dhash, str) and len(base_dhash) == 16 and _is_dhash_informative(base):
                    dist = _hamming_distance(after_dhash, base_dhash)
                    if dist is not None:
                        comparable_pairs += 1
                        if dist <= threshold:
                            pair_kind = "before_after" if _get(base, "kind") == "before" else "citizen_after"
                            ba_matches.append({
                                "pair_kind": pair_kind,
                                "hamming_distance": dist,
                                "threshold": threshold,
                                "advisory_only": True,
                            })

    active_flags = list(dict.fromkeys(active_flags))
    advisory_flags = list(dict.fromkeys(advisory_flags))
    if missing_metadata:
        active_flags.append("missing_metadata")

    near_identical_ba = len(ba_matches) > 0
    disp_summary = _summarize_dispositions(rows, dispositions)

    has_fresh_after = len(fresh_after_rows) > 0
    has_device_timestamp = any(_get(e, "captured_at") is not None for e in fresh_after_rows)
    has_device_gps = any(_get(e, "latitude") is not None and _get(e, "longitude") is not None for e in fresh_after_rows)

    # Check if only exif_missing is present: missing EXIF is informational only and must NEVER
    # downgrade completeness or imply fraud (many cameras/browsers strip EXIF).
    blocking_flags = [f for f in active_flags if f != "exif_missing"]
    if not has_fresh_after:
        status = "insufficient"
    elif (
        not has_before
        or blocking_flags
        or intra_duplicate_reuse
        or reused_sha_elsewhere
        or after_before_baseline
        or near_identical_ba
        or disp_summary["has_escalated_suspicious"]
        or disp_summary["has_needs_reinspection"]
    ):
        status = "partial"
    else:
        status = "complete"

    return {
        "status": status,
        "has_citizen_photo": has_citizen,
        "has_inspection_photo": has_inspection,
        "has_before_photo": has_before,
        "has_fresh_after_photo": has_fresh_after,
        "after_photo_count": len(fresh_after_rows),
        "historical_after_photo_count": len(all_after_rows),
        "active_flags": active_flags,
        "advisory_flags": advisory_flags,
        "advisory_flags_are_confirmed_fraud": False,
        "duplicate_reuse_detected": bool(reused_sha_elsewhere or intra_duplicate_reuse),
        "reused_sha_elsewhere": bool(reused_sha_elsewhere),
        "intra_duplicate_reuse": intra_duplicate_reuse,
        "after_received_before_baseline": after_before_baseline,
        "before_after_comparison": {
            "comparable_pairs": comparable_pairs,
            "near_identical_before_after": near_identical_ba,
            "matches": ba_matches,
            "advisory_only": True,
            "interpretation": "visual_similarity_does_not_prove_fraud_or_failed_repair",
        },
        "disposition_summary": disp_summary,
        "has_device_reported_timestamp": has_device_timestamp,
        "has_device_reported_gps": has_device_gps,
        "timing_note": "server_received_at_is_upload_receipt_only",
        "gps_trust": "unverified_device_reported",
        "limitations": [
            "photo_alone_does_not_prove_resolution",
            "server_receipt_time_does_not_prove_capture_time",
            "device_gps_is_unverified_client_metadata",
            "exif_can_be_edited_not_cryptographic_proof",
            "missing_exif_is_not_fraud",
            "advisory_flags_are_not_confirmed_fraud",
            "similarity_alone_does_not_prove_repair",
            "visual_similarity_does_not_prove_fraud_or_failed_repair",
            "no_visual_content_verification_offline",
        ],
    }


def compare_claim_to_complaint(
    complaint,
    progress_reports: list | None = None,
    cycle_start_at: datetime | None = None,
) -> dict:
    """Component 2: Complaint-to-Resolution Comparison Agent (offline multilingual scope check).

    Compares original complaint signals against current-cycle progress reports.
    Never echoes raw complaint or report text; strips prompt-injection directives.
    """
    sig = _extract_understanding_signals(complaint)
    cat = sig["category"]
    start_dt = _utc_naive(cycle_start_at)

    # Filter to current-cycle progress reports when cycle_start_at is provided.
    curr_reports = []
    for r in (progress_reports or []):
        if _get(r, "kind") != "progress":
            continue
        at = _utc_naive(_get(r, "at"))
        if start_dt is not None and at is not None and at < start_dt:
            continue
        txt = _get(r, "text")
        if isinstance(txt, str) and txt.strip():
            curr_reports.append(txt.strip())

    if not curr_reports:
        return {
            "status": "not_submitted",
            "source": "offline_rules",
            "category": cat,
            "subcategory": sig["subcategory"],
            "addressed_signals": [],
            "unaddressed_signals": [],
            "secondary_categories_unaddressed": [d["category"] for d in sig["secondary_issues"] if d.get("category") != cat],
            "generic_report_detected": False,
            "wrong_domain_categories": [],
            "inference_note": "heuristic_text_comparison_only",
        }

    combined_raw = " ".join(curr_reports)
    combined_safe = _strip_prompt_injections(combined_raw)
    norm = normalize_for_classification(combined_safe)
    compact_len = len(norm.replace(" ", ""))

    # Detect domain matches in officer report text.
    matched_by_cat: dict[str, list[str]] = {}
    for dcat, entries in _COMPILED_DOMAIN_TERMS.items():
        hits = [raw_t for raw_t, pat in entries if pat.search(norm)]
        if hits:
            matched_by_cat[dcat] = hits

    own_hits = matched_by_cat.get(cat, [])
    other_cats = [k for k in matched_by_cat.keys() if k != cat and k != "other"]

    # Check if report is purely generic / boilerplate or too terse after stripping prompt injections.
    is_generic = (norm in _GENERIC_EXACT) or (compact_len < 15 and not own_hits)

    # Check secondary issues from intake/classify trace.
    secondary_cats = list(dict.fromkeys(
        d["category"] for d in sig["secondary_issues"]
        if isinstance(d.get("category"), str) and d["category"] not in (cat, "other")
    ))
    unaddressed_secondary = [sc for sc in secondary_cats if sc not in matched_by_cat]

    addressed: list[str] = []
    unaddressed: list[str] = []
    if cat in _COMPILED_DOMAIN_TERMS:
        if own_hits:
            addressed.append(cat)
        else:
            unaddressed.append(cat)
    for sc in secondary_cats:
        if sc in matched_by_cat:
            addressed.append(sc)
        else:
            unaddressed.append(sc)

    if cat in _COMPILED_DOMAIN_TERMS and not own_hits and other_cats:
        status = "mismatch"
    elif is_generic:
        status = "weak_or_generic"
    elif cat in _COMPILED_DOMAIN_TERMS and not own_hits:
        status = "weak_or_generic"
    elif unaddressed_secondary:
        status = "partial"
    else:
        status = "consistent"

    return {
        "status": status,
        "source": "offline_rules",
        "category": cat,
        "subcategory": sig["subcategory"],
        "addressed_signals": list(dict.fromkeys(addressed)),
        "unaddressed_signals": list(dict.fromkeys(unaddressed)),
        "secondary_categories_unaddressed": unaddressed_secondary,
        "generic_report_detected": bool(is_generic),
        "wrong_domain_categories": other_cats if status == "mismatch" else [],
        "inference_note": "heuristic_text_comparison_only",
    }


def analyze_verification(
    complaint,
    reports: list | None = None,
    evidence_rows: list | None = None,
    status_history: list | None = None,
    user_roles_map: dict | None = None,
    historical_officer_ids: list | set | None = None,
    cycle_start_at: datetime | None = None,
) -> dict:
    """Component 3: Independent Verification Analysis Agent (separation of duties & inspection coverage).

    Checks current officer, ALL historical assignees, and ALL before/after evidence uploaders.
    Unknown or missing reviewer identities fail closed (`separation_of_duties_ok=False`).
    """
    if _is_unreviewed_sensitive(complaint):
        return {
            "status": "blocked_human_review",
            "separation_of_duties_ok": False,
            "unknown_identity_detected": False,
            "conflict_codes": ["pending_admin_human_review"],
            "has_independent_inspection_report": False,
            "has_independent_inspection_photo": False,
            "current_cycle_approved": False,
            "current_cycle_rejected": False,
            "rejection_count_total": 0,
            "verifier_quality": None,
            "admin_override_present": False,
            "human_review_gate": "pending_admin_review",
        }

    start_dt = _utc_naive(cycle_start_at)
    roles = user_roles_map if isinstance(user_roles_map, dict) else {}

    # Build complete officer/uploader exclusion set (current + historical + evidence uploaders).
    officer_side_ids: set[int] = set()
    curr_officer = _get(complaint, "officer_id")
    if isinstance(curr_officer, int) and not isinstance(curr_officer, bool):
        officer_side_ids.add(curr_officer)
    for hid in (historical_officer_ids or ()):
        if isinstance(hid, int) and not isinstance(hid, bool):
            officer_side_ids.add(hid)
    # Also harvest any login_id referenced in StatusHistory Assigned transitions when metadata maps login_id -> id.
    login_to_uid: dict[str, int] = {}
    for uid, meta in roles.items():
        if isinstance(meta, dict) and isinstance(meta.get("login_id"), str):
            login_to_uid[meta["login_id"].upper()] = uid
    for h in (status_history or []):
        if _get(h, "new") == "Assigned":
            reason = _get(h, "reason")
            if isinstance(reason, str) and reason.strip().upper() in login_to_uid:
                officer_side_ids.add(login_to_uid[reason.strip().upper()])
    for e in (evidence_rows or []):
        if _get(e, "kind") in ("before", "after"):
            uid = _get(e, "user_id")
            if isinstance(uid, int) and not isinstance(uid, bool):
                officer_side_ids.add(uid)

    insp_reports = [r for r in (reports or []) if _get(r, "kind") == "inspection"]
    review_reports = [r for r in (reports or []) if _get(r, "kind") == "review"]
    decision_reports = [r for r in (reports or []) if _get(r, "kind") == "decision"]

    has_ind_insp_report = any(
        (uid := _get(r, "user_id")) is not None
        and _role_of(uid, roles) == "verifier"
        and uid not in officer_side_ids
        for r in insp_reports
    )
    has_ind_insp_photo = any(
        _get(e, "kind") == "inspection"
        and (uid := _get(e, "user_id")) is not None
        and _role_of(uid, roles) == "verifier"
        and uid not in officer_side_ids
        for e in (evidence_rows or [])
    )

    conflict_codes: list[str] = []
    separation_ok = True
    unknown_identity = False
    rejection_total = 0
    latest_curr_review_result: str | None = None
    latest_approval_at: datetime | None = None

    ordered_reviews = sorted(
        enumerate(review_reports),
        key=lambda pair: (_utc_naive(_get(pair[1], "at")) or datetime.min, pair[0]),
    )
    for _, r in ordered_reviews:
        uid = _get(r, "user_id")
        res = _get(r, "result")
        at = _utc_naive(_get(r, "at"))
        in_curr = start_dt is None or at is None or at >= start_dt
        if res == "rejected":
            rejection_total += 1
            if in_curr:
                latest_curr_review_result = "rejected"
        elif res == "approved":
            if at is not None and (latest_approval_at is None or at >= latest_approval_at):
                latest_approval_at = at
            if in_curr:
                latest_curr_review_result = "approved"

        # Strict separation of duties & identity fail-closed check on every review action.
        role_val = _role_of(uid, roles)
        if uid is None or role_val is None:
            separation_ok = False
            unknown_identity = True
            conflict_codes.append("unknown_reviewer_identity")
        elif role_val != "verifier":
            separation_ok = False
            conflict_codes.append("non_verifier_review")
        elif uid in officer_side_ids:
            separation_ok = False
            conflict_codes.append("self_verification_violation")

    # Chronological resolution: newer verifier rejection overrides older approval in the same cycle.
    curr_approved = latest_curr_review_result == "approved"
    curr_rejected = latest_curr_review_result == "rejected"

    # Detect Admin return_rework / reinspect after verifier approval (chronological, cycle-aware).
    admin_return_count = 0
    for h in sorted(
        enumerate(status_history or []),
        key=lambda pair: (_utc_naive(_get(pair[1], "at")) or datetime.min, pair[0]),
    ):
        item = h[1]
        if _get(item, "previous") == "Pending Admin Approval" and _get(item, "new") in ("In Progress", "Pending Verification"):
            admin_return_count += 1
    if admin_return_count == 0 and latest_approval_at is not None:
        for r in decision_reports:
            if _get(r, "result") in ("return_rework", "reinspect"):
                d_at = _utc_naive(_get(r, "at"))
                if d_at is not None and d_at >= latest_approval_at:
                    admin_return_count += 1

    # Admin override detection (accept decision moving complaint to Verified without verifier genuine report).
    admin_override = any(_get(r, "result") == "accept" for r in decision_reports)
    if not admin_override and _get(complaint, "verification_result") == "genuine" and not has_ind_insp_report:
        if any(_get(h, "new") == "Verified" and _role_of(login_to_uid.get(str(_get(h, "actor") or "").upper()), roles) == "admin" for h in (status_history or [])):
            admin_override = True

    c_status = _get(complaint, "status") or ""
    raw_q = _get(complaint, "quality")
    verifier_quality = raw_q if _is_valid_rating(raw_q) and c_status in ("Resolved", "Pending Admin Approval") else None

    if not separation_ok and review_reports:
        v_status = "self_verification_violation"
    elif c_status == "Disputed":
        v_status = "disputed"
    elif curr_rejected and c_status == "In Progress":
        v_status = "rejected_by_verifier"
    elif curr_approved and c_status == "Pending Admin Approval":
        v_status = "verifier_approved_pending_admin"
    elif curr_approved and c_status == "Resolved":
        v_status = "verified_with_admin_override" if admin_override else "verified_independent"
    else:
        v_status = "pending_review"

    human_gate = "completed" if (_get(complaint, "sensitive") and _get(complaint, "human_reviewed") is True) else "not_required"
    return {
        "status": v_status,
        "separation_of_duties_ok": separation_ok,
        "unknown_identity_detected": unknown_identity,
        "conflict_codes": list(dict.fromkeys(conflict_codes)),
        "has_independent_inspection_report": has_ind_insp_report,
        "has_independent_inspection_photo": has_ind_insp_photo,
        "current_cycle_approved": curr_approved,
        "current_cycle_rejected": curr_rejected,
        "rejection_count_total": rejection_total,
        "multiple_verifier_rejections": rejection_total >= 2,
        "admin_return_count": admin_return_count,
        "verifier_approved_then_admin_returned": admin_return_count > 0,
        "verifier_quality": verifier_quality,
        "admin_override_present": admin_override,
        "human_review_gate": human_gate,
    }


def analyze_citizen_signals(
    complaint,
    feedback_row=None,
    reopen_reports: list | None = None,
    complaint_links: list | None = None,
    pattern_summary: dict | None = None,
    current_cycle_resolved_at: datetime | None = None,
) -> dict:
    """Component 4: Citizen Feedback & Reopening Analysis Agent (cycle-aware, privacy-safe).

    Distinguishes historical reopens from active current-cycle reopens and post-resolution recurrences.
    Never exposes raw reopen reasons, feedback comments, or peer-officer references/titles.
    """
    hist_reopens = int(_get(complaint, "reopen_count") or 0)
    c_status = _get(complaint, "status") or ""
    curr_res_dt = _utc_naive(current_cycle_resolved_at)

    # Current-cycle reopened only if currently Reopened OR a reopen report occurred after current resolution.
    curr_cycle_reopened = c_status == "Reopened"
    if not curr_cycle_reopened and curr_res_dt is not None:
        for r in (reopen_reports or []):
            if _get(r, "kind") != "reopen":
                continue
            at = _utc_naive(_get(r, "at"))
            if at is not None and at >= curr_res_dt:
                curr_cycle_reopened = True
                break

    rating_raw = _get(feedback_row, "rating") if feedback_row is not None else None
    rating = rating_raw if _is_valid_rating(rating_raw) else None
    if rating is not None:
        fb_status = "positive" if rating >= 4 else "neutral" if rating == 3 else "negative"
    elif hist_reopens > 0:
        fb_status = "unavailable_lost_on_reopen"
    else:
        fb_status = "not_received"

    is_recurrence = bool(_get(complaint, "recurrence_of") is not None or _get(complaint, "relation_type") == "recurrence")
    active_dups = sum(1 for lnk in (complaint_links or []) if _get(lnk, "link_type") == "duplicate")

    safe_pattern = None
    if isinstance(pattern_summary, dict):
        safe_pattern = {
            "complaint_count": int(pattern_summary.get("complaint_count") or 0),
            "recurred_after_resolution_count": int(pattern_summary.get("recurred_after_resolution_count") or 0),
            "reopen_count": int(pattern_summary.get("reopen_count") or 0),
            "sla_breach_count": int(pattern_summary.get("sla_breach_count") or 0),
            "risk_level": str(pattern_summary.get("risk_level") or "low"),
            "estimate_type": "historical_heuristic",
        }

    return {
        "feedback_status": fb_status,
        "rating": rating,
        "historical_reopen_count": hist_reopens,
        "current_cycle_reopened": curr_cycle_reopened,
        "is_post_resolution_recurrence": is_recurrence,
        "active_duplicate_count": active_dups,
        "pattern_context": safe_pattern,
    }


def _add_contradiction(target: list[dict], code: str, severity: str, source_tags: list[str]) -> None:
    if any(x["code"] == code for x in target):
        return
    target.append({
        "code": code,
        "severity": severity,
        "source_tags": list(source_tags),
        "message_key": f"truth.c.{code}",
    })


def evaluate_resolution(
    complaint,
    evidence_rows: list | None = None,
    reports: list | None = None,
    status_history: list | None = None,
    feedback_row=None,
    user_roles_map: dict | None = None,
    historical_officer_ids: list | set | None = None,
    complaint_links: list | None = None,
    pattern_summary: dict | None = None,
    reused_sha_elsewhere: bool = False,
    assessed_at: datetime | None = None,
    dispositions: list | None = None,
    dhash_threshold: int = _DEFAULT_DHASH_THRESHOLD,
) -> dict:
    """Component 5: Final Truth Assessment Engine (advisory-only, cycle-aware synthesis).

    Never modifies complaint status, quality, resolved_at, visibility, or human_reviewed.
    """
    ts = _utc_naive(assessed_at) or datetime.now(timezone.utc).replace(tzinfo=None)
    cid = _get(complaint, "id")
    ref = f"GRV-{1000 + cid}" if isinstance(cid, int) and not isinstance(cid, bool) else None
    cycle_number, cycle_start_at, curr_res_at = _cycle_metadata(complaint, status_history, reports)

    # Mandatory human-review short-circuit for unreviewed sensitive complaints.
    if _is_unreviewed_sensitive(complaint):
        return {
            "ref": ref,
            "cycle_number": cycle_number,
            "assessed_at": ts.isoformat(),
            "assessment_status": "blocked_human_review",
            "basis_level": "low",
            "basis_type": BASIS_TYPE,
            "recommended_action_key": "truth.a.complete_human_review",
            "human_decision_required": True,
            "auto_action_taken": False,
            "evidence_completeness": None,
            "resolution_consistency": None,
            "verification_status": {
                "status": "blocked_human_review",
                "human_review_gate": "pending_admin_review",
                "separation_of_duties_ok": False,
            },
            "citizen_feedback_status": None,
            "contradictions": [],
            "epistemic_breakdown": {
                "verified_facts": ["sensitive_human_review_pending"],
                "reported_claims": [],
                "inferences": [],
                "missing_evidence": ["admin_human_review_required"],
            },
            "limitations": list(_UNVERIFIED_LIMITATIONS),
        }

    ev = assess_evidence(
        complaint,
        evidence_rows,
        cycle_start_at=cycle_start_at,
        reused_sha_elsewhere=reused_sha_elsewhere,
        dispositions=dispositions,
        dhash_threshold=dhash_threshold,
    )
    cmp_res = compare_claim_to_complaint(complaint, reports, cycle_start_at=cycle_start_at)
    ver = analyze_verification(
        complaint,
        reports=reports,
        evidence_rows=evidence_rows,
        status_history=status_history,
        user_roles_map=user_roles_map,
        historical_officer_ids=historical_officer_ids,
        cycle_start_at=cycle_start_at,
    )
    cit = analyze_citizen_signals(
        complaint,
        feedback_row=feedback_row,
        reopen_reports=reports,
        complaint_links=complaint_links,
        pattern_summary=pattern_summary,
        current_cycle_resolved_at=curr_res_at,
    )

    contradictions: list[dict] = []
    verified_facts: list[str] = []
    reported_claims: list[str] = []
    inferences: list[str] = []
    missing_evidence: list[str] = []

    # Option A awareness: evaluate approved-resolution contradictions while Pending Admin Approval
    # so Main Admin sees risks BEFORE finalizing Resolved.
    curr_approved = ver["status"] in (
        "verified_independent",
        "verified_with_admin_override",
        "verifier_approved_pending_admin",
    )
    severe_flags = [f for f in ev["active_flags"] if f in ("gps_mismatch", "clock_mismatch", "near_duplicate_photo", "exif_gps_mismatch", "exif_software_edited", "exif_time_mismatch")]
    minor_flags = [f for f in ev["active_flags"] if f in ("low_gps_accuracy", "gps_missing", "no_complaint_gps", "missing_metadata", "exif_missing")]
    pat_recurred = (cit["pattern_context"] or {}).get("recurred_after_resolution_count", 0)
    disp = ev["disposition_summary"]

    # HIGH contradictions (current-cycle integrity / outcome conflicts).
    if not ver["separation_of_duties_ok"] and ver["status"] == "self_verification_violation":
        code = "unknown_reviewer_identity" if ver["unknown_identity_detected"] else "self_verification_violation"
        _add_contradiction(contradictions, code, "high", ["verification"])
    if ev["duplicate_reuse_detected"]:
        _add_contradiction(contradictions, "duplicate_evidence_reuse", "high", ["evidence"])
    if disp["has_escalated_suspicious"]:
        _add_contradiction(contradictions, "evidence_escalated_suspicious", "high", ["evidence", "human_review"])
    if cmp_res["status"] == "mismatch":
        _add_contradiction(contradictions, "resolution_scope_mismatch", "high", ["complaint", "progress_report"])
    if curr_approved and cit["feedback_status"] == "negative":
        _add_contradiction(contradictions, "approved_with_negative_feedback", "high", ["verification", "feedback"])
    if curr_approved and ver["verifier_quality"] is not None and ver["verifier_quality"] >= 4 and cit["rating"] is not None and cit["rating"] <= 2:
        _add_contradiction(contradictions, "verifier_high_vs_citizen_low", "high", ["verification", "feedback"])
    if curr_approved and severe_flags:
        _add_contradiction(contradictions, "evidence_conflict_on_approved_resolution", "high", ["evidence", "verification"])
    if cit["current_cycle_reopened"] and ver["current_cycle_approved"]:
        _add_contradiction(contradictions, "current_cycle_approved_then_reopened", "high", ["verification", "reopen"])

    # MEDIUM contradictions / warnings (including historical reopen context — never automatic HIGH!).
    if cit["historical_reopen_count"] > 0 and not cit["current_cycle_reopened"]:
        _add_contradiction(contradictions, "historical_reopen_context", "medium", ["history"])
    if not curr_approved and severe_flags:
        _add_contradiction(contradictions, "evidence_flags_pending_review", "medium", ["evidence"])
    if disp["has_needs_reinspection"]:
        _add_contradiction(contradictions, "evidence_marked_needs_reinspection", "medium", ["evidence", "human_review"])
    if ev["before_after_comparison"]["near_identical_before_after"]:
        _add_contradiction(contradictions, "near_identical_before_after", "medium", ["evidence"])
    if ver["multiple_verifier_rejections"]:
        _add_contradiction(contradictions, "multiple_verifier_rejections", "medium", ["verification", "history"])
    if ver["verifier_approved_then_admin_returned"]:
        _add_contradiction(contradictions, "verifier_approved_then_admin_returned", "medium", ["verification", "admin_decision"])
    if curr_approved and not ev["has_before_photo"] and not ev["has_inspection_photo"]:
        _add_contradiction(contradictions, "approved_without_baseline_or_inspection_photo", "medium", ["evidence", "verification"])
    if cmp_res["generic_report_detected"] and (cit["is_post_resolution_recurrence"] or pat_recurred >= 1):
        _add_contradiction(contradictions, "generic_report_on_recurring_issue", "medium", ["progress_report", "civic_memory"])
    if cmp_res["secondary_categories_unaddressed"]:
        _add_contradiction(contradictions, "unaddressed_secondary_issues", "medium", ["complaint", "progress_report"])
    if ver["admin_override_present"] and not ver["has_independent_inspection_report"]:
        _add_contradiction(contradictions, "admin_override_without_inspection", "medium", ["admin_decision"])
    if ev["after_received_before_baseline"]:
        _add_contradiction(contradictions, "after_received_before_baseline", "medium", ["evidence"])

    # LOW warnings / informational limitations.
    if not ev["has_before_photo"]:
        _add_contradiction(contradictions, "missing_before_photo", "low", ["evidence"])
    for mf in minor_flags:
        _add_contradiction(contradictions, mf, "low", ["evidence"])
    if cmp_res["generic_report_detected"] and not (cit["is_post_resolution_recurrence"] or pat_recurred >= 1):
        _add_contradiction(contradictions, "generic_report_weak", "low", ["progress_report"])
    if cit["feedback_status"] == "unavailable_lost_on_reopen":
        _add_contradiction(contradictions, "feedback_lost_on_reopen", "low", ["feedback", "reopen"])
    if curr_approved and cit["feedback_status"] == "not_received":
        _add_contradiction(contradictions, "missing_citizen_feedback", "low", ["feedback"])

    # Epistemic breakdown.
    if ev["has_fresh_after_photo"]:
        verified_facts.append("fresh_after_photo_received_by_server")
    if ev["has_before_photo"]:
        verified_facts.append("baseline_before_photo_present")
    if ver["has_independent_inspection_report"]:
        verified_facts.append("independent_inspection_report_present")
    if ver["has_independent_inspection_photo"]:
        verified_facts.append("independent_inspection_photo_present")
    if ver["separation_of_duties_ok"] and ver["status"] in ("verified_independent", "verified_with_admin_override", "verifier_approved_pending_admin"):
        verified_facts.append("separation_of_duties_confirmed")
    if disp["cleared_count"] > 0:
        verified_facts.append("evidence_flag_cleared_preserve_history")

    if ev["has_device_reported_timestamp"]:
        reported_claims.append("device_captured_at_unverified")
    if ev["has_device_reported_gps"]:
        reported_claims.append("device_gps_unverified")
    if cmp_res["status"] != "not_submitted":
        reported_claims.append("officer_progress_report")
    if cit["rating"] is not None:
        reported_claims.append("citizen_feedback_rating")
    if cit["historical_reopen_count"] > 0:
        reported_claims.append("citizen_reopen_history")

    inferences.append(f"offline_text_consistency_{cmp_res['status']}")
    if cit["is_post_resolution_recurrence"]:
        inferences.append("linked_post_resolution_recurrence")

    if not ev["has_fresh_after_photo"]:
        missing_evidence.append("fresh_after_photo_missing")
    if not ev["has_before_photo"]:
        missing_evidence.append("before_photo_missing")
    if not ev["has_inspection_photo"]:
        missing_evidence.append("independent_inspection_photo_missing")
    if cmp_res["status"] == "not_submitted":
        missing_evidence.append("officer_work_report_missing")
    if cit["feedback_status"] in ("not_received", "unavailable_lost_on_reopen"):
        missing_evidence.append("citizen_feedback_unavailable")

    has_high = any(x["severity"] == "high" for x in contradictions)
    has_medium = any(x["severity"] == "medium" for x in contradictions)

    if has_high:
        overall = "contradictory_needs_review"
    elif not ev["has_fresh_after_photo"] or cmp_res["status"] == "not_submitted":
        overall = "insufficient_evidence"
    elif has_medium or cmp_res["status"] in ("weak_or_generic", "partial") or bool(severe_flags):
        overall = "partially_supported"
    elif curr_approved and ver["status"] == "verified_independent" and ver["separation_of_duties_ok"]:
        overall = "supported_verified"
    else:
        overall = "supported_pending_verification"

    # Qualitative evidence basis level (never a calibrated percentage!).
    basis_points = 0
    if ev["has_fresh_after_photo"]:
        basis_points += 1
    if ev["has_before_photo"]:
        basis_points += 1
    if ver["has_independent_inspection_report"] or ver["has_independent_inspection_photo"]:
        basis_points += 1
    if cit["rating"] is not None:
        basis_points += 1
    if cmp_res["status"] == "consistent":
        basis_points += 1
    basis_level = "high" if basis_points >= 4 else "medium" if basis_points >= 2 else "low"

    # Recommended next action (advisory only).
    if overall == "contradictory_needs_review":
        if not ver["separation_of_duties_ok"] or ev["duplicate_reuse_detected"]:
            action = "truth.a.escalate_to_admin"
        else:
            action = "truth.a.independent_field_reinspection"
    elif not ev["has_fresh_after_photo"]:
        action = "truth.a.request_fresh_evidence"
    elif cmp_res["status"] in ("not_submitted", "weak_or_generic"):
        action = "truth.a.request_detailed_work_report"
    elif overall == "partially_supported":
        action = "truth.a.independent_field_reinspection"
    elif overall == "supported_pending_verification":
        action = "truth.a.await_verifier_review"
    elif cit["feedback_status"] == "not_received":
        action = "truth.a.await_citizen_feedback"
    else:
        action = "truth.a.no_action_needed"

    return {
        "ref": ref,
        "cycle_number": cycle_number,
        "assessed_at": ts.isoformat(),
        "assessment_status": overall,
        "basis_level": basis_level,
        "basis_type": BASIS_TYPE,
        "recommended_action_key": action,
        "human_decision_required": overall != "supported_verified",
        "auto_action_taken": False,
        "evidence_completeness": ev,
        "resolution_consistency": cmp_res,
        "verification_status": ver,
        "citizen_feedback_status": cit,
        "contradictions": contradictions,
        "epistemic_breakdown": {
            "verified_facts": verified_facts,
            "reported_claims": reported_claims,
            "inferences": inferences,
            "missing_evidence": missing_evidence,
        },
        "limitations": list(_UNVERIFIED_LIMITATIONS),
    }


_HARD_FAILURE_CONTRADICTIONS = frozenset({
    "duplicate_evidence_reuse",
    "resolution_scope_mismatch",
})

_GPS_WARNING_CODES = frozenset({"low_gps_accuracy", "gps_missing", "no_complaint_gps", "gps_mismatch", "exif_gps_mismatch"})
_TIMESTAMP_WARNING_CODES = frozenset({"clock_mismatch", "exif_time_mismatch", "after_received_before_baseline"})
_EXIF_WARNING_CODES = frozenset({"exif_missing", "exif_software_edited"})
_NEAR_DUP_WARNING_CODES = frozenset({"near_duplicate_photo", "near_identical_before_after"})


def build_ai_verification_outcome(truth_result: dict, *, complaint_sensitive: bool = False) -> dict:
    """Derive a structured AI-first verification assessment purely from evaluate_resolution().

    Strictly separates:
    - Hard failures (auto-return non-sensitive complaints to Officer rework)
    - Soft warnings (forward to Main Admin flagged as ai_needs_human_review)
    - Clean assessment (forward to Main Admin as ai_recommended_approve)

    Never approves or resolves a complaint, never treats device-reported GPS as
    independently verified, and never claims metadata proves physical presence.
    """
    ev = truth_result.get("evidence_completeness") or {}
    cmp_res = truth_result.get("resolution_consistency") or {}
    overall = str(truth_result.get("assessment_status") or "insufficient_evidence")
    basis_level = str(truth_result.get("basis_level") or "low")
    raw_contradictions = [c for c in (truth_result.get("contradictions") or []) if isinstance(c, dict)]
    codes = [str(c.get("code")) for c in raw_contradictions if c.get("code")]
    code_set = set(codes)

    hard_failures: list[str] = []
    if not ev.get("has_fresh_after_photo"):
        hard_failures.append("missing_fresh_after_photo")
    if cmp_res.get("status") == "not_submitted" or bool(cmp_res.get("generic_report_detected")):
        hard_failures.append("empty_or_generic_report")
    if ev.get("duplicate_reuse_detected") or "duplicate_evidence_reuse" in code_set:
        hard_failures.append("duplicate_evidence_reuse")
    if cmp_res.get("status") == "mismatch" or "resolution_scope_mismatch" in code_set:
        hard_failures.append("resolution_scope_mismatch")
    hard_failures = list(dict.fromkeys(hard_failures))

    soft_warnings: list[str] = []
    if code_set & _GPS_WARNING_CODES:
        soft_warnings.extend(sorted(code_set & _GPS_WARNING_CODES))
    if code_set & _TIMESTAMP_WARNING_CODES:
        soft_warnings.extend(sorted(code_set & _TIMESTAMP_WARNING_CODES))
    if code_set & _EXIF_WARNING_CODES:
        soft_warnings.extend(sorted(code_set & _EXIF_WARNING_CODES))
    if code_set & _NEAR_DUP_WARNING_CODES:
        soft_warnings.extend(sorted(code_set & _NEAR_DUP_WARNING_CODES))
    if not ev.get("has_before_photo"):
        soft_warnings.append("missing_before_photo")
    if cmp_res.get("status") in ("partial", "weak_or_generic") and "empty_or_generic_report" not in hard_failures:
        soft_warnings.append(f"resolution_consistency_{cmp_res.get('status')}")
    if "unaddressed_secondary_issues" in code_set:
        soft_warnings.append("unaddressed_secondary_issues")
    if "evidence_escalated_suspicious" in code_set:
        soft_warnings.append("evidence_escalated_suspicious")
    if "evidence_marked_needs_reinspection" in code_set:
        soft_warnings.append("evidence_marked_needs_reinspection")
    if basis_level == "low":
        soft_warnings.append("low_confidence_basis")
    if overall == "contradictory_needs_review" and not (code_set & _HARD_FAILURE_CONTRADICTIONS):
        soft_warnings.append("unresolved_contradiction")
    if overall == "partially_supported" and not soft_warnings:
        soft_warnings.append("partially_supported_evidence")
    soft_warnings = list(dict.fromkeys(soft_warnings))

    if complaint_sensitive:
        verdict = "human_verification_required"
        summary = "Sensitive complaint: AI analysis is supporting only; mandatory human verification required."
    elif hard_failures:
        verdict = "ai_rejected_rework"
        summary = f"AI verification returned submission for rework: {', '.join(hard_failures)}."
    elif soft_warnings:
        verdict = "ai_needs_human_review"
        summary = f"AI verification forwarded to Admin with warnings: {', '.join(soft_warnings)}."
    else:
        verdict = "ai_recommended_approve"
        summary = "AI verification found consistent evidence with no hard failures or warnings. Ready for Admin final decision."

    gps_status = "warn" if (code_set & _GPS_WARNING_CODES) else ("unverified_metadata" if ev.get("has_device_reported_gps") else "unavailable")
    ts_status = "warn" if (code_set & _TIMESTAMP_WARNING_CODES) else ("unverified_metadata" if ev.get("has_device_reported_timestamp") else "unavailable")
    img_status = "warn" if (code_set & (_EXIF_WARNING_CODES | _NEAR_DUP_WARNING_CODES)) else "ok"

    checks = [
        {"key": "fresh_after_photo", "status": "pass" if ev.get("has_fresh_after_photo") else "fail"},
        {"key": "before_photo", "status": "pass" if ev.get("has_before_photo") else "warn"},
        {
            "key": "resolution_consistency",
            "status": (
                "fail" if ("empty_or_generic_report" in hard_failures or "resolution_scope_mismatch" in hard_failures)
                else "warn" if cmp_res.get("status") in ("partial", "weak_or_generic")
                else "pass"
            ),
        },
        {"key": "duplicate_evidence", "status": "fail" if "duplicate_evidence_reuse" in hard_failures else "pass"},
        {"key": "gps_metadata", "status": "warn" if gps_status in ("warn", "unavailable") else "info", "note": "device_reported_unverified"},
        {"key": "timestamp_metadata", "status": "warn" if ts_status in ("warn", "unavailable") else "info", "note": "client_timestamp_unverified"},
        {"key": "image_metadata", "status": "warn" if img_status == "warn" else "info", "note": "metadata_does_not_prove_presence"},
    ]

    return {
        "verdict": verdict,
        "summary": summary,
        "verified_by": "ai_truth_engine",
        "assessment_status": overall,
        "basis_level": basis_level,
        "basis_type": BASIS_TYPE,
        "hard_failures": hard_failures,
        "soft_warnings": soft_warnings,
        "contradiction_codes": codes,
        "missing_evidence": list((truth_result.get("epistemic_breakdown") or {}).get("missing_evidence") or []),
        "checks": checks,
        "requires_human_review": bool(complaint_sensitive or verdict in ("ai_needs_human_review", "ai_rejected_rework")),
        "can_auto_resolve": False,
        "gps_verified": False,
        "physical_presence_proven": False,
        "limitations": list(_UNVERIFIED_LIMITATIONS),
    }
