"""`.srt` 자막 생성 검증 (2026-12-13) — 타임코드 · 한국어 배분 · Gemini 번역/폴백 · 다운로드 버튼.

- 문장별 TTS 실측 시각(`scene_audio[].cues`)이 영상 전체 타임라인의 `HH:MM:SS,mmm`로 옮겨지는지
- `ko_narration`이 장면 타임라인에 비례 배분되는지(문장 수 비율 · 균등 분할)
- 영어 대본 번역 성공/실패(키 없음·HTTP 오류·개수 불일치)가 **예외 없이** 원어 자막으로 폴백하는지
- MP4 옆에 `.srt` / `.ko.srt`가 실제로 저장되고 완성 카드에 다운로드 버튼이 뜨는지

`python3 tests/test_subtitles.py` (약 20~40초)
"""

import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jobs as jm  # noqa: E402
import subtitles as sub  # noqa: E402
import video_engine as ve  # noqa: E402
import video_timing as vt  # noqa: E402

SRT_TIME = re.compile(r"^\d{2,}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}$")
APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "youtube_app.py")


# ── 도우미 ──────────────────────────────────────────────────────────────

def fake_scene_audio(spec) -> list[dict]:
    """[(장면 초, [(문장, 시작, 끝), ...]), ...] → video_engine이 만드는 scene_audio 구조."""
    out = []
    for seconds, cues in spec:
        out.append({
            "frames": int(round(seconds * vt.VIDEO_FPS)),
            "cues": [{"text": t, "start": s, "end": e} for t, s, e in cues],
        })
    return out


def parse_srt(text: str) -> list[dict]:
    """`.srt` 문자열 → [{"index","start","end","text"}] (형식이 깨지면 AssertionError)."""
    blocks = [b for b in str(text or "").split("\n\n") if b.strip()]
    out = []
    for block in blocks:
        lines = block.strip("\n").split("\n")
        assert lines[0].strip().isdigit(), f"번호 줄이 아닙니다: {lines[:2]}"
        assert SRT_TIME.match(lines[1].strip()), f"타임코드 형식 오류: {lines[1]!r}"
        start_s, end_s = lines[1].split("-->")
        out.append({"index": int(lines[0]),
                    "start": srt_seconds(start_s), "end": srt_seconds(end_s),
                    "text": "\n".join(lines[2:])})
    return out


def srt_seconds(value: str) -> float:
    h, m, rest = value.strip().split(":")
    s, ms = rest.replace(",", ".").split(".")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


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
    """Gemini POST 대역 — 호출 순서대로 미리 준 응답(또는 예외)을 돌려준다."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def __call__(self, url, headers=None, json=None, timeout=None):  # noqa: A002 — 실제 시그니처
        self.calls.append({"url": url, "headers": headers or {}, "json": json})
        if not self.answers:
            raise AssertionError("예상보다 많이 호출되었습니다")
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def fake_tts(seconds: float):
    async def _fake(text, voice, rate, pitch, out_mp3, attempts=3):
        pcm = b"\x00" * (int(round(seconds * vt.AUDIO_RATE)) * 2)
        ve.write_wav(out_mp3, pcm)
        return True

    return _fake


EN_SCRIPT = {
    "language": "en",
    "mode": "longform",
    "format": "longform_720p",
    "output_name": "folklore_test.mp4",
    "channel_name": "K-Folklore After Dark",
    "title": "The Goblin's Night",
    "scenes": [
        {"keyword": "hanok night", "narration": "A goblin walks the old road. He asks for rice cakes.",
         "ko_narration": "도깨비가 옛길을 걷습니다. 그는 떡을 하나 달라고 합니다."},
        {"keyword": "moon forest", "narration": "The traveler gives him a rice cake.",
         "ko_narration": "여행자가 그에게 떡을 건넵니다."},
    ],
}


# ── 타임코드 · 본문 ───────────────────────────────────────────────────────

def test_timestamp_format_is_srt_style():
    assert sub.format_timestamp(0) == "00:00:00,000"
    assert sub.format_timestamp(61.5) == "00:01:01,500"
    assert sub.format_timestamp(3725.004) == "01:02:05,004"
    assert sub.format_timestamp(-3) == "00:00:00,000"
    assert sub.format_timestamp(0.0004) == "00:00:00,000"


def test_build_srt_has_numbered_non_overlapping_valid_cues():
    cues = [
        {"start": 0.1, "end": 1.2, "text": "첫 번째 문장입니다."},
        {"start": 1.2, "end": 2.0, "text": "  "},              # 빈 문장 → 건너뜀
        {"start": 1.5, "end": 1.6, "text": "겹치는 문장입니다."},   # 앞 큐와 겹침 → 밀어서 정리
        {"start": 3.0, "end": 3.0, "text": "길이가 0인 문장입니다."},  # 최소 시간 확보
    ]
    srt = sub.build_srt(cues)
    parsed = parse_srt(srt)

    assert [p["index"] for p in parsed] == [1, 2, 3]
    assert all(p["end"] > p["start"] for p in parsed)
    for a, b in zip(parsed, parsed[1:]):
        assert b["start"] >= a["end"], (a, b)
    assert parsed[1]["start"] >= parsed[0]["end"] - 1e-6
    assert parsed[2]["end"] - parsed[2]["start"] >= sub.MIN_CUE_SECONDS - 1e-6
    assert "겹치는 문장입니다." in srt and "  " not in srt


def test_long_text_wraps_into_two_lines_without_losing_words():
    text = "이 문장은 자막 한 줄에 담기에는 꽤 길기 때문에 가운데쯤에서 두 줄로 나누어 읽기 쉽게 보여 줍니다."
    wrapped = sub.balance_lines(text)
    assert "\n" in wrapped
    assert wrapped.replace("\n", " ") == " ".join(text.split())
    short = "짧은 문장입니다."
    assert sub.balance_lines(short) == short


def test_scene_entries_use_global_timeline_offset():
    audio = fake_scene_audio([
        (2.0, [("scene one", 0.1, 0.9), ("still scene one", 1.0, 1.9)]),
        (1.5, [("scene two", 0.1, 1.4)]),
    ])
    entries = sub.scene_entries(audio, vt.VIDEO_FPS)

    assert [e["scene"] for e in entries] == [0, 0, 1]
    assert abs(entries[0]["start"] - 0.1) < 1e-6
    assert abs(entries[2]["start"] - (2.0 + 0.1)) < 1e-6
    assert abs(entries[2]["end"] - (2.0 + 1.4)) < 1e-6

    parsed = parse_srt(sub.build_srt(entries))
    assert abs(parsed[-1]["start"] - 2.1) < 0.002


# ── 한국어 문장 배분 ─────────────────────────────────────────────────────

def test_split_for_slots_keeps_sentences_and_slot_count():
    text = "첫 번째 문장입니다. 두 번째 문장입니다. 세 번째 문장입니다."
    parts = sub.split_for_slots(text, 3)
    assert parts == ["첫 번째 문장입니다.", "두 번째 문장입니다.", "세 번째 문장입니다."]

    two = sub.split_for_slots(text, 2)      # 문장 3개 → 2묶음(문장은 자르지 않는다)
    assert len(two) == 2
    assert "".join(two) .replace(" ", "") == text.replace(" ", "")

    five = sub.split_for_slots("짧은 한국어 문장 하나", 3)   # 문장 < 슬롯 → 공백 기준
    assert len(five) == 3 and all(five)
    assert "".join(five).replace(" ", "") == "짧은한국어문장하나"


def test_ko_narration_is_spread_over_that_scene_only():
    audio = fake_scene_audio([
        (2.0, [("first", 0.1, 0.9), ("second", 1.0, 1.9)]),
        (2.0, [("third", 0.1, 1.9)]),
    ])
    scenes = [
        {"narration": "first second", "ko_narration": "하나입니다. 둘입니다."},
        {"narration": "third", "ko_narration": "셋입니다."},
    ]
    bundle = sub.build_subtitle_bundle({"scenes": scenes}, audio, vt.VIDEO_FPS, gemini_key="")

    assert bundle["ko_source"] == "script"
    assert bundle["cues"] == 3 and bundle["ko_cues"] == 3
    assert bundle["warnings"] == []

    ko = parse_srt(bundle["ko_srt_text"])
    assert [c["text"] for c in ko] == ["하나입니다.", "둘입니다.", "셋입니다."]
    assert ko[0]["start"] == 0.1 and ko[1]["start"] >= ko[0]["end"] - 1e-6
    assert ko[1]["end"] <= 1.9 + 1e-6            # 1장면 끝을 넘지 않는다
    assert ko[2]["start"] >= 2.0                  # 2장면은 자기 구간에서 시작
    assert ko[2]["end"] <= 3.9 + 1e-6

    # 원어 자막은 그대로(영어) 남는다
    assert "first" in bundle["srt_text"] and bundle["srt_text"] != bundle["ko_srt_text"]


def test_scene_without_ko_text_is_reported_and_keeps_original():
    audio = fake_scene_audio([(1.5, [("하나", 0.1, 0.8)]),
                              (1.5, [("둘", 0.1, 1.4)])])
    scenes = [{"narration": "하나", "ko_narration": "하나입니다."}, {"narration": "둘"}]
    bundle = sub.build_subtitle_bundle({"scenes": scenes}, audio, vt.VIDEO_FPS, gemini_key="")

    assert bundle["ko_source"] == "script"
    assert any("한국어 문장" in w for w in bundle["warnings"]), bundle["warnings"]
    texts = [c["text"] for c in parse_srt(bundle["ko_srt_text"])]
    assert texts == ["하나입니다.", "둘"], texts


# ── Gemini 번역 · 폴백 ───────────────────────────────────────────────────

def test_english_script_translated_in_one_call():
    audio = fake_scene_audio([(2.0, [("A goblin walks.", 0.1, 0.9)]),
                              (2.0, [("He asks for rice cakes.", 0.1, 1.6)])])
    post = FakePost([FakeResp(gemini_payload(json.dumps(
        ["도깨비가 걷습니다.", "그는 떡을 달라고 합니다."], ensure_ascii=False)))])
    bundle = sub.build_subtitle_bundle({"language": "en", "scenes": [
        {"narration": "A goblin walks."}, {"narration": "He asks for rice cakes."}]},
        audio, vt.VIDEO_FPS, gemini_key=" test-key ", post=post)

    assert bundle["ko_source"] == "gemini", bundle
    assert bundle["ko_model"] == "gemini-flash-lite-latest"
    assert [c["text"] for c in parse_srt(bundle["ko_srt_text"])] == \
        ["도깨비가 걷습니다.", "그는 떡을 달라고 합니다."]
    assert len(post.calls) == 1, "문장 전체를 한 번에 번역해야 합니다"
    call = post.calls[0]
    assert "models/gemini-flash-lite-latest" in call["url"]
    assert call["json"]["generationConfig"]["responseMimeType"] == "application/json"
    assert call["json"]["contents"][0]["parts"][0]["text"].count("A goblin walks.") == 1


def test_no_key_keeps_original_and_warns():
    audio = fake_scene_audio([(1.5, [("Only English here.", 0.1, 1.0)])])
    bundle = sub.build_subtitle_bundle(
        {"language": "en", "scenes": [{"narration": "Only English here."}]},
        audio, vt.VIDEO_FPS, gemini_key="", post=FakePost([]))

    assert bundle["ko_source"] is None and bundle["ko_srt_text"] == ""
    assert any("GEMINI_API_KEY" in w for w in bundle["warnings"]), bundle["warnings"]
    assert parse_srt(bundle["srt_text"])[0]["text"] == "Only English here."


def test_thumbnail_api_error_falls_back_without_raising():
    audio = fake_scene_audio([(1.5, [("Only English here.", 0.1, 1.0)])])
    post = FakePost([FakeResp({"error": {"message": "API key not valid"}}, status_code=400)])
    bundle = sub.build_subtitle_bundle(
        {"language": "en", "scenes": [{"narration": "Only English here."}]},
        audio, vt.VIDEO_FPS, gemini_key="bad", post=post)

    assert bundle["ko_srt_text"] == ""
    assert any("번역" in w for w in bundle["warnings"]), bundle["warnings"]
    assert "API key not valid" in bundle["warnings"][0] or "번역" in bundle["warnings"][0]
    assert parse_srt(bundle["srt_text"]), "원어 자막은 남아야 합니다"


def test_translation_count_mismatch_falls_back():
    post = FakePost([FakeResp(gemini_payload(json.dumps(["하나만"], ensure_ascii=False)))])
    got, reason = sub.translate_cues(["one", "two"], "k", post=post)
    assert got is None and reason
    assert sub.parse_translations('["가", "나"]', 2) == ["가", "나"]
    assert sub.parse_translations('```json\n["가", "나"]\n```', 2) == ["가", "나"]
    assert sub.parse_translations('{"1": "가", "2": "나"}', 2) == ["가", "나"]
    assert sub.parse_translations('["가"]', 2) is None


def test_network_exception_falls_back_to_next_model():
    post = FakePost([TimeoutError("timed out"),
                     FakeResp(gemini_payload(json.dumps(["번역"], ensure_ascii=False)))])
    got, model = sub.translate_cues(["hello"], "k", post=post,
                                    models=("model-a", "model-b"))
    assert got == ["번역"] and model == "model-b"


def test_korean_script_needs_no_translation():
    audio = fake_scene_audio([(1.5, [("한국어 대본입니다.", 0.1, 1.0)])])
    post = FakePost([])   # 호출되면 AssertionError
    bundle = sub.build_subtitle_bundle(
        {"scenes": [{"narration": "한국어 대본입니다."}]}, audio, vt.VIDEO_FPS,
        gemini_key="k", post=post)

    assert bundle["language"] == "ko"
    assert bundle["ko_source"] == "original"
    assert bundle["ko_srt_text"] == bundle["srt_text"]
    assert bundle["warnings"] == []


# ── 파일 쓰기 ───────────────────────────────────────────────────────────

def test_write_srt_files_creates_srt_and_ko_srt():
    bundle = {"srt_text": "1\n00:00:00,100 --> 00:00:01,000\nHello\n\n",
              "ko_srt_text": "1\n00:00:00,100 --> 00:00:01,000\n안녕하세요\n\n"}
    with tempfile.TemporaryDirectory() as tmp:
        paths = sub.write_srt_files(tmp, "goblin_video.mp4", bundle)
        assert os.path.basename(paths["srt_path"]) == "goblin_video.srt"
        assert os.path.basename(paths["ko_srt_path"]) == "goblin_video.ko.srt"
        with open(paths["ko_srt_path"], encoding="utf-8") as f:
            text = f.read()
        assert "안녕하세요" in text and text.endswith("\n")

        # 한국어 = 원어(한국어 대본)면 파일을 하나만 만든다
        same = sub.write_srt_files(tmp, "only_ko", {"srt_text": bundle["ko_srt_text"],
                                                   "ko_srt_text": bundle["ko_srt_text"]})
        assert "srt_path" in same and "ko_srt_path" not in same
        assert os.path.basename(same["srt_path"]) == "only_ko.srt"


# ── 실제 렌더(E2E): MP4 옆에 .srt가 실제로 남는가 ──────────────────────────

def test_render_writes_srt_next_to_mp4():
    cfg = json.loads(json.dumps(EN_SCRIPT))
    outdir = tempfile.mkdtemp(prefix="ytm_srt_")
    out = os.path.join(outdir, "nested", "goblin.mp4")   # 폴더가 없어도 만들어야 한다

    original = ve.tts_sentence
    ve.tts_sentence = fake_tts(2.0)
    try:
        meta = {}
        data = ve.build_video_sync(cfg, "", overrides={"format": "longform_720p"},
                                   meta=meta, output_path=out)
    finally:
        ve.tts_sentence = original

    assert data == b"" and os.path.getsize(out) > 20_000
    assert meta["srt"] is True and meta["srt_language"] == "en"
    assert meta["ko_srt_source"] == "script"
    assert meta["srt_path"] and meta["ko_srt_path"]
    assert meta["srt_name"] == "goblin.srt" and meta["ko_srt_name"] == "goblin.ko.srt"
    assert os.path.dirname(meta["srt_path"]) == os.path.dirname(out)
    assert os.path.exists(meta["srt_path"]) and os.path.exists(meta["ko_srt_path"])

    with open(meta["ko_srt_path"], encoding="utf-8") as f:
        ko = parse_srt(f.read())
    assert len(ko) == 3, ko                     # 장면1 문장 2개 + 장면2 문장 1개
    assert "도깨비" in ko[0]["text"]
    assert ko[-1]["end"] <= meta["duration"] + 0.05, (ko[-1], meta["duration"])

    with open(meta["srt_path"], encoding="utf-8") as f:
        en = parse_srt(f.read())
    assert [c["text"] for c in en][0].startswith("A goblin")


def test_render_with_subtitles_off_creates_no_srt():
    cfg = {"mode": "longform", "format": "longform_720p", "output_name": "nofile.mp4",
           "channel_name": "테스트", "title": "자막 끄기",
           "scenes": [{"keyword": "nature", "narration": "한국어 문장입니다."}]}
    outdir = tempfile.mkdtemp(prefix="ytm_srt_off_")
    out = os.path.join(outdir, "nosrt.mp4")

    original = ve.tts_sentence
    ve.tts_sentence = fake_tts(1.5)
    try:
        meta = {}
        ve.build_video_sync(cfg, "", overrides={"format": "longform_720p"}, meta=meta,
                            output_path=out, make_subtitles=False)
    finally:
        ve.tts_sentence = original

    assert meta["srt"] is False
    assert [n for n in os.listdir(outdir) if n.endswith(".srt")] == []


# ── 화면: 체크박스 · 다운로드 버튼 ────────────────────────────────────────

def _fresh_app(root: str, query: dict | None = None):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    os.environ["YTM_JOBS_DIR"] = str(root)
    st.cache_resource.clear()
    st.cache_data.clear()
    at = AppTest.from_file(APP_PATH, default_timeout=120)
    if query:
        at.query_params.update(query)
    at.run()
    return at


def _tiny_mp4(path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run([ve.ffmpeg_exe(), "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
                    "-t", "1", "-pix_fmt", "yuv420p", path], check=True, capture_output=True)
    return path


def _seed_job_with_srt(root: str, english: bool = True) -> dict:
    store = jm.JobStore(root=root)
    job = store.create(title="자막 테스트", format="longform_720p", output_name="goblin.mp4")
    store.mark_running(job["id"])
    path = store.output_path(job["id"], "goblin.mp4")
    _tiny_mp4(path)
    meta = {"duration": 3.0, "width": 1280, "height": 720, "scenes": 1, "cuts": 1,
            "youtube_shorts": False, "srt": True, "srt_language": "en" if english else "ko",
            "srt_cues": 1, "srt_text": "1\n00:00:00,100 --> 00:00:02,000\nHello\n\n",
            "ko_srt_source": "script" if english else "original",
            "ko_srt_cues": 1,
            "ko_srt_text": "1\n00:00:00,100 --> 00:00:02,000\n안녕하세요\n\n" if english
            else "1\n00:00:00,100 --> 00:00:02,000\nHello\n\n"}
    meta.update(sub.write_srt_files(str(store.job_dir(job["id"])), "goblin", {
        "srt_text": meta["srt_text"], "ko_srt_text": meta["ko_srt_text"]}))
    meta["srt_name"] = os.path.basename(meta.get("srt_path") or "")
    meta["ko_srt_name"] = os.path.basename(meta.get("ko_srt_path") or "")
    store.finish(job["id"], path, meta)
    return store.get(job["id"])


def test_app_has_subtitle_checkbox_on_by_default():
    root = tempfile.mkdtemp(prefix="ytm_app_srt_")
    at = _fresh_app(root)
    assert not at.exception, at.exception
    boxes = {c.label: c for c in at.checkbox}
    label = next((k for k in boxes if "자막 파일(.srt)" in k), None)
    assert label, list(boxes)
    assert boxes[label].value is True


def test_completed_job_shows_korean_and_original_srt_downloads():
    root = tempfile.mkdtemp(prefix="ytm_app_srt_")
    job = _seed_job_with_srt(root, english=True)

    at = _fresh_app(root, query={"job": job["id"]})
    assert not at.exception, at.exception
    labels = [d.label for d in at.download_button]
    assert "⬇️ MP4 파일 다운로드" in labels
    assert any("한국어 자막" in lab for lab in labels), labels
    assert any("원어 자막" in lab for lab in labels), labels

    # 내려받는 파일 이름: 영상과 짝이 맞는 `goblin.ko.srt` / `goblin.srt`
    names = sub.srt_download_names(job["output_name"], job["meta"])
    assert names["ko"] == "goblin.ko.srt" and names["original"] == "goblin.srt", names


def test_srt_download_names_follow_korean_script():
    names = sub.srt_download_names("영상.mp4", {"srt_language": "ko"})
    assert names == {"ko": "영상.srt", "original": "영상.srt"}
    names = sub.srt_download_names("v.mp4", {"srt_language": "en",
                                             "ko_srt_name": "v.ko.srt", "srt_name": "v.srt"})
    assert names == {"ko": "v.ko.srt", "original": "v.srt"}


def test_korean_script_job_shows_single_subtitle_button():
    root = tempfile.mkdtemp(prefix="ytm_app_srt_")
    job = _seed_job_with_srt(root, english=False)

    at = _fresh_app(root, query={"job": job["id"]})
    labels = [d.label for d in at.download_button]
    assert any("한국어 자막" in lab for lab in labels), labels
    assert not any("원어 자막" in lab for lab in labels), labels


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
