"""옵션 해석(음성 톤 프리셋 / JSON 값) 테스트."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import video_engine as ve  # noqa: E402


def test_default_tone_is_calm_low_baritone():
    o = ve.resolve_options({}, {"tone": "차분한 중저음 (기본)"})
    assert o["voice"] == "ko-KR-HyunsuMultilingualNeural"
    assert o["pitch_hz"] == -6 and o["rate_pct"] == 4


def test_deeper_preset():
    o = ve.resolve_options({}, {"tone": "조금 더 깊은 중저음"})
    assert o["pitch_hz"] == -9 and o["rate_pct"] == 2


def test_json_values_used_when_tone_is_json():
    cfg = {"voice": "ko-KR-SunHiNeural", "rate": "+2%", "pitch": "-9Hz"}
    o = ve.resolve_options(cfg, {"tone": "JSON 설정 그대로"})
    assert o["voice"] == "ko-KR-SunHiNeural"
    assert o["rate_pct"] == 2
    assert o["pitch_hz"] == -9


def test_no_tone_uses_json_defaults():
    o = ve.resolve_options({}, None)
    assert o["voice"] == ve.DEFAULT_VOICE
    assert o["pitch_hz"] == -6


def test_scene_overrides_cut_and_gap():
    cfg = {"cut_max": 3.0, "sentence_gap": 0.25, "scene_tail": 0.5, "fps": 25}
    o = ve.resolve_options(cfg, {"tone": "차분한 중저음 (기본)"})
    assert o["cut_max"] == 3.0
    assert o["sentence_gap"] == 0.25
    assert o["scene_tail"] == 0.5
    assert o["fps"] == 25  # 24000/25 = 960샘플 → 정수라 허용


def test_bad_fps_falls_back():
    o = ve.resolve_options({"fps": 27}, None)  # 24000/27 정수 아님
    assert o["fps"] == 30


def test_scene_sentences_falls_back_to_subtitle():
    sc = {"subtitle": "자막만 있는 씬입니다"}
    assert ve.scene_sentences(sc) == ["자막만 있는 씬입니다"]


# ── 영어 대본 → 영어 원어민 음성 자동 전환 (2026-12-13) ──────────────────

ENGLISH_SCRIPT = {
    "title": "The Dark Truth Behind Kongjwi and Patjwi",
    "language": "en",
    "voice": "en-US-AndrewNeural",
    "rate": "0%",
    "pitch": "0Hz",
    "scenes": [
        {"narration": "We all grew up thinking Kongjwi and Patjwi was a sweet fairy tale."},
        {"narration": "But the original Korean folklore is a much colder Joseon night."},
    ],
}

# UI 기본값 그대로 넘어오는 overrides (톤 프리셋 · 음성 · +4% · -6Hz)
UI_DEFAULT_OVERRIDES = {
    "tone": "차분한 중저음 (기본)",
    "voice": ve.DEFAULT_VOICE,
    "rate_pct": 4,
    "pitch_hz": -6,
}


def test_english_voices_and_preset_are_registered():
    assert ve.VOICE_OPTIONS["🇺🇸 Andrew (영어 남성 · 자연스러운 다큐)"] == "en-US-AndrewNeural"
    assert ve.VOICE_OPTIONS["🇺🇸 Brian (영어 남성 · 묵직한 내레이션)"] == "en-US-BrianNeural"
    assert ve.VOICE_OPTIONS["🇺🇸 Ava (영어 여성 · 차분한 스토리텔링)"] == "en-US-AvaNeural"
    assert ve.TONE_PRESETS["영어 다큐 내레이션 (Andrew)"] == {
        "voice": "en-US-AndrewNeural", "rate": 0, "pitch": 0}


def test_english_script_ignores_ui_default_korean_preset():
    """핵심 버그 재현: 영어 대본 + UI 기본 한국어 프리셋 → 현수(ko)가 아니라 Andrew(en)."""
    o = ve.resolve_options(ENGLISH_SCRIPT, dict(UI_DEFAULT_OVERRIDES))
    assert o["voice"] == "en-US-AndrewNeural"
    assert o["rate_pct"] == 0 and o["pitch_hz"] == 0
    assert not ve.is_korean_voice(o["voice"])


def test_english_script_without_language_or_voice_falls_back_to_english_voice():
    """language·voice가 없어도 나레이션이 영어면 en-US 기본(Andrew), 0%/0Hz."""
    cfg = {"scenes": [{"narration": "A long time ago in a mountain village."}]}
    o = ve.resolve_options(cfg, dict(UI_DEFAULT_OVERRIDES))
    assert o["voice"] == "en-US-AndrewNeural"
    assert o["rate_pct"] == 0 and o["pitch_hz"] == 0


def test_english_script_json_korean_voice_is_not_used():
    """JSON에 한국어 목소리가 적혀 있어도 영어 대본에는 쓰지 않는다(콩글리쉬 방지)."""
    cfg = dict(ENGLISH_SCRIPT, voice="ko-KR-SunHiNeural")
    o = ve.resolve_options(cfg, dict(UI_DEFAULT_OVERRIDES))
    assert o["voice"] == "en-US-AndrewNeural"


def test_english_script_explicit_english_voice_choice_is_respected():
    overrides = dict(UI_DEFAULT_OVERRIDES, voice="en-US-BrianNeural", rate_pct=6, pitch_hz=-2)
    o = ve.resolve_options(ENGLISH_SCRIPT, overrides)
    assert o["voice"] == "en-US-BrianNeural"
    assert o["rate_pct"] == 6 and o["pitch_hz"] == -2


def test_english_script_json_tone_without_voice_uses_english_default():
    """'JSON 설정 그대로' + JSON에 voice 없음 → 현수가 아니라 Andrew."""
    cfg = {"language": "en", "scenes": [{"narration": "Only English here."}]}
    o = ve.resolve_options(cfg, {"tone": "JSON 설정 그대로"})
    assert o["voice"] == "en-US-AndrewNeural"
    assert o["rate_pct"] == 0 and o["pitch_hz"] == 0


def test_english_preset_tone_gives_andrew_at_zero_rate():
    o = ve.resolve_options({"scenes": []}, {"tone": "영어 다큐 내레이션 (Andrew)"})
    assert o["voice"] == "en-US-AndrewNeural"
    assert o["rate_pct"] == 0 and o["pitch_hz"] == 0


def test_english_script_keeps_slider_tuned_rate_and_pitch():
    """기본 목소리 그대로여도 사용자가 속도 슬라이더를 움직였으면 그 값은 살린다."""
    overrides = dict(UI_DEFAULT_OVERRIDES, rate_pct=9)
    o = ve.resolve_options(ENGLISH_SCRIPT, overrides)
    assert o["voice"] == "en-US-AndrewNeural"
    assert o["rate_pct"] == 9
    assert o["pitch_hz"] == 0            # 건드리지 않은 피치는 영어 기본 0Hz


def test_english_script_explicit_korean_voice_choice_is_respected():
    """사용자가 다른 한국어 프리셋을 일부러 골랐다면 그 선택은 막지 않는다(경고로 알림)."""
    o = ve.resolve_options(ENGLISH_SCRIPT, {"tone": "차분한 여성 톤"})
    assert o["voice"] == "ko-KR-SunHiNeural"


def test_korean_script_keeps_korean_default_voice():
    """한국어 대본은 예전과 똑같이 현수 + 4% + -6Hz."""
    cfg = {"scenes": [{"narration": "옛날 옛적에 산골 마을에 한 처녀가 살았습니다."}]}
    o = ve.resolve_options(cfg, dict(UI_DEFAULT_OVERRIDES))
    assert o["voice"] == ve.DEFAULT_VOICE
    assert o["rate_pct"] == 4 and o["pitch_hz"] == -6


def test_english_script_length_estimate_uses_english_speaking_rate():
    """영어 대본 길이 미리보기는 영어 말 속도(≈17.6자/초)로 계산해야 맞는다.

    한국어 기준(6.7자/초)을 쓰면 실제 두 배 넘는 길이가 나와 4분 30초 기준을 판단할 수 없다.
    """
    en = ve.estimate_script(ENGLISH_SCRIPT, dict(UI_DEFAULT_OVERRIDES))
    ko_rate = ve.estimate_script(dict(ENGLISH_SCRIPT, language="ko"), dict(UI_DEFAULT_OVERRIDES))
    assert en["chars"] == ko_rate["chars"]
    assert en["seconds"] < ko_rate["seconds"] * 0.5
    # 말하는 시간 ≈ 글자수 / 17.6 (+ 문장 사이 호흡·앞뒤 여유)
    assert en["seconds"] < en["chars"] / 17.6 + 2


def test_chars_needed_for_english_is_lower_than_korean():
    assert ve.chars_needed_for(270) == 1809            # 270 × 6.7자/초
    assert ve.chars_needed_for(270, 0, True) == 4752   # 270 × 17.6자/초


def test_is_english_script_detection():
    assert ve.is_english_script(ENGLISH_SCRIPT) is True
    assert ve.is_english_script({"scenes": [{"narration": "Hello there, traveler."}]}) is True
    assert ve.is_english_script({"scenes": [{"narration": "안녕하세요. 오늘은 날씨가 좋네요."}]}) is False
    # 한글이 섞였으면 영문 용어가 많아도 한국어 대본 → 한국어 목소리 유지(반대 방향 사고 방지)
    assert ve.is_english_script({"scenes": [{"narration": "ETF S&P500 배당"}]}) is False
    # 대본이 스스로 ko라고 밝히면 문장이 영어여도 한국어
    assert ve.is_english_script({"language": "ko", "scenes": [{"narration": "Hello there."}]}) is False
    # 영어 제목만 섞인 한국어 대본은 한국어로 본다
    assert ve.is_english_script({"title": "AI 안경",
                                 "scenes": [{"narration": "AI 안경이 정말 편해졌습니다. 써 보니 좋더라고요."}]}) is False


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as e:
                failures += 1
                print(f"FAIL {name}: {e}")
    print("실패:", failures)
    sys.exit(1 if failures else 0)
