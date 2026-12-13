"""
백그라운드 영상 생성 작업(job) 저장소 — Streamlit 비의존
================================================================
2026-12-10 추가: 영상 생성을 백그라운드 스레드로 돌리고, 화면을 나갔다 와도
(새로고침 · 폰에서 다른 앱 보고 복귀 · ?job=<id> 링크 재방문) 진행률과 완성 파일을
그대로 다시 볼 수 있게 작업 상태를 파일로 유지한다.

[구조]
 - 작업 폴더: <root>/<job_id>/     (기본 root = $YTM_JOBS_DIR 또는 /tmp/ytm_jobs)
     job.json  작업 상태·진행률·진행 문구·메타 정보(제목/길이/쇼츠·롱폼 구분/경고)
     video.mp4 완성된 MP4 (파일명은 대본의 output_name)
     video.srt · video.ko.srt  영상과 함께 만든 자막(2026-12-13, `make_subtitles`).
                경로·내용은 job.json의 meta(`srt_path` · `ko_srt_path` · `srt_text` · `ko_srt_text`)에 남는다.
 - 메모리(self._jobs)는 최신 값, job.json은 새로고침·서버 재기동 후 복구용 사본이다.
   진행률 콜백은 초당 여러 번 오므로 디스크 쓰기는 0.5초에 한 번만 하고,
   상태가 바뀌거나 끝나는 순간에는 반드시 쓴다.
 - 상태: queued → running → done / error
 - 새로고침 대응: get()/recent()가 디스크에서 다시 읽어 오고, 실행 중이던 작업의
   프로세스(pid)가 지금 프로세스와 다르면(서버 재시작) '중단' 으로 정리한다.
 - 용량 누수 방지: cleanup()이 2시간 지난 완료 작업과 최근 N개(기본 5개)를 넘는
   완료 작업의 폴더를 지운다. 실행 중인 작업은 지우지 않는다.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_ERROR = "error"
ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

DEFAULT_KEEP = 5                    # 최근 작업 몇 건까지 폴더를 남길지
DEFAULT_MAX_AGE_SECONDS = 2 * 3600  # 2시간이 지난 완료 작업은 정리
DEFAULT_STALE_SECONDS = 15 * 60     # 실행 중인데 이만큼 조용하면 중단으로 판단

_JOB_ID_RE = re.compile(r"^[0-9A-Za-z_-]{4,64}$")
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
_SPACE_MARGIN = 5 * 1024 * 1024   # 이미지 저장 전에 남겨 둘 여유 공간(5MB)


class ImageSaveError(RuntimeError):
    """업로드 이미지를 작업 폴더에 저장하지 못했을 때 — 원인과 파일명을 함께 담는다.

    2026-12-12 추가: 예전에는 파일마다 `except OSError: continue`로 조용히 넘겨서,
    디스크 공간 부족 · 권한 없음 · 이름이 너무 김 같은 **진짜 원인**이 사라지고
    화면에는 "다시 시도해 주세요"만 남았다. 이제는 실패 이유를 그대로 올려 보낸다.
    """

    def __init__(self, message: str, failures: list[tuple[str, str]] | None = None,
                 directory: str | None = None):
        self.failures = list(failures or [])
        self.directory = str(directory or "")
        super().__init__(str(message))

    def detail(self) -> str:
        """화면·job.json에 남길 한 덩어리 설명(파일명 + 사유)."""
        text = str(self).strip()
        if not self.failures:
            return text
        picked: list[str] = []
        seen: set[str] = set()
        for name, reason in self.failures:
            key = str(name or "이름 없음")
            if key in seen:
                continue
            seen.add(key)
            picked.append(f"{key} → {reason}")
        shown = ", ".join(picked[:5])
        if len(picked) > 5:
            shown += f" 외 {len(picked) - 5}건"
        return f"{text}\n실패한 파일: {shown}" if text else shown


def os_error_reason(exc: BaseException) -> str:
    """OSError를 사용자가 알아볼 수 있는 한국어 사유로 바꾼다."""
    errno = getattr(exc, "errno", None)
    known = {
        28: "저장 공간이 부족합니다(ENOSPC) — 지난 작업 파일을 정리해야 합니다",
        122: "저장 공간이 부족합니다(EDQUOT)",
        13: "파일에 쓸 권한이 없습니다(EACCES)",
        30: "작업 폴더가 읽기 전용입니다(EROFS)",
        36: "파일 이름이 너무 깁니다(ENAMETOOLONG)",
        24: "한 번에 열 수 있는 파일 수를 넘었습니다(EMFILE)",
    }
    if errno in known:
        return known[errno]
    detail = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
    return f"[{errno}] {detail}" if errno else f"{type(exc).__name__}: {detail}"


def uploaded_file_bytes(file) -> bytes:
    """Streamlit `UploadedFile`(또는 파일 객체)에서 전체 바이트를 안전하게 꺼낸다.

    `read()`로 이미 끝까지 읽어 위치가 파일 끝에 있어도, `getvalue()` → `seek(0)+read()`
    → `getbuffer()` 순서로 시도해 **빈 바이트로 넘어가는 일**을 막는다.
    (Streamlit `UploadedFile`은 `BytesIO`라 한 번 `read()`하면 다음 `read()`는 빈 값이다.)
    """
    if isinstance(file, (bytes, bytearray)):
        return bytes(file)
    getter = getattr(file, "getvalue", None)
    if callable(getter):
        try:
            data = getter()
            if data:
                return bytes(data)
        except Exception:  # noqa: BLE001 — 읽기 방식이 다를 수 있으니 다음 방법으로
            pass
    seek, read = getattr(file, "seek", None), getattr(file, "read", None)
    if callable(seek) and callable(read):
        try:
            seek(0)
            data = read()
            if data:
                return bytes(data)
        except Exception:  # noqa: BLE001
            pass
    getbuffer = getattr(file, "getbuffer", None)
    if callable(getbuffer):
        try:
            data = bytes(getbuffer())
            if data:
                return bytes(data)
        except Exception:  # noqa: BLE001
            pass
    return b""


def free_bytes(path: Path) -> int | None:
    try:
        return shutil.disk_usage(str(path)).free
    except OSError:
        return None


def default_root() -> Path:
    return Path(os.environ.get("YTM_JOBS_DIR") or "/tmp/ytm_jobs")


def new_job_id(now: float | None = None) -> str:
    """짧은 작업 ID — 예: 20261210-163102-a1b2c3 (초 단위 시각 + 6자리 난수)."""
    ts = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
    return f"{ts}-{uuid.uuid4().hex[:6]}"


def safe_file_name(name: str | None, fallback: str = "video.mp4") -> str:
    """대본의 output_name에서 경로를 떼고 안전한 파일명만 남긴다."""
    raw = str(name or "").strip().replace("\\", "/").split("/")[-1]
    raw = re.sub(r"[^\w.\-가-힣 ()]+", "_", raw).strip(" ._")
    if not raw:
        raw = fallback
    if not raw.lower().endswith(".mp4"):
        raw += ".mp4"
    return raw[:120]


def _write_image_files(target: Path, payloads) -> tuple[list[str], list[tuple[str, str]]]:
    """(순번, 이름, 바이트) 목록을 target 폴더에 쓴다 → (성공 경로들, 실패(이름, 사유)들)."""
    paths: list[str] = []
    failures: list[tuple[str, str]] = []
    used: set[str] = set()
    for idx, name, data in payloads:
        safe = safe_image_name(name, idx)
        stem, ext = os.path.splitext(safe)
        k = 1
        while safe.lower() in used:
            safe = f"{stem}_{k}{ext}"
            k += 1
        path = target / safe
        try:
            with open(path, "wb") as f:
                f.write(bytes(data))
            if path.stat().st_size != len(data):
                raise OSError(0, "기록된 크기가 원본과 다릅니다")
        except OSError as exc:
            failures.append((name, os_error_reason(exc)))
            try:
                path.unlink()
            except OSError:
                pass
            continue
        used.add(safe.lower())
        paths.append(str(path))
    return paths, failures


def safe_image_name(name: str | None, index: int = 0) -> str:
    """업로드 이미지 이름 → 경로가 빠진 안전한 파일명(지원 확장자만 유지)."""
    raw = str(name or "").strip().replace("\\", "/").split("/")[-1]
    raw = re.sub(r"[^\w.\-가-힣 ()]+", "_", raw).strip(" ._")
    stem, ext = os.path.splitext(raw)
    if ext.lower() not in _IMAGE_EXTS:
        stem, ext = (stem or raw), ".png"
    stem = (stem or f"image{index}")[:80]
    return f"{stem}{ext.lower()}"


def format_label(fmt_key: str | None) -> str:
    return {
        "shorts": "📱 쇼츠 9:16",
        "longform_720p": "🖥️ 롱폼 16:9 · 720p",
        "longform_1080p": "🖥️ 롱폼 16:9 · 1080p",
    }.get(str(fmt_key or ""), "📱 쇼츠 9:16")


class JobStore:
    """작업 상태를 메모리 + 작업 폴더(job.json)에 함께 유지하는 저장소."""

    def __init__(self, root: str | Path | None = None, keep: int = DEFAULT_KEEP,
                 max_age_seconds: float = DEFAULT_MAX_AGE_SECONDS,
                 stale_seconds: float = DEFAULT_STALE_SECONDS, clock=None):
        self.root = Path(root) if root is not None else default_root()
        self.keep = max(0, int(keep))
        self.max_age_seconds = float(max_age_seconds)
        self.stale_seconds = float(stale_seconds)
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._jobs: dict[str, dict] = {}
        self._active: set[str] = set()      # 이 프로세스에서 스레드가 돌고 있는 작업
        self._writes: dict[str, float] = {}  # job_id → 마지막 job.json 기록 시각
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    # ── 경로 ────────────────────────────────────────────────────────────
    def _valid_id(self, job_id) -> bool:
        return bool(job_id) and bool(_JOB_ID_RE.match(str(job_id)))

    def job_dir(self, job_id: str) -> Path:
        if not self._valid_id(job_id):
            raise ValueError(f"올바르지 않은 작업 ID입니다: {job_id!r}")
        return self.root / str(job_id)

    def job_file(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "job.json"

    def output_path(self, job_id: str, file_name: str | None = None) -> str:
        """완성 MP4를 저장할 경로(작업 폴더 안). 다른 폴더로는 나가지 않는다."""
        return str(self.job_dir(job_id) / safe_file_name(file_name))

    def images_dir(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "images"

    def save_uploaded_images(self, job_id: str, files, subdir: str = "images") -> list[str]:
        """업로드 이미지 (이름, 바이트) 목록을 작업 폴더에 저장하고 경로를 돌려준다.

        Streamlit `UploadedFile`은 그 실행이 끝나면 사라질 수 있어, 영상은 백그라운드
        스레드에서 돈다. 그래서 시작 전에 여기에 파일로 내려 두고 **경로만** 넘긴다.
        반환 순서는 넘긴 순서 그대로다(폴백 배치 순서로도 쓴다).

        2026-12-12 보강
         - 파일마다 `getvalue()` → `seek(0)+read()` → `getbuffer()` 순서로 읽어 빈 값 방지
         - 작업 폴더에 못 쓰면 시스템 임시 폴더로 자동 우회(경고를 job.json에 남김)
         - 공간이 부족하면 오래된 작업을 먼저 정리(cleanup)하고 한 번 더 시도
         - 한 장도 못 썼으면 `ImageSaveError`에 **파일명 + 진짜 사유**(ENOSPC·EACCES·이름 초과 등)를
           담아 올린다(예전처럼 조용히 빈 목록을 돌려주지 않는다)
        """
        if not self._valid_id(job_id):
            raise ValueError(f"올바르지 않은 작업 ID입니다: {job_id!r}")

        # 1) 넘어온 목록을 (순번, 이름, 원본)으로 정리 — (이름, 바이트) 튜플과 파일 객체 모두 허용
        items: list[tuple[int, str, object]] = []
        for idx, item in enumerate(files or []):
            if isinstance(item, (tuple, list)) and len(item) == 2:
                name, source = item
            else:
                name, source = getattr(item, "name", None), item
            items.append((idx, str(name or f"image{idx}").strip() or f"image{idx}", source))
        if not items:
            return []

        # 2) 데이터 읽기 — 비어 있으면 어느 파일인지 남긴다
        failures: list[tuple[str, str]] = []
        payloads: list[tuple[int, str, bytes]] = []
        for idx, name, source in items:
            data = uploaded_file_bytes(source)
            if not data:
                failures.append((name, "파일 내용을 읽지 못했습니다(0바이트) — 다시 올려 주세요"))
                continue
            payloads.append((idx, name, data))
        if not payloads:
            target_dir = str(self.job_dir(job_id) / str(subdir))
            raise ImageSaveError(
                f"올린 이미지 {len(items)}장에서 읽을 수 있는 데이터를 찾지 못했습니다.",
                failures, target_dir)

        total = sum(len(data) for _, _, data in payloads)
        attempts = [
            (self.job_dir(job_id) / str(subdir), "작업 폴더"),
            (Path(tempfile.gettempdir()) / "ytm_images" / str(job_id), "시스템 임시 폴더"),
        ]

        tried: list[str] = []
        for target, label in attempts:
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                failures.append((f"{label}({target})", os_error_reason(exc)))
                tried.append(f"{label}: {os_error_reason(exc)}")
                continue

            # 남은 공간이 모자라면 지난 작업부터 정리하고 다시 확인한다
            free = free_bytes(target)
            if free is not None and free < total + _SPACE_MARGIN:
                try:
                    self.cleanup(keep=1)
                except Exception:  # noqa: BLE001 — 정리 실패가 저장 자체를 막지는 않는다
                    pass
                free = free_bytes(target)

            paths, write_failures = _write_image_files(target, payloads)
            if paths:
                warnings: list[str] = []
                lost = list(failures) + list(write_failures)
                if lost:
                    names = ", ".join(name for name, _ in lost[:5])
                    warnings.append(
                        f"이미지 {len(paths)}장만 저장했습니다({len(lost)}장 실패: {names}) — "
                        "그 이미지는 영상에 쓰이지 않습니다.")
                if label != "작업 폴더":
                    warnings.append(
                        f"작업 폴더에 쓸 수 없어 {label}({target})에 이미지를 저장했습니다.")
                self.update(job_id, image_count=len(paths),
                            image_save_warnings=warnings)
                return paths

            failures.extend(write_failures)
            reason = write_failures[0][1] if write_failures else "저장된 파일이 없습니다"
            tried.append(f"{label}({target}) — {reason}")

        detail = "; ".join(tried) or "이유를 알 수 없습니다"
        raise ImageSaveError(
            f"이미지 {len(payloads)}장을 저장할 곳을 찾지 못했습니다 — {detail}",
            failures, str(attempts[0][0]))

    def discard_images(self, job_id: str, subdir: str = "images") -> None:
        """렌더가 끝난 작업의 업로드 이미지를 지운다(완성 MP4는 남긴다).

        큰 이미지를 여러 장 올리면 작업 폴더가 커지므로, 영상이 끝난 뒤 바로 치운다.
        작업 폴더에 쓸 수 없어 임시 폴더로 우회했을 때 그 폴더도 함께 지운다.
        """
        if not self._valid_id(job_id):
            return
        targets = [self.job_dir(job_id) / str(subdir),
                   Path(tempfile.gettempdir()) / "ytm_images" / str(job_id)]
        for target in targets:
            try:
                shutil.rmtree(target, ignore_errors=True)
            except OSError:
                pass

    # ── 생성 · 갱신 ─────────────────────────────────────────────────────
    def create(self, title: str = "", format: str = "shorts", mode: str = "shorts",
               output_name: str = "", output_label: str | None = None,
               script_chars: int = 0) -> dict:
        job_id = new_job_id(self._clock())
        now = self._clock()
        job = {
            "id": job_id,
            "status": STATUS_QUEUED,
            "progress": 0.0,
            "message": "작업을 준비하고 있습니다...",
            "created_at": now,
            "updated_at": now,
            "started_at": None,
            "finished_at": None,
            "pid": os.getpid(),
            "title": str(title or "").strip()[:120] or "제목 없음",
            "format": str(format or ""),
            "format_label": output_label or format_label(format),
            "mode": str(mode or ""),
            "output_name": safe_file_name(output_name or f"{format or 'video'}_video.mp4"),
            "output_path": None,
            "output_size": 0,
            "meta": {},
            "warnings": [],
            "error": None,
            "script_chars": int(script_chars or 0),
        }
        with self._lock:
            self.job_dir(job_id).mkdir(parents=True, exist_ok=True)
            self._jobs[job_id] = job
            self._active.add(job_id)
            self._write(job, force=True)
        return copy.deepcopy(job)

    def mark_running(self, job_id: str) -> dict | None:
        return self._patch(
            job_id,
            status=STATUS_RUNNING,
            started_at=self._clock(),
            progress=0.0,
            message="영상 생성을 시작했습니다...",
            error=None,
            force=True,
        )

    def update_progress(self, job_id: str, progress: float, message: str | None = None) -> dict | None:
        try:
            frac = float(progress)
        except (TypeError, ValueError):
            frac = 0.0
        frac = max(0.0, min(1.0, frac))
        fields = {"progress": frac}
        if message is not None:
            fields["message"] = str(message)
        return self._patch(job_id, **fields)

    def update(self, job_id: str, **fields) -> dict | None:
        return self._patch(job_id, **fields)

    def finish(self, job_id: str, output_path: str, meta: dict | None = None,
               warnings: list[str] | None = None) -> dict | None:
        meta = dict(meta or {})
        warn = list(warnings or [])
        if meta.get("youtube_shorts"):
            warn.append(
                "이 파일은 3분 이하 + 세로(9:16)라서 유튜브에 올리면 쇼츠로 분류됩니다. "
                "일반 동영상으로 올리려면 롱폼(16:9)으로 다시 만들거나 3분 5초 이상으로 늘려 주세요."
            )
        size = 0
        try:
            size = int(os.path.getsize(output_path))
        except OSError:
            size = 0
        if size <= 0:
            return self.fail(job_id, "완성 파일을 찾지 못했습니다. 다시 만들어 주세요.")
        with self._lock:
            self._active.discard(job_id)
        return self._patch(
            job_id,
            status=STATUS_DONE,
            progress=1.0,
            message="완성되었습니다!",
            output_path=str(output_path),
            output_size=size,
            meta=meta,
            warnings=warn,
            finished_at=self._clock(),
            error=None,
            force=True,
        )

    def fail(self, job_id: str, error: str) -> dict | None:
        with self._lock:
            self._active.discard(job_id)
        return self._patch(
            job_id,
            status=STATUS_ERROR,
            message="영상 생성에 실패했습니다.",
            error=str(error or "알 수 없는 오류"),
            finished_at=self._clock(),
            force=True,
        )

    # ── 조회 ────────────────────────────────────────────────────────────
    def get(self, job_id: str | None) -> dict | None:
        if not self._valid_id(job_id):
            return None
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                job = self._read(str(job_id))
                if job is None:
                    return None
                self._jobs[str(job_id)] = job
            elif job.get("status") in ACTIVE_STATUSES:
                # 실행 중인 작업은 다른 프로세스(또는 테스트용 별도 저장소)가 더 새로운
                # job.json을 남겼을 수 있으므로, 디스크가 더 최신이면 그쪽을 쓴다.
                disk = self._read(str(job_id))
                if disk and float(disk.get("updated_at") or 0) > float(job.get("updated_at") or 0):
                    self._jobs[str(job_id)] = disk
                    job = disk
            job = copy.deepcopy(job)
        return self._reconcile(job)

    def recent(self, limit: int = DEFAULT_KEEP) -> list[dict]:
        """최근 작업 목록(새 것 → 옛 것). 디스크와 메모리를 합쳐 메모리 값을 우선한다."""
        merged: dict[str, dict] = {}
        for job in self._disk_jobs():
            merged[job["id"]] = job
        with self._lock:
            for job_id, job in self._jobs.items():
                merged[job_id] = copy.deepcopy(job)
        jobs = sorted(merged.values(), key=lambda j: float(j.get("created_at") or 0), reverse=True)
        jobs = [self._reconcile(j) for j in jobs[: max(0, int(limit))]]
        return [j for j in jobs if j]

    def active_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._active)

    # ── 정리 ────────────────────────────────────────────────────────────
    def cleanup(self, keep: int | None = None, max_age_seconds: float | None = None) -> list[str]:
        """오래된/넘치는 작업 폴더를 지운다. 실행 중인 작업은 건드리지 않는다."""
        keep = self.keep if keep is None else max(0, int(keep))
        max_age = self.max_age_seconds if max_age_seconds is None else float(max_age_seconds)
        now = self._clock()
        removed: list[str] = []

        merged: dict[str, dict] = {j["id"]: j for j in self._disk_jobs()}
        with self._lock:
            for job_id, job in self._jobs.items():
                merged[job_id] = copy.deepcopy(job)

        finished = sorted(
            [j for j in merged.values() if j.get("status") not in ACTIVE_STATUSES],
            key=lambda j: float(j.get("created_at") or 0),
            reverse=True,
        )
        keep_ids = {j["id"] for j in finished[:keep]}
        for job in finished:
            too_old = (now - float(job.get("created_at") or 0)) > max_age
            beyond_keep = job["id"] not in keep_ids
            if too_old or beyond_keep:
                if self._remove(job["id"]):
                    removed.append(job["id"])

        # job.json이 없이 남은 빈 폴더(중간에 죽은 작업)도 오래되면 치운다.
        try:
            dirs = [p for p in self.root.iterdir() if p.is_dir()]
        except OSError:
            dirs = []
        for d in dirs:
            if not self._valid_id(d.name) or (d / "job.json").exists():
                continue
            try:
                if (now - d.stat().st_mtime) > max_age:
                    shutil.rmtree(d, ignore_errors=True)
                    removed.append(d.name)
            except OSError:
                continue
        return removed

    # ── 내부 ────────────────────────────────────────────────────────────
    def _now(self) -> float:
        return float(self._clock())

    def _patch(self, job_id: str, force: bool = False, **fields) -> dict | None:
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                job = self._read(str(job_id))
                if job is None:
                    return None
                self._jobs[str(job_id)] = job
            job.update(fields)
            job["updated_at"] = self._now()
            if job.get("progress") is not None:
                try:
                    job["progress"] = max(0.0, min(1.0, float(job["progress"])))
                except (TypeError, ValueError):
                    job["progress"] = 0.0
            self._write(job, force=force)
            return copy.deepcopy(job)

    def _write(self, job: dict, force: bool = False) -> None:
        """job.json 기록. 진행률 콜백 폭주를 막으려고 0.5초에 한 번만 쓴다."""
        now = self._now()
        last = self._writes.get(job["id"], 0.0)
        if not force and (now - last) < 0.5:
            return
        self._writes[job["id"]] = now
        path = self.job_file(job["id"])
        tmp = path.with_suffix(".json.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(job, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    def _read(self, job_id: str) -> dict | None:
        if not self._valid_id(job_id):
            return None
        path = self.job_file(job_id)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or data.get("id") != job_id:
            return None
        data.setdefault("status", STATUS_ERROR)
        data.setdefault("progress", 0.0)
        data.setdefault("message", "")
        data.setdefault("meta", {})
        data.setdefault("warnings", [])
        return data

    def _disk_jobs(self) -> list[dict]:
        jobs: list[dict] = []
        try:
            paths = list(self.root.glob("*/job.json"))
        except OSError:
            return jobs
        for p in paths:
            job = self._read(p.parent.name)
            if job:
                jobs.append(job)
        return jobs

    def _reconcile(self, job: dict) -> dict:
        """실행 중인데 이 프로세스의 스레드가 아니면(서버 재시작·중단) 오류로 정리한다."""
        if not job or job.get("status") not in ACTIVE_STATUSES:
            return job
        job_id = job["id"]
        with self._lock:
            is_active_here = job_id in self._active
        if is_active_here:
            return job

        pid = job.get("pid")
        age = self._now() - float(job.get("updated_at") or job.get("created_at") or 0)
        if pid not in (None, os.getpid()):
            return self._patch(
                job_id,
                status=STATUS_ERROR,
                message="작업이 중단되었습니다.",
                error="서버가 다시 시작되어 실행 중이던 작업이 끝나지 않았습니다. 다시 만들어 주세요.",
                finished_at=self._now(),
                force=True,
            ) or job
        if age > self.stale_seconds:
            return self._patch(
                job_id,
                status=STATUS_ERROR,
                message="작업이 중단되었습니다.",
                error="작업이 오랫동안 응답하지 않아 중단으로 표시했습니다. 다시 만들어 주세요.",
                finished_at=self._now(),
                force=True,
            ) or job
        return job

    def _remove(self, job_id: str) -> bool:
        if not self._valid_id(job_id):
            return False
        with self._lock:
            if job_id in self._active:
                return False
            self._jobs.pop(job_id, None)
            self._writes.pop(job_id, None)
        try:
            shutil.rmtree(self.job_dir(job_id), ignore_errors=True)
        except OSError:
            return False
        return True
