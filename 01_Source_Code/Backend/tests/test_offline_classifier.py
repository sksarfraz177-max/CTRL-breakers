"""Automated tests for the upgraded offline multilingual grievance classifier."""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

_import_tmp = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _import_tmp, True)
os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_import_tmp}/import.db")
os.environ.setdefault("UPLOAD_DIR", f"{_import_tmp}/up")
os.environ.setdefault("DEV_OTP", "1")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ["GEMINI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from catalog import CATEGORIES  # noqa: E402
from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402
from security import _hits  # noqa: E402
from services import agents, ai  # noqa: E402


@pytest.mark.parametrize(
    "text,exp_cat,exp_sub,exp_dept",
    [
        # Required core & edge test cases
        ("Street lamp not working near park.", "electricity", "streetlight", "Electricity"),
        ("Dustbin overflowing on our lane.", "sanitation", "garbage", "Sanitation"),
        ("Big hole on highway tarmac.", "roads", "pothole", "Public Works"),
        ("Hamare area mein kooda nahi uthaya ja raha.", "sanitation", "garbage", "Sanitation"),
        ("Choked storm drain overflowing dirty water.", "sanitation", "drainage", "Sanitation"),
        ("Dirty water coming out of clogged gutter.", "sanitation", "drainage", "Sanitation"),
        ("Garbage blocking a clean water pipe.", "sanitation", "garbage", "Sanitation"),
        ("Transformer damaged and electricity supply interrupted.", "electricity", "outage", "Electricity"),
        # Regression cases for previously working examples
        ("Water leakage", "water", "leakage", "Water Supply"),
        ("Road pothole", "roads", "pothole", "Public Works"),
        ("Garbage collection problem", "sanitation", "garbage", "Sanitation"),
        ("Street light failure", "electricity", "streetlight", "Electricity"),
        ("Drainage blockage", "sanitation", "drainage", "Sanitation"),
        # Multilingual Hindi, Marathi & code-mixed cases
        ("आमच्या भागात दोन दिवसांपासून पाणी गळत आहे आणि रस्त्यावर खूप पाणी जमा झालं आहे.", "water", "leakage", "Water Supply"),
        ("Rastyavar khadda ahe, gadi padte", "roads", "pothole", "Public Works"),
        ("Amchya ward madhe gatar tumbale aahe ani sandpani road var yete", "sanitation", "drainage", "Sanitation"),
        ("हमारे मोहल्ले में पिछले तीन दिन से बिजली नहीं आ रही है", "electricity", "outage", "Electricity"),
        ("दवाखान्यात डॉक्टर आणि औषधे उपलब्ध नाहीत", "health", "facility", "Health"),
        ("Live wire sparking dangerously on the main pole", "electricity", "hazard", "Electricity"),
        ("Stagnant water causing heavy mosquito breeding and dengue cases", "health", "mosquito", "Health"),
        ("Water pipe is blocked by garbage near school", "sanitation", "garbage", "Sanitation"),
    ],
)
def test_offline_classifications_match_category_subcategory_and_department(monkeypatch, text, exp_cat, exp_sub, exp_dept):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    r = agents.analyze(text, "Ward 1", [])
    assert r["category"] == exp_cat, (text, r)
    assert r["subcategory"] == exp_sub, (text, r)
    assert r["department"] == exp_dept, (text, r)
    assert r["department"] == CATEGORIES[r["category"]]["dept"]
    assert r["source"] == "offline_rules"
    assert r["llm_failed"] is False
    assert r["uncertain"] is False
    assert 0.35 <= r["confidence"] <= 1.0


@pytest.mark.parametrize(
    "text",
    [
        "Please call me tomorrow morning",
        "There is a slight issue with my broadband wireless connection abroad",
        "My laptop tape broke while I was travelling",
        "Daylight saving schedule discussion",
    ],
)
def test_word_boundary_prevents_false_positives_and_returns_uncertain_other(monkeypatch, text):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    r = agents.analyze(text, "Ward 2", [])
    assert r["category"] == "other", (text, r)
    assert r["subcategory"] == "general", (text, r)
    assert r["department"] == "General Administration"
    assert r["uncertain"] is True
    assert r["confidence"] == 0.0


def test_category_only_match_never_guesses_first_subcategory(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    for text, expected_cat in (
        ("Some electrical issue inside the community hall", "electricity"),
        ("General water problem in our society", "water"),
        ("Road issue near the temple", "roads"),
    ):
        r = agents.analyze(text, "Ward 3", [])
        assert r["category"] == expected_cat, (text, r)
        assert r["subcategory"] == "general", (text, r)
        assert r["uncertain"] is True
        assert r["reason"] == "category_only_no_subcategory_match"
        assert r["confidence"] <= 0.35


def test_ambiguous_equal_strength_complaint_returns_uncertain(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    r = agents.analyze("Garbage and pothole", "Ward 4", [])
    assert r["category"] == "other", r
    assert r["subcategory"] == "general", r
    assert r["department"] == "General Administration"
    assert r["uncertain"] is True
    assert r["reason"] == "ambiguous_tie"
    assert r["confidence"] <= 0.35
    assert len(r["top_candidates"]) >= 2


def test_confidence_reflects_margin_between_best_and_runner_up(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    clear = agents.analyze("Water pipe leaking badly near main market", "Ward 1", [])
    mixed = agents.analyze("Water pipe leaking badly and also garbage", "Ward 1", [])
    assert clear["category"] == "water"
    assert mixed["category"] == "water"
    assert clear["confidence"] > mixed["confidence"], (clear, mixed)


def test_sensitive_safeguards_and_gemini_failure_fallback_preserved(monkeypatch):
    # Sensitive complaint detection remains active with offline classifier.
    monkeypatch.setattr(ai, "enabled", lambda: False)
    sens = agents.analyze("Official demanded bribe near water office", "Ward 5", [])
    assert sens["sensitive"] is True
    assert sens["urgency"] == "high"

    # When Gemini is enabled but fails, offline fallback classifies accurately without auto-flagging ordinary complaints.
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "classify", lambda *a, **kw: None)
    monkeypatch.setattr(ai, "understand", lambda *a, **kw: None)
    fb = agents.analyze("Street lamp not working near park.", "Ward 2", [])
    assert fb["category"] == "electricity"
    assert fb["subcategory"] == "streetlight"
    assert fb["department"] == "Electricity"
    assert fb["llm_failed"] is True
    assert fb["source"] == "offline_fallback"
    assert fb["sensitive"] is False
    assert fb["urgency"] == "medium"

    # Genuinely sensitive complaints stay sensitive=True even when Gemini fails.
    fb_sens = agents.analyze("Official demanded bribe near street lamp.", "Ward 2", [])
    assert fb_sens["llm_failed"] is True
    assert fb_sens["sensitive"] is True
    assert fb_sens["urgency"] == "high"


def test_analyze_api_response_format_preserved(tmp_path, monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)
    engine = create_engine(f"sqlite:///{tmp_path}/cls.db", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    had_prev = get_db in app.dependency_overrides
    prev = app.dependency_overrides.get(get_db)
    _hits.clear()
    try:
        Base.metadata.create_all(bind=engine)
        app.dependency_overrides[get_db] = override_get_db
        with TestClient(app) as client:
            r = client.post(
                "/api/ai/analyze",
                json={"text": "Choked storm drain overflowing dirty water.", "area": "Ward 6", "language": "en"},
            )
            assert r.status_code == 200, r.text
            data = r.json()
            assert set(data.keys()) == {
                "title",
                "language",
                "category",
                "subcategory",
                "department",
                "urgency",
                "sensitive",
                "missing",
                "confidence",
                "duplicates",
            }
            assert (data["category"], data["subcategory"], data["department"]) == ("sanitation", "drainage", "Sanitation")
    finally:
        _hits.clear()
        if had_prev:
            app.dependency_overrides[get_db] = prev
        else:
            app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_audit_context_and_safety_hazard_regressions(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)

    # 1. Electrical safety hazard must NOT lose priority merely because garbage is mentioned.
    r_haz = agents.analyze("Open electric wire sparks next to a garbage pile.", "Ward 1", [])
    assert (r_haz["category"], r_haz["subcategory"], r_haz["department"]) == ("electricity", "hazard", "Electricity"), r_haz
    assert r_haz["multiple_issues"] is True
    assert any(d["category"] == "sanitation" for d in r_haz["secondary_issues"])
    assert r_haz["confidence"] <= 0.70
    assert r_haz["confidence_type"] == "heuristic_uncalibrated"

    # 2. Drainage pipe burst must classify as sanitation/drainage, NOT water/leakage.
    r_dp = agents.analyze("Drainage pipe burst and foul sewage entering a house.", "Ward 2", [])
    assert (r_dp["category"], r_dp["subcategory"], r_dp["department"]) == ("sanitation", "drainage", "Sanitation"), r_dp
    assert "drainage_pipe_burst" in r_dp["context_rules"]

    # 3. Mention of drain repair must NOT hijacked dirty drinking water into drainage.
    r_dw = agents.analyze("Dirty drinking water after drain repair work.", "Ward 3", [])
    assert (r_dw["category"], r_dw["subcategory"], r_dw["department"]) == ("water", "contaminated", "Water Supply"), r_dw
    assert "drainage_dirty_water_overflow" not in r_dw["context_rules"]

    # 4. Water leak + electrical hazard -> safety-critical electrical hazard primary, water preserved.
    r_wh = agents.analyze("Water leak and electrical hazard near the bus stop.", "Ward 4", [])
    assert (r_wh["category"], r_wh["subcategory"], r_wh["department"]) == ("electricity", "hazard", "Electricity"), r_wh
    assert r_wh["multiple_issues"] is True
    assert any(d["category"] == "water" for d in r_wh["secondary_issues"])
    assert r_wh["confidence"] <= 0.70

    # 5. Negation: "No garbage, only water leakage."
    r_ng = agents.analyze("No garbage, only water leakage.", "Ward 5", [])
    assert (r_ng["category"], r_ng["subcategory"], r_ng["department"]) == ("water", "leakage", "Water Supply"), r_ng
    assert r_ng["multiple_issues"] is False

    # 6. Negation: "Not a pothole, but sewage drain overflowing."
    r_np = agents.analyze("Not a pothole, but sewage drain overflowing.", "Ward 6", [])
    assert (r_np["category"], r_np["subcategory"], r_np["department"]) == ("sanitation", "drainage", "Sanitation"), r_np
    assert "highway_hole_pothole" not in r_np["context_rules"]


def test_audit_multiple_issue_complaints_remain_uncertain_and_preserve_issues(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: False)

    # 3-way multi-issue complaint (also tests negation check is not bypassed when "leak" precedes "garbage").
    r3 = agents.analyze("Water leak, garbage pile and no electricity.", "Ward 1", [])
    assert r3["multiple_issues"] is True
    assert r3["uncertain"] is True
    assert r3["confidence"] <= 0.45
    assert "garbage_blocking_pipe" not in r3["context_rules"]
    cats3 = {d["category"] for d in r3["detected_issues"]}
    assert {"water", "sanitation", "electricity"}.issubset(cats3), r3["detected_issues"]

    # Overlapping phrase + single-word span dedup: "Pipe leak and pothole near market."
    r2 = agents.analyze("Pipe leak and pothole near market.", "Ward 2", [])
    assert r2["multiple_issues"] is True
    assert r2["uncertain"] is True
    assert r2["confidence"] <= 0.45
    assert r2["confidence_type"] == "heuristic_uncalibrated"
    cats2 = {d["category"] for d in r2["detected_issues"]}
    assert {"water", "roads"}.issubset(cats2), r2["detected_issues"]


def test_adversarial_4000_char_input_runs_in_linear_time(monkeypatch):
    import time

    monkeypatch.setattr(ai, "enabled", lambda: False)
    payloads = [
        ("drain " * 200 + "a" * 2000)[:4000],
        ("garbage " * 200 + "pipe " * 200 + "x" * 1000)[:4000],
        ("transformer " * 200 + "z" * 1500)[:4000],
    ]
    for payload in payloads:
        t0 = time.perf_counter()
        r = agents.analyze(payload, "Ward 1", [])
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert elapsed_ms < 250.0, f"Slow classification ({elapsed_ms:.1f}ms) on len={len(payload)}"
        assert r["confidence_type"] == "heuristic_uncalibrated"


def test_gemini_success_clears_offline_match_trace_and_marks_uncalibrated(monkeypatch):
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(
        ai,
        "classify",
        lambda *a, **kw: {"category": "roads", "subcategory": "pothole", "sensitive": False},
    )
    r = agents.analyze("Water pipe leaking near market", "Ward 1", [])
    assert r["source"] == "gemini"
    assert r["category"] == "roads"
    assert r["confidence_type"] == "llm_default_uncalibrated"
    assert r["matched_terms"] == []
    assert r["context_rules"] == []

