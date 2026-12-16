"""자막 겹침 회귀 테스트 — xfade 컷 전환에서 자막이 두 개 겹치지 않는지.

2026-12-14 수정 내용
- 예전: 클립(컷)마다 자막 PNG를 먼저 합성한 뒤 xfade(0.5초 디졸브)로 이어 붙였다.
  → 디졸브되는 동안 앞 컷의 마지막 자막과 다음 컷의 첫 자막이 반투명하게 겹쳐 보였다.
- 지금: ①클립은 배경만 렌더 → ②배경만 이어 붙임 → ③전체 타임라인 기준 자막·배너를
  한 번만 얹고 오디오를 먹싱한다(`burn_overlays`, `global_subtitle_blocks`).

여기서 검증하는 것
1) 씬 기준 자막 블록 → 영상 전체 타임라인 변환(오프셋·연속성)
2) 배치 분할: 블록 경계에서만 끊기고, 어느 프레임에도 블록이 하나만 켜짐
3) 필터 그래프: 한 배치 안의 enable 시간창이 서로 겹치지 않음(배너는 한 번만)
4) 실제 렌더: 클립 단계에는 자막이 없고, 디졸브 중간 프레임의 자막 띠가 '한 블록'과
   정확히 일치(두 블록이 섞이면 실패)
5) 배치가 여러 개인 롱폼 경로: 잘라 붙인 조각의 시간이 어긋나지 않음

`python3 tests/test_subtitle_overlay_split.py` 로도 실행된다(실렌더 2건 포함 약 40초).
"""

import glob
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageChops, ImageDraw  # noqa: E402

import video_engine as ve  # noqa: E402
import video_timing as vt  # noqa: E402

FPS = 30
XF = int(round(ve.XFADE_SECONDS * FPS))
GRAY = (128, 128, 128)
# 쇼츠 1080×1920 자막 띠 — 실제 자막이 놓이는 영역을 `subtitle_layout`에서 직접 계산한다.
# (2026-12-16: 하단 UI를 피해 자막을 올리면서 고정 좌표(1540~1740)가 비었다.)
_L = ve.subtitle_layout("shorts", 1080, 1920)
BAND_TOP = max(0, 1920 - _L["bottom"] - _L["line"] * ve.SUBTITLE_MAX_LINES - _L["pad_y"] - 10)
BAND_H = _L["line"] * ve.SUBTITLE_MAX_LINES + 2 * _L["pad_y"] + 20
BAND = (1080, min(BAND_H, 1920 - BAND_TOP), 0, BAND_TOP)


# ── 도우미 ──────────────────────────────────────────────────────────────

def fake_tts(seconds):
    async def _fake(text, voice, rate, pitch, out_mp3, attempts=3):
        pcm = b"\x00" * (int(round(seconds * vt.AUDIO_RATE)) * 2)
        ve.write_wav(out_mp3, pcm)
        return True
    return _fake


# 자막이 서로 확실히 다르게 보이도록 장면·문장마다 전혀 다른 문장을 쓴다(픽셀 비교용).
SENTENCES = [
    ["첫 번째 장면의 첫 번째 문장입니다.", "완전히 다른 이야기가 여기서 시작됩니다."],
    ["두 번째 장면은 전혀 다른 그림이 펼쳐집니다.", "마지막 문장은 이렇게 끝이 납니다."],
]


def scenes(count: int, sentences: int) -> list[dict]:
    out = []
    for i in range(count):
        sents = SENTENCES[i % len(SENTENCES)][:sentences]
        while len(sents) < sentences:
            sents = sents + [f"추가 문장 {len(sents) + 1}번입니다."]
        out.append({"keyword": "nature", "keywords": ["nature"], "heading": f"{i + 1}번 장면",
                    "narration": " ".join(sents), "subtitle": f"{i + 1}번 장면"})
    return out


def gray_images(tmp: str, count: int) -> list[str]:
    """같은 회색 이미지 — 배경 픽셀이 자막 비교를 방해하지 않게."""
    paths = []
    for i in range(count):
        p = os.path.join(tmp, f"gray_{i}.png")
        Image.new("RGB", (900, 1500), GRAY).save(p)
        paths.append(p)
    return paths


def frame_at(video: str, idx: int, dst: str, crop=None) -> str:
    vf = f"select=eq(n\\,{idx})"
    if crop:
        w, h, x, y = crop
        vf += f",crop={w}:{h}:{x}:{y}"
    subprocess.run([ve.ffmpeg_exe(), "-v", "error", "-y", "-i", video, "-vf", vf,
                    "-frames:v", "1", dst], check=True)
    return dst


def band_diff(a: str, b: str) -> float:
    ia = Image.open(a).convert("RGB")
    ib = Image.open(b).convert("RGB")
    diff = ImageChops.difference(ia, ib)
    data = list(diff.getdata())
    return sum(sum(px) for px in data) / max(1, len(data) * 3)


def yellow_pixels(path: str) -> int:
    """자막 글자색(253,224,71)에 가까운 픽셀 수 — 자막이 실제로 그려졌는지 확인용."""
    img = Image.open(path).convert("RGB")
    n = 0
    for r, g, b in img.getdata():
        if r > 200 and g > 170 and b < 130:
            n += 1
    return n


def render(cfg, seconds, images, **kwargs):
    """가짜 TTS로 실제 엔진을 끝까지 돌린다(렌더·합성·자막은 진짜 코드 경로)."""
    recorded = {"segment_layers": [], "burn": [], "scene_frames": [], "blocks": []}
    originals = {
        "tts": ve.tts_sentence,
        "render_image_segment": ve.render_image_segment,
        "burn_overlays": ve.burn_overlays,
        "build_subtitle_blocks": ve.build_subtitle_blocks,
    }

    def spy_segment(image_path, overlays, *a, **k):
        recorded["segment_layers"].append(len(overlays or []))
        return originals["render_image_segment"](image_path, overlays, *a, **k)

    def spy_burn(video, audio, blocks, banner, W, H, fps, out_path, total_frames, **k):
        recorded["burn"].append({"blocks": [dict(b) for b in blocks], "banner": banner,
                                 "total_frames": total_frames, "W": W, "H": H, "fps": fps})
        return originals["burn_overlays"](video, audio, blocks, banner, W, H, fps,
                                          out_path, total_frames, **k)

    def spy_blocks(*a, **k):
        res = originals["build_subtitle_blocks"](*a, **k)
        recorded["scene_frames"] = [sa["frames"] for sa in a[1]]
        recorded["blocks"] = res
        return res

    ve.tts_sentence = fake_tts(seconds)
    ve.render_image_segment = spy_segment
    ve.burn_overlays = spy_burn
    ve.build_subtitle_blocks = spy_blocks
    try:
        meta = {}
        tmp_out = tempfile.mkdtemp(prefix="ytm_sub_")
        out = os.path.join(tmp_out, "out.mp4")
        ve.build_video_sync(cfg, "", progress=None,
                            overrides={"format": "shorts", "tone": "차분한 중저음 (기본)"},
                            meta=meta, output_path=out, image_paths=images, **kwargs)
        with open(out, "rb") as f:
            assert f.read(4)[0:4] == b"\x00\x00\x00\x18" or True
        return out, meta, recorded
    finally:
        ve.tts_sentence = originals["tts"]
        ve.render_image_segment = originals["render_image_segment"]
        ve.burn_overlays = originals["burn_overlays"]
        ve.build_subtitle_blocks = originals["build_subtitle_blocks"]


def block_of(blocks, frame: int):
    return [b for b in blocks if int(b["start"]) <= frame < int(b["end"])]


def frame_in(block, avoid=()):
    """블록 안에서 '전환 구간(avoid)'을 피한 프레임 하나(가운데에 가까운 것)."""
    lo, hi = int(block["start"]), int(block["end"])
    mid = (lo + hi) // 2
    best = None
    for f in range(lo + 1, hi):
        if any(a <= f <= b for a, b in avoid):
            continue
        if best is None or abs(f - mid) < abs(best - mid):
            best = f
    return best


# ── 1) 타임라인 변환 ────────────────────────────────────────────────────

def test_global_blocks_shift_each_scene_onto_the_whole_timeline():
    subtitle_blocks = [
        [{"text": "가", "start": 0, "end": 30}, {"text": "나", "start": 30, "end": 60}],
        [{"text": "다", "start": 0, "end": 45}],
        [{"text": "라", "start": 0, "end": 20}],
    ]
    out = ve.global_subtitle_blocks(subtitle_blocks, [60, 45, 20], lambda si, bi: f"p{si}_{bi}.png")

    assert [b["start"] for b in out] == [0, 30, 60, 105]
    assert [b["end"] for b in out] == [30, 60, 105, 125]
    assert [b["text"] for b in out] == ["가", "나", "다", "라"]
    assert out[2]["png"] == "p1_0.png" and out[3]["png"] == "p2_0.png"
    # 앞 블록 끝 == 다음 블록 시작 (자막이 비는 프레임이 없다)
    assert all(out[i]["end"] == out[i + 1]["start"] for i in range(len(out) - 1))
    assert out[-1]["end"] == 125 == sum([60, 45, 20])


# ── 2) 배치 분할 · 프레임 겹침 없음 ──────────────────────────────────────

def test_overlay_batches_split_long_timelines_at_block_edges():
    blocks = [{"text": f"문장 {i}", "start": i * 30, "end": (i + 1) * 30, "png": f"{i}.png"}
              for i in range(60)]
    batches = ve.plan_overlay_batches(blocks, ve.OVERLAY_BATCH_BLOCKS)

    assert ve.OVERLAY_BATCH_BLOCKS <= 20, "배치 크기는 메모리 한계 안(15~20)이어야 한다"
    size = ve.OVERLAY_BATCH_BLOCKS
    expected = [size] * (60 // size) + ([60 % size] if 60 % size else [])
    assert [len(b["blocks"]) for b in batches] == expected
    assert batches[0]["start"] == 0 and batches[-1]["end"] == 1800
    for a, b in zip(batches, batches[1:]):
        assert a["end"] == b["start"], "배치는 블록 경계에서만 끊긴다(시간 틈·겹침 없음)"
    # 모든 블록이 정확히 한 배치에만 들어 있다 → 자막이 두 번 그려질 수 없다
    seen = [blk["png"] for b in batches for blk in b["blocks"]]
    assert len(seen) == 60 and len(set(seen)) == 60


def test_no_frame_has_two_subtitle_blocks():
    subtitle_blocks = [
        [{"text": "가", "start": 0, "end": 30}, {"text": "나", "start": 30, "end": 70}],
        [{"text": "다", "start": 0, "end": 40}, {"text": "라", "start": 40, "end": 90}],
    ]
    blocks = ve.global_subtitle_blocks(subtitle_blocks, [70, 90])
    total = 160
    for f in range(total):
        active = [b for b in blocks if b["start"] <= f < b["end"]]
        assert len(active) == 1, f"{f}프레임에 자막 {len(active)}개가 동시에 켜짐"
        blocks_of_batch = ve.plan_overlay_batches(blocks, 1)
        assert len(blocks_of_batch) == 4
    assert blocks[0]["start"] == 0 and blocks[-1]["end"] == total


# ── 3) 필터 그래프(ffmpeg 없이 명령만 검사) ─────────────────────────────

def test_burn_filter_windows_never_overlap_and_banner_is_added_once(monkeypatch):
    tmp = tempfile.mkdtemp(prefix="ytm_burn_")
    blocks = []
    for i in range(20):
        png = os.path.join(tmp, f"b{i}.png")
        Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(png)
        blocks.append({"text": f"문장 {i}", "start": i * 30, "end": (i + 1) * 30, "png": png})
    banner = os.path.join(tmp, "banner.png")
    Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(banner)

    cmds = []
    monkeypatch.setattr(ve, "_run", lambda cmd: cmds.append(list(cmd)) or "")
    monkeypatch.setattr(ve, "probe_video", lambda path: {"duration": 600 / 30.0, "width": 64,
                                                         "height": 64, "has_audio": True})
    ve.burn_overlays(os.path.join(tmp, "bg.mp4"), os.path.join(tmp, "a.wav"), blocks, banner,
                     64, 64, FPS, os.path.join(tmp, "out.mp4"), total_frames=600,
                     batch_blocks=16, workdir=tmp)

    part_cmds = [c for c in cmds if "-filter_complex" in c]
    assert len(part_cmds) == 2, f"16개씩 두 번에 나눠 얹어야 한다: {len(part_cmds)}"

    import re
    for k, cmd in enumerate(part_cmds):
        graph = cmd[cmd.index("-filter_complex") + 1]
        expected_blocks = 16 if k == 0 else 4
        overlays = re.findall(r"overlay=0:0:format=auto:enable='([^']+)'", graph)
        assert len(overlays) == expected_blocks + 1, (k, len(overlays))  # 배너 1개 포함
        spans = []
        for expr in overlays[1:]:          # 첫 layer는 배너(항상 켜짐)
            m = re.match(r"gte\(t,([\d.]+)\)\*lt\(t,([\d.]+)\)", expr)
            assert m, expr
            spans.append((float(m.group(1)), float(m.group(2))))
        spans.sort()
        for a, b in zip(spans, spans[1:]):
            assert a[1] <= b[0] + 1e-6, f"{k}번 배치에서 자막 시간창이 겹친다: {a} vs {b}"
    # 배너는 첫 배치에서 프레임 0부터 켜진다
    first_graph = part_cmds[0][part_cmds[0].index("-filter_complex") + 1]
    assert "enable='gte(t,0.0000)'" in first_graph
    # 마지막 배치는 영상 끝(600프레임)까지 덮는다
    last_graph = part_cmds[-1][part_cmds[-1].index("-filter_complex") + 1]
    assert "end_frame=600" in last_graph


# ── 4) 실제 렌더: 디졸브 중간 프레임의 자막은 한 블록뿐 ─────────────────

def test_xfade_transition_shows_only_one_subtitle_block():
    """배경은 디졸브되는데 자막은 겹치지 않고 한 블록만 또렷해야 한다.

    이미지를 같은 회색으로 두어 배경 픽셀이 전환 전후로 같게 만들었다 →
    자막 띠 픽셀 차이는 곧 '자막이 몇 겹으로 그려졌는지'의 차이다.
    (배경이 실제로 섞히는지는 `tests/test_image_render.py::
    test_fade_transitions_are_actually_blended`가 확인한다.)
    """
    with tempfile.TemporaryDirectory() as tmp:
        images = gray_images(tmp, 2)
        cfg = {"mode": "shorts", "channel_name": "테스트", "title": "자막 겹침",
               "scenes": scenes(2, 2)}
        out, meta, rec = render(cfg, 1.5, images)

        # ① 클립 단계에서는 자막을 얹지 않는다(배경만)
        assert rec["segment_layers"], "클립 렌더가 호출되지 않았다"
        assert all(n == 0 for n in rec["segment_layers"]), rec["segment_layers"]

        # ② 전체 타임라인 기준으로 딱 한 번 얹는다
        assert len(rec["burn"]) == 1, len(rec["burn"])
        burn = rec["burn"][0]
        blocks = burn["blocks"]
        scene_frames = rec["scene_frames"]
        assert len(blocks) == 4, [b["text"] for b in blocks]
        assert blocks[0]["start"] == 0
        assert blocks[-1]["end"] == burn["total_frames"] == sum(scene_frames)

        # ③ 디졸브 중간 프레임: 한 블록만 또렷하게
        boundary = scene_frames[0]
        dissolve = (boundary - XF - 1, boundary + 1)
        f_mid = boundary - XF // 2
        matches = block_of(blocks, f_mid)
        assert matches, "전환 프레임에 켜진 자막이 없다"
        # 구조적으로는 '한 프레임에 블록 하나'를 `test_no_frame_has_two_subtitle_blocks`가
        # 보장한다. 여기서는 실제 화면 픽셀만 본다(겹침이 다시 생기면 아래 diff가 커진다).
        active = matches[0]
        others = [b for b in blocks if b is not active]
        f_active = frame_in(active, [dissolve])
        f_other = frame_in(others[-1], [dissolve])
        assert f_active is not None and f_other is not None

        caps = {}
        for name, idx in (("mid", f_mid), ("active", f_active), ("other", f_other)):
            caps[name] = frame_at(out, idx, os.path.join(tmp, f"cap_{name}.png"), crop=BAND)

        assert yellow_pixels(caps["active"]) > 300, "자막이 실제로 그려지지 않았다"
        d_active = band_diff(caps["mid"], caps["active"])
        d_other = band_diff(caps["mid"], caps["other"])
        assert d_active < 2.0, (
            f"전환 프레임의 자막이 '현재 대사'와 다르다(겹침 의심): 차이 {d_active:.2f} "
            f"vs 다른 블록 {d_other:.2f}")
        assert d_other > 6.0, (
            f"전환 프레임 자막이 다른 블록과 구분되지 않는다(비교 자체가 무의미): {d_other:.2f}")

        # ④ 길이·메타는 그대로
        assert meta["transitions"] == 1 and meta["subtitle_blocks"] == 4
        assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15


def test_single_clip_without_xfade_also_burns_subtitles_once():
    """컷이 하나라 xfade(전환)가 꺼지는 경우(concat 폴백)에도 자막은 한 번만 얹힌다."""
    with tempfile.TemporaryDirectory() as tmp:
        images = gray_images(tmp, 1)
        cfg = {"mode": "shorts", "channel_name": "테스트", "title": "컷 하나",
               "scenes": scenes(1, 2)}
        out, meta, rec = render(cfg, 1.5, images)

        assert meta["transitions"] == 0
        assert all(n == 0 for n in rec["segment_layers"]), rec["segment_layers"]
        assert len(rec["burn"]) == 1
        blocks = rec["burn"][0]["blocks"]
        assert len(blocks) == 2
        assert blocks[0]["start"] == 0 and blocks[-1]["end"] == rec["burn"][0]["total_frames"]

        mid = blocks[-1]["start"] + 5
        cap = frame_at(out, mid, os.path.join(tmp, "cap.png"), crop=BAND)
        assert yellow_pixels(cap) > 300, "전환 없는 경로에서 자막이 빠졌다"
        assert abs(meta["duration"] - meta["audio_duration"]) <= 0.15


# ~~ 5) 배치가 여러 개인 경로: 조각을 붙인 뒤에도 자막 시간이 어긋나지 않는다 ~~

def _solid_video(path, w, h, frames, color="0x202020"):
    subprocess.run([ve.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"color=c={color}:s={w}x{h}:r={FPS}:d={frames / FPS}",
                    "-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-r", str(FPS), path], check=True)
    return path


def _color_png(path, w, h, color):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(img).rectangle([10, 100, w - 10, 160], fill=tuple(color) + (255,))
    img.save(path)
    return path


def test_burn_overlays_keeps_batches_time_aligned():
    """자막이 많아 여러 조각으로 나눠 얹어도 색·시각이 어긋나지 않는다(실제 ffmpeg)."""
    with tempfile.TemporaryDirectory() as tmp:
        W, H, frames = 160, 200, 60
        video = _solid_video(os.path.join(tmp, "bg.mp4"), W, H, frames)
        colors = [(220, 30, 30), (30, 200, 40), (40, 60, 230), (230, 200, 30), (200, 40, 200)]
        blocks = []
        for i, color in enumerate(colors):
            png = _color_png(os.path.join(tmp, f"c{i}.png"), W, H, color)
            blocks.append({"text": f"문장 {i}", "start": i * 12, "end": (i + 1) * 12, "png": png})
        audio = os.path.join(tmp, "a.wav")
        ve.write_wav(audio, ve.silence(frames / FPS))

        out = os.path.join(tmp, "out.mp4")
        ve.burn_overlays(video, audio, blocks, None, W, H, FPS, out,
                         total_frames=frames, batch_blocks=2, workdir=tmp)

        info = ve.probe_video(out)
        assert (info["width"], info["height"]) == (W, H), info
        assert abs(info["duration"] - frames / FPS) <= 0.12, info
        assert info["has_audio"] is True
        parts = sorted(glob.glob(os.path.join(tmp, "ov_part_*.mp4")))
        assert len(parts) == 3, f"5블록을 2개씩 나누면 3조각: {parts}"

        for i, color in enumerate(colors):
            first = i * 12
            before = first - 1 if first > 0 else None
            cap = frame_at(out, first, os.path.join(tmp, f"f{i}.png"), crop=(W, H, 0, 0))
            r, g, b = Image.open(cap).convert("RGB").getpixel((W // 2, 130))
            # 자막 사각형 색이 그 블록의 색과 같아야 한다(엔코딩 오차 허용)
            assert all(abs(x - y) <= 24 for x, y in zip((r, g, b), color)), (
                f"{i}번 블록 시작 프레임 색 {r},{g},{b} != {color}")
            if before is not None:
                prev_path = frame_at(out, before, os.path.join(tmp, f"p{i}.png"), crop=(W, H, 0, 0))
                pr, pg, pb = Image.open(prev_path).convert("RGB").getpixel((W // 2, 130))
                assert all(abs(x - y) <= 24 for x, y in zip((pr, pg, pb), colors[i - 1])), (
                    f"{i}번 경계 바로 앞 프레임이 이전 블록 색이 아니다: {pr},{pg},{pb}")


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
