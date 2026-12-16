"""
영상 제작 엔진 (Streamlit 비의존) — v7
================================================================
2026-12-14 수정: 컷 전환(xfade) 구간에서 자막이 겹쳐 보이던 버그
 - 원인: 클립마다 `clip_overlays`로 자막 PNG를 **먼저** 합성한 뒤 xfade(0.5초 디졸브)로
   이어 붙였다. 디졸브되는 동안 앞 컷의 마지막 자막과 다음 컷의 첫 자막이 반투명하게
   겹쳐 두 줄(두 블록)이 동시에 보였다(실제 영상 22.5초·51.8초 부근에서 확인).
 - 수정: 전환이 있는 모드(내 이미지 · 이미지+스톡 혼합)는 ①클립을 **배경만**(Ken Burns /
   스톡 클립) 렌더 → ②xfade로 배경만 이어 붙임 → ③이어 붙인 배경 위에 **전체 타임라인
   기준** 자막·배너를 한 번만 얹고 오디오를 먹싱(`burn_overlays`). 자막은 프레임 구간이
   서로 겹치지 않으므로 어느 순간에도 한 블록만 또렷하게 보인다.
 - 자막이 많은 롱폼(40~60블록)에서 ffmpeg 입력 수·filter_complex 길이·메모리(약 1.5GB)에
   걸리지 않도록 `OVERLAY_BATCH_BLOCKS`(14개) 단위로 타임라인을 나눠 얹고, 조각을 이어
   붙인다(`plan_overlay_batches`). 자막 PNG 입력은 `-framerate 1 -threads 1`로 열어
   (프레임마다 PNG를 다시 디코딩하지 않게 · 디코더가 스레드 수만큼 버퍼를 잡지 않게)
   메모리와 시간을 아끼고, 짧은 영상은 자막·음성을 한 번에 처리한다.
   xfade를 못 쓰거나 concat으로 폴백해도 같은 경로를 쓴다(자막이 빠지거나 중복되지 않음).

2026-12-13 추가: `.srt` 자막 파일 동시 생성 (`make_subtitles`, `subtitles.py`)
 -  문장별 TTS 실측 시작·끝 시각(cues)을 영상 전체 타임라인으로 옮겨 대사와 1:1로 맞는
   `.srt`를 만든다. `output_path`를 주면 같은 폴더에 `영상.srt`(원어)와, 가능하면
   `영상.ko.srt`(한국어)를 함께 쓰고 경로를 `meta["srt_path"]`·`meta["ko_srt_path"]`에 남긴다.
 - 한국어 자막: ① 장면의 `ko_narration`(ko_text · subtitle_ko)이 있으면 그 문장을 쓴다.
   ② 대본이 영어면 Gemini(GEMINI_API_KEY, 모델 폴백)로 한 번에 번역한다. 키·API가 없거나
   실패해도 멈추지 않고 원어 자막만 남기며 `meta["warnings"]`에 이유를 적는다.

2026-12-13 추가: '내 이미지 + 스톡 영상 혼합 (AI 연상)' 모드
 - `mix_stock_with_images=True`(이미지 업로드 모드에서만) → Gemini가 장면 내용을 읽어 이미지를
   배치하고 **다음 장면을 연상한 짧은 영어 스톡 검색어**를 뽑는다.
 - 한 장면 안에서 내 이미지 컷(Ken Burns)과 연상된 스톡 영상 컷을 번갈아 배치한다
   (`plan_hybrid_segments`: 컷 0 = 내 이미지 → 컷 1·2 = 연상 스톡 → 다음 이미지 …).
 - 이미지·스톡 클립 모두 같은 해상도·30fps CFR·yuv420p로 렌더해 xfade/concat에서 규격이 맞고,
   키가 없거나 검색 결과가 0건이면 업로드 이미지(없으면 카드)로 폴백해 `meta["warnings"]`에 남긴다.

2026-12-12 개편 (사용자 요청 ①~③)
 ① 상단 오버레이 제거: 채널 배지(`내 유튜브 채널`)·상단 제목 띠를 **기본으로 그리지 않는다**.
    화면이 가려지거나 잘리는 문제를 원천 차단한다. 필요할 때만 `show_top_banner`로 켠다(기본 False).
 ② 자막을 실제 대사와 1:1로 맞춘다: 한 장면(STEP)의 긴 나레이션을 통째로 띄우지 않고,
    TTS를 만든 문장 단위 타임스탬프로 **문장/구절마다 자막을 갈아 끼운다**(enable 창).
    `STEP 1 ·` 같은 씬 번호·라벨은 완전히 없앴다(제목/헤딩도 기본 미표시).
    자막은 좌우 여백 + 자동 줄바꿈(최대 3줄)으로 화면 밖 잘림이 없고,
    쇼츠 하단 UI(약 220px)를 침범하지 않는 위치(아래에서 232px 위)에 놓는다.
 ③ 올린 이미지를 버리지 않는다: 이미지 수 > 장면 수이면 장면마다 여러 컷을 배정해
    **모든 이미지**를 Ken Burns + xfade로 사용한다(4장면·12장 → 장면당 3컷).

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
import subtitles as sub
import video_timing as vt

AUDIO_RATE = vt.AUDIO_RATE
DEFAULT_FPS = vt.VIDEO_FPS

# ── 음성 기본값 (살짝 중저음 + 차분한 속도) ────────────────────────────────
DEFAULT_VOICE = "ko-KR-HyunsuMultilingualNeural"
# 2026-12-13: 한국어 목소리(현수)로 영어 대본을 읽으면 콩글리쉬처럼 들린다.
# → 영어 대본은 영어 원어민 목소리로 읽는다(자동 전환 · resolve_options 참고).
ENGLISH_DEFAULT_VOICE = "en-US-AndrewNeural"
DEFAULT_TONE = "차분한 중저음 (기본)"
VOICE_OPTIONS = {
    "현수 (남성 · 차분한 멀티링구얼)": "ko-KR-HyunsuMultilingualNeural",
    "인준 (남성 · 또렷한 낭독)": "ko-KR-InJoonNeural",
    "선히 (여성 · 부드러운 낭독)": "ko-KR-SunHiNeural",
    "🇺🇸 Andrew (영어 남성 · 자연스러운 다큐)": "en-US-AndrewNeural",
    "🇺🇸 Brian (영어 남성 · 묵직한 내레이션)": "en-US-BrianNeural",
    "🇺🇸 Ava (영어 여성 · 차분한 스토리텔링)": "en-US-AvaNeural",
}
TONE_PRESETS = {
    DEFAULT_TONE: {"voice": DEFAULT_VOICE, "rate": 4, "pitch": -6},
    "조금 더 깊은 중저음": {"voice": DEFAULT_VOICE, "rate": 2, "pitch": -9},
    "차분한 여성 톤": {"voice": "ko-KR-SunHiNeural", "rate": 4, "pitch": -4},
    "또렷한 남성 톤": {"voice": "ko-KR-InJoonNeural", "rate": 5, "pitch": -4},
    "밝고 경쾌한 톤": {"voice": DEFAULT_VOICE, "rate": 10, "pitch": 0},
    "영어 다큐 내레이션 (Andrew)": {"voice": "en-US-AndrewNeural", "rate": 0, "pitch": 0},
    "JSON 설정 그대로": None,
}
# 목소리 ID → 화면에 보여 줄 이름(완성 카드·안내 문구용)
VOICE_LABELS = {voice: label for label, voice in VOICE_OPTIONS.items()}

_HANGUL_RE = re.compile(r"[가-힣]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def voice_label(voice: str) -> str:
    """목소리 ID를 사람이 읽는 이름으로 — 목록에 없으면 ID 그대로."""
    voice = str(voice or "").strip()
    return VOICE_LABELS.get(voice, voice)


def is_korean_voice(voice: str) -> bool:
    """한국어 목소리(ko-…)인지 — 영어 대본에 쓰면 콩글리쉬가 된다."""
    return str(voice or "").strip().lower().startswith("ko")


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
# 컷마다 이 순서로 모션을 돌려 쓴다(같은 이미지가 다시 나와도 다르게 움직이게).
IMAGE_MOTIONS = ("zoom_in", "pan_right", "zoom_out", "pan_left")
XFADE_SECONDS = 0.5          # 장면 사이 크로스페이드 길이
XFADE_TRANSITION = "fade"    # xfade 전환 종류(fade = dissolve 느낌)
XFADE_MAX_INPUTS = 6         # 한 ffmpeg 실행에 동시에 여는 클립 수(메모리 보호)
IMAGE_CUT_MIN_SECONDS = 0.8  # 이미지 컷 하나의 최소 길이(너무 잘게 쪼개지 않게)
# 한 번의 ffmpeg 실행에 동시에 여는 자막 PNG 수. 1080×1920 RGBA 한 장이 약 8MB라
# 40~60블록을 한 filter_complex에 넣으면 메모리(약 1.5GB)·필터 길이 한계에 걸린다.
# 타임라인을 이 개수 단위로 잘라 얹고 이어 붙인다(자막은 블록 경계에서만 끊는다).
OVERLAY_BATCH_BLOCKS = 14

# ── 자막(대사) ──────────────────────────────────────────────────────────
# 2026-12-12: 자막은 '장면당 한 번'이 아니라 '실제 대사 문장마다' 갈아 끼운다.
#  - 화면 위쪽(초록 배지·제목)은 기본으로 그리지 않는다.
#  - 'STEP 1 ·' 같은 씬 번호 라벨은 어디에도 쓰지 않는다.
#  - 쇼츠는 하단 UI(약 220px)를 침범하지 않도록 아래에서 232px 위에 놓는다.
SUBTITLE_MAX_LINES = 3       # 한 번에 보여 줄 자막 최대 줄 수(넘으면 구절로 나눈다)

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
    "/usr/share/fonts/opentype/noto/NotoSansCJKkr-Regular.ttf",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "C:/Windows/Fonts/malgun.ttf",
]
_BOLD_FONTS = [
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKkr-Bold.ttf",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Bold.otf",
    "C:/Windows/Fonts/malgunbd.ttf",
]


def get_font(bold: bool = False, size: int = 48):
    # 굵은 글꼴이 없는 환경에서는 일반 글꼴로 대체한다(한글이 네모로 깨지지 않게).
    candidates = (_BOLD_FONTS + _REGULAR_FONTS) if bold else _REGULAR_FONTS
    for path in candidates:
        # os.path.exists로 먼저 거르지 않는다 — 일부 컨테이너에서는 폰트가 가상 경로로
        # 마운트돼 exists가 False여도 FreeType은 열 수 있다(측정 폭이 틀어져 자막이 깨짐).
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


# ── 자막(대사) 레이아웃 ──────────────────────────────────────────────────

def subtitle_layout(mode: str, width: int, height: int) -> dict:
    """자막 글자 크기·줄 간격·좌우 여백·안전 여백(px)을 프레임 높이에 비례해 계산한다.

    기준: 쇼츠는 높이 1920, 롱폼은 높이 1080에서 아래 값을 쓰고, 다른 해상도에서는
    같은 비율로 줄인다. `bottom`은 화면 아래에서 자막 블록 바닥까지의 거리다.

    쇼츠(9:16)는 유튜브 쇼츠 플레이어 UI를 피한다:
    - 하단: 제목·채널·`공개`·`동영상 공유` 버튼이 화면 아래 약 30%를 덮으므로
      자막 바닥을 600px(1920 기준, 약 31%) 띄운다. 예전 232px는 제목·배지와 정면으로 겹쳤다.
    - 우측: 좋아요·댓글·공유·리믹스 아이콘이 오른쪽 약 240px를 차지하므로 `margin_r`을
      240px로 두고, 좌측은 100px. 자막 블록은 두 여백 사이(중심 470px)에 놓는다.
      (폰에서 9:16이 화면을 꽉 채우며 좌우가 조금 잘리므로 좌측도 100px 이상 둔다.)
    롱폼(16:9)은 플레이어 UI가 영상 위에 겹치지 않으므로 기존 하단 위치를 그대로 둔다.
    """
    if mode == "shorts":
        base = {"font": 58, "line": 80, "margin_l": 100, "margin_r": 240,
                "bottom": 600, "pad_x": 30, "pad_y": 14, "stroke": 3}
    else:
        base = {"font": 54, "line": 76, "margin_l": 110, "margin_r": 110,
                "bottom": 44, "pad_x": 26, "pad_y": 12, "stroke": 3}
    s = float(height) / (1920.0 if mode == "shorts" else 1080.0)
    out = {k: max(1, int(round(v * s))) for k, v in base.items()}
    out["max_width"] = max(160, int(width) - out["margin_l"] - out["margin_r"])
    out["center_x"] = out["margin_l"] + out["max_width"] // 2
    out["width"], out["height"] = int(width), int(height)
    out["radius"] = max(2, int(round(16 * s)))
    return out


def _wrap_lines(text: str, font, max_width: int) -> list[str]:
    """글자 폭을 재서 줄바꿈한다(그리는 객체 없이도 동작)."""
    measure = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    return wrap_text(measure, text, font, max_width)


def subtitle_chunks(mode: str, text: str, width: int | None = None, height: int | None = None,
                    max_lines: int = SUBTITLE_MAX_LINES) -> list[str]:
    """긴 문장을 '한 번에 최대 max_lines줄'이 되도록 구절 단위로 나눈다.

    문장이 짧으면 그대로 한 덩이를 돌려주고, 길면 단어 경계에서 끊어 여러 덩이로 만든다.
    (TTS는 문장 단위로 만들되, 화면에는 구절마다 갈아 끼워 한 화면이 글자로 덮이지 않게 한다.)
    """
    text = (text or "").strip()
    if not text:
        return []
    W, H = overlay_size(mode, width, height)
    lay = subtitle_layout(mode, W, H)
    font = get_font(bold=True, size=lay["font"])
    if len(_wrap_lines(text, font, lay["max_width"])) <= max_lines:
        return [text]

    tokens = [t for t in re.split(r"\s+", text) if t]
    chunks: list[str] = []
    current = ""
    for tok in tokens:
        trial = (current + " " + tok).strip()
        if current and len(_wrap_lines(trial, font, lay["max_width"])) > max_lines:
            chunks.append(current)
            current = tok
        else:
            current = trial
    if current:
        chunks.append(current)

    # 한 단어가 너무 길어 여전히 max_lines를 넘으면 글자 수 기준으로 한 번 더 자른다.
    per_line = max(4, lay["max_width"] // max(1, lay["font"]))
    limit = max(4, per_line * max_lines)
    fixed: list[str] = []
    for ch in chunks:
        if len(_wrap_lines(ch, font, lay["max_width"])) <= max_lines or len(ch) <= limit:
            fixed.append(ch)
            continue
        for i in range(0, len(ch), limit):
            part = ch[i:i + limit]
            if part.strip():
                fixed.append(part.strip())
    return fixed or [text]


def render_subtitle_png(mode: str, text: str, save_path, width: int | None = None,
                        height: int | None = None, max_lines: int = SUBTITLE_MAX_LINES) -> str:
    """대사 한 덩이를 그린 투명 PNG — 아래쪽에 좌우 여백을 두고 줄바꿈해 그린다.

    상단 배지·제목·STEP 라벨은 그리지 않는다. 글자마다 얇은 검은 테두리와
    글자 폭에 딱 맞는 반투명 받침을 넣어 어떤 사진 위에서도 읽히게 한다.
    위치는 `subtitle_layout`이 정한 안전 영역(쇼츠는 하단 UI·우측 아이콘을 피한 자리)을 쓴다.
    """
    W, H = overlay_size(mode, width, height)
    lay = subtitle_layout(mode, W, H)
    font = get_font(bold=True, size=lay["font"])
    measure = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    lines = [ln for ln in wrap_text(measure, (text or "").strip(), font, lay["max_width"]) if ln.strip()]
    lines = lines[:max_lines] or [""]

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    widths = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font, stroke_width=lay["stroke"])
        widths.append((bbox[2] - bbox[0], bbox[3] - bbox[1]))
    block_w = max(w for w, _h in widths) if widths else 0
    center_x = lay["center_x"]
    block_top = H - lay["bottom"] - lay["line"] * len(lines)
    block_bottom = H - lay["bottom"]
    # 받침은 안전 영역(좌우 여백) 안에 두고, 긴 한 단어라도 프레임을 넘지 않게 자른다.
    box_l = max(lay["margin_l"], center_x - block_w // 2 - lay["pad_x"])
    box_r = min(W - lay["margin_r"], center_x + block_w // 2 + lay["pad_x"])
    draw.rounded_rectangle(
        [box_l, block_top - lay["pad_y"], box_r, block_bottom + lay["pad_y"]],
        radius=lay["radius"], fill=(8, 12, 22, 138),
    )
    for i, line in enumerate(lines):
        center_y = block_top + lay["line"] * i + lay["line"] // 2
        draw.text((center_x, center_y), line, font=font, anchor="mm",
                  fill=(253, 224, 71, 255), stroke_width=lay["stroke"], stroke_fill=(10, 12, 20, 235))
    img.save(save_path)
    return save_path


def build_subtitle_blocks(mode: str, scene_audio: list[dict], fps: int,
                          width: int | None = None, height: int | None = None,
                          max_lines: int = SUBTITLE_MAX_LINES) -> list[list[dict]]:
    """씬별 자막 블록 — 실제 대사 문장의 실측 시각을 프레임 구간으로 바꿔 1:1로 맞춘다.

    scene_audio[i]["cues"] = [{"text", "start", "end"}]  (초, 씬 시작 기준)
    반환: [[{"text", "start"(프레임), "end"(프레임)}, ...], ...]
    첫 블록은 0프레임에서, 마지막 블록은 씬 끝 프레임까지 이어져 자막이 깜빡이지 않는다.
    """
    blocks_all: list[list[dict]] = []
    for sa in scene_audio or []:
        frames = max(1, int(sa.get("frames") or 1))
        limit_sec = frames / float(fps)
        raw: list[dict] = []
        for cue in sa.get("cues") or []:
            text = str(cue.get("text") or "").strip()
            if not text:
                continue
            start = max(0.0, float(cue.get("start") or 0.0))
            end = max(start, float(cue.get("end") or start))
            end = min(end, limit_sec)
            start = min(start, max(0.0, limit_sec - 1.0 / fps))
            chunks = subtitle_chunks(mode, text, width, height, max_lines) or [text]
            span = max(0.0, end - start)
            total_chars = sum(len(c) for c in chunks) or 1
            cursor = start
            for ch in chunks:
                share = span * (len(ch) / total_chars)
                raw.append({"text": ch, "start": cursor, "end": cursor + share})
                cursor += share

        blocks: list[dict] = []
        for item in raw:
            sf = int(round(item["start"] * fps))
            ef = int(round(item["end"] * fps))
            sf = max(0, min(frames - 1, sf))
            ef = max(sf + 1, min(frames, ef))
            blocks.append({"text": item["text"], "start": sf, "end": ef})

        # 자막이 비는 구간이 없도록 앞뒤를 이어 붙이고, 단조 증가를 보장한다.
        for i, b in enumerate(blocks):
            if i == 0:
                b["start"] = 0
            if i + 1 < len(blocks):
                b["end"] = blocks[i + 1]["start"]
            else:
                b["end"] = frames
        for i in range(1, len(blocks)):
            if blocks[i]["start"] <= blocks[i - 1]["start"]:
                blocks[i]["start"] = blocks[i - 1]["start"] + 1
            if blocks[i]["end"] <= blocks[i]["start"]:
                blocks[i]["end"] = min(frames, blocks[i]["start"] + 1)
        blocks_all.append(blocks)
    return blocks_all


def cue_windows(blocks: list[dict], start_frame: int, frames: int,
                fps: int) -> list[tuple]:
    """한 클립에 겹치는 자막 블록 → [(블록 번호, 시작초, 끝초)] — 클립 시작 기준 상대 시각."""
    wins: list[tuple] = []
    start_frame = int(start_frame)
    frames = int(frames)
    for i, b in enumerate(blocks or []):
        a = max(int(b["start"]), start_frame)
        z = min(int(b["end"]), start_frame + max(1, frames))
        if z <= a:
            continue
        wins.append((i, (a - start_frame) / float(fps), (z - start_frame) / float(fps)))
    return wins


def global_subtitle_blocks(subtitle_blocks, scene_frames, png_for=None) -> list[dict]:
    """씬별 자막 블록 → **영상 전체 타임라인** 기준 블록 목록(프레임).

    2026-12-14: 자막을 컷(클립)마다 따로 얹으면 xfade 디졸브 동안 앞뒤 자막이 겹친다.
    이어 붙인 배경 영상 위에 한 번에 얹으려면 씬 기준 시각을 영상 기준으로 옮겨야 한다.
    `png_for(씬 번호, 블록 번호)`가 주어지면 그 블록의 자막 PNG 경로를 `png`에 담는다.
    """
    out: list[dict] = []
    offset = 0
    for i, blocks in enumerate(subtitle_blocks or []):
        frames = int(scene_frames[i]) if i < len(scene_frames or []) else 0
        for j, b in enumerate(blocks or []):
            entry = {
                "text": str(b.get("text") or ""),
                "start": offset + int(b.get("start", 0)),
                "end": offset + int(b.get("end", 0)),
                "scene": i,
                "block": j,
            }
            if png_for is not None:
                entry["png"] = png_for(i, j)
            out.append(entry)
        offset += frames
    return out


def plan_overlay_batches(blocks: list[dict], max_blocks: int = OVERLAY_BATCH_BLOCKS) -> list[dict]:
    """전체 타임라인 자막 블록 → ffmpeg 한 번에 얹을 배치 목록(메모리 보호).

    반환: [{"start": 시작프레임, "end": 끝프레임, "blocks": [블록, ...]}, ...]
    배치는 **자막 블록 경계에서만** 끊으므로 한 블록이 두 배치에 걸치지 않는다
    (한 프레임에 자막 두 장이 동시에 켜지는 일이 구조적으로 생기지 않는다).
    """
    items = [b for b in (blocks or [])
             if int(b.get("end", 0)) > int(b.get("start", 0))]
    if not items:
        return []
    items = sorted(items, key=lambda b: int(b.get("start", 0)))
    size = max(1, int(max_blocks))
    groups: list[list[dict]] = []
    current: list[dict] = []
    for b in items:
        current.append(b)
        if len(current) >= size:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return [{"start": int(g[0]["start"]), "end": int(g[-1]["end"]), "blocks": g} for g in groups]


def plan_image_cuts(scene_frames: int, n_cuts: int, cue_starts: list[int] | None = None,
                    fps: int = DEFAULT_FPS) -> list[int]:
    """장면 프레임 수를 이미지 장수(n_cuts)만큼 나눈 컷 길이 목록(합 = scene_frames).

    균등 분할을 기본으로 하되, 자막(문장)이 시작하는 프레임이 가까우면 그 경계로
    맞춰 말과 화면 전환이 같은 박자에 떨어지게 한다.
    """
    total = max(1, int(scene_frames))
    n = max(1, min(int(n_cuts), total))
    if n == 1:
        return [total]
    ideal = total / float(n)
    starts = sorted({int(c) for c in (cue_starts or []) if 0 < int(c) < total})
    bounds = [0]
    for k in range(1, n):
        target = k * ideal
        pick = None
        if starts:
            near = min(starts, key=lambda c: abs(c - target))
            if abs(near - target) <= ideal * 0.34 and near > bounds[-1]:
                pick = near
        b = int(round(target if pick is None else pick))
        b = max(bounds[-1] + 1, min(total - (n - k), b))
        bounds.append(b)
    bounds.append(total)
    return [b - a for a, b in zip(bounds, bounds[1:])]


# ── 내 이미지 + 스톡 영상 혼합 계획 ────────────────────────────────────
# 2026-12-13 추가: 업로드 이미지(Ken Burns)와 연상된 스톡 영상을 한 장면 안에서
# 번갈아 배치한다. 예) 컷 0 = 내 이미지 → 컷 1·2 = 연상 스톡 → 다음 이미지가 있으면 또 배치.
# 계획은 순수 함수라 ffmpeg 없이 단위 테스트할 수 있다.

def image_slot_positions(n_cuts: int, n_images: int) -> list[int]:
    """컷 목록 안에서 업로드 이미지를 놓을 위치 — 첫 컷부터 장면 전체에 고르게 분산."""
    n_cuts = max(1, int(n_cuts))
    n_images = max(0, min(int(n_images), n_cuts))
    if n_images <= 0:
        return []
    if n_images == 1:
        return [0]
    return sorted({int(round(k * (n_cuts - 1) / (n_images - 1))) for k in range(n_images)})


def plan_hybrid_segments(scene_frames, scene_image_counts, scene_cue_starts=None,
                         fps: int = DEFAULT_FPS, cut_min: float = 2.2, cut_max: float = 4.5,
                         stock_available: bool = True) -> list[dict]:
    """장면 프레임들을 컷으로 나누고, 각 컷에 '내 이미지' 또는 '스톡 영상'을 배정한다.

    scene_frames: 장면별 프레임 수, scene_image_counts: 장면별 배정된 이미지 장수,
    scene_cue_starts: 장면별 자막(문장) 시작 프레임(컷을 말에 맞추는 힌트).
    반환: [{"scene", "cut", "start", "frames", "kind", "image", "stock"}, ...]
      kind = "image"(내 이미지 Ken Burns) | "stock"(연상 스톡 영상) | "card"(배경 없음)
      start는 장면 안에서의 시작 프레임, frames는 컷 프레임 수(합 = 장면 프레임).
    """
    frames_list = [max(0, int(f)) for f in (scene_frames or [])]
    counts = [max(0, int(c)) for c in (scene_image_counts or [])]
    cues_all = list(scene_cue_starts or [])
    out: list[dict] = []
    for i, frames in enumerate(frames_list):
        if frames <= 0:
            continue
        n_img = counts[i] if i < len(counts) else 0
        cues = list(cues_all[i] or []) if i < len(cues_all) else []
        dur = frames / float(fps)
        base_cuts = len(vt.plan_cuts(cues, dur, cut_min, cut_max)) if dur > 0 else 1
        n_cuts = max(1, base_cuts)
        if n_img > 0 and stock_available:
            # 이미지 사이에 최소 한 컷은 스톡 영상이 들어가도록 컷을 하나 늘린다.
            n_cuts = max(n_cuts, n_img + 1)
        elif n_img > 0:
            n_cuts = max(n_cuts, n_img)
        n_cuts = min(n_cuts, max(1, frames))
        lens = plan_image_cuts(frames, n_cuts, cues, fps)
        slots = image_slot_positions(len(lens), min(n_img, len(lens)))
        slot_map = {pos: k for k, pos in enumerate(slots)}
        stock_no = 0
        start = 0
        for c, length in enumerate(lens):
            seg = {"scene": i, "cut": c, "start": start, "frames": int(length),
                   "kind": "card", "image": None, "stock": None}
            if c in slot_map:
                seg["kind"] = "image"
                seg["image"] = slot_map[c]
            elif stock_available:
                seg["kind"] = "stock"
                seg["stock"] = stock_no
                stock_no += 1
            elif n_img > 0:
                seg["kind"] = "image"
                seg["image"] = c % n_img
            out.append(seg)
            start += int(length)
    return out


def render_overlay_png(mode, channel_name, title, heading, subtitle, scene_idx, total_scenes, save_path,
                       transparent=False, width=None, height=None, photo=False,
                       show_top: bool = False, show_heading: bool = False, show_subtitle: bool = True):
    """오버레이/카드 배경 PNG 한 장을 그린다.

    기본값(2026-12-12 개편): **상단 배지·제목 띠를 그리지 않고(show_top=False)**, 씬 제목·
    `STEP n ·` 라벨도 그리지 않는다(show_heading=False). 자막은 실제 대사를 문장마다
    갈아 끼우는 `render_subtitle_png`가 맡으므로 엔진에서는 show_subtitle=False로 쓴다.
    """
    W, H = overlay_size(mode, width, height)
    # 9:16은 1920높이, 16:9는 1080높이를 기준으로 모든 좌표·폰트를 비례 축소한다.
    # (1080×1920 / 1920×1080은 배율 1.0 → 기존 레이아웃과 픽셀 단위로 동일)
    s = H / (1920.0 if mode == "shorts" else 1080.0)

    def px(v):
        return int(round(v * s))

    if transparent:
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        if not (show_top or show_heading or show_subtitle):
            img.save(save_path)
            return save_path
        if show_top:
            if mode == "shorts":
                # photo=True(업로드 이미지)면 띠를 얇게 해서 그림이 화면을 더 많이 차지하게 한다.
                draw.rectangle([0, 0, W, px(400 if photo else 520)], fill=(10, 15, 30, 165))
            else:
                draw.rectangle([0, 0, W, px(200 if photo else 240)], fill=(10, 15, 30, 160))
        if show_heading or show_subtitle:
            if mode == "shorts":
                draw.rectangle([0, px(1300 if photo else 1180), W, H], fill=(10, 15, 30, 185))
            else:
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

    if not (show_top or show_heading or show_subtitle):
        img.save(save_path)
        return save_path

    f_badge = get_font(bold=True, size=px(34 if mode == "shorts" else 30))
    f_title = get_font(bold=True, size=px(62 if mode == "shorts" else 50))
    f_head = get_font(bold=True, size=px(44 if mode == "shorts" else 40))
    f_sub = get_font(bold=True, size=px(52 if mode == "shorts" else 44))

    if mode == "shorts":
        if show_top:
            draw.rounded_rectangle([px(80), px(120), px(540), px(190)], radius=px(35), fill=(16, 185, 129, 255))
            draw.text((px(310), px(155)), channel_name, font=f_badge, fill=(255, 255, 255, 255), anchor="mm")

            y_cursor = px(205 if photo else 230)
            for line in title.split("\n"):
                draw.text((px(80), y_cursor), line, font=f_title, fill=(255, 255, 255, 255))
                y_cursor += px(80)

        if not transparent and (show_heading or show_subtitle):
            draw.rounded_rectangle([px(70), px(620), W - px(70), px(1120)], radius=px(32),
                                   fill=(30, 41, 59), outline=(51, 65, 85), width=max(1, px(3)))

        if show_heading and heading:
            # 씬 번호(STEP)는 붙이지 않는다 — 대본 제목만 그린다.
            draw.text((W // 2, px(1345 if photo else 1250)), heading, font=f_head,
                      fill=(52, 211, 153, 255), anchor="mm")
        if show_subtitle and subtitle:
            # 예전 카드 경로(쇼츠 모드에서 show_subtitle=True)도 실제 자막과 같은 안전 영역을 쓴다.
            lay = subtitle_layout("shorts", W, H)
            sub_lines = wrap_text(draw, subtitle, f_sub, lay["max_width"])
            sy = H - lay["bottom"] - lay["line"] * (len(sub_lines) - 1) - lay["line"] // 2
            for sl in sub_lines:
                draw.text((lay["center_x"], sy), sl, font=f_sub, fill=(253, 224, 71, 255), anchor="mm")
                sy += lay["line"]
    else:
        # ── 16:9 가로 레이아웃 ──
        if not transparent and (show_heading or show_subtitle):
            # 배경 영상이 없을 때 비는 가운데를 쇼츠 카드처럼 채운다.
            draw.rounded_rectangle([px(200), px(300), W - px(200), px(700)], radius=px(28),
                                   fill=(30, 41, 59, 255), outline=(51, 65, 85, 255), width=max(1, px(3)))

        if show_top:
            draw.rounded_rectangle([px(80), px(50), px(500), px(110)], radius=px(30), fill=(16, 185, 129, 255))
            draw.text((px(290), px(80)), channel_name, font=f_badge, fill=(255, 255, 255, 255), anchor="mm")
            draw.text((px(80), px(140)), title.replace("\n", " "), font=f_title, fill=(255, 255, 255, 255))

        if show_heading and heading:
            draw.text((W // 2, px(862 if photo else 815)), heading, font=f_head,
                      fill=(52, 211, 153, 255), anchor="mm")
        if show_subtitle and subtitle:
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

def _enable_expr(t0: float, t1: float | None) -> str:
    """자막 시간창 → ffmpeg overlay enable 식(따옴표로 감싸 쉼표를 보호)."""
    start = max(0.0, float(t0 or 0.0))
    if t1 is None:
        return f"gte(t,{start:.4f})"
    end = max(start, float(t1))
    return f"gte(t,{start:.4f})*lt(t,{end:.4f})"


def _overlay_chain(base_label: str, overlays, input_offset: int = 1) -> tuple[list[str], str]:
    """베이스 라벨 위에 자막 PNG들을 시간창마다 얹는 filter_complex 체인을 만든다.

    overlays: [(png 경로, 시작초, 끝초|None), ...] — 끝초 None이면 클립 끝까지 유지.
    반환: (체인 목록, 최종 라벨) — enable 창으로 한 클립 안에서 대사가 바뀐다.
    """
    chains: list[str] = []
    prev = base_label
    items = [(str(p), t0, t1) for (p, t0, t1) in (overlays or [])]
    for k, (_path, t0, t1) in enumerate(items):
        idx = int(input_offset) + k
        label = f"ov{k}"
        chains.append(
            f"[{prev}][{idx}:v]overlay=0:0:format=auto:enable='{_enable_expr(t0, t1)}'[{label}]"
        )
        prev = label
    chains.append(f"[{prev}]format=yuv420p[outv]")
    return chains, "outv"


def _overlay_inputs(overlays) -> list[str]:
    """자막 PNG를 ffmpeg 입력으로 여는 인수(-loop 1 -framerate 1 -i ...)를 만든다.

    2026-12-14 두 가지가 필요했다.
    - `-threads 1`: PNG 디코더가 스레드 수만큼 프레임 버퍼(1080×1920 RGBA ≈ 8MB)를 잡아,
      자막을 여러 장 동시에 열면 ffmpeg가 "Cannot allocate memory"로 죽었다
      (실측: 스레드 제한 없이 10장부터 실패, 1로 두면 16장까지 정상).
    - `-framerate 1`: 이미지 입력이 출력 fps(30)마다 PNG를 다시 디코딩해 1분짜리 영상에서
      자막 한 장을 1,800번 풀었다. 그림이 변하지 않는 자막은 초당 한 장만 읽어도 같으므로
      1fps로 열어 렌더 시간을 크게 줄였다(짧은 쇼츠 26초 → 10초).
    """
    args: list[str] = []
    for path, _t0, _t1 in (overlays or []):
        args += ["-loop", "1", "-framerate", "1", "-threads", "1", "-i", str(path)]
    return args


def render_segment(bg_path, bg_dur, overlays, frames, W, H, fps, out_path, crf=20, preset="veryfast",
                   base_image: str | None = None) -> str:
    """정확히 `frames`개(=frames/fps초) 프레임의 무음 비디오 클립 하나를 만든다.

    overlays(자막 PNG + 시간창)를 순서대로 얹어 한 클립 안에서 대사가 바뀌게 한다.
    bg_path가 없으면 base_image(카드 배경 PNG)를 천천히 줌해 쓴다.
    """
    dur = frames / fps
    common_tail = [
        "-an", "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-r", str(fps), "-video_track_timescale", str(fps * 512),
        out_path,
    ]
    if bg_path:
        src_len, speed = vt.plan_fill(bg_dur, dur)
        base = (
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},setsar=1,"
            f"trim=end={src_len:.4f},setpts=(PTS-STARTPTS)*{speed:.6f},"
            f"fps={fps},format=yuv420p[base]"
        )
        chains, label = _overlay_chain("base", overlays, 1)
        cmd = [
            ffmpeg_exe(), "-y",
            "-stream_loop", "-1", "-i", bg_path,
            *_overlay_inputs(overlays),
            "-filter_complex", ";".join([base] + chains), "-map", f"[{label}]",
            *common_tail,
        ]
        _run(cmd)
        return out_path

    # 배경 영상이 없을 때: 카드 배경 + 아주 느린 줌(정지 화면처럼 보이지 않게)
    if not base_image:
        raise RuntimeError("배경 영상도 카드 배경도 없어 클립을 만들 수 없습니다.")
    zoom = f"min(1.0+{0.045 / max(frames, 1):.8f}*on,1.05)"
    base = (
        f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
        f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={W}x{H}:fps={fps},format=yuv420p[base]"
    )
    chains, label = _overlay_chain("base", overlays, 1)
    cmd = [
        ffmpeg_exe(), "-y",
        "-loop", "1", "-i", base_image,
        *_overlay_inputs(overlays),
        "-filter_complex", ";".join([base] + chains), "-map", f"[{label}]",
        *common_tail,
    ]
    try:
        _run(cmd)
    except RuntimeError:
        # zoompan이 실패하는 환경이면 정지 카드라도 정확한 길이로 만든다.
        base = (
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
            f"fps={fps},format=yuv420p[base]"
        )
        chains, label = _overlay_chain("base", overlays, 1)
        cmd = [
            ffmpeg_exe(), "-y",
            "-loop", "1", "-i", base_image,
            *_overlay_inputs(overlays),
            "-filter_complex", ";".join([base] + chains), "-map", f"[{label}]",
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


def render_image_segment(image_path, overlays, frames, W, H, fps, out_path,
                         motion="zoom_in", crf=20, preset="veryfast") -> str:
    """업로드 이미지 한 장을 정확히 `frames`개 프레임의 Ken Burns 클립으로 만든다.

    이미지는 비율을 유지한 채 화면을 꽉 채우게(scale increase + crop) 자르고,
    부드러운 줌·패닝을 준 뒤(zoompan) 자막 PNG들을 시간창마다 얹는다.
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
    base = (
        f"[0:v]scale={SW}:{SH}:force_original_aspect_ratio=increase,crop={SW}:{SH},setsar=1,"
        f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={fps},format=yuv420p[base]"
    )
    chains, label = _overlay_chain("base", overlays, 1)
    try:
        _run([ffmpeg_exe(), "-y", "-loop", "1", "-i", image_path,
              *_overlay_inputs(overlays), "-filter_complex", ";".join([base] + chains),
              "-map", f"[{label}]", *tail])
        return out_path
    except RuntimeError:
        pass

    # zoompan이 없는 ffmpeg이면: 모션은 잃어도 길이·자막이 정확한 정지 클립으로 만든다.
    base = (
        f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
        f"fps={fps},format=yuv420p[base]"
    )
    chains, label = _overlay_chain("base", overlays, 1)
    _run([ffmpeg_exe(), "-y", "-loop", "1", "-i", image_path,
          *_overlay_inputs(overlays), "-filter_complex", ";".join([base] + chains),
          "-map", f"[{label}]", *tail])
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


# ── 배경 영상 이어 붙이기 · 자막 한 번 얹기 ──────────────────────────────
# 2026-12-14: xfade/concat 전환이 있는 모드의 새 합성 순서
#   ①클립은 배경만 렌더  ②배경만 이어 붙임  ③전체 타임라인 자막·배너를 한 번만 얹음
# 이렇게 해야 디졸브되는 0.5초 동안 자막이 두 개 겹치지 않는다.

def _concat_list_file(paths, path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        for cp in paths:
            f.write(f"file '{Path(cp).as_posix()}'\n")
    return path


def remove_quietly(paths) -> None:
    """중간 파일 정리 — 실패해도 제작을 막지 않는다(남은 파일은 임시 폴더와 함께 지워진다).

    2026-12-14: 합성 단계가 늘어나면서 /tmp에 동시에 놓이는 영상이 많아졌다.
    배경을 이어 붙인 뒤에는 클립을, 자막을 얹은 뒤에는 배경을 지워 공간을 되돌린다.
    """
    for path in paths or []:
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def concat_video_only(paths, out_path: str, fps: int, frames: int,
                      crf=20, preset="veryfast") -> str:
    """무음 영상 클립들을 이어 붙여 배경 영상 하나를 만든다(자막은 나중에 한 번에 얹는다)."""
    list_txt = _concat_list_file(paths, str(Path(out_path).with_suffix(".txt")))
    _run([
        ffmpeg_exe(), "-y",
        "-f", "concat", "-safe", "0", "-i", list_txt,
        "-map", "0:v:0", "-an",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-r", str(fps),
        "-frames:v", str(max(1, int(frames))),
        out_path,
    ])
    return out_path


def concat_with_audio(paths, audio_wav: str, out_path: str, fps: int,
                      crf=20, preset="veryfast") -> str:
    """클립들을 이어 붙이며 음성을 한 번만 먹싱한다(스톡 모드·단순 컷 합성용)."""
    list_txt = _concat_list_file(paths, str(Path(out_path).with_suffix(".txt")))
    _run([
        ffmpeg_exe(), "-y",
        "-f", "concat", "-safe", "0", "-i", list_txt,
        "-i", audio_wav,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-r", str(fps),
        "-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_RATE), "-ac", "1",
        "-movflags", "+faststart",
        out_path,
    ])
    return out_path


def mux_audio(video_path: str, audio_wav: str, out_path: str,
              copy_video: bool = True, crf=20, preset="veryfast", fps: int = DEFAULT_FPS) -> str:
    """이미 만든 영상에 음성만 입힌다(화면은 건드리지 않는다 — 빠르고 화질 손실 없음)."""
    cmd = [ffmpeg_exe(), "-y", "-i", video_path, "-i", audio_wav,
           "-map", "0:v:0", "-map", "1:a:0"]
    if copy_video:
        cmd += ["-c:v", "copy"]
    else:
        cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(crf),
                "-pix_fmt", "yuv420p", "-r", str(fps)]
    cmd += ["-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_RATE), "-ac", "1",
            "-movflags", "+faststart", "-shortest", out_path]
    _run(cmd)
    return out_path


def burn_overlays(video_path: str, audio_wav: str, blocks, banner_png, W, H, fps,
                  out_path: str, total_frames: int, crf=20, preset="veryfast",
                  batch_blocks: int = OVERLAY_BATCH_BLOCKS, workdir: str | None = None) -> str:
    """이어 붙인 배경 영상 위에 자막·배너를 **전체 타임라인 기준으로 한 번만** 얹고 음성을 먹싱한다.

    blocks: `global_subtitle_blocks`가 만든 [{"text","start","end","png"}] — 영상 기준 프레임.
    자막이 많은 롱폼은 `OVERLAY_BATCH_BLOCKS` 단위로 타임라인을 나눠 처리한다.
    배치는 자막 블록 경계에서만 끊기므로 한 프레임에 자막이 둘 켜지지 않는다.
    """
    total_frames = max(1, int(total_frames))
    base_dir = workdir or os.path.dirname(out_path) or "."
    items = [b for b in (blocks or []) if b.get("png") and int(b.get("end", 0)) > int(b.get("start", 0))]
    batches = plan_overlay_batches(items, batch_blocks)
    if not batches and not banner_png:
        # 자막도 배너도 없으면 화면은 그대로 두고 음성만 입힌다.
        return mux_audio(video_path, audio_wav, out_path, copy_video=True)
    if not batches:
        batches = [{"start": 0, "end": total_frames, "blocks": []}]
    # 첫 배치와 마지막 배치는 타임라인 끝까지 덮어(배너·무자막 구간도 빠지지 않게).
    batches[0]["start"] = 0
    batches[-1]["end"] = total_frames
    single = len(batches) == 1      # 짧은 영상(대부분): 자막·음성을 한 번에 처리

    parts: list[str] = []
    for i, batch in enumerate(batches):
        start, end = int(batch["start"]), int(batch["end"])
        layers: list[tuple] = []
        if banner_png:
            layers.append((banner_png, 0.0, None))
        for b in batch["blocks"]:
            t0 = max(0, int(b["start"]) - start) / float(fps)
            t1 = max(t0 + 1.0 / fps, (int(b["end"]) - start) / float(fps))
            layers.append((b["png"], t0, t1))
        base = (f"[0:v]trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS,"
                f"setsar=1[base]")
        # 한 번에 끝내는 경우엔 음성 입력(1)이 PNG보다 먼저 열린다.
        offset = 2 if single else 1
        chains, label = _overlay_chain("base", layers, offset)
        part = out_path if single else os.path.join(base_dir, f"ov_part_{i:02d}.mp4")
        cmd = [ffmpeg_exe(), "-y", "-i", video_path]
        if single:
            cmd += ["-i", audio_wav]
        cmd += [*_overlay_inputs(layers),
                "-filter_complex", ";".join([base] + chains), "-map", f"[{label}]",
                "-frames:v", str(max(1, end - start)),
                "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
                "-pix_fmt", "yuv420p", "-r", str(fps),
                "-video_track_timescale", str(fps * 512)]
        if single:
            cmd += ["-map", "1:a:0", "-c:a", "aac", "-b:a", "160k",
                    "-ar", str(AUDIO_RATE), "-ac", "1", "-movflags", "+faststart"]
        else:
            cmd += ["-an"]
        _run(cmd + [part])
        if not single:
            parts.append(part)

    if single:
        return out_path

    # 조각들을 이어 붙인다. 화면을 다시 인코딩하지 않고(복사) 붙여 보고,
    # 길이가 어긋나면 그때만 한 번 더 인코딩해 프레임 단위로 맞춘다.
    list_txt = _concat_list_file(parts, os.path.join(base_dir, "ov_parts.txt"))
    expected = total_frames / float(fps)
    try:
        _run([
            ffmpeg_exe(), "-y",
            "-f", "concat", "-safe", "0", "-i", list_txt, "-i", audio_wav,
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_RATE), "-ac", "1",
            "-movflags", "+faststart", "-shortest",
            out_path,
        ])
        if abs(probe_video(out_path)["duration"] - expected) <= 0.2:
            return out_path
    except RuntimeError:
        pass
    _run([
        ffmpeg_exe(), "-y",
        "-f", "concat", "-safe", "0", "-i", list_txt, "-i", audio_wav,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-r", str(fps), "-frames:v", str(total_frames),
        "-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_RATE), "-ac", "1",
        "-movflags", "+faststart",
        out_path,
    ])
    return out_path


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


def is_english_script(cfg: dict) -> bool:
    """대본이 영어인지 — 한국어 대본을 영어 목소리로 읽히지 않게 보수적으로 판단한다.

    1) JSON이 `"language": "en"`처럼 언어를 밝히면 그 값을 따른다.
    2) 밝히지 않았으면 장면에서 실제로 읽는 문장에 **한글이 하나도 없고** 영문이 있으면 영어.
       (한글이 섞인 한국어 대본은 영문 용어가 많아도 한국어 대본으로 본다 → 한국어 목소리 유지.)
    """
    cfg = cfg or {}
    declared = str(cfg.get("language") or cfg.get("lang") or "").strip().lower()
    if declared.startswith("en") or declared in ("english", "영어"):
        return True
    if declared.startswith("ko") or declared in ("korean", "한국어", "국문"):
        return False
    texts = [sub.scene_narration(sc) for sc in (cfg.get("scenes") or []) if isinstance(sc, dict)]
    joined = " ".join(t for t in texts if t)
    if not joined:
        return False
    return len(_HANGUL_RE.findall(joined)) == 0 and len(_LATIN_RE.findall(joined)) > 0


def english_voice_defaults(cfg: dict) -> dict:
    """영어 대본의 음성 기본값.

    우선순위: JSON의 `voice`(영어 등 한국어가 아닌 목소리) → 없거나 `ko-…`면
    `ENGLISH_DEFAULT_VOICE`. 속도·피치는 JSON 값이 있으면 그것, 없으면 0%/0Hz
    (한국어 프리셋의 +4%·-6Hz를 영어에 그대로 쓰면 둔탁해진다).
    """
    cfg = cfg or {}
    voice = str(cfg.get("voice") or "").strip()
    if not voice or is_korean_voice(voice):
        voice = ENGLISH_DEFAULT_VOICE
    return {
        "voice": voice,
        "rate_pct": vt.parse_percent(cfg.get("rate"), 0),
        "pitch_hz": _parse_pitch(cfg.get("pitch"), 0),
    }


def resolve_options(cfg: dict, overrides: dict | None = None) -> dict:
    fmt = resolve_format(cfg, overrides)
    opts = dict(DEFAULTS)
    if fmt["is_longform"]:
        # 롱폼은 컷 호흡을 길게(기본 3.5~7.0초). JSON에서 직접 지정하면 그 값이 우선.
        opts.update(LONGFORM_DEFAULTS)
    cfg = cfg or {}
    overrides = overrides or {}

    # 톤 프리셋
    tone = overrides.get("tone")
    preset = TONE_PRESETS.get(tone) if tone else None
    english = is_english_script(cfg)

    # 2026-12-13: 영어 대본 + UI 기본값(한국어 프리셋 '차분한 중저음 (기본)' + 현수)이면
    # 그 기본값은 '고르지 않은 값'이다. 이대로 두면 한국어 목소리가 영어를 읽어
    # 콩글리쉬처럼 들리므로, JSON의 영어 음성(없으면 en-US 기본)으로 자동 전환한다.
    # UI에서 영어 목소리(Brian·Ava)나 다른 프리셋을 직접 골랐다면 그 선택을 존중한다.
    auto_english = bool(
        english and preset and tone == DEFAULT_TONE
        and str(overrides.get("voice") or DEFAULT_VOICE) == DEFAULT_VOICE
    )

    if auto_english:
        opts.update(english_voice_defaults(cfg))
        # 그래도 사용자가 기본 프리셋과 다르게 움직인 슬라이더(속도·피치)는 존중한다.
        for key, preset_key in (("rate_pct", "rate"), ("pitch_hz", "pitch")):
            value = overrides.get(key)
            if value is not None and int(value) != int(preset[preset_key]):
                opts[key] = int(value)
    elif preset:
        opts["voice"] = preset["voice"]
        opts["rate_pct"] = int(preset["rate"])
        opts["pitch_hz"] = int(preset["pitch"])
    elif english:
        # 'JSON 설정 그대로'인데 JSON에 voice가 없어도 한국어 목소리로 떨어지지 않게.
        opts.update(english_voice_defaults(cfg))
    else:
        opts["voice"] = cfg.get("voice") or DEFAULT_VOICE
        opts["rate_pct"] = vt.parse_percent(cfg.get("rate"), 4)
        opts["pitch_hz"] = _parse_pitch(cfg.get("pitch"), -6)

    # 직접 조절값이 있으면 최우선 (자동 영어 전환 때는 위에서 이미 반영했다)
    if not auto_english:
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


def _parse_pitch(value, default: int) -> int:
    """'-6Hz' / '-9' / 0 → 정수 Hz(읽을 수 없으면 기본값)."""
    text = re.sub(r"[^-\d]", "", str(value if value is not None else ""))
    try:
        return int(text)
    except ValueError:
        return int(default)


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
    # 영어는 글자당 말하는 시간이 짧아 한국어 기준으로 계산하면 실제의 두 배 넘게 나온다.
    cps = vt.CHARS_PER_SECOND_EN if is_english_script(cfg or {}) else vt.CHARS_PER_SECOND_KO
    stats = vt.estimate_script(
        (cfg or {}).get("scenes") or [],
        rate_pct=int(opts.get("rate_pct", 0)),
        sentence_gap=float(opts.get("sentence_gap", 0.2)),
        scene_lead=float(opts.get("scene_lead", 0.1)),
        scene_tail=float(opts.get("scene_tail", 0.35)),
        chars_per_second=cps,
    )
    return stats


def chars_needed_for(seconds: float, rate_pct: int = 0, english: bool = False) -> int:
    """목표 길이(초)에 필요한 대략적인 글자 수 — 영어 대본은 영어 말 속도로 계산한다."""
    return vt.chars_needed_for(seconds, rate_pct,
                               vt.CHARS_PER_SECOND_EN if english else vt.CHARS_PER_SECOND_KO)


def will_be_youtube_shorts(seconds: float, width: int, height: int) -> bool:
    return vt.will_be_youtube_shorts(seconds, width, height)


def format_seconds(seconds: float) -> str:
    total = int(round(max(0.0, float(seconds))))
    return f"{total // 60}분 {total % 60:02d}초" if total >= 60 else f"{total}초"


# ── 메인 파이프라인 ────────────────────────────────────────────────────

async def build_video_bytes(cfg: dict, pixabay_key: str = "", progress=None, overrides: dict | None = None,
                           meta: dict | None = None, output_path: str | None = None,
                           pexels_key: str = "", image_paths: list[str] | None = None,
                           auto_match_images: bool = True, gemini_key: str = "",
                           mix_stock_with_images: bool = False,
                           make_subtitles: bool = True) -> bytes:
    """영상 한 편을 만든다.

    output_path를 주면 완성 파일을 그 경로로 복사하고 **빈 bytes**를 돌려준다
    (백그라운드 작업처럼 파일만 있으면 되는 경우 메모리에 MP4를 올리지 않는다).
    주지 않으면 지금까지처럼 파일 전체를 bytes로 돌려준다.

    image_paths를 주면 업로드 이미지 모드: 스톡 영상 API 키 없이 장면마다 이미지를
    Ken Burns 모션으로 움직이고, 장면 사이를 xfade로 이어 붙인다. 이미지 순서는
    auto_match_images + gemini_key가 있으면 Gemini 비전으로, 없으면 올린 순서로 배치한다.

    mix_stock_with_images=True(내 이미지 + 스톡 혼합): Gemini가 장면 내용을 읽어 이미지를
    배치하고 **다음 장면을 연상한 영어 스톡 검색어**를 뽑으면, 한 장면 안에서 내 이미지 컷과
    연상된 스톡 영상 컷을 번갈아 섞는다. 키·검색 결과가 없으면 이미지/카드로 폴백하고
    그 사실을 meta["warnings"]에 남긴다(제작은 절대 멈추지 않는다).

    make_subtitles=True(기본): 영상과 함께 `.srt` 자막을 만든다(원어는 항상, 한국어는
    대본의 ko_narration 또는 Gemini 번역으로). output_path가 있으면 그 폴더에 파일로 쓰고,
    없으면(메모리 반환) meta에 자막 내용만 담는다.
    """
    images = [str(p) for p in (image_paths or []) if p and os.path.exists(str(p))]
    use_images = bool(images)
    use_hybrid = use_images and bool(mix_stock_with_images)
    warnings: list[str] = []
    overrides = overrides or {}
    fmt = resolve_format(cfg, overrides)
    mode = fmt["mode"]
    channel_name = cfg.get("channel_name", "내 유튜브 채널")
    title = cfg.get("title", "제목")
    scenes = [sc for sc in (cfg.get("scenes") or []) if sc]
    if not scenes:
        raise ValueError("scenes가 비어 있습니다. 대본(JSON)을 확인해 주세요.")
    # 상단 배지·제목 띠는 기본으로 그리지 않는다(화면이 가려지거나 잘리는 문제 방지).
    show_top = bool(overrides.get("show_top_banner", cfg.get("show_top_banner", False)))

    opts = resolve_options(cfg, overrides)
    fps = opts["fps"]
    # 영어 대본을 (사용자가 직접 고른) 한국어 목소리로 읽게 되면 미리 알린다.
    if is_english_script(cfg) and is_korean_voice(opts.get("voice")):
        warnings.append(
            f"영어 대본인데 한국어 목소리({voice_label(opts['voice'])})로 읽었습니다. "
            "'🎙️ 음성 톤 설정'에서 영어 원어민 목소리(Andrew·Brian·Ava)를 고르면 발음이 자연스럽습니다."
        )
    W, H = fmt["width"], fmt["height"]
    orientation = "portrait" if mode == "shorts" else "landscape"
    total = len(scenes)
    rate_jitter = float(opts["rate_jitter"])

    with tempfile.TemporaryDirectory() as tmpdir:
        # ── 1) 씬별 TTS → 실측 길이 → 프레임 격자 확정 ──────────────────
        scene_audio = []   # [{"pcm", "cues":[{"text","start","end"}], "frames"}]
        for idx, sc in enumerate(scenes):
            _progress(progress, 0.03 + 0.42 * idx / total, f"장면 {idx + 1}/{total} 음성 합성 중...")
            sentences = scene_sentences(sc)
            chunks = [silence(opts["scene_lead"])]
            cues: list[dict] = []
            t = float(opts["scene_lead"])
            for si, sent in enumerate(sentences):
                if not sent.strip():
                    continue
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
                # 문장이 실제로 말해지는 구간을 초 단위로 남긴다 → 자막 1:1 동기의 근거
                span = len(data) / 2 / AUDIO_RATE
                cues.append({"text": sent, "start": round(t, 4), "end": round(t + span, 4)})
                chunks.append(data)
                t += span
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

        # ── 1-b) .srt 자막 파일: 문장별 실측 시각 그대로 + (가능하면) 한국어
        #  파일은 렌더 뒤 output_path 옆에 쓰고, 여기서는 내용만 만든다(실패해도 영상은 계속).
        subtitle_bundle: dict | None = None
        if make_subtitles:
            _progress(progress, 0.45, "자막 파일(.srt)을 만드는 중...")
            try:
                subtitle_bundle = sub.build_subtitle_bundle(
                    cfg, scene_audio, fps,
                    gemini_key=gemini_key,
                    logger=lambda msg: _progress(progress, 0.455, msg),
                )
            except Exception as exc:  # noqa: BLE001 — 자막은 영상 제작을 막지 않는다
                subtitle_bundle = None
                warnings.append(f"자막 파일(.srt)을 만들지 못했습니다: {exc}")
            if subtitle_bundle:
                warnings.extend(subtitle_bundle.get("warnings") or [])

        # ── 2) 대사 자막 블록 · 클립 확보 ────────────────────────────────
        scene_frames = [sa["frames"] for sa in scene_audio]
        segment_paths: list[str] = []
        render_image_clips = None      # xfade 실패 시 다시 그릴 때 쓴다(이미지 모드)
        use_xfade = False
        image_info: dict = {}
        clip_frames: list[int] = []

        # 2-0) 자막: 실제 대사 문장의 실측 시각 → 프레임 구간 → PNG
        _progress(progress, 0.45, "대사 자막을 문장 단위로 맞추는 중...")
        subtitle_blocks = build_subtitle_blocks(mode, scene_audio, fps, W, H)
        subtitle_count = sum(len(b) for b in subtitle_blocks)
        sub_png_cache: dict[tuple, str] = {}

        def subtitle_png(scene_i: int, block_i: int) -> str:
            key = (scene_i, block_i)
            if key not in sub_png_cache:
                path = os.path.join(tmpdir, f"sub_{scene_i}_{block_i}.png")
                render_subtitle_png(mode, subtitle_blocks[scene_i][block_i]["text"], path, W, H)
                sub_png_cache[key] = path
            return sub_png_cache[key]

        # 상단 배지·제목 띠: 기본은 그리지 않는다(켰을 때만 클립 전체에 얹는다).
        banner_png = None
        if show_top:
            banner_png = os.path.join(tmpdir, "banner.png")
            render_overlay_png(mode, channel_name, title, "", "", 0, total, banner_png,
                               transparent=True, width=W, height=H, photo=use_images,
                               show_top=True, show_heading=False, show_subtitle=False)

        def clip_overlays(scene_i: int, start_frame: int, content_frames: int,
                          rendered_frames: int) -> list[tuple]:
            """한 클립에 얹을 (자막 PNG, 시작초, 끝초) 목록 — 대사가 바뀌는 지점마다 교체."""
            layers: list[tuple] = []
            if banner_png:
                layers.append((banner_png, 0.0, None))
            wins = cue_windows(subtitle_blocks[scene_i], start_frame, content_frames, fps)
            for k, (block_i, t0, t1) in enumerate(wins):
                if k == len(wins) - 1 and int(rendered_frames) <= int(content_frames):
                    t1 = None      # 클립 끝까지 그대로(겹침 여분 프레임이 없을 때)
                layers.append((subtitle_png(scene_i, block_i), t0, t1))
            return layers

        card_png: list[str] = []       # 배경 클립이 없을 때 까는 카드 배경(한 번만 그림)

        def get_card_png() -> str:
            if not card_png:
                path = os.path.join(tmpdir, "card.png")
                render_overlay_png(mode, channel_name, title, "", "", 0, total, path,
                                   transparent=False, width=W, height=H,
                                   show_top=False, show_heading=False, show_subtitle=False)
                card_png.append(path)
            return card_png[0]

        if use_images:
            # 2-1) 이미지 ↔ 장면 매칭 (Gemini 비전 / 실패하면 올린 순서). 이미지가 남으면 모두 쓴다.
            #      혼합 모드는 같은 호출에서 '다음 장면을 연상한 영어 스톡 검색어'까지 받는다.
            _progress(progress, 0.46,
                      "장면 흐름을 읽어 이미지·스톡 영상을 계획하는 중..." if use_hybrid
                      else "이미지 순서를 장면 흐름에 맞추는 중...")
            if use_hybrid:
                match = im.suggest_hybrid_plan(
                    scenes, images,
                    gemini_key=gemini_key if auto_match_images else "",
                    log=lambda msg: _progress(progress, 0.47, msg),
                )
            else:
                match = im.match_images_to_scenes(
                    im.scene_descriptions(scenes),
                    images,
                    api_key=gemini_key if auto_match_images else "",
                    log=lambda msg: _progress(progress, 0.47, msg),
                )
            groups = [list(g) for g in (match.get("groups") or [])]
            # 혼합 모드는 '이미지가 없는 장면'이 정상이다(그 장면은 스톡 영상으로 채운다).
            groups_ok = ((len(groups) == total and any(groups)) if use_hybrid
                         else (len(groups) == total and all(groups)))
            if not groups_ok:
                # 방어: 어떤 이유로든 장면 수와 맞지 않으면 올린 이미지를 고르게 나눠 다 쓴다.
                groups = [[images[i] for i in g] for g in im.fallback_groups(total, len(images))]
                match["source"] = "fallback"
                match["message"] = "이미지 순서를 장면 수에 맞추지 못해 올린 순서대로 배치했습니다."
            scene_queries: list[list[str]] = []
            if use_hybrid:
                scene_queries = [list(q) for q in (match.get("queries") or [])]
                if len(scene_queries) != total:
                    scene_queries = im.fallback_hybrid_queries(scenes, total)

            # 렌더 전에 EXIF 회전 교정·축소(폰 사진이 누워 나오지 않게, 큰 이미지 메모리 절약)
            normalized: dict[str, str] = {}
            for idx, src in enumerate(dict.fromkeys(p for g in groups for p in g)):
                dst = os.path.join(tmpdir, f"src_{idx}.jpg")
                normalized[src] = im.normalize_image(src, dst) or src
            scene_images = [[normalized.get(p, p) for p in g] for g in groups]
            images_used = len({p for g in scene_images for p in g})

            if not auto_match_images:
                match["message"] = (
                    ("AI 연상을 껐습니다. 올린 순서와 대본 키워드로 진행했습니다." if use_hybrid
                     else "이미지 순서 자동 맞춤을 껐습니다. 올린 순서대로 배치했습니다.")
                    if match.get("source") in ("fallback", "none") else match.get("message", ""))
            if match.get("source") == "fallback" and match.get("error") not in (None, "no_input"):
                warnings.append(("AI 연상 실패: " if use_hybrid else "이미지 순서 자동 맞춤 실패: ")
                                + str(match.get("error")))
            image_info = {
                "image_mode": True,
                "image_count": len(images),
                "images_used": images_used,
                "image_source": match.get("source"),
                "image_model": match.get("model"),
                "image_note": match.get("message"),
            }
            if images_used < len(images):
                warnings.append(f"이미지 {len(images)}장 중 {images_used}장만 영상에 배치되었습니다.")

            if use_hybrid:
                # 2-2h) 혼합: 장면마다 '내 이미지 컷'과 '연상 스톡 컷'을 번갈아 배치한다.
                stock_available = bool(str(pixabay_key or "").strip() or str(pexels_key or "").strip())
                hybrid_segments = plan_hybrid_segments(
                    scene_frames,
                    [len(g) for g in scene_images],
                    [[b["start"] for b in subtitle_blocks[i]] for i in range(total)],
                    fps=fps, cut_min=opts["cut_min"], cut_max=opts["cut_max"],
                    stock_available=stock_available,
                )
                if not stock_available:
                    warnings.append(
                        "스톡 영상 API 키가 없어 내 이미지로만 만들었습니다. "
                        "Pixabay·Pexels 키를 넣으면 이미지 사이사이에 연상된 스톡 영상이 들어갑니다."
                    )

                # 스톡 클립 확보 — 장면별로 필요한 컷 수만큼, 그 장면의 연상 검색어로.
                used_ids: set = set()
                pool: list[dict] = []
                scene_clips: dict[int, list[dict]] = {}
                if stock_available:
                    for idx in range(total):
                        need = sum(1 for s in hybrid_segments
                                   if s["scene"] == idx and s["kind"] == "stock")
                        if need <= 0:
                            continue
                        longest = max(s["frames"] for s in hybrid_segments
                                      if s["scene"] == idx and s["kind"] == "stock") / float(fps)
                        queries = [q for q in (scene_queries[idx] if idx < len(scene_queries) else []) if q]
                        queries += [k for k in im.scene_keywords(scenes[idx]) if k not in queries]
                        _progress(progress, 0.47 + 0.10 * idx / total,
                                  f"장면 {idx + 1}/{total} 연상 스톡 영상 {need}컷 검색 중...")
                        clips = collect_scene_clips(
                            pixabay_key, queries, need, longest, used_ids, tmpdir, f"hy{idx}",
                            pool=pool, pexels_key=pexels_key, orientation=orientation,
                        )
                        pool.extend(c for c in clips if c["path"] not in {p["path"] for p in pool})
                        scene_clips[idx] = clips

                # 검색 결과가 없는 컷은 업로드 이미지(없으면 카드)로 안전하게 대체한다.
                missing_stock: set[int] = set()
                for seg in hybrid_segments:
                    if seg["kind"] != "stock":
                        continue
                    clips = scene_clips.get(seg["scene"]) or []
                    if clips:
                        seg["clip"] = clips[seg["stock"] % len(clips)]
                        continue
                    n_img = len(scene_images[seg["scene"]])
                    seg["kind"] = "image" if n_img else "card"
                    seg["image"] = (seg["stock"] % n_img) if n_img else None
                    missing_stock.add(seg["scene"])
                stock_segments = sum(1 for s in hybrid_segments if s["kind"] == "stock")
                if stock_available and missing_stock:
                    if stock_segments == 0:
                        warnings.append(
                            "연상 검색어로 스톡 영상을 찾지 못해 업로드 이미지로만 만들었습니다."
                        )
                    else:
                        warnings.append(
                            "일부 장면은 스톡 영상 검색 결과가 없어 이미지·카드로 대체했습니다: "
                            + ", ".join(f"{i + 1}장면" for i in sorted(missing_stock))
                        )

                cut_frames = [s["frames"] for s in hybrid_segments]
                overlap = int(round(XFADE_SECONDS * fps))
                shortest = min(cut_frames) if cut_frames else 0
                if shortest <= overlap + 2:
                    overlap = max(1, min(overlap, max(1, (shortest - 1) // 2)))
                use_xfade = vt.can_xfade(cut_frames, overlap)
                clip_frames = vt.plan_xfade(cut_frames, overlap)[0] if use_xfade else list(cut_frames)

                def render_hybrid_clips(frames_list, tag, note=""):
                    # 2026-12-14: 클립에는 자막·배너를 **얹지 않는다**(배경만).
                    # 자막은 xfade로 이어 붙인 배경 위에 전체 타임라인 기준으로 한 번만 얹는다.
                    # → 디졸브되는 0.5초 동안 앞뒤 자막이 겹쳐 보이지 않는다.
                    paths: list[str] = []
                    for j, seg in enumerate(hybrid_segments):
                        idx = seg["scene"]
                        seg_path = os.path.join(tmpdir, f"hyb_{tag}_{j}.mp4")
                        kind = seg["kind"]
                        if kind == "image":
                            imgs = scene_images[idx]
                            motion = IMAGE_MOTIONS[j % len(IMAGE_MOTIONS)]
                            render_image_segment(
                                imgs[seg["image"] % len(imgs)], [], frames_list[j], W, H, fps,
                                seg_path, motion=motion, crf=opts["crf"], preset=opts["preset"],
                            )
                            what = f"{motion} · 내 이미지"
                        elif kind == "stock":
                            clip = seg["clip"]
                            render_segment(
                                clip["path"], clip["duration"], [], frames_list[j], W, H, fps,
                                seg_path, crf=opts["crf"], preset=opts["preset"],
                            )
                            what = "연상 스톡 영상"
                        else:
                            render_segment(
                                None, 0.0, [], frames_list[j], W, H, fps, seg_path,
                                crf=opts["crf"], preset=opts["preset"], base_image=get_card_png(),
                            )
                            what = "카드 배경"
                        paths.append(seg_path)
                        _progress(
                            progress,
                            0.50 + (0.90 - 0.50) * len(paths) / max(len(hybrid_segments), 1),
                            f"장면 {idx + 1}/{total} 컷 {seg['cut'] + 1} · {what} 렌더링...{note}",
                        )
                    return paths

                rerender_clips = render_hybrid_clips
                segment_paths = render_hybrid_clips(clip_frames, "seg")
                image_info.update({
                    "hybrid_mode": True,
                    "hybrid_stock_clips": stock_segments,
                    "hybrid_stock_scenes": len({s["scene"] for s in hybrid_segments
                                                if s["kind"] == "stock"}),
                    "hybrid_images_shown": sum(1 for s in hybrid_segments if s["kind"] == "image"),
                    "hybrid_queries": scene_queries,
                    "hybrid_scene_cuts": [sum(1 for s in hybrid_segments if s["scene"] == i)
                                          for i in range(total)],
                })
            else:
                # 2-2) 장면을 이미지 장수만큼 컷으로 나누고(자막 문장 경계에 맞춤) 모든 이미지를 쓴다
                image_cuts: list[tuple] = []      # (장면 번호, 시작 프레임, 이 컷 프레임 수, 컷 번호)
                for idx in range(total):
                    cue_starts = [b["start"] for b in subtitle_blocks[idx]]
                    lens = plan_image_cuts(scene_frames[idx], len(scene_images[idx]), cue_starts, fps)
                    start = 0
                    for k, length in enumerate(lens):
                        image_cuts.append((idx, start, length, k))
                        start += length
                    if start != scene_frames[idx] and image_cuts:
                        # 안전: 합이 어긋나면 마지막 컷 길이를 보정해 총 길이를 맞춘다.
                        s0, _, _, k = image_cuts[-1]
                        image_cuts[-1] = (idx, s0, max(1, scene_frames[idx] - s0), k)

                cut_frames = [c[2] for c in image_cuts]
                overlap = int(round(XFADE_SECONDS * fps))
                shortest = min(cut_frames) if cut_frames else 0
                if shortest <= overlap + 2:
                    overlap = max(1, min(overlap, max(1, (shortest - 1) // 2)))
                use_xfade = vt.can_xfade(cut_frames, overlap)
                clip_frames = vt.plan_xfade(cut_frames, overlap)[0] if use_xfade else list(cut_frames)

                def render_image_clips(frames_list, tag, note=""):
                    # 2026-12-14: 클립은 배경(Ken Burns)만 렌더한다 — 자막은 나중에 한 번만.
                    paths: list[str] = []
                    for j, (idx, start, content, k) in enumerate(image_cuts):
                        imgs = scene_images[idx]
                        seg_path = os.path.join(tmpdir, f"img_{tag}_{j}.mp4")
                        motion = IMAGE_MOTIONS[j % len(IMAGE_MOTIONS)]
                        render_image_segment(
                            imgs[k % len(imgs)], [], frames_list[j], W, H, fps, seg_path,
                            motion=motion, crf=opts["crf"], preset=opts["preset"],
                        )
                        paths.append(seg_path)
                        _progress(
                            progress,
                            0.50 + (0.90 - 0.50) * len(paths) / max(len(image_cuts), 1),
                            f"장면 {idx + 1}/{total} 컷 {k + 1}/{len(imgs)} · {motion} 렌더링...{note}",
                        )
                    return paths

                rerender_clips = render_image_clips
                segment_paths = render_image_clips(clip_frames, "seg")
        else:
            # 2-3) 스톡 영상 모드: 씬별 컷 분할 + 클립 확보
            used_ids: set = set()
            pool: list[dict] = []
            plans = []
            for idx, (sc, sa) in enumerate(zip(scenes, scene_audio)):
                dur = sa["frames"] / fps
                cue_times = [c["start"] for c in sa["cues"]]
                cuts = vt.plan_cuts(cue_times, dur, opts["cut_min"], opts["cut_max"])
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

            # 3) 컷별 세그먼트 렌더 (배경 클립 + 대사 자막)
            cursor_frac = 0.74
            done_frames = 0
            for idx, plan in enumerate(plans):
                bounds = vt.frame_bounds(plan["cuts"], plan["frames"], fps)
                segs = vt.segment_frames(bounds)
                start = 0
                for k, frames in enumerate(segs):
                    if frames <= 0:
                        continue
                    clip = plan["clips"][k % len(plan["clips"])] if plan["clips"] else None
                    layers = clip_overlays(idx, start, frames, frames)
                    seg_path = os.path.join(tmpdir, f"seg_{idx}_{k}.mp4")
                    render_segment(
                        clip["path"] if clip else None,
                        clip["duration"] if clip else 0.0,
                        layers, frames, W, H, fps, seg_path,
                        crf=opts["crf"], preset=opts["preset"],
                        base_image=None if clip else get_card_png(),
                    )
                    segment_paths.append(seg_path)
                    start += frames
                    done_frames += frames
                    _progress(
                        progress,
                        cursor_frac + (0.96 - cursor_frac) * done_frames / max(total_frames, 1),
                        f"장면 {idx + 1} 컷 {k + 1}/{len(segs)} 렌더링...",
                    )

        if use_images:
            image_info["transitions"] = (len(segment_paths) - 1) if use_xfade else 0
            image_info["transition"] = XFADE_TRANSITION if use_xfade else None
            if not image_info.get("hybrid_mode"):
                image_info["scene_cuts"] = [len(g) for g in scene_images]

        # ── 4) 합성 ──
        # 2026-12-14: 내 이미지·혼합 모드는 ①배경만 이어 붙이고 ②자막·배너를 전체 타임라인
        # 기준으로 한 번만 얹는다. 클립마다 자막을 먼저 합성하면 xfade 디졸브되는 0.5초 동안
        # 앞 컷과 다음 컷의 자막이 반투명하게 겹쳐 두 블록이 동시에 보였다.
        final_out = os.path.join(tmpdir, "final.mp4")
        if use_images:
            bg_video = os.path.join(tmpdir, "bg.mp4")
            if use_xfade:
                _progress(progress, 0.93, "컷 전환(fade)으로 배경을 이어 붙이는 중...")
                try:
                    assemble_xfade(segment_paths, clip_frames, None, fps, bg_video,
                                   crf=opts["crf"], preset=opts["preset"], overlap_frames=overlap,
                                   workdir=tmpdir)
                except RuntimeError as exc:
                    # 이 ffmpeg이 xfade를 지원하지 않으면 겹침 없는 클립으로 다시 그려 컷으로 잇는다.
                    warnings.append(f"컷 전환을 부드럽게 잇지 못해 컷으로 이어 붙였습니다. ({exc})")
                    _progress(progress, 0.94, "전환 대신 컷으로 다시 렌더링하는 중...")
                    clip_frames = list(cut_frames)
                    segment_paths = rerender_clips(clip_frames, "cut", note=" (컷 전환)")
                    use_xfade = False
                    image_info["transitions"] = 0
                    image_info["transition"] = None
            if not use_xfade:
                _progress(progress, 0.93, "배경 컷을 이어 붙이는 중...")
                concat_video_only(segment_paths, bg_video, fps, total_frames,
                                  crf=opts["crf"], preset=opts["preset"])
            # 배경이 완성됐으면 클립은 더 필요 없다(공간·메모리 회수).
            remove_quietly(segment_paths)

            # 4-b) 자막·배너를 영상 전체 타임라인 기준으로 한 번에 얹고 음성을 먹싱한다.
            _progress(progress, 0.95, "자막을 영상 위에 한 번에 얹는 중...")
            overlay_blocks = global_subtitle_blocks(subtitle_blocks, scene_frames,
                                                   lambda si, bi: subtitle_png(si, bi))
            burn_overlays(bg_video, audio_wav, overlay_blocks, banner_png, W, H, fps,
                          final_out, total_frames=total_frames,
                          crf=opts["crf"], preset=opts["preset"], workdir=tmpdir)
            remove_quietly([bg_video])
            image_info["overlay_mode"] = "after_assembly"
        else:
            _progress(progress, 0.96, "최종 합성 중 (30fps · 오디오 동기화)...")
            concat_with_audio(segment_paths, audio_wav, final_out, fps,
                              crf=opts["crf"], preset=opts["preset"])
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
                # 2026-12-12: 상단 배지는 기본 미표시, 자막은 실제 대사 문장 단위
                "top_banner": bool(show_top),
                "subtitle_mode": "dialogue",
                "subtitle_blocks": subtitle_count,
                "voice": opts["voice"],
                "voice_label": voice_label(opts["voice"]),
                "rate_pct": int(opts["rate_pct"]),
                "pitch_hz": int(opts["pitch_hz"]),
                "script_language": "en" if is_english_script(cfg) else "ko",
            })
            if subtitle_bundle:
                meta.update({
                    "srt": True,
                    "srt_language": subtitle_bundle.get("language"),
                    "srt_cues": subtitle_bundle.get("cues"),
                    "srt_text": subtitle_bundle.get("srt_text") or "",
                    "ko_srt_text": subtitle_bundle.get("ko_srt_text") or "",
                    "ko_srt_source": subtitle_bundle.get("ko_source"),
                    "ko_srt_cues": subtitle_bundle.get("ko_cues"),
                    "ko_srt_model": subtitle_bundle.get("ko_model"),
                })
            else:
                meta["srt"] = False
            if use_images:
                meta.update(image_info)
            else:
                meta["image_mode"] = False
                meta["image_count"] = 0
                meta["image_source"] = None
            if warnings:
                meta["warnings"] = list(warnings)

        # ── 6) .srt 자막 저장: 완성 MP4와 같은 폴더에 나란히 남긴다 ─────────
        #  저장에 실패해도 영상은 그대로 내보내고, 이유만 경고로 남긴다.
        if output_path and subtitle_bundle:
            try:
                srt_paths = sub.write_srt_files(str(Path(output_path).parent),
                                                Path(output_path).stem, subtitle_bundle)
            except OSError as exc:
                srt_paths = {}
                warnings.append(f"자막 파일을 저장하지 못했습니다: {exc}")
                if meta is not None:
                    meta["warnings"] = list(warnings)
            if meta is not None and srt_paths:
                meta.update(srt_paths)
                meta["srt_name"] = os.path.basename(srt_paths.get("srt_path") or "")
                meta["ko_srt_name"] = os.path.basename(srt_paths.get("ko_srt_path") or "")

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
                     auto_match_images: bool = True, gemini_key: str = "",
                     mix_stock_with_images: bool = False,
                     make_subtitles: bool = True) -> bytes:
    """build_video_bytes의 동기 버전(스레드에서 그대로 호출 가능)."""
    return asyncio.run(
        build_video_bytes(cfg, pixabay_key, progress=progress, overrides=overrides, meta=meta,
                          output_path=output_path, pexels_key=pexels_key, image_paths=image_paths,
                          auto_match_images=auto_match_images, gemini_key=gemini_key,
                          mix_stock_with_images=mix_stock_with_images,
                          make_subtitles=make_subtitles)
    )
