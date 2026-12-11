"""출력 포맷(9:16 쇼츠 / 16:9 롱폼) · 길이 제한 없음 · 유튜브 분류 판정 테스트.

`python3 tests/test_formats.py` 또는 `python3 -m pytest tests/ -q`.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import video_engine as ve  # noqa: E402
import video_timing as vt  # noqa: E402


# ── 포맷 해석 ──────────────────────────────────────────────────────────

def test_default_format_is_shorts_9_16():
    f = ve.resolve_format({}, {})
    assert f["key"] == "shorts"
    assert (f["width"], f["height"]) == (1080, 1920)
    assert f["vertical"] is True and f["is_longform"] is False


def test_ui_override_selects_longform():
    f = ve.resolve_format({"mode": "shorts"}, {"format": "longform_720p"})
    assert f["mode"] == "longform" and f["is_longform"] is True
    assert (f["width"], f["height"]) == (1280, 720)
    assert f["vertical"] is False

    f2 = ve.resolve_format({}, {"format": "longform_1080p"})
    assert (f2["width"], f2["height"]) == (1920, 1080)


def test_legacy_json_mode_longform():
    # 손으로 쓴 예전 JSON: "mode": "longform" (+ resolution)
    f = ve.resolve_format({"mode": "longform"}, None)
    assert f["key"] == "longform_720p" and (f["width"], f["height"]) == (1280, 720)
    f2 = ve.resolve_format({"mode": "longform", "resolution": "1080p"}, None)
    assert f2["key"] == "longform_1080p" and (f2["width"], f2["height"]) == (1920, 1080)


def test_json_format_key_and_unknown_falls_back():
    assert ve.resolve_format({"format": "longform_1080p"}, None)["key"] == "longform_1080p"
    assert ve.resolve_format({"format": "???"}, None)["key"] == "shorts"


def test_formats_are_standard_16_9_and_9_16():
    for key, spec in ve.FORMATS.items():
        if spec["mode"] == "shorts":
            assert spec["width"] * 16 == spec["height"] * 9, key
        else:
            assert spec["width"] * 9 == spec["height"] * 16, key


# ── 컷 호흡(포맷별 기본값) ─────────────────────────────────────────────

def test_shorts_keeps_existing_cut_pacing():
    o = ve.resolve_options({"mode": "shorts"}, {"format": "shorts", "tone": "차분한 중저음 (기본)"})
    assert o["cut_min"] == 2.2 and o["cut_max"] == 4.5
    assert o["voice"] == "ko-KR-HyunsuMultilingualNeural"
    assert o["pitch_hz"] == -6 and o["rate_pct"] == 4


def test_longform_has_longer_cut_pacing():
    o = ve.resolve_options({"mode": "longform"}, {"format": "longform_720p"})
    assert o["cut_min"] == 3.5 and o["cut_max"] == 7.0


def test_json_cut_values_win_over_longform_default():
    o = ve.resolve_options({"cut_min": 2.0, "cut_max": 3.0}, {"format": "longform_1080p"})
    assert o["cut_min"] == 2.0 and o["cut_max"] == 3.0


# ── 길이 제한이 없다는 것 ───────────────────────────────────────────────

def test_no_duration_cap_in_options():
    keys = " ".join(ve.DEFAULTS.keys()).lower()
    for banned in ("max_duration", "max_seconds", "duration_limit", "limit"):
        assert banned not in keys
    assert not hasattr(vt, "MAX_DURATION")
    assert vt.YOUTUBE_SHORTS_MAX_SECONDS == 180.0  # 판정 기준일 뿐, 자르는 값이 아니다


def test_long_script_is_not_clipped_by_estimate():
    scenes = [{"narration": "가" * 300 + "."} for _ in range(6)]
    stats = vt.estimate_script(scenes, rate_pct=4)
    assert stats["seconds"] > 240, stats


# ── 대본 분량 미리보기 ─────────────────────────────────────────────────

def test_estimate_speech_seconds_scales_with_rate():
    base = vt.estimate_speech_seconds("가" * 67, 0)
    fast = vt.estimate_speech_seconds("가" * 67, 20)
    assert 9.5 <= base <= 10.5, base          # 6.7자/초 → 67자 ≈ 10초
    assert fast < base


def test_estimate_script_counts_chars_sentences_scenes():
    scenes = [
        {"narration": "첫 문장입니다. 두 번째 문장입니다."},
        {"narration": "세 번째 문장입니다!"},
    ]
    s = vt.estimate_script(scenes, rate_pct=4, sentence_gap=0.2)
    assert s["scenes"] == 2 and s["sentences"] == 3
    assert s["chars"] == len("첫 문장입니다. 두 번째 문장입니다.") + len("세 번째 문장입니다!")


def test_chars_needed_for_4m30():
    need = vt.chars_needed_for(270, 4)
    assert 1700 <= need <= 2000, need  # 270초 × 약 6.97자/초


def test_estimate_script_matches_engine_wrapper():
    cfg = {"scenes": [{"narration": "문장입니다. 다음 문장입니다."}]}
    a = ve.estimate_script(cfg, {"format": "longform_720p", "tone": "차분한 중저음 (기본)"})
    b = vt.estimate_script(cfg["scenes"], rate_pct=4, sentence_gap=0.2)
    assert a["seconds"] == b["seconds"] and a["chars"] == b["chars"]


# ── 유튜브 쇼츠 분류 판정 ───────────────────────────────────────────────

def test_youtube_marks_vertical_3min_as_shorts():
    assert vt.will_be_youtube_shorts(180.01, 1080, 1920) is True    # 실제 쇼츠로 분류된 사례
    assert vt.will_be_youtube_shorts(170.0, 1080, 1920) is True
    assert vt.will_be_youtube_shorts(185.0, 1080, 1920) is False    # 3분 5초 → 일반 동영상
    assert vt.will_be_youtube_shorts(270.0, 1080, 1920) is False
    assert vt.will_be_youtube_shorts(120.0, 1920, 1080) is False    # 가로 → 일반 동영상
    assert vt.will_be_youtube_shorts(90.0, 1080, 1080) is True      # 정사각도 쇼츠


def test_engine_reexports_shorts_rule():
    assert ve.will_be_youtube_shorts(175.0, 1080, 1920) is True
    assert ve.will_be_youtube_shorts(175.0, 1280, 720) is False
    assert ve.YOUTUBE_SHORTS_MAX_SECONDS == vt.YOUTUBE_SHORTS_MAX_SECONDS


def test_format_seconds_text():
    assert ve.format_seconds(45) == "45초"
    assert ve.format_seconds(270) == "4분 30초"
    assert ve.format_seconds(180.01) == "3분 00초"


# ── 오버레이 레이아웃 ──────────────────────────────────────────────────

def test_overlay_png_size_matches_output_frame():
    with tempfile.TemporaryDirectory() as td:
        cases = [("shorts", 1080, 1920), ("longform", 1920, 1080), ("longform", 1280, 720)]
        for mode, w, h in cases:
            out = os.path.join(td, f"ov_{mode}_{w}.png")
            ve.render_overlay_png(mode, "테스트 채널", "제목\n두 번째 줄", "장면 제목",
                                  "자막 첫 줄\n자막 둘째 줄", 0, 5, out,
                                  transparent=True, width=w, height=h)
            assert Image.open(out).size == (w, h), (mode, w, h)

            solid = os.path.join(td, f"solid_{mode}_{w}.png")
            ve.render_overlay_png(mode, "테스트 채널", "제목", "장면 제목", "자막", 0, 5, solid,
                                  transparent=False, width=w, height=h)
            assert Image.open(solid).size == (w, h)


def test_overlay_default_size_keeps_backward_compat():
    assert ve.overlay_size("shorts") == (1080, 1920)
    assert ve.overlay_size("longform") == (1920, 1080)


def test_photo_overlay_keeps_more_of_the_image_visible():
    """업로드 이미지 모드(photo=True)는 글자 띠를 얇게 해서 그림이 화면을 더 많이 차지한다."""
    with tempfile.TemporaryDirectory() as td:
        for mode, w, h in (("shorts", 1080, 1920), ("longform", 1280, 720)):
            clear = []
            for photo in (False, True):
                out = os.path.join(td, f"{mode}_{photo}.png")
                ve.render_overlay_png(mode, "채널", "제목", "장면", "자막 한 줄", 0, 3, out,
                                      transparent=True, width=w, height=h, photo=photo)
                alpha = Image.open(out).convert("RGBA").getchannel("A")
                clear.append(sum(1 for a in alpha.tobytes() if a == 0))
            assert clear[1] > clear[0], f"{mode}: 사진 모드가 글자 띠가 더 얇아야 합니다 {clear}"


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
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"ERROR {name}: {type(e).__name__}: {e}")
    print("실패:", failures)
    sys.exit(1 if failures else 0)
