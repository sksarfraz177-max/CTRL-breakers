"""Regression tests for improved offline multilingual & mixed-language understanding."""
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services import agents, understanding  # noqa: E402


@pytest.mark.parametrize("text,expected_cat,expected_sub,expected_dept", [
    # English typos & STT variations
    ("Main watar pipline leking badly on MG road", "water", "leakage", "Water Supply"),
    ("Huge pot holes on the rood near city school", "roads", "pothole", "Public Works"),
    ("Garbag not picked up near dust bin since 3 days", "sanitation", "garbage", "Sanitation"),
    ("Draineg is chocked and guter overflowing", "sanitation", "drainage", "Sanitation"),
    ("Streetlite not working and bulb fuzed", "electricity", "streetlight", "Electricity"),
    ("Elecricity blakout and transfomer fault", "electricity", "outage", "Electricity"),
    ("Lots of mosqito and dengu risk near colony", "health", "mosquito", "Health"),
    # Hindi & Hinglish
    ("हमारे इलाके में पानी की पाइप लीक हो रही है", "water", "leakage", "Water Supply"),
    ("sadak pe bada gaddha hai station ke pass", "roads", "pothole", "Public Works"),
    ("kuda kachra nahi uthaya 4 din se", "sanitation", "garbage", "Sanitation"),
    ("bijli gayee subah se light nahi hai", "electricity", "outage", "Electricity"),
    # Marathi & Romanized Marathi
    ("आमच्या परिसरात रस्ता खराब झाला आहे", "roads", "damaged", "Public Works"),
    ("Baner road var khadde padle aahet", "roads", "pothole", "Public Works"),
    ("gatar tumbala aahe Kothrud madhe", "sanitation", "drainage", "Sanitation"),
    ("vij geli aahe kalpasun light band aahe", "electricity", "outage", "Electricity"),
    # Mixed Hindi-Marathi-English code-mixed complaints
    ("Wakad madhye mandir ke pass pipline leking ho rahi hai", "water", "leakage", "Water Supply"),
    ("Shivaji nagar bhagat streetlite band aahe and dark road", "electricity", "streetlight", "Electricity"),
    ("Kothrud madhe dawakhanyat docter nahi aahet", "health", "facility", "Health"),
])
def test_multilingual_and_stt_typo_classification(text, expected_cat, expected_sub, expected_dept):
    res = agents.analyze(text, "", [])
    assert res["category"] == expected_cat, f"Got {res['category']}/{res['subcategory']} for: {text}"
    assert res["subcategory"] == expected_sub, f"Got {res['category']}/{res['subcategory']} for: {text}"
    assert res["department"] == expected_dept


def test_mixed_language_location_and_landmark_extraction():
    loc1 = understanding.extract_location("Wakad madhye mandir ke pass pipline leking ho rahi hai")
    assert loc1["area"] == "Wakad"
    assert loc1["landmark"] == "mandir"

    loc2 = understanding.extract_location("Baner road var khadde padle aahet prabhag 7")
    assert loc2["street"] == "Baner road"
    assert loc2["ward"] == "Ward 7"

    loc3 = understanding.extract_location("वॉर्ड 12 मध्ये स्टेशन रोडवर गटार तुंबले आहे")
    assert loc3["ward"] == "Ward 12"
    assert loc3["street"] is not None

    loc4 = understanding.extract_location("Water pipe leaking badly near Baner Road")
    assert loc4["landmark"] == "Baner Road"
    assert loc4["street"] is None


def test_mixed_language_sensitive_safeguard_preserved():
    res = agents.analyze("Wakad madhe officer ne rishwat mangitli for water pipe", "Wakad", [])
    assert res["sensitive"] is True
    assert res["urgency"] == "high"


def test_code_switched_user_examples_and_symptom_precision():
    # Example 1: Hinglish
    u1 = agents.understand_complaint(
        "Sir, mere ghar ke paas water leakage ho raha hai since yesterday."
    )
    assert u1["category"] == "water"
    assert u1["subcategory"] == "leakage"
    assert "leaking" in u1["symptoms"]
    assert u1["duration"] == "since yesterday"
    assert u1["languages_detected"] == ["en", "hi"]
    assert u1["code_switched"] is True
    assert u1["original_text"] == "Sir, mere ghar ke paas water leakage ho raha hai since yesterday."

    # Example 2: Marathi + English
    u2 = agents.understand_complaint(
        "आमच्या भागात drainage block आहे आणि खूप पाणी साचलं आहे."
    )
    assert u2["category"] == "sanitation"
    assert u2["subcategory"] == "drainage"
    assert "blocked_choked" in u2["symptoms"]
    assert "waterlogged" in u2["symptoms"]
    assert u2["languages_detected"] == ["en", "mr"]
    assert u2["code_switched"] is True

    # Example 3: Marathi + English + Hindi (streetlight must NOT trigger blocked_choked)
    u3 = agents.understand_complaint(
        "माझ्या घराजवळ street light पिछले तीन दिन से बंद है."
    )
    assert u3["category"] == "electricity"
    assert u3["subcategory"] == "streetlight"
    assert "not_working" in u3["symptoms"]
    assert "blocked_choked" not in u3["symptoms"]
    assert u3["duration"] == "पिछले तीन दिन से"
    assert u3["languages_detected"] == ["en", "hi", "mr"]
    assert u3["code_switched"] is True

    # Example 4: Romanized Marathi + Hindi + English
    u4 = agents.understand_complaint(
        "Kothrud madhe water supply band hai kal se near Ganesh Mandir."
    )
    assert u4["category"] == "water"
    assert u4["subcategory"] == "no_supply"
    assert "no_supply" in u4["symptoms"]
    assert u4["area"] == "Kothrud"
    assert u4["landmark"] == "Ganesh Mandir"
    assert u4["languages_detected"] == ["en", "hi", "mr"]
    assert u4["code_switched"] is True

    # Example 5: Passive uncollected garbage phrase
    u5 = agents.understand_complaint(
        "Garbage has not been collected from market square dustbin for three days."
    )
    assert u5["category"] == "sanitation"
    assert u5["subcategory"] == "garbage"
    assert "uncollected" in u5["symptoms"]
    assert u5["languages_detected"] == ["en"]
    assert u5["code_switched"] is False

    # Multi-turn combining: already-answered location & duration are not re-asked
    u_turn1 = agents.understand_complaint("Water leaking near my house.")
    assert u_turn1["clarification_key"] == "location"
    u_turn2 = agents.understand_complaint(
        "Water leaking near my house. Near Baner Road since yesterday.",
        asked_questions=["location"],
    )
    assert u_turn2["landmark"] == "Baner Road"
    assert u_turn2["duration"] == "since yesterday"
    assert u_turn2["clarification_key"] is None
    assert u_turn2["follow_up_key"] != "location"
    assert u_turn2["follow_up_key"] != "duration"


def test_website_language_switcher_independent_of_spoken_language():
    # UI switcher set to Marathi ('mr'), complaint text is English -> detected language MUST be 'en'
    u_en = agents.understand_complaint(
        "Water pipe leaking near Baner Road for 2 days.",
        language_hint="mr",
    )
    assert u_en["language"] == "en"
    assert "पाण्याची पाईप" in u_en["summary"]  # UI summary still respects display language

    # UI switcher set to English ('en'), complaint text is Hinglish -> detected language MUST be 'hi'
    u_hi = agents.understand_complaint(
        "Mere ghar ke paas pani leak ho raha hai 3 din se.",
        language_hint="en",
    )
    assert u_hi["language"] == "hi"
    assert "hi" in u_hi["languages_detected"] and "en" in u_hi["languages_detected"]
    assert u_hi["code_switched"] is True

    # UI switcher set to English ('en'), complaint text is Romanized Marathi -> detected language MUST be 'mr'
    u_mr = agents.understand_complaint(
        "Amchya Kothrud bhagat khadde padle aahet.",
        language_hint="en",
    )
    assert u_mr["language"] == "mr"
    assert u_mr["area"] == "Kothrud"

    # UI switcher set to Hindi ('hi'), complaint text is Devanagari Marathi -> detected language MUST be 'mr'
    u_mr_deva = agents.understand_complaint(
        "आमच्या भागात पाणी येत नाही आहे",
        language_hint="hi",
    )
    assert u_mr_deva["language"] == "mr"


def test_no_repeated_followup_questions_when_already_asked():
    # Vague complaint missing both location and details
    u1 = agents.understand_complaint("Pipe issue")
    assert "location" in u1["missing_information"]
    assert u1["clarification_key"] == "location"

    # Once 'location' has been asked, must move to next unasked missing key — never repeat 'location'
    u2 = agents.understand_complaint("Pipe issue", asked_questions=["location"])
    assert u2["clarification_key"] != "location"
    assert u2["clarification_key"] == "details"

    # Once both have been asked, must NOT loop endlessly asking 'location' again
    u3 = agents.understand_complaint("Pipe issue", asked_questions=["location", "details"])
    assert u3["clarification_key"] is None
    assert u3["clarification_question"] is None
    assert "location" in u3["missing_information"]


def test_single_word_compound_area_plural_marathi_duration_and_false_positive_guard():
    u1 = agents.understand_complaint("Water leakage in Kothrud since 2 days ago")
    assert u1["area"] == "Kothrud", u1
    assert u1["duration"] is not None, u1

    u2 = agents.understand_complaint("Garbage not collected at Indiranagar")
    assert u2["area"] == "Indiranagar", u2

    u3 = agents.understand_complaint("आमच्या कोथरूडमध्ये दोन आठवड्यांपासून पाणी गळत आहे")
    assert u3["area"] == "कोथरूड", u3
    assert u3["duration"] == "दोन आठवड्यांपासून", u3
    assert u3["language"] == "mr"

    # Generic Marathi word 'गल्लीमध्ये' must NOT be falsely extracted as an area name
    loc_fp = understanding.extract_location("आमच्या गल्लीमध्ये कचरा साचला आहे")
    assert loc_fp["area"] is None, loc_fp
