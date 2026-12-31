"""Regression tests ensuring AI never invents or false-positives locations."""
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services import agents, ai, understanding  # noqa: E402


@pytest.mark.parametrize("text", [
    "There is a water leakage problem.",
    "Paani nahi aa raha hai.",
    "Amchya gharat light nahi aahe.",
    "Garbage collection is not happening.",
    "Road par bahut potholes hain.",
    "pipe madhye leakage aahe",
    "water madhe dirt aahe",
    "drainage madhye problem aahe",
    "transformer madhe spark aahe",
    "colony madhe garbage aahe",
    "amchya society madhe pani nahi",
    "School madhe pani nahi aahe",
    "Hospital madhye doctor nahi aahet",
    "paani madhye kachra aahe",
    "light madhe problem aahe",
    "rain madhe road kharab zala",
    "summer madhe pani kami aahe",
    "morning madhe light geli",
    "night madhe street light band aahe",
    "tap water madhe dirt aahe",
    "power supply madhe fault aahe",
    "street light madhe issue aahe",
    "mere area mein light nahi hai",
    "Power cut is happening in the colony.",
    "Garbage in the park.",
    "There is a huge pothole on the main road.",
    "Overflowing bin in front of the shop.",
    "bad smell near dustbin",
    "मेरे घर के पास गंदगी है।",
    "इथे रस्ता खराब आहे.",
])
def test_no_location_extracted_when_no_real_place_mentioned(text):
    loc = understanding.extract_location(text)
    assert all(v is None for v in loc.values()), f"False positive for {text!r}: {loc}"


def test_build_understanding_flags_missing_location_and_rejects_non_location_llm_area(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    u = agents.understand_complaint("There is a water leakage problem.")
    assert u["area"] is None
    assert u["street"] is None
    assert u["landmark"] is None
    assert u["ward"] is None
    assert u["exact_address"] is None
    assert "location" in u["missing_information"]

    # Even if an LLM echoes a civic noun from the complaint text as `area`, reject it.
    u_llm = understanding.build_understanding(
        original_text="pipe madhye leakage aahe",
        classification={"category": "water", "subcategory": "leakage", "confidence": 0.9},
        detected_lang="mr",
        llm_understanding={"location": {"area": "pipe", "street": "leakage"}},
    )
    assert u_llm["area"] is None
    assert u_llm["street"] is None
    assert "location" in u_llm["missing_information"]


def test_valid_multilingual_locations_preserved():
    loc1 = understanding.extract_location("Water leakage near Shivaji Nagar.")
    assert loc1["landmark"] == "Shivaji Nagar"
    assert loc1["area"] is None

    loc2 = understanding.extract_location("Paani Baner Road par nahi aa raha.")
    assert loc2["street"] == "Baner Road"
    assert loc2["area"] is None

    loc3 = understanding.extract_location("Wakad madhye drainage problem aahe.")
    assert loc3["area"] == "Wakad"

    loc4 = understanding.extract_location("Baner parisar madhe light geli aahe")
    assert loc4["area"] == "Baner"

    loc5 = understanding.extract_location("कोथरूड भागात रस्ता खराब झाला आहे")
    assert loc5["area"] == "कोथरूड"
    assert loc5["street"] is None

    loc6 = understanding.extract_location("वॉर्ड 12 मध्ये स्टेशन रोडवर गटार तुंबले आहे")
    assert loc6["ward"] == "Ward 12"
    assert loc6["street"] == "स्टेशन रोड"

    loc7 = understanding.extract_location("Water leakage in Shivaji Nagar")
    assert loc7["area"] == "Shivaji Nagar"

    loc8 = understanding.extract_location("Pothole on MG Road near City School in Ward 5")
    assert loc8["street"] == "MG Road"
    assert loc8["landmark"] == "City School"
    assert loc8["ward"] == "Ward 5"


def test_phase2_audit_clause_order_urgency_and_marathi_lang_regressions():
    assert understanding.extract_location("gatar tumbala aahe Kothrud madhe")["area"] == "Kothrud"
    assert understanding.extract_location("Water pipe leaking and street light broken in Wakad madhye")["area"] == "Wakad"
    assert understanding.extract_location("dirty muddy water coming from tap in Shivaji Nagar")["area"] == "Shivaji Nagar"
    assert understanding.extract_location("there is an pathole naer shivaji nagar")["landmark"].lower() == "shivaji nagar"

    loc_mix = understanding.extract_location(
        "Last 3 days pasun Wakad madhe mandir ke pass pipline leking ho rahi hai and water is getting wasted daily please repair urgently"
    )
    assert loc_mix["area"] == "Wakad"
    assert loc_mix["landmark"] == "mandir"

    r_urg = agents.analyze("lightache taar tutun padle aahet shok lagaycha dhoka", "", [])
    assert r_urg["urgency"] == "high"

    r_mr = agents.analyze("अधिकाऱ्याने लाच मागितली आणि धमकी दिली", "", [])
    assert r_mr["language"] == "mr"
    assert r_mr["sensitive"] is True
    assert r_mr["urgency"] == "high"
