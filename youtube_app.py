"""
모바일 & PC 겸용 유튜브 쇼츠(9:16) · 롱폼(16:9) 자동 영상 제작기 v6 (Pixabay · Pexels 무료 영상 연동)
- 출력 포맷 선택: 📱 쇼츠(9:16 세로 1080×1920) / 🖥️ 롱폼(16:9 가로 1280×720·1920×1080)
- 길이 제한 없음: 대본(음성) 전체 길이가 그대로 영상 길이가 됩니다(180초 잘림 없음)
- 생성 결과의 실제 길이·해상도를 확인해 보여주고, 유튜브 쇼츠 자동 분류 여부를 경고
- Pixabay 무료 영상 API 연동: 장면마다 실제 배경 영상을 자동으로 받아 결합
- Pexels 영상 검색도 지원(키가 있을 때만): 두 키가 모두 있으면 한 장면씩 번갈아 가져옵니다
- 🔑 API 키는 Streamlit Secrets(PIXABAY_API_KEY · PEXELS_API_KEY)나 환경변수에 저장해 두면
  입력창 없이 자동으로 사용합니다(입력창에 새 키를 넣으면 그 키가 우선).
- 📂 대본 .json 파일 업로드: 새 파일일 때만 한 번 채우고, 깨진 파일은 경고만 띄웁니다
- 🖼️ [v6] 장면 이미지 직접 업로드: 여러 장 올리면 장면마다 천천히 줌/패닝(Ken Burns)하고
  컷 사이를 fade(0.5초)로 이어 붙여 사진이 영상처럼 흐릅니다. 이미지가 장면보다 많으면
  **버리지 않고** 장면마다 여러 컷으로 나눠 모두 씁니다(4장면·12장 → 장면당 3컷).
  순서가 뒤죽박죽이어도 Gemini AI(선택)가 대본 흐름에 맞춰 배치하고, 키가 없으면 올린 순서대로 배치합니다.
  이 모드에서는 Pixabay/Pexels 키가 없어도 됩니다.
- ✨ [v8] '내 이미지 + 스톡 영상 혼합 (AI 연상)': Gemini가 올린 이미지와 대본 장면을 함께 읽어
  이미지를 배치하고, 각 장면의 **다음 화면 흐름을 연상한 짧은 영어 스톡 검색어**를 뽑습니다.
  그러면 한 장면 안에서 내 이미지(Ken Burns) 컷과 연상된 스톡 영상 컷이 번갈아 들어갑니다.
  키·검색 결과가 없으면 업로드 이미지(또는 카드 배경)로 안전하게 폴백하고 경고로 알립니다.
- [v7] 화면 맨 위 초록 배지(`내 유튜브 채널`)·상단 제목 띠는 **기본으로 그리지 않습니다**(체크박스로만 켬).
  `STEP 1 ·` 같은 씬 번호 라벨도 없습니다.
- [v7] 자막은 장면 통째가 아니라 **실제 대사 문장마다** 그 문장이 말해지는 시각에 맞춰 갈아 끼웁니다.
  좌우 여백을 두고 자동 줄바꿈(최대 3줄)합니다.
- [v10] **쇼츠 자막 위치**: 유튜브 쇼츠 플레이어 UI와 겹치지 않게 9:16에서는 자막을
  화면 아래에서 600px(약 31%) 띄워 제목·`@채널`·`공개`·`동영상 공유` 버튼 위에 두고,
  오른쪽 240px·왼쪽 100px 여백으로 좋아요·댓글·공유 아이콘 왼편에 놓습니다(16:9 롱폼은 그대로).
- [v9] 📝 **자막 파일(.srt) 함께 만들기**: 영상에서 실제로 말하는 문장 시각에 1:1로 맞춘 `.srt`를
  MP4 옆에 함께 만들어 완성 카드에서 바로 내려받습니다(원어 자막 + 한국어 자막).
  한국어 자막은 ① 대본 장면의 `ko_narration`(ko_text · subtitle_ko) 문장을 그 장면 타임라인에 배분해
  만들고, ② 영어 대본이면 Gemini(`GEMINI_API_KEY`)로 한 번에 번역합니다. 키·API가 없거나 실패하면
  원어 자막만 남기고 이유를 경고로 알립니다(영상 제작은 그대로 진행).
- 한 장면(STEP) 안에서도 2~3컷 이상으로 잘라 화면이 자주 바뀝니다
- 음성은 문장 단위로 합성해 실제 오디오 길이에 영상 길이를 1:1로 맞춥니다
- API 키가 없거나 검색 결과가 없을 때는 다크 그라데이션 카드 배경으로 자동 대체
- [v5] 영상 생성은 백그라운드 스레드로 돌립니다. 작업 ID를 발급해 `/tmp/ytm_jobs/{job_id}/`에
  상태·진행률·완성 MP4를 남기므로, 폰에서 다른 앱을 보다 돌아오거나 새로고침해도
  `?job=<id>`와 최근 작업 목록에서 진행률·미리보기·다운로드 버튼을 그대로 다시 볼 수 있습니다.
  생성 중에도 화면이 잠기지 않아 대본을 고치거나 다른 작업을 볼 수 있습니다.
"""

import hashlib
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import streamlit as st

import image_matcher as im
import jobs as jm
import module_reload as mr
import script_json as sj
import subtitles as sub
import video_engine as ve
from api_keys import resolve_api_key, saved_secret


# ── 0) 새 커밋 반영: 파일이 바뀐 모듈만 다시 읽는다 ─────────────────────────
# Streamlit Cloud는 git push만으로 앱을 재시작하지 않는다. 이 스크립트(youtube_app.py)는
# rerun마다 새 소스로 실행되지만, 그 안에서 import한 모듈은 프로세스에 남은 예전 객체를
# 계속 쓴다. 그래서 새 함수를 추가한 커밋을 올리면
#   AttributeError: module 'video_engine' has no attribute 'is_english_script'
# 가 났고, 폰에서는 `Reboot app` 메뉴를 찾기 어려워 막혔다.
# → 파일 mtime이 달라졌거나 핵심 심볼이 빠져 있을 때만, 의존성 순서대로 다시 읽는다.
#   (매 rerun마다 무조건 다시 읽지 않으므로 속도·모듈 전역 상태가 그대로 유지된다.)
#   `jobs`는 백그라운드 작업·상태를 들고 있어 절대 건드리지 않는다.
RELOAD_ORDER = ("api_keys", "video_timing", "subtitles", "script_json",
                "image_matcher", "video_engine")
REQUIRED_SYMBOLS = {
    "api_keys": ("resolve_api_key", "saved_secret"),
    "video_timing": ("split_sentences",),
    "subtitles": ("srt_download_names", "build_subtitle_bundle"),
    "script_json": ("parse_script_json", "ScriptJSONError"),
    "image_matcher": ("is_readable_image",),
    "video_engine": ("is_english_script", "build_video_sync", "FORMATS",
                     "VOICE_OPTIONS", "is_korean_voice", "voice_label"),
}
_MODULES = mr.reload_stale_modules(
    {"api_keys": sys.modules.get("api_keys"),
     "video_timing": sys.modules.get("video_timing"),
     "subtitles": sub, "script_json": sj, "image_matcher": im, "video_engine": ve},
    order=RELOAD_ORDER,
    required=REQUIRED_SYMBOLS,
)
if _MODULES.get("image_matcher") is not None:
    im = _MODULES["image_matcher"]
if _MODULES.get("script_json") is not None:
    sj = _MODULES["script_json"]
if _MODULES.get("subtitles") is not None:
    sub = _MODULES["subtitles"]
if _MODULES.get("video_engine") is not None:
    ve = _MODULES["video_engine"]
# `from api_keys import ...`로 가져온 이름은 모듈을 다시 읽어도 자동으로 갱신되지 않으므로
# 여기서 다시 묶어 준다(이 함수들은 youtube_app 안에서 이름으로 바로 쓰인다).
if _MODULES.get("api_keys") is not None:
    resolve_api_key = _MODULES["api_keys"].resolve_api_key
    saved_secret = _MODULES["api_keys"].saved_secret

st.set_page_config(page_title="유튜브 쇼츠·롱폼 자동 제작기 v6", page_icon="🎬", layout="centered")


# ── 0) 백그라운드 작업 저장소 · 패널 ─────────────────────────────────────
JOB_POLL_SECONDS = 1.5  # 실행 중일 때 진행률 자동 갱신 주기
STATUS_ICON = {jm.STATUS_QUEUED: "⏳", jm.STATUS_RUNNING: "🎬", jm.STATUS_DONE: "✅", jm.STATUS_ERROR: "⚠️"}
STATUS_TEXT = {jm.STATUS_QUEUED: "대기 중", jm.STATUS_RUNNING: "영상 만드는 중",
               jm.STATUS_DONE: "완성", jm.STATUS_ERROR: "오류"}

KST = timezone(timedelta(hours=9))


def job_time_str(timestamp, fmt: str = "%H:%M:%S") -> str:
    """작업 시각을 한국 시간으로 보여 준다.

    Streamlit Cloud 서버 시계는 UTC라서, 그대로 `time.localtime()`을 쓰면 14:52에 만든
    작업이 05:52로 보인다. 화면에서는 항상 KST로 보여 준다.
    """
    try:
        return datetime.fromtimestamp(float(timestamp or 0), KST).strftime(fmt)
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


@st.cache_resource(show_spinner=False)
def get_job_store() -> jm.JobStore:
    """앱 프로세스 하나에 저장소 하나(모든 세션 공유). 시작할 때 오래된 작업을 정리한다."""
    store = jm.JobStore()
    try:
        store.cleanup()
    except Exception:
        pass
    return store


def qp_get(name: str):
    try:
        return st.query_params.get(name)
    except Exception:
        try:
            v = st.experimental_get_query_params().get(name)
            return v[0] if isinstance(v, list) and v else v
        except Exception:
            return None


def qp_set(name: str, value: str) -> None:
    try:
        st.query_params[name] = value
    except Exception:
        try:
            st.experimental_set_query_params(**{name: value})
        except Exception:
            pass


# ── API 키: Streamlit Secrets → 환경변수 순서로 자동으로 읽는다 ─────────────
# 공개 저장소이므로 키를 코드에 적지 않는다. Streamlit Cloud의
# Manage app → Settings → Secrets에 PIXABAY_API_KEY / PEXELS_API_KEY를 한 번만
# 넣어 두면, 입력창이 비어 있어도 그 키를 그대로 쓴다.
# 실제 해석은 api_keys.py (secrets·환경변수·입력 우선순위)에 있습니다.


def fragment(run_every):
    """Streamlit 버전에 맞는 fragment 데코레이터(1.37+ st.fragment / 이전 experimental_fragment)."""
    maker = getattr(st, "fragment", None) or getattr(st, "experimental_fragment", None)
    if maker is None or run_every is None:
        return lambda fn: fn
    try:
        return maker(run_every=run_every)
    except TypeError:
        return maker()


@st.cache_data(show_spinner=False, max_entries=2)
def load_output(path: str, size: int, mtime: float) -> bytes | None:
    """완성 MP4를 읽는다(경로·크기·수정시각이 같으면 캐시 재사용)."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


@st.cache_data(show_spinner=False, max_entries=16)
def load_side_text(path: str, size: int, mtime: float) -> str:
    """자막(.srt)처럼 옆에 둔 작은 텍스트 파일을 읽는다(경로·크기·수정시각이 같으면 캐시)."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def srt_payload(meta: dict, text_key: str, path_key: str) -> str:
    """meta에 담긴 자막 본문을 쓰고, 없으면(예전 작업) 옆에 저장된 파일에서 읽는다."""
    text = str((meta or {}).get(text_key) or "")
    if text:
        return text
    path = str((meta or {}).get(path_key) or "")
    if not path:
        return ""
    try:
        size = os.path.getsize(path)
        mtime = os.path.getmtime(path)
    except OSError:
        return ""
    return load_side_text(path, size, mtime)


def render_subtitle_downloads(job: dict, meta: dict) -> None:
    """완성 카드의 .srt 다운로드 버튼 — 한국어 자막과 (서로 다를 때) 원어 자막."""
    meta = meta or {}
    ko_text = srt_payload(meta, "ko_srt_text", "ko_srt_path")
    srt_text = srt_payload(meta, "srt_text", "srt_path")
    if not ko_text and not srt_text:
        return

    job_id = str(job.get("id") or "job")
    names = sub.srt_download_names(job.get("output_name"), meta)
    if ko_text:
        st.download_button(
            label="📝 한국어 자막 다운로드 (.srt)",
            data=ko_text.encode("utf-8"),
            file_name=names["ko"],
            mime="application/x-subrip",
            use_container_width=True,
            key=f"dl_ko_{job_id}",
        )
    if srt_text and srt_text != ko_text:
        label = "📝 원어 자막 다운로드 (.srt)" if meta.get("srt_language") != "en" \
            else "📝 영어 원어 자막 다운로드 (.srt)"
        st.download_button(
            label=label,
            data=srt_text.encode("utf-8"),
            file_name=names["original"],
            mime="application/x-subrip",
            use_container_width=True,
            key=f"dl_srt_{job_id}",
        )
    if ko_text or srt_text:
        bits: list[str] = []
        source = meta.get("ko_srt_source")
        if source == "gemini":
            bits.append("한국어 자막: Gemini 자동 번역")
        elif source == "script":
            bits.append("한국어 자막: 대본의 ko_narration")
        elif source == "original":
            bits.append("한국어 대본 그대로")
        cues = meta.get("ko_srt_cues") or meta.get("srt_cues")
        if cues:
            bits.append(f"자막 {cues}줄")
        note = "유튜브 스튜디오 → 자막 → 업로드에서 .srt를 올리면 됩니다."
        st.caption(" · ".join(bits) + (" — " if bits else "") + note)


def run_video_job(store: jm.JobStore, job_id: str, cfg: dict, pixabay_key: str,
                  overrides: dict, output_name: str, pexels_key: str = "",
                  image_paths: list[str] | None = None, auto_match_images: bool = True,
                  gemini_key: str = "", mix_stock_with_images: bool = False,
                  make_subtitles: bool = True) -> None:
    """작업 스레드 본체 — Streamlit API를 호출하지 않고 저장소만 갱신한다."""
    store.mark_running(job_id)
    out_path = store.output_path(job_id, output_name)

    def report(frac, text):
        store.update_progress(job_id, frac, text)

    try:
        meta: dict = {}
        # overrides에는 UI 톤 프리셋이 그대로 들어온다. 영어 대본에 기본 한국어 프리셋이
        # 실려 와도 build_video_sync → resolve_options가 영어 원어민 음성으로 바꿔 준다.
        ve.build_video_sync(cfg, pixabay_key, progress=report, overrides=overrides,
                            meta=meta, output_path=out_path, pexels_key=pexels_key,
                            image_paths=image_paths, auto_match_images=auto_match_images,
                            gemini_key=gemini_key, mix_stock_with_images=mix_stock_with_images,
                            make_subtitles=make_subtitles)
        # 이미지 저장 단계에서 남긴 경고(일부 실패·임시 폴더 우회)를 완성 카드에 함께 보여 준다.
        saved_warnings = list((store.get(job_id) or {}).get("image_save_warnings") or [])
        # 렌더가 끝났으니 업로드 이미지는 '완성' 처리 **전에** 정리한다.
        # (완성 상태를 본 화면·테스트가 바로 확인해도 임시 이미지가 남지 않게 — 순서 경쟁 제거)
        if image_paths:
            store.discard_images(job_id)
            image_paths = None
        store.finish(job_id, out_path, meta, warnings=saved_warnings + list(meta.get("warnings") or []))
    except Exception as e:  # noqa: BLE001 — 어떤 예외든 화면에 남긴다
        detail = str(e).strip() or type(e).__name__
        store.fail(job_id, detail)
    finally:
        # 업로드 이미지는 렌더가 끝나면 지운다(완성 MP4는 그대로 남는다).
        if image_paths:
            store.discard_images(job_id)


def render_job_panel(store: jm.JobStore, job: dict, is_current: bool = True) -> None:
    """작업 상태 카드 — 진행률 · 완성 MP4 미리보기 · 다운로드 버튼."""
    status = job.get("status", jm.STATUS_QUEUED)
    icon = STATUS_ICON.get(status, "•")
    label = STATUS_TEXT.get(status, status)
    created = job_time_str(job.get("created_at"))

    st.markdown(f"### {icon} {label} · {job.get('title') or '제목 없음'}")
    bits = [f"작업 `{job['id']}`", created, job.get("format_label") or jm.format_label(job.get("format"))]
    st.caption(" · ".join(str(b) for b in bits if b))

    if status in jm.ACTIVE_STATUSES:
        st.progress(max(0.0, min(1.0, float(job.get("progress") or 0.0))),
                    text=job.get("message") or "영상 생성 중...")
        started = job.get("started_at") or job.get("created_at") or time.time()
        st.caption(f"경과 {ve.format_seconds(max(0.0, time.time() - float(started)))} · "
                   "이 화면을 닫거나 새로고침해도 작업은 계속 됩니다.")
    elif status == jm.STATUS_ERROR:
        st.error(f"영상 생성에 실패했습니다.\n\n{job.get('error') or '알 수 없는 오류'}")
        st.caption("대본(JSON) 형식과 음성 설정을 확인한 뒤 다시 시도해 주세요. "
                   "같은 오류가 반복되면 알려 주세요.")

    if status == jm.STATUS_DONE:
        meta = job.get("meta") or {}
        out_path = job.get("output_path")
        size = int(job.get("output_size") or 0)
        mtime = 0.0
        try:
            mtime = os.path.getmtime(out_path) if out_path else 0.0
        except OSError:
            mtime = 0.0
        data = load_output(out_path, size, mtime) if out_path else None

        if data is None:
            st.warning("완성 파일을 찾지 못했습니다(임시 폴더가 정리됐을 수 있습니다). 다시 만들어 주세요.")
        else:
            st.video(data)
            dur = meta.get("duration")
            wh = f"{meta.get('width')}×{meta.get('height')}" if meta.get("width") else ""
            st.success(
                f"완성! **{wh} · {ve.format_seconds(dur) if dur else '-'}** · "
                f"장면 {meta.get('scenes', '-')}개 / 컷 {meta.get('cuts', '-')}개 · "
                f"{size / (1024 * 1024):.1f}MB"
            )
            if meta.get("voice"):
                st.caption(
                    f"🔊 음성: {meta.get('voice_label') or ve.voice_label(meta['voice'])} · "
                    f"속도 {int(meta.get('rate_pct') or 0):+d}% · 피치 {int(meta.get('pitch_hz') or 0):+d}Hz"
                )
            for w in job.get("warnings") or []:
                st.warning(w)
            if meta.get("image_mode"):
                bits = [f"업로드 이미지 {meta.get('images_used') or meta.get('image_count', 0)}장 모두 사용"]
                if meta.get("hybrid_mode"):
                    bits.append(f"연상 스톡 클립 {meta.get('hybrid_stock_clips') or 0}컷 · "
                                f"{meta.get('hybrid_stock_scenes') or 0}개 장면")
                if meta.get("hybrid_scene_cuts"):
                    bits.append("장면별 컷 " + "·".join(str(n) for n in meta["hybrid_scene_cuts"]))
                elif meta.get("scene_cuts"):
                    bits.append("장면별 컷 " + "·".join(str(n) for n in meta["scene_cuts"]))
                if meta.get("transitions"):
                    bits.append(f"컷 전환 {meta.get('transition') or 'fade'} {meta['transitions']}회")
                st.caption(" · ".join(bits))
                if meta.get("hybrid_mode") and meta.get("hybrid_queries"):
                    terms = [q for qs in meta["hybrid_queries"] for q in (qs or [])]
                    if terms:
                        st.caption("AI 연상 검색어: " + ", ".join(terms[:8])
                                   + (" …" if len(terms) > 8 else ""))
            if meta.get("subtitle_blocks"):
                st.caption(f"자막: 실제 대사 {meta['subtitle_blocks']}개 구간에 맞춰 표시 · "
                           f"상단 배너 {'표시' if meta.get('top_banner') else '없음'}")
            if meta.get("image_note"):
                st.caption(meta["image_note"])
            if not (job.get("warnings") or []) and meta.get("duration"):
                st.caption("가로(16:9) 영상이라 유튜브에 일반 동영상으로 올라갑니다.")
            st.download_button(
                label="⬇️ MP4 파일 다운로드",
                data=data,
                file_name=job.get("output_name") or "video.mp4",
                mime="video/mp4",
                use_container_width=True,
                key=f"dl_{job['id']}",
            )
            # 2026-12-13: 영상과 함께 만든 .srt 자막(한국어 · 원어) 다운로드
            render_subtitle_downloads(job, meta)
            st.caption("작업 파일은 서버에 2시간까지만 보관됩니다. 지금 다운로드해 두세요.")

    if is_current and status in jm.ACTIVE_STATUSES:
        if st.button("🔄 상태 확인", use_container_width=True, key=f"check_{job['id']}"):
            st.rerun()


# ── 샘플 대본 ──────────────────────────────────────────────────────────
SAMPLE_JSON = {
    "mode": "shorts",
    "output_name": "brain_doorway_video.mp4",
    "channel_name": "1분 뇌과학 연구소",
    "title": "방에 들어가자마자\n까먹는 진짜 이유",
    "voice": "ko-KR-HyunsuMultilingualNeural",
    "rate": "+4%",
    "pitch": "-6Hz",
    "sentence_gap": 0.2,
    "cut_max": 4.5,
    "scenes": [
        {
            "keyword": "door open",
            "keywords": ["door open", "walking hallway"],
            "heading": "현관문만 지나면 까먹는 이유",
            "narration": "방금까지 손에 뭘 가지러 왔는지, 문만 열고 들어가면 머릿속이 하얘진 적 있으시죠?",
            "subtitle": "문만 열고 들어가면\n머릿속이 하얘지는 이유!",
        },
        {
            "keyword": "brain network",
            "keywords": ["brain network", "science laboratory"],
            "heading": "뇌의 문지방 효과",
            "narration": "심리학에서는 이걸 문지방 효과라고 부릅니다. 우리 뇌는 문을 통과할 때마다 새로운 공간이 시작됐다고 판단해요.",
            "subtitle": "뇌는 문을 통과할 때마다\n새 공간이 시작됐다고 판단합니다.",
        },
        {
            "keyword": "desk work",
            "keywords": ["desk work", "office window"],
            "heading": "기억 파일 자동 정리",
            "narration": "그래서 방금 전 방에서 만든 기억을 서랍에 넣고 리셋 버튼을 눌러버리는 겁니다.",
            "subtitle": "이전 방의 기억을 서랍에 넣고\n리셋 버튼을 눌러버리는 것!",
        },
        {
            "keyword": "thinking idea",
            "keywords": ["thinking idea", "sunlight window"],
            "heading": "1초 해결 꿀팁",
            "narration": "기억이 안 날 땐 방금 있던 방으로 한 걸음만 다시 돌아가 보세요. 뇌가 아까 서랍을 금방 다시 열어줍니다.",
            "subtitle": "방금 있던 방으로\n한 걸음만 다시 돌아가 보세요!",
        },
    ],
}

# 4분 30초(270초) 롱폼 예시 — 실제 추정 길이 약 4분 3x초(음성 +4% 기준).
SAMPLE_LONGFORM_JSON = {
    "mode": "longform",
    "format": "longform_720p",
    "output_name": "rate_cut_longform.mp4",
    "channel_name": "슬기로운 경제생활",
    "title": "금리 인하가 시작되면\n월급·예금·주식은 어떻게 바뀔까",
    "voice": "ko-KR-HyunsuMultilingualNeural",
    "rate": "+4%",
    "pitch": "-6Hz",
    "sentence_gap": 0.2,
    "scenes": [
        {
            "keyword": "stock market chart",
            "keywords": ["stock market chart", "economy news"],
            "heading": "금리 인하, 왜 다들 기다릴까",
            "narration": "요즘 뉴스를 보면 금리 인하라는 말이 하루도 빠지지 않습니다. 그런데 금리가 내려간다는 게 내 통장과 월급, 그리고 주식 계좌에 어떤 순서로 영향을 주는지는 잘 설명해 주지 않아요. 오늘은 그 순서를 처음부터 하나씩 짚어 보려고 합니다. 어렵게 느껴지는 금리 이야기를 생활의 언어로 풀어 볼게요. 금리를 이해하면 세상이 조금 다르게 보입니다. 왜 예금 이자가 오르내리는지, 왜 대출 상환액이 달라지는지, 왜 어떤 주식이 먼저 움직이는지가 한 줄로 연결되거든요. 천천히 따라오시면 오늘부터 뉴스가 조금 더 잘 읽히실 거예요.",
            "subtitle": "금리 인하가 내 통장과 월급,\n주식 계좌에 닿는 순서",
        },
        {
            "keyword": "bank building",
            "keywords": ["bank building", "money coins"],
            "heading": "금리란 무엇인가",
            "narration": "금리는 돈을 빌리는 값, 그리고 돈을 맡기는 값입니다. 은행에 예금하면 이자를 받고, 대출을 받으면 이자를 냅니다. 이 값은 시장에서 아무렇게나 정해지지 않고, 중앙은행이 정한 기준금리를 중심으로 움직입니다. 기준금리가 오르면 돈을 빌리는 값이 비싸지고, 내리면 싸집니다. 그래서 금리 뉴스는 곧 돈의 값이 바뀐다는 신호인 셈입니다. 우리나라에서는 한국은행 금융통화위원회가 기준금리를 정하고, 시중은행의 예금과 대출 금리가 그 위에서 조금씩 조정됩니다. 금리를 볼 때는 오른다 내린다보다 왜 그렇게 됐는지에 주목하면 훨씬 이해가 빨라집니다.",
            "subtitle": "돈을 빌리는 값, 맡기는 값을\n한 줄로 움직이는 기준금리",
        },
        {
            "keyword": "piggy bank",
            "keywords": ["piggy bank", "savings money"],
            "heading": "예금·적금 이자의 방향",
            "narration": "금리가 내려가면 가장 먼저 체감하는 곳이 예금 통장입니다. 예금 금리가 낮아지면 같은 돈을 맡겨도 이자가 줄어들죠. 반대로 금리가 오르던 시기에는 예금만으로도 나름의 수익이 났습니다. 그래서 금리 인하기에는 사람들이 예금에서 조금씩 눈을 돌립니다. 채권이나 배당주처럼 다른 곳에서 이자를 대신 받으려는 움직임이 생기는 거예요. 다만 예금은 원금이 보장되는 대신 수익이 낮고, 다른 자산은 수익이 클 수 있는 만큼 위험도 함께 커집니다. 그래서 금리가 내릴 때일수록 내가 감당할 수 있는 위험이 어디까지인지 먼저 정해 두는 게 중요합니다.",
            "subtitle": "예금 이자는 줄고\n다른 곳으로 눈이 돌아갑니다",
        },
        {
            "keyword": "house loan",
            "keywords": ["house keys", "document contract"],
            "heading": "대출 이자와 월급의 관계",
            "narration": "금리는 대출에도 바로 영향을 줍니다. 주택담보대출이나 신용대출의 금리가 내려가면 매달 갚는 돈이 줄어듭니다. 반대로 오르면 같은 원금이라도 이자 부담이 커지죠. 그래서 금리 인하기는 대출이 있는 사람에게는 숨통이 트이는 시기입니다. 다만 변동금리 대출은 금리가 다시 오를 때 부담도 함께 커지니, 고정금리로 바꿀지 함께 따져 보셔야 합니다. 월급은 금리와 직접 연결되지 않아 보이지만, 회사가 돈을 빌리는 비용이 줄면 투자와 채용 여력이 조금씩 늘어납니다. 그래서 금리 방향은 몇 달 뒤의 고용과 임금에도 영향을 줍니다. 내 통장의 숫자만 보지 말고 회사의 자금 사정도 함께 보라는 이유가 여기에 있습니다.",
            "subtitle": "대출 이자는 줄고\n회사의 채용 여력은 늘어납니다",
        },
        {
            "keyword": "trading screen",
            "keywords": ["stock trading", "city skyline night"],
            "heading": "주식시장은 먼저 움직인다",
            "narration": "주식시장은 금리 변화에 가장 먼저 반응합니다. 금리가 내려가면 기업이 돈을 빌리는 비용이 줄고, 미래의 이익을 현재 가치로 환산할 때 쓰는 할인율도 낮아집니다. 그래서 성장주와 기술주가 먼저 움직입니다. 반대로 금리가 오르면 이런 종목들이 먼저 조정을 받죠. 다만 금리 인하가 경기 침체 때문에 이뤄지는 경우에는 이야기가 달라집니다. 좋은 신호로 시작된 인하인지, 나쁜 신호로 시작된 인하인지를 구분해야 하는 이유입니다. 시장이 금리만 보고 반응하지 않는 날에는 그 배경을 함께 확인해 보세요.",
            "subtitle": "좋은 인하인지 나쁜 인하인지\n배경부터 확인해야 합니다",
        },
        {
            "keyword": "personal finance",
            "keywords": ["calculator notebook", "coffee notebook"],
            "heading": "정리: 내 돈 관리 순서",
            "narration": "정리해 볼게요. 금리가 내려가면 예금 이자는 줄고, 대출 이자도 줄고, 주식시장은 먼저 반응합니다. 셋 중 내 생활에 가장 크게 닿는 것은 대출과 예금입니다. 그래서 금리 뉴스가 나오면 내 대출 금리와 예금 만기를 먼저 확인하시고, 그다음에 투자 계획을 조정하는 순서가 안전합니다. 금리는 하루아침에 바뀌지 않습니다. 몇 개월에 걸쳐 서서히 움직이니, 오늘 결정하지 않아도 되는 일은 천천히 판단하셔도 됩니다. 대신 방향이 정해졌을 때 바로 움직일 수 있도록 내 돈의 구조를 미리 정리해 두세요. 오늘 이야기가 통장을 한 번 들여다보는 계기가 되었으면 좋겠습니다.",
            "subtitle": "대출 금리와 예금 만기 먼저,\n그다음이 투자 계획입니다",
        },
    ],
}

st.title("유튜브 쇼츠 · 롱폼 자동 제작기 v6")
st.caption("배경은 **스톡 영상**(Pixabay · Pexels 무료 API 키, Streamlit Secrets 저장 가능)이나 "
           "**내 이미지 업로드**(장면마다 천천히 움직이고 fade로 이어짐 · Gemini AI 순서 자동 맞춤), "
           "또는 이미지를 올린 뒤 **✨ 내 이미지 + 스톡 영상 혼합**(Gemini가 장면 흐름을 읽어 연상한 스톡 영상을 사이사이에) 중에 고르세요. "
           "쇼츠(9:16)와 롱폼(16:9)을 골라 만들 수 있고, 길이는 대본 분량 그대로 나옵니다.")

# ── 0) 진행 중 · 최근 작업 패널 ─────────────────────────────────────────
# 영상 생성은 백그라운드 스레드가 맡고, 화면은 저장소(job.json)를 읽어 그린다.
# → 새로고침·?job=<id> 재방문·폰에서 다른 앱 보고 돌아와도 진행률과 완성 파일이 그대로 보인다.
store = get_job_store()

if "active_job_id" not in st.session_state:
    st.session_state["active_job_id"] = None

param_job = qp_get("job")
if param_job:
    param_job = str(param_job)
    if store.get(param_job) is not None:
        st.session_state["active_job_id"] = param_job
    else:
        st.session_state["active_job_id"] = None

current_job_id = st.session_state.get("active_job_id")
current_job = store.get(current_job_id) if current_job_id else None
if current_job is None:
    current_job_id = None
    st.session_state["active_job_id"] = None

if current_job:
    if current_job["status"] in jm.ACTIVE_STATUSES:
        # 실행 중에만 자동 갱신(1.5초). 끝나는 순간엔 한 번만 전체 재실행해 정적 패널로 바꾼다.
        @fragment(JOB_POLL_SECONDS)
        def _live_job_panel():
            job_now = store.get(current_job_id)
            if job_now is None:
                st.info("작업 정보를 찾지 못했습니다.")
                return
            render_job_panel(store, job_now)
            if job_now["status"] not in jm.ACTIVE_STATUSES:
                st.rerun()

        _live_job_panel()
    else:
        render_job_panel(store, current_job)

    if st.button("✖ 이 작업 닫기", key="close_job", use_container_width=True):
        st.session_state["active_job_id"] = None
        try:
            del st.query_params["job"]
        except Exception:
            pass
        st.rerun()
    st.divider()

# 최근 작업 목록 — /tmp/ytm_jobs/ 기준 최신 5건
recent_jobs = store.recent(limit=jm.DEFAULT_KEEP)
with st.expander(f"🗂 최근 작업 {len(recent_jobs)}건 (최대 {jm.DEFAULT_KEEP}건 보관)",
                 expanded=current_job is None and bool(recent_jobs)):
    if not recent_jobs:
        st.caption("아직 만든 작업이 없습니다.")
    for j in recent_jobs:
        icon = STATUS_ICON.get(j.get("status"), "•")
        state = STATUS_TEXT.get(j.get("status"), j.get("status", ""))
        when = job_time_str(j.get("created_at"), "%m-%d %H:%M")
        is_now = current_job_id == j["id"]
        row_l, row_r = st.columns([4, 1])
        row_l.markdown(
            f"{icon} **{j.get('title') or '제목 없음'}**"
            f"{'  ← 지금 보는 중' if is_now else ''}  \n"
            f"{when} · {state} · {j.get('format_label') or ''}"
        )
        if not is_now and row_r.button("보기", key=f"open_{j['id']}", use_container_width=True):
            st.session_state["active_job_id"] = j["id"]
            qp_set("job", j["id"])
            st.rerun()
    if st.button("🔄 목록 새로고침", key="refresh_job_list", use_container_width=True):
        st.rerun()

# ── 1) 영상 포맷 ────────────────────────────────────────────────────────
SHORTS_LABEL = "📱 쇼츠 (9:16 세로)"
LONGFORM_LABEL = "🖥️ 롱폼 (16:9 가로)"

format_choice = st.radio(
    "영상 포맷",
    [SHORTS_LABEL, LONGFORM_LABEL],
    index=0,
    horizontal=True,
    help="유튜브는 3분 이하의 세로(9:16) 영상을 업로드 경로와 상관없이 쇼츠로 분류합니다. "
         "일반 동영상으로 올리려면 롱폼(16:9)을 고르세요.",
)

if format_choice == LONGFORM_LABEL:
    res_label = st.selectbox(
        "롱폼 해상도",
        ["1280×720 (가볍고 빠름 · 권장)", "1920×1080 (고화질 · 렌더링 오래 걸림)"],
        index=0,
    )
    format_key = "longform_720p" if res_label.startswith("1280") else "longform_1080p"
else:
    format_key = "shorts"

fmt = ve.FORMATS[format_key]
st.caption(f"출력: **{fmt['width']}×{fmt['height']} · 30fps** · 길이 제한 없음 "
           f"(대본·음성 전체 길이가 그대로 영상 길이가 됩니다)")

# 상단 배지·제목 띠는 기본으로 그리지 않는다(화면이 가려지거나 잘리지 않게).
show_top_banner = st.checkbox(
    "상단 제목 배너 표시 (기본: 꺼짐)",
    value=False,
    key="show_top_banner",
    help="켜면 화면 위쪽에 채널 배지와 영상 제목을 얹습니다. 기본값은 꺼짐이라 "
         "사진·영상이 가려지지 않고, 자막만 아래쪽에 깔립니다.",
)

# ── 1-a) .srt 자막 파일 함께 만들기 (2026-12-13) ───────────────────────
# 영상에서 실제로 말하는 문장 시각에 맞춘 .srt를 MP4 옆에 함께 만든다.
# 대본이 영어면 Gemini(GEMINI_API_KEY)로 한국어 자막도 한 번에 번역해 준다.
make_subtitles = st.checkbox(
    "📝 자막 파일(.srt) 함께 만들기 (한국어 번역 포함)",
    value=True,
    key="make_subtitles",
    help="영상에서 실제로 말하는 문장 시각에 1:1로 맞춘 .srt 자막을 만들어 MP4와 함께 받을 수 있게 합니다. "
         "대본 장면에 ko_narration(한국어 문장)을 넣었거나 대본이 한국어면 그 문장 그대로, "
         "영어 대본이면 Gemini가 한국어로 번역해서 유튜브 스튜디오에 바로 올릴 수 있게 합니다.",
)
subtitle_gemini_saved = saved_secret("GEMINI_API_KEY")
if make_subtitles:
    if subtitle_gemini_saved:
        st.caption("✅ 저장된 GEMINI_API_KEY로 영어 대본의 한국어 자막까지 함께 만듭니다.")
    else:
        st.caption("키 없이도 한국어 대본·`ko_narration`(장면별 한국어 문장)은 한국어 자막이 만들어집니다. "
                   "영어 대본을 한국어 자막으로 바꾸려면 GEMINI_API_KEY가 필요합니다.")

# ── 1-b) 내 이미지로 만들기 (선택) ─────────────────────────────────────
# 업로드한 이미지를 장면마다 천천히 움직이고(Ken Burns) fade로 잇는다.
# 순서가 뒤죽박죽이어도 Gemini 비전이 대본 흐름에 맞춰 다시 배치한다(키가 없으면 올린 순서).
UPLOAD_LABEL = "🖼️ 내 이미지로 영상 만들기"
HYBRID_LABEL = "✨ 내 이미지 + 스톡 영상 혼합 (AI 연상)"
STOCK_LABEL = "🎬 스톡 영상 (Pixabay · Pexels)"

st.markdown("**🖼️ 장면 이미지 직접 업로드 (선택)**")
uploaded_images = st.file_uploader(
    "장면 이미지 직접 업로드 (선택)",
    type=["png", "jpg", "jpeg", "webp"],
    accept_multiple_files=True,
    key="scene_images",
    help="AI로 만든 장면 이미지를 여러 장 올리면, 장면마다 천천히 줌/패닝하고 장면 사이를 "
         "fade(0.5초)로 부드럽게 이어 영상처럼 만듭니다. 순서가 뒤죽박죽이어도 Gemini AI가 "
         "대본 흐름에 맞춰 배치합니다(PNG · JPG · JPEG · WEBP).",
)

image_uploads: list[tuple[str, bytes]] = []
dropped_images: list[str] = []
for f in uploaded_images or []:
    # UploadedFile은 한 번 read()하면 다음 read()가 빈 값이라 getvalue() 계열로 통일해서 읽는다
    # (jobs.uploaded_file_bytes: getvalue → seek(0)+read → getbuffer 순서).
    data = jm.uploaded_file_bytes(f)
    if not data:
        dropped_images.append(f"{getattr(f, 'name', '이미지')}(읽을 수 없음)")
        continue
    if not im.is_readable_image(data):
        dropped_images.append(getattr(f, "name", "이미지"))
        continue
    image_uploads.append((getattr(f, "name", "") or "image", data))

if dropped_images:
    st.error("이미지로 열 수 없어 제외한 파일: " + ", ".join(dropped_images))

if image_uploads:
    st.caption(f"업로드한 이미지 **{len(image_uploads)}장** — 올린 이미지는 버리지 않고 장면에 나눠 **모두** 씁니다"
               "(예: 4장면·12장 → 장면당 3컷). AI 자동 맞춤을 끄면 이 순서 그대로 배치됩니다. "
               "✨ 혼합 모드를 고르면 이미지 사이에 AI가 연상한 스톡 영상이 들어갑니다.")
    cols = st.columns(4)
    for i, (name, data) in enumerate(image_uploads[:8]):
        with cols[i % 4]:
            st.image(data, caption=f"{i + 1}. {name}", width=120)
    if len(image_uploads) > 8:
        st.caption(f"… 외 {len(image_uploads) - 8}장")

if image_uploads:
    bg_source = st.radio(
        "배경 소스",
        [UPLOAD_LABEL, HYBRID_LABEL, STOCK_LABEL],
        index=0,
        horizontal=True,
        key="bg_source",
        help="내 이미지로 만들면 Pixabay/Pexels 키가 없어도 됩니다. "
             "혼합(✨)은 올린 이미지를 먼저 보여 주고, Gemini가 장면 내용으로 연상한 스톡 영상을 "
             "사이사이에 넣습니다.",
    )
else:
    bg_source = STOCK_LABEL

use_my_images = bg_source == UPLOAD_LABEL and bool(image_uploads)
use_hybrid = bg_source == HYBRID_LABEL and bool(image_uploads)
uses_images = use_my_images or use_hybrid
auto_match_images = False
gemini_key = ""

if use_my_images:
    auto_match_images = st.checkbox(
        "이미지 순서 자동 맞춤 (Gemini AI)",
        value=True,
        key="auto_match_images",
        help="대본 장면의 제목·자막·내레이션을 읽고 이미지를 흐름에 맞는 장면에 배치합니다. "
             "키가 없거나 실패하면 올린 순서대로 안전하게 배치하고 안내합니다.",
    )
    if auto_match_images:
        gemini_saved = saved_secret("GEMINI_API_KEY")
        gemini_typed = st.text_input(
            "Gemini API 키 (이미지 순서 자동 맞춤)",
            type="password",
            key="gemini_key_input",
            help="aistudio.google.com/apikey 에서 무료로 발급받을 수 있습니다. "
                 "Streamlit Secrets에 GEMINI_API_KEY로 저장해 두면 입력하지 않아도 됩니다.",
        )
        if gemini_saved:
            st.caption("✅ 저장된 Secrets 키를 사용 중입니다 (새 키를 입력하면 덮어씁니다) — GEMINI_API_KEY")
        gemini_key = resolve_api_key(gemini_typed, gemini_saved)
        if not gemini_key:
            st.caption("키가 없으면 올린 순서대로 배치합니다(영상 제작은 그대로 진행됩니다).")
    else:
        st.caption("자동 맞춤을 끄면 올린 순서 그대로 장면에 배치합니다.")
elif use_hybrid:
    st.caption("✨ **혼합 모드** — 올린 이미지를 장면마다 먼저 보여 주고, Gemini가 그 장면의 내용과 "
               "다음 화면 흐름을 읽어 연상한 **영어 스톡 검색어**로 무료 영상을 받아 사이사이에 넣습니다. "
               "(이미지가 장면보다 적으면 핵심 장면에만 이미지가 들어갑니다.)")
    auto_match_images = st.checkbox(
        "Gemini AI 연상 사용 (이미지 배치 + 스톡 검색어)",
        value=True,
        key="hybrid_ai",
        help="끄면 올린 순서대로 이미지를 배치하고 대본의 keyword·keywords로만 스톡 영상을 찾습니다.",
    )
    if auto_match_images:
        gemini_saved = saved_secret("GEMINI_API_KEY")
        gemini_typed = st.text_input(
            "Gemini API 키 (이미지 배치 + 스톡 연상)",
            type="password",
            key="gemini_key_input",
            help="aistudio.google.com/apikey 에서 무료로 발급받을 수 있습니다. "
                 "Streamlit Secrets에 GEMINI_API_KEY로 저장해 두면 입력하지 않아도 됩니다.",
        )
        if gemini_saved:
            st.caption("✅ 저장된 Secrets 키를 사용 중입니다 (새 키를 입력하면 덮어씁니다) — GEMINI_API_KEY")
        gemini_key = resolve_api_key(gemini_typed, gemini_saved)
        if not gemini_key:
            st.caption("키가 없으면 대본 keywords와 올린 순서로 진행합니다(영상 제작은 그대로).")
    else:
        st.caption("AI 연상을 끄면 올린 순서와 대본 keywords로 스톡 영상을 찾습니다.")

pixabay_saved = saved_secret("PIXABAY_API_KEY")
pexels_saved = saved_secret("PEXELS_API_KEY")
pixabay_key = ""
pexels_key = ""

if use_my_images:
    st.caption("🖼️ 내 이미지로 만들 때는 배경 영상 API 키가 필요 없습니다.")
else:
    st.markdown("**🎞️ 배경 영상 API 키** (선택 사항)")
    if use_hybrid:
        st.caption("✨ 혼합 모드에서 이미지 사이에 넣을 스톡 영상을 받으려면 키가 필요합니다. "
                   "키가 없으면 내 이미지만으로 만듭니다.")
    pixabay_typed = st.text_input(
        "Pixabay 무료 API 키",
        type="password",
        key="pixabay_key_input",
        help="pixabay.com/api/docs/ 에서 로그인하면 바로 보이는 키를 붙여넣으세요. "
             "Streamlit Secrets에 PIXABAY_API_KEY로 저장해 두면 입력하지 않아도 됩니다.",
    )
    if pixabay_saved:
        st.caption("✅ 저장된 Secrets 키를 사용 중입니다 (새 키를 입력하면 덮어씁니다) — PIXABAY_API_KEY")

    pexels_typed = st.text_input(
        "Pexels 무료 API 키 (이미 키가 있는 경우만)",
        type="password",
        key="pexels_key_input",
        help="Pexels는 현재 신규 API 키 발급을 중단했습니다(pexels.com/api 안내). "
             "이미 키가 있거나 나중에 발급이 재개되면 여기에 넣거나 Secrets에 PEXELS_API_KEY로 저장하세요.",
    )
    if pexels_saved:
        st.caption("✅ 저장된 Secrets 키를 사용 중입니다 (새 키를 입력하면 덮어씁니다) — PEXELS_API_KEY")

    pixabay_key = resolve_api_key(pixabay_typed, pixabay_saved)
    pexels_key = resolve_api_key(pexels_typed, pexels_saved)
    if pixabay_key and pexels_key:
        st.caption("💡 Pixabay·Pexels 키가 모두 있어 장면마다 두 곳의 클립을 번갈아 가져옵니다.")
    elif pixabay_key or pexels_key:
        st.caption(f"{('Pixabay' if pixabay_key else 'Pexels')} 키로 배경 영상을 가져옵니다.")
    else:
        st.caption("키가 없으면 깔끔한 카드 배경으로 제작됩니다.")

with st.expander("🎙️ 음성 톤 설정 (기본: 차분한 중저음)", expanded=False):
    tone = st.selectbox("톤 프리셋", list(ve.TONE_PRESETS.keys()), index=0)
    preset = ve.TONE_PRESETS.get(tone)
    default_voice = preset["voice"] if preset else ve.DEFAULT_VOICE
    default_rate = preset["rate"] if preset else 4
    default_pitch = preset["pitch"] if preset else -6

    voice_label = st.selectbox(
        "음성",
        list(ve.VOICE_OPTIONS.keys()),
        index=list(ve.VOICE_OPTIONS.values()).index(default_voice)
        if default_voice in ve.VOICE_OPTIONS.values()
        else 0,
        key=f"voice_{tone}",
    )
    rate_pct = st.slider("말 속도 (%)", min_value=-10, max_value=20, value=int(default_rate), step=1,
                         key=f"rate_{tone}")
    pitch_hz = st.slider("피치 (Hz · 낮을수록 중저음)", min_value=-15, max_value=6,
                         value=int(default_pitch), step=1, key=f"pitch_{tone}")
    st.caption("프리셋을 고른 뒤 슬라이더로 중저음·속도를 더 다듬을 수 있습니다. "
               "'JSON 설정 그대로'를 고르면 아래 대본 안의 voice/rate/pitch 값이 쓰입니다. "
               "영어 대본은 자동으로 영어 원어민 음성이 적용됩니다.")

# ── 2) 대본(JSON) ──────────────────────────────────────────────────────
# 위젯(key="script_json") 값을 스크립트 안에서 바꾸면 StreamlitAPIException이 난다.
# → 값을 바꾸는 일은 모두 콜백(on_click)이나 "다음 실행에서 비우기" 플래그로 처리한다.
def fill_script(text: str) -> None:
    """예시 대본 채우기 — 버튼 콜백에서 실행되므로 위젯 재생성 전에 값이 바뀐다."""
    st.session_state["script_json"] = text
    st.session_state.pop("_script_clear_note", None)


def clear_script() -> None:
    """🧹 대본 전체 지우기 — 예시 대본이 기본값으로 다시 채워지지 않도록 세션 값을 직접 비운다."""
    st.session_state["script_json"] = ""
    st.session_state["_script_clear_note"] = True


# 영상 만들기 직후(다음 실행 시작 시) 대본을 비우라는 신호.
# 이미 그려진 text_area의 값을 같은 실행에서 바꾸면 예외가 나므로, 한 번 쉬었다가 비운다.
if st.session_state.pop("_clear_script_on_next_run", False):
    st.session_state["script_json"] = ""
    st.session_state["_script_clear_note"] = True

if "script_json" not in st.session_state:
    st.session_state["script_json"] = json.dumps(SAMPLE_JSON, ensure_ascii=False, indent=2)

sample_a, sample_b = st.columns(2)
sample_a.button(
    "📱 쇼츠 예시 채우기",
    use_container_width=True,
    on_click=fill_script,
    args=(json.dumps(SAMPLE_JSON, ensure_ascii=False, indent=2),),
)
sample_b.button(
    "🖥️ 롱폼 4분 30초 예시 채우기",
    use_container_width=True,
    on_click=fill_script,
    args=(json.dumps(SAMPLE_LONGFORM_JSON, ensure_ascii=False, indent=2),),
)

# ── 📂 대본 JSON 파일 불러오기 ─────────────────────────────────────────
# file_uploader는 같은 파일을 계속 들고 있으므로, (이름, 크기, sha1) 서명을 세션에 남겨
# '새 파일이 올라왔을 때만' 한 번 채운다(무한 st.rerun()·전체 지우기 후 재덮어쓰기 방지).
# 값은 아래 text_area(key="script_json")가 만들어지기 전에 채우고 rerun으로 넘긴다.
def _upload_digest(name: str, data: bytes) -> tuple:
    return (name, len(data), hashlib.sha1(data).hexdigest())


def _decode_script_upload(data: bytes) -> tuple:
    """UTF-8(BOM 허용)로 읽고, 안 되면 윈도우 메모장 기본값(CP949)으로 한 번 더 시도한다."""
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding), None
        except UnicodeDecodeError:
            continue
    return None, "UTF-8 텍스트로 읽을 수 없습니다. 메모장에서 'UTF-8'로 저장한 뒤 다시 올려 주세요."


uploaded_script = st.file_uploader(
    "📂 대본 JSON 파일 불러오기",
    type=["json"],
    key="script_upload",
    help="컴퓨터에 저장해 둔 대본 .json 파일을 올리면 아래 대본 칸에 그대로 채워집니다.",
)

if uploaded_script is None:
    # 파일을 떼어 내면 서명을 지워, 같은 파일을 다시 올려도 채워지게 한다.
    st.session_state.pop("_last_uploaded_script_digest", None)
else:
    uploaded_bytes = None
    try:
        uploaded_bytes = uploaded_script.getvalue()
    except Exception:  # noqa: BLE001 — 파일 읽기 실패로 앱이 죽지 않게
        st.error("📂 업로드한 파일을 읽지 못했습니다. 다시 올려 주세요.")

    if uploaded_bytes is not None:
        digest = _upload_digest(uploaded_script.name, uploaded_bytes)
        if digest != st.session_state.get("_last_uploaded_script_digest"):
            # 실패한 파일도 서명을 기록해, 같은 파일로 매 실행마다 다시 시도하지 않게 한다.
            st.session_state["_last_uploaded_script_digest"] = digest
            text, decode_error = _decode_script_upload(uploaded_bytes)
            parse_error = None
            upload_notes: list[str] = []
            if text is not None:
                try:
                    _, upload_notes = sj.parse_script_json(text)
                except sj.ScriptJSONError as exc:
                    parse_error = exc

            if decode_error:
                st.error(f"📂 '{uploaded_script.name}' 파일을 열지 못했습니다. {decode_error}")
            elif parse_error is not None:
                st.error(
                    f"📂 '{uploaded_script.name}' 파일이 JSON 형식이 아닙니다 "
                    f"({parse_error.line}번째 줄).\n\n{parse_error.detail()}"
                )
            else:
                st.session_state["script_json"] = text
                st.session_state.pop("_script_clear_note", None)
                fixed = f" (형식 {len(upload_notes)}곳 자동 보정)" if upload_notes else ""
                st.session_state["_script_upload_note"] = (
                    f"📂 '{uploaded_script.name}' 파일에서 대본을 불러왔습니다{fixed}."
                )
                st.rerun()

json_input = st.text_area(
    "대본(JSON)을 붙여넣으세요 (keyword / keywords 항목으로 무료 영상을 자동 검색합니다)",
    height=340,
    key="script_json",
)

if st.session_state.pop("_script_clear_note", False):
    st.caption("🧹 대본을 비웠습니다. 다음 대본을 붙여넣으면 바로 시작할 수 있습니다.")

upload_note = st.session_state.pop("_script_upload_note", None)
if upload_note:
    st.caption(upload_note)

st.button("🧹 대본 전체 지우기", key="clear_script", use_container_width=True, on_click=clear_script)
auto_clear_script = st.checkbox(
    "영상 만들기를 누르면 대본 자동 비우기",
    value=True,
    key="auto_clear_script",
    help="영상 제작이 정상 시작되면 대본 입력칸을 비워 다음 대본을 바로 붙여넣을 수 있게 합니다. "
         "대본 형식이 잘못돼 제작이 시작되지 않았을 때는 그대로 남겨 두어 오타를 고칠 수 있습니다.",
)

overrides = {"tone": tone, "format": format_key, "show_top_banner": show_top_banner}
if preset is not None:
    overrides.update(
        {
            "voice": ve.VOICE_OPTIONS.get(voice_label),
            "rate_pct": rate_pct,
            "pitch_hz": pitch_hz,
        }
    )

# 자막 번역도 같은 Gemini 키를 쓴다(이미지 모드에서 입력한 키 → 저장된 Secrets 키 순서).
# 이미지 자동 맞춤을 쓰지 않는 모드(스톡 영상)에서는 화면에 키 입력창이 없으므로 Secrets 키만 쓴다.
job_gemini_key = gemini_key or (subtitle_gemini_saved if make_subtitles else "")

# ── 3) 대본 분량 미리보기 ───────────────────────────────────────────────
parsed_cfg = None
stats = None
# 2026-12-12: json.loads 대신 관대한 파서(script_json)를 씁니다 — 끝 쉼표·스마트 따옴표·코드블록·
# 이스케이프 안 된 따옴표도 읽고, 정말 못 읽을 때만 어느 줄이 문제인지 알려 줍니다.
script_notes: list[str] = []
script_error = None
if json_input.strip():
    try:
        parsed_cfg, script_notes = sj.parse_script_json(json_input)
    except sj.ScriptJSONError as exc:
        script_error = exc
        parsed_cfg = None

if script_notes:
    st.caption("🔧 대본에서 찾은 형식 문제를 자동으로 고쳐 읽었습니다 — " + " · ".join(script_notes))

if isinstance(parsed_cfg, dict) and parsed_cfg.get("scenes"):
    english_script = ve.is_english_script(parsed_cfg)
    try:
        stats = ve.estimate_script(parsed_cfg, overrides)
        resolved = ve.resolve_options(parsed_cfg, overrides)
    except Exception:
        stats = None
        resolved = None
    if stats:
        m1, m2, m3 = st.columns(3)
        m1.metric("장면", f"{stats['scenes']}개")
        m2.metric("대본 분량", f"{stats['chars']:,}자")
        m3.metric("예상 길이", ve.format_seconds(stats["seconds"]))

        # 실제로 쓰일 목소리를 보여 준다 — 영어 대본은 기본 한국어 톤 대신 원어민 음성으로
        # 자동 전환되므로(ve.resolve_options), 화면에서 바로 확인할 수 있게 한다.
        if resolved:
            voice_bits = [f"🔊 음성: {ve.voice_label(resolved['voice'])}",
                          f"속도 {int(resolved['rate_pct']):+d}%", f"피치 {int(resolved['pitch_hz']):+d}Hz"]
            note = " · 영어 대본이라 원어민 음성 자동 적용" if english_script and not ve.is_korean_voice(resolved["voice"]) else ""
            st.caption(" · ".join(voice_bits) + note)
            if english_script and ve.is_korean_voice(resolved["voice"]):
                st.warning("영어 대본인데 한국어 목소리로 읽게 됩니다. 음성 톤 설정에서 "
                           "영어 원어민 목소리(🇺🇸 Andrew·Brian·Ava)를 골라 주세요.")

        rate_now = int(resolved["rate_pct"]) if resolved else int(overrides.get("rate_pct", 4))
        if format_key == "shorts":
            if ve.will_be_youtube_shorts(stats["seconds"], fmt["width"], fmt["height"]):
                st.warning(
                    "⚠️ 예상 길이가 3분 이하인 **세로(9:16)** 영상은 업로드 메뉴와 상관없이 "
                    "유튜브가 자동으로 **쇼츠**로 분류합니다. 일반 동영상으로 올리시려면 "
                    "**롱폼(16:9)** 을 고르시거나 대본을 늘려 **3분 5초 이상**으로 만드세요."
                )
            else:
                st.caption("3분을 넘는 세로 영상은 유튜브에 일반 동영상으로 올라갑니다.")
        else:
            need_chars = max(0, ve.chars_needed_for(270, rate_now, english_script) - stats["chars"])
            if stats["seconds"] < 240:
                st.info(
                    f"4분 30초(270초) 분량을 원하시면 대본을 약 **{need_chars:,}자** 더 늘리면 됩니다. "
                    f"(현재 약 {ve.format_seconds(stats['seconds'])})"
                )
            else:
                st.caption("가로(16:9) 영상은 길이와 상관없이 유튜브에 일반 동영상으로 올라갑니다.")

if st.button("영상 만들기", type="primary", use_container_width=True, key="start_job"):
    if not isinstance(parsed_cfg, dict):
        if script_error is not None:
            st.error("대본(JSON) 형식이 올바르지 않습니다.\n\n" + script_error.detail())
        else:
            st.error(
                "대본(JSON) 형식이 올바르지 않습니다.\n\n"
                "📌 대본은 { }(객체) 하나여야 합니다. 대본 전체를 다시 복사해 붙여넣어 주세요."
            )
    elif not [sc for sc in (parsed_cfg.get("scenes") or []) if sc]:
        st.error("scenes에 장면이 하나도 없습니다. 대본(JSON)을 확인해 주세요.")
    elif uses_images and not image_uploads:
        st.error("내 이미지로 만들려면 이미지를 1장 이상 올려 주세요.")
    else:
        # 오래된 임시 작업을 먼저 정리하고 새 작업을 만든다.
        try:
            store.cleanup()
        except Exception:
            pass

        title = str(parsed_cfg.get("title") or "").replace("\n", " ").strip() or "제목 없음"
        job = store.create(
            title=title,
            format=format_key,
            mode=fmt["mode"],
            output_name=parsed_cfg.get("output_name") or f"{format_key}_video.mp4",
            output_label=fmt["label"],
            script_chars=(stats or {}).get("chars", 0),
        )
        st.session_state["active_job_id"] = job["id"]
        qp_set("job", job["id"])

        # 업로드 이미지는 이 실행이 끝나면 사라질 수 있으므로, 스레드를 띄우기 전에
        # 작업 폴더에 파일로 내려 두고 경로만 넘긴다(백그라운드 스레드에서도 접근 가능).
        image_paths: list[str] = []
        if uses_images:
            save_error = ""
            try:
                image_paths = store.save_uploaded_images(job["id"], image_uploads)
            except jm.ImageSaveError as e:
                save_error = e.detail()
            except Exception as e:  # noqa: BLE001 — 어떤 예외든 원인을 남긴다
                save_error = f"{type(e).__name__}: {e}"
            if not image_paths:
                save_error = save_error or "저장된 이미지가 없습니다."
                # 서버 로그(Streamlit Cloud → Manage app → Logs)에도 남겨 나중에 원인을 볼 수 있게
                print(f"[ytm] {job['id']} 업로드 이미지 저장 실패: {save_error}", file=sys.stderr)
                store.fail(
                    job["id"],
                    "업로드 이미지를 임시 폴더에 저장하지 못했습니다.\n\n"
                    f"원인: {save_error}\n\n"
                    "이미지를 줄이거나(장수·용량) 잠시 뒤 다시 시도해 주세요. "
                    "계속되면 아래 '최근 작업'에서 지난 작업을 닫아 임시 폴더를 비워 주세요.",
                )
                st.rerun()

        thread = threading.Thread(
            target=run_video_job,
            args=(store, job["id"], parsed_cfg, pixabay_key, dict(overrides),
                  job["output_name"], pexels_key, image_paths, auto_match_images, job_gemini_key,
                  use_hybrid, make_subtitles),
            name=f"ytm-{job['id']}",
            daemon=True,
        )
        try:
            thread.start()
        except Exception as e:  # noqa: BLE001
            store.fail(job["id"], f"백그라운드 작업을 시작하지 못했습니다: {e}")
        else:
            # 정상적으로 제작이 시작됐을 때만 대본을 비운다(형식 오류·실행 실패 때는 그대로 남깁니다).
            if auto_clear_script:
                st.session_state["_clear_script_on_next_run"] = True
        st.rerun()

# 생성 중이면 버튼 바로 아래에서도 진행률을 보여준다 — 폰에서 스크롤 위치 때문에
# 페이지 위쪽 카드를 놓쳐도 "아무 일도 안 일어났다"고 느끼지 않게.
if current_job and current_job["status"] in jm.ACTIVE_STATUSES:
    @fragment(JOB_POLL_SECONDS)
    def _status_near_button():
        job_now = store.get(current_job_id)
        if job_now is None:
            return
        if job_now["status"] in jm.ACTIVE_STATUSES:
            st.progress(job_now["progress"],
                        text=f"{job_now['message']} · 화면 위쪽 카드에서 미리보기·다운로드")
        else:
            st.success("영상이 완성되었습니다. 위쪽 진행 카드에서 미리보기·다운로드하세요.")

    _status_near_button()
