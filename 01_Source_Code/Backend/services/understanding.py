"""Task 2: Lightweight multilingual intelligent complaint understanding.

Runs fully offline (8 GB RAM safe, zero heavy models or extra packages).
Optionally merges strictly validated structured output from Gemini when enabled.
Never invents locations, durations, addresses, or incident facts, never overwrites
original citizen text, and never confuses classification uncertainty or AI failure
with sensitivity / mandatory human review.
"""
import re
import unicodedata

from catalog import CATEGORIES, URGENT, normalize_for_classification

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_TRAILING_STOP_RE = re.compile(
    r"\s+(?:for|since|from|during|after|because|due|causing|making|in|at|on|and|but|that|which|is|are|was|were|has|have|not|no(?!\.?\s*\d)|please|pls|very|still|urgently|past|last|"
    r"yesterday|today|tomorrow|morning|evening|night|ago|near|opposite|opp\.?|beside|behind|outside|"
    r"आहे|नाही|आणि|पण|पासून|मध्ये|होत|झाले|झालं|हवा|करा|"
    r"है|हैं|नहीं|और|लेकिन|से|में|हो|रहा|रही|कृपया|"
    r"ahe|aahe|nahi|ani|aur|mein|madhe|se|pasun|par|var|please)\b.*$",
    re.IGNORECASE,
)
_LEADING_POSSESSIVE_RE = re.compile(
    r"^(?:(?:my|our|his|her|their|your|this|that|the|a|an|mere|mera|meri|apne|apni|apna|hamare|hamara|hamari|amchya|amcha|amchi|tuzya|tumchya|aplya|माझ्या|आमच्या|आपल्या|हमारे|मेरे|मेरा|मेरी|मेरीं|अपने|इस|उस)\s+)+",
    re.IGNORECASE,
)
_LEADING_STREET_NOISE_RE = re.compile(r"^(?:\d{1,3}[a-z]?\s+)?(?:में|मध्ये|पर|वर|in|at|on|इथे|तिथे|यहाँ|वहाँ)\s+", re.IGNORECASE)
_LEADING_STREET_PROBLEM_RE = re.compile(
    r"^(?:(?:paani|pani|water|kachra|kuda|garbage|waste|drainage|drain|gutter|gatar|sewer|pothole|potholes|khadda|khadde|gaddha|gaddhe|leak|leakage|light|lite|power|electricity|bijli|vij|dirty|bad|big|huge|broken|open|dark|main)\s+)+",
    re.IGNORECASE,
)
_TRAILING_AREA_SUFFIX_RE = re.compile(r"\s+(?:area|parisar|parisarat|bhagat|ilake|kshetra|भागात|परिसरात|परिसर|इलाके|क्षेत्र)$", re.IGNORECASE)
_GENERIC_SINGLE_WORDS = frozenset({
    "house", "home", "friend", "yesterday", "today", "tomorrow", "area", "locality", "place",
    "ward", "road", "street", "lane", "marg", "chowk", "gali", "my", "our", "his", "her",
    "their", "your", "this", "that", "here", "there", "in", "on", "at", "to", "for", "from",
    "of", "the", "a", "an", "is", "are", "was", "no", "not", "by", "or", "and", "it",
    "mere", "mera", "meri", "ghar", "gharat", "ghari", "dustbin", "bin",
    "घर", "घरात", "घरी", "इथे", "तिथे", "यहाँ", "वहाँ", "यहा", "वहा",
    "रस्ता", "रोड", "सड़क", "सडक", "गली", "मार्ग", "चौक", "रस्त्यावर", "रोडवर", "मार्गावर", "चौकात",
    "मुख्य", "main", "shop", "दुकान", "area", "locality", "colony", "society", "park", "garden",
})
_NON_LOCATION_WORDS = frozenset({
    # Pronouns, demonstratives, possessives, stop words
    "i", "me", "my", "mine", "we", "us", "our", "ours", "you", "your", "he", "him", "his",
    "she", "her", "it", "its", "they", "them", "their", "this", "that", "these", "those",
    "here", "there", "in", "on", "at", "to", "for", "from", "of", "the", "a", "an", "is",
    "are", "was", "were", "no", "not", "by", "or", "and", "very", "big", "huge", "bad", "new",
    "old", "main", "near", "same", "all", "some", "any", "only", "still",
    "mere", "mera", "meri", "apna", "apni", "apne", "apla", "apli", "aple",
    "hamara", "hamari", "hamare", "amcha", "amchi", "amche", "amchya", "is", "yah", "yeh",
    "woh", "wo", "ithe", "tithe", "yahan", "yaha", "wahan", "waha", "idhar", "udhar",
    # Time / weather / seasons
    "today", "yesterday", "tomorrow", "morning", "afternoon", "evening", "night",
    "day", "days", "week", "weeks", "month", "months", "year", "years", "time", "hour", "hours",
    "rain", "rains", "rainy", "monsoon", "summer", "winter", "weather", "season",
    "aaj", "kal", "subah", "sakal", "sandhyakal", "raat", "ratri", "din", "divas", "barsat", "pavus",
    # Generic place / room / facility nouns (valid as landmarks when specific, NOT as standalone area)
    "area", "locality", "place", "location", "spot", "site", "zone", "region", "ward", "prabhag",
    "colony", "society", "layout", "sector", "nagar", "vihar", "enclave", "mohalla", "wada",
    "peth", "wadi", "vasti", "park", "garden", "ground", "market", "bazaar", "city", "town",
    "village", "block", "phase", "road", "rd", "street", "st", "lane", "marg", "chowk", "gali",
    "galli", "highway", "footpath", "pavement", "parisar", "bhag", "ilaka", "ilake", "kshetra",
    "home", "house", "room", "flat", "apartment", "bldg", "building", "floor", "wall", "roof",
    "bathroom", "toilet", "washroom", "kitchen", "balcony", "terrace", "gate", "compound",
    "office", "school", "college", "hospital", "clinic", "dispensary", "dawakhana", "aspatal",
    "shop", "store", "mall", "hotel", "temple", "mandir", "church", "mosque", "masjid",
    "ghar", "gharat", "ghari", "makan", "dukaan", "dukan",
    # Civic assets, commodities & problem words (English / Romanized HI & MR)
    "water", "watar", "woter", "pani", "paani", "tap", "taps", "nal", "pipe", "pipes", "pipeline",
    "pipline", "line", "tank", "supply", "pressure", "drinking", "dirty", "muddy", "clean",
    "leak", "leaks", "leaking", "leakage", "leking", "burst", "broken", "seepage", "dripping",
    "light", "lights", "lite", "bulb", "lamp", "street", "streetlight", "streetlite", "pole",
    "electricity", "elecricity", "electricty", "electric", "power", "current", "voltage",
    "outage", "blackout", "blakout", "cut", "transformer", "transfomer", "wire", "cable", "spark",
    "bijli", "vij", "shock", "short", "circuit", "meter", "bill", "feeder", "substation",
    "garbage", "garbag", "trash", "waste", "rubbish", "litter", "dustbin", "bin", "debris",
    "kachra", "kachara", "kuda", "kooda", "gandagi", "safai", "swachhata", "smell", "foul",
    "drain", "drains", "drainage", "draineg", "sewer", "sewage", "gutter", "guter", "gatar",
    "nali", "naali", "nala", "naala", "manhole", "sludge", "wastewater", "sandpani",
    "pothole", "potholes", "hole", "pit", "crater", "khadda", "khadde", "gaddha", "gaddhe",
    "sadak", "rasta", "raste", "traffic", "accident", "divider", "culvert", "flyover",
    "mosquito", "mosquitoes", "mosqito", "dengue", "dengu", "malaria", "health", "doctor",
    "docter", "medicine", "ambulance", "disease", "infection", "fogging", "rats", "flies",
    "daas", "machhar", "machchar",
    "problem", "issue", "complaint", "matter", "fault", "damage", "damaged", "repair",
    "overflow", "overflowing", "blocked", "choked", "clogged", "jam", "jammed", "stuck", "tumbala", "tumbale", "pasun",
    "band", "kharab", "tutla", "tuti", "tooti", "dirt", "dust", "mud", "smoke", "noise",
    "pollution", "stagnant", "flood", "flooding", "fire", "hazard", "danger", "urgent",
    "collection", "truck", "driver", "staff", "officer", "worker",
    # Devanagari generics / civic terms / pronouns
    "घर", "घरात", "घरी", "मकान", "इथे", "तिथे", "यहाँ", "वहाँ", "यहा", "वहा",
    "मेरे", "मेरा", "मेरी", "हमारे", "हमारा", "हमारी", "आमच्या", "आमचा", "आमची",
    "आपल्या", "माझ्या", "तुमच्या", "तुम्हारे", "इस", "उस", "भाग", "भागात", "परिसर", "परिसरात",
    "इलाका", "इलाके", "क्षेत्र", "कॉलोनी", "कॉलोनीत", "सोसायटी", "सोसायटीत", "मोहल्ला", "मोहल्ले",
    "वार्ड", "वॉर्ड", "प्रभाग", "वॉर्डात", "प्रभागात", "पाणी", "पानी", "वीज", "बिजली", "लाईट", "लाइट",
    "पाइप", "पाईप", "नल", "नळ", "रस्ता", "रोड", "सड़क", "सडक", "गली", "गल्ली", "गल्लीत", "मार्ग", "चौक",
    "गटार", "नाली", "नाला", "ड्रेनेज", "सीवर", "कचरा", "कूड़ा", "खड्डा", "खड्डे", "गड्ढा", "गड्ढे",
    "समस्या", "दिक्कत", "त्रास", "अस्पताल", "दवाखाना", "शाळा", "स्कूल", "दुकान", "मुख्य", "बड़ा", "मोठा",
})
_GENERIC_PLACES = frozenset({
    "here", "there", "this", "that", "area", "our area", "my area", "the area", "this area",
    "locality", "our locality", "my locality", "place", "this place", "our place",
    "ward", "the ward", "our ward", "road", "the road", "our road", "street", "the street",
    "our street", "lane", "the lane", "our lane", "home", "house", "my house", "our house",
    "his house", "her house", "house road", "my house road", "house lane", "house street",
    "house yesterday", "his house yesterday", "yesterday", "today", "tomorrow",
    "city", "town", "village", "भागात", "इलाके", "क्षेत्र", "यहाँ", "इथे", "तिथे", "वहाँ",
    "हमारे", "हमारा", "हमारी", "आमच्या", "आमचा", "आमची",
    "hamare area", "amchya bhagat", "amchya area", "hamare", "amchya", "our", "my", "the", "a", "an",
})
_DURATION_UNIT_RE = re.compile(
    r"\b(?:minute|minutes|hour|hours|hr|hrs|day|days|week|weeks|month|months|year|years|yesterday|today|"
    r"morning|evening|night|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"din|dino|dinon|divas|divsanpasun|divasapasun|ghante|hafte|mahine|kal|subah|raat|tasapasun|kalpasun|sakalpasun)\b|"
    r"दिन|तास|आठवड|महिन|काल|सकाळ|रात|हफ्त|सुबह|दिवस",
    re.IGNORECASE,
)

_WARD_RE = re.compile(
    r"(?:\bward\s*(?:no\.?|number|#|-)?\s*(\d{1,3}[a-z]?)\b|"
    r"(?:वार्ड|वॉर्ड|प्रभाग)\s*(?:क्रमांक|क्र\.?|नं\.?|no\.?)?\s*(\d{1,3}[अ-हa-z]?)|"
    r"\bprabhag\s*(?:no\.?|kramank|cr\.?|#|-)?\s*(\d{1,3}[a-z]?)\b)",
    re.IGNORECASE,
)

_LANDMARK_PATTERNS = (
    re.compile(
        r"\b(?:near|naer|opposite|opp\.?|beside|behind|outside|in\s+front\s+of|next\s+to|adjacent\s+to)\s+"
        r"(?:the\s+)?([A-Za-z0-9\u0900-\u097F][A-Za-z0-9\u0900-\u097F '-]{1,60})",
        re.IGNORECASE,
    ),
    re.compile(
        r"([A-Za-z0-9\u0900-\u097F][A-Za-z0-9\u0900-\u097F '-]{1,40})\s+(?:जवळ|समोर|समोरच्या|मागे|बाहेर|जवळच्या|शेजारी|के\s+पास|के\s+सामने|के\s+पीछे|के\s+बाहर|के\s+नजदीक|के\s+बगल\s+में)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b([A-Za-z0-9][A-Za-z0-9 '-]{1,35})\s+(?:javal|jawal|samor|mage|baju|ke\s+pass|ke\s+paas|ke\s+samne|ke\s+peeche|ke\s+piche|ke\s+bagal\s+mein)\b",
        re.IGNORECASE,
    ),
)

_STREET_PATTERNS = (
    re.compile(
        r"\b(?:on|at|along|in)?\s*(?:the\s+)?([A-Z][A-Za-z0-9'-]*(?:\s+[A-Z0-9][A-Za-z0-9'-]*){0,3}\s+(?:Road|Rd|Street|St|Lane|Marg|Avenue|Chowk|Cross|Gali|Galli))\b",
    ),
    re.compile(
        r"\b(?:on|along)\s+(?:the\s+)?([a-z][a-z0-9'-]*(?:\s+[a-z0-9'-]+){0,2}\s+(?:road|street|lane|marg|chowk|gali|galli))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b([A-Za-z][A-Za-z0-9'-]*(?:\s+[A-Za-z0-9'-]+){0,2}\s+(?:road|rd|street|marg|chowk|gali|galli))\s+(?:var|par|pe|madhe|mein)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"([\u0900-\u097FA-Za-z0-9][^\.,;:\n]{1,35}?(?:रस्ता|रस्त्यावर|मार्ग|मार्गावर|रोड|रोडवर|गली|चौक|चौकात))",
        re.UNICODE,
    ),
)

_LEADING_CLAUSE_POSTPOS_RE = re.compile(
    r"^.*\b(?:madhye|madhe|bhagat|parisarat|ilake\s+mein|area\s+mein|mein|var|par|pe|pasun)\s+",
    re.IGNORECASE,
)
_LEADING_AREA_PREP_RE = re.compile(
    r"^.*\b(?:in|at|from|aahe|ahe|hai|hain|zala|zali|aahet|padla|padle)\s+(?:the\s+)?",
    re.IGNORECASE,
)
_LEADING_DEVA_CLAUSE_RE = re.compile(
    r"^.*(?:भागात|परिसरात|कॉलोनीत|पेठेत|वाडीत|सोसायटीत|नगरमध्ये|इलाके\s+में|क्षेत्र\s+में|मोहल्ले\s+में|कॉलोनी\s+में|मध्ये|में|रोडवर|रस्त्यावर|मार्गावर|चौकात|पर|वर)\s+",
    re.UNICODE,
)
_AREA_PATTERNS = (
    re.compile(
        r"\b(?:in|at|from)\s+(?:the\s+)?([A-Za-z][A-Za-z0-9'-]*(?:\s+[A-Za-z0-9'-]+){0,2}\s+(?:Nagar|Colony|Sector|Locality|Layout|Vihar|Society|Enclave|Market|Bazaar|Area|Mohalla|Wada|Peth|Wadi|Vasti|Park))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:in|at)\s+(?:the\s+)?(Sector\s*-?\s*\d{1,3}[A-Z]?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:in|at|from)\s+(?:the\s+)?([A-Za-z]{3,}(?:nagar|wadi|peth|vihar|puram|abad|ganj|guda|pura|khed|gaon|gaav|baug|bagh|ghat))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:in|at|from)\s+([A-Z][a-z]{3,24})\b",
    ),
    re.compile(
        r"(?<![\u0900-\u097F])([\u0900-\u097F]{3,25})मध्ये(?![\u0900-\u097F])",
        re.UNICODE,
    ),
    re.compile(
        r"([\u0900-\u097F][^\.,;:\n]{1,35}?)\s+(?:भागात|परिसरात|कॉलोनीत|पेठेत|वाडीत|सोसायटीत|नगरमध्ये|इलाके\s+में|क्षेत्र\s+में|मोहल्ले\s+में|कॉलोनी\s+में)",
        re.UNICODE,
    ),
    re.compile(
        r"\b([A-Za-z][A-Za-z0-9'-]*(?:\s+[A-Za-z0-9'-]+){0,2})\s+(?:area\s+madhe|area\s+madhye|area\s+mein|ilake\s+mein|bhagat|parisar|parisarat|madhe|madhye)\b",
        re.IGNORECASE,
    ),
)

_ADDRESS_RE = re.compile(
    r"\b((?:house|flat|plot|door|shop|room|bldg|building|h\.?\s*no\.?|apt\.?)\s*(?:no\.?|number|#|-)?\s*(?:[A-Za-z]-)?\d+[A-Za-z0-9/-]*(?:\s*,\s*(?!(?:near|opposite|opp\.?|beside|behind|outside)\b)[A-Za-z0-9\s.'-]{2,40})?)\b|"
    r"((?:घर|मकान|प्लॉट|फ्लॅट|दुकान)\s*(?:क्र\.?|नं\.?|क्रमांक)?\s*\d+[\dA-Za-z/-]*)",
    re.IGNORECASE,
)

_DURATION_PATTERNS = (
    re.compile(
        r"\b((?:for|since|from|past|last|over)\s+(?:the\s+)?(?:last\s+|past\s+)?(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|a|an|few|several|many)?\s*"
        r"(?:minute|minutes|hour|hours|hr|hrs|day|days|week|weeks|month|months|year|years|yesterday|morning|evening|night|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s+ago)?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b((?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|a|an|few|several)\s+(?:minutes?|hours?|hrs?|days?|weeks?|months?|years?)\s+(?:ago|now))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(started\s+(?:yesterday|today|this\s+morning|last\s+night|on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"((?:मागील|गेल्या|पिछले)?\s*(?:\d+|एक|दोन|दो|तीन|चार|पाच|पाँच|सहा|सात|आठ|दहा|दस)?\s*"
        r"(?:दिवसांपासून|दिवसापासून|तासांपासून|आठवड्यांपासून|आठवड्यापासून|महिन्यांपासून|महिन्यापासून|कालपासून|सकाळपासून|रात्रीपासून|"
        r"दिन(?:ों)?\s*से|घंट[ेों]?\s*से|हफ्त[ेों]\s*से|महीन[ेों]\s*से|कल\s*से|सुबह\s*से|रात\s*से))",
        re.UNICODE,
    ),
    re.compile(
        r"\b((?:pichle|geleya|magil)?\s*(?:\d+|ek|don|do|teen|char|paach|pach|saat|sat)?\s*"
        r"(?:din\s+se|dino\s+se|dinon\s+se|ghante\s+se|hafte\s+se|mahine\s+se|kal\s+se|subah\s+se|raat\s+se|"
        r"divasapasun|divsanpasun|divsapasun|tasapasun|kalpasun|sakalpasun|ratripasun))\b",
        re.IGNORECASE,
    ),
)

_ASSET_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("storm_drain", re.compile(r"\bstorm(?:water)?\s+drain\b", re.IGNORECASE)),
    ("drainage_pipe", re.compile(r"\b(?:drain(?:age)?|sew(?:er|age)|gutter)\s+(?:pipe|line)\b|गटार\w*\s*पाईप|ड्रेनेज\s*पाइप|सीवर\s*पाइप", re.IGNORECASE)),
    ("water_pipe", re.compile(r"\b(?:water\s+)?pipe(?:line)?\b|\bpipline\b|\bmain\s+line\b|\boverhead\s+tank\b|पाईप|पाइप", re.IGNORECASE)),
    ("water_tap", re.compile(r"\b(?:drinking\s+)?tap(?:s)?\b|नळ|नल", re.IGNORECASE)),
    ("street_lamp", re.compile(r"\b(?:street\s*(?:light(?:s)?|lamp(?:s)?|bulb(?:s)?|lyt)|streetlite|stret\s+light|lamp\s*post|lamppost|pole\s+light|road\s+light)\b|पथदिव|स्ट्रीट\s*लाइट|स्ट्रीट\s*लैंप", re.IGNORECASE)),
    ("transformer", re.compile(r"\b(?:transformer|transfarmer|transfomer|substation|feeder)\b|ट्रान्सफॉर्मर|ट्रांसफॉर्मर", re.IGNORECASE)),
    ("electric_wire", re.compile(r"\b(?:live|open|dangling|broken|fallen|exposed|electric(?:al)?)\s+(?:wire|wair|cable)\b|तार|वायर", re.IGNORECASE)),
    ("dustbin", re.compile(r"\b(?:dust\s*bin|garbage\s+bin|trash\s+bin|waste\s+bin)\b|कचराकुंडी|कूड़ादान|डस्टबिन", re.IGNORECASE)),
    ("sewer_gutter", re.compile(r"\b(?:sew(?:er(?:age)?|age|ar|erge)|gutt?er|gatter|guter|drain(?:age|eg)?|dranage|drenage|manhole|nala|naala|nali|naali|gatar)\b|गटार|नाली|नाला|सीवर|ड्रेनेज", re.IGNORECASE)),
    ("pothole", re.compile(r"\b(?:pot\s*hole(?:s)?|pothol(?:ls)?|big\s+hole|deep\s+hole|crater|road\s+pit|sinkhole)\b|खड्ड|गड्ढ|\bkhadd[aey]+\b|\bgadd?h?[ae]\b", re.IGNORECASE)),
    ("road", re.compile(r"\b(?:highway|tarmac|asphalt|footpath|pavement|road|rood|speed\s+breaker)\b|रस्ता|रस्त्या|रोड|सड़क|\brasta\b|\bsadak\b", re.IGNORECASE)),
    ("health_facility", re.compile(r"\b(?:hospital|hospitel|clinic|clinc|phc|dispensary|ambulance|ambulnce)\b|दवाखाना|रुग्णालय|अस्पताल|\bdawakhana\w*\b|\baspatal\b", re.IGNORECASE)),
    ("garbage_pile", re.compile(r"\b(?:garbag(?:e)?|garbege|garbaje|trash|waste|rubbish|litter|kooda|kuda|katch?ra|kacharaa?)\b|कचरा|कूड़ा", re.IGNORECASE)),
    ("power_supply", re.compile(r"\b(?:elec?tric(?:ity|ty|sity)|power\s+supply|power\s*cut|blakout|blackout)\b|वीज|बिजली|\bbijli\b|\bvij\b", re.IGNORECASE)),
)

_SYMPTOM_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("leaking", re.compile(r"\b(?:leak(?:s|ed|ing|age|ege)?|leking|leek(?:age)?|likage|lik|dripping|seepage|galt[io]y?|gal\s+raha)\b|गळत|गळती|लीक|रिसाव", re.IGNORECASE)),
    ("burst", re.compile(r"\b(?:burst|ruptur(?:e|ed|ing)|broken|cracked|damaged|tuti|tooti|tutla)\b|फुटली|तुटला|टूटी|खराब", re.IGNORECASE)),
    ("overflowing", re.compile(r"\boverflow(?:ing|ed|s)?\b|ओवरफ्लो|भरले", re.IGNORECASE)),
    ("waterlogged", re.compile(r"\b(?:water\s*log(?:ged|ging)?|stagnant\s+water|flood(?:ed|ing)?)\b|पाणी\s*साचल[ेां]|पानी\s*भर\s*गया|साचलं|साचले|साचला", re.IGNORECASE)),
    ("blocked_choked", re.compile(r"\b(?:chok(?:ed|ing)|clog(?:ged|ging)|block(?:ed|age|ing)?|jam(?:med)?|tumbale)\b|तुंब|जाम|अडक|(?:नाली|नाला|ड्रेनेज|गटार|सीवर)\s*बंद", re.IGNORECASE)),
    ("not_working", re.compile(r"\b(?:not\s+working|out\s+of\s+order|failure|failed|fused|off|band)\b|बंद|काम\s+करत\s+नाही|काम\s+नहीं\s+कर", re.IGNORECASE)),
    ("uncollected", re.compile(r"\b(?:not\s+(?:been\s+)?collected|not\s+(?:been\s+)?picked\s+up|uncollected|kooda\s+nahi|kachra\s+nahi|nahi\s+uthaya)\b|उचलला\s+नाही|नहीं\s+उठाया", re.IGNORECASE)),
    ("contaminated", re.compile(r"\b(?:dirty|contaminated|muddy|polluted|smelly|foul|yellow|black|ganda|gadhul|dushit)\b|दूषित|गढूळ|गंदा|दुर्गंधी", re.IGNORECASE)),
    ("no_supply", re.compile(r"\b(?:no\s+water|no\s+supply|water\s+cut|water\s+shortage|water\s+supply\s+band|no\s+electricity|no\s+power|power\s+cut|electricity\s+cut|interrupted|blackout|pani\s+nahi|paani\s+nahi|bijli\s+nahi|vij\s+nahi)\b|पाणी\s+येत\s+नाही|पानी\s+नहीं|वीज\s+नाही|बिजली\s+नहीं|खंडित", re.IGNORECASE)),
    ("sparking_hazard", re.compile(r"\b(?:spark(?:s|ing)?|live\s+wire|open\s+wire|short\s+circuit|shock|electrocution|fire)\b|स्पार्क|शॉर्ट\s*सर्किट|करंट|आग", re.IGNORECASE)),
    ("mosquito_breeding", re.compile(r"\b(?:mosquito(?:es)?|breeding|dengue|malaria|stagnant|daas|machhar|machchar)\b|डास|मच्छर|डेंग्यू|डेंगू", re.IGNORECASE)),
)

_QUESTIONS: dict[str, dict[str, str]] = {
    "location": {
        "en": "Which area, ward, street, or nearby landmark is this issue at?",
        "hi": "यह समस्या किस इलाके, वार्ड, सड़क या नजदीकी स्थान पर है?",
        "mr": "ही समस्या कोणत्या भागात, प्रभागात, रस्त्यावर किंवा जवळच्या खुणेजवळ आहे?",
    },
    "details": {
        "en": "Could you briefly describe what is happening or which issue needs action?",
        "hi": "कृपया संक्षेप में बताएं कि क्या समस्या हो रही है या किस पर कार्रवाई चाहिए?",
        "mr": "कृपया थोडक्यात सांगा की नेमकी कोणती समस्या आहे किंवा कशावर कार्यवाही हवी आहे?",
    },
    "multiple_issues": {
        "en": "Your message mentions multiple problems. Which one is the main issue to prioritize first?",
        "hi": "आपकी शिकायत में एक से अधिक समस्याएं हैं। सबसे पहले किस मुख्य समस्या पर कार्रवाई की जाए?",
        "mr": "तुमच्या तक्रारीत एकापेक्षा जास्त समस्या आहेत. सर्वप्रथम कोणत्या मुख्य समस्येवर कार्यवाही करावी?",
    },
    "category_confirmation": {
        "en": "The complaint category is uncertain. Could you confirm which category fits best?",
        "hi": "शिकायत की श्रेणी स्पष्ट नहीं है। कृपया पुष्टि करें कि कौन सी श्रेणी सही है?",
        "mr": "तक्रारीचा प्रवर्ग स्पष्ट नाही. कृपया कोणता प्रवर्ग योग्य आहे याची खात्री करा.",
    },
    "duration": {
        "en": "How long has this problem been happening?",
        "hi": "यह समस्या कब से हो रही है?",
        "mr": "ही समस्या कधीपासून सुरू आहे?",
    },
    "severity_pattern": {
        "en": "Is this issue happening continuously, or does it happen occasionally?",
        "hi": "क्या यह समस्या लगातार हो रही है, या बीच-बीच में होती है?",
        "mr": "ही समस्या सतत सुरू आहे की अधूनमधून होते?",
    },
    "conflict_location": {
        "en": "I noticed more than one ward or location mentioned. Which exact ward or landmark should we record?",
        "hi": "आपकी जानकारी में एक से अधिक वार्ड या स्थान आए हैं। कृपया सही वार्ड या नजदीकी स्थान बताएं।",
        "mr": "तुमच्या माहितीत एकापेक्षा जास्त प्रभाग किंवा ठिकाणे आली आहेत. कृपया अचूक प्रभाग किंवा जवळची खूण सांगा.",
    },
    "recurrence_confirm": {
        "en": "A similar resolved complaint was found in this area. Is this the same issue returning?",
        "hi": "इस इलाके में पहले भी ऐसी शिकायत मिली थी। क्या यही समस्या फिर से हुई है?",
        "mr": "या भागात यापूर्वी अशीच तक्रार आली होती. हीच समस्या पुन्हा उद्भवली आहे का?",
    },
}

_PATTERN_TERM_RE = re.compile(
    r"\b(?:continuous(?:ly)?|constant(?:ly)?|non[- ]?stop|always|all\s+day|every\s+day|daily|occasionally|intermittent(?:ly)?|"
    r"sometimes|twice|regularly|lagatar|hamesha|roz|kabhi|satat|nehmi|adhunmadhun)\b|"
    r"लगातार|हमेशा|रोज़|रोज|कभी[- ]कभी|सतत|नेहमी|अधूनमधून|दिवसभर",
    re.IGNORECASE,
)

_PUBLIC_IMPACT_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("school_area", re.compile(r"\b(?:school|college|student|children|kids|vidyalaya)\b|शाळा|स्कूल|विद्यालय|मुले|बच्चे", re.IGNORECASE)),
    ("hospital_area", re.compile(r"\b(?:hospital|clinic|dispensary|ambulance|patient|dawakhana|aspatal)\b|अस्पताल|रुग्णालय|दवाखाना", re.IGNORECASE)),
    ("traffic_hazard", re.compile(r"\b(?:traffic|accident|highway|main\s+road|bus|slowdown|jam|slippery|crash)\b|ट्रॅफिक|ट्रैफिक|अपघात|दुर्घटना|महामार्ग", re.IGNORECASE)),
    ("pedestrian_risk", re.compile(r"\b(?:footpath|pedestrian|dark|elderly|senior|unsafe|crossing|walk)\b|फूटपाथ|अंधार|अंधेरा|ज्येष्ठ|असुरक्षित", re.IGNORECASE)),
    ("water_disruption", re.compile(r"\b(?:drinking|tap\s+water|no\s+water|low\s+pressure|dry|contaminated|dirty\s+water|wastage)\b|पिण्याचे\s+पाणी|पीने\s+का\s+पानी|दूषित|गंदा\s+पानी", re.IGNORECASE)),
    ("health_risk", re.compile(r"\b(?:dengue|malaria|mosquito|disease|smell|foul|stink|infection|fever|sewage)\b|डास|मच्छर|डेंग्यू|डेंगू|दुर्गंधी|बदबू|रोग", re.IGNORECASE)),
    ("electrical_hazard", re.compile(r"\b(?:spark|shock|live\s+wire|short\s+circuit|electrocut|fire|hanging\s+wire)\b|स्पार्क|शॉक|धोका|खतरा|तार", re.IGNORECASE)),
    ("multiple_households", re.compile(r"\b(?:residents|colony|society|entire\s+street|whole\s+area|everyone|families|houses|locality|ward)\b|नागरिक|कॉलनी|सोसायटी|रहिवासी|इलाके|मोहल्ले|सर्व\s+घर", re.IGNORECASE)),
)


def extract_public_impact(text: str) -> list[str]:
    """Extract only explicitly grounded public-impact indicators from citizen text."""
    norm = normalize_for_classification(text)
    if not norm:
        return []
    return [name for name, pat in _PUBLIC_IMPACT_RULES if pat.search(norm)]


def detect_conflicts(analysis_text: str, manual_loc: dict[str, str | None]) -> list[dict]:
    """Detect genuine conflicting ward numbers or location overrides inside citizen input."""
    conflicts: list[dict] = []
    raw = _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", analysis_text or ""))
    wards_found = []
    for m in _WARD_RE.finditer(raw):
        num = next((g for g in m.groups() if g), "")
        if num:
            label = f"Ward {num}"
            if label not in wards_found:
                wards_found.append(label)
    if len(wards_found) >= 2:
        conflicts.append({
            "field": "ward",
            "values": wards_found,
            "reason": "multiple_wards_mentioned",
        })
    m_ward = _normalize_manual(manual_loc.get("ward"), 40)
    if m_ward and len(wards_found) == 1:
        m_digits = re.sub(r"\D+", "", m_ward)
        e_digits = re.sub(r"\D+", "", wards_found[0])
        if m_digits and e_digits and m_digits != e_digits:
            conflicts.append({
                "field": "ward",
                "values": [m_ward, wards_found[0]],
                "reason": "manual_vs_text_ward",
            })
    return conflicts

_NEEDS_LOCATION_CATEGORIES = frozenset({"water", "roads", "sanitation", "electricity", "health"})


def _clean_extracted(val: str | None, max_len: int = 120) -> str | None:
    if not isinstance(val, str):
        return None
    s = _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", val))
    s = " ".join(s.strip(" \t\r\n,.;:-–—").split())
    s = _TRAILING_STOP_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    s = _LEADING_POSSESSIVE_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    s = _LEADING_STREET_NOISE_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    if len(s) < 2:
        return None
    low = s.lower()
    if low in _GENERIC_PLACES or low in _GENERIC_SINGLE_WORDS:
        return None
    # Reject generic house phrases without a real number (e.g. "house road", "house yesterday").
    tokens = low.split()
    if tokens and tokens[0] in ("house", "home") and not any(ch.isdigit() for ch in s):
        return None
    return s[:max_len]


def _is_grounded_in_text(value: str, norm_text: str, *, min_len: int = 3, require_time_unit: bool = False) -> bool:
    """Word-boundary-aware grounding check to block partial/trivial LLM hallucinations."""
    nv = normalize_for_classification(value)
    if not nv or len(nv) < min_len:
        return False
    if nv in _GENERIC_SINGLE_WORDS or nv in _GENERIC_PLACES:
        return False
    if require_time_unit and not (_DURATION_UNIT_RE.search(nv) or any(ch.isdigit() for ch in nv)):
        return False
    escaped = re.escape(nv).replace(r"\ ", r"\s+")
    if nv.isascii():
        pat = re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)
    else:
        pat = re.compile(rf"(?<![\u0900-\u097F]){escaped}(?![\u0900-\u097F])", re.UNICODE)
    return bool(pat.search(norm_text))


def _is_all_non_location(val: str) -> bool:
    tokens = [t.strip(".,;:'\"-–—()") for t in val.lower().split() if t.strip(".,;:'\"-–—()")]
    if not tokens:
        return True
    return all(t in _NON_LOCATION_WORDS or t in _GENERIC_SINGLE_WORDS for t in tokens)


def _clean_area(val: str | None) -> str | None:
    if not isinstance(val, str):
        return None
    # Strip leading clause prefixes BEFORE _clean_extracted runs _TRAILING_STOP_RE
    # so "gatar tumbala aahe Kothrud madhe" -> "Kothrud" and "tap in Shivaji Nagar" -> "Shivaji Nagar".
    pre = _LEADING_DEVA_CLAUSE_RE.sub("", _LEADING_CLAUSE_POSTPOS_RE.sub("", _LEADING_AREA_PREP_RE.sub("", val)))
    s = _clean_extracted(pre, max_len=120)
    if not s:
        return None
    s = _TRAILING_AREA_SUFFIX_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    s = _LEADING_POSSESSIVE_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    if len(s) < 2 or _is_all_non_location(s):
        return None
    return s[:120]


def _clean_street(val: str | None) -> str | None:
    if not isinstance(val, str):
        return None
    pre = _LEADING_DEVA_CLAUSE_RE.sub("", _LEADING_CLAUSE_POSTPOS_RE.sub("", val))
    s = _clean_extracted(pre, max_len=120)
    if not s:
        return None
    s = _LEADING_STREET_NOISE_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    s = _LEADING_STREET_PROBLEM_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    s = _LEADING_POSSESSIVE_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    # Also strip trailing generic postpositions attached to Devanagari street stems (e.g. "रोडवर" -> "रोड").
    s = re.sub(r"(?:वर|ात|्यात)$", "", s) if s.endswith(("रोडवर", "मार्गावर", "रस्त्यावर", "चौकात")) else s
    if len(s) < 2 or _is_all_non_location(s):
        return None
    return s[:120]


def _clean_landmark(val: str | None) -> str | None:
    if not isinstance(val, str):
        return None
    # Strip leading clause postpositions BEFORE _TRAILING_STOP_RE so
    # "Last 3 days pasun Wakad madhe mandir ke pass" -> "mandir".
    pre = _LEADING_DEVA_CLAUSE_RE.sub("", _LEADING_CLAUSE_POSTPOS_RE.sub("", val))
    s = _clean_extracted(pre, max_len=120)
    if not s:
        return None
    s = _LEADING_POSSESSIVE_RE.sub("", s).strip(" \t\r\n,.;:-–—")
    if len(s) < 2:
        return None
    low = s.lower()
    if low in _GENERIC_PLACES or low in _GENERIC_SINGLE_WORDS:
        return None
    tokens = low.split()
    if tokens and tokens[0] in ("house", "home", "ghar", "घर") and not any(ch.isdigit() for ch in s):
        return None
    return s[:120]


def _first_match(text: str, patterns: tuple[re.Pattern, ...], max_len: int = 120, cleaner=None) -> str | None:
    fn = cleaner or (lambda v: _clean_extracted(v, max_len=max_len))
    for pat in patterns:
        for m in pat.finditer(text):
            raw = next((g for g in m.groups() if g), m.group(0))
            cleaned = fn(raw)
            if cleaned:
                return cleaned
    return None


def extract_location(text: str) -> dict[str, str | None]:
    """Extract only explicitly mentioned location components. Never invents fields."""
    raw = unicodedata.normalize("NFKC", text or "")
    raw = _ZERO_WIDTH_RE.sub("", raw)
    ward_match = _WARD_RE.search(raw)
    ward = None
    if ward_match:
        num = next((g for g in ward_match.groups() if g), "")
        if num:
            ward = f"Ward {num}"

    # Remove matched ward clause before extracting streets so "वार्ड नं. 7 में स्टेशन रोड" yields "स्टेशन रोड".
    raw_no_ward = _WARD_RE.sub(" ", raw)
    landmark = _first_match(raw_no_ward, _LANDMARK_PATTERNS, max_len=120, cleaner=_clean_landmark)
    street = _first_match(raw_no_ward, _STREET_PATTERNS, max_len=120, cleaner=_clean_street)
    area = _first_match(raw_no_ward, _AREA_PATTERNS, max_len=120, cleaner=_clean_area)
    exact_address = None
    am = _ADDRESS_RE.search(raw_no_ward)
    if am:
        addr_raw = next((g for g in am.groups() if g), "")
        exact_address = _clean_extracted(addr_raw, max_len=200)

    # Avoid duplicating landmark/street identically inside area or duplicating street inside landmark.
    if landmark and street and landmark.lower() == street.lower():
        street = None
    if area and landmark and area.lower() == landmark.lower():
        area = None
    if area and street and area.lower() == street.lower():
        area = None

    return {
        "area": area,
        "street": street,
        "landmark": landmark,
        "ward": ward,
        "exact_address": exact_address,
    }


def extract_duration(text: str) -> str | None:
    """Extract duration only when explicitly mentioned in citizen text."""
    raw = _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", text or ""))
    for pat in _DURATION_PATTERNS:
        m = pat.search(raw)
        if m:
            val = " ".join((m.group(1) or m.group(0)).strip(" \t\r\n,.;:").split())
            if len(val) >= 3:
                return val[:80]
    return None


def extract_affected_asset(text: str) -> str | None:
    norm = normalize_for_classification(text)
    if not norm:
        return None
    for name, pat in _ASSET_RULES:
        if pat.search(norm):
            return name
    return None


def extract_symptoms(text: str) -> list[str]:
    norm = normalize_for_classification(text)
    if not norm:
        return []
    return [name for name, pat in _SYMPTOM_RULES if pat.search(norm)]


def extract_urgency_indicators(text: str) -> list[str]:
    norm = normalize_for_classification(text)
    if not norm:
        return []
    hits: list[str] = []
    for w in URGENT:
        wn = normalize_for_classification(w)
        if not wn:
            continue
        pat = re.compile(rf"(?<![a-z0-9]){re.escape(wn)}(?![a-z0-9])", re.IGNORECASE) if wn.isascii() else re.compile(re.escape(wn))
        if pat.search(norm) and w not in hits:
            hits.append(w)
    if re.search(r"\b(?:school|hospital|clinic|children|elderly|highway|main\s+road|traffic)\b", norm):
        for kw in ("school", "hospital", "clinic", "children", "elderly", "highway"):
            if re.search(rf"\b{kw}\b", norm) and kw not in hits:
                hits.append(kw)
    return hits[:8]


def _normalize_manual(val: str | None, max_len: int) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", val)).strip()
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_len] if cleaned else None


def _has_usable_location(loc: dict[str, str | None]) -> bool:
    return any(bool(loc.get(k)) for k in ("area", "ward", "street", "landmark", "exact_address"))


_ASSET_LABELS: dict[str, dict[str, str]] = {
    "storm_drain": {"en": "storm drain", "hi": "बरसाती नाला", "mr": "पावसाळी नाला"},
    "drainage_pipe": {"en": "drainage pipe", "hi": "ड्रेनेज पाइप", "mr": "ड्रेनेज पाईप"},
    "water_pipe": {"en": "water pipe", "hi": "पानी की पाइप", "mr": "पाण्याची पाईप"},
    "water_tap": {"en": "water tap", "hi": "नल", "mr": "नळ"},
    "street_lamp": {"en": "street lamp", "hi": "स्ट्रीट लाइट", "mr": "पथदिवा"},
    "transformer": {"en": "transformer", "hi": "ट्रांसफॉर्मर", "mr": "ट्रान्सफॉर्मर"},
    "electric_wire": {"en": "electric wire", "hi": "बिजली का तार", "mr": "विद्युत तार"},
    "dustbin": {"en": "dustbin", "hi": "कूड़ादान", "mr": "कचराकुंडी"},
    "sewer_gutter": {"en": "sewer / gutter", "hi": "सीवर / नाली", "mr": "गटार / सांडपाणी वाहिनी"},
    "pothole": {"en": "pothole", "hi": "गड्ढा", "mr": "खड्डा"},
    "road": {"en": "road", "hi": "सड़क", "mr": "रस्ता"},
    "health_facility": {"en": "health facility", "hi": "स्वास्थ्य केंद्र / अस्पताल", "mr": "आरोग्य केंद्र / रुग्णालय"},
    "garbage_pile": {"en": "garbage pile", "hi": "कचरे का ढेर", "mr": "कचऱ्याचा ढीग"},
    "power_supply": {"en": "power supply", "hi": "बिजली आपूर्ति", "mr": "वीज पुरवठा"},
}

_SYMPTOM_LABELS: dict[str, dict[str, str]] = {
    "leaking": {"en": "leaking", "hi": "रिसाव", "mr": "गळती"},
    "burst": {"en": "burst / damaged", "hi": "टूटा / फटा हुआ", "mr": "फुटलेला / खराब"},
    "overflowing": {"en": "overflowing", "hi": "ओवरफ्लो", "mr": "ओव्हरफ्लो"},
    "waterlogged": {"en": "waterlogged", "hi": "जलभराव", "mr": "पाणी साचणे"},
    "blocked_choked": {"en": "blocked / choked", "hi": "जाम / बंद", "mr": "तुंबलेले / बंद"},
    "not_working": {"en": "not working", "hi": "काम नहीं कर रहा", "mr": "बंद / कार्यरत नाही"},
    "uncollected": {"en": "not collected", "hi": "कचरा नहीं उठाया गया", "mr": "कचरा उचलला नाही"},
    "contaminated": {"en": "contaminated / dirty", "hi": "दूषित / गंदा", "mr": "दूषित / गढूळ"},
    "no_supply": {"en": "no supply", "hi": "आपूर्ति बंद", "mr": "पुरवठा बंद"},
    "sparking_hazard": {"en": "sparking / electrical hazard", "hi": "स्पार्किंग / बिजली खतरा", "mr": "स्पार्किंग / विद्युत धोका"},
    "mosquito_breeding": {"en": "mosquito breeding", "hi": "मच्छरों का प्रकोप", "mr": "डासांची उत्पत्ती"},
}

_CATEGORY_LABELS: dict[str, dict[str, str]] = {
    "water": {"en": "water supply", "hi": "जल आपूर्ति", "mr": "पाणीपुरवठा"},
    "roads": {"en": "roads", "hi": "सड़क", "mr": "रस्ते"},
    "sanitation": {"en": "sanitation", "hi": "स्वच्छता", "mr": "स्वच्छता"},
    "electricity": {"en": "electricity", "hi": "बिजली", "mr": "वीज"},
    "health": {"en": "public health", "hi": "जन स्वास्थ्य", "mr": "सार्वजनिक आरोग्य"},
    "other": {"en": "general", "hi": "सामान्य", "mr": "सर्वसाधारण"},
}

_SUBCATEGORY_LABELS: dict[str, dict[str, str]] = {
    "leakage": {"en": "water leakage", "hi": "पानी का रिसाव", "mr": "पाणी गळती"},
    "no_supply": {"en": "no water supply", "hi": "पानी की आपूर्ति नहीं", "mr": "पाणीपुरवठा बंद"},
    "contaminated": {"en": "contaminated water", "hi": "दूषित पानी", "mr": "दूषित पाणी"},
    "pothole": {"en": "pothole", "hi": "गड्ढा", "mr": "खड्डा"},
    "damaged": {"en": "damaged road", "hi": "खराब सड़क", "mr": "खराब रस्ता"},
    "garbage": {"en": "garbage", "hi": "कचरा", "mr": "कचरा"},
    "drainage": {"en": "drainage", "hi": "नाली / ड्रेनेज", "mr": "गटार / सांडपाणी"},
    "streetlight": {"en": "streetlight", "hi": "स्ट्रीट लाइट", "mr": "पथदिवा"},
    "outage": {"en": "power cut", "hi": "बिजली कटौती", "mr": "वीज खंडित"},
    "hazard": {"en": "electrical hazard", "hi": "विद्युत खतरा", "mr": "विद्युत धोका"},
    "mosquito": {"en": "mosquitoes", "hi": "मच्छर", "mr": "डास"},
    "facility": {"en": "health facility", "hi": "स्वास्थ्य सुविधा", "mr": "आरोग्य सुविधा"},
    "general": {"en": "general", "hi": "सामान्य", "mr": "सर्वसाधारण"},
}

_NEAR_WORD: dict[str, str] = {"en": "near", "hi": "के पास", "mr": "जवळ"}


def _build_main_problem(category: str, subcategory: str, asset: str | None, symptoms: list[str], original: str, lang: str = "en") -> str:
    l = lang if lang in ("en", "hi", "mr") else "en"
    if category == "other" and not asset and not symptoms:
        snippet = " ".join(original.split())[:100]
        return snippet + ("…" if len(original) > 100 else "")
    parts = []
    if asset:
        parts.append(_ASSET_LABELS.get(asset, {}).get(l, asset.replace("_", " ")))
    elif category != "other":
        if subcategory != "general":
            parts.append(_SUBCATEGORY_LABELS.get(subcategory, {}).get(l, subcategory.replace("_", " ")))
        else:
            parts.append(_CATEGORY_LABELS.get(category, {}).get(l, category))
    if symptoms:
        sym = symptoms[0]
        parts.append(_SYMPTOM_LABELS.get(sym, {}).get(l, sym.replace("_", " ")))
    return " - ".join(parts) if parts else _CATEGORY_LABELS.get(category, {}).get(l, category)


def _build_summary(main_problem: str, loc: dict[str, str | None], duration: str | None, original: str, lang: str = "en") -> str:
    l = lang if lang in ("en", "hi", "mr") else "en"
    base = main_problem[:90] if main_problem else " ".join(original.split())[:90]
    loc_part = ""
    if loc.get("ward"):
        loc_part = loc["ward"]
    elif loc.get("area"):
        loc_part = loc["area"]
    elif loc.get("landmark"):
        if l == "en":
            loc_part = f"{_NEAR_WORD[l]} {loc['landmark']}"
        else:
            loc_part = f"{loc['landmark']} {_NEAR_WORD[l]}"
    elif loc.get("street"):
        loc_part = loc["street"]
    if loc_part and duration:
        tail = f"{loc_part} ({duration})"
    elif loc_part:
        tail = loc_part
    elif duration:
        tail = f"({duration})"
    else:
        tail = ""
    summary = f"{base} — {tail}" if tail else base
    return summary[:160]


def validate_llm_understanding(raw: object) -> dict | None:
    """Strictly validate optional Gemini understanding JSON and strip unexpected keys."""
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    cat = raw.get("category")
    sub = raw.get("subcategory")
    if isinstance(cat, str) and cat in CATEGORIES:
        out["category"] = cat
        if isinstance(sub, str) and (sub in CATEGORIES[cat]["subs"] or sub == "general"):
            out["subcategory"] = sub
    if isinstance(raw.get("summary"), str) and raw["summary"].strip():
        out["summary"] = " ".join(raw["summary"].split())[:160]
    if isinstance(raw.get("main_problem"), str) and raw["main_problem"].strip():
        out["main_problem"] = " ".join(raw["main_problem"].split())[:120]
    if isinstance(raw.get("affected_asset"), str) and raw["affected_asset"].strip():
        out["affected_asset"] = " ".join(raw["affected_asset"].split())[:80]
    if isinstance(raw.get("symptoms"), list):
        out["symptoms"] = [" ".join(str(x).split())[:60] for x in raw["symptoms"][:8] if isinstance(x, str) and x.strip()]
    if isinstance(raw.get("duration"), str) and raw["duration"].strip():
        out["duration"] = " ".join(raw["duration"].split())[:80]
    if isinstance(raw.get("location"), dict):
        loc_out = {}
        for k, mlen in (("area", 120), ("street", 120), ("landmark", 120), ("ward", 40), ("exact_address", 200)):
            v = raw["location"].get(k)
            if isinstance(v, str) and v.strip():
                loc_out[k] = " ".join(v.split())[:mlen]
        if loc_out:
            out["location"] = loc_out
    if isinstance(raw.get("sensitive"), bool):
        out["sensitive"] = raw["sensitive"]
    return out or None


def build_understanding(
    original_text: str,
    classification: dict,
    detected_lang: str,
    manual_location: dict[str, str | None] | None = None,
    clarification_answer: str = "",
    overrides: dict[str, str | None] | None = None,
    sensitive: bool = False,
    llm_understanding: dict | None = None,
    llm_understanding_failed: bool = False,
    offline_classification: dict | None = None,
    display_lang: str | None = None,
    effective_dept_map: dict[str, str] | None = None,
    effective_taxonomy: dict[str, list[str]] | None = None,
    asked_questions: list[str] | None = None,
    severity: str = "medium",
    recurrence_count: int = 0,
    duplicate_count: int = 0,
) -> dict:
    """Construct structured Task 2 complaint understanding integrated with Task 1 classification."""
    manual_location = manual_location or {}
    overrides = overrides or {}
    safe_lang = detected_lang if detected_lang in ("en", "hi", "mr") else "en"
    summary_lang = display_lang if display_lang in ("en", "hi", "mr") else safe_lang

    # Avoid duplicating clarification text if already included verbatim in original_text.
    clean_clarify = " ".join((clarification_answer or "").split())
    norm_orig = normalize_for_classification(original_text or "")
    if clean_clarify and normalize_for_classification(clean_clarify) in norm_orig:
        analysis_text = original_text or ""
        effective_clarify = clean_clarify
    elif clean_clarify:
        analysis_text = f"{original_text} {clean_clarify}".strip()
        effective_clarify = clean_clarify
    else:
        analysis_text = original_text or ""
        effective_clarify = ""

    extracted_loc = extract_location(analysis_text)
    validated_llm = validate_llm_understanding(llm_understanding) if llm_understanding is not None else None
    llm_loc = dict((validated_llm or {}).get("location", {}))

    # Word-boundary anti-hallucination guard: reject partial/trivial LLM values (e.g. "Ward 1" in "Ward 12", "in").
    norm_analysis = normalize_for_classification(analysis_text)
    for k, v in list(llm_loc.items()):
        if not v:
            llm_loc.pop(k, None)
            continue
        if k == "area":
            cleaned_v = _clean_area(v)
        elif k == "street":
            cleaned_v = _clean_street(v)
        elif k == "landmark":
            cleaned_v = _clean_landmark(v)
        else:
            cleaned_v = _clean_extracted(v, max_len=200 if k == "exact_address" else 120)
        if not cleaned_v or not _is_grounded_in_text(cleaned_v, norm_analysis, min_len=3):
            llm_loc.pop(k, None)
        else:
            llm_loc[k] = cleaned_v

    merged_loc: dict[str, str | None] = {}
    manual_used: dict[str, str] = {}
    extracted_used: dict[str, str] = {}
    for k, mlen in (("area", 120), ("street", 120), ("landmark", 120), ("ward", 40), ("exact_address", 200)):
        mval = _normalize_manual(manual_location.get(k), mlen)
        if mval:
            merged_loc[k] = mval
            manual_used[k] = mval
        elif extracted_loc.get(k):
            merged_loc[k] = extracted_loc[k]
            extracted_used[k] = extracted_loc[k]  # type: ignore[assignment]
        elif llm_loc.get(k):
            merged_loc[k] = llm_loc[k]
            extracted_used[k] = llm_loc[k]
        else:
            merged_loc[k] = None

    # Task 1 baseline classification.
    t1_cat = classification.get("category", "other")
    t1_sub = classification.get("subcategory", "general")
    t1_conf = float(classification.get("confidence", 0.0) or 0.0)
    t1_conf_type = classification.get("confidence_type", "heuristic_uncalibrated")
    t1_uncertain = bool(classification.get("uncertain", False))
    t1_reason = classification.get("reason", "")
    multiple_issues = bool(classification.get("multiple_issues", False))
    detected_issues = list(classification.get("detected_issues") or [])
    secondary_issues = list(classification.get("secondary_issues") or [])

    # Cross-check against the ORIGINAL offline Task 1 classifier output (not only Gemini-overwritten classify).
    baseline = offline_classification or classification
    base_cat = baseline.get("category", t1_cat)
    base_sub = baseline.get("subcategory", t1_sub)
    disagreements: list[dict] = []
    if (t1_cat, t1_sub) != (base_cat, base_sub):
        disagreements.append({
            "source": "classify_llm_vs_offline",
            "task1": {"category": base_cat, "subcategory": base_sub},
            "understanding": {"category": t1_cat, "subcategory": t1_sub},
        })
    if validated_llm and "category" in validated_llm:
        llm_cat = validated_llm["category"]
        llm_sub = validated_llm.get("subcategory") or "general"
        if llm_cat != base_cat or llm_sub != base_sub:
            disagreements.append({
                "source": "understanding_llm_vs_offline",
                "task1": {"category": base_cat, "subcategory": base_sub},
                "understanding": {"category": llm_cat, "subcategory": llm_sub},
            })

    # Apply explicit citizen category/subcategory overrides safely.
    final_cat, final_sub = t1_cat, t1_sub
    citizen_overrode_category = False
    ov_cat = overrides.get("category")
    ov_sub = overrides.get("subcategory")
    allowed_tax = effective_taxonomy if effective_taxonomy else {c: list(i["subs"]) for c, i in CATEGORIES.items()}
    if isinstance(ov_cat, str) and ov_cat in allowed_tax:
        final_cat = ov_cat
        citizen_overrode_category = True
        cat_subs = allowed_tax[final_cat] or ["general"]
        if isinstance(ov_sub, str) and (ov_sub in cat_subs or ov_sub == "general"):
            final_sub = ov_sub
        elif ov_cat != t1_cat:
            final_sub = "general" if len(cat_subs) > 1 else cat_subs[0]

    # Anti-hallucination guard for LLM duration: word-boundary + time-unit grounded in text.
    duration = extract_duration(analysis_text)
    if not duration and validated_llm and validated_llm.get("duration"):
        cand_dur = validated_llm["duration"].strip()
        if _is_grounded_in_text(cand_dur, norm_analysis, min_len=3, require_time_unit=True):
            duration = cand_dur

    asset = extract_affected_asset(analysis_text) or ((validated_llm or {}).get("affected_asset"))
    symptoms = extract_symptoms(analysis_text)
    if not symptoms and validated_llm and validated_llm.get("symptoms"):
        symptoms = validated_llm["symptoms"]
    urgency_indicators = extract_urgency_indicators(analysis_text)
    public_impact = extract_public_impact(analysis_text)
    conflicts = detect_conflicts(analysis_text, manual_location)
    has_pattern = bool(_PATTERN_TERM_RE.search(analysis_text))
    final_dept = (effective_dept_map or {}).get(final_cat, CATEGORIES.get(final_cat, CATEGORIES["other"])["dept"])
    main_problem = (
        (validated_llm or {}).get("main_problem")
        or _build_main_problem(final_cat, final_sub, asset, symptoms, original_text, lang=summary_lang)
    )
    summary = (
        (validated_llm or {}).get("summary")
        or _build_summary(main_problem, merged_loc, duration, original_text, lang=summary_lang)
    )

    # Determine genuinely necessary missing information (never demand photo, GPS, or exact address).
    missing_information: list[str] = []
    if conflicts:
        missing_information.append("conflict_location")
    needs_field_location = (final_cat in _NEEDS_LOCATION_CATEGORIES) or bool(asset) or bool(symptoms)
    if needs_field_location and not _has_usable_location(merged_loc):
        missing_information.append("location")
    if len(analysis_text.strip()) < 20 or (t1_reason == "insufficient_evidence" and not citizen_overrode_category and not asset):
        missing_information.append("details")
    if multiple_issues and not citizen_overrode_category and t1_reason in ("multiple_issues_ambiguous", "multiple_issues_review_recommended"):
        missing_information.append("multiple_issues")
    if (t1_uncertain or bool(disagreements)) and not citizen_overrode_category and "multiple_issues" not in missing_information and "details" not in missing_information:
        if t1_reason in ("ambiguous_tie", "category_only_no_subcategory_match", "low_confidence") or bool(disagreements):
            missing_information.append("category_confirmation")

    # Ask at most ONE clear, localized question at a time without repeating already-asked items.
    asked_set = {str(x).strip() for x in (asked_questions or []) if isinstance(x, str) and x.strip()}
    clarification_key = None
    clarification_question = None
    if missing_information:
        top_missing = next((k for k in missing_information if k not in asked_set), None)
        if top_missing is not None:
            clarification_key = top_missing
            clarification_question = _QUESTIONS.get(top_missing, _QUESTIONS["details"])[safe_lang]

    clarification_required = bool(clarification_question)

    # Smart conversational follow-up queue (optional enrichment after required info is present).
    follow_up_key = clarification_key
    follow_up_question = clarification_question
    if follow_up_question is None:
        optional_candidates: list[str] = []
        if not duration and "duration" not in asked_set:
            optional_candidates.append("duration")
        if (
            final_cat in ("water", "electricity", "sanitation")
            and not has_pattern
            and "severity_pattern" not in asked_set
        ):
            optional_candidates.append("severity_pattern")
        if recurrence_count > 0 and "recurrence_confirm" not in asked_set:
            optional_candidates.append("recurrence_confirm")
        if optional_candidates:
            follow_up_key = optional_candidates[0]
            follow_up_question = _QUESTIONS[follow_up_key][safe_lang]

    # Explicit field provenance: 'explicit' | 'inferred' | 'missing' | 'uncertain'
    def _loc_prov(k: str) -> str:
        if k in manual_used:
            return "explicit"
        if any(cf["field"] == k for cf in conflicts):
            return "uncertain"
        if k in extracted_used:
            return "inferred"
        return "missing"

    field_provenance: dict[str, str] = {
        "main_problem": "inferred" if main_problem else "missing",
        "category": "explicit" if citizen_overrode_category else ("uncertain" if (t1_uncertain or disagreements) else "inferred"),
        "subcategory": "explicit" if citizen_overrode_category and overrides.get("subcategory") else ("uncertain" if (t1_uncertain or disagreements) else "inferred"),
        "department": "explicit" if citizen_overrode_category else ("uncertain" if (t1_uncertain or disagreements) else "inferred"),
        "area": _loc_prov("area"),
        "ward": _loc_prov("ward"),
        "street": _loc_prov("street"),
        "landmark": _loc_prov("landmark"),
        "exact_address": _loc_prov("exact_address"),
        "duration": "inferred" if duration else "missing",
        "affected_asset": "inferred" if asset else "missing",
        "symptoms": "inferred" if symptoms else "missing",
        "severity": "inferred" if (urgency_indicators or severity == "high") else "uncertain",
        "public_impact": "inferred" if public_impact else "missing",
    }

    sufficient_info = not missing_information
    conversation_status = (
        "needs_info" if missing_information
        else "needs_confirmation" if follow_up_question
        else "ready_for_review"
    )
    understanding_source = (
        "gemini_validated" if validated_llm
        else "offline_fallback" if llm_understanding_failed
        else "offline_rules"
    )
    pipeline_stages = [
        {"stage": 1, "name": "speech_transcription", "status": "external_or_text"},
        {"stage": 2, "name": "language_detection", "status": "ok", "value": safe_lang},
        {"stage": 3, "name": "complaint_understanding", "status": "ok", "source": understanding_source},
        {"stage": 4, "name": "information_extraction", "status": "ok"},
        {"stage": 5, "name": "missing_info_detection", "status": "needs_input" if missing_information else "complete"},
        {"stage": 6, "name": "category_department_validation", "status": "uncertain" if (t1_uncertain or disagreements) and not citizen_overrode_category else "ok"},
        {"stage": 7, "name": "duplicate_recurrence_analysis", "status": "match_found" if (duplicate_count > 0 or recurrence_count > 0) else "none"},
        {"stage": 8, "name": "severity_urgency_assessment", "status": "ok", "value": severity},
        {"stage": 9, "name": "final_complaint_summary", "status": conversation_status},
    ]

    # Human review is strictly reserved for genuinely sensitive complaints — NEVER uncertainty,
    # multiple issues, missing location, or Gemini failure.
    final_sensitive = bool(sensitive or (validated_llm or {}).get("sensitive", False))
    human_review_required = bool(final_sensitive)

    uncertainty_reason = (
        "understanding_classifier_disagreement" if disagreements and not citizen_overrode_category
        else t1_reason if (t1_uncertain and not citizen_overrode_category)
        else ""
    )

    from services import ai as _ai_mod

    languages_detected, code_switched = _ai_mod.detect_languages_in_text(analysis_text, safe_lang)

    return {
        "original_text": original_text,
        "summary": summary,
        "language": safe_lang,
        "languages_detected": languages_detected,
        "code_switched": code_switched,
        "main_problem": main_problem,
        "category": final_cat,
        "subcategory": final_sub,
        "department": final_dept,
        "affected_asset": asset,
        "symptoms": symptoms,
        "duration": duration,
        "location": merged_loc,
        "area": merged_loc["area"],
        "street": merged_loc["street"],
        "landmark": merged_loc["landmark"],
        "ward": merged_loc["ward"],
        "exact_address": merged_loc["exact_address"],
        "multiple_issues": multiple_issues,
        "detected_issues": detected_issues,
        "secondary_issues": secondary_issues,
        "urgency_indicators": urgency_indicators,
        "severity": severity,
        "public_impact": public_impact,
        "conflicts": conflicts,
        "field_provenance": field_provenance,
        "missing_information": missing_information,
        "clarification_required": clarification_required,
        "clarification_key": clarification_key,
        "clarification_question": clarification_question,
        "follow_up_key": follow_up_key,
        "follow_up_question": follow_up_question,
        "sufficient_info": sufficient_info,
        "conversation_status": conversation_status,
        "pipeline_stages": pipeline_stages,
        "citizen_confirmation_required": True,
        "confidence": t1_conf,
        "confidence_type": t1_conf_type,
        "uncertainty_reason": uncertainty_reason,
        "disagreements": disagreements,
        "provided_information": {
            "original_text": original_text,
            "manual_location": manual_used,
            "clarification_answer": effective_clarify or None,
            "citizen_overrides": {k: v for k, v in overrides.items() if v},
        },
        "inferred_information": {
            "summary": summary,
            "main_problem": main_problem,
            "affected_asset": asset,
            "symptoms": symptoms,
            "duration": duration,
            "extracted_location": extracted_used,
            "category": final_cat,
            "subcategory": final_sub,
            "urgency_indicators": urgency_indicators,
            "public_impact": public_impact,
            "confidence_type": t1_conf_type,
        },
        "sensitive": final_sensitive,
        "human_review_required": human_review_required,
        "understanding_source": understanding_source,
    }
