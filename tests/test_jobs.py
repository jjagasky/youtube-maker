"""백그라운드 작업 저장소(jobs.py) 단위 테스트 — 새로고침 복구·진행률·정리 정책.

`python3 tests/test_jobs.py` (또는 `python3 -m pytest tests/test_jobs.py -q`)
"""

import io
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jobs as jm  # noqa: E402


class FakeClock:
    """테스트에서 시간을 마음대로 흘려보내기 위한 시계."""

    def __init__(self, t: float = 1_000_000.0):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t

    def tick(self, seconds: float = 1.0) -> float:
        self.t += float(seconds)
        return self.t


def make_store(clock=None, **kw):
    root = tempfile.mkdtemp(prefix="ytm_jobs_")
    return jm.JobStore(root=root, clock=clock or FakeClock(), **kw), root


def write_dummy_mp4(store, job_id, name="video.mp4", size=2048) -> str:
    path = store.output_path(job_id, name)
    with open(path, "wb") as f:
        f.write(b"\x00" * size)
    return path


def done_job(store, title="테스트 영상", fmt="shorts", name="video.mp4", meta=None):
    job = store.create(title=title, format=fmt, mode="longform" if fmt.startswith("long") else "shorts",
                       output_name=name)
    store.mark_running(job["id"])
    path = write_dummy_mp4(store, job["id"], name)
    store.finish(job["id"], path, meta or {"duration": 12.5, "width": 1080, "height": 1920,
                                           "scenes": 1, "cuts": 2, "youtube_shorts": True})
    return store.get(job["id"])


# ── 작업 ID · 파일명 ────────────────────────────────────────────────────

def test_job_id_shape_and_uniqueness():
    ids = {jm.new_job_id() for _ in range(40)}
    assert len(ids) == 40
    for job_id in ids:
        assert jm._JOB_ID_RE.match(job_id), job_id
        assert len(job_id) <= 64


def test_safe_file_name_keeps_only_the_file_name():
    assert jm.safe_file_name("../../etc/passwd") == "passwd.mp4"
    assert jm.safe_file_name("a/b\\c.mp4") == "c.mp4"
    assert jm.safe_file_name("금리_영상.mp4") == "금리_영상.mp4"
    assert jm.safe_file_name("") == "video.mp4"
    assert jm.safe_file_name("제목") == "제목.mp4"
    assert len(jm.safe_file_name("가" * 500)) <= 124


def test_output_path_never_leaves_job_dir():
    store, root = make_store()
    job = store.create(title="t")
    path = store.output_path(job["id"], "../../evil.mp4")
    assert os.path.dirname(path) == os.path.join(root, job["id"])
    assert path.endswith("evil.mp4")


# ── 생성 · 진행률 · 완료 ────────────────────────────────────────────────

def test_create_writes_job_folder_and_queued_status():
    store, root = make_store()
    job = store.create(title="방에 들어가자마자 까먹는 이유\n둘째 줄", format="shorts",
                       output_name="brain.mp4", script_chars=512)

    assert job["status"] == jm.STATUS_QUEUED
    assert job["progress"] == 0.0
    assert job["pid"] == os.getpid()
    assert job["title"] == "방에 들어가자마자 까먹는 이유\n둘째 줄"
    assert job["output_name"] == "brain.mp4"
    assert os.path.isdir(os.path.join(root, job["id"]))
    on_disk = json.load(open(os.path.join(root, job["id"], "job.json"), encoding="utf-8"))
    assert on_disk["id"] == job["id"] and on_disk["status"] == jm.STATUS_QUEUED


def test_progress_is_clamped_and_message_saved():
    clock = FakeClock()
    store, root = make_store(clock)
    job = store.create(title="t")
    store.mark_running(job["id"])
    assert store.get(job["id"])["status"] == jm.STATUS_RUNNING

    clock.tick()
    store.update_progress(job["id"], 1.7, "장면 3/4 렌더링...")
    got = store.get(job["id"])
    assert got["progress"] == 1.0
    assert got["message"] == "장면 3/4 렌더링..."

    clock.tick()
    store.update_progress(job["id"], -0.3)
    assert store.get(job["id"])["progress"] == 0.0

    clock.tick()
    store.update_progress(job["id"], "엉뚱한 값", "문구만 갱신")
    assert store.get(job["id"])["progress"] == 0.0
    assert store.get(job["id"])["message"] == "문구만 갱신"


def test_finish_records_output_meta_and_shorts_warning():
    clock = FakeClock()
    store, _ = make_store(clock)
    job = store.create(title="쇼츠", format="shorts", output_name="s.mp4")
    store.mark_running(job["id"])
    path = write_dummy_mp4(store, job["id"], "s.mp4", size=4096)
    meta = {"duration": 42.0, "width": 1080, "height": 1920, "scenes": 3, "cuts": 7,
            "youtube_shorts": True}
    got = store.finish(job["id"], path, meta)

    assert got["status"] == jm.STATUS_DONE
    assert got["progress"] == 1.0
    assert got["output_path"] == path
    assert got["output_size"] == 4096
    assert got["meta"]["duration"] == 42.0
    assert any("쇼츠" in w for w in got["warnings"])
    assert got["id"] not in store.active_ids()


def test_longform_done_has_no_shorts_warning():
    store, _ = make_store()
    job = store.create(title="롱폼", format="longform_720p")
    store.mark_running(job["id"])
    got = store.finish(job["id"], write_dummy_mp4(store, job["id"]),
                       {"duration": 300.0, "width": 1280, "height": 720, "youtube_shorts": False})
    assert got["status"] == jm.STATUS_DONE
    assert got["warnings"] == []


def test_finish_without_output_file_becomes_error():
    store, _ = make_store()
    job = store.create(title="t")
    store.mark_running(job["id"])
    got = store.finish(job["id"], store.output_path(job["id"], "missing.mp4"), {})
    assert got["status"] == jm.STATUS_ERROR
    assert "완성 파일" in got["error"]


def test_fail_records_error_message():
    store, _ = make_store()
    job = store.create(title="t")
    store.mark_running(job["id"])
    got = store.fail(job["id"], "장면 1 음성 합성에 실패했습니다.")
    assert got["status"] == jm.STATUS_ERROR
    assert got["error"] == "장면 1 음성 합성에 실패했습니다."
    assert got["id"] not in store.active_ids()


def test_unknown_job_operations_are_safe():
    store, _ = make_store()
    assert store.get("nope") is None
    assert store.get(None) is None
    assert store.get("../etc/passwd") is None
    assert store.update_progress("nope", 0.5) is None
    assert store.mark_running("nope") is None
    for bad in ("../x", "a/b", "", "x" * 100):
        assert store.get(bad) is None
        try:
            store.job_dir(bad)
        except ValueError:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"위험한 ID를 받아들였습니다: {bad!r}")


# ── 새로고침 · 서버 재시작 복구 ─────────────────────────────────────────

def test_refresh_sees_completed_job_from_disk():
    clock = FakeClock()
    store, root = make_store(clock)
    job = done_job(store, title="새로고침 복구", name="refresh.mp4")

    # 새 프로세스/새 세션이 같은 폴더를 연다 (= 브라우저 새로고침 후)
    fresh = jm.JobStore(root=root, clock=clock)
    got = fresh.get(job["id"])
    assert got is not None
    assert got["status"] == jm.STATUS_DONE
    assert got["output_path"] == job["output_path"]
    assert got["meta"]["duration"] == 12.5


def test_running_job_with_other_pid_is_marked_interrupted():
    clock = FakeClock()
    store, root = make_store(clock)
    job = store.create(title="중단된 작업")
    # 이전 프로세스에서 실행 중이던 상태를 흉내낸다
    data = json.load(open(os.path.join(root, job["id"], "job.json"), encoding="utf-8"))
    data.update({"status": jm.STATUS_RUNNING, "pid": os.getpid() + 4242, "progress": 0.4,
                 "message": "장면 2/4 렌더링..."})
    json.dump(data, open(os.path.join(root, job["id"], "job.json"), "w", encoding="utf-8"))

    got = jm.JobStore(root=root, clock=clock).get(job["id"])
    assert got["status"] == jm.STATUS_ERROR
    assert "서버가 다시 시작" in got["error"]


def test_active_running_job_is_not_marked_stale():
    clock = FakeClock()
    store, _ = make_store(clock)
    job = store.create(title="진행 중")
    store.mark_running(job["id"])
    clock.tick(3600)  # 한 시간이 지나도 이 프로세스가 돌리고 있으면 살아 있다
    assert store.get(job["id"])["status"] == jm.STATUS_RUNNING


def test_silent_running_job_becomes_error_after_stale_window():
    clock = FakeClock()
    store, root = make_store(clock, stale_seconds=60)
    job = store.create(title="조용한 작업")
    store.mark_running(job["id"])
    # 스레드가 죽은 상황: 메모리에서 활성 표시를 지우고 시간을 흘린다
    with store._lock:
        store._active.discard(job["id"])
    clock.tick(120)
    got = store.get(job["id"])
    assert got["status"] == jm.STATUS_ERROR
    assert "응답하지 않아" in got["error"]


# ── 최근 목록 ───────────────────────────────────────────────────────────

def test_recent_is_newest_first_and_limited():
    clock = FakeClock()
    store, _ = make_store(clock)
    ids = []
    for i in range(7):
        clock.tick(10)
        ids.append(done_job(store, title=f"영상 {i}")["id"])

    recent = store.recent(limit=5)
    assert [j["id"] for j in recent] == list(reversed(ids))[:5]
    assert all(j["status"] == jm.STATUS_DONE for j in recent)
    assert store.recent(limit=100)[0]["id"] == ids[-1]


def test_recent_includes_active_jobs_first():
    clock = FakeClock()
    store, _ = make_store(clock)
    old = done_job(store, title="옛 작업")
    clock.tick(10)
    new = store.create(title="방금 시작")
    recent = store.recent(limit=5)
    assert recent[0]["id"] == new["id"]
    assert recent[1]["id"] == old["id"]


# ── 정리(용량 누수 방지) ────────────────────────────────────────────────

def test_cleanup_removes_jobs_older_than_two_hours():
    clock = FakeClock()
    store, root = make_store(clock)
    job = done_job(store, title="오래된 작업")
    clock.tick(jm.DEFAULT_MAX_AGE_SECONDS + 60)

    removed = store.cleanup()
    assert job["id"] in removed
    assert store.get(job["id"]) is None
    assert not os.path.exists(os.path.join(root, job["id"]))


def test_cleanup_never_deletes_a_running_job():
    clock = FakeClock()
    store, root = make_store(clock)
    job = store.create(title="실행 중")
    store.mark_running(job["id"])
    clock.tick(jm.DEFAULT_MAX_AGE_SECONDS + 60)

    store.cleanup()
    assert os.path.isdir(os.path.join(root, job["id"]))
    assert store.get(job["id"])["status"] == jm.STATUS_RUNNING


def test_cleanup_keeps_only_recent_five_finished_jobs():
    clock = FakeClock()
    store, _ = make_store(clock)
    ids = []
    for i in range(8):
        clock.tick(1)
        ids.append(done_job(store, title=f"영상 {i}")["id"])

    removed = store.cleanup()
    assert sorted(removed) == sorted(ids[:3])          # 오래된 3건만 삭제
    left = {j["id"] for j in store.recent(limit=10)}
    assert left == set(ids[3:])


def test_cleanup_removes_orphan_folders():
    clock = FakeClock()
    store, root = make_store(clock)
    orphan = os.path.join(root, "20260101-000000-abcdef")
    os.makedirs(orphan)
    old = clock.t - jm.DEFAULT_MAX_AGE_SECONDS - 100
    os.utime(orphan, (old, old))

    removed = store.cleanup()
    assert "20260101-000000-abcdef" in removed
    assert not os.path.exists(orphan)


def test_missing_job_json_returns_none():
    store, root = make_store()
    d = os.path.join(root, "20260101-000000-aaaaaa")
    os.makedirs(d)
    with open(os.path.join(d, "job.json"), "w", encoding="utf-8") as f:
        f.write("{ broken json")
    assert store.get("20260101-000000-aaaaaa") is None


# ── 업로드 이미지 저장 (임시 폴더) ─────────────────────────────────────
# 2026-12-12: "업로드 이미지를 임시 폴더에 저장하지 못했습니다" 원인을 남기도록 보강하면서 추가.

class FakeUpload(io.BytesIO):
    """Streamlit `UploadedFile` 흉내 — read()로 이미 소비해도 getvalue()는 전체를 돌려준다."""

    def __init__(self, name: str, data: bytes, consume: bool = False):
        super().__init__(data)
        self.name = name
        self.type = "image/png"
        if consume:
            self.read()          # 위치가 끝으로 간 상태를 만든다


class ReadOnlyUpload:
    """getvalue()가 없고 seek/read만 있는 파일류(getvalue가 빈 값을 내는 경우 대비)."""

    def __init__(self, name: str, data: bytes):
        self.name = name
        self._buf = io.BytesIO(data)

    def seek(self, *args):
        return self._buf.seek(*args)

    def read(self, *args):
        return self._buf.read(*args)


def test_save_uploaded_images_reads_full_bytes_after_read():
    """read()로 끝까지 읽혀 있어도 getvalue()로 전체를 살려 저장해야 한다."""
    store, root = make_store()
    job = store.create(title="이미지 작업")
    files = [FakeUpload("first.png", b"A" * 120, consume=True),
             FakeUpload("second.png", b"B" * 80)]
    paths = store.save_uploaded_images(job["id"], files)
    assert len(paths) == 2, paths
    assert [os.path.getsize(p) for p in paths] == [120, 80]
    assert store.get(job["id"])["image_count"] == 2


def test_save_uploaded_images_works_without_getvalue():
    store, _ = make_store()
    job = store.create(title="이미지 작업")
    paths = store.save_uploaded_images(job["id"], [ReadOnlyUpload("only-read.png", b"C" * 40)])
    assert len(paths) == 1 and os.path.getsize(paths[0]) == 40, paths


def test_save_uploaded_images_reports_empty_file_by_name():
    """0바이트 파일은 조용히 건너뛰지 않고 파일명과 이유를 담아 알린다."""
    store, _ = make_store()
    job = store.create(title="이미지 작업")
    try:
        store.save_uploaded_images(job["id"], [FakeUpload("빈파일.png", b"")])
    except jm.ImageSaveError as exc:
        detail = exc.detail()
        assert "빈파일.png" in detail, detail
        assert "0바이트" in detail, detail
    else:
        raise AssertionError("아무것도 저장하지 못했으면 ImageSaveError가 나야 합니다")


def test_save_uploaded_images_reports_disk_full_reason():
    """공간 부족(ENOSPC)처럼 실제 원인을 메시지에 남긴다(예전엔 조용히 빈 목록)."""
    store, _ = make_store()
    job = store.create(title="이미지 작업")
    real_open = open

    def boom(path, mode="r", *args, **kwargs):
        if "b" in str(mode) and str(path).lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            raise OSError(28, "No space left on device")
        return real_open(path, mode, *args, **kwargs)

    import builtins
    builtins.open = boom
    try:
        store.save_uploaded_images(job["id"], [FakeUpload("a.png", b"x" * 10)])
    except jm.ImageSaveError as exc:
        detail = exc.detail()
        assert "ENOSPC" in detail, detail
        assert "a.png" in detail, detail
    else:
        raise AssertionError("저장 실패는 ImageSaveError로 알려야 합니다")
    finally:
        builtins.open = real_open


def test_save_uploaded_images_falls_back_when_job_dir_unusable():
    """작업 폴더에 쓸 수 없으면 시스템 임시 폴더로 우회하고, 그 사실을 경고로 남긴다."""
    store, _ = make_store()
    job = store.create(title="이미지 작업")
    target = store.images_dir(job["id"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("폴더가 아니라 파일")          # mkdir이 실패하는 상황을 만든다

    paths = store.save_uploaded_images(job["id"], [FakeUpload("a.png", b"x" * 30)])
    assert len(paths) == 1 and os.path.getsize(paths[0]) == 30, paths
    assert job["id"] in paths[0], paths
    warnings = store.get(job["id"]).get("image_save_warnings") or []
    assert any("임시 폴더" in w for w in warnings), warnings

    store.discard_images(job["id"])
    assert not any(os.path.exists(p) for p in paths), "우회 저장한 이미지도 정리돼야 합니다"


def test_save_uploaded_images_partial_failure_warns():
    store, _ = make_store()
    job = store.create(title="이미지 작업")
    paths = store.save_uploaded_images(job["id"], [FakeUpload("good.png", b"x" * 10),
                                                   FakeUpload("broken.png", b"")])
    assert len(paths) == 1
    warnings = store.get(job["id"]).get("image_save_warnings") or []
    assert any("broken.png" in w for w in warnings), warnings


def test_safe_image_name_keeps_weird_names_writable():
    """공백·한글·경로·특수문자가 섞인 이름도 저장 가능한 이름으로 바꾼다."""
    store, _ = make_store()
    job = store.create(title="이름 테스트")
    names = ["ChatGPT Image 2026년 12월 11일 오후 02_52_10.png",
             "path/to/pic.jpg", "C:\\Users\\me\\pic.png", "가" * 80 + ".png",
             "pic #1 & 2 (복사).webp"]
    paths = store.save_uploaded_images(job["id"], [(n, b"x" * 5) for n in names])
    assert len(paths) == len(names), paths
    for p in paths:
        assert os.path.basename(p).encode("utf-8").__len__() <= 255
        assert os.path.dirname(p) == str(store.images_dir(job["id"]))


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
