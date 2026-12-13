"""'내 이미지 + 스톡 영상 혼합 (AI 연상)' 테스트.

- image_matcher.suggest_hybrid_plan: Gemini 응답 파싱 · 실패 시 폴백(예외 없음)
- video_engine.plan_hybrid_segments: 이미지 컷 + 스톡 컷 배치 계획
- 실제 ffmpeg 렌더: 업로드 이미지와 연상 스톡 영상이 한 영상에서 섞이는지

`python3 tests/test_hybrid.py` 로도 실행된다(렌더 2건 포함 약 40~70초).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import image_matcher as im  # noqa: E402
import video_engine as ve  # noqa: E402
import video_timing as vt  # noqa: E402


# ── 도우미 ──────────────────────────────────────────────────────────────

SCENES = [
    {"keyword": "door open", "keywords": ["door open", "walking hallway"],
     "heading": "현관문만 지나면 까먹는 이유", "narration": "문만 열고 들어가면 머릿속이 하얘지죠.",
     "subtitle": "문지방 효과"},
    {"keyword": "brain network", "keywords": ["brain network"],
     "heading": "뇌의 문지방 효과", "narration": "뇌는 문을 통과할 때 새 공간이 시작됐다고 판단해요.",
     "subtitle": "뇌의 착각"},
    {"keyword": "desk work", "keywords": ["desk work"],
     "heading": "기억 리셋", "narration": "그래서 이전 방의 기억을 서랍에 넣어 버립니다.",
     "subtitle": "기억 정리"},
]


def make_image(path: str, color=(200, 40, 40), size=(600, 1000)) -> str:
    Image.new("RGB", size, color).save(path)
    return path


def images_in(tmp: str, count: int) -> list[str]:
    return [make_image(os.path.join(tmp, f"img{i}.png"), ((40 * i) % 255, 90, 180))
            for i in range(count)]


def gemini_payload(text: str) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]}


class FakeResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload, ensure_ascii=False)

    def json(self):
        return self._payload


class FakePost:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers or {}, "body": json, "timeout": timeout})
        resp = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(resp, Exception):
            raise resp
        return resp


def parts_of(call) -> list:
    return call["body"]["contents"][0]["parts"]


# ═══════════════════════════════════════════════════════════════════════
# 1) image_matcher — 프롬프트 · 파싱 · 폴백
# ═══════════════════════════════════════════════════════════════════════

def test_hybrid_prompt_asks_for_image_mapping_and_english_queries():
    prompt = im.build_hybrid_prompt(["장면 A", "장면 B"], 4)
    assert "queries" in prompt and "images" in prompt
    assert "장면 수(2)" in prompt and "0부터 3까지" in prompt
    assert "버리지 말고" in prompt, "모든 이미지를 쓰라는 지시가 있어야 합니다"
    assert "다음 장면" in prompt and "영어" in prompt
    assert "[장면 2개]" in prompt and "[이미지 4장]" in prompt


def test_parse_hybrid_object_fills_unused_image_into_empty_scene():
    text = ('```json\n'
            '{"images": [[0], [], []], "queries": [["door open", "hallway"], '
            '["brain network"], ["desk work"]]}\n```')
    parsed, repaired = im.parse_hybrid(text, 3, 2)
    assert parsed is not None
    groups = parsed["groups"]
    assert len(groups) == 3
    flat = sorted(i for g in groups for i in g)
    assert flat == [0, 1], flat                      # 이미지 2장 모두 배치
    assert repaired is True                          # 빈 장면 채움 = 자동 보정
    assert parsed["queries"][0] == ["door open", "hallway"]


def test_parse_hybrid_accepts_flat_null_mapping():
    parsed, _ = im.parse_hybrid('{"images": [0, null, 1], "queries": [[], [], []]}', 3, 2)
    assert parsed is not None
    assert parsed["groups"] == [[0], [], [1]]


def test_parse_hybrid_fills_minimum_queries_per_scene():
    parsed, _ = im.parse_hybrid('{"images": [[0]], "queries": [["door open"]]}', 1, 1)
    assert parsed is not None
    assert len(parsed["queries"][0]) >= im.HYBRID_QUERIES_MIN


def test_parse_hybrid_rejects_garbage():
    assert im.parse_hybrid("검색어를 만들 수 없습니다.", 2, 2) == (None, False)
    assert im.parse_hybrid("", 2, 2) == (None, False)


def test_clean_query_keeps_short_english_only():
    assert im.clean_query("  Door  Open!! ") == "Door Open"
    assert im.clean_query("문 열림") == ""
    assert im.clean_query("very long english query with words") == "very long english"


def test_no_key_falls_back_to_script_keywords_and_uses_every_image():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)

        def boom(*a, **k):  # noqa: ANN002, ANN003
            raise AssertionError("키가 없으면 API를 부르면 안 됩니다")

        got = im.suggest_hybrid_plan(SCENES, images, gemini_key="", post=boom)

    assert got["source"] == "fallback" and got["error"] is None
    flat = sorted(i for g in got["group_mapping"] for i in g)
    assert flat == [0, 1], "이미지 2장이 모두 배치돼야 합니다"
    assert len(got["queries"]) == len(SCENES)
    assert all(len(q) >= im.HYBRID_QUERIES_MIN for q in got["queries"]), got["queries"]
    assert "door open" in got["queries"][0]
    assert "올린 순서" in got["message"]


def test_ai_answer_is_applied_and_request_carries_all_images():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 3)
        answer = json.dumps({
            "images": [[2], [], [0, 1]],
            "queries": [["door open", "dark hallway"], ["brain network", "neuron light"],
                        ["desk work", "office window"]],
        })
        post = FakePost([FakeResp(gemini_payload(answer))])
        got = im.suggest_hybrid_plan(SCENES, images, gemini_key=" hyb-key ", post=post)

    assert got["source"] == "ai", got.get("message")
    assert got["model"] == "gemini-flash-lite-latest"
    assert got["groups"][0] == [images[2]]
    assert got["groups"][1] == []
    assert got["groups"][2] == [images[0], images[1]]
    assert got["mapping"][1] is None
    assert got["queries"][0] == ["door open", "dark hallway"]
    assert "스톡 검색어" in got["message"]
    assert "스톡 영상으로 채웁니다" in got["message"], "이미지 없는 장면 안내가 있어야 합니다"

    call = post.calls[0]
    assert "gemini-flash-lite-latest:generateContent" in call["url"]
    assert call["headers"]["x-goog-api-key"] == "hyb-key"
    assert sum(1 for p in parts_of(call) if "inline_data" in p) == 3
    assert "queries" in parts_of(call)[0]["text"]


def test_api_error_falls_back_with_reason():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([FakeResp({"error": {"message": "API key not valid"}}, status_code=400)])
        got = im.suggest_hybrid_plan(SCENES, images, gemini_key="bad", post=post)

    assert got["source"] == "fallback"
    assert "실패" in got["message"] and "API key not valid" in got["message"], got["message"]
    assert "API key not valid" in got["error"]
    assert all(len(q) >= im.HYBRID_QUERIES_MIN for q in got["queries"])


def test_unparsable_answer_falls_back():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([FakeResp(gemini_payload("죄송하지만 만들 수 없습니다."))])
        got = im.suggest_hybrid_plan(SCENES, images, gemini_key="k", post=post)

    assert got["source"] == "fallback" and got["error"] == "parse_failed"


def test_network_exception_falls_back():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        got = im.suggest_hybrid_plan(SCENES, images, gemini_key="k",
                                     post=FakePost([TimeoutError("timed out")]))
    assert got["source"] == "fallback" and got["error"]


def test_more_images_than_scenes_are_all_placed():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 7)
        got = im.suggest_hybrid_plan(SCENES, images, gemini_key="")
    flat = sorted(i for g in got["group_mapping"] for i in g)
    assert flat == list(range(7)), flat


# ═══════════════════════════════════════════════════════════════════════
# 2) video_engine — 혼합 컷 계획
# ═══════════════════════════════════════════════════════════════════════

def test_image_slot_positions_start_first_and_spread():
    assert ve.image_slot_positions(3, 1) == [0]
    assert ve.image_slot_positions(4, 2) == [0, 3]
    assert ve.image_slot_positions(3, 3) == [0, 1, 2]
    assert ve.image_slot_positions(2, 0) == []


def test_plan_hybrid_segments_alternates_image_and_stock():
    segs = ve.plan_hybrid_segments([90, 90], [1, 1], [[], []], fps=30,
                                   cut_min=2.2, cut_max=4.5, stock_available=True)
    assert [s["kind"] for s in segs] == ["image", "stock", "image", "stock"]
    assert [s["image"] for s in segs] == [0, None, 0, None]
    assert [s["stock"] for s in segs] == [None, 0, None, 0]
    assert [s["start"] for s in segs] == [0, 45, 0, 45]


def test_plan_hybrid_segments_keep_every_image_and_total_frames():
    frames = [120, 120, 120]
    counts = [3, 0, 2]
    segs = ve.plan_hybrid_segments(frames, counts, [[10, 60], [], []], fps=30,
                                   stock_available=True)
    for scene, total in enumerate(frames):
        got = sum(s["frames"] for s in segs if s["scene"] == scene)
        assert got == total, (scene, got, total)
        used = sorted(s["image"] for s in segs if s["scene"] == scene and s["kind"] == "image")
        assert used == list(range(counts[scene])), (scene, used)
    # 이미지가 없는 장면은 전부 스톡 영상
    assert all(s["kind"] == "stock" for s in segs if s["scene"] == 1)


def test_plan_hybrid_segments_without_stock_uses_uploaded_images():
    segs = ve.plan_hybrid_segments([90, 90], [2, 1], [[], []], fps=30, stock_available=False)
    assert all(s["kind"] == "image" for s in segs)
    assert sorted(s["image"] for s in segs if s["scene"] == 0) == [0, 1]
    assert sum(s["frames"] for s in segs) == 180


def test_plan_hybrid_segments_without_images_or_stock_uses_cards():
    segs = ve.plan_hybrid_segments([90], [0], [[]], fps=30, stock_available=False)
    assert segs and all(s["kind"] == "card" for s in segs)
    assert sum(s["frames"] for s in segs) == 90


# ═══════════════════════════════════════════════════════════════════════
# 3) 실제 렌더 — 이미지 + 연상 스톡이 한 영상에 섞인다
# ═══════════════════════════════════════════════════════════════════════

SHORTS_CROP = (600, 400, 240, 760)      # 상단 배너·하단 자막을 피한 가운데


def fake_tts(seconds: float):
    async def _fake(text, voice, rate, pitch, out_mp3, attempts=3):
        ve.write_wav(out_mp3, b"\x00" * (int(round(seconds * vt.AUDIO_RATE)) * 2))
        return True

    return _fake


def build_scenes(count: int) -> list[dict]:
    return [{"keyword": f"scene {i + 1}", "keywords": [f"scene {i + 1}"],
             "heading": f"{i + 1}번 장면",
             "narration": f"{i + 1}번 장면의 첫 문장입니다. 두 번째 문장입니다.",
             "subtitle": f"{i + 1}번 장면 자막"} for i in range(count)]


def make_stock_clip(path: str, color: str = "0x1040f0", seconds: int = 4) -> str:
    subprocess.run(
        [ve.ffmpeg_exe(), "-y", "-f", "lavfi",
         "-i", f"color=c={color}:s=480x360:d={seconds}:r=30",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", path],
        check=True, capture_output=True,
    )
    return path


def patch_fake_stock(template: str):
    """Pixabay·Pexels 검색과 다운로드를 '항상 같은 모의 클립'으로 바꿔 끼운다."""
    original = (ve.search_pixabay_videos, ve.search_pexels_videos, ve.download_file)
    counter = {"n": 0}
    queries: list[str] = []

    def fake_pixabay(q, key, per_page=20):
        queries.append(q)
        counter["n"] += 1
        return [{"id": f"pix{counter['n']}", "url": f"https://cdn/{counter['n']}.mp4",
                 "duration": 6.0, "source": "pixabay"}]

    def fake_pexels(q, key, per_page=20, orientation=None):
        return []

    def fake_download(url, path, timeout=30):
        shutil.copyfile(template, path)
        return True

    ve.search_pixabay_videos = fake_pixabay
    ve.search_pexels_videos = fake_pexels
    ve.download_file = fake_download
    return original, queries


def frame_rgb(path: str, t: float, crop: tuple = SHORTS_CROP) -> tuple:
    w, h, x, y = crop
    p = subprocess.run(
        [ve.ffmpeg_exe(), "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
         "-vf", f"crop={w}:{h}:{x}:{y},scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
    )
    raw = p.stdout
    return (raw[0], raw[1], raw[2]) if len(raw) >= 3 else (0, 0, 0)


def frame_seq(path: str, crop: tuple = SHORTS_CROP) -> list[tuple]:
    w, h, x, y = crop
    p = subprocess.run(
        [ve.ffmpeg_exe(), "-v", "error", "-i", path,
         "-vf", f"crop={w}:{h}:{x}:{y},scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
    )
    raw = p.stdout
    return [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw) - 2, 3)]


def render_hybrid(cfg, image_paths, **kwargs):
    tmp_out = tempfile.mkdtemp(prefix="ytm_hybrid_")
    out = os.path.join(tmp_out, "out.mp4")
    meta = {}
    data = ve.build_video_sync(cfg, kwargs.pop("pixabay_key", ""), progress=None,
                               overrides={"format": "shorts"}, meta=meta, output_path=out,
                               image_paths=image_paths, mix_stock_with_images=True, **kwargs)
    assert data == b"", "output_path를 주면 bytes를 돌려주지 않는다"
    assert os.path.getsize(out) > 8000
    return out, meta


def test_hybrid_render_mixes_uploaded_images_and_stock_clips():
    with tempfile.TemporaryDirectory() as tmp:
        clip = make_stock_clip(os.path.join(tmp, "stock.mp4"))
        originals, queries = patch_fake_stock(clip)
        original_tts = ve.tts_sentence
        ve.tts_sentence = fake_tts(1.2)
        try:
            images = [make_image(os.path.join(tmp, "red.png"), (220, 20, 20)),
                      make_image(os.path.join(tmp, "green.png"), (20, 200, 40))]
            cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "혼합 영상",
                   "scenes": build_scenes(2)}
            out, meta = render_hybrid(cfg, images, pixabay_key="pix-key")
        finally:
            ve.tts_sentence = original_tts
            (ve.search_pixabay_videos, ve.search_pexels_videos, ve.download_file) = originals

        assert (meta["width"], meta["height"]) == (1080, 1920), meta
        assert meta["image_mode"] is True and meta["hybrid_mode"] is True, meta
        assert meta["image_count"] == 2 and meta["images_used"] == 2, meta
        assert meta["hybrid_stock_clips"] >= 2, meta
        assert meta["hybrid_images_shown"] >= 2, meta
        assert meta["cuts"] == meta["hybrid_images_shown"] + meta["hybrid_stock_clips"], meta
        assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15, meta
        assert queries, "연상 검색어로 스톡을 찾아야 합니다"
        assert not any("키가 없어" in w for w in (meta.get("warnings") or [])), meta.get("warnings")

        colors = frame_seq(out)
        assert len(colors) > 100, len(colors)
        reds = [c for c in colors if c[0] > 140 and c[1] < 90 and c[2] < 90]
        blues = [c for c in colors if c[2] > 140 and c[0] < 90]
        greens = [c for c in colors if c[1] > 140 and c[0] < 90]
        assert reds, "첫 장면 이미지(빨강)가 화면에 나와야 합니다"
        assert greens, "두 번째 장면 이미지(초록)가 화면에 나와야 합니다"
        assert blues, "연상 스톡 영상(파랑)이 이미지 사이에 들어가야 합니다"


def test_hybrid_with_fewer_images_than_scenes_puts_cards_on_the_rest():
    """이미지 1장 · 장면 3개 · 스톡 키 없음 → 첫 장면만 내 이미지, 나머지는 카드 배경."""
    with tempfile.TemporaryDirectory() as tmp:
        original_tts = ve.tts_sentence
        ve.tts_sentence = fake_tts(1.2)
        try:
            images = [make_image(os.path.join(tmp, "only.png"), (210, 30, 30))]
            cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "이미지 1장",
                   "scenes": build_scenes(3)}
            out, meta = render_hybrid(cfg, images, pixabay_key="", pexels_key="")
        finally:
            ve.tts_sentence = original_tts

        assert meta["image_count"] == 1 and meta["images_used"] == 1, meta
        assert meta["hybrid_images_shown"] >= 1, meta
        assert meta["hybrid_stock_clips"] == 0, meta
        assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15, meta


def test_hybrid_without_stock_keys_renders_images_and_warns():
    with tempfile.TemporaryDirectory() as tmp:
        original_tts = ve.tts_sentence
        ve.tts_sentence = fake_tts(1.2)
        try:
            images = [make_image(os.path.join(tmp, "a.png"), (210, 30, 30)),
                      make_image(os.path.join(tmp, "b.png"), (30, 190, 60))]
            cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "키 없는 혼합",
                   "scenes": build_scenes(2)}
            out, meta = render_hybrid(cfg, images, pixabay_key="", pexels_key="")
        finally:
            ve.tts_sentence = original_tts

        assert meta["hybrid_mode"] is True, meta
        assert meta["hybrid_stock_clips"] == 0, meta
        assert meta["hybrid_images_shown"] == meta["cuts"], meta
        assert meta["images_used"] == 2
        assert any("스톡 영상 API 키가 없어" in w for w in (meta.get("warnings") or [])), \
            meta.get("warnings")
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
