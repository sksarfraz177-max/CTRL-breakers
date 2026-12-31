"""Isolated unit tests for automatic multilingual local Whisper STT (Option A).

Uses mocked WhisperModel instances and an isolated temporary SQLite database.
Never modifies original databases or downloads models.
"""
import io
import os
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import patch

import pytest

_TMP_DIR = tempfile.TemporaryDirectory(prefix="jansetu_voice_test_", ignore_cleanup_errors=True)
os.environ["ENV"] = "test"
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP_DIR.name, 'test.db').as_posix()}"
os.environ["UPLOAD_DIR"] = str(Path(_TMP_DIR.name, "uploads"))
os.environ["GEMINI_API_KEY"] = ""
os.environ.setdefault("SECRET_KEY", "test-voice-stt-secret-key-at-least-32-chars")

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from services import ai  # noqa: E402

# Minimal valid WAV header + PCM silence payload (passes strict magic-byte validation).
_VALID_WAV = (
    b"RIFF"
    + (36 + 320).to_bytes(4, "little")
    + b"WAVEfmt "
    + (16).to_bytes(4, "little")
    + (1).to_bytes(2, "little")   # PCM
    + (1).to_bytes(2, "little")   # mono
    + (16000).to_bytes(4, "little")
    + (32000).to_bytes(4, "little")
    + (2).to_bytes(2, "little")
    + (16).to_bytes(2, "little")
    + b"data"
    + (320).to_bytes(4, "little")
    + b"\x00" * 320
)


class _Seg:
    def __init__(self, text: str):
        self.text = text


class _Info:
    def __init__(self, language: str | None, language_probability: float | None):
        self.language = language
        self.language_probability = language_probability


class _FakeWhisperModel:
    def __init__(self, model_name: str, device: str = "cpu", compute_type: str = "int8"):
        self.model_name = model_name
        self.device = device
        self.compute_type = compute_type
        self.calls: list[dict] = []
        self.next_segments = [_Seg("Water leakage near Shivaji Nagar")]
        self.next_info = _Info("en", 0.94)

    def transcribe(self, path: str, **kwargs):
        self.calls.append({"path": path, **kwargs})
        return list(self.next_segments), self.next_info


@pytest.fixture(autouse=True)
def _clean_whisper_cache():
    ai.reset_whisper_cache_for_test()
    yield
    ai.reset_whisper_cache_for_test()


def test_whisper_model_cached_as_singleton_and_defaults_to_base_int8(monkeypatch):
    monkeypatch.delenv("WHISPER_MODEL", raising=False)
    monkeypatch.delenv("WHISPER_COMPUTE_TYPE", raising=False)
    created: list[_FakeWhisperModel] = []

    def _ctor(name, device="cpu", compute_type="int8"):
        m = _FakeWhisperModel(name, device=device, compute_type=compute_type)
        created.append(m)
        return m

    fake_mod = types.SimpleNamespace(WhisperModel=_ctor)
    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        r1 = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        r2 = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")

    assert len(created) == 1
    assert created[0].model_name == "base"
    assert created[0].device == "cpu"
    assert created[0].compute_type == "int8"
    assert len(created[0].calls) == 2
    assert created[0].calls[0].get("vad_filter") is True
    assert created[0].calls[0].get("beam_size") == 5
    assert created[0].calls[0].get("condition_on_previous_text") is False
    assert "language" not in created[0].calls[0]
    assert r1["model"] == "base"
    assert r2["engine"] == "faster-whisper"


def test_multilingual_detection_english_hindi_marathi_and_hinglish(monkeypatch):
    monkeypatch.setenv("WHISPER_MODEL", "tiny")
    model = _FakeWhisperModel("tiny")
    fake_mod = types.SimpleNamespace(WhisperModel=lambda *a, **kw: model)

    cases = [
        ("Water pipe leaking near Baner Road", "en", 0.96, "latin", False),
        ("हमारे घर में पानी नहीं आ रहा है", "hi", 0.91, "devanagari", False),
        ("आमच्या गल्लीत खूप कचरा साचला आहे", "mr", 0.88, "devanagari", False),
        ("Baner Road वर पाणी leakage आहे", "mr", 0.72, "mixed", False),
    ]
    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        for text, lang, prob, script, uncertain in cases:
            model.next_segments = [_Seg(text)]
            model.next_info = _Info(lang, prob)
            out = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
            assert out["text"] == text
            assert out["detected_language"] == lang
            assert out["language_probability"] == prob
            assert out["script"] == script
            assert out["uncertain"] is uncertain
            assert out["no_speech"] is False


def test_uncertainty_flags_low_confidence_unsupported_language_and_no_speech():
    model = _FakeWhisperModel("tiny")
    fake_mod = types.SimpleNamespace(WhisperModel=lambda *a, **kw: model)

    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        # Low confidence
        model.next_segments = [_Seg("रस्ता खराब है")]
        model.next_info = _Info("hi", 0.42)
        low = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert low["uncertain"] is True
        assert low["language_probability"] == 0.42

        # Language outside EN/HI/MR
        model.next_segments = [_Seg("test speech")]
        model.next_info = _Info("ur", 0.89)
        other = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert other["detected_language"] == "ur"
        assert other["uncertain"] is True

        # Empty / silence -> no_speech=True, uncertain=True
        model.next_segments = []
        model.next_info = _Info("en", 0.90)
        empty = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert empty["text"] == ""
        assert empty["no_speech"] is True
        assert empty["uncertain"] is True
        assert empty["script"] == "unknown"


def test_transcribe_endpoint_returns_metadata_and_handles_invalid_and_unavailable():
    client = TestClient(main.app)
    model = _FakeWhisperModel("tiny")
    model.next_segments = [_Seg("पाणी येत नाही आहे")]
    model.next_info = _Info("mr", 0.84)
    fake_mod = types.SimpleNamespace(WhisperModel=lambda *a, **kw: model)

    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        resp = client.post(
            "/api/ai/transcribe",
            files={"audio": ("voice.wav", io.BytesIO(_VALID_WAV), "audio/wav")},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["text"] == "पाणी येत नाही आहे"
        assert body["detected_language"] == "mr"
        assert body["language_probability"] == 0.84
        assert body["script"] == "devanagari"
        assert body["uncertain"] is False
        assert body["engine"] == "faster-whisper"

    # Invalid MIME rejected cleanly.
    bad = client.post(
        "/api/ai/transcribe",
        files={"audio": ("note.txt", io.BytesIO(b"hello"), "text/plain")},
    )
    assert bad.status_code == 415

    # Local engine unavailable -> 503 stt_unavailable (never crashes).
    ai.reset_whisper_cache_for_test()
    with patch.object(ai, "get_whisper_model", side_effect=ImportError("not installed")):
        unavail = client.post(
            "/api/ai/transcribe",
            files={"audio": ("voice.wav", io.BytesIO(_VALID_WAV), "audio/wav")},
        )
        assert unavail.status_code == 503
        assert unavail.json()["detail"] == "stt_unavailable"


def test_temp_audio_file_is_cleaned_up_even_on_transcription_error():
    recorded_paths: list[str] = []

    class _FailingModel:
        def transcribe(self, path: str, **kwargs):
            recorded_paths.append(path)
            raise RuntimeError("boom")

    with patch.object(ai, "get_whisper_model", return_value=_FailingModel()):
        with pytest.raises(RuntimeError, match="boom"):
            ai.transcribe_with_meta(_VALID_WAV, "audio/wav")

    assert len(recorded_paths) == 1
    assert not Path(recorded_paths[0]).exists()

    # Endpoint still converts transcription errors into safe 503 stt_unavailable.
    client = TestClient(main.app)
    with patch.object(ai, "get_whisper_model", return_value=_FailingModel()):
        resp = client.post(
            "/api/ai/transcribe",
            files={"audio": ("voice.wav", io.BytesIO(_VALID_WAV), "audio/wav")},
        )
    assert resp.status_code == 503
    assert resp.json()["detail"] == "stt_unavailable"


def test_devanagari_refinement_and_unclear_speech_flags():
    model = _FakeWhisperModel("tiny")
    fake_mod = types.SimpleNamespace(WhisperModel=lambda *a, **kw: model)

    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        # Whisper sometimes labels Marathi as Hindi; strong Marathi markers refine it to 'mr'.
        model.next_segments = [_Seg("आमच्या गल्लीत पाणी गळत आहे आणि खूप कचरा साचला आहे")]
        model.next_info = _Info("hi", 0.87)
        mr = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert mr["detected_language"] == "mr"
        assert mr["script"] == "devanagari"
        assert mr["uncertain"] is False
        assert mr["needs_repeat"] is False

        # Strong Hindi markers refine 'mr' back to 'hi'.
        model.next_segments = [_Seg("हमारे इलाके में पानी नहीं आ रहा है कृपया ठीक करें")]
        model.next_info = _Info("mr", 0.82)
        hi = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert hi["detected_language"] == "hi"
        assert hi["script"] == "devanagari"
        assert hi["uncertain"] is False
        assert hi["needs_repeat"] is False

        # Silence hallucination / punctuation noise sets needs_repeat=True.
        model.next_segments = [_Seg("Thank you.")]
        model.next_info = _Info("en", 0.91)
        halluc = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert halluc["uncertain"] is True
        assert halluc["needs_repeat"] is True

        # Ensure task="transcribe" is passed so Whisper never translates.
        assert model.calls[-1].get("task") == "transcribe"


def test_japanese_and_unsupported_languages_are_rejected_without_transcript():
    client = TestClient(main.app)
    model = _FakeWhisperModel("tiny")
    fake_mod = types.SimpleNamespace(WhisperModel=lambda *a, **kw: model)

    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        # Japanese speech code 'ja' must return unsupported_language=True and empty text.
        model.next_segments = [_Seg("水道管が壊れています")]
        model.next_info = _Info("ja", 0.97)
        ja = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert ja["detected_language"] == "ja"
        assert ja["unsupported_language"] is True
        assert ja["uncertain"] is True
        assert ja["needs_repeat"] is True
        assert ja["text"] == ""
        assert ja["no_speech"] is False

        # Japanese characters even if mislabeled 'en' must still be rejected.
        model.next_segments = [_Seg("道路に穴があります")]
        model.next_info = _Info("en", 0.72)
        ja_script = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert ja_script["unsupported_language"] is True
        assert ja_script["text"] == ""

        # Endpoint rejects unsupported manual language selector (e.g. ja-JP) with HTTP 422.
        bad_lang = client.post(
            "/api/ai/transcribe",
            data={"language": "ja-JP"},
            files={"audio": ("voice.wav", io.BytesIO(_VALID_WAV), "audio/wav")},
        )
        assert bad_lang.status_code == 422
        assert bad_lang.json()["detail"] == "unsupported_language"

        # Caller passing 'mr-IN' is accepted by endpoint, while Whisper STILL auto-detects without forced hint.
        model.next_segments = [_Seg("आमच्या रस्त्यावर मोठे खड्डे पडले आहेत")]
        model.next_info = _Info("hi", 0.58)
        mr_auto = client.post(
            "/api/ai/transcribe",
            data={"language": "mr-IN"},
            files={"audio": ("voice.wav", io.BytesIO(_VALID_WAV), "audio/wav")},
        )
        assert mr_auto.status_code == 200
        body = mr_auto.json()
        assert body["detected_language"] == "mr"
        assert body["language_source"] == "auto"
        assert body["unsupported_language"] is False
        assert body["text"] == "आमच्या रस्त्यावर मोठे खड्डे पडले आहेत"
        assert "language" not in model.calls[-1]


def test_marathi_is_not_misclassified_as_hindi():
    model = _FakeWhisperModel("tiny")
    fake_mod = types.SimpleNamespace(WhisperModel=lambda *a, **kw: model)

    marathi_cases = [
        "आमच्या भागात पाणी येत नाही आहे",
        "रस्त्यावर मोठे खड्डे पडले आहेत कृपया दुरुस्ती करा",
        "गल्लीत गटार तुंबले आहे खूप त्रास होत आहे",
        "कचऱ्याची गाडी दोन दिवसांपासून आली नाही",
    ]
    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        for phrase in marathi_cases:
            model.next_segments = [_Seg(phrase)]
            model.next_info = _Info("hi", 0.85)
            out = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
            assert out["detected_language"] == "mr", f"Misclassified as {out['detected_language']}: {phrase}"
            assert out["unsupported_language"] is False


def test_devanagari_and_mixed_language_detection_regressions():
    model = _FakeWhisperModel("base")
    fake_mod = types.SimpleNamespace(WhisperModel=lambda *a, **kw: model)

    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        # Devanagari Marathi mislabeled as 'en' must still refine to 'mr'.
        model.next_segments = [_Seg("आमच्या भागात पाणी येत नाही आहे")]
        model.next_info = _Info("en", 0.55)
        mr_en = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert mr_en["detected_language"] == "mr"
        assert mr_en["language_source"] == "auto"
        assert mr_en["unsupported_language"] is False

        # Mixed Marathi+English mislabeled as 'ur' (no Arabic script) must NOT be discarded.
        model.next_segments = [_Seg("Baner Road वर पाणी गळत आहे")]
        model.next_info = _Info("ur", 0.70)
        mr_mix = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert mr_mix["detected_language"] == "mr"
        assert mr_mix["unsupported_language"] is False
        assert mr_mix["text"] == "Baner Road वर पाणी गळत आहे"

        # Marathi '-वर' phrase without 'आहे' must still refine to 'mr'.
        model.next_segments = [_Seg("स्टेशन रोडवर समस्या")]
        model.next_info = _Info("hi", 0.80)
        mr_var = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert mr_var["detected_language"] == "mr"

        # Even when caller passes language_hint='mr', Whisper must auto-detect and keep actual probability.
        model.next_segments = [_Seg("आमच्या भागात पाणी येत नाही आहे")]
        model.next_info = _Info("mr", 0.89)
        auto_res = ai.transcribe_with_meta(_VALID_WAV, "audio/wav", language_hint="mr")
        assert auto_res["detected_language"] == "mr"
        assert auto_res["language_source"] == "auto"
        assert auto_res["language_probability"] == 0.89
        assert "language" not in model.calls[-1]


def test_all_eight_language_combinations_and_mixed_probability_tolerance():
    model = _FakeWhisperModel("base")
    fake_mod = types.SimpleNamespace(WhisperModel=lambda *a, **kw: model)

    eight_cases = [
        # 1. English
        ("Water pipe leaking near Baner Road since yesterday.", "en", 0.96, ["en"], False, False),
        # 2. Hindi
        ("हमारे इलाके में पानी की पाइप लीक हो रही है", "hi", 0.92, ["hi"], False, False),
        # 3. Marathi
        ("आमच्या भागात रस्त्यावर मोठे खड्डे पडले आहेत", "mr", 0.90, ["mr"], False, False),
        # 4. Hinglish (Romanized Hindi + English)
        ("Sir, mere ghar ke paas water leakage ho raha hai since yesterday.", "en", 0.48, ["en", "hi"], True, False),
        # 5. Hindi + English (Devanagari Hindi + English)
        ("हमारे इलाके में streetlight पिछले तीन दिन से बंद है", "hi", 0.52, ["en", "hi"], True, False),
        # 6. Marathi + English (Devanagari Marathi + English)
        ("आमच्या भागात drainage block आहे आणि खूप पाणी साचलं आहे.", "mr", 0.44, ["en", "mr"], True, False),
        # 7. Hindi + Marathi
        ("आमच्या भागात पानी नहीं आ रहा है", "mr", 0.46, ["hi", "mr"], True, False),
        # 8. English + Hindi + Marathi
        ("माझ्या घराजवळ street light पिछले तीन दिन से बंद है.", "mr", 0.41, ["en", "hi", "mr"], True, False),
    ]
    with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
        for text, raw_lang, prob, expected_langs, expected_cs, expected_unc in eight_cases:
            model.next_segments = [_Seg(text)]
            model.next_info = _Info(raw_lang, prob)
            out = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
            assert out["text"] == text, text
            assert out["languages_detected"] == expected_langs, (text, out)
            assert out["code_switched"] is expected_cs, (text, out)
            assert out["uncertain"] is expected_unc, (text, out)
            assert out["needs_repeat"] is expected_unc, (text, out)
            assert out["language_source"] == "auto"

        # Check neutral civic prompt (Latin-only to prevent Devanagari decoding loops) & tuned VAD/anti-loop settings.
        call = model.calls[-1]
        assert "initial_prompt" in call
        assert "water leakage" in call["initial_prompt"]
        assert "Baner Road" in call["initial_prompt"]
        assert "Kothrud" in call["initial_prompt"]
        assert call["repetition_penalty"] == 1.1
        assert call["no_repeat_ngram_size"] == 3
        assert call["hallucination_silence_threshold"] == 2.0
        assert call["vad_parameters"] == {
            "min_silence_duration_ms": 1000,
            "speech_pad_ms": 550,
            "threshold": 0.42,
        }


def test_corrupted_audio_and_noise_segment_filtering_fail_gracefully():
    class _NoisySeg:
        def __init__(self, text: str, no_speech_prob: float, avg_logprob: float):
            self.text = text
            self.no_speech_prob = no_speech_prob
            self.avg_logprob = avg_logprob

    class _PyAvErrorModel:
        def transcribe(self, path: str, **kwargs):
            if isinstance(path, str):
                raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")
            return [], _Info("en", 0.0)

    # Corrupted WAV payload inside valid RIFF/WAVE header must decode safely to empty float32 array.
    corrupt_wav = (
        b"RIFF" + (36 + 64).to_bytes(4, "little") + b"WAVEfmt "
        + (16).to_bytes(4, "little") + (99).to_bytes(2, "little") + (1).to_bytes(2, "little")
        + (16000).to_bytes(4, "little") + (32000).to_bytes(4, "little")
        + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
        + b"data" + (64).to_bytes(4, "little") + b"\xff" * 64
    )
    with patch.object(ai, "get_whisper_model", return_value=_PyAvErrorModel()):
        res = ai.transcribe_with_meta(corrupt_wav, "audio/wav")
    assert res is not None
    assert res["text"] == ""
    assert res["no_speech"] is True
    assert res["needs_repeat"] is True

    # High no_speech_prob + low avg_logprob segments and repetition loops are dropped cleanly.
    model = _FakeWhisperModel("base")
    model.next_segments = [
        _NoisySeg("Thank you for watching", 0.94, -1.5),
        _NoisySeg("यड्डाभाभाभाभाभाभाभाभाभाभाभाभाभाभाभाभाभाभाभाभा", 0.1, -0.5),
        _NoisySeg("Water leakage near Station Road", 0.12, -0.35),
    ]
    model.next_info = _Info("en", 0.95)
    with patch.object(ai, "get_whisper_model", return_value=model):
        filtered = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
    assert filtered["text"] == "Water leakage near Station Road"
    assert filtered["needs_repeat"] is False


def test_repeated_words_duplicate_segments_and_hallucination_filtering():
    """MOCKED STT test: verifies segment dedupe, runaway-loop collapse, and artifact filtering."""
    class _MetaSeg:
        def __init__(self, text: str, no_speech_prob: float = 0.05, avg_logprob: float = -0.25, compression_ratio: float = 1.2):
            self.text = text
            self.no_speech_prob = no_speech_prob
            self.avg_logprob = avg_logprob
            self.compression_ratio = compression_ratio

    model = _FakeWhisperModel("base")
    model.next_info = _Info("en", 0.94)
    with patch.object(ai, "get_whisper_model", return_value=model):
        # Exact duplicate segments + bracketed non-speech tags + high no_speech_prob + high compression ratio
        model.next_segments = [
            _MetaSeg("[Music]"),
            _MetaSeg("Water leakage near Baner Road"),
            _MetaSeg("water leakage near Baner Road."),
            _MetaSeg("Random noise", no_speech_prob=0.95, avg_logprob=-0.4),
            _MetaSeg("Looping junk", no_speech_prob=0.1, avg_logprob=-0.3, compression_ratio=2.7),
            _MetaSeg("(silence)"),
        ]
        res = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert res["text"] == "Water leakage near Baner Road"
        assert res["repeated_words_collapsed"] is True

        # Runaway 3+ repeated words collapsed; legitimate 2-word reduplication preserved!
        model.next_segments = [_MetaSeg("water water water water leakage near Kothrud")]
        res_runaway = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert res_runaway["text"] == "water leakage near Kothrud"
        assert res_runaway["repeated_words_collapsed"] is True

        model.next_segments = [_MetaSeg("Repeated very very bad pothole near Wakad")]
        res_two = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert res_two["text"] == "Repeated very very bad pothole near Wakad"
        assert res_two["repeated_words_collapsed"] is False

        # Marathi/Hindi legitimate 2-word reduplication preserved verbatim
        model.next_info = _Info("mr", 0.91)
        model.next_segments = [_MetaSeg("पुन्हा पुन्हा गटार तुंबले आहे")]
        res_mr = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
        assert res_mr["text"] == "पुन्हा पुन्हा गटार तुंबले आहे"
        assert res_mr["repeated_words_collapsed"] is False

        # Common Whisper silence hallucinations rejected as unclear
        model.next_info = _Info("en", 0.90)
        for h_phrase in ("Please subscribe.", "Thanks for listening.", "[Blank_audio]", "धन्यवाद"):
            model.next_segments = [_MetaSeg(h_phrase)]
            h_res = ai.transcribe_with_meta(_VALID_WAV, "audio/wav")
            assert h_res["needs_repeat"] is True, h_phrase
            assert h_res["uncertain"] is True, h_phrase


def test_pure_silence_and_noisy_tone_wav_decode_via_pyav():
    """Synthetic WAV signal test (NOT real human speech): verifies silence fast-exit & DC removal."""
    import math
    import struct

    def _make_wav(samples_i16: list[int], sr: int = 16000) -> bytes:
        pcm = struct.pack(f"<{len(samples_i16)}h", *samples_i16)
        return (
            b"RIFF" + (36 + len(pcm)).to_bytes(4, "little") + b"WAVEfmt "
            + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
            + sr.to_bytes(4, "little") + (sr * 2).to_bytes(4, "little")
            + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
            + b"data" + len(pcm).to_bytes(4, "little") + pcm
        )

    silence_wav = _make_wav([0] * 16000)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(silence_wav)
        sil_path = f.name
    try:
        decoded_sil = ai._decode_audio_pyav(sil_path)
        assert decoded_sil.size == 0
    finally:
        os.unlink(sil_path)

    # Low-amplitude DC-biased sine tone (simulates quiet mic with DC offset)
    tone = [max(-32767, min(32767, int(800 + 2500 * math.sin(2 * math.pi * 440 * i / 16000)))) for i in range(16000)]
    tone_wav = _make_wav(tone)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(tone_wav)
        tone_path = f.name
    try:
        decoded_tone = ai._decode_audio_pyav(tone_path)
        assert decoded_tone.size > 0
        assert abs(float(decoded_tone.mean())) < 0.01
    finally:
        os.unlink(tone_path)
