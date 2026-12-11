"""대본(JSON) 관대한 파서(script_json) 단위 테스트 — 쉼표·따옴표·코드블록 복구.

`python3 -m pytest tests/test_script_json.py -q`  (또는 `python3 tests/test_script_json.py`)
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import script_json as sj  # noqa: E402

SCRIPT = {"title": "The Fox Sister", "mode": "shorts", "scenes": [
    {"heading": "장면 1", "narration": "옛날 옛적에 여우 누이가 살았어요.", "keywords": ["fox", "village"]},
    {"heading": "장면 2", "narration": "그는 “조심해야 해”라고 말했어요.", "keywords": ["moon"]},
]}


def test_valid_json_passes_through_without_notes():
    text = json.dumps(SCRIPT, ensure_ascii=False)
    parsed, notes = sj.parse_script_json(text)
    assert parsed == SCRIPT
    assert notes == [], notes          # 멀쩡한 대본은 손대지 않는다


def test_trailing_commas_are_removed():
    text = '{"title": "제목", "scenes": [{"narration": "문장"},],}'
    parsed, notes = sj.parse_script_json(text)
    assert parsed["title"] == "제목"
    assert parsed["scenes"] == [{"narration": "문장"}]
    assert any("쉼표" in n for n in notes), notes


def test_smart_quotes_from_mobile_keyboard_are_read():
    text = ('{“title”: “제목”, “scenes”: [{“heading”: “장면 1”, '
            '“narration”: “첫 문장이에요.”}]}')
    parsed, notes = sj.parse_script_json(text)
    assert parsed["title"] == "제목"
    assert parsed["scenes"][0]["narration"] == "첫 문장이에요."
    assert any("스마트 따옴표" in n for n in notes), notes


def test_smart_quotes_inside_a_string_are_kept_as_content():
    text = '{"title": "제목", "scenes": [{"narration": "그는 ‘안녕’이라고 말했어요."}]}'
    parsed, notes = sj.parse_script_json(text)
    assert parsed["scenes"][0]["narration"] == "그는 ‘안녕’이라고 말했어요."
    assert notes == [], notes


def test_unescaped_quotes_inside_a_string_are_kept():
    text = '{"title": "제목", "scenes": [{"narration": "그는 "안녕"이라고 말했어요."}]}'
    parsed, _ = sj.parse_script_json(text)
    assert parsed["scenes"][0]["narration"] == '그는 "안녕"이라고 말했어요.'


def test_json_code_block_and_leading_sentence_are_stripped():
    text = "다음은 대본입니다:\n```json\n" + json.dumps(SCRIPT, ensure_ascii=False) + "\n```"
    parsed, notes = sj.parse_script_json(text)
    assert parsed == SCRIPT
    assert notes, notes


def test_single_quotes_comments_and_python_literals():
    text = ("{\n  // 대본 시작\n  'title': '제목',\n  'scenes': [{'narration': '문장'}],\n"
            "  'done': True,\n  'extra': None,\n}")
    parsed, notes = sj.parse_script_json(text)
    assert parsed["title"] == "제목"
    assert parsed["done"] is True
    assert parsed["extra"] is None
    assert notes, notes


def test_fullwidth_punctuation_is_normalized():
    text = "｛＂title＂：＂제목＂，＂scenes＂：［｛＂narration＂：＂문장＂｝］｝"
    parsed, notes = sj.parse_script_json(text)
    assert parsed["scenes"][0]["narration"] == "문장"
    assert any("전각" in n for n in notes), notes


def test_mobile_paste_with_everything_broken_still_reads():
    text = ("```json\n{\n  “title”: “The Fox Sister”,\n  “scenes”: [\n"
            "    {“heading”: “장면 1”, “narration”: “옛날 옛적에…”},\n"
            "    {“heading”: “장면 2”, “narration”: “그는 ”여우“였다고 한다.”},\n  ],\n}\n```")
    parsed, notes = sj.parse_script_json(text)
    assert parsed["title"] == "The Fox Sister"
    assert len(parsed["scenes"]) == 2
    assert parsed["scenes"][1]["narration"] == "그는 ”여우“였다고 한다."
    assert notes, notes


def test_broken_structure_reports_line_and_hint():
    text = '{\n  "title": "제목",\n  "scenes": [{"narration": "문장"}\n'   # ] } 가 빠짐
    try:
        sj.parse_script_json(text)
    except sj.ScriptJSONError as exc:
        assert exc.line == 3, (exc.line, exc.detail())
        assert "닫는" in exc.message, exc.message
        assert exc.hint, "힌트가 있어야 한다"
        assert "^" in exc.detail(), exc.detail()
    else:
        raise AssertionError("깨진 대본은 ScriptJSONError가 나야 합니다")


def test_broken_line_number_points_at_the_real_line():
    text = "{\n  \"title\": \"제목\",\n  \"scenes\": [\n    {\"heading\": \"장면 1\"}\n    {\"heading\": \"장면 2\"}\n  ]\n}"
    try:
        sj.parse_script_json(text)
    except sj.ScriptJSONError as exc:
        assert exc.line in (5, 6), exc.detail()   # 쉼표가 빠진 5번째 줄 근처
    else:
        raise AssertionError("쉼표가 빠지면 오류가 나야 합니다")


def test_non_json_text_gets_kind_message():
    try:
        sj.parse_script_json("JSON이 아닌 그냥 텍스트")
    except sj.ScriptJSONError as exc:
        assert "시작" in exc.message, exc.message
    else:
        raise AssertionError("JSON이 아니면 오류가 나야 합니다")


def test_empty_text_gets_its_own_message():
    for empty in ("", "   \n ") :
        try:
            sj.parse_script_json(empty)
        except sj.ScriptJSONError as exc:
            assert "비어" in exc.message, exc.message
        else:
            raise AssertionError("빈 대본은 오류가 나야 합니다")


def test_korean_text_is_never_mangled():
    text = json.dumps(SCRIPT, ensure_ascii=False)
    text = text[:-1] + ",}"                    # 마지막 중괄호 앞 끝 쉼표 하나
    parsed, notes = sj.parse_script_json(text)
    assert parsed["scenes"][0]["narration"] == SCRIPT["scenes"][0]["narration"]
    assert parsed["title"] == SCRIPT["title"]
    assert notes, notes


def test_numbers_booleans_and_nested_lists():
    text = ('{"scenes": [{"sec": 3, "rate": 1.5, "on": false, "keywords": ["a", "b",]}],}'
            .replace("false", "false"))
    parsed, _ = sj.parse_script_json(text)
    scene = parsed["scenes"][0]
    assert scene["sec"] == 3 and scene["rate"] == 1.5 and scene["on"] is False
    assert scene["keywords"] == ["a", "b"]


def test_looks_like_script_helper():
    assert sj.looks_like_script(SCRIPT) is True
    assert sj.looks_like_script({"scenes": []}) is False
    assert sj.looks_like_script([1, 2]) is False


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
