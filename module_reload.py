"""파일이 바뀐 모듈만 다시 읽는 헬퍼 — Streamlit Cloud에서 새 커밋을 바로 반영한다.

Streamlit Cloud는 `git push`로 새 커밋을 받아도, 이미 import된 모듈은 프로세스 메모리에
남은 예전 객체를 계속 쓴다. `youtube_app.py`(스크립트 본체)는 rerun마다 새 소스로 실행되지만,
그 안에서 `import video_engine as ve` 한 모듈은 앱을 재시작(`Reboot app`)하지 않으면 그대로다.
그래서 `is_english_script` 같은 새 함수를 추가한 커밋을 올리면

    AttributeError: module 'video_engine' has no attribute 'is_english_script'

가 나고, 모바일에서는 `Reboot app` 메뉴를 찾기 어려워 사용자가 막힌다.

이 모듈은 모듈 파일의 `(mtime, 크기)`를 **프로세스 수준 dict**에 기록해 두고,
파일이 실제로 달라졌을 때만, 의존성(하위 모듈) 순서대로 `importlib.reload`를 한다.
매 rerun마다 무조건 다시 읽지 않으므로 속도·모듈 상태(전역 캐시)가 그대로 유지된다.

`jobs`처럼 백그라운드 스레드가 들고 있는 상태(작업 저장소·스레드)가 있는 모듈은
다시 읽으면 안 되므로 이 목록에 절대 넣지 않는다.
"""

from __future__ import annotations

import importlib
import os
import sys
import threading
import time

# 다시 읽을 순서 — 의존하는 쪽이 뒤에 온다.
#   api_keys(의존 없음) → video_timing(의존 없음) → subtitles(video_timing 사용)
#   → script_json(의존 없음) → image_matcher(의존 없음) → video_engine(앞의 셋 사용)
DEFAULT_ORDER = (
    "api_keys",
    "video_timing",
    "subtitles",
    "script_json",
    "image_matcher",
    "video_engine",
)

# 이 프로세스가 처음 이 모듈을 읽은 시각. 이보다 파일 mtime이 뒤면(그 사이 커밋이 올라왔으면)
# 메모리의 모듈은 확실히 구버전이다.
PROCESS_START = time.time()

STATES: dict = {}  # {모듈 이름: {"sig": (mtime_ns, size), "reloads": int, ...}} — 프로세스 수준
LOCK = threading.Lock()

_UNSET = object()


def module_signature(module):
    """모듈 소스 파일의 `(mtime_ns, size)`. 파일을 못 찾으면 None."""
    path = getattr(module, "__file__", None)
    if not path:
        return None
    if path.endswith((".pyc", ".pyo")):
        path = path[:-1]
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def missing_symbols(module, required=()):
    """모듈에 없어서 재실행이 필요한 심볼 목록(없으면 빈 리스트)."""
    return [name for name in required if not hasattr(module, name)]


def _remember(module, sig):
    """다시 읽은 기준을 모듈 자신에도 남겨 둔다(다른 코드가 참고할 수 있게)."""
    if sig is not None:
        try:
            module._loaded_mtime = sig[0]
        except Exception:
            pass


def reload_stale_modules(modules=None, order=None, required=None,
                         state=None, process_start=None, log=None):
    """의존성 순서대로 훑어, 파일이 바뀌었거나 핵심 심볼이 빠진 모듈만 다시 읽는다.

    modules      : {"이름": 모듈객체}. 없거나 값이 None이면 `sys.modules`에서 찾는다.
    order        : 다시 읽을 순서(기본 DEFAULT_ORDER). 하위 모듈이 먼저 와야 한다.
    required     : {"이름": ("반드시 있어야 할 심볼", ...)} — 없으면 재실행을 시도한다.
    state        : 시그니처를 기록할 dict(기본 STATES, 프로세스 수준).
    process_start: 이 프로세스가 시작된 시각(테스트용. 기본 PROCESS_START).
    log          : 재실행·실패를 받을 callable(선택).

    반환: {이름: 모듈객체} — 다시 읽은 모듈은 갱신된 객체를 담아 준다.
          (다른 세션이 이미 다시 읽는 중이면 아무것도 하지 않고 현재 객체를 그대로 돌려준다.)
    """
    state = STATES if state is None else state
    order = tuple(order or DEFAULT_ORDER)
    required = dict(required or {})
    start = PROCESS_START if process_start is None else process_start
    modules = {name: mod for name, mod in (modules or {}).items()}

    def current(name):
        mod = modules.get(name)
        if mod is None:
            mod = sys.modules.get(name)
            if mod is not None:
                modules[name] = mod
        return mod

    # 다른 세션의 rerun이 이미 읽는 중이면 이번에는 건드리지 않는다.
    if not LOCK.acquire(blocking=False):
        return {name: current(name) for name in order if current(name) is not None}

    reloaded = []
    try:
        for name in order:
            mod = current(name)
            if mod is None:
                continue
            sig = module_signature(mod)
            entry = state.setdefault(name, {})
            need = required.get(name, ())
            missing = missing_symbols(mod, need)
            prev = entry.get("sig", _UNSET)

            reason = None
            if prev is _UNSET:
                if missing:
                    reason = "missing:" + ",".join(missing)
                elif sig is not None and start and sig[0] / 1e9 > start:
                    # 이 프로세스가 모듈을 읽은 뒤에 파일이 바뀌었다 = 구버전이 남아 있다.
                    reason = "changed-after-start"
                else:
                    entry["sig"] = sig
                    entry.setdefault("reloads", 0)
                    _remember(mod, sig)
                    continue
            elif prev != sig:
                reason = "file-changed"
            elif missing and entry.get("failed_sig") != sig:
                # 파일은 그대로인데 심볼이 없다(부분 import·깨진 __pycache__ 등) → 한 번은 시도.
                reason = "missing:" + ",".join(missing)
            else:
                continue

            try:
                new_mod = importlib.reload(mod)
            except Exception as exc:  # 다시 읽다 실패해도 앱 전체를 죽이지 않는다
                entry["error"] = f"{type(exc).__name__}: {exc}"
                entry["failed_sig"] = sig
                if log:
                    log(f"[reload] {name} 실패: {entry['error']}", reason)
                continue

            new_sig = module_signature(new_mod) or sig
            entry["sig"] = new_sig
            entry["reloads"] = int(entry.get("reloads", 0)) + 1
            entry["reason"] = reason
            entry["reloaded_at"] = time.time()
            entry["error"] = None
            # 다시 읽고도 심볼이 없으면 같은 파일로 반복 시도하지 않는다.
            still = missing_symbols(new_mod, need)
            entry["failed_sig"] = new_sig if still else None
            if still:
                entry["missing"] = still
            _remember(new_mod, new_sig)
            modules[name] = new_mod
            reloaded.append(name)
            if log:
                log(f"[reload] {name} 다시 읽음 ({reason})", reason)
    finally:
        LOCK.release()

    return {name: modules.get(name) for name in order if modules.get(name) is not None}


def reloaded_modules(state=None):
    """지금까지 다시 읽은 모듈 이름 목록(진단·로그용)."""
    state = STATES if state is None else state
    return [name for name, entry in state.items() if entry.get("reloads")]


def last_errors(state=None):
    """다시 읽다 실패한 모듈 {이름: 오류문구}."""
    state = STATES if state is None else state
    return {name: entry["error"] for name, entry in state.items() if entry.get("error")}
