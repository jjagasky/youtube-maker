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
