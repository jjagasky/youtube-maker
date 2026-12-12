"""
Gemini 비전 AI로 '올린 이미지'를 대본의 장면 순서에 맞춰 배치한다 (Streamlit · ffmpeg 비의존)
=================================================================================
2026-12-11 추가: 유튜브메이커에 이미지 여러 장 업로드 기능을 넣으면서,
사용자가 이미지를 뒤죽박죽 올려도 대본 흐름에 맞는 장면에 자동으로 배치한다.

[동작]
 - 이미지를 최대 512px JPEG 썸네일로 줄여 base64(inline_data)로 만들어 Gemini REST API
   (`generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`)로 보낸다.
   무거운 SDK(google-generativeai)는 쓰지 않고 `requests`만 쓴다.
 - 장면 설명(제목/자막/내레이션/키워드)과 이미지를 함께 보내 "장면 순서대로 이미지 번호를
   나열한 JSON 정수 배열"을 받는다. 예: [3, 0, 2, 1]
 - 이미지가 장면보다 적으면 같은 이미지를 여러 장면에 다시 써도 되고(순환),
   많으면 장면에 가장 잘 맞는 것만 고르고 남는 이미지는 쓰지 않는다.
 - 키가 없거나 / API 오류 / 타임아웃 / 응답 파싱 실패 시 **절대 예외를 던지지 않고**
   올린 순서대로 배치한 결과(fallback)를 돌려준다. 사유는 message·error에 담는다.

[반환]
 match_images_to_scenes(...) ->
   {
     "assignments": [장면마다 쓸 이미지 경로],   # 길이 == 장면 수
     "mapping":     [장면마다 쓸 이미지 인덱스], # "images" 기준
     "images":      [실제로 쓴 이미지 경로],     # mapping의 기준 목록
     "source":      "ai" | "ai_repaired" | "fallback" | "none",
     "message":     화면에 그대로 보여 줄 한국어 안내,
     "error":       실패 사유(없으면 None),
     "model":       실제로 응답한 모델 이름(없으면 None),
   }
"""

from __future__ import annotations

import base64
import io
import json
import re
import time

import requests
from PIL import Image, ImageOps

# 우선 시도할 모델(앞에서부터). 모델은 수시로 단종되므로(2026-12-11 확인: gemini-2.0-flash·
# gemini-2.5-flash는 'no longer available to new users' 404) 별칭(flash-latest)을 먼저 쓰고
# 뒤에 구체적인 모델을 둔다. 앞 모델이 404·오류면 자동으로 다음 모델로 넘어간다.
GEMINI_MODELS = ("gemini-flash-lite-latest", "gemini-3.5-flash-lite",
                 "gemini-flash-latest", "gemini-2.5-flash")
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

THUMB_MAX_SIDE = 512      # Gemini에 보낼 썸네일 긴 변(px)
THUMB_QUALITY = 78        # JPEG 품질
MAX_IMAGES = 30           # 한 번에 분석할 이미지 수 상한(요청 크기·시간 보호)
DEFAULT_TIMEOUT = 90      # 초


class ImageMatchError(RuntimeError):
    """Gemini 호출·응답 처리 실패. 호출부(엔진)에는 예외로 올리지 않고 폴백 사유로만 쓴다."""


# ── 이미지 → 썸네일 JPEG ─────────────────────────────────────────────────

def thumb_jpeg_bytes(source, max_side: int = THUMB_MAX_SIDE, quality: int = THUMB_QUALITY) -> bytes | None:
    """경로 / bytes / PIL.Image → 긴 변 max_side 이하 JPEG 바이트. 읽을 수 없으면 None."""
    try:
        if isinstance(source, Image.Image):
            img = source
        elif isinstance(source, (bytes, bytearray)):
            img = Image.open(io.BytesIO(bytes(source)))
        else:
            img = Image.open(str(source))
    except Exception:
        return None

    try:
        img = img.convert("RGB")           # 투명 PNG는 검은 배경으로 눌러 JPEG로 만든다
        img.thumbnail((int(max_side), int(max_side)))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=int(quality), optimize=True)
        return buf.getvalue()
    except Exception:
        return None


def is_readable_image(source) -> bool:
    """업로드 파일을 실제로 열 수 있는지(깨진 파일 안내용)."""
    return thumb_jpeg_bytes(source) is not None


def normalize_image(source, dst: str, max_side: int = 2560, quality: int = 92) -> str | None:
    """ffmpeg에 넣기 전에 이미지를 정리해 파일로 저장한다.

    폰 사진의 EXIF 회전을 바로잡고(안 하면 누워서 나온다), 너무 큰 이미지는 긴 변
    max_side로 줄여 메모리·시간을 아낀다. 실패하면 None(호출부는 원본을 그대로 쓴다).
    """
    try:
        img = Image.open(io.BytesIO(bytes(source)) if isinstance(source, (bytes, bytearray)) else str(source))
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
        if max(img.size) > max_side:
            img.thumbnail((int(max_side), int(max_side)))
        img.save(dst, format="JPEG", quality=int(quality), optimize=True)
        return dst
    except Exception:
        return None


def inline_image_part(jpeg: bytes) -> dict:
    """Gemini 요청의 이미지 파트(inline_data)."""
    return {
        "inline_data": {
            "mime_type": "image/jpeg",
            "data": base64.b64encode(jpeg).decode("ascii"),
        }
    }


# ── 장면 설명 · 프롬프트 ─────────────────────────────────────────────────

def scene_description(scene: dict, index: int, narration_chars: int = 180) -> str:
    """장면 하나를 한 줄 설명으로 만든다(제목·자막·내레이션 앞부분·키워드)."""
    scene = scene or {}
    heading = str(scene.get("heading") or "").strip().replace("\n", " ")
    subtitle = str(scene.get("subtitle") or "").strip().replace("\n", " ")
    narration = str(scene.get("narration") or "").strip().replace("\n", " ")
    keywords = scene.get("keywords")
    if not keywords:
        keywords = [scene.get("keyword")] if scene.get("keyword") else []
    keywords = [str(k).strip() for k in keywords if str(k).strip()]

    bits = [f"장면 {index + 1}"]
    if heading:
        bits.append(f"제목={heading}")
    if subtitle:
        bits.append(f"자막={subtitle}")
    if narration:
        bits.append(f"내레이션={narration[:narration_chars]}")
    if keywords:
        bits.append(f"키워드={', '.join(keywords)}")
    return " | ".join(bits)


def scene_descriptions(scenes) -> list[str]:
    return [scene_description(sc, i) for i, sc in enumerate(scenes or []) if sc]


def build_prompt(scene_texts, image_count: int) -> str:
    """장면 목록 + 이미지 장수를 주고 '장면별 이미지 번호 배열'을 요청하는 프롬프트."""
    scene_lines = "\n".join(f"- {t}" for t in scene_texts)
    return (
        "당신은 유튜브 영상 편집자입니다. 아래 장면(대본)들과 이미지들이 주어집니다.\n"
        "이미지는 사용자가 올린 순서라 대본 흐름과 맞지 않을 수 있습니다.\n"
        "각 장면의 내용·분위기에 가장 잘 어울리는 이미지를 골라, **장면 순서대로 이미지 번호를 "
        "나열한 JSON 정수 배열 하나만** 출력하세요. 설명·코드블록·다른 글자는 쓰지 마세요.\n"
        "규칙:\n"
        f"- 배열 길이는 정확히 장면 수({len(scene_texts)})와 같아야 합니다.\n"
        f"- 이미지 번호는 0부터 {image_count - 1}까지입니다(0이 첫 번째 이미지).\n"
        "- 이미지가 장면보다 적으면 같은 이미지를 여러 장면에 다시 써도 됩니다.\n"
        "- 이미지가 장면보다 많으면 장면에 가장 잘 맞는 것만 고르고 남는 이미지는 버리세요.\n"
        "- 이미지 수와 장면 수가 같으면 모든 이미지를 중복 없이 한 번씩 쓰세요.\n"
        "- 예시: [3, 0, 2, 1]\n\n"
        f"[장면 {len(scene_texts)}개]\n{scene_lines}\n\n"
        f"[이미지 {image_count}장] 아래에 순서대로 첨부합니다."
    )


def build_group_prompt(scene_texts, image_count: int) -> str:
    """이미지가 장면보다 많을 때 — '모든 이미지를 버리지 않고 장면별로 묶어' 달라는 프롬프트.

    반환 형식: 장면 수만큼의 배열을 가진 배열(각 배열은 그 장면에 쓸 이미지 번호들).
    """
    scene_lines = "\n".join(f"- {t}" for t in scene_texts)
    return (
        "당신은 유튜브 영상 편집자입니다. 아래 장면(대본)들과 이미지들이 주어집니다.\n"
        "이미지는 사용자가 올린 순서라 대본 흐름과 맞지 않을 수 있습니다.\n"
        f"장면이 {len(scene_texts)}개, 이미지가 {image_count}장이므로 **올린 이미지를 하나도 버리지 않고** "
        "장면마다 여러 장을 배정해 주세요.\n"
        "**장면 순서대로, 그 장면에 쓸 이미지 번호를 배열로 묶은 JSON 배열(배열의 배열) 하나만** "
        "출력하세요. 설명·코드블록·다른 글자는 쓰지 마세요.\n"
        "규칙:\n"
        f"- 바깥 배열 길이는 정확히 장면 수({len(scene_texts)})와 같아야 합니다.\n"
        f"- 이미지 번호는 0부터 {image_count - 1}까지이며, 모든 번호를 중복 없이 한 번씩만 쓰세요.\n"
        "- 각 장면의 배열 안에서는 그 장면 안에서 보여 줄 순서대로 번호를 나열하세요(보통 1~4장).\n"
        "- 장면 하나에 최소 1장은 들어가야 하고, 장면 길이에 비해 너무 많은 장면이면 그 장면 몫을 늘리세요.\n"
        "- 예시(장면 3개 · 이미지 7장): [[0, 1], [2, 3, 4], [5, 6]]\n\n"
        f"[장면 {len(scene_texts)}개]\n{scene_lines}\n\n"
        f"[이미지 {image_count}장] 아래에 순서대로 첨부합니다."
    )


def build_parts(scene_texts, image_jpegs: list[bytes], prompt: str | None = None) -> list[dict]:
    """요청 parts — 프롬프트 + (이미지 번호 텍스트, 이미지) 쌍."""
    parts: list[dict] = [{"text": prompt or build_prompt(scene_texts, len(image_jpegs))}]
    for idx, jpeg in enumerate(image_jpegs):
        parts.append({"text": f"이미지 {idx}"})
        parts.append(inline_image_part(jpeg))
    return parts


# ── 응답 파싱 ───────────────────────────────────────────────────────────

_ARRAY_RE = re.compile(r"\[[^\[\]]*\]", re.S)
_INT_RE = re.compile(r"-?\d+")


def _coerce(values, scene_count: int, image_count: int) -> tuple[list[int] | None, bool]:
    """정수 목록 → 장면 수에 맞춘 인덱스 목록. 범위를 벗어난 값은 그 장면의 순환값으로 보정."""
    if not isinstance(values, list):
        return None, False
    ints: list[int] = []
    for v in values:
        if isinstance(v, bool):
            continue
        if isinstance(v, int):
            ints.append(v)
        elif isinstance(v, float) and float(v).is_integer():
            ints.append(int(v))
        elif isinstance(v, str) and v.strip().lstrip("+-").isdigit():
            ints.append(int(v.strip()))
    if not ints:
        return None, False

    repaired = False
    if len(ints) < scene_count:
        base = list(ints)
        while len(ints) < scene_count:
            ints.append(base[len(ints) % len(base)])
        repaired = True
    elif len(ints) > scene_count:
        ints = ints[:scene_count]
        repaired = True

    out: list[int] = []
    for i, v in enumerate(ints):
        if 0 <= v < image_count:
            out.append(v)
        else:
            out.append(i % image_count)
            repaired = True
    return out, repaired


def parse_mapping(text: str, scene_count: int, image_count: int) -> tuple[list[int] | None, bool]:
    """모델 응답 텍스트 → (장면별 이미지 인덱스, 보정 여부). 해석 실패면 (None, False).

    배열만 달라는 요청이지만, 실제로는 ```json 코드블록이나 짧은 설명이 섞여 오는 경우가
    있어 첫 JSON 배열을 찾아 쓰고, 그래도 없으면 숫자만 뽑아 본다.
    """
    if not text or scene_count <= 0 or image_count <= 0:
        return None, False
    cleaned = re.sub(r"```[a-zA-Z]*", "", str(text)).replace("```", "").strip()

    for chunk in _ARRAY_RE.findall(cleaned):
        try:
            data = json.loads(chunk)
        except (ValueError, TypeError):
            continue
        mapping, repaired = _coerce(data, scene_count, image_count)
        if mapping:
            return mapping, repaired

    nums = [int(x) for x in _INT_RE.findall(cleaned)]
    if nums:
        mapping, repaired = _coerce(nums, scene_count, image_count)
        if mapping:
            return mapping, True
    return None, False


# ── 폴백(올린 순서) ─────────────────────────────────────────────────────

def fallback_mapping(scene_count: int, image_count: int) -> list[int]:
    """키·AI가 없을 때: 올린 순서 그대로. 이미지가 모자라면 순환, 남으면 앞에서부터 고르게."""
    scene_count = max(0, int(scene_count))
    image_count = max(0, int(image_count))
    if scene_count == 0 or image_count == 0:
        return []
    if image_count >= scene_count:
        if scene_count == 1:
            return [0]
        # 남는 이미지가 골고루 흩어지게(앞쪽만 몰아 쓰지 않게) 고른다.
        span = image_count - 1
        return [int(round(i * span / (scene_count - 1))) for i in range(scene_count)]
    return [i % image_count for i in range(scene_count)]


# ── Gemini 호출 ─────────────────────────────────────────────────────────

def fallback_groups(scene_count: int, image_count: int) -> list[list[int]]:
    """올린 순서대로 이미지를 장면에 나눈다 — **이미지를 버리지 않는다**.

    이미지 ≥ 장면이면 모든 이미지를 한 번씩 연속 배분하고(4장면·12장 → 3장씩),
    이미지 < 장면이면 장면마다 1장씩 돌려 쓴다(순환).
    """
    scene_count = max(0, int(scene_count))
    image_count = max(0, int(image_count))
    if scene_count <= 0:
        return []
    if image_count <= 0:
        return [[] for _ in range(scene_count)]
    if image_count < scene_count:
        return [[i % image_count] for i in range(scene_count)]
    base, extra = divmod(image_count, scene_count)
    groups: list[list[int]] = []
    cursor = 0
    for i in range(scene_count):
        n = base + (1 if i < extra else 0)
        groups.append(list(range(cursor, cursor + n)))
        cursor += n
    return groups


def normalize_groups(raw, scene_count: int, image_count: int) -> tuple[list[list[int]] | None, bool]:
    """모델 응답 → 장면별 이미지 번호 목록. 중복·범위를 고치고 **모든 이미지가 쓰이게** 채운다."""
    if scene_count <= 0 or image_count <= 0 or not isinstance(raw, list) or not raw:
        return None, False
    repaired = False

    if all(not isinstance(x, (list, tuple)) for x in raw):
        # 장면 수만큼의 '대표 이미지' 배열로 답한 경우 → 남는 이미지를 뒤에서 채운다.
        mapping, _ = _coerce(raw, scene_count, image_count)
        if mapping is None:
            return None, False
        groups = [[m] for m in mapping]
        repaired = True
    else:
        groups = []
        for item in raw[:scene_count]:
            idxs: list[int] = []
            if isinstance(item, (list, tuple)):
                for v in item:
                    if isinstance(v, bool):
                        continue
                    if isinstance(v, int):
                        idxs.append(v)
                    elif isinstance(v, float) and float(v).is_integer():
                        idxs.append(int(v))
                    elif isinstance(v, str) and v.strip().lstrip("+-").isdigit():
                        idxs.append(int(v.strip()))
            else:
                repaired = True
            groups.append(idxs)
        if len(groups) != scene_count:
            repaired = True
            while len(groups) < scene_count:
                groups.append([])

    # 범위 밖·중복 정리
    seen: set = set()
    for g in groups:
        clean: list[int] = []
        for v in g:
            if not (0 <= int(v) < image_count) or int(v) in seen:
                repaired = True
                continue
            seen.add(int(v))
            clean.append(int(v))
        g[:] = clean

    # 빠진 이미지는 이미지가 가장 적은 장면부터 채워 **하나도 버리지 않는다**
    missing = [i for i in range(image_count) if i not in seen]
    if missing:
        repaired = True
        for v in missing:
            target = min(range(len(groups)), key=lambda gi: (len(groups[gi]), gi))
            groups[target].append(v)

    # 빈 장면은 다른 장면에서 하나 가져와 채운다(장면마다 최소 1장)
    for gi, g in enumerate(groups):
        if g:
            continue
        donor = max(range(len(groups)), key=lambda gj: (len(groups[gj]), -gj))
        if groups[donor]:
            g.append(groups[donor].pop())
            repaired = True
    if image_count < scene_count:
        for gi, g in enumerate(groups):
            if not g:
                g.append(gi % image_count)
                repaired = True
    return groups, repaired


def _top_arrays(text: str) -> list:
    """문자열에서 균형이 맞는 최상위 JSON 배열들을 순서대로 줍는다([[..],[..]]도 하나로)."""
    out: list = []
    depth = 0
    start = -1
    for i, ch in enumerate(text or ""):
        if ch == "[":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "]" and depth > 0:
            depth -= 1
            if depth == 0 and start >= 0:
                out.append(text[start:i + 1])
                start = -1
    return out


def parse_groups(text: str, scene_count: int, image_count: int) -> tuple[list[list[int]] | None, bool]:
    """모델 응답 → (장면별 이미지 번호 목록, 보정 여부). 해석 실패면 (None, False)."""
    if not text or scene_count <= 0 or image_count <= 0:
        return None, False
    cleaned = re.sub(r"```[a-zA-Z]*", "", str(text)).replace("```", "").strip()
    for chunk in _top_arrays(cleaned):
        try:
            data = json.loads(chunk)
        except (ValueError, TypeError):
            continue
        groups, repaired = normalize_groups(data, scene_count, image_count)
        if groups and any(groups):
            return groups, repaired
    return None, False


def _error_detail(resp) -> str:
    """API 오류 응답에서 사람이 읽을 한 줄(키는 절대 담기지 않는다)."""
    try:
        payload = resp.json()
    except Exception:
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or "").strip()
            if msg:
                return msg[:200]
    text = getattr(resp, "text", "") or ""
    return str(text)[:200]


def _extract_text(payload: dict) -> str:
    """generateContent 응답 → 텍스트(후보 없음·차단은 예외)."""
    candidates = payload.get("candidates") or []
    if not candidates:
        feedback = payload.get("promptFeedback") or {}
        reason = feedback.get("blockReason") or ""
        raise ImageMatchError("Gemini가 응답을 만들지 않았습니다" + (f" ({reason})" if reason else ""))
    parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
    if not text:
        finish = (candidates[0] or {}).get("finishReason") or ""
        raise ImageMatchError("Gemini 응답이 비어 있습니다" + (f" ({finish})" if finish else ""))
    return text


def _call_gemini(scene_texts, images: list[str], api_key: str, timeout: float, post=None,
                 models=None, prompt: str | None = None) -> tuple[str, str]:
    """썸네일을 만들어 Gemini에 보내고 응답 텍스트를 받는다. 실패하면 ImageMatchError."""
    post = post or requests.post
    thumbs: list[bytes] = []
    for path in images:
        jpeg = thumb_jpeg_bytes(path)
        if jpeg is None:
            raise ImageMatchError(f"이미지를 읽지 못했습니다: {str(path).split('/')[-1]}")
        thumbs.append(jpeg)

    parts = build_parts(scene_texts, thumbs, prompt=prompt)
    last_error: Exception | None = None

    def _body(with_thinking: bool) -> dict:
        generation = {"temperature": 0.15, "responseMimeType": "application/json", "maxOutputTokens": 2048}
        if with_thinking and "2.5" in model:
            # 2.5-flash는 '생각' 토큰을 끄면 5~10초 빨라진다(지원하지 않는 모델이면 아래에서 다시 시도).
            generation["thinkingConfig"] = {"thinkingBudget": 0}
        return {"contents": [{"role": "user", "parts": parts}], "generationConfig": generation}

    for model in (models or GEMINI_MODELS):
        with_thinking = "2.5" in model
        for attempt in (1, 2, 3):
            body = _body(with_thinking)
            try:
                resp = post(
                    GEMINI_ENDPOINT.format(model=model),
                    headers={"x-goog-api-key": str(api_key).strip(), "Content-Type": "application/json"},
                    json=body,
                    timeout=timeout,
                )
            except TypeError:
                # 테스트용 가짜 post(timeout 미지원) 대응
                resp = post(GEMINI_ENDPOINT.format(model=model),
                            headers={"x-goog-api-key": str(api_key).strip()}, json=body)
            except Exception as exc:  # 네트워크·타임아웃
                last_error = ImageMatchError(f"{model} 연결 실패: {type(exc).__name__}")
                break
            status = int(getattr(resp, "status_code", 0) or 0)
            if status == 200:
                try:
                    return _extract_text(resp.json()), model
                except ImageMatchError as exc:   # 빈 응답·토큰 초과 → 다음 모델로
                    last_error = exc
                    break
            detail = _error_detail(resp)
            last_error = ImageMatchError(f"{model} HTTP {status}" + (f": {detail}" if detail else ""))
            # thinkingConfig를 모르는 모델이면 빼고 한 번 더
            if status == 400 and with_thinking:
                with_thinking = False
                continue
            # 일시적 혼잡(429·5xx)은 같은 모델로 한두 번 더 시도하고, 계속 실패하면 다음 모델로
            if status in (429, 500, 503) and attempt < 3:
                try:
                    time.sleep(0.8 * attempt)
                except Exception:
                    pass
                continue
            break
    raise last_error or ImageMatchError("Gemini 호출에 실패했습니다")


# ── 공개 API ────────────────────────────────────────────────────────────

def match_images_to_scenes(scene_texts, image_paths, api_key: str = "", model: str | None = None,
                           timeout: float = DEFAULT_TIMEOUT, log=None, post=None,
                           use_all_images: bool = True) -> dict:
    """장면 목록 ↔ 업로드 이미지 순서를 맞춘다. 어떤 경우에도 예외를 밖으로 던지지 않는다.

    use_all_images=True이고 이미지가 장면보다 많으면, 남는 이미지를 버리지 않고
    장면마다 여러 장을 배정한 `groups`를 돌려준다(4장면·12장 → 장면당 3장).
    """
    images = [str(p) for p in (image_paths or []) if p]
    texts = [str(t or "") for t in (scene_texts or [])]
    result = {
        "assignments": [],
        "mapping": [],
        "groups": [],
        "group_mapping": [],
        "images": images,
        "source": "none",
        "message": "",
        "error": None,
        "model": None,
    }
    scene_count = len(texts)
    if not images or scene_count == 0:
        result["message"] = "이미지나 장면이 없어 순서를 맞출 수 없습니다."
        result["error"] = "no_input"
        return result

    if len(images) > MAX_IMAGES:
        images = images[:MAX_IMAGES]
        result["images"] = images
    image_count = len(images)
    group_mode = bool(use_all_images) and image_count > scene_count

    def _apply(groups: list[list[int]], source: str, message: str, error=None, model=None) -> dict:
        flat = [g[0] for g in groups]
        result.update(
            groups=[[images[i] for i in g] for g in groups],
            group_mapping=groups,
            mapping=flat,
            assignments=[images[i] for i in flat],
            source=source,
            message=message,
            error=error,
            model=model,
        )
        return result

    def _fallback(message: str, error: str | None = None) -> dict:
        groups = (fallback_groups(scene_count, image_count) if group_mode
                  else [[i] for i in fallback_mapping(scene_count, image_count)])
        return _apply(groups, "fallback", message, error)

    if not str(api_key or "").strip():
        extra = (f"이미지 {image_count}장을 장면 {scene_count}개에 나눠 모두 씁니다. " if group_mode else "")
        return _fallback("Gemini 키가 없어 올린 순서대로 배치했습니다. " + extra +
                         "키를 넣으면 대본 흐름에 맞게 자동으로 정렬합니다.")

    if log:
        try:
            log(f"이미지 {image_count}장을 Gemini로 분석해 장면 순서를 맞추는 중...")
        except Exception:
            pass

    prompt = build_group_prompt(texts, image_count) if group_mode else None
    try:
        text, used_model = _call_gemini(texts, images, api_key, timeout, post=post,
                                        models=(model,) if model else None, prompt=prompt)
    except ImageMatchError as exc:
        return _fallback(f"이미지 순서 자동 맞춤에 실패해 올린 순서대로 배치했습니다 ({exc}).", str(exc))
    except Exception as exc:  # noqa: BLE001 — 어떤 오류든 제작은 계속돼야 한다
        return _fallback("이미지 순서 자동 맞춤에 실패해 올린 순서대로 배치했습니다 "
                         f"({type(exc).__name__}).", str(exc))

    if group_mode:
        groups, repaired = parse_groups(text, scene_count, image_count)
        if groups is None:
            # 중첩 배열이 아니라 평범한 배열로 답한 경우도 살린다.
            mapping, _rep = parse_mapping(text, scene_count, image_count)
            if mapping is None:
                return _fallback("Gemini 응답을 해석하지 못해 올린 순서대로 배치했습니다.", "parse_failed")
            groups, repaired = normalize_groups(mapping, scene_count, image_count)
            if not groups:
                return _fallback("Gemini 응답을 해석하지 못해 올린 순서대로 배치했습니다.", "parse_failed")
        extra = ""
        if image_count > scene_count:
            extra = f" 남는 이미지 {image_count}장도 장면마다 나눠 모두 사용합니다."
        return _apply(
            groups,
            "ai_repaired" if repaired else "ai",
            f"Gemini({used_model})가 이미지 {image_count}장을 장면 {scene_count}개 흐름에 맞춰 배치했습니다."
            + extra + (" 일부 값은 자동으로 보정했습니다." if repaired else ""),
            model=used_model,
        )

    mapping, repaired = parse_mapping(text, scene_count, image_count)
    if mapping is None:
        return _fallback("Gemini 응답을 해석하지 못해 올린 순서대로 배치했습니다.", "parse_failed")

    result.update(
        mapping=mapping,
        assignments=[images[i] for i in mapping],
        groups=[[images[i]] for i in mapping],
        group_mapping=[[i] for i in mapping],
        source="ai_repaired" if repaired else "ai",
        model=used_model,
        message=(
            f"Gemini({used_model})가 이미지 {image_count}장을 장면 {scene_count}개 흐름에 맞춰 배치했습니다."
            + (" 일부 값은 자동으로 보정했습니다." if repaired else "")
        ),
    )
    return result
