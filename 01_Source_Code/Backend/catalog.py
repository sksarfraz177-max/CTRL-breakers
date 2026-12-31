"""Category Master: department, SLA hours, complexity and multilingual keywords."""

import re
import unicodedata

CATEGORIES = {
    "water": {
        "dept": "Water Supply",
        "sla": 48,
        "subs": {
            "leakage": [
                "leak", "leaks", "leaking", "leakage", "leaked", "burst", "rupture", "pipe", "pipeline",
                "water line", "water pipe", "main line", "dripping", "drip", "seepage", "water seepage",
                "overhead tank", "broken pipe", "valve leak", "tap leaking", "pipe burst", "pipe broken",
                "गळत", "गळती", "गळते", "गळतोय", "पाणी गळत", "पाइप लीक", "पाईप फुटली", "पाईप फुटला",
                "लीक", "लीकेज", "रिसाव", "फुटली", "फटी", "टपक रहा", "पाणी वाया", "पाइप फूट",
                "galti", "gal raha", "gal rahi", "paani gal", "pani gal", "pipe futli", "pipe phat",
                "pipe leak", "paani beh raha", "pani beh raha", "pani tapak", "paani tapak", "seep",
                "leking", "leekage", "likage", "leakege", "leek", "pipline", "pipe line",
                "pani lik", "paani lik", "galtoy", "galti aahe", "pipe phutla", "pipe footla",
            ],
            "no_supply": [
                "no water", "water supply", "no supply", "water shortage", "shortage of water",
                "dry tap", "tap dry", "low pressure", "no drinking water", "water cut", "water not coming",
                "tap", "taps", "water tanker", "irregular water", "supply stopped",
                "पाणी येत नाही", "पाणी पुरवठा", "पाणीपुरवठा", "पाणी बंद", "पाणी नाही", "कमी दाब",
                "पानी नहीं", "पानी आपूर्ति", "पानी बंद", "पानी की कमी", "नल सूखा", "नळ", "नल",
                "pani nahi", "paani nahi", "pani band", "paani band", "nal band", "nal sukha",
                "paani nahi aa raha", "pani nahi aa raha", "pani yet nahi", "paani yet nahi",
                "paani purvatha", "pani purvatha", "no paani", "no pani",
                "no watar", "no woter", "water supply band", "pani yet nahiye", "paani nahi yet",
                "pani nahi aa rha", "nal dry",
            ],
            "contaminated": [
                "dirty water", "contaminated", "contamination", "muddy water", "polluted water",
                "smelly water", "foul water", "unsafe water", "bad smell water", "yellow water",
                "brown water", "turbid water", "drinking water dirty", "black water", "impure water",
                "दूषित पाणी", "दूषित पानी", "दूषित", "गढूळ", "गढूळ पाणी", "गंदा पानी",
                "अस्वच्छ पाणी", "घाण पाणी", "दुर्गंधी पाणी", "मटमैला पानी",
                "ganda pani", "ganda paani", "gadhul pani", "gadhul paani", "dushit pani", "dushit paani",
                "badbu pani", "smelly tap water",
                "dirtty water", "mudy water", "contaminted", "paani kharab", "pani kharab", "gandaa pani",
            ],
        },
        "words": ["water", "watar", "woter", "drinking water", "pipeline", "pipline", "पाणी", "पाण्याचे", "पाण्या", "पानी", "pani", "paani"],
    },
    "roads": {
        "dept": "Public Works",
        "sla": 168,
        "subs": {
            "pothole": [
                "pothole", "potholes", "big hole", "deep hole", "huge hole", "hole on road",
                "hole on highway", "hole in road", "road pit", "crater", "craters", "broken tarmac",
                "tarmac", "asphalt", "road hole", "pit on road", "sinkhole",
                "खड्डा", "खड्डे", "खड्ड्या", "खड्ड्यांमुळे", "रस्त्यावर खड्डा", "रस्त्यावर खड्डे",
                "गड्ढा", "गड्ढे", "गड्ढों", "सड़क पर गड्ढा", "सड़क में गड्ढा", "गड्डा", "गड्डे", "गड्डों",
                "khadda", "khadde", "khaddyat", "khaddya", "gaddha", "gaddhe", "gaddha ho gaya",
                "pothol", "pot hole", "pot holes", "pot whole", "pot wholes", "potholls", "khaddaa", "khadday", "khadde padle",
                "gadda", "gadde", "gaddha pad", "road pe gaddha", "road var khadda", "rastyavar khadde",
            ],
            "damaged": [
                "road damage", "damaged road", "broken road", "bad road", "cracked road",
                "uneven road", "unpaved road", "sunken road", "cave in", "caved in", "washed away",
                "footpath", "broken footpath", "pavement", "speed breaker", "broken divider",
                "manhole cover broken", "open manhole on road", "open man hole", "man hole open", "highway", "flyover", "culvert",
                "रस्ता खराब", "खराब रस्ता", "रस्ता तुटला", "रस्ता खचला", "फुटपाथ",
                "सड़क टूटी", "सड़क खराब", "टूटी सड़क", "खराब सड़क", "धंसी सड़क",
                "rasta kharab", "rasta tutla", "kharab rasta", "sadak tuti", "sadak tooti", "sadak kharab",
                "kharab sadak", "tuti sadak", "footpath tutla",
                "rod damage", "brokn road", "road kharab", "road tutla", "rasta kharaab", "rasta tutlay", "sadak kharaab",
            ],
        },
        "words": ["road", "roads", "rood", "highway", "street", "footpath", "tarmac", "asphalt", "pavement",
                  "रस्ता", "रस्त्या", "रस्त्यावर", "रोड", "रोडवर", "सड़क", "सड़कें", "sadak", "rasta", "raste", "rastyavar"],
    },
    "sanitation": {
        "dept": "Sanitation",
        "sla": 48,
        "subs": {
            "garbage": [
                "garbage", "trash", "waste", "rubbish", "litter", "littering", "dustbin", "dustbins",
                "garbage bin", "trash bin", "waste bin", "bin overflowing", "overflowing dustbin", "dustbin overflowing",
                "dumping", "garbage dump", "garbage pile", "pile of garbage", "garbage collection",
                "waste collection", "not collected", "not picked up", "uncollected", "garbage truck",
                "dead animal", "debris", "foul smell garbage", "garbage blocking", "trash blocking",
                "कचरा", "कचराकुंडी", "कचरा गाडी", "कचरा उचलला नाही", "कचरा साचला", "कचऱ्याचा",
                "कूड़ा", "कूड़ादान", "कचरा नहीं उठाया", "कूड़ा नहीं उठाया", "डस्टबिन", "गंदगी का ढेर",
                "kachra", "kachara", "kachra gadi", "kachra nahi", "kachra uthaya", "kooda", "kuda",
                "kooda nahi", "kuda nahi", "kuda kachra", "kooda kachra", "kooda uthaya", "kuda uthaya",
                "kooda daan", "kudadan", "kachrakundi", "gandagi",
                "garbag", "garbege", "garbaje", "katchra", "kacharaa", "kuda kachara", "dust bin",
                "kachra nahi uthlay", "kachra uchlala nahi", "kachra saachla", "safai nahi",
            ],
            "drainage": [
                "drain", "drains", "drainage", "storm drain", "sewage", "sewer", "sewerage",
                "gutter", "gutters", "clogged gutter", "choked drain", "choked storm drain",
                "choked gutter", "drain blockage", "blocked drain", "blocked gutter", "blocked sewer",
                "drain overflowing", "overflowing drain", "overflowing gutter", "overflowing sewer",
                "sewage overflow", "sewer overflow", "wastewater", "sludge", "manhole overflow",
                "stormwater drain", "clogged drain", "open drain", "manhole", "man hole", "drain choke",
                "गटार", "गटारे", "गटार तुंबले", "गटार भरले", "गटाराचे", "सांडपाणी", "ड्रेनेज",
                "नाली", "नाला", "नाली जाम", "नाली बंद", "नाली ओवरफ्लो", "सीवर", "सीवेज", "जलनिकासी",
                "gatar", "gutter", "gatar band", "gatar jam", "gatar tumbale", "tumbale",
                "nali", "naali", "nala", "naala", "nali jam", "naali jam", "nali band", "naali band",
                "sewer jam", "nala choke", "drain choked", "drainage block", "sandpani",
                "draineg", "dranage", "drenage", "guter", "gatter", "guttar", "sewar", "sewerge",
                "chocked drain", "blocked draine", "gatar tumbala", "gatar band aahe", "over flowing drain",
            ],
        },
        "words": ["sanitation", "hygiene", "sweeping", "cleanliness", "cleaning", "clean", "dirty",
                  "swachhata", "safai", "safaai", "svachhta", "स्वच्छता", "सफाई", "घाण", "गंदगी", "दुर्गंधी"],
    },
    "electricity": {
        "dept": "Electricity",
        "sla": 24,
        "subs": {
            "streetlight": [
                "streetlight", "streetlights", "street light", "street lights", "street lamp",
                "street lamps", "lamp post", "lamppost", "road light", "pole light", "street bulb",
                "broken lamp", "dark street", "dark road", "led street light", "tube light",
                "light not working", "lamp not working", "lights not working", "bulbs fused",
                "पथदिवा", "पथदिवे", "स्ट्रीट लाइट", "स्ट्रीटलाइट", "दिवे बंद", "दिवा बंद",
                "पोल लाइट", "खंभे की लाइट", "स्ट्रीट लैंप", "बत्ती बंद",
                "diwa band", "dive band", "pole ki light", "raste chi light", "sadak ki light",
                "street bulb", "bulb fused", "streetlite", "stret light", "streat light", "street lyt",
                "bulb fuzed", "lite band", "light band aahe",
            ],
            "outage": [
                "power cut", "power outage", "outage", "blackout", "no electricity", "no power",
                "electricity cut", "electricity supply", "supply interrupted", "power failure",
                "power supply", "power gone", "light gone", "no current", "transformer",
                "transformer blast", "transformer damaged", "transformer burnt", "transformer fault",
                "substation", "feeder", "low voltage", "high voltage", "voltage fluctuation",
                "phase cut", "frequent tripping", "tripping", "power trip", "electricity off",
                "electricity interrupted", "no light since",
                "वीज गेली", "वीज पुरवठा", "वीज खंडित", "वीज बंद", "ट्रान्सफॉर्मर", "वीज नाही",
                "बिजली कट", "बिजली नहीं", "बिजली गुल", "बिजली आपूर्ति", "बिजली बंद", "ट्रांसफॉर्मर",
                "बत्ती गुल", "लाइट गई", "लाइट गेली", "वोल्टेज",
                "vij geli", "vij nahi", "vij band", "vij purvatha", "bijli nahi", "bijli gayi",
                "bijli cut", "bijli band", "bijli gul", "light gayi", "light geli", "power nahi",
                "transformer kharab", "transformer jal",
                "blakout", "powercut", "powr cut", "no lite", "bijli gayee", "bijli gul ho gayi",
                "bati band", "bati gul", "bati nahi", "batti band", "batti gul", "batti nahi",
                "vij geli aahe", "vij band aahe", "light nahi aahe", "light nahi hai", "lite geli", "lite gayi",
                "transfarmer", "transfomer",
            ],
            "hazard": [
                "live wire", "open wire", "dangling wire", "loose wire", "broken wire",
                "hanging wire", "hanging cable", "exposed wire", "short circuit", "spark",
                "sparking", "sparks", "electric shock", "electrical hazard", "electric hazard", "electrocution", "shock hazard",
                "fire from wire", "burning wire", "pole shock", "fallen wire", "snapped wire",
                "तार तुटली", "तार लटकत", "उघडी तार", "शॉर्ट सर्किट", "स्पार्क", "विद्युत धक्का",
                "तार टूटा", "खुली तार", "लटकता तार", "करंट", "शॉक", "शॉर्ट सर्किट",
                "tar tutli", "taar tooti", "khula taar", "current lag",
                "current aa raha", "wire tutli", "wire spark",
                "short cirkit", "live wair", "wire hanging", "current lagto", "shock lagta",
            ],
        },
        "words": ["electric", "electricity", "elecricity", "electricty", "electrisity", "electrical", "power", "voltage", "wire", "cable",
                  "lamp", "bulb", "light", "lights", "transformer", "वीज", "बिजली", "लाईट", "लाइट", "bijli", "vij"],
    },
    "health": {
        "dept": "Health",
        "sla": 72,
        "subs": {
            "mosquito": [
                "mosquito", "mosquitoes", "dengue", "malaria", "chikungunya", "mosquito breeding",
                "stagnant water", "fogging", "pest", "flies", "rodent", "rats", "disease outbreak",
                "डास", "डासांचा", "मच्छर", "डेंग्यू", "डेंगू", "मलेरिया", "फॉगिंग", "रोगराई",
                "daas", "das", "machhar", "machchar", "dengue", "malaria", "fogging",
                "mosqito", "mosquitos", "masquito", "mosqueto", "dengu", "dengi", "maleria", "foging", "machar", "daas vadle",
            ],
            "facility": [
                "hospital", "clinic", "phc", "dispensary", "ambulance", "doctor", "doctors",
                "medicine", "medicines", "vaccination", "medical", "health center", "health centre",
                "ward clinic", "primary health", "no doctor", "shortage of medicine",
                "दवाखाना", "रुग्णालय", "अस्पताल", "क्लिनिक", "डॉक्टर", "औषधे", "दवाई", "एम्बुलेंस",
                "आरोग्य केंद्र", "स्वास्थ्य केंद्र",
                "dawakhana", "aspatal", "doctor nahi", "dawai nahi", "ambulance nahi",
                "hospitel", "clinc", "docter", "ambulnce", "dawakhanyat", "aspatal mein",
            ],
        },
        "words": ["health", "medical", "sanitary disease", "infection", "आरोग्य", "स्वास्थ्य", "arogya"],
    },
    "other": {"dept": "General Administration", "sla": 120, "subs": {"general": []}, "words": []},
}

# Tie-breaking safety priority within a category when two subcategories tie identically.
SUBCATEGORY_PRIORITY = {
    "hazard": 3,
    "contaminated": 3,
    "drainage": 2,
    "leakage": 2,
    "pothole": 2,
    "outage": 2,
    "mosquito": 2,
    "garbage": 1,
    "no_supply": 1,
    "damaged": 1,
    "streetlight": 1,
    "facility": 1,
    "general": 0,
}

# Suppress generic tokens inside misleading phrases (e.g., "clean water" != sanitation).
SUPPRESSED_GENERIC_PATTERNS = {
    ("sanitation", "clean"): re.compile(
        r"\bclean\s+(?:drinking\s+)?(?:water|pani|paani)\b|स्वच्छ\s+(?:पाणी|पानी)|साफ\s+(?:पाणी|पानी)",
        re.IGNORECASE,
    ),
    ("sanitation", "dirty"): re.compile(
        r"\bdirty\s+(?:water|pani|paani)\b|गंदा\s+पानी|घाण\s+पाणी",
        re.IGNORECASE,
    ),
    ("roads", "road"): re.compile(
        r"\broad\s+light(?:s)?\b",
        re.IGNORECASE,
    ),
    ("roads", "street"): re.compile(
        r"\bstreet\s*(?:light(?:s)?|lamp(?:s)?|bulb(?:s)?)\b",
        re.IGNORECASE,
    ),
}

# Explicit denial phrases masked ONLY for offline category matching (never for is_sensitive()).
# Preserves positive civic complaints such as "no water", "no electricity", "no power", "no doctor".
NEGATED_TERM_PATTERNS = (
    re.compile(
        r"\b(?:no|without)\s+(?:garbage|trash|waste|rubbish|litter|pothole(?:s)?|drain(?:age)?|sew(?:er|age)|leak(?:s|age)?|mosquito(?:es)?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bnot\s+(?:a\s+|an\s+|any\s+)?(?:garbage|trash|waste|pothole(?:s)?|drain(?:age)?|sew(?:er|age)|leak(?:s|age)?|water\s+leak(?:age)?)\b",
        re.IGNORECASE,
    ),
)

# Linear-time contextual disambiguation rules (NO .* lookaheads -> O(N) guaranteed).
# Each rule is (name, must_patterns, must_not_patterns, {(category, subcategory): delta}).
CONTEXT_RULES = (
    (
        "drainage_dirty_water_overflow",
        (
            re.compile(
                r"\b(?:drain(?:age)?|storm\s+drain|gutter(?:s)?|sewer(?:age)?|sewage|manhole|nala|naala|nali|naali|gatar)\b|गटार|नाली|नाला|सीवर|ड्रेनेज|सांडपाणी",
                re.IGNORECASE,
            ),
            re.compile(
                r"\b(?:dirty\s+water|contaminated|muddy|foul|overflow(?:ing)?|chok(?:ed|ing)|clog(?:ged|ging)|block(?:ed|age|ing)|stagnant|black\s+water|entering)\b|घाण\s*पाणी|गंदा\s*पानी|तुंब|जाम|बंद|ओवरफ्लो",
                re.IGNORECASE,
            ),
        ),
        (
            re.compile(
                r"\b(?:drinking\s+water|drinking\s+tap|from\s+(?:our\s+)?tap|tap\s+water|after\s+drain(?:age)?\s+repair|post\s+drain(?:age)?\s+repair)\b|पिण्याचे\s+पाणी|पीने\s+का\s+पानी",
                re.IGNORECASE,
            ),
        ),
        {("sanitation", "drainage"): 3.5, ("water", "contaminated"): -1.5, ("water", "leakage"): -1.0},
    ),
    (
        "drainage_pipe_burst",
        (
            re.compile(
                r"\b(?:drain(?:age)?|sew(?:er|age|erage)|gutter|storm\s+drain)\s+(?:pipe|line)\b|गटार\w*\s*पाईप|नाली\s*पाइप|सीवर\s*पाइप|ड्रेनेज\s*पाइप",
                re.IGNORECASE,
            ),
        ),
        (),
        {("sanitation", "drainage"): 4.0, ("water", "leakage"): -2.5},
    ),
    (
        "drinking_water_after_repair",
        (
            re.compile(
                r"\b(?:dirty|muddy|contaminated|smelly|foul|yellow|brown|polluted)\s+(?:drinking\s+)?(?:water|tap)\b|\bdrinking\s+(?:water|tap)\b|गंदा\s+पानी|दूषित\s+(?:पाणी|पानी)|गढूळ\s+पाणी",
                re.IGNORECASE,
            ),
            re.compile(
                r"\b(?:drinking|tap|after\s+drain(?:age)?\s+repair|after\s+repair|water\s+supply)\b|पिण्याचे|पीने",
                re.IGNORECASE,
            ),
        ),
        (
            re.compile(
                r"\b(?:overflow(?:ing)?\s+(?:drain|gutter|sewer)|chok(?:ed|ing)\s+(?:drain|gutter)|clog(?:ged|ging)\s+(?:drain|gutter))\b",
                re.IGNORECASE,
            ),
        ),
        {("water", "contaminated"): 3.5, ("sanitation", "drainage"): -2.5},
    ),
    (
        "garbage_blocking_pipe",
        (
            re.compile(
                r"\b(?:garbage|trash|waste|rubbish|litter|kooda|kuda|kachra|kachara)\b|कचरा|कूड़ा",
                re.IGNORECASE,
            ),
            re.compile(
                r"\b(?:block(?:ed|ing|s|age)?|chok(?:ed|ing|s)?|clog(?:ged|ging|s)?|jam(?:med)?|stuck)\b|अडक|जाम|तुंब",
                re.IGNORECASE,
            ),
            re.compile(
                r"\b(?:pipe(?:line)?|water\s+line|tap|drain|gutter)\b|पाईप|पाइप|नळ|नल",
                re.IGNORECASE,
            ),
        ),
        (
            re.compile(
                r"\b(?:leak(?:s|ed|ing|age)?|burst|ruptur(?:e|ed|ing)|dripping|seepage)\b|गळत|गळती|फुटली|लीक|रिसाव",
                re.IGNORECASE,
            ),
        ),
        {("sanitation", "garbage"): 3.0, ("water", "leakage"): -1.5},
    ),
    (
        "street_lamp_asset",
        (
            re.compile(
                r"\b(?:street\s*(?:light(?:s)?|lamp(?:s)?|bulb(?:s)?)|lamp\s*post|lamppost|pole\s+light|road\s+light)\b|पथदिव|स्ट्रीट\s*लाइट|स्ट्रीट\s*लैंप",
                re.IGNORECASE,
            ),
        ),
        (),
        {("electricity", "streetlight"): 2.0, ("electricity", "outage"): -1.0},
    ),
    (
        "transformer_outage",
        (
            re.compile(
                r"\b(?:transformer|substation|feeder|grid)\b|ट्रान्सफॉर्मर|ट्रांसफॉर्मर",
                re.IGNORECASE,
            ),
            re.compile(
                r"\b(?:damage(?:d)?|blast(?:ed)?|burn(?:t|ed|ing)?|fault(?:y)?|fail(?:ed|ure)?|trip(?:ped|ping)?|interrupt(?:ed|ion)?|cut|outage|supply|no\s+power|no\s+electricity)\b|खराब|जळ|जल|बंद|खंडित|कट|आपूर्ति|पुरवठा",
                re.IGNORECASE,
            ),
        ),
        (),
        {("electricity", "outage"): 2.5},
    ),
    (
        "water_leak_root_cause",
        (
            re.compile(
                r"\b(?:leak(?:s|ed|ing|age)?|burst|ruptur(?:e|ed|ing)|dripping|seepage)\b|गळत|गळती|फुटली|लीक|रिसाव",
                re.IGNORECASE,
            ),
            re.compile(
                r"\b(?:water|pipe(?:line)?|tap|main\s+line|tank|pani|paani)\b|पाणी|पानी|नळ|नल|पाईप|पाइप",
                re.IGNORECASE,
            ),
        ),
        (
            re.compile(
                r"\b(?:drain(?:age)?|sew(?:er|age|erage)|gutter)\s+(?:pipe|line)\b|ड्रेनेज\s*पाइप|सीवर\s*पाइप|गटार\w*\s*पाईप",
                re.IGNORECASE,
            ),
        ),
        {("water", "leakage"): 1.0, ("water", "no_supply"): -0.5},
    ),
    (
        "mosquito_stagnant_breeding",
        (
            re.compile(
                r"\b(?:mosquito(?:es)?|dengue|malaria|chikungunya|breeding|fogging|daas|machhar|machchar)\b|डास|मच्छर|डेंग्यू|डेंगू|मलेरिया",
                re.IGNORECASE,
            ),
            re.compile(
                r"\b(?:stagnant|standing|drain|gutter|puddle|water|paani|pani)\b|पाणी|पानी|गटार|नाली",
                re.IGNORECASE,
            ),
        ),
        (),
        {("health", "mosquito"): 2.5},
    ),
    (
        "highway_hole_pothole",
        (
            re.compile(
                r"\b(?:road|highway|tarmac|asphalt|street|sadak|rasta)\b|रस्ता|रस्त्या|सड़क|रोड",
                re.IGNORECASE,
            ),
            re.compile(
                r"\b(?:pothole(?:s)?|pot\s+whole(?:s)?|hole(?:s)?|pit(?:s)?|crater(?:s)?|sinkhole|khadda|khadde|gaddha|gaddhe)\b|खड्ड|गड्ढ|गड्ड",
                re.IGNORECASE,
            ),
        ),
        (
            re.compile(r"\b(?:manhole|man\s+hole)\b", re.IGNORECASE),
        ),
        {("roads", "pothole"): 2.5},
    ),
    (
        "electrical_safety_hazard",
        (
            re.compile(
                r"\b(?:live\s+wire|open\s+(?:electric(?:al)?\s+)?wire|dangling\s+wire|fallen\s+wire|snapped\s+wire|exposed\s+wire|short\s+circuit|spark(?:s|ing)?|electrocution|electric(?:al)?\s+(?:hazard|shock))\b|उघडी\s*तार|तार\s*तुटली|शॉर्ट\s*सर्किट|तार\s*टूटा",
                re.IGNORECASE,
            ),
        ),
        (),
        {("electricity", "hazard"): 3.5},
    ),
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_PUNCT_TO_SPACE_RE = re.compile(r"[^\w\u0900-\u097F]+", re.UNICODE)


def normalize_for_classification(text: str) -> str:
    """Normalize multilingual text for token- and phrase-aware matching."""
    cleaned = unicodedata.normalize("NFKC", text or "")
    cleaned = _ZERO_WIDTH_RE.sub("", cleaned)
    cleaned = _PUNCT_TO_SPACE_RE.sub(" ", cleaned.lower())
    return " ".join(cleaned.split())


def compile_term_pattern(term: str) -> re.Pattern:
    """Compile a word-aware matcher for ASCII terms and token-aware matcher for Devanagari."""
    norm = normalize_for_classification(term)
    if not norm:
        return re.compile(r"(?!x)x")
    escaped = re.escape(norm).replace(r"\ ", r"\s+")
    if norm.isascii():
        return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)
    # Devanagari inflections often attach suffixes directly to nouns/stems (e.g., गळती, खड्ड्यांमुळे).
    return re.compile(rf"(?<![\u0900-\u097F]){escaped}", re.UNICODE)


COMPILED_CATEGORIES = {
    cat: {
        "words": [(w, compile_term_pattern(w)) for w in dict.fromkeys(info["words"])],
        "subs": {
            sub: [
                (k, compile_term_pattern(k), len(normalize_for_classification(k).split()))
                for k in dict.fromkeys(keys)
            ]
            for sub, keys in info["subs"].items()
        },
    }
    for cat, info in CATEGORIES.items()
}

SENSITIVE = [
    # English (unambiguous multi-word phrases and stems; short words use \b regexes below)
    "harass", "assault", "violence", "threat", "bribe", "corrupt", "weapon", "suicide",
    "self-harm", "self harm", "extort", "blackmail", "molest", "kidnap",
    "abduct", "murder", "acid attack", "dowry", "atrocit", "domestic violence",
    "sexual", "death threat", "kill me", "kill him", "kill her",
    # Marathi & Hindi (Devanagari)
    "छळ", "मारहाण", "धमकी", "लाच", "भ्रष्टाचार", "उत्पीड़न", "मारपीट", "रिश्वत", "हिंसा",
    "विनयभंग", "बलात्कार", "अत्याचार", "आत्महत्या", "अपहरण", "खंडणी", "ब्लॅकमेल", "ब्लैकमेल",
    "दहेज", "हुंडा", "हत्या", "खून", "हथियार", "शस्त्र", "अॅसिड", "एसिड", "तेजाब",
    "जातिसूचक", "जातीवाचक", "जातवाचक", "शिव्या", "शिवीगाळ", "लैंगिक", "यौन", "धमक्या", "घूस", "घुसखोरी", "लूट",
    # Romanized Hindi / Marathi / code-mixed
    "dhamki", "dhamka", "maarpeet", "marpeet", "maarhan", "marhan", "rishwat", "laach",
    "bhrashtachar", "utpidan", "atmahatya", "aatmahatya", "apharan", "apaharan", "khandani",
    "hatya", "khoon", "dahej", "hunda", "balatkar", "vinaybhang", "atyachar", "hinsa",
    "ghoos", "hathiyar", "bandook", "chaku", "tejab", "jaan se maar", "jaan se mar",
]

_OBFUSCATED_SEP_RE = re.compile(r"(?<=\b[a-z])[\s._*-]+(?=[a-z]\b)")
_DELEET_TABLE = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "@": "a", "$": "s"})

SENSITIVE_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\bhar+as+(?:ed|ing|ment)?\b",
    r"\bbr[iy]b(?:e|ed|es|ery|ing)\b",
    r"\br[ea]p[ei](?:d|s|st)?\b",
    r"\babus(?:e|ed|es|ing|ive)\b",
    r"\bguns?\b",
    r"\bkn(?:ife|ives)\b",
    r"\bbombs?\b",
    r"\bslurs?\b",
    r"\bcastes?\b",
    r"\bstalk(?:ed|er|ers|ing)\b",
    r"\bstalks?\s+(?:me|her|him|us|my|you)\b",
    r"\bblack[\s._*-]*mail\w*\b",
    r"\bself[\s._*-]*harm\w*\b",
    r"\bacid[\s._*-]*attack\w*\b",
    r"\bdowry|dahej|hunda\b",
    r"\b(?:ri?shw?at|la+ch+|gho+s)\b",
    r"\b(?:dhamk[iy]\w*|dhamka\w*)\b",
    r"\b(?:ma+r[\s._*-]*p[ei]+t|ma+r[\s._*-]*h[ao]+n)\b",
    r"\b(?:a+tmahaty?a|suicid\w*)\b",
    r"\b(?:ap[ao]?haran|kidnap\w*|abduct\w*)\b",
    r"\b(?:bhrashtach?ar\w*|corrupt\w*)\b",
    r"\b(?:at[ty]+ach+ar\w*|utp[ei]+dan|chh?al)\b",
    r"\b(?:jaan|jan)\s+se\s+(?:ma+r|marna|mare)\b",
    r"\b(?:molest\w*|extort\w*|assault\w*|weapon\w*|hathiyar|bandook)\b",
    r"\b(?:murder\w*|hatya|khoon)\b",
    r"\b(?:caste\s*(?:abuse|slur|harass\w*)|ja+ti\s*soochak|ja+tivachak|jatvachak)\b",
))


def normalize_for_safety(text: str) -> str:
    """Normalize Unicode, strip zero-width evasion chars, and lowercase for matching."""
    cleaned = unicodedata.normalize("NFKC", text or "")
    cleaned = _ZERO_WIDTH_RE.sub("", cleaned)
    return " ".join(cleaned.lower().split())


def is_sensitive(text: str) -> bool:
    """Multilingual sensitive-case check across EN, HI, MR, and Romanized variants."""
    norm = normalize_for_safety(text)
    if not norm:
        return False
    compact = _OBFUSCATED_SEP_RE.sub("", norm)
    deleet = compact.translate(_DELEET_TABLE)
    variants = (norm, compact, deleet)
    for term in SENSITIVE:
        t = term.lower()
        if t in norm or (t.isascii() and (t in compact or t in deleet)):
            return True
    return any(p.search(v) for p in SENSITIVE_PATTERNS for v in variants)


URGENT = ["urgent", "danger", "accident", "live wire", "spark", "shock", "flood", "injur", "fire",
          "dhoka", "khatra", "shok", "apghat", "aag",
          "धोका", "अपघात", "तातडी", "खतरा", "दुर्घटना", "तुरंत", "आग"]
