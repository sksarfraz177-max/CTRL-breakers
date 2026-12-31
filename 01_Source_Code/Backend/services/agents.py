"""LangGraph pipeline: intake, language, classify, safety, duplicate, routing, SLA.

Classification is keyword based so it works offline. When GEMINI_API_KEY is set,
Gemini refines it. Nothing here decides that a complaint is false or resolved.
"""
import hashlib
import json
import math
import re
import threading
from collections import Counter
from typing import TypedDict

from datetime import datetime, timezone
from langgraph.graph import END, StateGraph

from catalog import (
    CATEGORIES,
    COMPILED_CATEGORIES,
    CONTEXT_RULES,
    NEGATED_TERM_PATTERNS,
    SUBCATEGORY_PRIORITY,
    SUPPRESSED_GENERIC_PATTERNS,
    URGENT,
    compile_term_pattern,
    is_sensitive,
    normalize_for_classification,
)
from services import ai, classifier_nlp, understanding


class State(TypedDict, total=False):
    text: str
    area: str
    language: str
    history: list  # [(id, category, area, text)]
    category: str
    subcategory: str
    department: str
    urgency: str
    sensitive: bool
    llm_sensitive: bool
    llm_failed: bool
    sla_hours: int
    duplicates: list
    missing: list
    confidence: float
    confidence_type: str
    uncertain: bool
    multiple_issues: bool
    detected_issues: list
    secondary_issues: list
    source: str
    top_candidates: list
    matched_terms: list
    context_rules: list
    reason: str
    offline_classification: dict
    title: str
    language_hint: str
    manual_location: dict
    clarification_answer: str
    asked_questions: list
    overrides: dict
    effective_sla_map: dict
    effective_dept_map: dict
    policy_doc: dict
    understanding: dict
    trace: list


def _step(s: State, agent: str, **out):
    return {**out, "trace": s.get("trace", []) + [{"agent": agent, "out": out}]}


def intake(s: State):
    raw = s.get("text")
    text = " ".join(raw.split()) if isinstance(raw, str) else ""
    return _step(s, "intake", text=text)


def language(s: State):
    t = s["text"]
    hint = s.get("language_hint")
    if re.search(r"[\u0900-\u097F]", t):
        refined = ai._refine_devanagari_language(t, None)
        lang = refined if refined in ("hi", "mr") else "hi"
    else:
        detected, _ = ai.detect_languages_in_text(t, None)
        has_mr_r = bool(ai._ROMAN_MARATHI_RE.search(t))
        has_hi_r = bool(ai._ROMAN_HINDI_RE.search(t))
        if has_mr_r and not has_hi_r:
            lang = "mr"
        elif has_hi_r and not has_mr_r:
            lang = "hi"
        elif has_mr_r and has_hi_r:
            mr_count = len(ai._ROMAN_MARATHI_RE.findall(t))
            hi_count = len(ai._ROMAN_HINDI_RE.findall(t))
            lang = "mr" if mr_count >= hi_count else "hi"
        elif "en" in detected:
            lang = "en"
        elif hint in ("en", "hi", "mr"):
            lang = hint
        else:
            lang = "en"
    return _step(s, "language", language=lang)


def _extract_policy_taxonomy(policy_doc: dict | None) -> dict[str, list[str]]:
    if not isinstance(policy_doc, dict) or not isinstance(policy_doc.get("categories"), dict):
        return {c: list(i["subs"]) for c, i in CATEGORIES.items()}
    out: dict[str, list[str]] = {}
    for cat, info in policy_doc["categories"].items():
        if not isinstance(cat, str) or not cat.strip() or not isinstance(info, dict):
            continue
        if info.get("enabled", True) is False:
            continue
        subs_raw = info.get("subcategories") if isinstance(info.get("subcategories"), dict) else {}
        subs = [sk for sk, sv in subs_raw.items() if isinstance(sk, str) and sk.strip() and isinstance(sv, dict) and sv.get("enabled", True) is not False]
        out[cat] = subs or ["general"]
    if "other" not in out:
        out["other"] = ["general"]
    return out


_POLICY_CACHE_LOCK = threading.Lock()
_POLICY_COMPILED_CACHE: dict[str, tuple[dict[str, dict], set[tuple[str, str]]]] = {}
_POLICY_CACHE_MAX = 16


def _compile_policy_categories(policy_doc: dict | None) -> tuple[dict[str, dict], set[tuple[str, str]]]:
    """Compile enabled categories/keywords strictly via literal escaped patterns (no raw regex).

    Uses a bounded, deterministic SHA-256 keyed cache so unchanged published policies
    avoid recompiling every regex on each /api/ai/understand preview call.
    """
    if not isinstance(policy_doc, dict) or not isinstance(policy_doc.get("categories"), dict):
        enabled_pairs = {(c, s) for c, i in CATEGORIES.items() for s in i["subs"]}
        return COMPILED_CATEGORIES, enabled_pairs

    try:
        cache_key = hashlib.sha256(
            json.dumps(policy_doc["categories"], sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    except (TypeError, ValueError):
        cache_key = ""

    if cache_key:
        with _POLICY_CACHE_LOCK:
            hit = _POLICY_COMPILED_CACHE.get(cache_key)
            if hit is not None:
                return hit

    compiled: dict[str, dict] = {}
    enabled_pairs: set[tuple[str, str]] = set()
    for cat, info in policy_doc["categories"].items():
        if not isinstance(cat, str) or not cat.strip() or cat == "other" or not isinstance(info, dict):
            continue
        if info.get("enabled", True) is False:
            continue
        raw_words = info.get("generic_keywords")
        words: list[tuple[str, re.Pattern]] = []
        if isinstance(raw_words, list):
            for w in dict.fromkeys(x for x in raw_words if isinstance(x, str)):
                if normalize_for_classification(w):
                    words.append((w, compile_term_pattern(w)))
        subs_out: dict[str, list[tuple[str, re.Pattern, int]]] = {}
        raw_subs = info.get("subcategories")
        if isinstance(raw_subs, dict):
            for sub, s_info in raw_subs.items():
                if not isinstance(sub, str) or not sub.strip() or not isinstance(s_info, dict):
                    continue
                if s_info.get("enabled", True) is False:
                    continue
                enabled_pairs.add((cat, sub))
                kws = s_info.get("keywords")
                entries: list[tuple[str, re.Pattern, int]] = []
                if isinstance(kws, list):
                    for k in dict.fromkeys(x for x in kws if isinstance(x, str)):
                        norm_k = normalize_for_classification(k)
                        if norm_k:
                            entries.append((k, compile_term_pattern(k), len(norm_k.split())))
                subs_out[sub] = entries
        if not subs_out:
            subs_out["general"] = []
            enabled_pairs.add((cat, "general"))
        compiled[cat] = {"words": words, "subs": subs_out}
    result = (compiled, enabled_pairs)
    if cache_key:
        with _POLICY_CACHE_LOCK:
            if len(_POLICY_COMPILED_CACHE) >= _POLICY_CACHE_MAX:
                _POLICY_COMPILED_CACHE.pop(next(iter(_POLICY_COMPILED_CACHE)))
            _POLICY_COMPILED_CACHE[cache_key] = result
    return result


def _valid_llm_classification(llm, taxonomy: dict[str, list[str]] | None = None) -> bool:
    if not isinstance(llm, dict):
        return False
    cat = llm.get("category")
    sub = llm.get("subcategory")
    sens = llm.get("sensitive")
    allowed = taxonomy if taxonomy is not None else {c: list(i["subs"]) for c, i in CATEGORIES.items()}
    return (
        isinstance(cat, str)
        and cat in allowed
        and isinstance(sub, str)
        and sub in allowed[cat]
        and isinstance(sens, bool)
    )


def _mask_negated_terms(norm: str) -> str:
    """Remove explicit problem denials for offline classification only (never for is_sensitive)."""
    out = norm
    for pat in NEGATED_TERM_PATTERNS:
        out = pat.sub(" ", out)
    return " ".join(out.split())


def _offline_classify(raw_text: str, policy_doc: dict | None = None) -> dict:
    """Linear-time word-, phrase-, and context-aware multilingual offline classifier.

    - Uses separate compiled must/must_not patterns (O(N), zero .* lookahead backtracking).
    - Masks explicit problem denials (e.g. 'no garbage', 'not a pothole') before term matching.
    - Consumes matched phrase spans per subcategory so phrases + constituent words don't triple-count.
    - Detects multiple distinct civic issues and preserves secondary issues in metadata.
    - Prioritizes electrical safety hazards over non-safety co-occurring complaints.
    - When policy_doc is provided, layers enabled custom/modified policy categories and keywords
      using escaped literal matching (never compiling user strings as regexes).
    - Marks confidence explicitly heuristic_uncalibrated and caps it on ambiguous/multi-issue cases.
    """
    norm = normalize_for_classification(raw_text)
    if not norm:
        return {
            "category": "other",
            "subcategory": "general",
            "confidence": 0.0,
            "confidence_type": "heuristic_uncalibrated",
            "uncertain": True,
            "multiple_issues": False,
            "detected_issues": [],
            "secondary_issues": [],
            "source": "offline_rules",
            "top_candidates": [],
            "matched_terms": [],
            "context_rules": [],
            "reason": "empty_text",
        }

    match_text = _mask_negated_terms(norm)

    compiled_cats, enabled_pairs = _compile_policy_categories(policy_doc)
    exact_tokens, by_first_tokens, stem_tokens = classifier_nlp.build_token_index(match_text)

    # Evaluate linear-time context rules AND compositional multilingual intent rules once.
    context_deltas: dict[tuple[str, str], float] = {}
    fired_rules: list[str] = []
    for rule_name, must_pats, must_not_pats, deltas in CONTEXT_RULES:
        if all(p.search(match_text) for p in must_pats) and not any(p.search(match_text) for p in must_not_pats):
            fired_rules.append(rule_name)
            for key, delta in deltas.items():
                if key in enabled_pairs:
                    context_deltas[key] = context_deltas.get(key, 0.0) + delta

    intent_deltas, intent_rules = classifier_nlp.evaluate_compositional_intents(match_text, enabled_pairs)
    for key, delta in intent_deltas.items():
        # Combine without double-stacking: keep the stronger directional signal for each (cat, sub).
        if key not in context_deltas:
            context_deltas[key] = delta
        elif delta > 0 and context_deltas[key] >= 0:
            context_deltas[key] = max(context_deltas[key], delta)
        elif delta < 0 and context_deltas[key] <= 0:
            context_deltas[key] = min(context_deltas[key], delta)
        else:
            context_deltas[key] = context_deltas[key] + delta
    fired_rules.extend(r for r in intent_rules if r not in fired_rules)

    cat_candidates = []
    for cat, compiled in compiled_cats.items():
        if cat == "other":
            continue
        matched_words: list[str] = []
        word_score = 0.0
        for raw_w, pat in compiled["words"]:
            exact_hit = bool(pat.search(match_text))
            fuzzy_hit = False
            if not exact_hit:
                norm_w = normalize_for_classification(raw_w)
                if norm_w.isascii() and " " not in norm_w and len(norm_w) >= 5:
                    fuzzy_hit = classifier_nlp.match_fuzzy_term_in_tokens(norm_w, exact_tokens, by_first_tokens, stem_tokens)
            if not exact_hit and not fuzzy_hit:
                continue
            sup_pat = SUPPRESSED_GENERIC_PATTERNS.get((cat, raw_w.lower()))
            if exact_hit and sup_pat is not None:
                stripped = sup_pat.sub(" ", match_text)
                if not pat.search(stripped):
                    continue
            matched_words.append(raw_w)
            word_score += 1.0 if exact_hit else 0.85
        word_score = min(word_score, 2.0)

        sub_scores = []
        for sub_name, term_entries in compiled["subs"].items():
            matched_keys: list[str] = []
            key_score = 0.0
            phrase_hits = 0
            # Longest phrases first; skip single/shorter terms fully contained in an already matched span.
            consumed_spans: list[tuple[int, int]] = []
            ordered_entries = sorted(term_entries, key=lambda e: (-e[2], -len(e[0])))
            for raw_k, pat, n_tokens in ordered_entries:
                m = pat.search(match_text)
                if m:
                    span = m.span()
                    if any(s <= span[0] and span[1] <= e for s, e in consumed_spans):
                        continue
                    consumed_spans.append(span)
                    matched_keys.append(raw_k)
                    if n_tokens >= 2:
                        phrase_hits += 1
                        key_score += 3.0
                    else:
                        key_score += 2.0
                elif n_tokens == 1:
                    norm_k = normalize_for_classification(raw_k)
                    if norm_k.isascii() and len(norm_k) >= 5 and classifier_nlp.match_fuzzy_term_in_tokens(norm_k, exact_tokens, by_first_tokens, stem_tokens):
                        if raw_k not in matched_keys:
                            matched_keys.append(raw_k)
                            key_score += 1.75
            ctx_delta = context_deltas.get((cat, sub_name), 0.0)
            sub_total = max(0.0, key_score + ctx_delta)
            sub_scores.append((
                sub_total,
                phrase_hits,
                key_score,
                SUBCATEGORY_PRIORITY.get(sub_name, 0),
                sub_name,
                matched_keys,
            ))

        best_sub = max(sub_scores, key=lambda item: (item[0], item[1], item[2], item[3]))
        best_sub_score, best_phrases, best_key_score, best_prio, best_sub_name, best_keys = best_sub
        extra_sub = min(1.0, sum(s[0] for s in sub_scores if s[4] != best_sub_name) * 0.15)
        cat_total = round(best_sub_score + word_score + extra_sub, 3)

        if best_sub_score > 0.0:
            chosen_sub = best_sub_name
            has_sub_evidence = True
        elif word_score > 0.0:
            chosen_sub = "general"
            has_sub_evidence = False
        else:
            continue

        all_matched = list(dict.fromkeys(best_keys + matched_words))
        cat_candidates.append({
            "category": cat,
            "subcategory": chosen_sub,
            "score": cat_total,
            "sub_score": round(best_sub_score, 3),
            "key_score": round(best_key_score, 3),
            "phrase_hits": best_phrases,
            "has_sub_evidence": has_sub_evidence,
            "priority": best_prio,
            "matched_terms": all_matched[:8],
        })

    if not cat_candidates:
        return {
            "category": "other",
            "subcategory": "general",
            "confidence": 0.0,
            "confidence_type": "heuristic_uncalibrated",
            "uncertain": True,
            "multiple_issues": False,
            "detected_issues": [],
            "secondary_issues": [],
            "source": "offline_rules",
            "top_candidates": [],
            "matched_terms": [],
            "context_rules": fired_rules,
            "reason": "insufficient_evidence",
        }

    cat_candidates.sort(
        key=lambda item: (item["score"], item["phrase_hits"], item["sub_score"], int(item["has_sub_evidence"])),
        reverse=True,
    )
    detected_issues = [
        {"category": c["category"], "subcategory": c["subcategory"], "score": c["score"]}
        for c in cat_candidates
        if c["has_sub_evidence"] and c["sub_score"] >= 2.0
    ]
    multiple_issues = len(detected_issues) >= 2
    top_candidates = [
        {"category": c["category"], "subcategory": c["subcategory"], "score": c["score"]}
        for c in cat_candidates[:3]
    ]

    # Safety-first routing: an active electrical hazard takes priority over non-safety co-occurring issues.
    hazard_cand = next(
        (c for c in cat_candidates if c["category"] == "electricity" and c["subcategory"] == "hazard" and c["has_sub_evidence"] and c["key_score"] >= 2.0),
        None,
    )
    if hazard_cand is not None:
        secondary = [d for d in detected_issues if not (d["category"] == "electricity" and d["subcategory"] == "hazard")]
        other_scores = [c["score"] for c in cat_candidates if c is not hazard_cand]
        runner_score = max(other_scores) if other_scores else 0.0
        strength = min(hazard_cand["score"] / 5.0, 1.0)
        margin = max(0.0, (hazard_cand["score"] - runner_score) / max(hazard_cand["score"], 1.0))
        conf = round(min(0.85 if secondary else 0.98, max(0.45 if secondary else 0.0, strength * (0.45 + 0.55 * margin))), 2)
        if secondary:
            conf = min(conf, 0.70)
        return {
            "category": "electricity",
            "subcategory": "hazard",
            "confidence": conf,
            "confidence_type": "heuristic_uncalibrated",
            "uncertain": False,
            "multiple_issues": bool(secondary),
            "detected_issues": detected_issues,
            "secondary_issues": secondary,
            "source": "offline_rules",
            "top_candidates": top_candidates,
            "matched_terms": hazard_cand["matched_terms"],
            "context_rules": fired_rules,
            "reason": "safety_hazard_priority" if secondary else "matched",
        }

    top = cat_candidates[0]
    runner = cat_candidates[1] if len(cat_candidates) > 1 else None
    runner_score = runner["score"] if runner is not None else 0.0
    score_gap = top["score"] - runner_score

    # Genuine unresolved tie between two categories -> uncertain other/general.
    if (
        runner is not None
        and abs(score_gap) < 1e-6
        and top["phrase_hits"] == runner["phrase_hits"]
        and abs(top["sub_score"] - runner["sub_score"]) < 1e-6
    ):
        return {
            "category": "other",
            "subcategory": "general",
            "confidence": 0.25,
            "confidence_type": "heuristic_uncalibrated",
            "uncertain": True,
            "multiple_issues": multiple_issues,
            "detected_issues": detected_issues,
            "secondary_issues": detected_issues,
            "source": "offline_rules",
            "top_candidates": top_candidates,
            "matched_terms": top["matched_terms"],
            "context_rules": fired_rules,
            "reason": "ambiguous_tie",
        }

    # Multiple distinct non-hazard civic issues with close evidence -> flag uncertain and keep all issues.
    if multiple_issues and score_gap <= 2.5:
        if score_gap <= 1.25:
            return {
                "category": "other",
                "subcategory": "general",
                "confidence": 0.30,
                "confidence_type": "heuristic_uncalibrated",
                "uncertain": True,
                "multiple_issues": True,
                "detected_issues": detected_issues,
                "secondary_issues": detected_issues,
                "source": "offline_rules",
                "top_candidates": top_candidates,
                "matched_terms": top["matched_terms"],
                "context_rules": fired_rules,
                "reason": "multiple_issues_ambiguous",
            }
        strength = min(top["score"] / 5.0, 1.0)
        margin = score_gap / max(top["score"], 1.0)
        confidence = round(min(0.45, max(0.25, strength * (0.4 + 0.6 * margin))), 2)
        secondary = [d for d in detected_issues if d["category"] != top["category"]]
        return {
            "category": top["category"],
            "subcategory": top["subcategory"],
            "confidence": confidence,
            "confidence_type": "heuristic_uncalibrated",
            "uncertain": True,
            "multiple_issues": True,
            "detected_issues": detected_issues,
            "secondary_issues": secondary,
            "source": "offline_rules",
            "top_candidates": top_candidates,
            "matched_terms": top["matched_terms"],
            "context_rules": fired_rules,
            "reason": "multiple_issues_review_recommended",
        }

    strength = min(top["score"] / 5.0, 1.0)
    margin = score_gap / max(top["score"], 1.0)
    confidence = round(min(0.98, max(0.0, strength * (0.4 + 0.6 * margin))), 2)
    secondary = [d for d in detected_issues if d["category"] != top["category"]]
    if multiple_issues:
        # Even when one issue dominates, cap confidence because another civic issue is present.
        confidence = min(confidence, 0.70)

    uncertain = (not top["has_sub_evidence"]) or top["score"] < 1.5 or confidence < 0.35
    reason = (
        "category_only_no_subcategory_match" if not top["has_sub_evidence"]
        else "low_confidence" if uncertain
        else "matched_with_secondary_issues" if multiple_issues
        else "matched"
    )
    if not top["has_sub_evidence"]:
        confidence = min(confidence, 0.35)

    return {
        "category": top["category"],
        "subcategory": top["subcategory"],
        "confidence": confidence,
        "confidence_type": "heuristic_uncalibrated",
        "uncertain": uncertain,
        "multiple_issues": multiple_issues,
        "detected_issues": detected_issues,
        "secondary_issues": secondary,
        "source": "offline_rules",
        "top_candidates": top_candidates,
        "matched_terms": top["matched_terms"],
        "context_rules": fired_rules,
        "reason": reason,
    }


def classify(s: State):
    clarify = " ".join((s.get("clarification_answer") or "").split())
    raw_text = s.get("text") or ""
    if clarify and normalize_for_classification(clarify) not in normalize_for_classification(raw_text):
        cls_text = f"{raw_text} {clarify}".strip()
    else:
        cls_text = raw_text
    policy_doc = s.get("policy_doc")
    effective_taxonomy = _extract_policy_taxonomy(policy_doc) if policy_doc else None
    off = _offline_classify(cls_text, policy_doc=policy_doc)
    offline_snapshot = {
        "category": off["category"],
        "subcategory": off["subcategory"],
        "confidence": off["confidence"],
        "confidence_type": off["confidence_type"],
        "uncertain": off["uncertain"],
        "reason": off["reason"],
    }
    best = off["category"]
    sub = off["subcategory"]
    confidence = off["confidence"]
    confidence_type = off["confidence_type"]
    uncertain = off["uncertain"]
    multiple_issues = off["multiple_issues"]
    detected_issues = off["detected_issues"]
    secondary_issues = off["secondary_issues"]
    matched_terms = off["matched_terms"]
    context_rules = off["context_rules"]
    source = off["source"]
    reason = off["reason"]
    llm_sensitive = False
    llm_failed = False

    if ai.enabled():
        llm_tax = effective_taxonomy if effective_taxonomy is not None else {c: list(i["subs"]) for c, i in CATEGORIES.items()}
        try:
            llm = ai.classify(cls_text, llm_tax)
        except Exception:
            llm = None
        if _valid_llm_classification(llm, taxonomy=llm_tax):
            best, sub = llm["category"], llm["subcategory"]
            confidence = 0.9
            confidence_type = "llm_default_uncalibrated"
            uncertain = False
            source = "gemini"
            reason = "llm_classified"
            matched_terms = []
            context_rules = []
            llm_sensitive = llm["sensitive"]
        else:
            llm_failed = True
            source = "offline_fallback"
            reason = f"llm_failed_{reason}"

    return _step(
        s,
        "classify",
        category=best,
        subcategory=sub,
        confidence=confidence,
        confidence_type=confidence_type,
        department=(s.get("effective_dept_map") or {}).get(best, CATEGORIES.get(best, CATEGORIES["other"])["dept"]),
        llm_sensitive=llm_sensitive,
        llm_failed=llm_failed,
        uncertain=uncertain,
        multiple_issues=multiple_issues,
        detected_issues=detected_issues,
        secondary_issues=secondary_issues,
        source=source,
        top_candidates=off["top_candidates"],
        matched_terms=matched_terms,
        context_rules=context_rules,
        reason=reason,
        offline_classification=offline_snapshot,
    )


def safety(s: State):
    text = s.get("text") or ""
    area = (s.get("area") or "").strip()
    t = text.lower()
    policy_doc = s.get("policy_doc")
    keyword_sensitive = is_sensitive(text)
    if not keyword_sensitive and isinstance(policy_doc, dict):
        extras = policy_doc.get("extra_sensitive_keywords")
        if isinstance(extras, list) and extras:
            norm_text = normalize_for_classification(text)
            keyword_sensitive = any(
                compile_term_pattern(kw).search(norm_text)
                for kw in extras
                if isinstance(kw, str) and normalize_for_classification(kw)
            )
    # Mandatory human review applies only when existing sensitive-case safeguards trigger.
    # Gemini failure (llm_failed=True) falls back to offline rules and must NOT auto-flag as sensitive.
    sensitive = bool(
        s.get("sensitive", False)
        or keyword_sensitive
        or s.get("llm_sensitive", False)
    )
    urgent_terms = list(URGENT)
    if isinstance(policy_doc, dict) and isinstance(policy_doc.get("urgent_keywords"), list):
        urgent_terms.extend(
            kw.strip().lower()
            for kw in policy_doc["urgent_keywords"]
            if isinstance(kw, str) and kw.strip()
        )
    urgency = "high" if sensitive or any(w in t for w in urgent_terms) else "medium"
    title = text[:80] + ("…" if len(text) > 80 else "")
    missing = [f for f, ok in (("area", len(area) >= 2), ("details", len(text.strip()) >= 30)) if not ok]
    return _step(s, "safety", sensitive=sensitive, urgency=urgency, title=title, missing=missing)


def understanding_step(s: State):
    text = s.get("text") or ""
    manual_loc = dict(s.get("manual_location") or {})
    if s.get("area") and not manual_loc.get("area"):
        manual_loc["area"] = s["area"]
    clarification_answer = s.get("clarification_answer") or ""
    overrides = dict(s.get("overrides") or {})

    llm_out = None
    llm_u_failed = False
    # Never send sensitive complaint text to an external LLM for understanding enrichment,
    # and skip a second doomed HTTP call if classify() already failed (llm_failed=True).
    if ai.enabled() and not s.get("sensitive", False) and not s.get("llm_failed", False):
        try:
            llm_out = ai.understand(
                f"{text} {clarification_answer}".strip(),
                {c: list(i["subs"]) for c, i in CATEGORIES.items()},
            )
            if llm_out is None:
                llm_u_failed = True
        except Exception:
            llm_out = None
            llm_u_failed = True
    elif s.get("llm_failed", False):
        llm_u_failed = True

    cls_snapshot = {
        "category": s.get("category", "other"),
        "subcategory": s.get("subcategory", "general"),
        "confidence": s.get("confidence", 0.0),
        "confidence_type": s.get("confidence_type", "heuristic_uncalibrated"),
        "uncertain": s.get("uncertain", False),
        "reason": s.get("reason", ""),
        "multiple_issues": s.get("multiple_issues", False),
        "detected_issues": s.get("detected_issues", []),
        "secondary_issues": s.get("secondary_issues", []),
    }
    u = understanding.build_understanding(
        original_text=text,
        classification=cls_snapshot,
        detected_lang=s.get("language", "en"),
        manual_location=manual_loc,
        clarification_answer=clarification_answer,
        overrides=overrides,
        sensitive=bool(s.get("sensitive", False)),
        llm_understanding=llm_out,
        llm_understanding_failed=llm_u_failed,
        offline_classification=s.get("offline_classification"),
        display_lang=s.get("language_hint") if s.get("language_hint") in ("en", "hi", "mr") else s.get("language", "en"),
        effective_dept_map=s.get("effective_dept_map"),
        effective_taxonomy=_extract_policy_taxonomy(s.get("policy_doc")) if s.get("policy_doc") else None,
        asked_questions=s.get("asked_questions"),
        severity=s.get("urgency", "medium"),
    )
    # Compact, non-redundant trace entry separate from the original classify trace.
    trace_out = {
        "summary": u["summary"],
        "main_problem": u["main_problem"],
        "affected_asset": u["affected_asset"],
        "symptoms": u["symptoms"],
        "duration": u["duration"],
        "location": u["location"],
        "clarification_answer": u["provided_information"]["clarification_answer"],
        "missing_information": u["missing_information"],
        "clarification_required": u["clarification_required"],
        "disagreements": u["disagreements"],
        "human_review_required": u["human_review_required"],
        "confidence_type": u["confidence_type"],
        "understanding_source": u["understanding_source"],
    }
    # If Gemini understanding flagged sensitive=True, preserve it without ever downgrading.
    final_sensitive = bool(s.get("sensitive", False) or u["sensitive"])
    final_urgency = "high" if final_sensitive else s.get("urgency", "medium")
    return {
        "understanding": u,
        "sensitive": final_sensitive,
        "urgency": final_urgency,
        "trace": s.get("trace", []) + [{"agent": "understanding", "out": trace_out}],
    }


def _grams(text: str) -> Counter:
    t = " ".join(text.lower().split())
    return Counter(t[i:i + 3] for i in range(max(len(t) - 2, 0)))


def similarity(a: str, b: str) -> float:
    x, y = _grams(a), _grams(b)
    norm = math.sqrt(sum(v * v for v in x.values()) * sum(v * v for v in y.values()))
    return sum(v * y[k] for k, v in x.items()) / norm if norm else 0.0


def _recency_boost(created_at, ref_now: datetime) -> float:
    if not isinstance(created_at, datetime):
        return 0.0
    ts = created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at.astimezone(timezone.utc)
    age_days = (ref_now - ts).total_seconds() / 86400.0
    if age_days < -1:
        return 0.0
    if age_days <= 7:
        return 0.10
    if age_days <= 30:
        return 0.05
    return 0.0


def duplicate(s: State):
    area = (s.get("area") or "").strip().lower()
    ref_now = datetime.now(timezone.utc)
    found = []
    for entry in s.get("history", []):
        if len(entry) >= 5:
            cid, cat, other_area, text, created_at = entry[:5]
        else:
            cid, cat, other_area, text = entry[:4]
            created_at = None
        score = (
            similarity(s["text"], text or "")
            + (0.15 if area and area == (other_area or "").strip().lower() else 0.0)
            + _recency_boost(created_at, ref_now)
        )
        if cat == s["category"] and score >= 0.6:
            found.append((score, {"id": cid, "score": round(min(score, 1.0), 2)}))
    top = [item for _, item in sorted(found, key=lambda pair: -pair[0])[:3]]
    return _step(s, "duplicate", duplicates=top)


def routing(s: State):
    sla_map = s.get("effective_sla_map") or {}
    cat = s["category"]
    default_sla = CATEGORIES.get(cat, CATEGORIES["other"])["sla"]
    return _step(s, "routing", sla_hours=sla_map.get(cat, default_sla))


_graph = StateGraph(State)
_nodes = [intake, language, classify, safety, understanding_step, duplicate, routing]
for node in _nodes:
    _graph.add_node(f"{node.__name__}_agent", node)
_graph.set_entry_point("intake_agent")
for a, b in zip(_nodes, _nodes[1:]):
    _graph.add_edge(f"{a.__name__}_agent", f"{b.__name__}_agent")
_graph.add_edge("routing_agent", END)
pipeline = _graph.compile()


def analyze(
    text: str,
    area: str,
    history: list,
    clarification_answer: str = "",
    manual_location: dict | None = None,
    overrides: dict | None = None,
    effective_sla_map: dict | None = None,
    effective_dept_map: dict | None = None,
    policy_doc: dict | None = None,
) -> State:
    payload: dict = {"text": text, "area": area, "history": history}
    if clarification_answer:
        payload["clarification_answer"] = clarification_answer
    if manual_location:
        payload["manual_location"] = manual_location
    if overrides:
        payload["overrides"] = overrides
    if effective_sla_map:
        payload["effective_sla_map"] = effective_sla_map
    if effective_dept_map:
        payload["effective_dept_map"] = effective_dept_map
    if policy_doc:
        payload["policy_doc"] = policy_doc
    return pipeline.invoke(payload)


def understand_complaint(
    text: str,
    area: str = "",
    street: str = "",
    landmark: str = "",
    ward: str = "",
    address: str = "",
    language_hint: str = "en",
    clarification_answer: str = "",
    asked_questions: list[str] | None = None,
    overrides: dict | None = None,
    history: list | None = None,
    effective_sla_map: dict | None = None,
    effective_dept_map: dict | None = None,
    policy_doc: dict | None = None,
) -> dict:
    """Run full LangGraph pipeline and return structured Task 2 complaint understanding."""
    payload: dict = {
        "text": text,
        "area": area,
        "language_hint": language_hint,
        "manual_location": {
            "area": area,
            "street": street,
            "landmark": landmark,
            "ward": ward,
            "exact_address": address,
        },
        "clarification_answer": clarification_answer,
        "asked_questions": list(asked_questions or []),
        "overrides": overrides or {},
        "history": history or [],
    }
    if effective_sla_map:
        payload["effective_sla_map"] = effective_sla_map
    if effective_dept_map:
        payload["effective_dept_map"] = effective_dept_map
    if policy_doc:
        payload["policy_doc"] = policy_doc
    state = pipeline.invoke(payload)
    out = dict(state["understanding"])
    out["sla_hours"] = state.get("sla_hours")
    out["urgency"] = state.get("urgency", out.get("severity", "medium"))
    out["duplicates"] = [{"ref": f"GRV-{1000 + d['id']}", "score": d["score"]} for d in state.get("duplicates", [])]
    return out
