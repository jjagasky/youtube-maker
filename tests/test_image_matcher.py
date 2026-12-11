"""이미지 순서 자동 맞춤(image_matcher.py) 테스트 — 실제 Gemini 호출 없이 모의 응답으로 확인한다.

`python3 tests/test_image_matcher.py` 로도 실행된다.
"""

import base64
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import image_matcher as im  # noqa: E402


# ── 도우미 ──────────────────────────────────────────────────────────────

def make_image(path: str, size=(1200, 800), color=(120, 40, 200)) -> str:
    Image.new("RGB", size, color).save(path)
    return path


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
    """호출을 기록하고 정해진 응답을 차례로 돌려주는 requests.post 대역."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers or {}, "body": json, "timeout": timeout})
        resp = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(resp, Exception):
            raise resp
        return resp


def parts_of(call):
    return call["body"]["contents"][0]["parts"]


def images_in(tmp: str, count: int) -> list[str]:
    return [make_image(os.path.join(tmp, f"img{i}.png"), color=(30 * i, 90, 150)) for i in range(count)]


# ── 썸네일 ──────────────────────────────────────────────────────────────

def test_thumb_is_small_jpeg_and_keeps_aspect():
    with tempfile.TemporaryDirectory() as tmp:
        path = make_image(os.path.join(tmp, "big.png"), size=(1600, 900))
        jpeg = im.thumb_jpeg_bytes(path)
    assert jpeg and jpeg[:2] == b"\xff\xd8", "JPEG로 만들어져야 합니다"
    img = Image.open(io.BytesIO(jpeg))
    assert max(img.size) <= im.THUMB_MAX_SIDE, img.size
    assert abs(img.size[0] / img.size[1] - 16 / 9) < 0.02, img.size


def test_thumb_accepts_bytes():
    with tempfile.TemporaryDirectory() as tmp:
        path = make_image(os.path.join(tmp, "x.png"), size=(400, 400))
        with open(path, "rb") as f:
            data = f.read()
    assert im.thumb_jpeg_bytes(data) is not None
    assert im.is_readable_image(data) is True


def test_broken_image_returns_none_and_is_not_readable():
    assert im.thumb_jpeg_bytes(b"not an image at all") is None
    assert im.is_readable_image(b"not an image at all") is False
    assert im.is_readable_image("/no/such/file.png") is False


# ── 렌더 전 정리(EXIF 회전 · 축소) ──────────────────────────────────

def test_normalize_downscales_huge_image():
    with tempfile.TemporaryDirectory() as tmp:
        src = make_image(os.path.join(tmp, "huge.png"), size=(4000, 3000))
        dst = os.path.join(tmp, "out.jpg")
        got = im.normalize_image(src, dst)
        assert got == dst and os.path.getsize(dst) > 1000
        assert max(Image.open(dst).size) <= 2560, Image.open(dst).size


def test_normalize_applies_exif_rotation():
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "rotated.jpg")
        exif = Image.Exif()
        exif[0x0112] = 6                     # 90도 돌려 보라는 EXIF Orientation
        Image.new("RGB", (600, 300), (90, 140, 200)).save(src, exif=exif)
        dst = os.path.join(tmp, "out.jpg")
        assert im.normalize_image(src, dst) == dst
        assert Image.open(dst).size == (300, 600), "EXIF 회전이 적용돼 세로로 바로 서야 합니다"


def test_normalize_failure_returns_none():
    with tempfile.TemporaryDirectory() as tmp:
        assert im.normalize_image(b"not an image", os.path.join(tmp, "x.jpg")) is None


# ── 프롬프트 ────────────────────────────────────────────────────────────

def test_scene_description_uses_heading_subtitle_keywords():
    desc = im.scene_description(
        {"heading": "금리 인하", "subtitle": "통장이 바뀐다", "narration": "금리가 내려가면", "keywords": ["bank"]},
        2,
    )
    assert desc.startswith("장면 3"), desc
    assert "금리 인하" in desc and "통장이 바뀐다" in desc and "bank" in desc


def test_prompt_states_counts_rules_and_example():
    prompt = im.build_prompt(["장면 A", "장면 B"], 5)
    assert "장면 수(2)" in prompt
    assert "0부터 4까지" in prompt
    assert "[장면 2개]" in prompt and "장면 A" in prompt
    assert "[이미지 5장]" in prompt
    assert "JSON" in prompt


def test_parts_interleave_index_text_and_image():
    parts = im.build_parts(["s1", "s2"], [b"a", b"b"])
    assert parts[0]["text"].startswith("당신은 유튜브 영상 편집자"), "프롬프트가 먼저 와야 합니다"
    assert parts[1] == {"text": "이미지 0"}
    assert parts[2]["inline_data"]["mime_type"] == "image/jpeg"
    assert base64.b64decode(parts[2]["inline_data"]["data"]) == b"a"
    assert parts[3] == {"text": "이미지 1"}
    assert base64.b64decode(parts[4]["inline_data"]["data"]) == b"b"
    assert len(parts) == 1 + 2 * 2


# ── 응답 파싱 ───────────────────────────────────────────────────────────

def test_parse_plain_array():
    assert im.parse_mapping("[2, 0, 1]", 3, 3) == ([2, 0, 1], False)


def test_parse_fenced_json_and_prose():
    assert im.parse_mapping('```json\n[1, 2, 0]\n```', 3, 3) == ([1, 2, 0], False)
    assert im.parse_mapping("장면 순서는 [0, 2, 1] 입니다.", 3, 3) == ([0, 2, 1], False)
    assert im.parse_mapping('{"order": [2, 1, 0]}', 3, 3) == ([2, 1, 0], False), "객체 안의 배열도 읽는다"


def test_parse_short_array_is_cycled():
    mapping, repaired = im.parse_mapping("[1]", 3, 3)
    assert mapping == [1, 1, 1] and repaired is True, (mapping, repaired)


def test_parse_out_of_range_is_repaired_to_a_valid_image():
    mapping, repaired = im.parse_mapping("[7, 0, 1]", 3, 3)
    assert mapping == [0, 0, 1] and repaired is True, (mapping, repaired)


def test_parse_garbage_returns_none():
    assert im.parse_mapping("이미지를 고를 수 없습니다.", 3, 3) == (None, False)
    assert im.parse_mapping("", 3, 3) == (None, False)
    assert im.parse_mapping("[1, 2, 0]", 0, 3) == (None, False)


# ── 폴백 배치 ───────────────────────────────────────────────────────────

def test_fallback_one_to_one_keeps_upload_order():
    assert im.fallback_mapping(3, 3) == [0, 1, 2]


def test_fallback_cycles_when_images_are_fewer():
    assert im.fallback_mapping(5, 2) == [0, 1, 0, 1, 0]


def test_fallback_spreads_when_images_are_more():
    got = im.fallback_mapping(3, 10)
    assert len(got) == 3
    assert got[0] == 0 and got[-1] == 9, got
    assert got == sorted(got) and len(set(got)) == 3, got


def test_fallback_with_nothing():
    assert im.fallback_mapping(0, 3) == []
    assert im.fallback_mapping(3, 0) == []


# ── match_images_to_scenes ─────────────────────────────────────────────

def test_no_key_uses_upload_order_and_never_calls_api():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 3)

        def boom(*a, **k):  # noqa: ANN002, ANN003
            raise AssertionError("키가 없으면 API를 부르면 안 됩니다")

        got = im.match_images_to_scenes(["s1", "s2", "s3"], images, api_key="", post=boom)

    assert got["source"] == "fallback" and got["error"] is None
    assert got["mapping"] == [0, 1, 2]
    assert got["assignments"] == images
    assert "올린 순서" in got["message"]


def test_ai_mapping_is_applied_and_request_is_built_correctly():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 3)
        post = FakePost([FakeResp(gemini_payload("[2, 0, 1]"))])
        got = im.match_images_to_scenes(["첫 장면", "둘째 장면", "셋째 장면"], images, api_key=" key-1 ",
                                        post=post)

    assert got["source"] == "ai" and got["error"] is None
    assert got["mapping"] == [2, 0, 1]
    assert got["assignments"] == [images[2], images[0], images[1]]
    assert got["model"] == "gemini-flash-lite-latest"
    assert "Gemini" in got["message"]

    call = post.calls[0]
    assert "gemini-flash-lite-latest:generateContent" in call["url"]
    assert call["headers"]["x-goog-api-key"] == "key-1", "앞뒤 공백은 제거돼야 합니다"
    assert call["body"]["generationConfig"]["responseMimeType"] == "application/json"
    parts = parts_of(call)
    assert sum(1 for p in parts if "inline_data" in p) == 3
    assert "첫 장면" in parts[0]["text"]


def test_api_error_falls_back_with_reason():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([FakeResp({"error": {"message": "API key not valid"}}, status_code=400)])
        got = im.match_images_to_scenes(["a", "b"], images, api_key="bad", post=post)

    assert got["source"] == "fallback"
    assert got["mapping"] == [0, 1]
    assert "실패" in got["message"] and "API key not valid" in got["message"], got["message"]
    assert "API key not valid" in got["error"]


def test_network_exception_falls_back():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([TimeoutError("timed out")])
        got = im.match_images_to_scenes(["a", "b"], images, api_key="k", post=post)

    assert got["source"] == "fallback" and got["error"]
    assert len(post.calls) >= 1


def test_unparsable_answer_falls_back():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([FakeResp(gemini_payload("죄송하지만 고를 수 없습니다."))])
        got = im.match_images_to_scenes(["a", "b"], images, api_key="k", post=post)

    assert got["source"] == "fallback" and got["error"] == "parse_failed"


def test_blocked_response_falls_back():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([FakeResp({"promptFeedback": {"blockReason": "SAFETY"}})])
        got = im.match_images_to_scenes(["a", "b"], images, api_key="k", post=post)

    assert got["source"] == "fallback"
    assert "SAFETY" in got["message"], got["message"]


def test_transient_server_error_retries_the_same_model():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([
            FakeResp({"error": {"message": "high demand"}}, status_code=503),
            FakeResp(gemini_payload("[1, 0]")),
        ])
        got = im.match_images_to_scenes(["a", "b"], images, api_key="k", post=post)

    assert got["source"] == "ai", got
    assert len(post.calls) == 2, post.calls
    assert "gemini-flash-lite-latest" in post.calls[0]["url"]
    assert "gemini-flash-lite-latest" in post.calls[1]["url"], "같은 모델로 한 번 더 시도해야 합니다"


def test_second_model_is_tried_when_first_fails():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([
            FakeResp({"error": {"message": "model not found"}}, status_code=404),
            FakeResp(gemini_payload("[1, 0]")),
        ])
        got = im.match_images_to_scenes(["a", "b"], images, api_key="k", post=post)

    assert got["source"] == "ai", got
    assert got["model"] == "gemini-3.5-flash-lite", got
    assert "gemini-flash-lite-latest" in post.calls[0]["url"]
    assert "gemini-3.5-flash-lite" in post.calls[1]["url"]


def test_thinking_config_is_dropped_when_model_rejects_it():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 2)
        post = FakePost([
            FakeResp({"error": {"message": "Unknown field thinkingConfig"}}, status_code=400),
            FakeResp(gemini_payload("[0, 1]")),
        ])
        got = im.match_images_to_scenes(["a", "b"], images, api_key="k", post=post,
                                        model="gemini-2.5-flash")

    assert got["source"] == "ai", got
    assert "thinkingConfig" in post.calls[0]["body"]["generationConfig"]
    assert "thinkingConfig" not in post.calls[1]["body"]["generationConfig"]
    assert got["model"] == "gemini-2.5-flash"


def test_more_images_than_scenes_are_trimmed_to_the_cap():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, im.MAX_IMAGES + 3)
        post = FakePost([FakeResp(gemini_payload("[0, 1]"))])
        got = im.match_images_to_scenes(["a", "b"], images, api_key="k", post=post)

    assert len(got["images"]) == im.MAX_IMAGES
    assert sum(1 for p in parts_of(post.calls[0]) if "inline_data" in p) == im.MAX_IMAGES
    assert got["mapping"] == [0, 1]


def test_unreadable_image_falls_back_instead_of_raising():
    with tempfile.TemporaryDirectory() as tmp:
        images = images_in(tmp, 1)
        broken = os.path.join(tmp, "broken.png")
        with open(broken, "wb") as f:
            f.write(b"broken")
        post = FakePost([FakeResp(gemini_payload("[0]"))])
        got = im.match_images_to_scenes(["a"], [images[0], broken], api_key="k", post=post)

    assert got["source"] == "fallback"
    assert "읽지 못했습니다" in got["error"], got["error"]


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
