"""모듈 핫 리로드 테스트 — 새 커밋을 올려도 앱이 구버전 모듈로 죽지 않는지.

재현하려는 실제 사고(Streamlit Cloud, 2026-12-13):
  커밋 `1d31a69`에서 `video_engine.is_english_script`가 생겼는데, Cloud 프로세스에는 예전
  `video_engine`이 메모리에 남아 `AttributeError: module 'video_engine' has no attribute
  'is_english_script'`가 났다. `youtube_app.py`만 새 소스로 다시 실행됐기 때문이다.

`python3 tests/test_module_reload.py` 또는 `pytest tests/test_module_reload.py`
"""

import importlib
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import uuid

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import module_reload as mr  # noqa: E402

PAST = 1_600_000_000 * 10 ** 9          # 2020년 — 이 프로세스보다 훨씬 이른 mtime
LATER = PAST + 10 ** 9


class TempModules:
    """임시 폴더에 모듈 파일을 만들고 import 해 주는 도구(테스트마다 고유 이름)."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="ytm_reload_")
        sys.path.insert(0, self.dir)
        self.names = []

    def name(self, stem: str) -> str:
        unique = f"rym_{uuid.uuid4().hex[:8]}_{stem}"
        self.names.append(unique)
        return unique

    def write(self, name: str, source: str, mtime_ns: int = PAST) -> str:
        path = os.path.join(self.dir, name + ".py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(source)
        os.utime(path, ns=(mtime_ns, mtime_ns))
        importlib.invalidate_caches()
        return path

    def load(self, name: str):
        importlib.invalidate_caches()
        return importlib.import_module(name)

    def close(self):
        for name in list(sys.modules):
            if name in self.names:
                sys.modules.pop(name, None)
        try:
            sys.path.remove(self.dir)
        except ValueError:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)


def _reload(mods, order, state, required=None, process_start=None, log=None):
    return mr.reload_stale_modules(
        mods, order=order, required=required or {}, state=state,
        process_start=time.time() if process_start is None else process_start, log=log,
    )


def test_unchanged_file_is_not_reloaded():
    tm = TempModules()
    try:
        name = tm.name("alpha")
        tm.write(name, "VALUE = 1\n")
        mod = tm.load(name)
        state = {}
        _reload({name: mod}, (name,), state)
        first = state[name]["sig"]
        for _ in range(5):                      # rerun이 여러 번 일어나도
            got = _reload({name: mod}, (name,), state)
            assert got[name] is mod             # 같은 객체 그대로,
        assert state[name]["reloads"] == 0      # 다시 읽지 않는다
        assert state[name]["sig"] == first
    finally:
        tm.close()


def test_reloads_only_when_file_changes():
    tm = TempModules()
    try:
        name = tm.name("beta")
        tm.write(name, "VALUE = 'old'\n")
        mod = tm.load(name)
        state = {}
        _reload({name: mod}, (name,), state)

        tm.write(name, "VALUE = 'new'\n", mtime_ns=LATER)   # 커밋이 올라온 상황
        got = _reload({name: mod}, (name,), state)
        assert got[name].VALUE == "new"
        assert state[name]["reloads"] == 1
        assert state[name]["reason"] == "file-changed"

        _reload({name: mod}, (name,), state)                # 그 뒤 rerun은 다시 읽지 않음
        assert state[name]["reloads"] == 1
    finally:
        tm.close()


def test_changed_after_process_start_is_reloaded_on_first_call():
    """앱이 뜬 뒤에 파일이 바뀌었으면(첫 확인에서) 구버전으로 판단해 다시 읽는다."""
    tm = TempModules()
    try:
        name = tm.name("gamma")
        tm.write(name, "VALUE = 1\n")
        mod = tm.load(name)
        state = {}
        # 앱이 뜬(process_start) 뒤에 커밋이 올라와 파일 mtime이 뒤로 갔다
        os.utime(os.path.join(tm.dir, name + ".py"), ns=(time.time_ns(), time.time_ns()))
        got = _reload({name: mod}, (name,), state, process_start=time.time() - 60)
        assert got[name].VALUE == 1
        assert state[name]["reloads"] == 1
        assert state[name]["reason"] == "changed-after-start"
    finally:
        tm.close()


def test_missing_symbol_forces_reload_even_with_same_mtime():
    """실제 사고 재현: 파일은 그대로인데 메모리에 그 심볼이 없다 → 다시 읽어 복구."""
    tm = TempModules()
    try:
        name = tm.name("delta")
        tm.write(name, "def is_english_script(cfg):\n    return False\n\nVALUE = 3\n")
        mod = tm.load(name)
        state = {}
        _reload({name: mod}, (name,), state)

        del mod.is_english_script              # 구버전 모듈이 메모리에 남은 상태 모사
        assert not hasattr(mod, "is_english_script")

        got = _reload({name: mod}, (name,), state,
                      required={name: ("is_english_script",)})
        assert hasattr(got[name], "is_english_script")
        assert got[name].is_english_script({}) is False
        assert state[name]["reloads"] == 1
        assert state[name]["reason"].startswith("missing:")
    finally:
        tm.close()


def test_missing_symbol_is_not_retried_on_every_rerun():
    """정말 사라진 심볼(리네임 등)로 매 rerun 다시 읽는 낭비를 하지 않는다."""
    tm = TempModules()
    try:
        name = tm.name("epsilon")
        tm.write(name, "VALUE = 1\n")
        mod = tm.load(name)
        state = {}
        _reload({name: mod}, (name,), state)
        for _ in range(3):
            _reload({name: mod}, (name,), state, required={name: ("never_there",)})
        assert state[name]["reloads"] == 1     # 한 번만 시도
        assert state[name]["missing"] == ["never_there"]
    finally:
        tm.close()


def test_reload_follows_dependency_order_and_propagates():
    tm = TempModules()
    try:
        base = tm.name("base")
        mid = tm.name("mid")
        top = tm.name("top")
        tm.write(base, "VALUE = 1\n")
        tm.write(mid, f"import {base} as b\n\n\ndef val():\n    return b.VALUE\n")
        tm.write(top, f"import {mid} as m\n\n\ndef val():\n    return m.val()\n")
        mods = {base: tm.load(base), mid: tm.load(mid), top: tm.load(top)}
        state = {}
        order = (base, mid, top)
        _reload(mods, order, state)
        assert mods[top].val() == 1

        for name in order:
            tm.write(name, _source_for(name, base, mid), mtime_ns=LATER)
        seen = []
        got = _reload(mods, order, state, log=lambda msg, reason: seen.append(msg.split()[1]))
        assert seen == [base, mid, top]        # 의존성(하위)이 먼저
        assert got[base].VALUE == 2
        assert got[top].val() == 2             # 상위 모듈도 새 값을 본다
    finally:
        tm.close()


def _source_for(name, base, mid) -> str:
    if name == base:
        return "VALUE = 2\n"
    if name == mid:
        return f"import {base} as b\n\n\ndef val():\n    return b.VALUE\n"
    return f"import {mid} as m\n\n\ndef val():\n    return m.val()\n"


def test_from_imported_name_needs_rebinding():
    """`from api_keys import resolve_api_key`는 모듈을 다시 읽어도 갱신되지 않는다."""
    tm = TempModules()
    try:
        name = tm.name("keys")
        tm.write(name, "def flag():\n    return 'old'\n")
        mod = tm.load(name)
        state = {}
        _reload({name: mod}, (name,), state)

        app_ns = {}
        exec(f"from {name} import flag", app_ns)      # youtube_app과 같은 from-import
        assert app_ns["flag"]() == "old"

        tm.write(name, "def flag():\n    return 'new'\n", mtime_ns=LATER)
        got = _reload({name: mod}, (name,), state)
        assert got[name].flag() == "new"
        assert app_ns["flag"]() == "old"              # 이름은 예전 함수를 그대로 들고 있다
        app_ns["flag"] = got[name].flag               # → youtube_app이 다시 묶어 준다
        assert app_ns["flag"]() == "new"
    finally:
        tm.close()


def test_skips_while_another_session_is_reloading():
    tm = TempModules()
    try:
        name = tm.name("zeta")
        tm.write(name, "VALUE = 1\n")
        mod = tm.load(name)
        state = {}
        _reload({name: mod}, (name,), state)
        tm.write(name, "VALUE = 2\n", mtime_ns=LATER)

        assert mr.LOCK.acquire(blocking=False)
        try:
            got = _reload({name: mod}, (name,), state)   # 다른 세션이 읽는 중
        finally:
            mr.LOCK.release()
        assert state[name]["reloads"] == 0
        assert got[name].VALUE == 1

        got = _reload({name: mod}, (name,), state)       # 다음 rerun에서 정리
        assert got[name].VALUE == 2
    finally:
        tm.close()


def test_reload_order_excludes_jobs_and_covers_engine_modules():
    assert "jobs" not in mr.DEFAULT_ORDER, "jobs는 백그라운드 상태를 들고 있어 다시 읽으면 안 된다"
    order = list(mr.DEFAULT_ORDER)
    assert order.index("subtitles") < order.index("video_engine")
    for name in ("subtitles", "script_json", "image_matcher", "video_engine", "api_keys"):
        assert name in order


def test_jobs_module_object_survives_reload_sweep():
    import jobs as jm

    before = id(jm)
    state = {}
    mods = mr.reload_stale_modules(order=mr.DEFAULT_ORDER, state=state)
    assert "jobs" not in mods
    import jobs as jm_again

    assert id(jm_again) == before
    assert "jobs" not in mr.reloaded_modules(state=state)


def test_youtube_app_wires_reload_helper_at_top():
    """youtube_app.py가 import 직후 의존성 순서대로 헬퍼를 부르고 from-import를 다시 묶는지."""
    with open(os.path.join(REPO, "youtube_app.py"), encoding="utf-8") as fh:
        src = fh.read()
    head = src[: src.index("st.set_page_config")]
    assert "import module_reload as mr" in head
    assert "mr.reload_stale_modules(" in head
    assert '"jobs"' not in head.replace("'", '"')
    positions = [head.index(f'"{name}"') for name in
                 ("api_keys", "video_timing", "subtitles", "script_json",
                  "image_matcher", "video_engine")]
    assert positions == sorted(positions)
    assert "resolve_api_key = _MODULES" in head
    assert "saved_secret = _MODULES" in head


def test_app_recovers_from_stale_video_engine_in_memory():
    """실제 사고 그대로: 메모리에 예전 video_engine이 남은 채 앱을 실행해도 살아나야 한다.

    구버전 앱(수정 전 youtube_app.py)에서는 이 시나리오가
    `AttributeError: module 'video_engine' has no attribute 'is_english_script'`로 죽었다.
    """
    jobs_dir = tempfile.mkdtemp(prefix="ytm_reload_jobs_")
    script = textwrap.dedent(
        f"""
        import os, sys
        sys.path.insert(0, {REPO!r})
        os.environ["YTM_JOBS_DIR"] = {jobs_dir!r}
        os.environ.pop("PIXABAY_API_KEY", None)
        os.environ.pop("PEXELS_API_KEY", None)

        import video_engine as ve
        assert hasattr(ve, "is_english_script")
        del ve.is_english_script          # ← 메모리에 남은 구버전 모듈

        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(os.path.join({REPO!r}, "youtube_app.py"), default_timeout=180)
        at.run()
        assert not at.exception, [e.value for e in at.exception]

        import module_reload, video_engine
        assert "video_engine" in module_reload.reloaded_modules(), module_reload.STATES
        assert hasattr(video_engine, "is_english_script")
        print("OK")
        """
    )
    try:
        proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                              capture_output=True, text=True, timeout=280)
    finally:
        shutil.rmtree(jobs_dir, ignore_errors=True)
    assert proc.returncode == 0, proc.stdout[-3000:] + "\n" + proc.stderr[-3000:]
    assert "OK" in proc.stdout


if __name__ == "__main__":
    failures = 0
    for fname, fn in sorted(globals().items()):
        if fname.startswith("test_") and callable(fn):
            started = time.time()
            try:
                fn()
                print(f"PASS {fname} ({time.time() - started:.1f}s)")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {fname}: {type(exc).__name__}: {exc}")
    print("실패", failures)
    sys.exit(1 if failures else 0)
