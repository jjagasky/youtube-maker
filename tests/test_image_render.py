"""업로드 이미지 모드 E2E — 실제 ffmpeg로 Ken Burns 모션 + 장면 fade 전환을 렌더해 검증한다.

TTS(edge-tts)만 결정론적 무음 오디오로 바꿔 끼우고, 그 뒤의 모든 단계
(프레임 격자 → 이미지 순서 매칭 → Ken Burns 클립 → xfade 합성 → 길이/해상도 검증)는
실제 코드 경로를 그대로 탄다. Pixabay/Pexels 키는 하나도 쓰지 않는다.

`python3 tests/test_image_render.py` (약 30~60초)
"""

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import image_matcher as im  # noqa: E402
import video_engine as ve  # noqa: E402
import video_timing as vt  # noqa: E402


# ── 도우미 ──────────────────────────────────────────────────────────────

def fake_tts(seconds: float):
    """edge-tts 대신 '정확히 seconds초'짜리 무음 오디오를 만드는 가짜 합성기."""

    async def _fake(text, voice, rate, pitch, out_mp3, attempts=3):
        pcm = b"\x00" * (int(round(seconds * vt.AUDIO_RATE)) * 2)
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


def make_images(tmp: str, colors, size=(900, 1500)) -> list[str]:
    out = []
    for i, color in enumerate(colors):
        path = os.path.join(tmp, f"scene_{i + 1}.png")
        Image.new("RGB", size, color).save(path)
        out.append(path)
    return out


def patterned_image(tmp: str, size=(900, 1500)) -> str:
    """모션(줌·패닝) 확인용 — 점이 찍힌 이미지(단색이면 움직여도 픽셀이 같다)."""
    img = Image.new("RGB", size, (20, 40, 80))
    pixels = img.load()
    for y in range(0, size[1], 40):
        for x in range(0, size[0], 40):
            for dy in range(12):
                for dx in range(12):
                    if x + dx < size[0] and y + dy < size[1]:
                        pixels[x + dx, y + dy] = (250, 240, 60)
    path = os.path.join(tmp, "pattern.png")
    img.save(path)
    return path


def render(cfg, overrides, seconds, image_paths, **kwargs):
    original = ve.tts_sentence
    ve.tts_sentence = fake_tts(seconds)
    try:
        meta = {}
        tmp_out = tempfile.mkdtemp(prefix="ytm_img_")
        out = os.path.join(tmp_out, "out.mp4")
        data = ve.build_video_sync(cfg, "", progress=None, overrides=overrides, meta=meta,
                                   output_path=out, image_paths=image_paths, **kwargs)
        with open(out, "rb") as f:
            head = f.read(64)
        assert data == b"", "output_path를 주면 bytes를 돌려주지 않는다"
        assert head[4:8] == b"ftyp", "MP4 파일이 만들어지지 않았습니다"
        return out, meta
    finally:
        ve.tts_sentence = original


def frame_seq(path: str, crop: tuple[int, int, int, int]) -> list[tuple[int, int, int]]:
    """영상 전체에서 crop 영역을 1×1로 줄인 프레임별 평균 색을 뽑는다(전체 프레임, 가볍다)."""
    w, h, x, y = crop
    p = subprocess.run(
        [ve.ffmpeg_exe(), "-v", "error", "-i", path,
         "-vf", f"crop={w}:{h}:{x}:{y},scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
    )
    raw = p.stdout
    return [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw) - 2, 3)]


# 쇼츠 1080×1920에서 자막 띠(위 520px·아래 1180px~)를 피한 가운데 영역
SHORTS_CROP = (600, 400, 240, 760)


# ── 테스트 ──────────────────────────────────────────────────────────────

def test_shorts_image_mode_uses_kenburns_and_fade_without_stock_keys():
    with tempfile.TemporaryDirectory() as tmp:
        images = make_images(tmp, [(220, 20, 20), (20, 220, 20), (20, 20, 220)])
        cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "이미지 쇼츠", "scenes": build_scenes(3, 2)}
        out, meta = render(cfg, {"format": "shorts", "tone": "차분한 중저음 (기본)"}, 2.5, images)

        assert (meta["width"], meta["height"]) == (1080, 1920), meta
        assert meta["has_audio"] is True
        assert meta["image_mode"] is True and meta["image_count"] == 3
        assert meta["image_source"] == "fallback", meta.get("image_note")
        assert "올린 순서" in (meta.get("image_note") or ""), meta.get("image_note")
        assert meta["transitions"] == 2 and meta["transition"] == "fade", meta
        assert meta["cuts"] == 3, "이미지 모드는 장면 하나에 클립 하나"
        # 핵심: 장면 사이 겹침(0.5초×2)을 보정해도 전체 길이는 음성과 정확히 같다
        assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15, meta
        assert meta["duration"] > 15.0, meta

        # 첫 장면은 첫 이미지(빨강), 마지막 장면은 마지막 이미지(파랑)
        colors = frame_seq(out, SHORTS_CROP)
        assert len(colors) > 400, len(colors)
        r0, g0, b0 = colors[0]
        assert r0 > 150 and g0 < 80 and b0 < 80, colors[0]
        r1, g1, b1 = colors[-1]
        assert b1 > 150 and r1 < 80, colors[-1]


def test_fade_transitions_are_actually_blended():
    with tempfile.TemporaryDirectory() as tmp:
        images = make_images(tmp, [(220, 20, 20), (20, 220, 20), (20, 20, 220)])
        cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "전환 확인", "scenes": build_scenes(3, 2)}
        out, meta = render(cfg, {"format": "shorts", "tone": "차분한 중저음 (기본)"}, 2.5, images)

        colors = frame_seq(out, SHORTS_CROP)
        # 빨강→초록, 초록→파랑: 두 색이 섞인 프레임이 각 전환마다 0.5초(15프레임)씩 있어야 한다.
        red_green = [c for c in colors if c[0] > 60 and c[1] > 60 and c[2] < 60]
        green_blue = [c for c in colors if c[1] > 60 and c[2] > 60 and c[0] < 60]
        assert 8 <= len(red_green) <= 40, f"fade 프레임 {len(red_green)}개"
        assert 8 <= len(green_blue) <= 40, f"fade 프레임 {len(green_blue)}개"
        assert meta["transitions"] == 2


def test_ken_burns_motion_moves_pixels_inside_one_scene():
    with tempfile.TemporaryDirectory() as tmp:
        image = patterned_image(tmp)
        cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "모션 확인", "scenes": build_scenes(1, 2)}
        out, meta = render(cfg, {"format": "shorts", "tone": "차분한 중저음 (기본)"}, 2.5, [image])

        assert meta["transitions"] == 0, "장면이 하나면 전환은 없다"
        colors = frame_seq(out, SHORTS_CROP)
        # 단순 색 평균은 모션에도 비슷할 수 있어, 프레임 두 장을 실제로 뽑아 픽셀을 비교한다.
        frames = []
        for idx in (10, len(colors) - 50):
            p = os.path.join(tmp, f"f{idx}.png")
            subprocess.run([ve.ffmpeg_exe(), "-y", "-v", "error", "-i", out, "-vf",
                            f"select=eq(n\\,{idx})", "-frames:v", "1", p], check=True)
            frames.append(Image.open(p).convert("L"))

        from PIL import ImageChops
        diff = ImageChops.difference(frames[0], frames[1]).convert("L")
        data = diff.tobytes()
        mean = sum(data) / max(1, len(data))
        assert mean > 1.0, f"줌/패닝 모션이 적용되지 않은 것 같습니다 (평균 차이 {mean:.3f})"


def test_longform_16_9_reuses_one_image_for_many_scenes():
    with tempfile.TemporaryDirectory() as tmp:
        images = make_images(tmp, [(200, 60, 60)], size=(1600, 900))
        cfg = {"mode": "longform", "channel_name": "테스트 채널", "title": "롱폼 이미지",
               "scenes": build_scenes(2, 1)}
        out, meta = render(cfg, {"format": "longform_720p", "tone": "차분한 중저음 (기본)"}, 2.0, images)

        assert (meta["width"], meta["height"]) == (1280, 720), meta
        assert meta["image_count"] == 1 and meta["transitions"] == 1
        assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15, meta
        assert os.path.getsize(out) > 8_000


def test_gemini_mapping_decides_which_image_opens_the_video():
    """Gemini가 [2,0,1]로 답하면 첫 장면에 세 번째 이미지(파랑)가 나와야 한다."""

    class FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "[2, 0, 1]"}]}}]}

    original = im.requests.post
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(url)
        return FakeResp()

    im.requests.post = fake_post
    try:
        with tempfile.TemporaryDirectory() as tmp:
            images = make_images(tmp, [(220, 20, 20), (20, 220, 20), (20, 20, 220)])
            cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "AI 순서",
                   "scenes": build_scenes(3, 2)}
            out, meta = render(cfg, {"format": "shorts", "tone": "차분한 중저음 (기본)"}, 2.5, images,
                               gemini_key="test-key", auto_match_images=True)
    finally:
        im.requests.post = original

    assert calls and "gemini-flash-lite-latest:generateContent" in calls[0], calls
    assert meta["image_source"] == "ai", meta.get("image_note")
    assert meta["image_model"] == "gemini-flash-lite-latest"
    assert "Gemini" in (meta.get("image_note") or "")

    colors = frame_seq(out, SHORTS_CROP)
    r0, g0, b0 = colors[0]
    assert b0 > 150 and r0 < 80, f"첫 장면이 세 번째 이미지(파랑)여야 합니다: {colors[0]}"
    assert meta["transitions"] == 2
    assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15


def test_auto_match_off_never_calls_gemini():
    def boom(*a, **k):  # noqa: ANN002, ANN003
        raise AssertionError("자동 맞춤을 껐으면 Gemini를 부르면 안 됩니다")

    original = im.requests.post
    im.requests.post = boom
    try:
        with tempfile.TemporaryDirectory() as tmp:
            images = make_images(tmp, [(220, 20, 20), (20, 220, 20)])
            cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "자동 맞춤 끔",
                   "scenes": build_scenes(2, 1)}
            out, meta = render(cfg, {"format": "shorts", "tone": "차분한 중저음 (기본)"}, 2.0, images,
                               gemini_key="test-key", auto_match_images=False)
    finally:
        im.requests.post = original

    assert meta["image_source"] == "fallback"
    assert "껐습니다" in (meta.get("image_note") or ""), meta.get("image_note")


def test_image_mode_still_verifies_duration_on_many_scenes():
    """장면 12개(전환 11회)에서도 겹침 보정 후 길이가 프레임 단위로 유지되는지."""
    with tempfile.TemporaryDirectory() as tmp:
        images = make_images(tmp, [(40 * i % 255, 90, 180) for i in range(12)], size=(720, 1280))
        cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "12장면", "scenes": build_scenes(12, 1)}
        out, meta = render(cfg, {"format": "shorts", "tone": "차분한 중저음 (기본)"}, 1.0, images)

        assert meta["image_count"] == 12 and meta["transitions"] == 11
        assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15, meta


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
