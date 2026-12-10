"""E2E 렌더링 테스트 — 실제 ffmpeg로 9:16 쇼츠와 16:9 롱폼을 끝까지 만들어 검증한다.

TTS(edge-tts)만 결정론적 무음 오디오로 바꿔 끼우고, 그 뒤의 모든 단계
(문장 분할 → 프레임 격자 → 컷 분할 → 오버레이 → 세그먼트 렌더 → 합성 → 길이/해상도 검증)는
실제 코드 경로를 그대로 탄다. Pixabay 키가 없으므로 카드 배경으로 렌더된다.

`python3 tests/test_e2e_render.py` (약 1~2분)
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import video_engine as ve  # noqa: E402
import video_timing as vt  # noqa: E402

SENT_SECONDS = {}  # 문장 → 길이(초). 비어 있으면 DEFAULT 아래 값 사용


def fake_tts(seconds: float):
    """edge-tts 대신 '정확히 seconds초'짜리 무음 오디오를 만드는 가짜 합성기."""

    async def _fake(text, voice, rate, pitch, out_mp3, attempts=3):
        pcm = b"\x00" * (int(round(seconds * vt.AUDIO_RATE)) * 2)
        # 확장자는 .mp3지만 내용은 WAV → decode_to_wav(ffmpeg)가 내용으로 판별해 변환한다.
        ve.write_wav(out_mp3, pcm)
        return True

    return _fake


def build_scenes(count: int, sentences: int) -> list[dict]:
    scenes = []
    for i in range(count):
        sents = [f"{i + 1}번 장면의 {k + 1}번째 문장입니다." for k in range(sentences)]
        scenes.append({
            "keyword": "nature landscape",
            "keywords": ["nature landscape"],
            "heading": f"{i + 1}번 장면",
            "narration": " ".join(sents),
            "subtitle": f"{i + 1}번 장면의 자막입니다.",
        })
    return scenes


def render(cfg, overrides, seconds):
    original = ve.tts_sentence
    ve.tts_sentence = fake_tts(seconds)
    try:
        meta = {}
        data = ve.build_video_sync(cfg, "", progress=None, overrides=overrides, meta=meta)
    finally:
        ve.tts_sentence = original
    return data, meta


def test_e2e_shorts_9_16_keeps_full_length():
    scenes = build_scenes(2, 3)  # 2장면 × 3문장 × 5초 ≈ 32초
    cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "쇼츠 테스트", "scenes": scenes}
    data, meta = render(cfg, {"format": "shorts", "tone": "차분한 중저음 (기본)"}, 5.0)

    assert len(data) > 50_000, len(data)
    assert (meta["width"], meta["height"]) == (1080, 1920), meta
    assert meta["has_audio"] is True
    assert meta["duration"] > 30.0, meta
    assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15, meta
    assert meta["cuts"] >= 4, meta            # 장면마다 2컷 이상
    assert meta["youtube_shorts"] is True     # 3분 이하 세로 → 쇼츠 분류(경고 대상)


def test_e2e_longform_16_9_four_and_half_minutes_not_truncated():
    # 6장면 × 7문장 × 6.5초 ≈ 283초 (4분 43초) — 180초에서 잘리면 안 된다
    scenes = build_scenes(6, 7)
    cfg = {
        "mode": "longform",
        "channel_name": "테스트 채널",
        "title": "롱폼 테스트\n두 번째 줄",
        "scenes": scenes,
    }
    data, meta = render(cfg, {"format": "longform_720p", "tone": "차분한 중저음 (기본)"}, 6.5)

    assert len(data) > 500_000, len(data)
    assert (meta["width"], meta["height"]) == (1280, 720), meta
    assert meta["has_audio"] is True
    # 핵심: 180초 하드 리밋이 없어졌는지 — 전체 음성 길이가 그대로 남아야 한다
    assert meta["duration"] > 270.0, meta
    assert meta["audio_duration"] > 270.0, meta
    assert abs(meta["duration"] - meta["audio_duration"]) <= 0.5, meta
    assert meta["youtube_shorts"] is False    # 가로(16:9) → 일반 동영상
    assert meta["cuts"] >= 40, meta           # 롱폼은 컷 호흡 3.5~7초


def test_e2e_longform_1080p_resolution():
    scenes = build_scenes(2, 2)
    cfg = {"mode": "longform", "channel_name": "테스트 채널", "title": "1080p 테스트", "scenes": scenes}
    data, meta = render(cfg, {"format": "longform_1080p", "tone": "차분한 중저음 (기본)"}, 3.0)

    assert (meta["width"], meta["height"]) == (1920, 1080), meta
    assert meta["duration"] > 10.0, meta
    assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15, meta


def test_output_path_writes_file_and_skips_bytes():
    """백그라운드 작업용: output_path를 주면 그 자리에 MP4를 쓰고 bytes는 돌려주지 않는다."""
    scenes = build_scenes(1, 2)
    cfg = {"mode": "longform", "channel_name": "테스트 채널", "title": "output_path 테스트", "scenes": scenes}
    tmpdir = tempfile.mkdtemp(prefix="ytm_out_")
    out = os.path.join(tmpdir, "nested", "job.mp4")

    original = ve.tts_sentence
    ve.tts_sentence = fake_tts(3.0)
    try:
        meta = {}
        data = ve.build_video_sync(cfg, "", progress=None, overrides={"format": "longform_720p"},
                                   meta=meta, output_path=out)
    finally:
        ve.tts_sentence = original

    assert data == b""                       # 메모리에 MP4를 올리지 않는다
    assert os.path.getsize(out) > 20_000
    info = ve.probe_video(out)
    assert (info["width"], info["height"]) == (1280, 720), info
    assert abs(info["duration"] - meta["duration"]) < 0.2, (info, meta)
    assert meta["has_audio"] is True


def test_probe_video_reads_real_output():
    scenes = build_scenes(1, 2)
    cfg = {"mode": "longform", "channel_name": "테스트 채널", "title": "probe 테스트", "scenes": scenes}
    data, meta = render(cfg, {"format": "longform_720p", "tone": "차분한 중저음 (기본)"}, 3.0)

    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        info = ve.probe_video(path)
        assert (info["width"], info["height"]) == (1280, 720), info
        assert abs(info["duration"] - meta["duration"]) < 0.2, (info, meta)
        assert info["has_audio"] is True
    finally:
        os.remove(path)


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
