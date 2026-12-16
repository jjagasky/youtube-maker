"""2026-12-12 개편 검증 — ① 상단 오버레이 제거 ② 대사 문장 단위 자막 ③ 이미지 전부 사용.

- 상단: 기본 렌더에서 초록 배지·제목 띠·`STEP n ·` 라벨이 **한 픽셀도** 그려지지 않는다.
- 자막: 실제 대사 문장의 실측 시각 → 프레임 구간으로 1:1 동기, 좌우 여백 + 안전 영역 유지.
- 이미지: 업로드 이미지 수 > 장면 수이면 장면마다 여러 컷으로 나눠 **모든 이미지**를 쓴다.

`python3 tests/test_subtitles_and_image_groups.py` 로도 실행된다.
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

BADGE_GREEN = (16, 185, 129)     # 상단 채널 배지 색
ACCENT_GREEN = (52, 211, 153)    # 헤딩/STEP 라벨 색
SUBTITLE_YELLOW = (253, 224, 71)


# ── 도우미 ──────────────────────────────────────────────────────────────

def alpha_pixels(path: str):
    img = Image.open(path).convert("RGBA")
    return img


def count_color(img, rgb, tol=6) -> int:
    r, g, b = rgb
    raw = img.tobytes()
    n = 0
    for i in range(0, len(raw), 4):
        pr, pg, pb, pa = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]
        if pa > 40 and abs(pr - r) <= tol and abs(pg - g) <= tol and abs(pb - b) <= tol:
            n += 1
    return n


def color_bbox(img, rgb, tol=8):
    r, g, b = rgb
    xs, ys = [], []
    w, h = img.size
    pixels = img.load()
    for y in range(h):
        for x in range(w):
            pr, pg, pb, pa = pixels[x, y]
            if pa > 40 and abs(pr - r) <= tol and abs(pg - g) <= tol and abs(pb - b) <= tol:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def top_alpha(img, ratio: float = 0.45) -> int:
    w, h = img.size
    box = img.crop((0, 0, w, int(h * ratio)))
    return sum(1 for a in box.getchannel("A").tobytes() if a > 8)


def fake_tts(seconds: float):
    async def _fake(text, voice, rate, pitch, out_mp3, attempts=3):
        pcm = b"\x00" * (int(round(seconds * vt.AUDIO_RATE)) * 2)
        ve.write_wav(out_mp3, pcm)
        return True

    return _fake


def build_scenes(count: int, sentences: int) -> list[dict]:
    out = []
    for i in range(count):
        sents = [f"{i + 1}번 장면의 {k + 1}번째 대사입니다." for k in range(sentences)]
        out.append({
            "keyword": "coffee",
            "keywords": ["coffee"],
            "heading": f"{i + 1}번 장면 제목",
            "narration": " ".join(sents),
            "subtitle": f"{i + 1}번 장면 자막",
        })
    return out


def make_images(tmp: str, colors, size=(900, 1500)) -> list[str]:
    paths = []
    for i, color in enumerate(colors):
        path = os.path.join(tmp, f"img_{i}.png")
        Image.new("RGB", size, color).save(path)
        paths.append(path)
    return paths


def frame_rgb(video: str, seconds: float, crop=(600, 400, 240, 760)):
    w, h, x, y = crop
    p = subprocess.run(
        [ve.ffmpeg_exe(), "-v", "error", "-ss", f"{seconds:.3f}", "-i", video,
         "-vf", f"crop={w}:{h}:{x}:{y},scale=1:1", "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
    )
    raw = p.stdout
    assert len(raw) >= 3, "프레임을 읽지 못했습니다"
    return raw[0], raw[1], raw[2]


# ── ① 상단 오버레이 제거 ────────────────────────────────────────────────

def test_top_overlay_is_off_by_default():
    with tempfile.TemporaryDirectory() as tmp:
        for mode, w, h in (("shorts", 1080, 1920), ("longform", 1280, 720)):
            out = os.path.join(tmp, f"ov_{mode}.png")
            ve.render_overlay_png(mode, "내 유튜브 채널", "제목입니다", "장면 제목", "자막입니다",
                                  0, 5, out, transparent=True, width=w, height=h)
            img = alpha_pixels(out)
            assert top_alpha(img) == 0, f"{mode}: 위쪽 영역에 뭔가 그려졌습니다"
            assert count_color(img, BADGE_GREEN) == 0, f"{mode}: 채널 배지가 그려졌습니다"
            assert count_color(img, ACCENT_GREEN) == 0, f"{mode}: STEP/헤딩 색이 그려졌습니다"


def test_show_top_banner_is_opt_in():
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "banner.png")
        ve.render_overlay_png("shorts", "내 유튜브 채널", "제목입니다", "", "", 0, 5, out,
                              transparent=True, width=1080, height=1920,
                              show_top=True, show_subtitle=False)
        img = alpha_pixels(out)
        assert top_alpha(img) > 0, "배너를 켰는데 위쪽에 아무것도 없습니다"
        assert count_color(img, BADGE_GREEN) > 100, "초록 배지가 보이지 않습니다"


def test_heading_has_no_step_prefix():
    """헤딩을 켜도 'STEP 1 · ' 접두어는 붙지 않는다(글자 폭으로 확인)."""
    with tempfile.TemporaryDirectory() as tmp:
        heading = "뇌의 문지방 효과"
        out = os.path.join(tmp, "head.png")
        ve.render_overlay_png("shorts", "채널", "제목", heading, "", 0, 3, out,
                              transparent=True, width=1080, height=1920,
                              show_heading=True, show_subtitle=False)
        box = color_bbox(alpha_pixels(out), ACCENT_GREEN, tol=10)
        assert box, "헤딩이 그려지지 않았습니다"
        drawn = box[2] - box[0] + 1

        from PIL import ImageDraw
        lay = ve.subtitle_layout("shorts", 1080, 1920)
        font = ve.get_font(bold=True, size=int(round(44 * 1.0)))
        measure = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        head_w = measure.textlength(heading, font=font)
        prefixed_w = measure.textlength(f"STEP 1 · {heading}", font=font)
        assert abs(drawn - head_w) < head_w * 0.25, f"글자 폭 {drawn} vs 헤딩 {head_w}"
        assert drawn < prefixed_w * 0.8, "STEP 라벨이 붙은 것처럼 넓습니다"
        assert lay["bottom"] > 0


# ── ② 대사 문장 단위 자막 ───────────────────────────────────────────────

def test_subtitle_blocks_follow_sentence_timings():
    scene_audio = [{
        "frames": 180,
        "cues": [
            {"text": "첫 번째 대사입니다.", "start": 0.1, "end": 2.1},
            {"text": "두 번째 대사입니다.", "start": 2.3, "end": 4.3},
            {"text": "세 번째 대사입니다.", "start": 4.5, "end": 5.9},
        ],
    }]
    blocks = ve.build_subtitle_blocks("shorts", scene_audio, 30, 1080, 1920)
    assert len(blocks) == 1
    scene = blocks[0]
    assert [b["text"] for b in scene] == ["첫 번째 대사입니다.", "두 번째 대사입니다.", "세 번째 대사입니다."]
    assert scene[0]["start"] == 0 and scene[-1]["end"] == 180
    # 두 번째 대사는 2.3초(=69프레임)에 시작한다 → 자막도 그 프레임에서 바뀐다
    assert abs(scene[1]["start"] - 69) <= 1
    assert abs(scene[2]["start"] - 135) <= 1
    for a, b in zip(scene, scene[1:]):
        assert b["start"] == a["end"], "자막 사이에 비는 구간이 없어야 합니다"


def test_long_sentence_splits_into_phrase_blocks_that_keep_all_words():
    long_text = ("요즘 뉴스를 보면 금리 인하라는 말이 하루도 빠지지 않습니다. "
                 "그런데 금리가 내려간다는 게 내 통장과 월급, 그리고 주식 계좌에 어떤 순서로 "
                 "영향을 주는지는 잘 설명해 주지 않아요. 그래서 오늘은 그 순서를 하나씩 짚어 봅니다.")
    chunks = ve.subtitle_chunks("shorts", long_text, 1080, 1920)
    assert len(chunks) >= 2, chunks
    joined = " ".join(chunks).replace("  ", " ")
    assert joined.replace(" ", "") == long_text.replace(" ", ""), "글자가 빠지거나 늘었습니다"

    scene_audio = [{"frames": 300, "cues": [{"text": long_text, "start": 0.1, "end": 9.9}]}]
    blocks = ve.build_subtitle_blocks("shorts", scene_audio, 30, 1080, 1920)
    assert len(blocks[0]) == len(chunks)
    assert blocks[0][0]["start"] == 0 and blocks[0][-1]["end"] == 300


def test_subtitle_png_stays_inside_safe_area_and_wraps():
    with tempfile.TemporaryDirectory() as tmp:
        # shorts: 유튜브 쇼츠 하단 UI(제목·채널·`동영상 공유`)는 화면 아래 약 30%를 덮고,
        #         우측 좋아요·댓글·공유 아이콘은 오른쪽 약 240px를 차지한다.
        #         좌측은 폰에서 9:16이 화면을 꽉 채우며 잘리는 영역(약 27px)도 피한다.
        cases = (("shorts", 1080, 1920, 560, 60, 220),
                 ("longform", 1280, 720, 20, 20, 20))
        for mode, w, h, safe_bottom, safe_left, safe_right in cases:
            out = os.path.join(tmp, f"sub_{mode}.png")
            text = "배가 불러도 디저트가 들어가는 건 위장이 아니라 뇌의 착각입니다. 정말 그럴까요?"
            ve.render_subtitle_png(mode, text, out, w, h)
            img = alpha_pixels(out)
            assert img.size == (w, h)
            bbox = img.getbbox()
            assert bbox is not None, "자막이 그려지지 않았습니다"
            x0, y0, x1, y1 = bbox
            assert x0 >= safe_left, f"{mode}: 좌측 여백을 넘었습니다 {bbox}"
            assert x1 <= w - safe_right, f"{mode}: 우측 아이콘 영역을 침범했습니다 {bbox}"
            assert y1 <= h - safe_bottom, f"{mode}: 하단 UI 영역을 침범했습니다 {bbox}"
            assert y0 < h - safe_bottom
            assert count_color(img, SUBTITLE_YELLOW, tol=12) > 200, "자막 글자가 없습니다"


def test_shorts_subtitle_sits_above_youtube_ui_and_left_of_icons():
    """쇼츠 자막은 하단 UI(아래 약 30%) 위·우측 아이콘 왼쪽에 놓인다 — 2026-12-16 수정.

    화면 캡처에서 실제로 겹쳤던 자리: 제목 2줄·`@채널`·`공개`·`동영상 공유` 버튼이
    프레임 아래 1370px부터 올라오고, 우측 아이콘 열은 x 865~950을 쓴다.
    """
    lay = ve.subtitle_layout("shorts", 1080, 1920)
    assert lay["bottom"] >= 580, f"하단 여백이 부족합니다: {lay['bottom']}"
    assert lay["margin_r"] >= 200, f"우측 여백이 부족합니다: {lay['margin_r']}"
    assert lay["margin_l"] >= 90, f"좌측 여백이 부족합니다: {lay['margin_l']}"
    block_bottom = 1920 - lay["bottom"] - lay["pad_y"]
    assert block_bottom <= 1310, f"자막 바닥이 하단 UI 위로 충분히 올라오지 않았습니다: {block_bottom}"
    assert lay["center_x"] + lay["max_width"] // 2 <= 1080 - 220, "자막이 우측 아이콘 쪽으로 갑니다"

    with tempfile.TemporaryDirectory() as tmp:
        # 가장 긴 경우(3줄)로 그려 실제 픽셀이 안전 영역 안에 있는지 본다.
        out = os.path.join(tmp, "three_lines.png")
        text = "낮에는 멀쩡하다가도 밤에 자려고 누우면, 왜 하필 몇 년 전 일들이 떠오를까요?"
        ve.render_subtitle_png("shorts", text, out, 1080, 1920)
        img = alpha_pixels(out)
        x0, y0, x1, y1 = img.getbbox()
        assert y1 <= 1350, f"유튜브 하단 UI와 겹칩니다: {img.getbbox()}"
        assert x1 <= 1080 - 220, f"우측 아이콘과 겹칩니다: {img.getbbox()}"
        assert x0 >= 60, f"좌측이 잘리는 영역으로 갑니다: {img.getbbox()}"

    # 롱폼(16:9)은 플레이어 UI가 겹치지 않으므로 기존 하단 위치를 그대로 둔다.
    long = ve.subtitle_layout("longform", 1920, 1080)
    assert long["bottom"] == 44, long["bottom"]
    assert long["margin_l"] == long["margin_r"] == 110, (long["margin_l"], long["margin_r"])


def test_cue_windows_split_one_block_across_two_clips():
    blocks = [{"text": "긴 대사", "start": 0, "end": 60}]
    first = ve.cue_windows(blocks, 0, 30, 30)
    second = ve.cue_windows(blocks, 30, 30, 30)
    assert len(first) == 1 and len(second) == 1
    assert first[0][1:] == (0.0, 1.0), first
    assert second[0][1:] == (0.0, 1.0), second


def test_plan_image_cuts_sums_to_scene_and_prefers_sentence_boundaries():
    frames = 120
    cuts = ve.plan_image_cuts(frames, 3, [0, 40, 80, 100], 30)
    assert len(cuts) == 3 and sum(cuts) == frames, cuts
    assert cuts[:2] == [40, 40], f"문장 경계에 맞춰야 합니다: {cuts}"
    assert ve.plan_image_cuts(30, 1, [], 30) == [30]
    assert sum(ve.plan_image_cuts(7, 9, [], 30)) == 7, "컷이 프레임보다 많아도 합은 유지"


# ── ③ 올린 이미지 전부 사용 ─────────────────────────────────────────────

def test_fallback_groups_use_every_image():
    groups = im.fallback_groups(4, 12)
    assert [len(g) for g in groups] == [3, 3, 3, 3]
    flat = [i for g in groups for i in g]
    assert sorted(flat) == list(range(12)), "모든 이미지를 한 번씩 써야 합니다"
    assert flat == list(range(12)), "올린 순서를 지켜야 합니다"

    uneven = im.fallback_groups(3, 7)
    assert [len(g) for g in uneven] == [3, 2, 2]
    assert sorted(i for g in uneven for i in g) == list(range(7))

    fewer = im.fallback_groups(3, 2)
    assert len(fewer) == 3 and all(len(g) == 1 for g in fewer)


def test_parse_groups_nested_and_flat():
    groups, repaired = im.parse_groups("[[0,1],[2,3,4],[5,6]]", 3, 7)
    assert groups == [[0, 1], [2, 3, 4], [5, 6]] and repaired is False
    got = [i for g in groups for i in g]
    assert sorted(got) == list(range(7))

    # 평범한 배열로 답해도 이미지를 버리지 않게 채운다
    groups2, repaired2 = im.parse_groups("[2, 0, 1]", 3, 6)
    assert groups2 is not None and repaired2 is True
    flat = sorted(i for g in groups2 for i in g)
    assert flat == list(range(6)), flat


def test_group_prompt_asks_to_use_every_image():
    prompt = im.build_group_prompt(["장면 A", "장면 B"], 7)
    assert "버리지 않고" in prompt and "[[0, 1], [2, 3, 4], [5, 6]]" in prompt
    assert "[이미지 7장]" in prompt and "장면 수(2)" in prompt


def test_match_returns_groups_for_all_images_without_key():
    with tempfile.TemporaryDirectory() as tmp:
        images = make_images(tmp, [(10 * i, 90, 150) for i in range(12)])
        got = im.match_images_to_scenes(["장면1", "장면2", "장면3", "장면4"], images, api_key="")
    assert got["source"] == "fallback"
    assert [len(g) for g in got["groups"]] == [3, 3, 3, 3]
    flat = [p for g in got["groups"] for p in g]
    assert flat == images, "올린 순서대로 모든 이미지가 배치돼야 합니다"
    assert got["assignments"] == [images[0], images[3], images[6], images[9]]


def test_ai_group_answer_is_used():
    class FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "[[6,0,3],[1,7,2],[9,4,10],[5,8,11]]"}]}}]}

    def fake_post(url, headers=None, json=None, timeout=None):
        assert "[[0, 1], [2, 3, 4], [5, 6]]" in str(json), "그룹 프롬프트가 나가야 합니다"
        return FakeResp()

    with tempfile.TemporaryDirectory() as tmp:
        images = make_images(tmp, [(10 * i, 90, 150) for i in range(12)])
        got = im.match_images_to_scenes(["a", "b", "c", "d"], images, api_key="k", post=fake_post)

    assert got["source"] == "ai", got.get("message")
    assert got["groups"][0] == [images[6], images[0], images[3]]
    flat = sorted(p for g in got["groups"] for p in g)
    assert flat == sorted(images)


# ── 통합: 4장면 · 12장 → 12컷, 위쪽 안 가림, 자막 안전 영역 ──────────────

def test_video_uses_all_images_and_keeps_top_clear():
    colors = [(215, 25, 25), (25, 215, 25), (25, 25, 215), (215, 215, 25),
              (25, 215, 215), (215, 25, 215), (150, 80, 40), (80, 150, 40),
              (40, 80, 150), (150, 150, 80), (80, 150, 150), (150, 80, 150)]
    with tempfile.TemporaryDirectory() as tmp:
        images = make_images(tmp, colors, size=(720, 1280))
        cfg = {"mode": "shorts", "channel_name": "테스트 채널", "title": "이미지 12장",
               "scenes": build_scenes(4, 2)}
        original = ve.tts_sentence
        ve.tts_sentence = fake_tts(1.0)
        out = os.path.join(tmp, "out.mp4")
        meta = {}
        try:
            ve.build_video_sync(cfg, "", progress=None,
                                overrides={"format": "shorts", "tone": "차분한 중저음 (기본)"},
                                meta=meta, output_path=out, image_paths=images, auto_match_images=False)
        finally:
            ve.tts_sentence = original

        assert meta["image_count"] == 12 and meta["images_used"] == 12, meta
        assert meta["cuts"] == 12, meta
        assert meta["transitions"] == 11, meta
        assert meta["top_banner"] is False and meta["subtitle_mode"] == "dialogue"
        assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15, meta
        assert meta["scene_cuts"] == [3, 3, 3, 3], meta

        total = meta["duration"]
        for k, color in enumerate(colors):
            t = total * (k + 0.5) / len(colors)
            r, g, b = frame_rgb(out, t)
            close = abs(r - color[0]) < 70 and abs(g - color[1]) < 70 and abs(b - color[2]) < 70
            assert close, f"{k + 1}번째 이미지({color})가 {t:.2f}초에 안 나옵니다 → {(r, g, b)}"

        # 위쪽이 배지/제목 띠에 가려지지 않아야 한다(원본 이미지 색이 그대로 보임)
        r, g, b = frame_rgb(out, 0.3, crop=(600, 200, 240, 120))
        assert abs(r - colors[0][0]) < 45 and abs(g - colors[0][1]) < 45, \
            f"위쪽이 덮여 있습니다 → {(r, g, b)}"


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
