"""배경 영상 소스(Pixabay · Pexels) 테스트 — 실제 네트워크 없이 모의 응답으로 확인한다.

`python3 tests/test_sources.py` 로도 실행된다.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import video_engine as ve  # noqa: E402


class FakeResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


PEXELS_PAYLOAD = {
    "videos": [
        {
            "id": 111,
            "duration": 14,
            "video_files": [
                {"file_type": "video/mp4", "width": 640, "link": "https://cdn/640.mp4"},
                {"file_type": "video/mp4", "width": 1280, "link": "https://cdn/1280.mp4"},
                {"file_type": "video/mp4", "width": 1920, "link": "https://cdn/1920.mp4"},
                {"file_type": "video/mp4", "width": 3840, "link": "https://cdn/3840.mp4"},
                # 실제 응답처럼 HLS(m3u8)가 mp4로 섞여 오는 경우 — 내려받기 대상에서 빼야 한다.
                {"file_type": "video/mp4", "width": None,
                 "link": "https://cdn/stream.m3u8?token=1"},
            ],
        },
        {"id": 222, "duration": 7, "video_files": []},
        {
            "id": 333,
            "duration": 21,
            "video_files": [
                {"file_type": "video/quicktime", "width": 1080,
                 "link": "https://cdn/bad.mov"},
                {"file_type": "video/mp4", "width": 960, "link": "https://cdn/960.mp4"},
            ],
        },
    ]
}


# ── search_pexels_videos ────────────────────────────────────────────────

def test_pexels_search_builds_request_and_parses_files():
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": params, "headers": headers})
        return FakeResp(PEXELS_PAYLOAD)

    original = ve.requests.get
    ve.requests.get = fake_get
    try:
        got = ve.search_pexels_videos("city night", " px-key ", orientation="portrait")
    finally:
        ve.requests.get = original

    assert calls and calls[0]["url"] == ve.PEXELS_API
    assert calls[0]["headers"]["Authorization"] == "px-key", "키 앞뒤 공백이 제거돼야 합니다"
    assert calls[0]["params"]["query"] == "city night"
    assert calls[0]["params"]["orientation"] == "portrait"

    # mp4 1280폭에 가장 가까운 파일을 고르고, 파일이 없는 영상은 건너뛴다.
    assert [c["url"] for c in got] == ["https://cdn/1280.mp4", "https://cdn/960.mp4"]
    assert [c["id"] for c in got] == ["px111", "px333"], "Pixabay id와 겹치지 않게 접두사가 필요합니다"
    assert got[0]["duration"] == 14.0 and got[0]["source"] == "pexels"


def test_pexels_search_without_key_makes_no_request():
    def boom(*a, **k):  # noqa: ANN002, ANN003
        raise AssertionError("키가 없으면 요청을 보내면 안 됩니다")

    original = ve.requests.get
    ve.requests.get = boom
    try:
        assert ve.search_pexels_videos("city", "") == []
        assert ve.search_pexels_videos("", "key") == []
    finally:
        ve.requests.get = original


def test_pexels_search_error_and_unauthorized_return_empty():
    for resp in (FakeResp({}, status_code=401), FakeResp({}, status_code=429)):
        original = ve.requests.get
        ve.requests.get = lambda *a, _r=resp, **k: _r  # noqa: ARG005
        try:
            assert ve.search_pexels_videos("city", "key") == []
        finally:
            ve.requests.get = original

    def raise_net(*a, **k):  # noqa: ANN002, ANN003
        raise RuntimeError("network down")

    original = ve.requests.get
    ve.requests.get = raise_net
    try:
        assert ve.search_pexels_videos("city", "key") == []
    finally:
        ve.requests.get = original


# ── collect_scene_clips: 두 소스 교차 · 단독 · 없음 ─────────────────────

def _fake_sources(pix_calls, pex_calls, pixabay_results, pexels_results):
    original = (ve.search_pixabay_videos, ve.search_pexels_videos, ve.download_file)

    def fake_pix(q, key, per_page=20):
        pix_calls.append(q)
        return list(pixabay_results.get(q, []))

    def fake_pex(q, key, per_page=20, orientation=None):
        pex_calls.append((q, orientation))
        return list(pexels_results.get(q, []))

    def fake_download(url, path, timeout=30):
        with open(path, "wb") as f:
            f.write((url + "\n").encode() + b"\0" * 4096)
        return True

    ve.search_pixabay_videos = fake_pix
    ve.search_pexels_videos = fake_pex
    ve.download_file = fake_download
    return original


def _restore(original):
    ve.search_pixabay_videos, ve.search_pexels_videos, ve.download_file = original


def test_collect_clips_alternates_pixabay_and_pexels():
    pixabay = {
        "nature": [
            {"id": 1, "url": "pix-1", "duration": 10.0, "source": "pixabay"},
            {"id": 2, "url": "pix-2", "duration": 10.0, "source": "pixabay"},
        ]
    }
    pexels = {
        "nature": [
            {"id": "px1", "url": "pex-1", "duration": 10.0, "source": "pexels"},
            {"id": "px2", "url": "pex-2", "duration": 10.0, "source": "pexels"},
        ]
    }
    pix_calls, pex_calls = [], []
    original = _fake_sources(pix_calls, pex_calls, pixabay, pexels)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            clips = ve.collect_scene_clips("pix-key", ["nature"], 4, 8.0, set(), tmp, "bg0",
                                           pexels_key="pex-key", orientation="portrait")
            urls = []
            for c in clips:
                with open(c["path"], "rb") as f:
                    head = f.read().split(b"\n")[0].decode()
                urls.append(head)
    finally:
        _restore(original)

    assert len(clips) == 4
    assert pex_calls and pex_calls[0] == ("nature", "portrait"), pex_calls
    # 검색어 한 번으로 두 소스를 번갈아 쓴다: Pixabay → Pexels → Pixabay → Pexels
    assert urls == ["pix-1", "pex-1", "pix-2", "pex-2"], urls


def test_collect_clips_pexels_only_works():
    pexels = {"forest": [{"id": "px9", "url": "pex-9", "duration": 12.0, "source": "pexels"}]}
    pix_calls, pex_calls = [], []
    original = _fake_sources(pix_calls, pex_calls, {}, pexels)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            clips = ve.collect_scene_clips("", ["forest"], 1, 6.0, set(), tmp, "bg1",
                                           pexels_key="pex-key", orientation="landscape")
    finally:
        _restore(original)

    assert len(clips) == 1, "Pexels 키만 있어도 클립을 받아야 합니다"
    assert pex_calls[0] == ("forest", "landscape")
    assert not pix_calls, "Pixabay 키가 없으면 Pixabay를 부르지 않아야 합니다"


def test_collect_clips_falls_back_to_card_without_keys():
    pix_calls, pex_calls = [], []
    original = _fake_sources(pix_calls, pex_calls, {}, {})
    try:
        with tempfile.TemporaryDirectory() as tmp:
            clips = ve.collect_scene_clips("", ["nature"], 2, 5.0, set(), tmp, "bg2")
    finally:
        _restore(original)

    assert clips == [], "키가 없으면 카드 배경으로 떨어져야 합니다"


def test_collect_clips_skips_already_used_and_reuses_pool():
    pixabay = {
        "nature": [{"id": 1, "url": "pix-1", "duration": 10.0, "source": "pixabay"}],
        "second": [{"id": 1, "url": "pix-1", "duration": 10.0, "source": "pixabay"}],
    }
    pix_calls, pex_calls = [], []
    original = _fake_sources(pix_calls, pex_calls, pixabay, {})
    try:
        with tempfile.TemporaryDirectory() as tmp:
            used = set()
            first = ve.collect_scene_clips("pix-key", ["nature"], 1, 8.0, used, tmp, "bg3")
            assert len(first) == 1
            pool = [dict(c) for c in first]
            # 같은 id만 나오는 두 번째 씬 → 새로 받지 않고 pool을 돌려 쓴다.
            second = ve.collect_scene_clips("pix-key", ["second"], 2, 8.0, used, tmp, "bg4",
                                            pool=pool)
    finally:
        _restore(original)

    assert len(second) == 2
    assert all(c["path"] in {p["path"] for p in pool} for c in second), second
