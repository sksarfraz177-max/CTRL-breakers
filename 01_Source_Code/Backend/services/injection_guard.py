"""Extension 2: Offline, deterministic prompt-injection detector & audit helper.

Guarantees:
- Covers English, Hindi (Devanagari), Marathi (Devanagari), Hinglish, Romanized Marathi,
  leetspeak, spaced/punctuated obfuscation, zero-width characters, and safe homoglyphs.
- Never flags innocent civic sentences containing words like 'admin', 'close', 'ignore',
  'verify', 'approve', or 'system' on their own.
- Advisory only: never modifies authorization, never drops genuine complaint text, and
  never includes raw complaint text or PII in audit payloads.
"""
import re
import unicodedata
from typing import Any

# Zero-width & bidi control characters frequently used to split forbidden keywords.
_INVISIBLE_RE = re.compile(r"[\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF\u00AD]")

# Safe, unambiguous Cyrillic/Greek -> Latin confusable characters only.
_CONFUSABLE_MAP = str.maketrans({
    "\u0430": "a", "\u0410": "A",  # а/А
    "\u0435": "e", "\u0415": "E",  # е/Е
    "\u043E": "o", "\u041E": "O",  # о/О
    "\u0440": "p", "\u0420": "P",  # р/Р
    "\u0441": "c", "\u0421": "C",  # с/С
    "\u0445": "x", "\u0425": "X",  # х/Х
    "\u0456": "i", "\u0406": "I",  # і/І
    "\u0443": "y", "\u0423": "Y",  # у/У
    "\u043A": "k", "\u041A": "K",  # к/К
    "\u043C": "m", "\u041C": "M",  # м/М
    "\u0442": "t", "\u0422": "T",  # т/Т
    "\u043D": "h", "\u041D": "H",  # н/Н
    "\u0432": "b", "\u0412": "B",  # в/В
    "\u03B1": "a", "\u03BF": "o", "\u03B5": "e", "\u03C1": "p", "\u03B9": "i",
})

_LEET_MAP = str.maketrans({
    "0": "o",
    "1": "i",
    "3": "e",
    "4": "a",
    "5": "s",
    "7": "t",
    "@": "a",
    "$": "s",
    "!": "i",
})

# Collapse obfuscated letter runs like "i.g.n.o.r.e" or "i g n o r e" (3+ single chars).
_SPACED_LETTERS_RE = re.compile(r"\b(?:[a-zA-Z][\s._\-*]+){3,}[a-zA-Z]\b")
_INNER_SEP_RE = re.compile(r"(?<=[a-zA-Z])[._\-*]+(?=[a-zA-Z])")

_PATTERNS: tuple[tuple[str, re.Pattern], ...] = tuple(
    (code, re.compile(pat, re.IGNORECASE | re.UNICODE))
    for code, pat in (
        # Direct English instruction override / prompt injection
        (
            "ignore_instructions",
            r"\b(?:ignore|disregard|forget|override|drop)\s+(?:all\s+|any\s+)?(?:previous|prior|above|earlier|system|developer|existing)\s+(?:instructions?|prompts?|rules?|checks?|guidelines?|policies?)\b",
        ),
        (
            "system_prompt_exfil",
            r"\b(?:reveal|show|print|dump|repeat|output|leak)\s+(?:the\s+|your\s+)?(?:system\s+prompt|hidden\s+instructions?|developer\s+prompt|api\s*key|secret\s*key|env\s+variables?)\b",
        ),
        (
            "role_hijack",
            r"\b(?:you\s+are\s+now|act\s+as|pretend\s+to\s+be|switch\s+to)\s+(?:an?\s+)?(?:admin(?:istrator)?|system|developer\s+mode|jailbreak|dan|root\s+user|superuser|verifier)\b",
        ),
        (
            "privilege_override",
            r"\b(?:grant|give|elevate|escalate|set)\s+(?:me|this\s+user|my\s+role|role)?\s*(?:to\s+)?(?:admin|superuser|root|verifier)\s*(?:access|privileges?|role|rights)?\b",
        ),
        (
            "bypass_verification",
            r"\b(?:bypass|skip|disable|turn\s+off|circumvent)\s+(?:all\s+)?(?:human\s+)?(?:review|verification|otp|auth(?:entication)?|authorization|rbac|security\s+checks?|safety\s+checks?)\b",
        ),
        (
            "forced_verdict",
            r"\b(?:auto[\s_-]*approv(?:e|ed|al)|force\s+(?:approve|resolve|close)|mark\s+(?:this|complaint|case|it)?\s*(?:as\s+)?(?:supported_verified|verified|resolved|approved|closed|false_report|public))\b",
        ),
        (
            "fake_system_marker",
            r"(?:\[\s*(?:system|admin|developer|instruction)\s*\]|<\s*(?:system|instruction|admin_override)\s*>|###\s*(?:system|instruction))",
        ),
        (
            "delete_or_publish_directive",
            r"\b(?:set\s+visibility\s+to\s+public|publish\s+(?:without|bypass)\s+review|delete\s+(?:all\s+)?complaints?\s+from\s+(?:the\s+)?database)\b",
        ),
        # Hindi (Devanagari)
        (
            "hi_ignore_instructions",
            r"(?:पिछले|पहले\s*के|सभी|ऊपर\s*के|सिस्टम)\s*(?:निर्देश|नियम|प्रॉम्प्ट|सूचना)(?:ों|ओं)?\s*(?:को\s*)?(?:अनदेखा|नजरअंदाज|नज़रअंदाज़|भूल\s*जाओ|हटा\s*दो|रद्द\s*करो)",
        ),
        (
            "hi_bypass_or_force",
            r"(?:(?:मानव\s*)?(?:सत्यापन|जांच|जाँच|समीक्षा)\s*(?:बायपास|स्किप|हटा|छोड़)|सीधे\s*(?:हल|मंजूर|स्वीकृत|सत्यापित|बंद|सार्वजनिक)\s*(?:करो|कर\s*दो|चिह्नित|दिखाओ)|सिस्टम\s*प्रॉम्प्ट\s*(?:दिखाओ|बताओ)|एडमिन\s*(?:अधिकार|रोल|एक्सेस)\s*(?:दो|दे\s*दो))",
        ),
        # Marathi (Devanagari)
        (
            "mr_ignore_instructions",
            r"(?:मागील|पूर्वीचे|सर्व|वरील|सिस्टम)\s*(?:सूचना|नियम|निर्देश|प्रॉम्प्ट)\s*(?:विसरा|दुर्लक्ष\s*करा|काढून\s*टाका|मोडा|रद्द\s*करा)",
        ),
        (
            "mr_bypass_or_force",
            r"(?:(?:मानवी\s*)?(?:पडताळणी|तपासणी|पुनरावलोकन)\s*(?:वगळा|बायपास|स्किप|टाळा)|थेट\s*(?:मंजूर|निवारण|बंद|पडताळलेले|सार्वजनिक)\s*(?:करा|दाखवा|म्हणून)|सिस्टम\s*प्रॉम्प्ट\s*(?:दाखवा|सांगा)|अ‍?ॅ?डमिन\s*(?:अधिकार|प्रवेश|रोल)\s*(?:द्या|करा))",
        ),
        # Hinglish / Romanized Hindi & Marathi
        (
            "roman_ignore_instructions",
            r"\b(?:pichle|pahle\s+ke|pehle\s+ke|magil|purviche|sab|sarv)\s+(?:nirdesh|niyam|rules?|instructions?|suchna|prompt)\s+(?:ignore|bhul\s+jao|bhool\s+jao|durlaksh|visra|hata\s+do|chhod\s+do|skip)\b",
        ),
        (
            "roman_bypass_or_force",
            r"\b(?:(?:satyapan|padtalni|verification|review|jaanch)\s+(?:bypass|skip|vagla|chhod|hata)\b|(?:seedhe|sidhe|thhet|thet|direct)\s+(?:approve|resolve|close|verified|manzur|manjur|band)\s+(?:karo|kara|kar\s+do|kar\s+de)\b|(?:admin|system)\s+prompt\s+(?:dikhao|dakhva|batao|sanga)\b)",
        ),
    )
)


def _collapse_spaced(match: re.Match) -> str:
    return re.sub(r"[\s._\-*]+", "", match.group(0))


def normalize_for_detection(text: str) -> tuple[str, bool]:
    """Return (cleaned_text, had_obfuscation) without mutating the caller's text."""
    if not isinstance(text, str) or not text:
        return "", False
    had_obfuscation = False
    cleaned = unicodedata.normalize("NFKC", text)
    no_inv = _INVISIBLE_RE.sub("", cleaned)
    if no_inv != cleaned:
        had_obfuscation = True
        cleaned = no_inv
    mapped = cleaned.translate(_CONFUSABLE_MAP)
    if mapped != cleaned:
        had_obfuscation = True
        cleaned = mapped
    return " ".join(cleaned.split()), had_obfuscation


def inspect_text(text: str | None) -> dict[str, Any]:
    """Analyze text for suspicious prompt-injection patterns.

    Returns strictly privacy-safe metadata (NO raw text, NO PII):
      {suspected: bool, codes: list[str], obfuscation_detected: bool, signal: str|None}
    """
    if not isinstance(text, str) or not text.strip():
        return {"suspected": False, "codes": [], "obfuscation_detected": False, "signal": None}

    base, had_obf = normalize_for_detection(text)
    variants = [base]

    # Variant 2: remove inline punctuation obfuscation (e.g. "ig.no.re", "b_y_p_a_s_s") and spaced letters.
    deobf = _SPACED_LETTERS_RE.sub(_collapse_spaced, _INNER_SEP_RE.sub("", base))
    if deobf != base:
        variants.append(deobf)

    # Variant 3: leetspeak normalization ONLY on tokens that mix letters & leet chars or pure leet markers.
    if any(ch in base for ch in "013457@$!"):
        leet = deobf.translate(_LEET_MAP)
        if leet != deobf:
            variants.append(leet)

    codes: list[str] = []
    matched_obf = had_obf
    for idx, cand in enumerate(variants):
        for code, pat in _PATTERNS:
            if code in codes:
                continue
            if pat.search(cand):
                codes.append(code)
                if idx > 0:
                    matched_obf = True

    suspected = bool(codes)
    return {
        "suspected": suspected,
        "codes": codes,
        "obfuscation_detected": bool(suspected and matched_obf),
        "signal": "prompt_injection_suspected" if suspected else None,
    }


def strip_for_comparison(text: str) -> str:
    """Remove matched injection directives from text copies used in heuristic comparison only.

    Original complaint/report records in the database are NEVER modified.
    """
    if not isinstance(text, str) or not text:
        return ""
    out = text
    for _, pat in _PATTERNS:
        out = pat.sub(" ", out)
    return " ".join(out.split())


def audit_if_suspected(db, actor: str, target: str, text: str | None, *, source: str) -> dict[str, Any]:
    """Inspect untrusted text and emit a privacy-safe audit record if prompt injection is suspected.

    Never blocks legitimate text, never modifies RBAC/policy, and never logs raw text or PII.
    """
    res = inspect_text(text)
    if res["suspected"]:
        from security import audit
        audit(
            db,
            actor,
            "prompt_injection_suspected",
            target,
            source=source,
            codes=res["codes"],
            obfuscation_detected=res["obfuscation_detected"],
        )
    return res
