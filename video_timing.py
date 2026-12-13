"""
영상 타이밍 계산 전용 모듈 (ffmpeg · streamlit 의존 없음).

영상 싱크 버그의 핵심은 "씬 길이를 실제 TTS 오디오 길이에 맞추는 계산"이
없었다는 점이므로, 그 계산을 전부 여기로 모아 단위 테스트가 가능하게 했다.

규칙
- 오디오는 24,000Hz 모노 PCM, 영상은 30fps CFR.
- 24000 / 30 = 800 → 1프레임 = 정확히 800샘플. 그래서 (프레임 수 × 800)샘플로
  오디오를 자르거나 무음으로 채우면 오디오 총 길이와 비디오 총 길이가
  샘플 단위로 정확히 일치한다.
"""

from __future__ import annotations

import math
import re

AUDIO_RATE = 24_000
VIDEO_FPS = 30
SAMPLES_PER_FRAME = AUDIO_RATE // VIDEO_FPS  # 800

# 문장 끝 부호
_END_RE = re.compile(r"(?<=[.!?。？！…])\s+|\n+")
_SENT_END_ONLY = re.compile(r"[.!?。？！…]$")


def split_sentences(text: str) -> list[str]:
    """내레이션을 문장 단위로 나눈다(호흡 간격·컷 전환의 기준점)."""
    text = (text or "").strip()
    if not text:
        return []
    parts = [p.strip() for p in _END_RE.split(text)]
    out = []
    for p in parts:
        if not p:
            continue
        # 너무 긴 문장(쉼표만 있는 경우)은 쉼표 기준으로 한 번 더 나눈다.
        if len(p) > 120:
            sub = [s.strip() for s in re.split(r"(?<=[,、])\s+", p) if s.strip()]
            out.extend(sub)
        else:
            out.append(p)
    return out or [text]


def is_exclaiming(sentence: str) -> bool:
    return bool(_SENT_END_ONLY.search((sentence or "").strip()))


def plan_fill(src_dur: float, target: float, max_loops: int = 12) -> tuple[float, float]:
    """배경 클립을 target 길이만큼 '빈틈없이' 채우는 방법을 계산한다.

    반환: (src_len, speed)
      - src_len: 원본 클립에서 사용할 길이(초). 필요하면 여러 번 반복 재생.
      - speed: setpts 배속 계수. 영상 길이 = src_len * speed = target.

    규칙
      - 원본이 충분히 길면 그냥 target만큼 잘라 쓴다(speed=1).
      - 짧으면 정수 회 반복해서 채우고, 남는 차이는 0.67~1.5배 사이의
        완만한 배속으로 흡수한다. → 마지막 프레임에서 멈추는(프리즈) 일이 없다.
    """
    target = max(float(target), 1.0 / VIDEO_FPS)
    if not src_dur or src_dur <= 0.1:
        # 길이를 알 수 없는 클립은 반복 재생으로 채운다.
        return target, 1.0
    if src_dur >= target:
        return target, 1.0
    loops = max(1, int(round(target / src_dur)))
    loops = min(loops, max_loops)
    src_len = loops * src_dur
    speed = target / src_len
    return src_len, speed


def quantize_frames(seconds: float, fps: int = VIDEO_FPS) -> int:
    """초 → 프레임 수(최소 1프레임)."""
    return max(1, int(round(max(0.0, float(seconds)) * fps)))


def samples_for_frames(frames: int, rate: int = AUDIO_RATE, fps: int = VIDEO_FPS) -> int:
    """프레임 수에 정확히 대응하는 오디오 샘플 수."""
    return int(round(frames * rate / fps))


def plan_cuts(
    cue_times: list[float],
    total: float,
    min_cut: float = 2.2,
    max_cut: float = 4.5,
) -> list[tuple[float, float]]:
    """한 씬(STEP) 안에서 컷을 나눌 구간 목록을 만든다.

    cue_times: 문장이 시작하는 시각들(씬 기준 초). 컷은 가능한 문장 경계에 맞춘다.
    한 구간이 max_cut보다 길면 같은 간격으로 쪼개고, min_cut보다 짧으면 이웃과 합친다.
    반환 구간은 연속이며 합이 total과 같다.
    """
    total = max(float(total), 1.0 / VIDEO_FPS)
    bounds = [0.0]
    for t in sorted(float(c) for c in cue_times if c is not None):
        if 0.0 < t < total - 1e-6 and t - bounds[-1] > 1e-6:
            bounds.append(t)
    bounds.append(total)

    # 1단계: 문장 구간을 max_cut 이하로 등분
    segs: list[list[float]] = []
    for a, b in zip(bounds, bounds[1:]):
        span = b - a
        if span <= 1e-6:
            continue
        n = max(1, int(math.ceil(span / max_cut - 1e-9)))
        step = span / n
        for i in range(n):
            segs.append([a + i * step, a + (i + 1) * step])
    if not segs:
        segs = [[0.0, total]]

    # 2단계: 너무 짧은 컷은 이웃과 합치기
    changed = True
    while changed and len(segs) > 1:
        changed = False
        i = 0
        while i < len(segs):
            dur = segs[i][1] - segs[i][0]
            # 한 구간만 남았으면 더 합칠 이웃이 없다(짧은 한 장면 영상에서 인덱스 오류 방지).
            if dur < min_cut and len(segs) > 1:
                if i == 0:
                    j = 1
                elif i == len(segs) - 1:
                    j = i - 1
                else:
                    left = segs[i][0] - segs[i - 1][0]
                    right = segs[i + 1][1] - segs[i][1]
                    j = i - 1 if left <= right else i + 1
                lo, hi = min(i, j), max(i, j)
                merged = [segs[lo][0], segs[hi][1]]
                if merged[1] - merged[0] <= max_cut * 1.5:
                    segs[lo : hi + 1] = [merged]
                    changed = True
                    continue
            i += 1

    # 3단계: 부동소수 오차 정리(연속성·총합 보장)
    out: list[tuple[float, float]] = []
    cursor = 0.0
    for k, (_s, e) in enumerate(segs):
        end = total if k == len(segs) - 1 else e
        if end - cursor <= 1e-6:
            continue
        out.append((round(cursor, 4), round(end, 4)))
        cursor = end
    if out:
        out[-1] = (out[-1][0], round(total, 4))
    return out


def frame_bounds(cuts: list[tuple[float, float]], total_frames: int, fps: int = VIDEO_FPS) -> list[int]:
    """컷 구간 → 누적 프레임 경계. 마지막 경계는 total_frames로 강제 → 합이 정확히 일치."""
    bounds = [0]
    for _s, e in cuts[:-1]:
        f = int(round(e * fps))
        f = max(bounds[-1] + 1, min(total_frames - 1, f))
        bounds.append(f)
    bounds.append(total_frames)
    # 단조 증가 보정
    for i in range(1, len(bounds)):
        if bounds[i] <= bounds[i - 1]:
            bounds[i] = bounds[i - 1] + 1
    if bounds[-1] < total_frames:
        bounds[-1] = total_frames
    return bounds


def segment_frames(bounds: list[int]) -> list[int]:
    return [b - a for a, b in zip(bounds, bounds[1:])]


# ── 장면 전환(xfade) 겹침 계산 ──────────────────────────────────────────
# 업로드 이미지로 만들 때 장면 사이를 부드럽게 잇는다. xfade는 앞 클립의 끝 D초와
# 뒤 클립의 앞 D초를 겹쳐 그리므로, 겹친 만큼 뒤 클립을 D프레임 더 길게 만들어 두면
# **최종 영상 길이 = Σ장면 프레임 수 = 음성 길이**가 정확히 맞는다. 그 겹침 구간은
# 앞 장면 내레이션이 끝나기 D초 전에 시작되어, 새 장면 내레이션이 시작되는 순간
# 화면 전환이 막 끝난다(말과 그림이 어긋나지 않는다).

def can_xfade(scene_frames: list[int], overlap_frames: int) -> bool:
    """모든 장면이 겹침 구간보다 충분히 길어야 xfade를 안전하게 쓸 수 있다."""
    if len(scene_frames) < 2 or overlap_frames <= 0:
        return False
    return all(int(f) > int(overlap_frames) + 2 for f in scene_frames)


def plan_xfade(scene_frames: list[int], overlap_frames: int) -> tuple[list[int], list[int]]:
    """장면 프레임 목록 → (클립 프레임 목록, 전환 시작 프레임 목록).

    클립 0은 장면 길이 그대로, 클립 i(>=1)는 겹침(overlap_frames)만큼 더 길게 만든다.
    전환 j(클립 j-1 → j)의 시작 시각 = (앞선 클립 프레임 합) - (j+1) * 겹침.
    출력 총 프레임 = Σ클립 - (n-1)*겹침 = Σ장면 프레임.
    """
    scene_frames = [max(1, int(f)) for f in scene_frames]
    overlap = max(0, int(overlap_frames))
    if len(scene_frames) <= 1 or overlap == 0:
        return list(scene_frames), []

    clips = [scene_frames[0]] + [f + overlap for f in scene_frames[1:]]
    offsets: list[int] = []
    acc = 0
    for j in range(len(scene_frames) - 1):
        acc += clips[j]
        offsets.append(acc - (j + 1) * overlap)
    return clips, offsets


# ── 길이 추정 · 유튜브 분류 판정 ─────────────────────────────────────────

# 유튜브는 '3분 이하 + 세로/정사각' 영상을 업로드 경로와 무관하게 쇼츠로 분류한다.
YOUTUBE_SHORTS_MAX_SECONDS = 180.0

# 한국어 TTS 실측 근사값(ko-KR-HyunsuMultilingualNeural, rate +0% 기준).
# rate +4%에서 65자 → 9.10초(7.14자/초)로 측정되어 그 역수를 기본값으로 둔다.
CHARS_PER_SECOND_KO = 6.7
# 영어 TTS 실측 근사값(en-US-AndrewNeural, rate +0%, 2026-12-13 측정):
# 596자 → 33.86초 ≈ 17.6자/초. 영어는 같은 글자 수라도 한국어보다 훨씬 빨리 지나가므로
# 영어 대본은 이 값으로 길이를 추정해야 미리보기가 실제와 맞는다.
CHARS_PER_SECOND_EN = 17.6


def estimate_speech_seconds(text: str, rate_pct: int = 0, chars_per_second: float = CHARS_PER_SECOND_KO) -> float:
    """문장 하나를 읽는 데 걸리는 시간을 글자 수로 추정한다(대본 분량 미리보기용)."""
    chars = len((text or "").strip())
    if chars == 0:
        return 0.0
    cps = max(1.0, float(chars_per_second) * (1.0 + float(rate_pct) / 100.0))
    return chars / cps


def estimate_script(scenes, rate_pct: int = 0, sentence_gap: float = 0.2,
                    scene_lead: float = 0.1, scene_tail: float = 0.35,
                    chars_per_second: float = CHARS_PER_SECOND_KO) -> dict:
    """대본 전체의 글자 수·문장 수·예상 길이(초)를 계산한다.

    실제 길이는 TTS 합성 뒤 실측값으로 정해지지만, 생성 전에 '3분을 넘는지'를
    확인할 수 있도록 같은 규칙(문장 단위 + 호흡 + 씬 앞뒤 여유)으로 미리 계산한다.
    """
    chars = 0
    sentence_count = 0
    seconds = 0.0
    for sc in scenes or []:
        if not sc:
            continue
        text = (sc.get("narration") or sc.get("subtitle") or "").strip()
        sents = split_sentences(text) or [text]
        sents = [s for s in sents if s.strip()]
        chars += len(text)
        sentence_count += len(sents)
        seconds += scene_lead + scene_tail
        for sent in sents:
            seconds += estimate_speech_seconds(sent, rate_pct, chars_per_second)
        if len(sents) > 1:
            seconds += sentence_gap * (len(sents) - 1)
    return {
        "chars": chars,
        "sentences": sentence_count,
        "scenes": len([s for s in (scenes or []) if s]),
        "seconds": round(seconds, 2),
    }


def chars_needed_for(seconds: float, rate_pct: int = 0, chars_per_second: float = CHARS_PER_SECOND_KO) -> int:
    """목표 길이(초)에 필요한 대략적인 글자 수(문장 사이 호흡은 제외한 하한)."""
    cps = max(1.0, float(chars_per_second) * (1.0 + float(rate_pct) / 100.0))
    return int(round(max(0.0, float(seconds)) * cps))


def will_be_youtube_shorts(seconds: float, width: int, height: int,
                           limit: float = YOUTUBE_SHORTS_MAX_SECONDS,
                           margin: float = 2.0) -> bool:
    """유튜브가 이 파일을 쇼츠로 분류할지 판정한다(세로/정사각 + 3분 이하).

    업로드할 때 '동영상' 메뉴를 골라도, 세로(9:16)·정사각(1:1) 비율에 길이가
    약 180초 이하이면 유튜브가 자동으로 쇼츠로 돌린다. 가로(16:9)는 해당 없음.
    실제로 180.01초짜리 파일이 쇼츠로 분류된 사례가 있어 2초 여유(margin)를 두고
    '위험'으로 본다 — 3분 5초 이상으로 만드는 것을 권장하는 이유다.
    """
    vertical_or_square = float(height) >= float(width)
    return bool(vertical_or_square) and float(seconds) <= float(limit) + float(margin)


def parse_percent(value, default: int = 0) -> int:
    """'+8%' / '-3%' / 8 → 정수 퍼센트."""
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return int(round(value))
    m = re.search(r"([+-]?\d+(?:\.\d+)?)", str(value))
    return int(round(float(m.group(1)))) if m else default


def format_percent(pct: int) -> str:
    pct = int(round(pct))
    return f"{pct:+d}%"
