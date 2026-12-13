"""영상 타이밍 계산 단위 테스트 — `python3 -m pytest tests/ -q` 또는 `python3 tests/test_video_timing.py`."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import video_timing as vt  # noqa: E402


def approx(a, b, tol=1e-3):
    return abs(a - b) <= tol


def test_split_sentences():
    s = vt.split_sentences("문을 열면 까먹죠? 뇌가 리셋합니다. 다시 돌아가 보세요!")
    assert len(s) == 3, s
    assert s[0].endswith("까먹죠?")


def test_split_sentences_no_punctuation():
    s = vt.split_sentences("쉼표도 없는 한 문장")
    assert s == ["쉼표도 없는 한 문장"]


def test_quantize_and_samples():
    assert vt.quantize_frames(8.0) == 240
    # 1프레임 = 정확히 800샘플 (24kHz / 30fps)
    assert vt.samples_for_frames(240) == 240 * 800
    assert vt.AUDIO_RATE % vt.VIDEO_FPS == 0


def test_plan_fill_long_source_trims():
    src_len, speed = vt.plan_fill(20.0, 4.5)
    assert approx(src_len, 4.5) and approx(speed, 1.0)


def test_plan_fill_short_source_never_freezes():
    # 2.1초 클립으로 9초 씬 → 반복 + 완만한 배속, 길이는 항상 씬 길이와 일치
    src_len, speed = vt.plan_fill(2.1, 9.0)
    assert src_len >= 9.0 or approx(src_len * speed, 9.0)
    assert approx(src_len * speed, 9.0)
    assert 0.6 <= speed <= 1.6, speed


def test_plan_fill_all_lengths_equal_target():
    for src in (0.5, 1.0, 2.9, 3.0, 7.3, 12.0):
        for tgt in (2.0, 3.2, 4.5, 8.0, 13.0):
            src_len, speed = vt.plan_fill(src, tgt)
            assert approx(src_len * speed, tgt, 1e-6), (src, tgt, src_len, speed)


def test_plan_fill_unknown_duration():
    src_len, speed = vt.plan_fill(0.0, 4.0)
    assert approx(src_len, 4.0) and approx(speed, 1.0)


def test_plan_cuts_cue_aligned_and_contiguous():
    cues = [0.10, 4.2, 7.8]
    cuts = vt.plan_cuts(cues, 12.4, 2.2, 4.5)
    assert cuts[0][0] == 0.0
    assert approx(cuts[-1][1], 12.4)
    for (a, b), (c, d) in zip(cuts, cuts[1:]):
        assert approx(b, c), (cuts)
    for a, b in cuts:
        assert 1.0 <= (b - a) <= 4.5 * 1.5 + 1e-6, (a, b)


def test_plan_cuts_splits_long_single_sentence():
    cuts = vt.plan_cuts([0.1], 10.0, 2.2, 4.5)
    assert len(cuts) >= 3  # 10초 한 문장도 3~5초마다 컷


def test_plan_cuts_merges_tiny_segments():
    cues = [0.05, 0.6, 9.0]  # 두 번째 문장이 아주 짧음
    cuts = vt.plan_cuts(cues, 10.0, 2.2, 4.5)
    assert all((b - a) >= 1.0 for a, b in cuts), cuts


def test_plan_cuts_sums_to_total():
    for total in (3.0, 7.7, 12.4, 25.3):
        cuts = vt.plan_cuts([0.1, 2.0, 6.0], total, 2.2, 4.5)
        assert approx(sum(b - a for a, b in cuts), total, 1e-3)


def test_frame_bounds_sum_exact():
    cuts = [(0.0, 3.33), (3.33, 7.01), (7.01, 9.99)]
    bounds = vt.frame_bounds(cuts, 300)
    segs = vt.segment_frames(bounds)
    assert sum(segs) == 300
    assert all(s >= 1 for s in segs)


def test_percent_parse():
    assert vt.parse_percent("+8%") == 8
    assert vt.parse_percent("-4%") == -4
    assert vt.parse_percent(3) == 3
    assert vt.format_percent(-6) == "-6%"
    assert vt.format_percent(4) == "+4%"


# ── 장면 겹침(xfade) 계산 ──────────────────────────────────────────────

def test_plan_xfade_keeps_total_length_equal_to_scene_frames():
    scenes = [150, 120, 90]          # 5초 · 4초 · 3초 (30fps)
    overlap = 15                     # 0.5초
    clips, offsets = vt.plan_xfade(scenes, overlap)

    assert clips == [150, 135, 105], clips           # 뒤 클립만 겹침만큼 길다
    assert offsets == [135, 255], offsets            # 전환 시작 프레임
    assert sum(clips) - (len(scenes) - 1) * overlap == sum(scenes), "겹침 계산 후 총 길이 보존"
    assert all(o > 0 for o in offsets)
    # 전환 j는 앞 클립들의 끝에서 시작한다: offset = (앞 클립 합) - (j+1)*겹침
    assert offsets[0] == clips[0] - overlap
    assert offsets[1] == clips[0] + clips[1] - 2 * overlap


def test_plan_xfade_single_scene_has_no_transition():
    assert vt.plan_xfade([300], 15) == ([300], [])
    assert vt.plan_xfade([300], 0) == ([300], [])


def test_can_xfade_rejects_too_short_scenes():
    assert vt.can_xfade([150, 120], 15) is True
    assert vt.can_xfade([150], 15) is False            # 장면 1개
    assert vt.can_xfade([150, 16], 15) is False        # 겹침보다 짧은 장면
    assert vt.can_xfade([150, 120], 0) is False


def test_plan_cuts_single_short_scene_does_not_crash():
    """min_cut보다 짧은 한 장면(예: 한 문장 마무리)도 구간 하나로 안전하게 나뉜다.

    2026-12-13: 합칠 이웃이 없는데도 이웃을 찾다가 IndexError가 나던 문제를 고쳤다(자막 E2E에서 발견).
    """
    assert vt.plan_cuts([0.1], 1.95, 3.5, 7.0) == [(0.0, 1.95)]
    assert vt.plan_cuts([0.1], 1.5, 2.2, 4.5) == [(0.0, 1.5)]
    assert vt.plan_cuts([], 1.2, 2.2, 4.5) == [(0.0, 1.2)]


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
