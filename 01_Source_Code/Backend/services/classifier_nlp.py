"""Lightweight, zero-dependency, offline NLP helpers for multilingual grievance classification.

Provides:
- Bounded Damerau-Levenshtein (optimal string alignment) fuzzy token matching
  guarded by first-character checks and length thresholds to avoid rhyming false positives.
- Light English morphological stemming and Romanized Hindi/Marathi inflection stripping.
- Devanagari oblique/plural vowel normalization (e.g. नाली <-> नालियों, गली <-> गलियों).
- Linear-time compositional co-occurrence intent rules for non-adjacent multilingual complaints
  (EN, HI, MR, Hinglish, Romanized Marathi, and mixed-language text).

Zero external packages, zero paid APIs, O(N) runtime bounded on adversarial inputs.
"""
import re
from functools import lru_cache

# High-precision non-civic collisions blocked even if within edit distance.
_FUZZY_BLOCKLIST: frozenset[str] = frozenset({
    "morning", "evening", "tomorrow", "yesterday", "today", "broadband", "wireless",
    "abroad", "laptop", "travel", "travelling", "traveling", "schedule", "discussion",
    "daylight", "please", "thanks", "thank", "hello", "sorry", "really", "always",
    "because", "between", "through", "without", "another", "problem", "issue",
    "complaint", "service", "office", "department", "society", "colony", "nagar",
    "garden", "market", "school", "family", "friend", "people", "person", "member",
    "water", "later", "cater", "wafer", "wager", "hater", "taper", "paper",
    "bread", "board", "broad", "world", "words", "works", "house", "hours",
    "small", "smell", "smart", "store", "story", "study", "start", "state",
    "light", "night", "right", "might", "sight", "fight", "tight", "slight",
    "drain", "train", "brain", "grain", "chain", "plain", "stain",
    "power", "tower", "lower", "mower", "slower", "flower",
    "waste", "taste", "paste", "haste", "fast", "last", "past",
    "roads", "reads", "loads", "leads", "heads", "needs",
    "wires", "fires", "tires", "hires", "lines", "mines", "fines", "signs",
    "pipes", "types", "wipes", "rip", "lamps", "camps", "ramps", "stamps",
    "trash", "crash", "flash", "fresh", "brush", "crush",
    "shock", "block", "clock", "stock", "flock", "knock",
    "fault", "vault", "adult", "built", "guilt",
    "crack", "track", "black", "stack", "snack", "pack", "back",
    "flood", "blood", "stood", "wood", "good", "food",
    "clean", "clear", "close", "class", "claim",
    "dirty", "thirty", "birth", "shirt",
    "holes", "homes", "hopes", "holds", "poles", "roles",
    "dengue", "tongue",
    "parks", "marks", "darks", "parts", "cards",
})

# Suffixes stripped safely for Romanized Hindi/Marathi oblique, possessive, or locative forms.
_ROMAN_SUFFIXES: tuple[str, ...] = (
    "achya", "chya", "yat", "var", "madhe", "madhye", "ache", "achi", "acha",
    "pasun", "atun", "ahe", "et", "it",
)

# English inflectional suffixes (light stemming, only when stem stays >= 4 chars).
_EN_SUFFIXES: tuple[str, ...] = (
    "ation", "ment", "ness", "ings", "ing", "ies", "ied", "ers", "es", "ed", "s",
)

# Compact canonical vowel folding for transliterated Indian words (e.g. paani->pani, kachara->kachra).
def fold_roman_vowels(tok: str) -> str:
    if not tok.isascii() or len(tok) < 4:
        return tok
    s = tok.replace("aa", "a").replace("ee", "i").replace("oo", "u")
    s = re.sub(r"(.)\1{2,}", r"\1\1", s)
    return s


def light_stem(tok: str) -> str:
    """Return a conservative stem for English/Romanized inflections without mangling short words."""
    if not tok or not tok.isascii() or len(tok) <= 4:
        return tok
    # Common irregular/morphological forms
    if tok.endswith("ies") and len(tok) > 5:
        return tok[:-3] + "y"
    for suf in _EN_SUFFIXES:
        if tok.endswith(suf) and len(tok) - len(suf) >= 4:
            return tok[:-len(suf)]
    for suf in _ROMAN_SUFFIXES:
        if tok.endswith(suf) and len(tok) - len(suf) >= 4:
            return tok[:-len(suf)]
    return tok


def normalize_deva_oblique(text: str) -> str:
    """Normalize Devanagari long->short matras for oblique plural matching (e.g. नाली <-> नालियों)."""
    return (text or "").replace("ी", "ि").replace("ू", "ु")


@lru_cache(maxsize=4096)
def damerau_levenshtein_bounded(a: str, b: str, max_dist: int) -> int:
    """Optimal string alignment distance with early exit; returns max_dist+1 if exceeded."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return max_dist + 1
    if la == 0:
        return lb
    if lb == 0:
        return la
    prev_prev = list(range(lb + 1))
    prev = [0] * (lb + 1)
    curr = [0] * (lb + 1)
    for i in range(1, la + 1):
        curr[0] = i
        row_min = i
        ai = a[i - 1]
        for j in range(1, lb + 1):
            bj = b[j - 1]
            cost = 0 if ai == bj else 1
            val = min(
                prev[j] + 1,        # deletion
                curr[j - 1] + 1,    # insertion
                prev[j - 1] + cost, # substitution
            )
            if i > 1 and j > 1 and ai == b[j - 2] and a[i - 2] == bj:
                val = min(val, prev_prev[j - 2] + 1)  # adjacent transposition
            curr[j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
        prev_prev, prev, curr = prev, curr, prev_prev
    return prev[lb]


def _first_chars_compatible(a: str, b: str) -> bool:
    if a[0] == b[0]:
        return True
    # Allow adjacent transposition of the first two characters (e.g. "opthole" <-> "pothole").
    return len(a) >= 2 and len(b) >= 2 and a[0] == b[1] and a[1] == b[0]


def is_fuzzy_match(tok: str, term: str) -> bool:
    """Return True if `tok` is a high-confidence typo/inflection variant of single ASCII `term`."""
    if not tok or not term or not tok.isascii() or not term.isascii():
        return False
    if tok == term:
        return True
    if len(term) < 5 or len(tok) < 5:
        return False
    if tok in _FUZZY_BLOCKLIST:
        return False
    if not _first_chars_compatible(tok, term):
        return False
    # Exact vowel-folded or stem equality catches e.g. "kachre"<->"kachra", "pipline"<->"pipeline", "gatarachya"<->"gatar".
    ft, fk = fold_roman_vowels(tok), fold_roman_vowels(term)
    if ft == fk:
        return True
    st, sk = light_stem(ft), light_stem(fk)
    if st == sk and len(st) >= 4:
        return True
    # Prefix stem match for inflected Romanized nouns of length >= 5 (e.g. gatarachya->gatar, rastyache->rast).
    if len(term) >= 5 and len(tok) >= len(term) + 2 and tok.startswith(term):
        rem = tok[len(term):]
        if rem in _ROMAN_SUFFIXES or rem in _EN_SUFFIXES or rem in ("a", "e", "i", "y", "es", "s", "ya", "che", "chi", "cha", "t", "ly"):
            return True
    max_d = 1 if len(term) <= 7 else 2
    if abs(len(ft) - len(fk)) > max_d:
        return False
    if damerau_levenshtein_bounded(ft, fk, max_d) <= max_d:
        return True
    if len(sk) >= 5 and len(st) >= 5 and damerau_levenshtein_bounded(st, sk, 1) <= 1:
        return True
    return False


def build_token_index(norm_text: str) -> tuple[set[str], dict[str, list[str]], set[str]]:
    """Build capped O(N) exact, first-char-bucketed, and stem token sets for fast fuzzy lookup."""
    raw_tokens = norm_text.split()
    exact_set: set[str] = set()
    stem_set: set[str] = set()
    by_first: dict[str, list[str]] = {}
    seen_ascii = 0
    for tok in raw_tokens:
        if tok in exact_set:
            continue
        exact_set.add(tok)
        if tok.isascii():
            seen_ascii += 1
            if seen_ascii <= 250 and len(tok) >= 4:
                ft = fold_roman_vowels(tok)
                st = light_stem(ft)
                stem_set.add(ft)
                stem_set.add(st)
                if len(tok) >= 5:
                    by_first.setdefault(tok[0], []).append(tok)
    return exact_set, by_first, stem_set


def match_fuzzy_term_in_tokens(term: str, exact_set: set[str], by_first: dict[str, list[str]], stem_set: set[str]) -> bool:
    """Fast O(bucket) check whether single ASCII `term` matches any token fuzzily/morphologically."""
    t = term.lower().strip()
    if not t.isascii() or " " in t or len(t) < 5:
        return False
    if t in exact_set:
        return True
    ft = fold_roman_vowels(t)
    if ft in stem_set:
        return True
    st = light_stem(ft)
    if len(st) >= 4 and st in stem_set:
        return True
    # Check primary bucket (same first letter) and swapped-first-char bucket.
    candidates = list(by_first.get(t[0], ()))
    if len(t) >= 2 and t[1] != t[0]:
        for c in by_first.get(t[1], ()):
            if len(c) >= 2 and c[1] == t[0]:
                candidates.append(c)
    for tok in candidates:
        if is_fuzzy_match(tok, t):
            return True
    return False


# ---------------------------------------------------------------------------
# Compositional co-occurrence intent patterns (linear-time, non-adjacent).
# Evaluated on negation-masked text + Devanagari oblique-normalized text.
# ---------------------------------------------------------------------------

def _compile_intent(pattern: str) -> re.Pattern:
    """Compile an intent regex after normalizing Devanagari long->short matras on pattern text."""
    return re.compile(normalize_deva_oblique(pattern), re.IGNORECASE)


_C_DRAIN_ENTITY = _compile_intent(
    r"\b(?:drain(?:age|eg|s)?|dranage|drenage|sewer(?:age|s|ge)?|sewage|sewar|gutter(?:s)?|guter|gatter|guttar|"
    r"manhol(?:e|es)?|gatar\w*|nali\w*|naali\w*|nala\w*|naala\w*|chamber|chambr|sandpani|storm\s*drain)\b|"
    r"गटार|नालि|नाला|नाली|ड्रेनेज|सिवर|सीवर|सीवेज|सांडपाणी"
)
_C_WATER_ENTITY = _compile_intent(
    r"\b(?:water|watar|woter|watre|watr|pani|paani|pipe\w*|piplne|pipline|tap(?:s)?|nal|overhead\s+tank|water\s+line|water\s+supply)\b|"
    r"पाणी|पानी|पाईप|पाइप|नळ|नल"
)
_C_WATER_ABSENCE = _compile_intent(
    r"\b(?:nahi|nahin|no\s+water|no\s+supply|water\s+cut|stopped|dry|shortage|low\s+pressure|thap|band|yet\s+nahi|nahi\s+aa|aa\s+raha\s+nahi|ruk|kami|irregular)\b|"
    r"नहीं|नाही|बंद|ठप|कम|कमी|येत\s+नाही|सूखा|खंडित"
)
_C_WATER_QUALITY = _compile_intent(
    r"\b(?:dirty|muddy|mudy|contaminated|contaminted|polluted|impure|unsafe|smelly|foul|yellow|brown|black|turbid|"
    r"ganda|gandaa|gadhul|ghaan|ghan|dushit|badbu|badbudar|smell)\b|"
    r"दूषित|गंदा|गढूळ|घाण|दुर्गंधी|बदबू|मटमैला|अस्वच्छ"
)
_C_WATER_LEAK = _compile_intent(
    r"\b(?:leak(?:s|ed|ing|age|ege)?|leking|leek(?:ing|age)?|likage|burst|ruptur\w*|drip(?:ping)?|seep(?:age)?|"
    r"galt[io]y?|gal\s+raha|gal\s+rahi|tapak|futl\w*|phutl\w*|phat|footl\w*|beh\s+raha)\b|"
    r"गळत|गळती|गळते|लीक|रिसाव|फुट|फट|टपक|वाया"
)
_C_ROAD_ENTITY = _compile_intent(
    r"\b(?:road(?:s|e)?|rood|highway|street|streat|footpath|footpth|pavement|tarmac|asphalt|flyover|culvert|divider|rasta\w*|rasty\w*|sadak\w*)\b|"
    r"रस्त|रोड|सड़क|सडक|फुटपाथ"
)
_C_POTHOLE_CUE = _compile_intent(
    r"\b(?:pothol\w*|pathol\w*|pot\s*hole\w*|crater\w*|sinkhol\w*|khadd\w*|gadd?h?\w*|big\s+hole|deep\s+hole|huge\s+hole|hole(?:s)?)\b|"
    r"खड्ड|गड्ढ"
)
_C_ROAD_DAMAGE = _compile_intent(
    r"\b(?:damag\w*|brok(?:en|n)|crack(?:s|ed)?|craks|uneven|unpaved|sunken|cav(?:e|ed)|washed\s+away|kharab|kharaab|tutl\w*|toot\w*|dambar|nighun|ukhad)\b|"
    r"खराब|टूट|टूटी|तुट|खच|उखड़"
)
_C_GARBAGE_ENTITY = _compile_intent(
    r"\b(?:garbag\w*|garbge|garbege|garbaje|trash|waste|rubbish|litter\w*|dust\s*bin\w*|debris|kachr\w*|katchr\w*|kachara\w*|kuda\w*|kooda\w*|kachrakundi|kudadan)\b|"
    r"कचरा|कचऱ्या|कचराकुंडी|कूड़ा|कूड़ादान|गंदगी"
)
_C_GARBAGE_CUE = _compile_intent(
    r"\b(?:not\s+collect\w*|not\s+picked|uncollect\w*|colleted|overflow\w*|ovrflow\w*|pile|dher|jama|saachl\w*|sachl\w*|bharun|vahatey|uchal\w*|uchlal\w*|uthay\w*|nahi|badbu|smell|gandagi|foul)\b|"
    r"साच|जमा|उचल|उठा|ढेर|बदबू|ओवरफ्लो|नहीं|नाही|भर"
)
_C_STREETLIGHT_ENTITY = _compile_intent(
    r"\b(?:street\s*(?:light\w*|lite\w*|lamp\w*|bulb\w*|lyt)|streat\s*(?:light\w*|lamp\w*)|streetlite|lamppost|lamp\s*post|road\s*light|pole\s*light|pathdiv\w*|diwa\s*band|dive\s*band)\b|"
    r"पथदिव|स्ट्रीट\s*लाइट|स्ट्रीटलाइट|पोल\s*लाइट|स्ट्रीट\s*लैंप"
)
_C_POLE_LIGHT = _compile_intent(
    r"(?:\b(?:khamba|khambhe|pole|rasta|raste|sadak|galli)\b|खंभ|पोल|रस्त|सड़क|गली).{0,25}(?:\b(?:light|lite|lamp|bulb|batti|diwa|dive)\b|लाइट|लाईट|दिवा|दिवे|बत्ती)"
)
_C_DARK_OR_OFF = _compile_intent(
    r"\b(?:band|off|dark|andhar|andhera|not\s+work\w*|workng|fus(?:ed|z|zed)|brok(?:en|n)|jal\s+nahi|chalu\s+nahi|padli|padle|zala|fail\w*)\b|"
    r"बंद|अंधार|अंधेरा|चालू\s+नाही|जळत\s+नाही|जल\s+नहीं"
)
_C_POWER_ENTITY = _compile_intent(
    r"\b(?:elec?tric\w*|electrk|power|current|voltage|outag\w*|outge|blackout|blakout|powercut|transformer|transfomer|transfarmer|substation|feeder|bijli|vij|batti)\b|"
    r"वीज|बिजली|ट्रान्सफॉर्मर|ट्रांसफॉर्मर|बत्ती"
)
_C_POWER_OUTAGE = _compile_intent(
    r"\b(?:nahi|nahin|cut|outag\w*|outge|blackout|blakout|gul|gayi|gayee|geli|band|trip\w*|interrupt\w*|fail\w*|fault\w*|low|high|fluctuat\w*|gone|off|thap|kal\s*pasun)\b|"
    r"नहीं|नाही|गेली|गई|गुल|बंद|खंडित|कट|खराब|कम|अधिक"
)
_C_HAZARD_ENTITY = _compile_intent(
    r"\b(?:wire(?:s)?|wir|wair|taar|tar|cable(?:s)?|pole|transformer|transfomer|lightache\s*taar)\b|"
    r"तार|खंभ|पोल"
)
_C_HAZARD_CUE = _compile_intent(
    r"\b(?:live|open|dangling|loose|hanging|fallen|snapped|exposed|spark\w*|short\s*circuit|short\s*cirkit|shock|shok|electrocution|fire|burn\w*|latak\w*|tut\w*|toot\w*|gir|khul[aei]|ughd[aei]|dhoka|khatra)\b|"
    r"लटक|तुट|टूट|उघड|खुल|करंट|धक्का|स्पार्क|शॉर्ट|आग|धोका|खतरा"
)
_C_MOSQUITO_ENTITY = _compile_intent(
    r"\b(?:mosqut?\w*|mosqueto|masquito\w*|dengu\w*|dengi|malaria|maleria|chikungunya|fogging|foging|daas|machhar|machchar|machar|rodent|rats|pest|flies)\b|"
    r"डास|मच्छर|डेंग्यू|डेंगू|मलेरिया|फॉगिंग|रोगराई"
)
_C_FACILITY_ENTITY = _compile_intent(
    r"\b(?:hospital\w*|hospitel|clinic\w*|clinc|phc|dispensary|ambulanc\w*|ambulnce|doctor\w*|doctr|docter|medicin\w*|medcine|dawai\w*|aushadh\w*|vaccination|dawakhana\w*|dawakhanyat|aspatal)\b|"
    r"दवाखाना|दवाखान्यात|रुग्णालय|अस्पताल|क्लिनिक|डॉक्टर|औषध|दवाई|एम्बुलेंस|आरोग्य\s*केंद्र|स्वास्थ्य\s*केंद्र"
)
_C_FACILITY_CUE = _compile_intent(
    r"\b(?:no|nahi|nahin|not|shortage|sampali|absent|unavailable|dirty|broken|closed|band|suvidha\s+nahi|mil\s+rah\w*)\b|"
    r"नाही|नहीं|कमी|बंद|उपलब्ध\s+नाही|मिल\s+रही\s+नहीं"
)
_C_DRINKING_REPAIR_GUARD = _compile_intent(
    r"\b(?:drinking\s+water|drinking\s+tap|after\s+drain(?:age)?\s+repair|post\s+drain(?:age)?\s+repair)\b|पिण्याचे\s+पाणी|पीने\s+का\s+पानी"
)
_C_DRAIN_OVERFLOW_CUE = _compile_intent(
    r"\b(?:overflow\w*|ovrflow\w*|chok\w*|clog\w*|block\w*|tumb\w*|jam|bhar|baher|beh)\b|तुंब|जाम|भर|ओवरफ्लो|बदबू"
)


def evaluate_compositional_intents(match_text: str, enabled_pairs: set[tuple[str, str]]) -> tuple[dict[tuple[str, str], float], list[str]]:
    """Evaluate non-adjacent, multilingual semantic intent signals (O(N), zero backtracking).

    Only boosts (category, subcategory) pairs enabled in the active policy taxonomy.
    Never invents subcategory evidence for generic category-only complaints (e.g. 'water problem').
    """
    oblique = normalize_deva_oblique(match_text)
    deltas: dict[tuple[str, str], float] = {}
    fired: list[str] = []

    def add(cat: str, sub: str, score: float, rule: str):
        if (cat, sub) in enabled_pairs:
            deltas[(cat, sub)] = deltas.get((cat, sub), 0.0) + score
            if rule not in fired:
                fired.append(rule)

    has_drain = bool(_C_DRAIN_ENTITY.search(oblique))
    has_water = bool(_C_WATER_ENTITY.search(oblique))
    has_road = bool(_C_ROAD_ENTITY.search(oblique))
    has_pothole = bool(_C_POTHOLE_CUE.search(oblique))
    has_garbage = bool(_C_GARBAGE_ENTITY.search(oblique))
    has_streetlight = bool(_C_STREETLIGHT_ENTITY.search(oblique) or _C_POLE_LIGHT.search(oblique))
    has_power = bool(_C_POWER_ENTITY.search(oblique))
    has_hazard_ent = bool(_C_HAZARD_ENTITY.search(oblique))
    has_hazard_cue = bool(_C_HAZARD_CUE.search(oblique))
    has_mosquito = bool(_C_MOSQUITO_ENTITY.search(oblique))
    has_facility = bool(_C_FACILITY_ENTITY.search(oblique))

    # Sanitation / Drainage — takes priority over water/contaminated when drain/gutter/nali is present,
    # EXCEPT when the complaint is explicitly about dirty drinking/tap water after drain repair work.
    is_drinking_after_repair = bool(_C_DRINKING_REPAIR_GUARD.search(oblique))
    if has_drain and not is_drinking_after_repair:
        add("sanitation", "drainage", 3.0, "intent_drainage_entity")
        if _C_WATER_QUALITY.search(oblique) or _C_DRAIN_OVERFLOW_CUE.search(oblique):
            add("sanitation", "drainage", 3.0, "intent_drainage_dirty_overflow")
            if ("water", "contaminated") in enabled_pairs:
                deltas[("water", "contaminated")] = deltas.get(("water", "contaminated"), 0.0) - 2.5

    # Water supply / quality / leakage (non-adjacent Hindi/Marathi/English/mixed).
    if has_water:
        if _C_WATER_LEAK.search(oblique) and (not has_drain or is_drinking_after_repair) and not (has_garbage and re.search(r"\b(?:block\w*|chok\w*|clog\w*)\b", oblique, re.IGNORECASE)):
            add("water", "leakage", 3.0, "intent_water_leakage")
        if _C_WATER_QUALITY.search(oblique) and (not has_drain or is_drinking_after_repair):
            add("water", "contaminated", 3.5, "intent_water_contaminated")
        if _C_WATER_ABSENCE.search(oblique) and not _C_WATER_LEAK.search(oblique) and not _C_WATER_QUALITY.search(oblique) and (not has_drain or is_drinking_after_repair):
            # Guard against generic "no water" inside "water pipe leaking" already checked above.
            add("water", "no_supply", 3.0, "intent_water_no_supply")

    # Roads: potholes & damaged surfaces.
    if has_pothole:
        if has_road:
            add("roads", "pothole", 3.0, "intent_road_pothole")
        elif re.search(r"\b(?:pothol\w*|pathol\w*|pot\s*hole\w*|crater\w*|sinkhol\w*|khadd\w*|gadd?h?\w*)\b|खड्ड|गड्ढ", oblique, re.IGNORECASE):
            add("roads", "pothole", 2.0, "intent_road_pothole")
    if has_road and _C_ROAD_DAMAGE.search(oblique):
        add("roads", "damaged", 3.0, "intent_road_damaged")

    # Sanitation / Garbage.
    if has_garbage:
        if _C_GARBAGE_CUE.search(oblique):
            add("sanitation", "garbage", 3.0, "intent_garbage_issue")
        else:
            add("sanitation", "garbage", 2.0, "intent_garbage_entity")

    # Electricity: streetlight, outage, hazard.
    if has_hazard_ent and has_hazard_cue:
        add("electricity", "hazard", 4.0, "intent_electrical_hazard")
    if has_streetlight:
        add("electricity", "streetlight", 3.0, "intent_streetlight")
        if _C_DARK_OR_OFF.search(oblique):
            add("electricity", "streetlight", 1.5, "intent_streetlight_off")
    if has_power and _C_POWER_OUTAGE.search(oblique) and not has_streetlight and not (has_hazard_ent and has_hazard_cue):
        add("electricity", "outage", 3.0, "intent_power_outage")

    # Health: mosquito / vector & facility / medicine / doctor.
    if has_mosquito:
        add("health", "mosquito", 2.5, "intent_health_mosquito")
    if has_facility and (_C_FACILITY_CUE.search(oblique) or re.search(r"\b(?:doctor\w*|doctr|docter|ambulanc\w*|ambulnce|medicin\w*|medcine|dawai\w*|aushadh\w*)\b|डॉक्टर|एम्बुलेंस|औषध|दवाई", oblique, re.IGNORECASE)):
        add("health", "facility", 2.5, "intent_health_facility")

    return deltas, fired
