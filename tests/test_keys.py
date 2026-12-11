"""API 키 해석(api_keys.py) 테스트 — secrets 파일이 없어도 예외가 나지 않아야 한다.

`python3 tests/test_keys.py` 로도 실행된다.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import api_keys  # noqa: E402


class BrokenSecrets:
    """secrets.toml이 없을 때처럼 접근하면 예외가 나는 객체."""

    def __getitem__(self, name):
        raise FileNotFoundError("No secrets found")


class DictSecrets(dict):
    pass


def test_secrets_value_wins_and_is_stripped():
    env = {"PIXABAY_API_KEY": "env-key"}
    assert api_keys.saved_secret("PIXABAY_API_KEY", secrets=DictSecrets(PIXABAY_API_KEY="  s-key  "),
                                 env=env) == "s-key"


def test_missing_or_empty_secret_falls_back_to_env():
    assert api_keys.saved_secret("PIXABAY_API_KEY", secrets=DictSecrets(), env={"PIXABAY_API_KEY": "env"}) == "env"
    assert api_keys.saved_secret("PIXABAY_API_KEY", secrets=DictSecrets(PIXABAY_API_KEY=""),
                                 env={"PIXABAY_API_KEY": "env"}) == "env"


def test_broken_secrets_does_not_raise_and_uses_env():
    got = api_keys.saved_secret("PEXELS_API_KEY", secrets=BrokenSecrets(), env={"PEXELS_API_KEY": "e"})
    assert got == "e"


def test_nothing_saved_returns_empty_string():
    assert api_keys.saved_secret("NOPE", secrets=BrokenSecrets(), env={}) == ""
    assert api_keys.saved_secret("NOPE", secrets=None, env={}) == ""


def test_typed_key_overrides_saved_and_whitespace_is_trimmed():
    assert api_keys.resolve_api_key(" typed ", "saved") == "typed"
    assert api_keys.resolve_api_key("", " saved ") == "saved"
    assert api_keys.resolve_api_key("   ", "saved") == "saved"
    assert api_keys.resolve_api_key(None, None) == ""


def test_env_is_read_from_os_when_not_given():
    os.environ["YTM_TEST_KEY"] = "from-os"
    try:
        assert api_keys.saved_secret("YTM_TEST_KEY", secrets=DictSecrets()) == "from-os"
    finally:
        os.environ.pop("YTM_TEST_KEY", None)


# ── GEMINI_API_KEY (이미지 순서 자동 맞춤) ────────────────────────────

def test_gemini_key_read_from_secrets_then_env():
    assert api_keys.gemini_api_key(secrets=DictSecrets(GEMINI_API_KEY=" g-key "), env={}) == "g-key"
    assert api_keys.gemini_api_key(secrets=DictSecrets(), env={"GEMINI_API_KEY": "env-g"}) == "env-g"
    assert api_keys.gemini_api_key(secrets=BrokenSecrets(), env={}) == ""


def test_gemini_key_typed_overrides_saved():
    assert api_keys.resolve_api_key("typed", api_keys.gemini_api_key(secrets=DictSecrets(),
                                                                     env={"GEMINI_API_KEY": "saved"})) == "typed"
