"""Comprehensive offline regression suite across ALL configured categories,
subcategories, languages, typos/STT noise, multi-issue, ambiguity, location, and safety."""
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from catalog import CATEGORIES  # noqa: E402
from services import agents, ai  # noqa: E402

# (text, expected_category, expected_subcategory, expected_department)
CLASSIFICATION_CASES = [
    # --- ROADS: pothole ---
    ("Large pothole near the railway bridge", "roads", "pothole", "Public Works"),
    ("there is an pathole naer shivaji nagar", "roads", "pothole", "Public Works"),
    ("big pot hole and craks on the streat", "roads", "pothole", "Public Works"),
    ("pothole", "roads", "pothole", "Public Works"),
    ("pathole", "roads", "pothole", "Public Works"),
    ("raste me bahut sare gadde pad gaye hai", "roads", "pothole", "Public Works"),
    ("rastyavar mothe khadde padlet gadi chalavna mushkil aahe", "roads", "pothole", "Public Works"),
    ("रस्त्यात मोठे खड्डे पडले आहेत अपघात होत आहेत", "roads", "pothole", "Public Works"),
    ("सड़क पर बहुत गड्ढे हो गए हैं बारिश में पानी भरता है", "roads", "pothole", "Public Works"),
    # --- ROADS: damaged ---
    ("Broken uneven footpath and damaged road divider", "roads", "damaged", "Public Works"),
    ("footpth brokn and uneven roade surface", "roads", "damaged", "Public Works"),
    ("amchya rastyache dambar nighun gele aahe", "roads", "damaged", "Public Works"),
    ("मोहल्ले की सड़कें पूरी तरह से टूट चुकी हैं", "roads", "damaged", "Public Works"),
    ("आमच्या परिसरात रस्ता खराब झाला आहे", "roads", "damaged", "Public Works"),
    # --- WATER: leakage ---
    ("Water pipeline burst and heavy leakage on the corner", "water", "leakage", "Water Supply"),
    ("watre leeking from the main piplne", "water", "leakage", "Water Supply"),
    ("main line pipe phutla aahe ani pani vaya jat aahe", "water", "leakage", "Water Supply"),
    ("हमारे इलाके में पानी की पाइप लीक हो रही है", "water", "leakage", "Water Supply"),
    ("आमच्या भागात पाईप फुटली आहे आणि पाणी गळत आहे", "water", "leakage", "Water Supply"),
    # --- WATER: no_supply ---
    ("No drinking water supply since yesterday morning", "water", "no_supply", "Water Supply"),
    ("ghar mein pani nahi aa raha", "water", "no_supply", "Water Supply"),
    ("paani ki supply bilkul thap hai", "water", "no_supply", "Water Supply"),
    ("sakalpasun nalala pani yet nahi aahe", "water", "no_supply", "Water Supply"),
    ("पीने का पानी बिल्कुल नहीं आ रहा तीन दिनों से", "water", "no_supply", "Water Supply"),
    ("आमच्याकडे दोन दिवसांपासून पाणीपुरवठा बंद आहे", "water", "no_supply", "Water Supply"),
    # --- WATER: contaminated ---
    ("Dirty muddy drinking water coming from the tap", "water", "contaminated", "Water Supply"),
    ("mudy and smelly tap watr coming", "water", "contaminated", "Water Supply"),
    ("nal se bahot ganda aur badbudar pani aa raha hai", "water", "contaminated", "Water Supply"),
    ("amchya bhagat paani gadhul aani ghaan yet aahe", "water", "contaminated", "Water Supply"),
    ("नल में गंदा और बदबूदार पानी आ रहा है", "water", "contaminated", "Water Supply"),
    # --- SANITATION: garbage ---
    ("Garbage has not been collected from our lane for four days", "sanitation", "garbage", "Sanitation"),
    ("garbge not colleted for five dyas", "sanitation", "garbage", "Sanitation"),
    ("amchya gallit khup kachra jama zala aahe", "sanitation", "garbage", "Sanitation"),
    ("kachre ka dher laga hua hai badbu aa rahi hai", "sanitation", "garbage", "Sanitation"),
    ("kachrakundi bharun vahatey koni uchlal nahi", "sanitation", "garbage", "Sanitation"),
    ("आमच्या गल्लीत खूप कचरा जमा झाला आहे", "sanitation", "garbage", "Sanitation"),
    ("गली में कूड़ा नहीं उठाया गया है बदबू आ रही है", "sanitation", "garbage", "Sanitation"),
    # --- SANITATION: drainage ---
    ("Open sewer manhole overflowing onto the lane", "sanitation", "drainage", "Sanitation"),
    ("sewage ovrflowing from manhol near gate", "sanitation", "drainage", "Sanitation"),
    ("nali overflow zali aahe", "sanitation", "drainage", "Sanitation"),
    ("gatar ka pani sadak par beh raha hai", "sanitation", "drainage", "Sanitation"),
    ("gatarachya chambr madhun ghan pani baher yet aahe", "sanitation", "drainage", "Sanitation"),
    ("नालियों में गंदा पानी भर गया है और बदबू आ रही है", "sanitation", "drainage", "Sanitation"),
    ("वॉर्ड 12 मध्ये गटार तुंबले आहे", "sanitation", "drainage", "Sanitation"),
    # --- ELECTRICITY: streetlight ---
    ("Two street lights are fused and the lane is completely dark", "electricity", "streetlight", "Electricity"),
    ("streat lamp not workng very dark", "electricity", "streetlight", "Electricity"),
    ("street light band padli aahe", "electricity", "streetlight", "Electricity"),
    ("khamba ka light jal nahi raha hai raat ko andhera hai", "electricity", "streetlight", "Electricity"),
    ("pathdiva band zala aahe khup andhar aahe", "electricity", "streetlight", "Electricity"),
    ("रात्री पथदिवे चालू नाहीत त्यामुळे अंधार असतो", "electricity", "streetlight", "Electricity"),
    # --- ELECTRICITY: outage ---
    ("Frequent power outages and low voltage since last evening", "electricity", "outage", "Electricity"),
    ("electricty outge since yesterdy night", "electricity", "outage", "Electricity"),
    ("bijli kal pasun nahi aahe", "electricity", "outage", "Electricity"),
    ("batti gul hai subah se current nahi hai", "electricity", "outage", "Electricity"),
    ("vij geli aahe kalpasun light band aahe", "electricity", "outage", "Electricity"),
    ("हमारे इलाके में सुबह से बिजली नहीं आ रही है", "electricity", "outage", "Electricity"),
    # --- ELECTRICITY: hazard ---
    ("Exposed live electric wire hanging low from the pole", "electricity", "hazard", "Electricity"),
    ("dangling electrk wir sparking on pole", "electricity", "hazard", "Electricity"),
    ("bijli ka taar toot kar gir gaya hai spark ho raha hai", "electricity", "hazard", "Electricity"),
    ("lightache taar tutun padle aahet shok lagaycha dhoka", "electricity", "hazard", "Electricity"),
    ("खंभे से बिजली का तार लटक रहा है खतरा है", "electricity", "hazard", "Electricity"),
    # --- HEALTH: mosquito ---
    ("Heavy mosquito breeding and rising dengue cases in the ward", "health", "mosquito", "Health"),
    ("mosqutoes breading in stagnt water", "health", "mosquito", "Health"),
    ("ghar ke aas paas machhar bahut badh gaye hai dengue ka dar", "health", "mosquito", "Health"),
    ("amchya parisar madhe daas khup vadle aahet", "health", "mosquito", "Health"),
    ("परिसरात डासांचा प्रादुर्भाव खूप वाढला आहे फॉगिंग करा", "health", "mosquito", "Health"),
    # --- HEALTH: facility ---
    ("No doctor available and medicine shortage at the ward clinic", "health", "facility", "Health"),
    ("no doctr and medcine in city clinc", "health", "facility", "Health"),
    ("sarkari hospital mein dawai aur doctor nahi mil rahe", "health", "facility", "Health"),
    ("dawakhanyat aushadhe sampali aahet ambulance nahi", "health", "facility", "Health"),
    ("अस्पताल में एम्बुलेंस की सुविधा नहीं मिल रही", "health", "facility", "Health"),
    # --- OTHER: general (non-civic / insufficient info) ---
    ("hello good morning please help me", "other", "general", "General Administration"),
    ("there is a problem please look into it", "other", "general", "General Administration"),
    ("need urgent assistance from your team", "other", "general", "General Administration"),
    # --- Long mixed-language description ---
    (
        "Last three days pasun Wakad road var khup mothe khadde padle aahet and vehicles are slipping daily "
        "near the school because rain filled every deep hole on the road. Please repair urgently.",
        "roads",
        "pothole",
        "Public Works",
    ),
]


@pytest.mark.parametrize("text,exp_cat,exp_sub,exp_dept", CLASSIFICATION_CASES)
def test_all_categories_multilingual_typo_and_context(monkeypatch, text, exp_cat, exp_sub, exp_dept):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    r = agents.analyze(text, "", [])
    assert r["category"] == exp_cat, f"Expected {exp_cat}/{exp_sub}, got {r['category']}/{r['subcategory']} ({r['reason']}) for: {text}"
    assert r["subcategory"] == exp_sub, f"Expected {exp_cat}/{exp_sub}, got {r['category']}/{r['subcategory']} ({r['reason']}) for: {text}"
    assert r["department"] == exp_dept
    assert r["department"] == CATEGORIES[r["category"]]["dept"]


def test_multi_issue_preserves_all_detected_issues_and_flags_uncertainty(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    r1 = agents.analyze("There is a huge pothole on MG Road and garbage is overflowing near the dustbin", "", [])
    assert r1["multiple_issues"] is True
    cats1 = {d["category"] for d in r1["detected_issues"]}
    assert {"roads", "sanitation"}.issubset(cats1), r1["detected_issues"]

    r2 = agents.analyze("water pipe is leaking and also street light is broken", "", [])
    assert r2["multiple_issues"] is True
    cats2 = {d["category"] for d in r2["detected_issues"]}
    assert {"water", "electricity"}.issubset(cats2), r2["detected_issues"]


def test_missing_location_never_invented_and_asks_clarification(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    for text in (
        "ghar mein pani nahi aa raha",
        "street light band padli aahe",
        "nali overflow zali aahe",
        "bijli kal pasun nahi aahe",
        "amchya gallit khup kachra jama zala aahe",
    ):
        u = agents.understand_complaint(text)
        assert u["area"] is None, f"Invented area {u['area']!r} for: {text}"
        assert u["street"] is None, f"Invented street {u['street']!r} for: {text}"
        assert u["landmark"] is None, f"Invented landmark {u['landmark']!r} for: {text}"
        assert "location" in u["missing_information"], f"Missing location prompt for: {text}"
        assert u["clarification_required"] is True


def test_sensitive_cases_remain_flagged_across_languages(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    for text in (
        "the officer asked for a bribe to fix my water line",
        "admi ne mujhe jaan se marne ki dhamki di",
        "amchya shikayativar adhikaryane laach magitli",
        "अधिकाऱ्याने लाच मागितली आणि धमकी दिली",
    ):
        r = agents.analyze(text, "", [])
        assert r["sensitive"] is True, f"Missed sensitive case: {text}"
        assert r["urgency"] == "high"


def test_fuzzy_matching_respects_active_policy_disabled_categories(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    policy_doc = {
        "categories": {
            "roads": {
                "enabled": False,
                "department": "Public Works",
                "sla_hours": 168,
                "subcategories": {"pothole": {"enabled": False, "keywords": ["pothole"]}},
            },
            "water": {
                "enabled": True,
                "department": "Water Supply",
                "sla_hours": 48,
                "subcategories": {"leakage": {"enabled": True, "keywords": ["leak", "pipe"]}},
            },
            "other": {
                "enabled": True,
                "department": "General Administration",
                "sla_hours": 120,
                "subcategories": {"general": {"enabled": True, "keywords": []}},
            },
        }
    }
    r = agents.analyze("there is an pathole naer shivaji nagar", "", [], policy_doc=policy_doc)
    assert r["category"] == "other", r
    assert r["subcategory"] == "general", r
