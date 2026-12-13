"""Streamlit 화면 테스트 — 백그라운드 생성 · 새로고침(?job=) 복구 · 미리보기/다운로드.

실제 TTS·ffmpeg 렌더는 돌리지 않고 `video_engine.build_video_sync`만 가짜로 바꿔 끼운다.
그 앞뒤의 UI 흐름(작업 생성 → 스레드 실행 → 진행률 표시 → 완성 패널 복구)은 실제 코드 경로를 탄다.

`python3 tests/test_app_background.py` (약 20~40초)
"""

import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import jobs as jm  # noqa: E402
import video_engine as ve  # noqa: E402

APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "youtube_app.py")
DONE_BUTTON_LABEL = "⬇️ MP4 파일 다운로드"

SMALL_SCRIPT = {
    "mode": "shorts",
    "output_name": "test_job.mp4",
    "channel_name": "테스트 채널",
    "title": "백그라운드 테스트 영상",
    "scenes": [
        {"keyword": "nature", "keywords": ["nature"], "heading": "장면 1",
         "narration": "테스트 문장입니다.", "subtitle": "테스트 자막"},
    ],
}


def tmp_root() -> str:
    return tempfile.mkdtemp(prefix="ytm_app_jobs_")


def make_tiny_mp4(path: str) -> str:
    subprocess.run(
        [ve.ffmpeg_exe(), "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
         "-t", "1", "-pix_fmt", "yuv420p", path],
        check=True, capture_output=True,
    )
    return path


def fresh_app(root: str, query: dict | None = None, session: dict | None = None) -> AppTest:
    """새 브라우저 세션처럼 앱을 처음부터 실행한다(작업 저장소 캐시는 비운다)."""
    os.environ["YTM_JOBS_DIR"] = str(root)
    st.cache_resource.clear()
    st.cache_data.clear()
    at = AppTest.from_file(APP_PATH, default_timeout=120)
    if query:
        at.query_params.update(query)
    for k, v in (session or {}).items():
        at.session_state[k] = v
    at.run()
    return at


def seed_done_job(root: str, title: str = "완성된 영상", fmt: str = "shorts") -> dict:
    store = jm.JobStore(root=root)
    job = store.create(title=title, format=fmt, output_name="done.mp4")
    store.mark_running(job["id"])
    path = store.output_path(job["id"], "done.mp4")
    make_tiny_mp4(path)
    store.finish(job["id"], path, {
        "duration": 12.3, "width": 1080, "height": 1920, "scenes": 1, "cuts": 2,
        "audio_duration": 12.3, "has_audio": True,
        "youtube_shorts": fmt == "shorts",
    })
    return store.get(job["id"])


def button_labels(at: AppTest) -> list[str]:
    return [b.label for b in at.button]


# ── 기본 화면 ───────────────────────────────────────────────────────────

def test_app_starts_with_no_jobs():
    at = fresh_app(tmp_root())
    assert not at.exception, at.exception
    assert any("자동 제작기" in t.value for t in at.title)
    assert "영상 만들기" in button_labels(at)
    assert any("최근 작업 0건" in str(e.label) for e in at.expander)


def test_invalid_json_shows_error_and_creates_no_job():
    root = tmp_root()
    at = fresh_app(root, session={"script_json": "{ 잘못된 JSON "})
    at.button(key="start_job").click().run()
    assert not at.exception, at.exception
    assert any("대본(JSON) 형식이 올바르지 않습니다" in e.value for e in at.error)
    assert jm.JobStore(root=root).recent(limit=5) == []


# ── 완성 작업 복구(새로고침 · ?job= 재방문) ─────────────────────────────

def test_completed_job_restores_video_and_download_from_query_param():
    root = tmp_root()
    job = seed_done_job(root, title="새로고침 후에도 보이는 영상")

    at = fresh_app(root, query={"job": job["id"]})
    assert not at.exception, at.exception
    assert at.get("video"), "완성 MP4 미리보기(st.video)가 없습니다"
    assert DONE_BUTTON_LABEL in [d.label for d in at.download_button]
    assert any("완성!" in s.value for s in at.success)
    assert any("새로고침 후에도 보이는 영상" in m.value for m in at.markdown)


def test_refresh_second_session_sees_same_job():
    root = tmp_root()
    job = seed_done_job(root)

    first = fresh_app(root, query={"job": job["id"]})
    second = fresh_app(root, query={"job": job["id"]})  # 새로고침 = 새 세션
    assert not second.exception, second.exception
    assert DONE_BUTTON_LABEL in [d.label for d in second.download_button]
    assert len(first.get("video")) == len(second.get("video")) == 1


def test_unknown_job_param_falls_back_to_editor():
    root = tmp_root()
    at = fresh_app(root, query={"job": "20260101-000000-ffffff"})
    assert not at.exception, at.exception
    assert "영상 만들기" in button_labels(at)
    assert not at.download_button


def test_done_panel_shows_shorts_warning():
    root = tmp_root()
    job = seed_done_job(root, fmt="shorts")
    at = fresh_app(root, query={"job": job["id"]})
    warnings = [w.value for w in at.warning]
    assert any("쇼츠" in w for w in warnings), warnings


def test_longform_done_panel_has_no_shorts_warning():
    root = tmp_root()
    job = seed_done_job(root, fmt="longform_720p")
    at = fresh_app(root, query={"job": job["id"]})
    assert DONE_BUTTON_LABEL in [d.label for d in at.download_button]
    assert not any("쇼츠로 분류" in w.value for w in at.warning)


# ── 실행 중 진행률 표시 ─────────────────────────────────────────────────

def test_running_job_shows_progress_and_message_then_stays_editable():
    root = tmp_root()
    store = jm.JobStore(root=root)
    job = store.create(title="진행 중인 영상", format="shorts", output_name="run.mp4")
    store.mark_running(job["id"])
    time.sleep(0.6)                     # job.json 기록은 0.5초에 한 번 → 확실히 반영되게
    store.update_progress(job["id"], 0.42, "장면 2/4 렌더링...")

    at = fresh_app(root, query={"job": job["id"]})
    assert not at.exception, at.exception
    assert at.progress, "진행률 표시가 없습니다"
    assert at.progress[0].value == 42, at.progress[0].value
    assert "장면 2/4 렌더링..." in at.progress[0].proto.text
    assert any("상태 확인" in label for label in button_labels(at)), button_labels(at)
    # 생성 중에도 대본 편집 화면은 그대로 살아 있어야 한다
    assert any("영상 만들기" in label for label in button_labels(at))
    assert at.text_area(key="script_json") is not None


def test_running_job_with_dead_server_pid_shows_error():
    root = tmp_root()
    store = jm.JobStore(root=root)
    job = store.create(title="중단된 영상")
    store.mark_running(job["id"])
    store._jobs[job["id"]]["pid"] = os.getpid() + 999          # 이전 프로세스가 남긴 기록
    store._jobs[job["id"]]["updated_at"] = time.time()
    store._write(store._jobs[job["id"]], force=True)
    store._active.discard(job["id"])

    at = fresh_app(root, query={"job": job["id"]})
    assert any("서버가 다시 시작" in e.value for e in at.error), [e.value for e in at.error]


# ── 버튼 → 백그라운드 스레드 → 완성 ────────────────────────────────────

def test_generate_button_starts_background_job_and_finishes():
    root = tmp_root()
    original = ve.build_video_sync
    calls = []

    def fake_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None, output_path=None, pexels_key="", **kwargs):
        calls.append({"title": cfg.get("title"), "format": (overrides or {}).get("format"),
                      "output_path": output_path})
        if progress:
            progress(0.3, "장면 1/1 음성 합성 중...")
        time.sleep(1.0)                                  # 실행 중 화면을 확인할 시간
        make_tiny_mp4(output_path)
        if progress:
            progress(1.0, "완성되었습니다!")
        meta.update({"duration": 13.0, "width": 1080, "height": 1920, "scenes": 1, "cuts": 2,
                     "audio_duration": 13.0, "has_audio": True, "youtube_shorts": True})
        return b""

    ve.build_video_sync = fake_build
    try:
        at = fresh_app(root, session={"script_json": __import__("json").dumps(SMALL_SCRIPT,
                                                                              ensure_ascii=False)})
        at.button(key="start_job").click().run()
        assert not at.exception, at.exception

        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "작업 ID가 URL(?job=)에 실리지 않았습니다"
        assert calls and calls[0]["output_path"].startswith(os.path.join(root, job_id))

        # 실행 중 화면: 진행률과 '영상 만드는 중' 안내
        assert at.progress, "실행 중 진행률이 표시되지 않습니다"
        assert any("영상 만드는 중" in m.value for m in at.markdown)

        # 스레드가 끝날 때까지 기다린다(UI는 폴링으로 상태를 읽는다)
        store = jm.JobStore(root=root)
        deadline = time.time() + 30
        status = "queued"
        while time.time() < deadline:
            got = store.get(job_id)
            status = got["status"] if got else "missing"
            if status in ("done", "error"):
                break
            time.sleep(0.1)
        assert status == "done", status

        at.run()
        assert not at.exception, at.exception
        assert DONE_BUTTON_LABEL in [d.label for d in at.download_button]
        assert at.get("video")
        assert any("완성!" in s.value for s in at.success)
        assert job_id in at.query_params.get("job", "")
    finally:
        ve.build_video_sync = original


def test_generate_failure_is_shown_in_panel():
    root = tmp_root()
    original = ve.build_video_sync

    def failing_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None, output_path=None, pexels_key="", **kwargs):
        if progress:
            progress(0.1, "장면 1/1 음성 합성 중...")
        raise RuntimeError("장면 1 음성 합성에 실패했습니다.")

    ve.build_video_sync = failing_build
    try:
        at = fresh_app(root, session={"script_json": __import__("json").dumps(SMALL_SCRIPT,
                                                                              ensure_ascii=False)})
        at.button(key="start_job").click().run()
        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("error", "done"):
            time.sleep(0.05)

        at.run()
        assert any("음성 합성에 실패했습니다" in e.value for e in at.error), [e.value for e in at.error]
        assert DONE_BUTTON_LABEL not in [d.label for d in at.download_button]
    finally:
        ve.build_video_sync = original


# ── 대본 비우기 (전체 지우기 버튼 · 제작 시작 시 자동 비우기) ────────────

def script_value(at: AppTest) -> str:
    return at.text_area(key="script_json").value


def fake_fast_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None, output_path=None, pexels_key="", **kwargs):
    """TTS·ffmpeg 없이 바로 끝나는 가짜 렌더(자동 비우기 흐름 확인용)."""
    if progress:
        progress(0.5, "장면 1/1 렌더링...")
    make_tiny_mp4(output_path)
    meta.update({"duration": 12.0, "width": 1080, "height": 1920, "scenes": 1, "cuts": 2,
                 "audio_duration": 12.0, "has_audio": True, "youtube_shorts": True})
    return b""


def test_clear_button_empties_script_and_does_not_refill_sample():
    at = fresh_app(tmp_root(), session={"script_json": "{ 남아 있는 대본 }"})
    assert "🧹 대본 전체 지우기" in button_labels(at)

    at.button(key="clear_script").click().run()
    assert not at.exception, at.exception
    assert script_value(at) == "", repr(script_value(at))

    # 한 번 더 실행해도 예시 대본이 기본값으로 되살아나지 않는다.
    at.run()
    assert not at.exception, at.exception
    assert script_value(at) == "", repr(script_value(at))


def test_sample_fill_button_still_refills_after_clear():
    at = fresh_app(tmp_root())
    at.button(key="clear_script").click().run()
    assert script_value(at) == ""

    fills = [b for b in at.button if "예시 채우기" in b.label]
    assert len(fills) == 2, button_labels(at)
    fills[0].click().run()
    assert not at.exception, at.exception
    assert "scenes" in script_value(at)


def test_auto_clear_checkbox_is_on_by_default():
    at = fresh_app(tmp_root())
    boxes = [c for c in at.checkbox if "자동 비우기" in c.label]
    assert boxes, [c.label for c in at.checkbox]
    assert boxes[0].value is True


def test_successful_start_clears_script_by_default():
    root = tmp_root()
    original = ve.build_video_sync
    ve.build_video_sync = fake_fast_build
    try:
        at = fresh_app(root, session={
            "script_json": __import__("json").dumps(SMALL_SCRIPT, ensure_ascii=False)})
        before = script_value(at)
        assert "scenes" in before

        at.button(key="start_job").click().run()
        assert not at.exception, at.exception

        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "작업이 시작되지 않았습니다"
        assert script_value(at) == "", repr(script_value(at))
        assert any("대본을 비웠습니다" in c.value for c in at.caption)

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        assert store.get(job_id)["status"] == "done"
    finally:
        ve.build_video_sync = original


def test_auto_clear_off_keeps_script_after_start():
    root = tmp_root()
    original = ve.build_video_sync
    ve.build_video_sync = fake_fast_build
    try:
        text = __import__("json").dumps(SMALL_SCRIPT, ensure_ascii=False)
        at = fresh_app(root, session={"script_json": text, "auto_clear_script": False})
        assert [c for c in at.checkbox if "자동 비우기" in c.label][0].value is False

        at.button(key="start_job").click().run()
        assert not at.exception, at.exception
        assert script_value(at) == text
        job_id = at.query_params.get("job")
        assert job_id, "작업이 시작되지 않았습니다"
    finally:
        ve.build_video_sync = original


def test_invalid_json_is_kept_even_with_auto_clear_on():
    root = tmp_root()
    at = fresh_app(root, session={"script_json": "{ 잘못된 JSON "})
    assert [c for c in at.checkbox if "자동 비우기" in c.label][0].value is True

    at.button(key="start_job").click().run()
    assert not at.exception, at.exception
    assert any("대본(JSON) 형식이 올바르지 않습니다" in e.value for e in at.error)
    assert script_value(at) == "{ 잘못된 JSON ", "오타를 고칠 수 있게 대본이 남아야 합니다"
    assert jm.JobStore(root=root).recent(limit=5) == []
    assert not any("대본을 비웠습니다" in c.value for c in at.caption)


def test_empty_scenes_keeps_script():
    root = tmp_root()
    text = __import__("json").dumps({"title": "장면 없음", "scenes": []}, ensure_ascii=False)
    at = fresh_app(root, session={"script_json": text})
    at.button(key="start_job").click().run()
    assert not at.exception, at.exception
    assert any("장면이 하나도 없습니다" in e.value for e in at.error)
    assert script_value(at) == text


# ── 📂 대본 JSON 파일 업로드 ───────────────────────────────────────────
UPLOADED_SCRIPT = {
    "mode": "shorts",
    "output_name": "uploaded.mp4",
    "channel_name": "업로드 테스트",
    "title": "올린 파일로 만든 영상",
    "scenes": [
        {"keyword": "sea", "keywords": ["sea"], "heading": "장면 1",
         "narration": "올린 파일의 대본입니다.", "subtitle": "올린 파일"},
    ],
}
UPLOADER_KEY = "script_upload"


def json_bytes(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")


def upload_script(at: AppTest, name: str, data: bytes, runs: int = 1) -> AppTest:
    at.file_uploader(key=UPLOADER_KEY).set_value((name, data, "application/json"))
    for _ in range(runs):
        at.run()
    return at


def test_upload_widget_accepts_only_json():
    at = fresh_app(tmp_root())
    assert not at.exception, at.exception
    uploader = at.file_uploader(key=UPLOADER_KEY)
    assert uploader.label == "📂 대본 JSON 파일 불러오기"
    assert uploader.allowed_type == [".json"], uploader.allowed_type
    assert "scenes" in script_value(at), "업로드 전에는 예시 대본이 그대로 있어야 합니다"


def test_json_upload_fills_script_and_shows_note():
    at = fresh_app(tmp_root())
    upload_script(at, "draft.json", json_bytes(UPLOADED_SCRIPT))
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]

    value = script_value(at)
    assert "올린 파일로 만든 영상" in value, value[:200]
    assert json.loads(value)["scenes"][0]["narration"] == "올린 파일의 대본입니다."
    assert any("draft.json" in c.value and "불러왔습니다" in c.value for c in at.caption), \
        [c.value for c in at.caption]


def test_json_upload_applies_only_once_and_keeps_later_edits():
    """같은 파일이 업로더에 남아 있어도 매 실행마다 다시 덮어쓰지 않는다(무한 rerun 없음)."""
    at = fresh_app(tmp_root())
    upload_script(at, "draft.json", json_bytes(UPLOADED_SCRIPT))
    assert "올린 파일로 만든 영상" in script_value(at)

    at.text_area(key="script_json").set_value("{ 사용자가 직접 고친 대본 }")
    at.run()
    at.run()
    assert not at.exception, at.exception
    assert script_value(at) == "{ 사용자가 직접 고친 대본 }", script_value(at)
    # 안내 문구도 한 번만 뜨고 사라져야 한다.
    assert not any("불러왔습니다" in c.value for c in at.caption), [c.value for c in at.caption]


def test_clear_button_after_upload_keeps_script_empty():
    at = fresh_app(tmp_root())
    upload_script(at, "draft.json", json_bytes(UPLOADED_SCRIPT))
    assert "올린 파일로 만든 영상" in script_value(at)

    at.button(key="clear_script").click().run()
    assert not at.exception, at.exception
    assert script_value(at) == "", repr(script_value(at))

    # 업로더에 파일이 그대로 남아 있어도 다시 채우지 않는다.
    at.run()
    at.run()
    assert script_value(at) == "", repr(script_value(at))


def test_same_file_refills_after_removing_it_from_uploader():
    at = fresh_app(tmp_root())
    upload_script(at, "draft.json", json_bytes(UPLOADED_SCRIPT))
    at.button(key="clear_script").click().run()
    assert script_value(at) == ""

    at.file_uploader(key=UPLOADER_KEY).clear()
    at.run()
    upload_script(at, "draft.json", json_bytes(UPLOADED_SCRIPT))
    assert "올린 파일로 만든 영상" in script_value(at), script_value(at)[:120]


def test_new_file_replaces_previous_script():
    at = fresh_app(tmp_root())
    upload_script(at, "draft.json", json_bytes(UPLOADED_SCRIPT))

    second = dict(UPLOADED_SCRIPT, title="두 번째 파일로 만든 영상")
    upload_script(at, "second.json", json_bytes(second))
    assert not at.exception, at.exception
    assert "두 번째 파일로 만든 영상" in script_value(at)
    assert "올린 파일로 만든 영상" not in script_value(at)


def test_broken_utf8_upload_shows_error_and_keeps_script():
    at = fresh_app(tmp_root())
    before = script_value(at)
    upload_script(at, "깨진파일.json", b'{"title": "\xff\xfe\x81"}')
    assert not at.exception, at.exception
    assert any("열지 못했습니다" in e.value for e in at.error), [e.value for e in at.error]
    assert script_value(at) == before, "깨진 파일은 대본을 건드리지 않아야 합니다"
    assert not any("불러왔습니다" in c.value for c in at.caption)


def test_non_json_upload_shows_error_and_keeps_script():
    at = fresh_app(tmp_root())
    before = script_value(at)
    upload_script(at, "메모.json", "JSON이 아닌 그냥 텍스트".encode("utf-8"))
    assert not at.exception, at.exception
    assert any("JSON 형식이 아닙니다" in e.value for e in at.error), [e.value for e in at.error]
    assert script_value(at) == before


def test_uploaded_script_can_start_a_job():
    root = tmp_root()
    original = ve.build_video_sync
    ve.build_video_sync = fake_fast_build
    try:
        at = fresh_app(root)
        upload_script(at, "draft.json", json_bytes(UPLOADED_SCRIPT))
        at.button(key="start_job").click().run()
        assert not at.exception, at.exception
        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "올린 대본으로 작업이 시작되지 않았습니다"

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        started = store.get(job_id)
        assert started["status"] == "done", started
        assert started.get("title") == "올린 파일로 만든 영상", started.get("title")
    finally:
        ve.build_video_sync = original


# ── 저장된 API 키(Secrets·환경변수) 자동 사용 ──────────────────────────

def test_saved_env_keys_are_used_without_typing():
    """PIXABAY_API_KEY·PEXELS_API_KEY가 저장돼 있으면 입력창이 비어 있어도 그 키를 쓴다."""
    root = tmp_root()
    original = ve.build_video_sync
    seen = {}

    def capture_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None,
                      output_path=None, pexels_key="", **kwargs):
        seen["pixabay"] = pixabay_key
        seen["pexels"] = pexels_key
        make_tiny_mp4(output_path)
        meta.update({"duration": 12.0, "width": 1080, "height": 1920, "scenes": 1, "cuts": 2,
                     "audio_duration": 12.0, "has_audio": True, "youtube_shorts": True})
        return b""

    os.environ["PIXABAY_API_KEY"] = "env-pixabay-key"
    os.environ["PEXELS_API_KEY"] = "env-pexels-key"
    ve.build_video_sync = capture_build
    try:
        at = fresh_app(root, session={
            "script_json": json.dumps(SMALL_SCRIPT, ensure_ascii=False)})
        assert not at.exception, at.exception
        caps = "\n".join(c.value for c in at.caption)
        assert caps.count("저장된 Secrets 키를 사용 중입니다") == 2, caps
        assert at.text_input(key="pixabay_key_input").value == ""

        at.button(key="start_job").click().run()
        assert not at.exception, at.exception
        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "작업이 시작되지 않았습니다"

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        assert store.get(job_id)["status"] == "done", store.get(job_id)
    finally:
        ve.build_video_sync = original
        os.environ.pop("PIXABAY_API_KEY", None)
        os.environ.pop("PEXELS_API_KEY", None)

    assert seen.get("pixabay") == "env-pixabay-key", seen
    assert seen.get("pexels") == "env-pexels-key", seen


def test_typed_key_overrides_saved_key():
    root = tmp_root()
    original = ve.build_video_sync
    seen = {}

    def capture_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None,
                      output_path=None, pexels_key="", **kwargs):
        seen["pixabay"] = pixabay_key
        make_tiny_mp4(output_path)
        meta.update({"duration": 12.0, "width": 1080, "height": 1920, "scenes": 1, "cuts": 2,
                     "audio_duration": 12.0, "has_audio": True, "youtube_shorts": True})
        return b""

    os.environ["PIXABAY_API_KEY"] = "env-pixabay-key"
    ve.build_video_sync = capture_build
    try:
        at = fresh_app(root, session={
            "script_json": json.dumps(SMALL_SCRIPT, ensure_ascii=False)})
        at.text_input(key="pixabay_key_input").input("  typed-key  ").run()
        assert not at.exception, at.exception
        assert any("저장된 Secrets 키를 사용 중입니다" in c.value for c in at.caption)

        at.button(key="start_job").click().run()
        assert not at.exception, at.exception
        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "작업이 시작되지 않았습니다"

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        assert store.get(job_id)["status"] == "done", store.get(job_id)
    finally:
        ve.build_video_sync = original
        os.environ.pop("PIXABAY_API_KEY", None)

    assert seen.get("pixabay") == "typed-key", "입력창에 넣은 키가 저장된 키를 덮어써야 합니다"


def test_no_saved_key_shows_no_caption_and_uses_empty_key():
    os.environ.pop("PIXABAY_API_KEY", None)
    os.environ.pop("PEXELS_API_KEY", None)
    at = fresh_app(tmp_root(), session={
        "script_json": json.dumps(SMALL_SCRIPT, ensure_ascii=False)})
    assert not at.exception, at.exception
    caps = "\n".join(c.value for c in at.caption)
    assert "저장된 Secrets 키를 사용 중입니다" not in caps
    assert "키가 없으면 깔끔한 카드 배경으로 제작됩니다" in caps


# ── 최근 작업 목록 ──────────────────────────────────────────────────────

def test_recent_list_shows_jobs_and_opens_one():
    root = tmp_root()
    older = seed_done_job(root, title="첫 번째 영상")
    time.sleep(1.05)
    newer = seed_done_job(root, title="두 번째 영상")

    at = fresh_app(root)
    assert not at.exception, at.exception
    assert any("최근 작업 2건" in str(e.label) for e in at.expander)
    marks = "\n".join(m.value for m in at.markdown)
    assert "첫 번째 영상" in marks and "두 번째 영상" in marks

    at.button(key=f"open_{older['id']}").click().run()
    assert not at.exception, at.exception
    assert DONE_BUTTON_LABEL in [d.label for d in at.download_button]
    assert any("첫 번째 영상" in m.value for m in at.markdown)
    assert at.query_params.get("job") == older["id"]


def test_close_job_button_returns_to_editor():
    root = tmp_root()
    job = seed_done_job(root)
    at = fresh_app(root, query={"job": job["id"]})
    at.button(key="close_job").click().run()
    assert not at.exception, at.exception
    assert DONE_BUTTON_LABEL not in [d.label for d in at.download_button]
    assert "job" not in at.query_params


# ── 🖼️ 장면 이미지 업로드 (내 이미지로 만들기) ─────────────────────────
IMAGE_UPLOADER_KEY = "scene_images"
UPLOAD_LABEL = "🖼️ 내 이미지로 영상 만들기"
HYBRID_LABEL = "✨ 내 이미지 + 스톡 영상 혼합 (AI 연상)"


def png_bytes(color=(200, 40, 40), size=(320, 560), name_fmt="PNG") -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=name_fmt)
    return buf.getvalue()


def upload_images(at: AppTest, files) -> AppTest:
    at.file_uploader(key=IMAGE_UPLOADER_KEY).set_value(files)
    at.run()
    return at


def clear_gemini_env() -> None:
    """이 샌드박스/CI에 GEMINI_API_KEY 환경변수가 남아 있어도 '키 없음' 흐름을 검사할 수 있게 지운다."""
    os.environ.pop("GEMINI_API_KEY", None)


def has_widget(collection, key: str) -> bool:
    """위젯이 화면에 있는지(AppTest는 없는 키를 찾으면 KeyError를 낸다)."""
    try:
        collection(key)
        return True
    except KeyError:
        return False


def test_image_uploader_accepts_png_jpg_webp_and_shows_my_image_mode():
    clear_gemini_env()
    at = fresh_app(tmp_root())
    assert not at.exception, at.exception
    uploader = at.file_uploader(key=IMAGE_UPLOADER_KEY)
    assert sorted(uploader.allowed_type) == [".jpeg", ".jpg", ".png", ".webp"], uploader.allowed_type
    assert uploader.accept_multiple_files is True

    at = upload_images(at, [("a.png", png_bytes(), "image/png"),
                            ("b.png", png_bytes((40, 40, 200)), "image/png")])
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    assert at.radio(key="bg_source").value == UPLOAD_LABEL, "이미지를 올리면 내 이미지 모드가 기본입니다"
    assert at.checkbox(key="auto_match_images").value is True, "AI 자동 맞춤은 기본 켜짐"
    assert has_widget(at.text_input, "gemini_key_input") is True
    caps = "\n".join(c.value for c in at.caption)
    assert "올린 순서" in caps, caps


def test_image_mode_hides_stock_api_key_inputs():
    clear_gemini_env()
    at = fresh_app(tmp_root())
    at = upload_images(at, [("a.png", png_bytes(), "image/png")])
    assert has_widget(at.text_input, "pixabay_key_input") is False, "내 이미지 모드에서는 Pixabay 키가 필요 없다"
    caps = "\n".join(c.value for c in at.caption)
    assert "배경 영상 API 키가 필요 없습니다" in caps


def test_broken_image_file_is_reported_and_excluded():
    clear_gemini_env()
    at = fresh_app(tmp_root())
    at = upload_images(at, [("good.png", png_bytes(), "image/png"),
                            ("bad.png", b"not an image", "image/png")])
    assert any("열 수 없어 제외" in e.value and "bad.png" in e.value for e in at.error), \
        [e.value for e in at.error]


def test_starting_with_images_passes_paths_to_engine_and_saves_them():
    clear_gemini_env()
    root = tmp_root()
    original = ve.build_video_sync
    seen: dict = {}

    def capture_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None,
                      output_path=None, pexels_key="", **kwargs):
        seen.update(kwargs)
        # 스레드는 지금 이 순간 이미지 파일을 읽을 수 있어야 한다
        seen["paths_exist_at_build"] = all(os.path.exists(p) for p in (kwargs.get("image_paths") or []))
        make_tiny_mp4(output_path)
        meta.update({"duration": 8.0, "width": 1080, "height": 1920, "scenes": 2, "cuts": 2,
                     "audio_duration": 8.0, "has_audio": True, "youtube_shorts": True,
                     "image_mode": True, "image_count": 2, "transitions": 1, "transition": "fade",
                     "image_source": "fallback", "image_note": "Gemini 키가 없어 올린 순서대로 배치했습니다."})
        return b""

    ve.build_video_sync = capture_build
    try:
        at = fresh_app(root, session={
            "script_json": json.dumps(SMALL_SCRIPT, ensure_ascii=False)})
        at = upload_images(at, [("one.png", png_bytes(), "image/png"),
                                ("two.png", png_bytes((30, 180, 60)), "image/png")])
        at.button(key="start_job").click().run()
        assert not at.exception, at.exception

        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "작업이 시작되지 않았습니다"

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        assert store.get(job_id)["status"] == "done", store.get(job_id)

        paths = seen.get("image_paths") or []
        assert len(paths) == 2, paths
        assert seen.get("paths_exist_at_build") is True, "스레드가 읽을 수 있게 파일로 남아 있어야 합니다"
        assert all(p.startswith(os.path.join(root, job_id)) for p in paths), paths
        assert not any(os.path.exists(p) for p in paths), "렌더가 끝나면 업로드 이미지는 정리됩니다"
        assert seen.get("gemini_key") == ""          # 입력하지 않았으므로 빈 값 → 올린 순서로 폴백
        assert seen.get("auto_match_images") is True

        at.run()
        assert not at.exception, at.exception
        caps = "\n".join(c.value for c in at.caption)
        assert "업로드 이미지 2장" in caps and "fade" in caps, caps
        assert "올린 순서대로" in caps, caps
    finally:
        ve.build_video_sync = original


def test_typed_gemini_key_is_passed_to_engine():
    root = tmp_root()
    original = ve.build_video_sync
    seen: dict = {}

    def capture_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None,
                      output_path=None, pexels_key="", **kwargs):
        seen.update(kwargs)
        make_tiny_mp4(output_path)
        meta.update({"duration": 8.0, "width": 1080, "height": 1920, "scenes": 1, "cuts": 1,
                     "audio_duration": 8.0, "has_audio": True, "youtube_shorts": True})
        return b""

    ve.build_video_sync = capture_build
    try:
        at = fresh_app(root, session={
            "script_json": json.dumps(SMALL_SCRIPT, ensure_ascii=False)})
        at = upload_images(at, [("one.png", png_bytes(), "image/png")])
        at.text_input(key="gemini_key_input").input("  gemini-typed  ").run()
        at.button(key="start_job").click().run()
        assert not at.exception, at.exception

        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        assert seen.get("gemini_key") == "gemini-typed", seen
    finally:
        ve.build_video_sync = original


def test_auto_match_off_skips_gemini_key_input():
    clear_gemini_env()
    at = fresh_app(tmp_root())
    at = upload_images(at, [("a.png", png_bytes(), "image/png")])
    at.checkbox(key="auto_match_images").uncheck().run()
    assert not at.exception, at.exception
    assert has_widget(at.text_input, "gemini_key_input") is False
    caps = "\n".join(c.value for c in at.caption)
    assert "올린 순서 그대로" in caps


# ── ✨ 내 이미지 + 스톡 영상 혼합 (AI 연상) ─────────────────────────────

def test_hybrid_option_is_offered_with_upload_and_default_stays_my_images():
    clear_gemini_env()
    at = fresh_app(tmp_root())
    assert has_widget(at.radio, "bg_source") is False, "이미지를 올리기 전에는 배경 소스 선택이 없습니다"

    at = upload_images(at, [("a.png", png_bytes(), "image/png")])
    radio = at.radio(key="bg_source")
    assert list(radio.options) == [UPLOAD_LABEL, HYBRID_LABEL, "🎬 스톡 영상 (Pixabay · Pexels)"], radio.options
    assert radio.value == UPLOAD_LABEL, "기본값은 기존처럼 내 이미지 모드입니다"


def test_hybrid_mode_shows_gemini_and_stock_key_inputs():
    clear_gemini_env()
    at = fresh_app(tmp_root())
    at = upload_images(at, [("a.png", png_bytes(), "image/png")])
    at.radio(key="bg_source").set_value(HYBRID_LABEL).run()
    assert not at.exception, at.exception

    assert has_widget(at.checkbox, "hybrid_ai") is True
    assert has_widget(at.text_input, "gemini_key_input") is True, "혼합 모드는 Gemini 키 안내가 필요합니다"
    assert has_widget(at.text_input, "pixabay_key_input") is True, "혼합 모드는 스톡 키 입력창도 보여야 합니다"
    caps = "\n".join(c.value for c in at.caption)
    assert "혼합 모드" in caps and "연상" in caps, caps

    # AI 연상을 끄면 Gemini 키 입력창은 사라지고, 대본 keywords로 찾는다고 안내한다.
    at.checkbox(key="hybrid_ai").uncheck().run()
    assert has_widget(at.text_input, "gemini_key_input") is False
    assert "대본 keywords" in "\n".join(c.value for c in at.caption)


def test_hybrid_mode_passes_mix_flag_and_shows_stock_summary():
    clear_gemini_env()
    root = tmp_root()
    original = ve.build_video_sync
    seen: dict = {}

    def capture_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None,
                      output_path=None, pexels_key="", **kwargs):
        seen.update(kwargs)
        make_tiny_mp4(output_path)
        meta.update({"duration": 9.0, "width": 1080, "height": 1920, "scenes": 2, "cuts": 4,
                     "audio_duration": 9.0, "has_audio": True, "youtube_shorts": True,
                     "image_mode": True, "image_count": 2, "images_used": 2,
                     "transitions": 3, "transition": "fade",
                     "hybrid_mode": True, "hybrid_stock_clips": 2, "hybrid_stock_scenes": 2,
                     "hybrid_scene_cuts": [2, 2],
                     "hybrid_queries": [["door open", "hallway"], ["brain network", "neuron"]],
                     "image_note": "Gemini가 이미지를 배치하고 스톡 검색어 4개를 연상했습니다."})
        return b""

    ve.build_video_sync = capture_build
    try:
        at = fresh_app(root, session={
            "script_json": json.dumps(SMALL_SCRIPT, ensure_ascii=False)})
        at = upload_images(at, [("one.png", png_bytes(), "image/png"),
                                ("two.png", png_bytes((30, 180, 60)), "image/png")])
        at.radio(key="bg_source").set_value(HYBRID_LABEL).run()
        at.button(key="start_job").click().run()
        assert not at.exception, at.exception

        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "작업이 시작되지 않았습니다"

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        assert store.get(job_id)["status"] == "done", store.get(job_id)
        assert seen.get("mix_stock_with_images") is True, seen
        assert seen.get("auto_match_images") is True
        assert len(seen.get("image_paths") or []) == 2

        at.run()
        assert not at.exception, at.exception
        caps = "\n".join(c.value for c in at.caption)
        assert "업로드 이미지 2장" in caps, caps
        assert "연상 스톡 클립 2컷" in caps, caps
        assert "AI 연상 검색어: door open, hallway" in caps, caps
    finally:
        ve.build_video_sync = original


# ── 대본 JSON: 끝 쉼표·스마트 따옴표·코드블록 복구 (2026-12-12) ──────────

def test_mobile_paste_script_with_trailing_comma_and_smart_quotes_starts_job():
    """폰에서 붙여넣은 대본(스마트 따옴표·끝 쉼표·코드블록)도 그대로 영상 제작까지 간다."""
    root = tmp_root()
    original = ve.build_video_sync
    ve.build_video_sync = fake_fast_build
    text = (
        "```json\n{\n"
        "  “title”: “스마트 따옴표 대본”,\n"
        "  “output_name”: “fox.mp4”,\n"
        "  “scenes”: [\n"
        "    {“heading”: “장면 1”, “narration”: “첫 문장이에요.”},\n"
        "  ],\n"
        "}\n```"
    )
    try:
        at = fresh_app(root, session={"script_json": text})
        assert not at.exception, at.exception
        assert not at.error, [e.value for e in at.error]
        caps = "\n".join(c.value for c in at.caption)
        assert "자동으로 고쳐" in caps, caps
        assert [m.value or m.label for m in at.metric], "장면·분량 미리보기가 나와야 합니다"

        at.button(key="start_job").click().run()
        assert not at.exception, at.exception
        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "보정된 대본으로 작업이 시작되지 않았습니다"

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        job = store.get(job_id)
        assert job["status"] == "done", job
        assert job["title"] == "스마트 따옴표 대본", job["title"]
    finally:
        ve.build_video_sync = original


def test_broken_json_shows_line_number_and_hint():
    """정말 구조가 깨진 대본은 어느 줄이 문제인지 안내한다(쉼표가 빠진 5번째 줄)."""
    text = ('{\n  "title": "제목",\n  "scenes": [\n'
            '    {"heading": "장면 1"}\n    {"heading": "장면 2"}\n  ]\n}')
    at = fresh_app(tmp_root(), session={"script_json": text})
    at.button(key="start_job").click().run()
    assert not at.exception, at.exception
    errs = "\n".join(e.value for e in at.error)
    assert "대본(JSON) 형식이 올바르지 않습니다" in errs, errs
    assert "번째 줄" in errs and "💡" in errs, errs
    assert "^" in errs, "문제 지운에 ^ 표시가 있어야 합니다: " + errs


def test_image_save_failure_reason_reaches_job_card():
    """이미지 저장 실패 시 예전의 '다시 시도'만이 아니라 진짜 원인(파일명·사유)이 남는다."""
    clear_gemini_env()
    root = tmp_root()
    original = jm.JobStore.save_uploaded_images

    def boom(self, job_id, files, subdir="images"):
        raise jm.ImageSaveError("작업 폴더에 쓸 수 없습니다",
                                [("a.png", "저장 공간이 부족합니다(ENOSPC)")])

    jm.JobStore.save_uploaded_images = boom
    try:
        at = fresh_app(root, session={
            "script_json": json.dumps(SMALL_SCRIPT, ensure_ascii=False)})
        at = upload_images(at, [("a.png", png_bytes(), "image/png")])
        at.button(key="start_job").click().run()
        assert not at.exception, at.exception

        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "작업 레코드가 만들어져야 합니다(실패 이유를 보여 주려면)"
        job = jm.JobStore(root=root).get(job_id)
        assert job["status"] == "error", job
        assert "저장 공간이 부족" in job["error"], job["error"]
        assert "a.png" in job["error"], job["error"]

        at.run()   # 화면 카드에도 같은 원인이 보이는지
        errs = "\n".join(e.value for e in at.error)
        assert "업로드 이미지를 임시 폴더에 저장하지 못했습니다" in errs, errs
        assert "ENOSPC" in errs, errs
    finally:
        jm.JobStore.save_uploaded_images = original


# ── 영어 대본 → 영어 원어민 음성 자동 전환 (2026-12-13) ────────────────
ENGLISH_SCRIPT = {
    "mode": "longform",
    "format": "longform_720p",
    "language": "en",
    "voice": "en-US-AndrewNeural",
    "rate": "0%",
    "pitch": "0Hz",
    "title": "The Dark Truth Behind Kongjwi and Patjwi",
    "output_name": "en.mp4",
    "scenes": [
        {"heading": "The Cold Night",
         "narration": "We all grew up thinking Kongjwi and Patjwi was a sweet fairy tale.",
         "subtitle": "A chilling original legend."},
    ],
}


def test_english_script_shows_native_voice_and_passes_it_to_engine():
    """영어 대본 + 기본 톤 프리셋 → 화면 안내도 엔진에 넘기는 값도 영어 원어민 음성."""
    root = tmp_root()
    original = ve.build_video_sync
    seen: dict = {}

    def capture_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None,
                      output_path=None, pexels_key="", **kwargs):
        seen["opts"] = ve.resolve_options(cfg, overrides)
        make_tiny_mp4(output_path)
        meta.update({"duration": 12.0, "width": 1280, "height": 720, "scenes": 1, "cuts": 1,
                     "audio_duration": 12.0, "has_audio": True, "youtube_shorts": False,
                     "voice": seen["opts"]["voice"],
                     "voice_label": ve.voice_label(seen["opts"]["voice"]),
                     "rate_pct": seen["opts"]["rate_pct"], "pitch_hz": seen["opts"]["pitch_hz"]})
        return b""

    ve.build_video_sync = capture_build
    try:
        at = fresh_app(root, session={"script_json": json.dumps(ENGLISH_SCRIPT, ensure_ascii=False)})
        assert not at.exception, at.exception

        # 음성 선택지에 영어 원어민 목소리가 있고, 실제 적용될 음성으로 Andrew가 안내된다.
        voice_box = [sb for sb in at.selectbox if sb.label == "음성"][0]
        assert any("Andrew" in opt for opt in voice_box.options), voice_box.options
        caps = "\n".join(c.value for c in at.caption)
        assert "Andrew" in caps and "영어 대본이라 원어민 음성 자동 적용" in caps, caps
        assert "현수" not in caps, caps

        at.button(key="start_job").click().run()
        assert not at.exception, at.exception
        job_id = at.query_params.get("job")
        job_id = job_id[0] if isinstance(job_id, list) else job_id
        assert job_id, "영어 대본으로 작업이 시작되지 않았습니다"

        store = jm.JobStore(root=root)
        deadline = time.time() + 20
        while time.time() < deadline and store.get(job_id)["status"] not in ("done", "error"):
            time.sleep(0.05)
        assert store.get(job_id)["status"] == "done", store.get(job_id)

        # 엔진이 실제로 받은 값: 한국어 목소리가 아니라 JSON의 영어 음성 + 0%/0Hz
        assert seen["opts"]["voice"] == "en-US-AndrewNeural", seen["opts"]
        assert seen["opts"]["rate_pct"] == 0 and seen["opts"]["pitch_hz"] == 0, seen["opts"]

        at.run()
        assert not at.exception, at.exception
        done_caps = "\n".join(c.value for c in at.caption)
        assert "음성: 🇺🇸 Andrew" in done_caps and "0%" in done_caps, done_caps
    finally:
        ve.build_video_sync = original


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            started = time.time()
            try:
                fn()
                print(f"PASS {name} ({time.time() - started:.1f}s)")
            except AssertionError as e:
                failures += 1
                print(f"FAIL {name}: {e}")
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"ERROR {name}: {type(e).__name__}: {e}")
    print("실패:", failures)
    sys.exit(1 if failures else 0)
