"""API 키 해석 — Streamlit Secrets를 먼저, 없으면 환경변수를 쓴다.

공개 저장소에 키를 적지 않기 위한 모듈. Streamlit Cloud의
`Manage app → Settings → Secrets`에 `PIXABAY_API_KEY = "..."` 처럼 한 번만
저장해 두면 입력창이 비어 있어도 그 키를 그대로 쓴다.

secrets.toml이 아예 없거나 값이 비어 있어도 절대 예외를 밖으로 던지지 않는다.
"""

import os


def saved_secret(name: str, secrets=None, env=None) -> str:
    """저장된 키를 찾는다(st.secrets → 환경변수). 없거나 비어 있으면 빈 문자열."""
    if secrets is None:
        try:
            import streamlit as st

            secrets = st.secrets
        except Exception:
            secrets = None

    if secrets is not None:
        try:
            value = secrets[name]
            if value:
                return str(value).strip()
        except Exception:
            pass

    environ = os.environ if env is None else env
    return (environ.get(name) or "").strip()


def resolve_api_key(typed: str, saved: str) -> str:
    """입력창 값이 있으면 그것을(덮어쓰기), 없으면 저장된 키를 쓴다."""
    return (typed or "").strip() or (saved or "").strip()


GEMINI_SECRET_NAME = "GEMINI_API_KEY"


def gemini_api_key(secrets=None, env=None) -> str:
    """이미지 순서 자동 맞춤용 Gemini 키(st.secrets → 환경변수). 없으면 빈 문자열."""
    return saved_secret(GEMINI_SECRET_NAME, secrets=secrets, env=env)
