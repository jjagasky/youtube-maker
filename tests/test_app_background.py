"""Streamlit 화면 테스트 — 백그라운드 생성 · 새로고침(?job=) 복구 · 미리보기/다운로드.

실제 TTS·ffmpeg 렌더는 돌리지 않고 `video_engine.build_video_sync`만 가짜로 바꿔 끼운다.
그 앞뒤의 UI 흐름(작업 생성 → 스레드 실행 → 진행률 표시 → 완성 패널 복구)은 실제 코드 경로를 탄다.

`python3 tests/test_app_background.py` (약 20~40초)
"""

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

    def fake_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None, output_path=None):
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

    def failing_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None, output_path=None):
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


def fake_fast_build(cfg, pixabay_key="", progress=None, overrides=None, meta=None, output_path=None):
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
