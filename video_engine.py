"""
영상 제작 엔진 (Streamlit 비의존) — v6
================================================================
2026-12-11 추가: 내 이미지 여러 장 업로드 모드
 - `image_paths`를 주면 스톡 영상 없이(키 없이) 업로드 이미지로 영상을 만든다.
 - 장면 하나에 이미지 한 장: 천천히 줌인/줌아웃·좌우 패닝(Ken Burns)을 번갈아 적용해
   정지 사진이 아니라 영상처럼 보이게 한다(9:16 · 16:9 모두).
 - 장면과 장면 사이는 `xfade`(fade, 0.5초)로 겹쳐 부드럽게 잇고, 겹친 만큼 뒤 클립을
   길게 만들어 **최종 길이 = 음성 길이**를 프레임 단위로 유지한다(vt.plan_xfade).
 - 이미지 순서는 `image_matcher`(Gemini 비전)로 대본 흐름에 맞춘다. 키가 없거나 실패하면
   올린 순서대로 안전하게 폴백하고 그 사실을 meta에 남긴다(제작은 절대 멈추지 않음).

2026-12-09 수정 ①: 오디오/비디오 길이 불일치 + 정지 화면 버그
2026-12-09 수정 ②: 16:9 롱폼 모드 추가 + 180초 잘림 점검 + 결과 길이/해상도 검증

[v4 추가]
 - 출력 포맷 선택: shorts(1080×1920) / longform_720p(1280×720) / longform_1080p(1920×1080).
   레이아웃(배지·제목·STEP·자막)은 프레임 높이에 비례해 그려 어떤 비율에서도 잘리지 않는다.
 - 배경 클립은 scale=W:H(increase) + crop=W:H 로 채워 가로·세로 모두 찌그러지지 않고,
   카드 배경(키 없음)일 때는 가운데 패널을 둔다.
 - 롱폼은 컷 호흡을 기본 3.5~7.0초로 길게(쇼츠는 기존 2.2~4.5초 그대로).
 - 180초 하드 리밋은 '원래 없었다'(전 커밋 이력 확인). 대신 합성 직후 ffmpeg로
   결과 파일의 길이·해상도를 실측해 음성 길이와 다르면(잘림/느려짐) 예외로 알린다.
 - 유튜브는 3분 이하의 세로/정사각 영상을 쇼츠로 분류하므로 생성 전·후에 경고한다.

[v3 해결]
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
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import edge_tts
import imageio_ffmpeg
import requests
from PIL import Image, ImageDraw, ImageFont

import image_matcher as im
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

# ── 출력 포맷 (9:16 쇼츠 / 16:9 롱폼) ────────────────────────────────────
# 쇼츠: 세로 1080×1920.  롱폼: 가로 1280×720(빠름·안정) / 1920×1080(고화질).
# 길이 상한은 두지 않는다 — 대본/음성 전체 길이가 그대로 영상 길이가 된다.
FORMATS = {
    "shorts": {
        "mode": "shorts",
        "width": 1080,
        "height": 1920,
        "label": "📱 쇼츠 (9:16 세로 · 1080×1920)",
        "short_label": "쇼츠 9:16",
    },
    "longform_720p": {
        "mode": "longform",
        "width": 1280,
        "height": 720,
        "label": "🖥️ 롱폼 (16:9 가로 · 1280×720)",
        "short_label": "롱폼 16:9 · 720p",
    },
    "longform_1080p": {
        "mode": "longform",
        "width": 1920,
        "height": 1080,
        "label": "🖥️ 롱폼 (16:9 가로 · 1920×1080)",
        "short_label": "롱폼 16:9 · 1080p",
    },
}
DEFAULT_FORMAT = "shorts"
DEFAULT_LONGFORM_RESOLUTION = "720p"

# 롱폼은 컷 호흡을 조금 더 길게(4~7초) 가져간다. 쇼츠(2.2~4.5초)는 그대로 유지.
LONGFORM_DEFAULTS = {
    "cut_min": 3.5,
    "cut_max": 7.0,
}

YOUTUBE_SHORTS_MAX_SECONDS = vt.YOUTUBE_SHORTS_MAX_SECONDS

# ── 업로드 이미지 모드: Ken Burns 모션 · 장면 전환 ──────────────────────
# 장면마다 이 순서로 모션을 돌려 쓴다(같은 이미지가 다시 나와도 다르게 움직이게).
IMAGE_MOTIONS = ("zoom_in", "pan_right", "zoom_out", "pan_left")
XFADE_SECONDS = 0.5          # 장면 사이 크로스페이드 길이
XFADE_TRANSITION = "fade"    # xfade 전환 종류(fade = dissolve 느낌)
XFADE_MAX_INPUTS = 6         # 한 ffmpeg 실행에 동시에 여는 클립 수(메모리 보호)

_GENERIC_QUERIES = [
    "nature landscape",
    "city street night",
    "abstract background",
    "slow motion light",
]


# ── 폰트 · 오버레이 ──────────────────────────────────────────────────────

_REGULAR_FONTS = [
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "C:/Windows/Fonts/malgun.ttf",
]
_BOLD_FONTS = [
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Bold.otf",
    "C:/Windows/Fonts/malgunbd.ttf",
]


def get_font(bold: bool = False, size: int = 48):
    # 굵은 글꼴이 없는 환경에서는 일반 글꼴로 대체한다(한글이 네모로 깨지지 않게).
    candidates = (_BOLD_FONTS + _REGULAR_FONTS) if bold else _REGULAR_FONTS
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


def overlay_size(mode: str, width: int | None = None, height: int | None = None) -> tuple[int, int]:
    """오버레이 PNG 크기 — 출력 프레임과 정확히 같아야 한다."""
    if width and height:
        return int(width), int(height)
    return (1080, 1920) if mode == "shorts" else (1920, 1080)


def render_overlay_png(mode, channel_name, title, heading, subtitle, scene_idx, total_scenes, save_path,
                       transparent=False, width=None, height=None, photo=False):
    W, H = overlay_size(mode, width, height)
    # 9:16은 1920높이, 16:9는 1080높이를 기준으로 모든 좌표·폰트를 비례 축소한다.
    # (1080×1920 / 1920×1080은 배율 1.0 → 기존 레이아웃과 픽셀 단위로 동일)
    s = H / (1920.0 if mode == "shorts" else 1080.0)

    def px(v):
        return int(round(v * s))

    if transparent:
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        if mode == "shorts":
            # photo=True(업로드 이미지)면 띠를 얇게 해서 그림이 화면을 더 많이 차지하게 한다.
            draw.rectangle([0, 0, W, px(400 if photo else 520)], fill=(10, 15, 30, 165))
            draw.rectangle([0, px(1300 if photo else 1180), W, H], fill=(10, 15, 30, 185))
        else:
            # 16:9 가로: 상단 제목 띠 + 하단 자막 띠(아래 3분의 1). 쇼츠 레이아웃과 무관하게 설계.
            draw.rectangle([0, 0, W, px(200 if photo else 240)], fill=(10, 15, 30, 160))
            draw.rectangle([0, px(810 if photo else 760), W, H], fill=(10, 15, 30, 185))
    else:
        img = Image.new("RGB", (W, H), (15, 23, 42))
        draw = ImageDraw.Draw(img)
        for y in range(H):
            ratio = y / H
            r = int(15 + (24 - 15) * ratio)
            g = int(23 + (42 - 23) * ratio)
            b = int(42 + (72 - 42) * ratio)
            draw.line([(0, y), (W, y)], fill=(r, g, b))

    f_badge = get_font(bold=True, size=px(34 if mode == "shorts" else 30))
    f_title = get_font(bold=True, size=px(62 if mode == "shorts" else 50))
    f_head = get_font(bold=True, size=px(44 if mode == "shorts" else 40))
    f_sub = get_font(bold=True, size=px(52 if mode == "shorts" else 44))

    if mode == "shorts":
        draw.rounded_rectangle([px(80), px(120), px(540), px(190)], radius=px(35), fill=(16, 185, 129, 255))
        draw.text((px(310), px(155)), channel_name, font=f_badge, fill=(255, 255, 255, 255), anchor="mm")

        y_cursor = px(205 if photo else 230)
        for line in title.split("\n"):
            draw.text((px(80), y_cursor), line, font=f_title, fill=(255, 255, 255, 255))
            y_cursor += px(80)

        if not transparent:
            draw.rounded_rectangle([px(70), px(620), W - px(70), px(1120)], radius=px(32),
                                   fill=(30, 41, 59), outline=(51, 65, 85), width=max(1, px(3)))

        draw.text((W // 2, px(1345 if photo else 1250)), f"STEP {scene_idx + 1} · {heading}", font=f_head,
                  fill=(52, 211, 153, 255), anchor="mm")
        sub_lines = wrap_text(draw, subtitle, f_sub, W - px(160))
        sy = px(1425 if photo else 1360)
        for sl in sub_lines:
            draw.text((W // 2, sy), sl, font=f_sub, fill=(253, 224, 71, 255), anchor="mm")
            sy += px(74)
    else:
        # ── 16:9 가로 레이아웃 ──
        # 상단: 채널 배지 + 제목(띠 안쪽), 하단: STEP 제목 + 자막(띠 안쪽).
        if not transparent:
            # 배경 영상이 없을 때 비는 가운데를 쇼츠 카드처럼 채운다.
            draw.rounded_rectangle([px(200), px(300), W - px(200), px(700)], radius=px(28),
                                   fill=(30, 41, 59, 255), outline=(51, 65, 85, 255), width=max(1, px(3)))
            draw.text((W // 2, px(500)), f"STEP {scene_idx + 1} / {total_scenes}", font=f_head,
                      fill=(52, 211, 153, 255), anchor="mm")

        draw.rounded_rectangle([px(80), px(50), px(500), px(110)], radius=px(30), fill=(16, 185, 129, 255))
        draw.text((px(290), px(80)), channel_name, font=f_badge, fill=(255, 255, 255, 255), anchor="mm")
        draw.text((px(80), px(140)), title.replace("\n", " "), font=f_title, fill=(255, 255, 255, 255))

        draw.text((W // 2, px(862 if photo else 815)), heading, font=f_head,
                  fill=(52, 211, 153, 255), anchor="mm")
        sub_lines = wrap_text(draw, subtitle, f_sub, W - px(220))
        sy = (px(938) if len(sub_lines) > 1 else px(962)) if photo else (px(895) if len(sub_lines) > 1 else px(925))
        for sl in sub_lines:
            draw.text((W // 2, sy), sl, font=f_sub, fill=(253, 224, 71, 255), anchor="mm")
            sy += px(60)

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


def probe_video(path: str) -> dict:
    """ffprobe 없이 ffmpeg -i stderr에서 길이·해상도·오디오 유무를 읽는다."""
    info = {"duration": 0.0, "width": 0, "height": 0, "has_audio": False}
    try:
        p = subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-i", path],
            capture_output=True, text=True, errors="replace",
        )
    except Exception:
        return info
    text = p.stderr or ""
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m:
        h, mi, s = m.groups()
        info["duration"] = int(h) * 3600 + int(mi) * 60 + float(s)
    v = re.search(r"Video:[^\n]*?(\d{2,5})x(\d{2,5})[,\s]", text)
    if v:
        info["width"], info["height"] = int(v.group(1)), int(v.group(2))
    info["has_audio"] = "Audio:" in text
    return info


def probe_duration(path: str) -> float:
    """ffprobe 없이 ffmpeg -i stderr의 Duration을 읽는다(클립 길이 파악용)."""
    return probe_video(path)["duration"]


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


# ── 스톡 영상 (Pixabay · Pexels) ───────────────────────────────────────
# 두 곳 모두 키가 있으면 장면마다 번갈아 가져와 영상 선택 폭을 넓히고,
# 한 곳만 있으면 그 곳만 쓰고, 둘 다 없거나 실패하면 카드 배경으로 떨어진다.

PIXABAY_API = "https://pixabay.com/api/videos/"
PEXELS_API = "https://api.pexels.com/v1/videos/search"  # 구 /videos/search 경로는 폐기 예정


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
            "source": "pixabay",
        })
    return out


def _pick_pexels_file(files: list[dict]) -> str | None:
    """Pexels video_files 중 내려받을 mp4 하나를 고른다(합성 속도 위해 1280폭에 가까운 것).

    HLS(m3u8) 항목은 file_type이 video/mp4로 와도 mp4 파일이 아니라 제외한다.
    """
    mp4s = []
    for f in files or []:
        link = f.get("link") or ""
        if f.get("file_type") != "video/mp4" or not link:
            continue
        if link.lower().split("?")[0].endswith(".m3u8"):
            continue
        if int(f.get("width") or 0) <= 0:
            continue
        mp4s.append(f)
    if not mp4s:
        return None
    mp4s.sort(key=lambda f: (abs(int(f.get("width") or 0) - 1280), int(f.get("width") or 0)))
    return mp4s[0]["link"]


def search_pexels_videos(keyword: str, api_key: str, per_page: int = 20,
                         orientation: str | None = None) -> list[dict]:
    """Pexels Video Search API. 키가 없거나 실패하면 빈 목록(예외를 밖으로 던지지 않는다)."""
    if not api_key or not keyword:
        return []
    params: dict = {"query": keyword.strip(), "per_page": per_page}
    if orientation in ("portrait", "landscape", "square"):
        params["orientation"] = orientation
    headers = {"Authorization": (api_key or "").strip()}
    try:
        resp = requests.get(PEXELS_API, params=params, headers=headers, timeout=12)
        if resp.status_code != 200:
            return []
        videos = resp.json().get("videos", []) or []
    except Exception:
        return []

    out = []
    for vid in videos:
        url = _pick_pexels_file(vid.get("video_files") or [])
        if not url:
            continue
        out.append({
            # Pixabay id와 섞이지 않게 접두사를 붙인다(used_ids 공유).
            "id": f"px{vid.get('id')}",
            "url": url,
            "duration": float(vid.get("duration") or 0),
            "source": "pexels",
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


def _merge_sources(q: str, pixabay_key: str, pexels_key: str, orientation: str,
                   need_dur: float) -> list[dict]:
    """한 검색어로 Pixabay·Pexels 결과를 받아, 길이가 충분한 것부터 교차로 섞는다."""
    lists = []
    if pixabay_key:
        lists.append(search_pixabay_videos(q, pixabay_key))
    if pexels_key:
        lists.append(search_pexels_videos(q, pexels_key, orientation=orientation))
    for lst in lists:
        lst.sort(key=lambda c: (0 if c["duration"] >= need_dur else 1, -c["duration"]))
    merged: list[dict] = []
    for i in range(max((len(lst) for lst in lists), default=0)):
        for lst in lists:
            if i < len(lst):
                merged.append(lst[i])
    return merged


def collect_scene_clips(api_key, keywords, need, need_dur, used_ids, workdir, prefix,
                        pool: list[dict] | None = None, pexels_key: str = "",
                        orientation: str = "portrait") -> list[dict]:
    """한 씬에서 쓸 '서로 다른' 스톡 클립을 need개 모은다(Pixabay + 선택적 Pexels).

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
        candidates = _merge_sources(q, api_key, pexels_key, orientation, need_dur)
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


# ── 이미지 클립 렌더 (Ken Burns) ───────────────────────────────────────

def _kenburns_expr(motion: str, frames: int) -> tuple[str, str, str]:
    """모션 종류 → (zoompan z, x, y 식). on은 출력 프레임 번호(0..frames-1)."""
    n = max(1, int(frames) - 1)
    p = f"min(max(on/{n},0),1)"         # 0 → 1 진행도
    cx = "iw/2-(iw/zoom/2)"
    cy = "ih/2-(ih/zoom/2)"
    if motion == "zoom_out":
        return f"1.12-0.12*{p}", cx, cy
    if motion == "pan_right":
        return "1.12", f"(iw-iw/zoom)*{p}", cy
    if motion == "pan_left":
        return "1.12", f"(iw-iw/zoom)*(1-{p})", cy
    if motion == "pan_up":
        return "1.12", cx, f"(ih-ih/zoom)*(1-{p})"
    return f"1.0+0.12*{p}", cx, cy    # 기본: 천천히 줌인


def render_image_segment(image_path, overlay_path, frames, W, H, fps, out_path,
                         motion="zoom_in", crf=20, preset="veryfast") -> str:
    """업로드 이미지 한 장을 정확히 `frames`개 프레임의 Ken Burns 클립으로 만든다.

    이미지는 비율을 유지한 채 화면을 꽉 채우게(scale increase + crop) 자르고,
    부드러운 줌·패닝을 준 뒤(zoompan) 투명 오버레이(배지·제목·자막)를 얹는다.
    흔들림을 줄이려고 원본을 2배 크기로 키운 뒤 zoompan 한다.
    """
    frames = max(1, int(frames))
    z, x, y = _kenburns_expr(motion, frames)
    SW, SH = int(W) * 2, int(H) * 2
    tail = [
        "-an", "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-r", str(fps), "-video_track_timescale", str(fps * 512),
        out_path,
    ]
    motion_vf = (
        f"[0:v]scale={SW}:{SH}:force_original_aspect_ratio=increase,crop={SW}:{SH},setsar=1,"
        f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={fps},format=yuv420p[img];"
        f"[img][1:v]overlay=0:0:format=auto,format=yuv420p[v]"
    )
    try:
        _run([ffmpeg_exe(), "-y", "-loop", "1", "-i", image_path, "-loop", "1", "-i", overlay_path,
              "-filter_complex", motion_vf, "-map", "[v]", *tail])
        return out_path
    except RuntimeError:
        pass

    # zoompan이 없는 ffmpeg이면: 모션은 잃어도 길이·자막이 정확한 정지 클립으로 만든다.
    static_vf = (
        f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
        f"fps={fps},format=yuv420p[img];[img][1:v]overlay=0:0:format=auto,format=yuv420p[v]"
    )
    _run([ffmpeg_exe(), "-y", "-loop", "1", "-i", image_path, "-loop", "1", "-i", overlay_path,
          "-filter_complex", static_vf, "-map", "[v]", *tail])
    return out_path


def _xfade_pass(paths, frames, audio_wav, out_path, fps, Df, crf, preset, exact_frames=None) -> str:
    """클립 여러 개를 xfade로 이어 붙이는 ffmpeg 실행 한 번(음성은 있어도 되고 없어도 된다)."""
    n = len(paths)
    D = Df / float(fps)
    cmd = [ffmpeg_exe(), "-y"]
    for path in paths:
        cmd += ["-i", path]
    if audio_wav:
        cmd += ["-i", audio_wav]

    chains: list[str] = []
    prev = "0:v"
    acc = 0
    for j in range(1, n):
        acc += int(frames[j - 1])
        offset = max(0.0, (acc - j * Df) / float(fps))
        chains.append(
            f"[{prev}][{j}:v]xfade=transition={XFADE_TRANSITION}:duration={D:.6f}"
            f":offset={offset:.6f}[x{j}]"
        )
        prev = f"x{j}"
    chains.append(f"[{prev}]format=yuv420p[vout]")

    cmd += ["-filter_complex", ";".join(chains), "-map", "[vout]"]
    if audio_wav:
        cmd += ["-map", f"{n}:a:0"]
    cmd += [
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-r", str(fps),
    ]
    if exact_frames:
        cmd += ["-frames:v", str(int(exact_frames))]
    if audio_wav:
        cmd += ["-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_RATE), "-ac", "1",
                "-movflags", "+faststart"]
    else:
        cmd += ["-an"]
    cmd += [out_path]
    _run(cmd)
    return out_path


def assemble_xfade(clip_paths, clip_frames, audio_wav, fps, out_path, crf=20, preset="veryfast",
                   overlap_frames: int | None = None, max_inputs: int = XFADE_MAX_INPUTS,
                   workdir: str | None = None, level: int = 0) -> str:
    """이미지 클립들을 xfade로 부드럽게 이어 붙이고 음성을 한 번만 먹싱한다.

    clip_frames는 vt.plan_xfade가 돌려준 '겹침이 더해진' 프레임 수여야 한다.
    전환 시작 시각 = 앞선 클립 프레임 합 - (j+1)×겹침 → 총 길이가 음성 길이와 같아진다.

    입력이 많으면(기본 6개 초과) ffmpeg에 동시에 열리는 디코더가 늘어 메모리가 부족해진다
    (실측: 1080×1920 클립 10개 → 'Cannot allocate memory'). 그래서 조각을 먼저 합쳐
    입력 수를 줄인 뒤 다시 합친다. 출력 프레임 수는 조각마다 같은 공식(합 - 겹침×(n-1))을
    그대로 쓰므로 최종 길이 = Σ장면 프레임 = 음성 길이가 유지된다.
    """
    paths = [str(p) for p in clip_paths]
    frames = [int(f) for f in clip_frames]
    if len(paths) != len(frames):
        raise ValueError("클립 수와 프레임 수가 다릅니다.")
    if len(paths) < 2:
        raise ValueError("xfade는 클립이 2개 이상일 때만 쓸 수 있습니다.")
    Df = int(overlap_frames if overlap_frames is not None else round(XFADE_SECONDS * fps))
    base_dir = workdir or os.path.dirname(out_path) or "."

    if len(paths) > max(2, int(max_inputs)):
        merged_paths: list[str] = []
        merged_frames: list[int] = []
        step = max(2, int(max_inputs))
        for gi in range(0, len(paths), step):
            group = paths[gi:gi + step]
            group_frames = frames[gi:gi + step]
            if len(group) == 1:
                merged_paths.append(group[0])
                merged_frames.append(group_frames[0])
                continue
            part = os.path.join(base_dir, f"xfade_l{level}_{gi // step}.mp4")
            total = sum(group_frames) - (len(group_frames) - 1) * Df
            _xfade_pass(group, group_frames, None, part, fps, Df, crf, preset, exact_frames=total)
            merged_paths.append(part)
            merged_frames.append(total)
        return assemble_xfade(merged_paths, merged_frames, audio_wav, fps, out_path,
                              crf=crf, preset=preset, overlap_frames=Df,
                              max_inputs=max_inputs, workdir=base_dir, level=level + 1)

    return _xfade_pass(paths, frames, audio_wav, out_path, fps, Df, crf, preset)


# ── 옵션 해석 ───────────────────────────────────────────────────────────

def resolve_format(cfg: dict | None = None, overrides: dict | None = None) -> dict:
    """출력 포맷(9:16 쇼츠 / 16:9 롱폼)을 결정한다.

    우선순위
      1) overrides["format"]  (UI 포맷 선택: shorts / longform_720p / longform_1080p)
      2) cfg["format"]
      3) cfg["mode"] (legacy JSON: "shorts" / "longform" + cfg["resolution"] "720p"|"1080p")
      4) 기본값 shorts
    """
    cfg = cfg or {}
    overrides = overrides or {}

    key = overrides.get("format") or cfg.get("format")
    if key not in FORMATS:
        mode = str(overrides.get("mode") or cfg.get("mode") or "shorts").strip().lower()
        if mode in ("longform", "long", "landscape", "wide", "16:9", "가로"):
            res = str(overrides.get("resolution") or cfg.get("resolution") or DEFAULT_LONGFORM_RESOLUTION).lower()
            key = "longform_1080p" if ("1080" in res or "fhd" in res) else "longform_720p"
        else:
            key = DEFAULT_FORMAT

    spec = FORMATS[key]
    out = {"key": key, **spec}
    out["is_longform"] = spec["mode"] == "longform"
    out["vertical"] = spec["height"] > spec["width"]
    return out


def resolve_options(cfg: dict, overrides: dict | None = None) -> dict:
    fmt = resolve_format(cfg, overrides)
    opts = dict(DEFAULTS)
    if fmt["is_longform"]:
        # 롱폼은 컷 호흡을 길게(기본 3.5~7.0초). JSON에서 직접 지정하면 그 값이 우선.
        opts.update(LONGFORM_DEFAULTS)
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


# ── 대본 분량 미리보기 · 유튜브 분류 안내 ─────────────────────────────────

def estimate_script(cfg: dict, overrides: dict | None = None) -> dict:
    """대본(JSON)의 글자 수·문장 수·예상 길이(초)를 반환한다(생성 전 미리보기)."""
    opts = resolve_options(cfg or {}, overrides)
    stats = vt.estimate_script(
        (cfg or {}).get("scenes") or [],
        rate_pct=int(opts.get("rate_pct", 0)),
        sentence_gap=float(opts.get("sentence_gap", 0.2)),
        scene_lead=float(opts.get("scene_lead", 0.1)),
        scene_tail=float(opts.get("scene_tail", 0.35)),
    )
    return stats


def chars_needed_for(seconds: float, rate_pct: int = 0) -> int:
    return vt.chars_needed_for(seconds, rate_pct)


def will_be_youtube_shorts(seconds: float, width: int, height: int) -> bool:
    return vt.will_be_youtube_shorts(seconds, width, height)


def format_seconds(seconds: float) -> str:
    total = int(round(max(0.0, float(seconds))))
    return f"{total // 60}분 {total % 60:02d}초" if total >= 60 else f"{total}초"


# ── 메인 파이프라인 ────────────────────────────────────────────────────

async def build_video_bytes(cfg: dict, pixabay_key: str = "", progress=None, overrides: dict | None = None,
                           meta: dict | None = None, output_path: str | None = None,
                           pexels_key: str = "", image_paths: list[str] | None = None,
                           auto_match_images: bool = True, gemini_key: str = "") -> bytes:
    """영상 한 편을 만든다.

    output_path를 주면 완성 파일을 그 경로로 복사하고 **빈 bytes**를 돌려준다
    (백그라운드 작업처럼 파일만 있으면 되는 경우 메모리에 MP4를 올리지 않는다).
    주지 않으면 지금까지처럼 파일 전체를 bytes로 돌려준다.

    image_paths를 주면 업로드 이미지 모드: 스톡 영상 API 키 없이 장면마다 이미지를
    Ken Burns 모션으로 움직이고, 장면 사이를 xfade로 이어 붙인다. 이미지 순서는
    auto_match_images + gemini_key가 있으면 Gemini 비전으로, 없으면 올린 순서로 배치한다.
    """
    images = [str(p) for p in (image_paths or []) if p and os.path.exists(str(p))]
    use_images = bool(images)
    warnings: list[str] = []
    fmt = resolve_format(cfg, overrides)
    mode = fmt["mode"]
    channel_name = cfg.get("channel_name", "내 유튜브 채널")
    title = cfg.get("title", "제목")
    scenes = [sc for sc in (cfg.get("scenes") or []) if sc]
    if not scenes:
        raise ValueError("scenes가 비어 있습니다. 대본(JSON)을 확인해 주세요.")

    opts = resolve_options(cfg, overrides)
    fps = opts["fps"]
    W, H = fmt["width"], fmt["height"]
    orientation = "portrait" if mode == "shorts" else "landscape"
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

        # ── 2) 클립 확보 ──────────────────────────────────────────────
        scene_frames = [sa["frames"] for sa in scene_audio]
        segment_paths: list[str] = []
        render_image_clips = None      # xfade 실패 시 다시 그릴 때 쓴다(이미지 모드)
        use_xfade = False
        image_info: dict = {}

        if use_images:
            # 2-1) 이미지 ↔ 장면 순서 매칭 (Gemini 비전 / 실패하면 올린 순서)
            _progress(progress, 0.46, "이미지 순서를 장면 흐름에 맞추는 중...")
            match = im.match_images_to_scenes(
                im.scene_descriptions(scenes),
                images,
                api_key=gemini_key if auto_match_images else "",
                log=lambda msg: _progress(progress, 0.47, msg),
            )
            assignments = list(match["assignments"])
            if len(assignments) != total:   # 방어: 어떤 이유로든 맞지 않으면 올린 순서
                assignments = [images[i % len(images)] for i in range(total)]
                match["source"] = "fallback"
                match["message"] = "이미지 순서를 장면 수에 맞추지 못해 올린 순서대로 배치했습니다."
            # 렌더 전에 EXIF 회전 교정·축소(폰 사진이 누워 나오지 않게, 큰 이미지 메모리 절약)
            normalized: dict[str, str] = {}
            for idx, src in enumerate(dict.fromkeys(assignments)):
                dst = os.path.join(tmpdir, f"src_{idx}.jpg")
                normalized[src] = im.normalize_image(src, dst) or src
            assignments = [normalized.get(src, src) for src in assignments]
            if not auto_match_images:
                match["message"] = ("이미지 순서 자동 맞춤을 껐습니다. 올린 순서대로 배치했습니다."
                                    if match.get("source") in ("fallback", "none") else match.get("message", ""))
            if match.get("source") == "fallback" and match.get("error") not in (None, "no_input"):
                warnings.append(f"이미지 순서 자동 맞춤 실패: {match.get('error')}")
            image_info = {
                "image_mode": True,
                "image_count": len(images),
                "image_source": match.get("source"),
                "image_model": match.get("model"),
                "image_note": match.get("message"),
            }

            # 2-2) 장면 겹침(xfade) 계산 → 장면별 클립 렌더
            overlap = int(round(XFADE_SECONDS * fps))
            use_xfade = vt.can_xfade(scene_frames, overlap)
            if use_xfade:
                clip_frames, _ = vt.plan_xfade(scene_frames, overlap)
            else:
                clip_frames = list(scene_frames)

            def render_image_clips(frames_list, tag, note=""):
                paths: list[str] = []
                for idx in range(total):
                    sc = scenes[idx]
                    overlay = os.path.join(tmpdir, f"overlay_{idx}.png")
                    render_overlay_png(
                        mode=mode, channel_name=channel_name, title=title,
                        heading=sc.get("heading", ""),
                        subtitle=sc.get("subtitle", sc.get("narration", "")),
                        scene_idx=idx, total_scenes=total, save_path=overlay,
                        transparent=True, width=W, height=H, photo=True,
                    )
                    seg_path = os.path.join(tmpdir, f"img_{tag}_{idx}.mp4")
                    render_image_segment(
                        assignments[idx], overlay, frames_list[idx], W, H, fps, seg_path,
                        motion=IMAGE_MOTIONS[idx % len(IMAGE_MOTIONS)],
                        crf=opts["crf"], preset=opts["preset"],
                    )
                    paths.append(seg_path)
                    _progress(
                        progress,
                        0.50 + (0.96 - 0.50) * len(paths) / max(total, 1),
                        f"장면 {idx + 1}/{total} 이미지 {IMAGE_MOTIONS[idx % len(IMAGE_MOTIONS)]}"
                        f" 모션 렌더링...{note}",
                    )
                return paths

            segment_paths = render_image_clips(clip_frames, "seg")
        else:
            # 2-3) 스톡 영상 모드: 씬별 컷 분할 + 클립 확보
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
                    pixabay_key, keywords, len(cuts), longest, used_ids, tmpdir, f"bg{idx}", pool=pool,
                    pexels_key=pexels_key, orientation=orientation,
                )
                pool.extend(c for c in clips if c["path"] not in {p["path"] for p in pool})
                plans.append({"scene": sc, "cuts": cuts, "clips": clips, "frames": sa["frames"]})

            # 3) 오버레이 + 컷별 세그먼트 렌더
            cursor_frac = 0.74
            done_frames = 0
            for idx, plan in enumerate(plans):
                sc = plan["scene"]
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
                    width=W,
                    height=H,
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
        final_out = os.path.join(tmpdir, "final.mp4")
        if use_images and use_xfade:
            _progress(progress, 0.96, "장면 전환(fade)으로 이어 붙이는 중...")
            try:
                assemble_xfade(segment_paths, clip_frames, audio_wav, fps, final_out,
                               crf=opts["crf"], preset=opts["preset"], overlap_frames=overlap,
                               workdir=tmpdir)
            except RuntimeError as exc:
                # 이 ffmpeg이 xfade를 지원하지 않으면 겹침 없는 클립으로 다시 그려 컷으로 잇는다.
                warnings.append(f"장면 전환을 부드럽게 잇지 못해 컷으로 이어 붙였습니다. ({exc})")
                _progress(progress, 0.94, "전환 대신 컷으로 다시 렌더링하는 중...")
                segment_paths = render_image_clips(scene_frames, "cut", note=" (컷 전환)")
                clip_frames = list(scene_frames)
                use_xfade = False

        if not (use_images and use_xfade):
            _progress(progress, 0.96, "최종 합성 중 (30fps · 오디오 동기화)...")
            list_txt = os.path.join(tmpdir, "concat.txt")
            with open(list_txt, "w", encoding="utf-8") as f:
                for cp in segment_paths:
                    f.write(f"file '{Path(cp).as_posix()}'\n")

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

        # ── 5) 결과 검증: 길이가 잘렸거나 해상도가 달라졌으면 조용히 넘어가지 않는다 ──
        info = probe_video(final_out)
        tolerance = max(0.5, 2.5 / fps)  # 마지막 프레임·AAC 프라이밍 정도의 오차만 허용
        if info["duration"] <= 0:
            raise RuntimeError("완성된 파일의 길이를 확인하지 못했습니다. ffmpeg 환경을 확인해 주세요.")
        if (info["width"], info["height"]) != (W, H):
            raise RuntimeError(
                f"출력 해상도가 요청과 다릅니다 (요청 {W}×{H}, 실제 {info['width']}×{info['height']})."
            )
        drift = info["duration"] - total_seconds
        if abs(drift) > tolerance:
            raise RuntimeError(
                f"영상 길이가 음성 길이와 맞지 않습니다 (음성 {total_seconds:.2f}초, 영상 {info['duration']:.2f}초). "
                "결과를 잘라서 올리지 말고 이 오류를 알려 주세요."
            )
        if meta is not None:
            image_info["transitions"] = (total - 1) if (use_images and use_xfade) else 0
            image_info["transition"] = XFADE_TRANSITION if (use_images and use_xfade) else None
            meta.update({
                "format": fmt["key"],
                "format_label": fmt["label"],
                "mode": mode,
                "width": info["width"],
                "height": info["height"],
                "fps": fps,
                "duration": info["duration"],
                "audio_duration": round(total_seconds, 3),
                "scenes": total,
                "cuts": len(segment_paths),
                "has_audio": info["has_audio"],
                "youtube_shorts": vt.will_be_youtube_shorts(info["duration"], info["width"], info["height"]),
            })
            meta.update(image_info)
            if not use_images:
                meta["image_mode"] = False
                meta["image_count"] = 0
                meta["image_source"] = None
            if warnings:
                meta["warnings"] = list(warnings)

        if output_path:
            dst = Path(output_path)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(final_out, dst)
            return b""

        with open(final_out, "rb") as f:
            return f.read()


def build_video_sync(cfg: dict, pixabay_key: str = "", progress=None, overrides: dict | None = None,
                     meta: dict | None = None, output_path: str | None = None,
                     pexels_key: str = "", image_paths: list[str] | None = None,
                     auto_match_images: bool = True, gemini_key: str = "") -> bytes:
    """build_video_bytes의 동기 버전(스레드에서 그대로 호출 가능)."""
    return asyncio.run(
        build_video_bytes(cfg, pixabay_key, progress=progress, overrides=overrides, meta=meta,
                          output_path=output_path, pexels_key=pexels_key, image_paths=image_paths,
                          auto_match_images=auto_match_images, gemini_key=gemini_key)
    )
