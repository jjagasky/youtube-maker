"""
영상 제작 엔진 (Streamlit 비의존) — v3
================================================================
2026-12-09 수정: 오디오/비디오 길이 불일치 + 정지 화면 버그

[v2의 문제]
 1) `-stream_loop -1` 입력에 `-shortest`만 걸어 씬 길이를 오디오에 맡겼다.
    → ffmpeg 버전/클립에 따라 `-shortest`가 먹지 않아 비디오가 오디오보다 길어짐
      (실측: 오디오 34.21s vs 비디오 59.72s / 900프레임).
 2) 프레임레이트를 고정하지 않아 클립마다 원본 fps를 그대로 물려받았다.
    (Pixabay 클립 fps 제각각 + 카드 배경은 image2 기본 25fps → 평균 15fps, tbr 25)
 3) 마지막 `-f concat -c copy`가 서로 다른 timebase/fps 스트림을 그대로 이어붙여
    타임스탬프가 깨지고, 같은 프레임이 22초간 반복되는 정지 화면이 생겼다.
 4) 씬 길이를 TTS 오디오 실측값으로 계산하는 단계 자체가 없었다.

[v3 해결]
 - TTS를 문장 단위로 생성 → PCM 실측 → 1프레임=800샘플(24kHz/30fps) 격자에
   맞춰 씬 길이를 확정. 오디오 총 길이 == 비디오 총 길이(샘플 단위 일치).
 - 배경 클립은 `plan_fill()`로 반복/완만한 배속을 계산해 항상 씬 길이를
   빈틈없이 채운다(마지막 프레임 정지 없음).
 - 한 STEP 안에서도 문장 경계 기준 2~3컷 이상으로 잘라 약 3~5초마다 컷 전환.
 - 모든 클립을 30fps CFR로 만들고, 최종 합성에서 한 번 더 30fps로 재인코딩.
 - 음성: 문장 사이 0.2초 호흡, 기본 중저음·차분한 톤.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import edge_tts
import imageio_ffmpeg
import requests
from PIL import Image, ImageDraw, ImageFont

import video_timing as vt

AUDIO_RATE = vt.AUDIO_RATE
DEFAULT_FPS = vt.VIDEO_FPS

# ── 음성 기본값 (살짝 중저음 + 차분한 속도) ────────────────────────────────
DEFAULT_VOICE = "ko-KR-HyunsuMultilingualNeural"
VOICE_OPTIONS = {
    "현수 (남성 · 차분한 멀티링구얼)": "ko-KR-HyunsuMultilingualNeural",
    "인준 (남성 · 또렷한 낭독)": "ko-KR-InJoonNeural",
    "선히 (여성 · 부드러운 낭독)": "ko-KR-SunHiNeural",
}
TONE_PRESETS = {
    "차분한 중저음 (기본)": {"voice": DEFAULT_VOICE, "rate": 4, "pitch": -6},
    "조금 더 깊은 중저음": {"voice": DEFAULT_VOICE, "rate": 2, "pitch": -9},
    "차분한 여성 톤": {"voice": "ko-KR-SunHiNeural", "rate": 4, "pitch": -4},
    "또렷한 남성 톤": {"voice": "ko-KR-InJoonNeural", "rate": 5, "pitch": -4},
    "밝고 경쾌한 톤": {"voice": DEFAULT_VOICE, "rate": 10, "pitch": 0},
    "JSON 설정 그대로": None,
}

DEFAULTS = {
    "fps": DEFAULT_FPS,
    "cut_min": 2.2,          # 컷 최소 길이(초)
    "cut_max": 4.5,          # 컷 최대 길이(초) → 약 3~5초마다 화면 전환
    "sentence_gap": 0.20,    # 문장 사이 호흡(초) 0.18~0.25 권장
    "scene_lead": 0.10,      # 씬 시작 여유(초)
    "scene_tail": 0.35,      # 씬 끝 여유(초)
    "rate_jitter": 1.0,      # 문장마다 속도 미세 변주(±%) → 기계적 낭독감 완화
    "crf": 20,
    "preset": "veryfast",
}

_GENERIC_QUERIES = [
    "nature landscape",
    "city street night",
    "abstract background",
    "slow motion light",
]


# ── 폰트 · 오버레이 ──────────────────────────────────────────────────────

def get_font(bold: bool = False, size: int = 48):
    candidates = (
        [
            "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Bold.otf",
            "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
            "C:/Windows/Fonts/malgunbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
            "C:/Windows/Fonts/malgun.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int):
    lines = []
    for paragraph in text.split("\n"):
        words = paragraph.split(" ")
        current = ""
        for w in words:
            test = (current + " " + w).strip()
            bbox = draw.textbbox((0, 0), test, font=font)
            if bbox[2] - bbox[0] <= max_width:
                current = test
            else:
                if current:
                    lines.append(current)
                current = w
        if current:
            lines.append(current)
    return lines


def render_overlay_png(mode, channel_name, title, heading, subtitle, scene_idx, total_scenes, save_path, transparent=False):
    W, H = (1080, 1920) if mode == "shorts" else (1920, 1080)
    if transparent:
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        if mode == "shorts":
            draw.rectangle([0, 0, W, 520], fill=(10, 15, 30, 165))
            draw.rectangle([0, 1180, W, H], fill=(10, 15, 30, 185))
        else:
            draw.rectangle([0, 0, W, 240], fill=(10, 15, 30, 160))
            draw.rectangle([0, 760, W, H], fill=(10, 15, 30, 185))
    else:
        img = Image.new("RGB", (W, H), (15, 23, 42))
        draw = ImageDraw.Draw(img)
        for y in range(H):
            ratio = y / H
            r = int(15 + (24 - 15) * ratio)
            g = int(23 + (42 - 23) * ratio)
            b = int(42 + (72 - 42) * ratio)
            draw.line([(0, y), (W, y)], fill=(r, g, b))

    f_badge = get_font(bold=True, size=34 if mode == "shorts" else 30)
    f_title = get_font(bold=True, size=62 if mode == "shorts" else 50)
    f_head = get_font(bold=True, size=44 if mode == "shorts" else 40)
    f_sub = get_font(bold=True, size=52 if mode == "shorts" else 44)

    if mode == "shorts":
        draw.rounded_rectangle([80, 120, 540, 190], radius=35, fill=(16, 185, 129, 255))
        draw.text((310, 155), channel_name, font=f_badge, fill=(255, 255, 255, 255), anchor="mm")

        y_cursor = 230
        for line in title.split("\n"):
            draw.text((80, y_cursor), line, font=f_title, fill=(255, 255, 255, 255))
            y_cursor += 80

        if not transparent:
            draw.rounded_rectangle([70, 620, W - 70, 1120], radius=32, fill=(30, 41, 59), outline=(51, 65, 85), width=3)

        draw.text((W // 2, 1250), f"STEP {scene_idx + 1} · {heading}", font=f_head, fill=(52, 211, 153, 255), anchor="mm")
        sub_lines = wrap_text(draw, subtitle, f_sub, W - 160)
        sy = 1360
        for sl in sub_lines:
            draw.text((W // 2, sy), sl, font=f_sub, fill=(253, 224, 71, 255), anchor="mm")
            sy += 74
    else:
        draw.rounded_rectangle([80, 50, 500, 110], radius=30, fill=(16, 185, 129, 255))
        draw.text((290, 80), channel_name, font=f_badge, fill=(255, 255, 255, 255), anchor="mm")
        draw.text((80, 140), title.replace("\n", " "), font=f_title, fill=(255, 255, 255, 255))

        draw.text((W // 2, 815), heading, font=f_head, fill=(52, 211, 153, 255), anchor="mm")
        sub_lines = wrap_text(draw, subtitle, f_sub, W - 220)
        sy = 895 if len(sub_lines) > 1 else 925
        for sl in sub_lines:
            draw.text((W // 2, sy), sl, font=f_sub, fill=(253, 224, 71, 255), anchor="mm")
            sy += 60

    img.save(save_path)
    return save_path


# ── ffmpeg 헬퍼 ─────────────────────────────────────────────────────────

def ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(cmd: list[str]) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if p.returncode != 0:
        tail = "\n".join((p.stderr or "").strip().splitlines()[-6:])
        raise RuntimeError(f"ffmpeg 실패: {tail}")
    return p.stderr or ""


def probe_duration(path: str) -> float:
    """ffprobe 없이 ffmpeg -i stderr의 Duration을 읽는다(클립 길이 파악용)."""
    try:
        p = subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-i", path],
            capture_output=True, text=True, errors="replace",
        )
    except Exception:
        return 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", p.stderr or "")
    if not m:
        return 0.0
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def decode_to_wav(src: str, dst: str, rate: int = AUDIO_RATE) -> None:
    _run([ffmpeg_exe(), "-y", "-i", src, "-vn", "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", dst])


def read_pcm(wav_path: str) -> bytes:
    with wave.open(wav_path, "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise RuntimeError("예상치 못한 WAV 형식입니다.")
        return w.readframes(w.getnframes())


def write_wav(path: str, pcm: bytes, rate: int = AUDIO_RATE) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def silence(seconds: float, rate: int = AUDIO_RATE) -> bytes:
    return b"\x00" * max(0, int(round(seconds * rate)) * 2)


# ── TTS ────────────────────────────────────────────────────────────────

async def _tts_once(text: str, voice: str, rate: str, pitch: str | None, out_mp3: str) -> None:
    kwargs = {"voice": voice, "rate": rate}
    if pitch:
        kwargs["pitch"] = pitch
    communicate = edge_tts.Communicate(text, **kwargs)
    await communicate.save(out_mp3)


async def tts_sentence(text: str, voice: str, rate: str, pitch: str | None, out_mp3: str, attempts: int = 3) -> bool:
    for i in range(attempts):
        try:
            await _tts_once(text, voice, rate, pitch, out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 400:
                return True
        except Exception:
            pass
        if i < attempts - 1:
            try:
                await asyncio.sleep(0.5 * (i + 1))
            except Exception:
                pass
            if os.path.exists(out_mp3):
                try:
                    os.remove(out_mp3)
                except OSError:
                    pass
    return False


def scene_sentences(scene: dict) -> list[str]:
    text = (scene.get("narration") or scene.get("subtitle") or "").strip()
    return vt.split_sentences(text) or [text]


# ── Pixabay ────────────────────────────────────────────────────────────

PIXABAY_API = "https://pixabay.com/api/videos/"


def search_pixabay_videos(keyword: str, api_key: str, per_page: int = 20) -> list[dict]:
    if not api_key or not keyword:
        return []
    params = {
        "key": (api_key or "").strip(),
        "q": keyword.strip(),
        "per_page": per_page,
        "safesearch": "true",
        "order": "popular",
    }
    try:
        resp = requests.get(PIXABAY_API, params=params, timeout=12)
        if resp.status_code != 200:
            return []
        hits = resp.json().get("hits", []) or []
    except Exception:
        return []

    out = []
    for hit in hits:
        videos = hit.get("videos") or {}
        url = None
        for q in ("medium", "large", "small"):
            url = (videos.get(q) or {}).get("url")
            if url:
                break
        if not url:
            continue
        out.append({
            "id": hit.get("id"),
            "url": url,
            "duration": float(hit.get("duration") or 0),
        })
    return out


def download_file(url: str, path: str, timeout: int = 30) -> bool:
    try:
        with requests.get(url, timeout=timeout, stream=True) as r:
            if r.status_code != 200:
                return False
            with open(path, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    if chunk:
                        f.write(chunk)
        return os.path.getsize(path) > 2048
    except Exception:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
        return False


def collect_scene_clips(api_key, keywords, need, need_dur, used_ids, workdir, prefix,
                        pool: list[dict] | None = None) -> list[dict]:
    """한 씬에서 쓸 '서로 다른' Pixabay 클립을 need개 모은다.

    반환: [{"path": ..., "duration": ...}] — 부족하면 있는 만큼만(호출부에서 순환 사용).
    검색 결과가 하나도 없으면 pool(이미 받아 둔 다른 씬의 클립)에서 골라 카드 배경으로
    떨어지는 일을 줄인다.
    """
    if need <= 0:
        return []
    queries = [k for k in keywords if k and str(k).strip()]
    queries += [q for q in _GENERIC_QUERIES if q not in queries]

    picked: list[dict] = []
    scene_ids: set = set()
    for q in queries:
        if len(picked) >= need:
            break
        candidates = sorted(
            search_pixabay_videos(q, api_key),
            key=lambda c: (0 if c["duration"] >= need_dur else 1, -c["duration"]),
        )
        for cand in candidates:
            if len(picked) >= need:
                break
            cid = cand.get("id")
            if cid in used_ids or cid in scene_ids:
                continue
            path = os.path.join(workdir, f"{prefix}_clip_{len(picked)}.mp4")
            if not download_file(cand["url"], path):
                continue
            dur = cand["duration"] or probe_duration(path)
            if dur <= 0.2:
                try:
                    os.remove(path)
                except OSError:
                    pass
                continue
            used_ids.add(cid)
            scene_ids.add(cid)
            picked.append({"path": path, "duration": dur})

    if not picked and pool:
        # API 결과가 없을 때: 다른 씬에서 이미 받아 둔 클립을 돌려 쓴다(카드보다 자연스럽다).
        picked = [dict(c) for c in pool[:need]]
        while len(picked) < need and pool:
            picked.append(dict(pool[len(picked) % len(pool)]))
    return picked


# ── 클립 렌더 ───────────────────────────────────────────────────────────

def render_segment(bg_path, bg_dur, overlay_path, frames, W, H, fps, out_path, crf=20, preset="veryfast") -> str:
    """정확히 `frames`개(=frames/fps초) 프레임의 무음 비디오 클립 하나를 만든다."""
    dur = frames / fps
    common_tail = [
        "-an", "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-r", str(fps), "-video_track_timescale", str(fps * 512),
        out_path,
    ]
    if bg_path:
        src_len, speed = vt.plan_fill(bg_dur, dur)
        vf = (
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},setsar=1,"
            f"trim=end={src_len:.4f},setpts=(PTS-STARTPTS)*{speed:.6f},"
            f"fps={fps},format=yuv420p[bg];"
            f"[bg][1:v]overlay=0:0:format=auto,format=yuv420p[v]"
        )
        cmd = [
            ffmpeg_exe(), "-y",
            "-stream_loop", "-1", "-i", bg_path,
            "-loop", "1", "-i", overlay_path,
            "-filter_complex", vf, "-map", "[v]",
            *common_tail,
        ]
        _run(cmd)
        return out_path

    # 배경 영상이 없을 때: 카드 배경 + 아주 느린 줌(정지 화면처럼 보이지 않게)
    zoom = f"min(1.0+{0.045 / max(frames, 1):.8f}*on,1.05)"
    vf = (
        f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={W}x{H}:fps={fps},format=yuv420p"
    )
    cmd = [
        ffmpeg_exe(), "-y",
        "-loop", "1", "-i", overlay_path,
        "-vf", vf,
        *common_tail,
    ]
    try:
        _run(cmd)
    except RuntimeError:
        # zoompan이 실패하는 환경이면 정지 카드라도 정확한 길이로 만든다.
        cmd = [
            ffmpeg_exe(), "-y",
            "-loop", "1", "-i", overlay_path,
            "-vf", f"fps={fps},format=yuv420p",
            *common_tail,
        ]
        _run(cmd)
    return out_path


# ── 옵션 해석 ───────────────────────────────────────────────────────────

def resolve_options(cfg: dict, overrides: dict | None = None) -> dict:
    opts = dict(DEFAULTS)
    overrides = overrides or {}

    # 톤 프리셋
    tone = overrides.get("tone")
    preset = TONE_PRESETS.get(tone) if tone else None
    if preset:
        opts["voice"] = preset["voice"]
        opts["rate_pct"] = int(preset["rate"])
        opts["pitch_hz"] = int(preset["pitch"])
    else:
        opts["voice"] = cfg.get("voice") or DEFAULT_VOICE
        opts["rate_pct"] = vt.parse_percent(cfg.get("rate"), 4)
        opts["pitch_hz"] = int(re.sub(r"[^-\d]", "", str(cfg.get("pitch", "-6"))) or -6)

    # 직접 조절값이 있으면 최우선
    if overrides.get("voice"):
        opts["voice"] = overrides["voice"]
    if overrides.get("rate_pct") is not None:
        opts["rate_pct"] = int(overrides["rate_pct"])
    if overrides.get("pitch_hz") is not None:
        opts["pitch_hz"] = int(overrides["pitch_hz"])

    for key in ("fps", "cut_min", "cut_max", "sentence_gap", "scene_lead", "scene_tail", "rate_jitter", "crf"):
        if key in cfg and cfg[key] is not None:
            try:
                opts[key] = type(DEFAULTS[key])(cfg[key]) if not isinstance(DEFAULTS[key], float) else float(cfg[key])
            except (TypeError, ValueError):
                pass
    if opts["fps"] % 1 != 0 or AUDIO_RATE % int(opts["fps"]) != 0:
        opts["fps"] = DEFAULT_FPS  # 24kHz와 정확히 나누어떨어지는 값만 허용
    opts["fps"] = int(opts["fps"])
    return opts


def _rate_string(pct: int) -> str:
    return vt.format_percent(pct)


def _pitch_string(hz: int) -> str:
    return f"{int(hz):+d}Hz"


def _progress(cb, frac: float, text: str) -> None:
    if cb:
        try:
            cb(max(0.0, min(1.0, float(frac))), text)
        except Exception:
            pass


# ── 메인 파이프라인 ────────────────────────────────────────────────────

async def build_video_bytes(cfg: dict, pixabay_key: str = "", progress=None, overrides: dict | None = None) -> bytes:
    mode = cfg.get("mode", "shorts")
    channel_name = cfg.get("channel_name", "내 유튜브 채널")
    title = cfg.get("title", "제목")
    scenes = [sc for sc in (cfg.get("scenes") or []) if sc]
    if not scenes:
        raise ValueError("scenes가 비어 있습니다. 대본(JSON)을 확인해 주세요.")

    opts = resolve_options(cfg, overrides)
    fps = opts["fps"]
    W, H = (1080, 1920) if mode == "shorts" else (1920, 1080)
    total = len(scenes)
    rate_jitter = float(opts["rate_jitter"])

    with tempfile.TemporaryDirectory() as tmpdir:
        # ── 1) 씬별 TTS → 실측 길이 → 프레임 격자 확정 ──────────────────
        scene_audio = []   # [(pcm_bytes, cue_times, frames)]
        for idx, sc in enumerate(scenes):
            _progress(progress, 0.03 + 0.42 * idx / total, f"장면 {idx + 1}/{total} 음성 합성 중...")
            sentences = scene_sentences(sc)
            chunks = [silence(opts["scene_lead"])]
            cues: list[float] = []
            t = float(opts["scene_lead"])
            for si, sent in enumerate(sentences):
                if not sent.strip():
                    continue
                cues.append(round(t, 4))
                pct = opts["rate_pct"] + (rate_jitter * ((si % 3) - 1))  # 0, +1, -1 …
                mp3 = os.path.join(tmpdir, f"tts_{idx}_{si}.mp3")
                wav = os.path.join(tmpdir, f"tts_{idx}_{si}.wav")
                ok = await tts_sentence(
                    sent, opts["voice"], _rate_string(pct), _pitch_string(opts["pitch_hz"]), mp3
                )
                if not ok:
                    raise RuntimeError(
                        f"장면 {idx + 1} 음성 합성에 실패했습니다. (문장: {sent[:30]}…) "
                        "음성 이름/네트워크를 확인해 주세요."
                    )
                decode_to_wav(mp3, wav)
                data = read_pcm(wav)
                chunks.append(data)
                t += len(data) / 2 / AUDIO_RATE
                if si < len(sentences) - 1:
                    gap = opts["sentence_gap"] * (1.25 if vt.is_exclaiming(sent) else 1.0)
                    chunks.append(silence(gap))
                    t += gap
            chunks.append(silence(opts["scene_tail"]))
            t += opts["scene_tail"]

            pcm = b"".join(chunks)
            dur = len(pcm) / 2 / AUDIO_RATE
            frames = vt.quantize_frames(dur, fps)
            want = vt.samples_for_frames(frames, AUDIO_RATE, fps)
            need_bytes = want * 2
            if len(pcm) < need_bytes:
                pcm = pcm + b"\x00" * (need_bytes - len(pcm))
            elif len(pcm) > need_bytes:
                pcm = pcm[:need_bytes]
            scene_audio.append({"pcm": pcm, "cues": cues, "frames": frames})
            _progress(progress, 0.03 + 0.42 * (idx + 1) / total, f"장면 {idx + 1} 음성 {dur:.2f}초 확정")

        total_frames = sum(s["frames"] for s in scene_audio)
        total_audio = b"".join(s["pcm"] for s in scene_audio)
        audio_wav = os.path.join(tmpdir, "voice.wav")
        write_wav(audio_wav, total_audio)
        total_seconds = total_frames / fps
        if abs(len(total_audio) / 2 / AUDIO_RATE - total_seconds) > 0.001:
            raise RuntimeError("오디오/비디오 길이 계산이 어긋났습니다.")

        # ── 2) 씬별 컷 분할 + 클립 확보 ────────────────────────────────
        used_ids: set = set()
        pool: list[dict] = []
        plans = []
        for idx, (sc, sa) in enumerate(zip(scenes, scene_audio)):
            dur = sa["frames"] / fps
            cuts = vt.plan_cuts(sa["cues"], dur, opts["cut_min"], opts["cut_max"])
            words = [w for w in re.split(r"[,\s]+", str(sc.get("keyword", ""))) if len(w) > 1]
            keywords = list(sc.get("keywords") or [])
            if not keywords:
                keywords = [str(sc.get("keyword", ""))]
                if words:
                    keywords.append(" ".join(words[:2]))
            longest = max((e - s for s, e in cuts), default=dur)
            _progress(progress, 0.46 + 0.28 * idx / total, f"장면 {idx + 1} 배경 클립 {len(cuts)}컷 준비 중...")
            clips = collect_scene_clips(
                pixabay_key, keywords, len(cuts), longest, used_ids, tmpdir, f"bg{idx}", pool=pool
            )
            pool.extend(c for c in clips if c["path"] not in {p["path"] for p in pool})
            plans.append({"scene": sc, "cuts": cuts, "clips": clips, "frames": sa["frames"]})

        # ── 3) 오버레이 + 컷별 세그먼트 렌더 ──────────────────────────
        segment_paths: list[str] = []
        cursor_frac = 0.74
        done_frames = 0
        for idx, plan in enumerate(plans):
            sc = plan["scene"]
            sa = scene_audio[idx]
            overlay = os.path.join(tmpdir, f"overlay_{idx}.png")
            render_overlay_png(
                mode=mode,
                channel_name=channel_name,
                title=title,
                heading=sc.get("heading", ""),
                subtitle=sc.get("subtitle", sc.get("narration", "")),
                scene_idx=idx,
                total_scenes=total,
                save_path=overlay,
                transparent=bool(plan["clips"]),
            )
            bounds = vt.frame_bounds(plan["cuts"], plan["frames"], fps)
            segs = vt.segment_frames(bounds)
            for k, frames in enumerate(segs):
                clip = plan["clips"][k % len(plan["clips"])] if plan["clips"] else None
                seg_path = os.path.join(tmpdir, f"seg_{idx}_{k}.mp4")
                render_segment(
                    clip["path"] if clip else None,
                    clip["duration"] if clip else 0.0,
                    overlay, frames, W, H, fps, seg_path,
                    crf=opts["crf"], preset=opts["preset"],
                )
                segment_paths.append(seg_path)
                done_frames += frames
                _progress(
                    progress,
                    cursor_frac + (0.96 - cursor_frac) * done_frames / max(total_frames, 1),
                    f"장면 {idx + 1} 컷 {k + 1}/{len(segs)} 렌더링...",
                )

        # ── 4) 합성: 30fps CFR로 한 번 더 정규화 + 음성 한 번만 먹싱 ──
        _progress(progress, 0.96, "최종 합성 중 (30fps · 오디오 동기화)...")
        list_txt = os.path.join(tmpdir, "concat.txt")
        with open(list_txt, "w", encoding="utf-8") as f:
            for cp in segment_paths:
                f.write(f"file '{Path(cp).as_posix()}'\n")

        final_out = os.path.join(tmpdir, "final.mp4")
        _run([
            ffmpeg_exe(), "-y",
            "-f", "concat", "-safe", "0", "-i", list_txt,
            "-i", audio_wav,
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", opts["preset"], "-crf", str(opts["crf"]),
            "-pix_fmt", "yuv420p", "-r", str(fps),
            "-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_RATE), "-ac", "1",
            "-movflags", "+faststart",
            final_out,
        ])
        _progress(progress, 1.0, "완성되었습니다!")
        with open(final_out, "rb") as f:
            return f.read()


def build_video_sync(cfg: dict, pixabay_key: str = "", progress=None, overrides: dict | None = None) -> bytes:
    return asyncio.run(build_video_bytes(cfg, pixabay_key, progress=progress, overrides=overrides))
