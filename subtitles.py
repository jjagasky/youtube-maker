"""
자막(.srt) 생성 전용 모듈 (Streamlit · ffmpeg 의존 없음)
================================================================
2026-12-13 추가: 영상과 함께 유튜브 스튜디오에 바로 올릴 수 있는 **`.srt` 자막 파일**을 만든다.
`video_engine.py`가 문장별 TTS를 합성할 때 실제로 말하기 시작·끝난 시각(`cues`)을 초 단위로
남기므로, 그 시각을 영상 전체 타임라인(장면 오프셋 합)으로 옮겨 **대사와 1:1로 맞는** 자막을 만든다.

[한국어 자막 우선순위]
 1) 대본(JSON)의 각 장면에 `ko_narration`(또는 `ko_text` · `subtitle_ko`)이 있으면
    그 한국어 문장을 그 장면의 타임라인에 비례 배분해 한국어 .srt를 만든다(키 불필요).
 2) 대본이 영어(`"language": "en"` 또는 영어 텍스트 감지)이고 한국어 필드가 없으면
    Gemini(모델 폴백)로 문장을 한 번에 번역해 한국어 .srt를 만든다.
    키가 없거나 API·해석이 실패해도 **예외 없이** 원어 자막만 남기고 경고를 돌려준다.
 3) 원어(대본 언어) .srt는 항상 만든다. 한국어 대본이면 한국어 자막 = 원어 자막이다.

[반환 형태]
 `build_subtitle_bundle()` → {
   "entries": [...], "cues": n, "language": "ko"|"en"|"unknown",
   "srt_text": "...", "ko_srt_text": "...", "ko_source": "script"|"gemini"|"original"|None,
   "ko_model": "gemini-flash-lite-latest"|None, "ko_cues": n, "warnings": [...]
 }
 `write_srt_files(dir, stem, bundle)` → {"srt_path": "...", "ko_srt_path": "..."}
"""

from __future__ import annotations

import json
import os
import re
import time

import requests

import video_timing as vt

# Gemini — 이미지 자동 맞춤(image_matcher)과 같은 엔드포인트·모델 순서를 쓴다.
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_GEMINI_MODELS = ("gemini-flash-lite-latest", "gemini-3.5-flash-lite",
                         "gemini-flash-latest", "gemini-2.5-flash")
GEMINI_TIMEOUT = 25.0

MIN_CUE_SECONDS = 0.6        # 자막 한 줄이 화면에 머무는 최소 시간(초)
LINE_CHARS = 42              # 두 줄로 나눌 기준 글자 수(단어는 자르지 않는다)
MAX_TRANSLATE_CHARS = 4000   # 한 번에 번역 요청할 원문 길이 상한(넘으면 나눠 부른다)

# 장면 dict에서 한국어 문장을 찾는 필드(앞에 있는 것 우선)
KO_FIELDS = ("ko_narration", "ko_text", "subtitle_ko", "narration_ko", "ko_subtitle")

_LATIN_RE = re.compile(r"[A-Za-z]")
_HANGUL_RE = re.compile(r"[가-힣]")
_SAFE_NAME_RE = re.compile(r"[^\w.\-가-힣 ()\[\]]+")
_MEDIA_EXTENSIONS = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mp3", ".m4a", ".wav")


# ── SRT 타임코드 · 본문 ─────────────────────────────────────────────────

def format_timestamp(seconds: float) -> str:
    """초 → SRT 타임코드 `HH:MM:SS,mmm` (예: 61.5 → 00:01:01,500)."""
    ms = int(round(max(0.0, float(seconds or 0.0)) * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def balance_lines(text: str, max_chars: int = LINE_CHARS) -> str:
    """긴 자막 한 덩이를 가운데 가까운 공백에서 두 줄로 나눈다(단어를 자르거나 글자를 버리지 않는다)."""
    text = " ".join(str(text or "").split())
    if len(text) <= max_chars or " " not in text:
        return text
    middle = len(text) / 2.0
    spaces = [m.start() for m in re.finditer(r" ", text)]
    cut = min(spaces, key=lambda i: abs(i - middle))
    left, right = text[:cut].strip(), text[cut + 1:].strip()
    if not left or not right:
        return text
    return f"{left}\n{right}"


def build_srt(cues, min_seconds: float = MIN_CUE_SECONDS, balance: bool = True) -> str:
    """큐 목록 → `.srt` 문자열.

    cues: [{"start": 초, "end": 초, "text": "..."}] — `scene` 등 다른 키는 무시한다.
    - 번호는 1부터, 시간은 `HH:MM:SS,mmm --> HH:MM:SS,mmm`
    - 빈 문장은 건너뛰고, 앞 큐와 겹치면 시작을 앞 큐 끝으로 밀며, 너무 짧으면 최소 시간을 준다.
    - 따라서 어떤 입력이 와도 "겹치지 않고·비어 있지 않고·끝이 시작보다 뒤"인 파일이 된다.
    """
    lines: list[str] = []
    number = 0
    prev_end = -1.0
    for cue in cues or []:
        if not isinstance(cue, dict):
            continue
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        text = balance_lines(text) if balance else " ".join(text.split())
        start = max(0.0, float(cue.get("start") or 0.0))
        raw_end = cue.get("end")
        end = float(raw_end) if raw_end is not None else start + min_seconds
        if start < prev_end:
            start = prev_end                      # 앞 큐와 겹치지 않게 민다
        if end < start + min_seconds:
            end = start + min_seconds             # 너무 짧은 큐는 최소 시간 확보
        number += 1
        lines += [str(number),
                  f"{format_timestamp(start)} --> {format_timestamp(end)}",
                  text,
                  ""]
        prev_end = end
    return "\n".join(lines)


# ── 대사 시각 → 영상 전체 타임라인 ────────────────────────────────────────

def scene_entries(scene_audio, fps: int) -> list[dict]:
    """장면별 TTS 실측 큐(`cues`)를 영상 전체 시각으로 옮긴 큐 목록.

    scene_audio[i] = {"frames": ..., "cues": [{"text","start","end"}]}  (초는 장면 시작 기준)
    반환: [{"scene": i, "start": 전체 시작 초, "end": 전체 끝 초, "text": ...}]
    """
    fps = int(fps or vt.VIDEO_FPS)
    if fps <= 0:
        fps = vt.VIDEO_FPS
    entries: list[dict] = []
    offset = 0.0
    for i, sa in enumerate(scene_audio or []):
        frames = max(1, int((sa or {}).get("frames") or 1))
        span = frames / float(fps)
        for cue in (sa or {}).get("cues") or []:
            text = str(cue.get("text") or "").strip()
            if not text:
                continue
            start = max(0.0, float(cue.get("start") or 0.0))
            end = float(cue.get("end") if cue.get("end") is not None else start)
            end = min(span, max(start, end))
            entries.append({"scene": i, "start": offset + start, "end": offset + end, "text": text})
        offset += span
    return entries


# ── 언어 판별 ────────────────────────────────────────────────────────────

def detect_language(texts) -> str:
    """글자 구성을 보고 "ko" / "en" / "unknown"을 고른다(한글·영문 글자 수 비교)."""
    hangul = latin = 0
    for text in texts or []:
        hangul += len(_HANGUL_RE.findall(str(text or "")))
        latin += len(_LATIN_RE.findall(str(text or "")))
    if hangul == 0 and latin == 0:
        return "unknown"
    if hangul == 0:
        return "en"
    if latin == 0:
        return "ko"
    return "en" if latin >= hangul * 2 else "ko"


def script_language(cfg: dict, texts=None) -> str:
    """대본 언어 — JSON의 `language`/`lang`이 있으면 그것을, 없으면 대사 글자로 판별한다."""
    cfg = cfg or {}
    declared = str(cfg.get("language") or cfg.get("lang") or "").strip().lower()
    if declared:
        if declared.startswith("ko") or declared in ("korean", "한국어", "국문"):
            return "ko"
        if declared.startswith("en") or declared in ("english", "영어"):
            return "en"
    if texts is None:
        texts = [scene_narration(sc) for sc in (cfg.get("scenes") or []) if isinstance(sc, dict)]
    return detect_language(texts)


def scene_narration(scene) -> str:
    """장면에서 실제로 읽는 문장(나레이션 우선, 없으면 자막)."""
    if not isinstance(scene, dict):
        return ""
    return str(scene.get("narration") or scene.get("subtitle") or "").strip()


def scene_korean_text(scene) -> str:
    """장면의 한국어 문장(ko_narration / ko_text / subtitle_ko …). 없으면 빈 문자열."""
    if not isinstance(scene, dict):
        return ""
    for key in KO_FIELDS:
        value = scene.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (list, tuple)):
            joined = " ".join(str(v).strip() for v in value if str(v).strip())
            if joined:
                return joined
    return ""


# ── 한국어 문장 나누기 ───────────────────────────────────────────────────

def _group_sentences(sentences: list[str], n: int) -> list[str]:
    """문장 목록을 글자 수가 비슷한 n묶음으로 합친다(문장은 자르지 않는다)."""
    n = max(1, min(int(n), len(sentences)))
    if n == 1:
        return [" ".join(sentences)]
    total = max(1, sum(len(s) for s in sentences))
    out: list[str] = []
    current: list[str] = []
    acc = 0
    for i, sentence in enumerate(sentences):
        current.append(sentence)
        acc += len(sentence)
        left = len(sentences) - i - 1
        groups_needed = n - len(out) - 1
        boundary = total * (len(out) + 1) / float(n)
        if len(out) < n - 1 and (acc >= boundary or left <= groups_needed):
            out.append(" ".join(current))
            current = []
    if current:
        out.append(" ".join(current))
    return out or [" ".join(sentences)]


def _split_at_space_targets(text: str, n: int) -> list[str]:
    """공백 위치를 기준으로 글자 수를 비슷하게 n토막 낸다(단어를 되도록 자르지 않는다)."""
    n = max(1, int(n))
    if n == 1 or not text:
        return [text] if text else []
    total = len(text)
    out: list[str] = []
    start = 0
    for k in range(1, n):
        target = int(round(total * k / float(n)))
        cut = text.find(" ", max(start + 1, target))
        if cut <= start:
            cut = text.find(" ", target + 1)
        if cut <= start:
            cut = max(start + 1, target)
        out.append(text[start:cut].strip())
        start = cut + 1 if cut < total and text[cut] == " " else cut
    out.append(text[start:].strip())
    return [part for part in out if part] or [text]


def split_for_slots(text: str, slots: int) -> list[str]:
    """한국어 한 덩이를 장면의 큐 수(slots)에 맞춰 나눈다.

    문장이 큐 수 이상이면 문장 단위로 묶고(문장을 자르지 않음), 적으면 공백 기준으로 나눈다.
    """
    text = " ".join(str(text or "").split())
    slots = int(slots or 0)
    if slots <= 0 or not text:
        return []
    if slots == 1:
        return [text]
    sentences = [s.strip() for s in vt.split_sentences(text) if s.strip()]
    if len(sentences) >= slots:
        return _group_sentences(sentences, slots)
    return _split_at_space_targets(text, slots)


def korean_entries_from_script(scenes, entries) -> tuple[list[dict], list[int]]:
    """장면별 한국어 문장 → 한국어 큐 목록(그 장면 원어 큐들의 시각 범위에 비례 배분).

    반환: (한국어 큐 목록, 한국어 문장이 없어 원문을 넣은 장면 번호 목록)
    """
    scenes = list(scenes or [])
    by_scene: dict[int, list[dict]] = {}
    for entry in entries or []:
        by_scene.setdefault(int(entry.get("scene") or 0), []).append(entry)

    out: list[dict] = []
    missing: list[int] = []
    for idx in sorted(by_scene):
        cues = by_scene[idx]
        korean = scene_korean_text(scenes[idx]) if idx < len(scenes) else ""
        if not korean:
            missing.append(idx)
            out.extend({"scene": idx, "start": c["start"], "end": c["end"], "text": c["text"]}
                       for c in cues)
            continue
        parts = split_for_slots(korean, len(cues)) or [korean]
        total_chars = max(1, sum(len(p) for p in parts))
        start = float(cues[0]["start"])
        end = float(cues[-1]["end"])
        if end <= start:
            end = start + MIN_CUE_SECONDS
        span = end - start
        cursor = start
        for k, part in enumerate(parts):
            share = span * (len(part) / float(total_chars))
            piece_end = end if k == len(parts) - 1 else min(end, cursor + share)
            out.append({"scene": idx, "start": cursor, "end": piece_end, "text": part})
            cursor = piece_end
    return out, missing


# ── Gemini 번역 ─────────────────────────────────────────────────────────

TRANSLATE_PROMPT = """너는 유튜브 자막 번역가다. 아래 영어 자막 문장들을 자연스러운 한국어로 번역해라.

규칙
- 문장을 빠짐없이, 같은 순서로, 같은 개수로 번역한다. 문장을 합치거나 나누지 않는다.
- 말투는 차분한 해요체(~해요, ~습니다)로 하고, 자막이라 짧고 읽기 쉽게 쓴다.
- 사람 이름·지명·작품명 같은 고유명사는 널리 쓰이는 표기로 옮긴다.
- 번호·따옴표·설명을 붙이지 말고, 번역문만 담은 JSON 문자열 배열 하나만 출력한다.
  예: ["첫 번째 문장", "두 번째 문장"]

입력(JSON 배열)
{lines}"""


def _default_models() -> tuple:
    """image_matcher와 같은 모델 순서를 쓴다(단종 대비 폴백)."""
    try:
        import image_matcher as im

        models = tuple(getattr(im, "GEMINI_MODELS", ()) or ())
        if models:
            return models
    except Exception:  # noqa: BLE001 — 이미지 모듈이 없어도 번역은 되어야 한다
        pass
    return DEFAULT_GEMINI_MODELS


def _extract_text(payload: dict) -> str:
    """generateContent 응답 → 텍스트(후보 없음·차단은 예외)."""
    candidates = (payload or {}).get("candidates") or []
    if not candidates:
        feedback = (payload or {}).get("promptFeedback") or {}
        reason = feedback.get("blockReason") or ""
        raise ValueError("Gemini가 응답을 만들지 않았습니다" + (f" ({reason})" if reason else ""))
    parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
    if not text:
        finish = (candidates[0] or {}).get("finishReason") or ""
        raise ValueError("Gemini 응답이 비어 있습니다" + (f" ({finish})" if finish else ""))
    return text


def parse_translations(text: str, expected: int) -> list[str] | None:
    """모델 응답 → 번역문 목록. 개수가 맞지 않거나 해석할 수 없으면 None."""
    expected = int(expected or 0)
    if expected <= 0:
        return None
    cleaned = re.sub(r"```[a-zA-Z]*", "", str(text or "")).replace("```", "").strip()
    candidates: list = [cleaned]
    start, end = cleaned.find("["), cleaned.rfind("]")
    if 0 <= start < end:
        candidates.append(cleaned[start:end + 1])
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if 0 <= start < end:
        candidates.append(cleaned[start:end + 1])

    for chunk in candidates:
        try:
            data = json.loads(chunk)
        except (ValueError, TypeError):
            continue
        values = _translation_values(data)
        if values is None or len(values) != expected:
            continue
        if all(str(v).strip() for v in values):
            return [str(v).strip() for v in values]
    return None


def _translation_values(data) -> list | None:
    """JSON → 번역문 순서 목록(배열·{"translations": [...]}·{"1": "..."} 모두 허용)."""
    if isinstance(data, list):
        return [_line_text(item) for item in data]
    if isinstance(data, dict):
        for key in ("translations", "lines", "subtitles", "results", "korean", "ko"):
            value = data.get(key)
            if isinstance(value, list):
                return [_line_text(item) for item in value]
        keyed = [(k, v) for k, v in data.items() if str(k).strip().isdigit()]
        if keyed:
            keyed.sort(key=lambda kv: int(str(kv[0]).strip()))
            return [_line_text(v) for _k, v in keyed]
    return None


def _line_text(item) -> str:
    """번역 배열의 한 항목 → 문자열(모델이 {"ko": ...} 같은 객체로 줄 때도 받아 준다)."""
    if isinstance(item, (str, int, float)):
        return str(item)
    if isinstance(item, dict):
        for key in ("ko", "korean", "translation", "text", "value", "line"):
            if isinstance(item.get(key), str):
                return item[key]
        for value in item.values():
            if isinstance(value, str):
                return value
    return ""


def _error_detail(resp) -> str:
    """API 오류 응답에서 사람이 읽을 한 줄(키는 담지 않는다)."""
    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            message = str(err.get("message") or "").strip()
            if message:
                return message[:200]
    return str(getattr(resp, "text", "") or "")[:200]


def _request_once(model: str, api_key: str, prompt: str, post, timeout: float) -> str:
    """한 모델에 번역을 요청하고 응답 텍스트를 돌려준다(HTTP 200이 아니면 예외)."""
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json",
                             "maxOutputTokens": 8192},
    }
    try:
        resp = post(GEMINI_ENDPOINT.format(model=model),
                    headers={"x-goog-api-key": str(api_key).strip(),
                             "Content-Type": "application/json"},
                    json=body, timeout=timeout)
    except TypeError:
        # 테스트용 가짜 post(timeout 미지원) 대응
        resp = post(GEMINI_ENDPOINT.format(model=model),
                    headers={"x-goog-api-key": str(api_key).strip()}, json=body)
    status = int(getattr(resp, "status_code", 0) or 0)
    if status != 200:
        detail = _error_detail(resp)
        raise RuntimeError(f"{model} HTTP {status}" + (f": {detail}" if detail else ""))
    return _extract_text(resp.json())


def translate_cues(texts, api_key: str, post=None, models=None, timeout: float = GEMINI_TIMEOUT,
                   logger=None) -> tuple[list[str] | None, str]:
    """영어 자막 문장들을 Gemini로 한 번에 한국어로 번역한다.

    반환: (번역문 목록 | None, 사용한 모델명 또는 실패 사유)
    - 키가 없거나, 모든 모델이 실패하거나, 응답 개수가 원문과 다르면 (None, 사유)를 돌려준다.
    - 예외를 밖으로 던지지 않는다(자막이 없더라도 영상 제작은 계속돼야 한다).
    """
    texts = [str(t or "").strip() for t in (texts or [])]
    if not api_key:
        return None, "no_key"
    if not any(texts) or any(not t for t in texts):
        # 빈 문장이 섞이면 번역 대신 원문을 유지하도록 실패로 본다(개수 어긋남 방지).
        return None, "empty_text"
    post = post or requests.post
    logger = logger or (lambda _msg: None)

    out: list[str] = []
    chunk: list[str] = []
    chunk_chars = 0
    chunks: list[list[str]] = []
    for text in texts:
        if chunk and chunk_chars + len(text) > MAX_TRANSLATE_CHARS:
            chunks.append(chunk)
            chunk, chunk_chars = [], 0
        chunk.append(text)
        chunk_chars += len(text)
    if chunk:
        chunks.append(chunk)

    used_model = ""
    last_error = "번역에 실패했습니다"
    for part in chunks:
        prompt = TRANSLATE_PROMPT.format(
            lines=json.dumps(part, ensure_ascii=False, indent=1))
        translated = None
        for model in (models or _default_models()):
            for attempt in (1, 2):
                try:
                    answer = _request_once(model, api_key, prompt, post, timeout)
                except Exception as exc:  # noqa: BLE001 — 네트워크·HTTP·빈 응답 모두 폴백
                    last_error = str(exc) or type(exc).__name__
                    if "429" in last_error or " 500" in last_error or "503" in last_error:
                        if attempt == 1:
                            try:
                                time.sleep(0.6)
                            except Exception:  # noqa: BLE001
                                pass
                            continue
                    break
                parsed = parse_translations(answer, len(part))
                if parsed:
                    translated = parsed
                    used_model = model
                    break
                last_error = f"{model} 응답을 번역문으로 해석하지 못했습니다"
                break
            if translated:
                break
        if not translated:
            logger(f"한국어 자막 번역 실패: {last_error}")
            return None, last_error
        out.extend(translated)
    return out, used_model


# ── 묶음 만들기 · 파일 쓰기 ──────────────────────────────────────────────

def build_subtitle_bundle(cfg: dict, scene_audio, fps: int, translate: bool = True,
                          gemini_key: str = "", post=None, logger=None) -> dict:
    """영상 하나의 자막 묶음(원어 .srt + 가능하면 한국어 .srt)을 만든다.

    cfg: 대본(JSON) — 장면별 `ko_narration` 등과 `language`를 읽는다.
    scene_audio: video_engine이 만든 장면별 실측 큐.
    translate: Gemini 번역을 시도할지(키가 없으면 시도하지 않는다).
    """
    cfg = cfg or {}
    logger = logger or (lambda _msg: None)
    scenes = [sc for sc in (cfg.get("scenes") or []) if sc]
    entries = scene_entries(scene_audio, fps)
    bundle: dict = {"entries": entries, "cues": len(entries), "language": "unknown",
                    "srt_text": "", "ko_srt_text": "", "ko_source": None,
                    "ko_model": None, "ko_cues": 0, "warnings": []}
    if not entries:
        bundle["warnings"].append("자막으로 만들 대사가 없어 .srt 파일을 만들지 못했습니다.")
        return bundle

    language = script_language(cfg, [e["text"] for e in entries])
    bundle["language"] = language
    bundle["srt_text"] = build_srt([{"start": e["start"], "end": e["end"], "text": e["text"]}
                                   for e in entries])

    if any(scene_korean_text(sc) for sc in scenes):
        ko_entries, missing = korean_entries_from_script(scenes, entries)
        bundle["ko_srt_text"] = build_srt(ko_entries)
        bundle["ko_source"] = "script"
        bundle["ko_cues"] = len(ko_entries)
        if missing:
            bundle["warnings"].append(
                f"{len(missing)}개 장면에 한국어 문장(ko_narration)이 없어 그 장면은 원문을 넣었습니다.")
    elif language == "ko":
        # 한국어 대본이면 원어 자막이 곧 한국어 자막이다(파일은 하나만 만든다).
        bundle["ko_srt_text"] = bundle["srt_text"]
        bundle["ko_source"] = "original"
        bundle["ko_cues"] = len(entries)
    elif language != "en":
        bundle["warnings"].append("대본 언어를 알아보지 못해 원어 자막만 만들었습니다.")
    elif not translate:
        bundle["warnings"].append("한국어 자막 번역을 껐습니다.")
    elif not str(gemini_key or "").strip():
        bundle["warnings"].append(
            "영어 대본의 한국어 자막을 만들려면 GEMINI_API_KEY가 필요합니다. "
            "원어 자막만 만들었습니다(대본 장면에 ko_narration을 넣어도 됩니다).")
    else:
        logger("영어 대사를 한국어 자막으로 번역하는 중...")
        translated, model = translate_cues([e["text"] for e in entries], gemini_key,
                                          post=post, logger=logger)
        if translated:
            bundle["ko_srt_text"] = build_srt(
                [{"start": e["start"], "end": e["end"], "text": t}
                 for e, t in zip(entries, translated)])
            bundle["ko_source"] = "gemini"
            bundle["ko_model"] = model
            bundle["ko_cues"] = len(translated)
        else:
            bundle["warnings"].append(
                f"한국어 자막 번역에 실패해 원어 자막만 만들었습니다. ({model})")
    return bundle


def safe_srt_stem(stem: str | None, fallback: str = "subtitles") -> str:
    """영상 파일 이름에서 확장자를 떼고 파일명으로 안전한 글자만 남긴다."""
    raw = str(stem or "").strip().replace("\\", "/").split("/")[-1]
    lowered = raw.lower()
    for ext in _MEDIA_EXTENSIONS:
        if lowered.endswith(ext):
            raw = raw[: -len(ext)]
            break
    raw = _SAFE_NAME_RE.sub("_", raw).strip(" ._")
    return (raw or fallback)[:100]


def srt_download_names(output_name: str | None, meta: dict) -> dict:
    """완성 카드의 .srt 다운로드 파일 이름 → {"ko": ..., "original": ...}.

    엔진이 meta에 남긴 실제 파일 이름(`ko_srt_name` · `srt_name`)을 먼저 쓰고,
    없으면 영상 파일 이름에서 만든다(한국어 대본이면 `영상.srt` 하나뿐이다).
    """
    meta = meta or {}
    stem = safe_srt_stem(os.path.splitext(str(output_name or "video.mp4"))[0], "video")
    language = str(meta.get("srt_language") or "")
    ko_name = str(meta.get("ko_srt_name") or "").strip()
    if not ko_name:
        ko_name = f"{stem}.srt" if language == "ko" else f"{stem}.ko.srt"
    original = str(meta.get("srt_name") or "").strip() or f"{stem}.srt"
    return {"ko": ko_name, "original": original}


def write_srt_files(directory: str, stem: str | None, bundle: dict,
                    encoding: str = "utf-8") -> dict:
    """자막 묶음을 파일로 저장한다 → {"srt_path": ..., "ko_srt_path": ...}.

    한국어 자막이 원어 자막과 같으면(한국어 대본) 파일을 하나만 만든다.
    영상 파일과 같은 이름을 써서(`영상.mp4` → `영상.srt` / `영상.ko.srt`) 유튜브에 올릴 때 짝이 맞는다.
    """
    out: dict = {}
    srt_text = str((bundle or {}).get("srt_text") or "")
    ko_text = str((bundle or {}).get("ko_srt_text") or "")
    if not srt_text and not ko_text:
        return out
    os.makedirs(directory, exist_ok=True)
    name = safe_srt_stem(stem)
    if srt_text:
        path = os.path.join(directory, f"{name}.srt")
        with open(path, "w", encoding=encoding, newline="\n") as f:
            f.write(srt_text if srt_text.endswith("\n") else srt_text + "\n")
        out["srt_path"] = path
    if ko_text and ko_text != srt_text:
        path = os.path.join(directory, f"{name}.ko.srt")
        with open(path, "w", encoding=encoding, newline="\n") as f:
            f.write(ko_text if ko_text.endswith("\n") else ko_text + "\n")
        out["ko_srt_path"] = path
    return out
