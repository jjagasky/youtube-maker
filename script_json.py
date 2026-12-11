"""
대본(JSON)을 '관대하게' 읽는 파서 — 붙여넣기·모바일 입력기에서 깨진 따옴표·쉼표 복구
==============================================================================
2026-12-12 추가: 폰에서 대본 JSON을 붙여넣으면 아래 같은 이유로 `json.loads`가 실패했다.

 - 끝 쉼표(trailing comma):   {"a": 1, "b": 2,}
 - 스마트 따옴표:              {“title”: “제목”, “scenes”: […]}
 - 작은따옴표:                 {'title': '제목'}
 - 문자열 안의 이스케이프 안 된 따옴표:  {"text": "그는 "안녕"이라고 말했다"}
 - 코드블록 · 앞쪽 설명 문장:   ```json … ```, "다음은 대본입니다: {…}"
 - 주석(// · /* */), True/False/None, 전각 기호(，：｛｝), 따옴표 없는 키
 - 문자열 안의 진짜 줄바꿈

[동작]
 1) 코드블록·전각 기호·BOM/보이지 않는 문자를 먼저 정리한다.
 2) 정리한 텍스트가 그대로 유효한 JSON이면 `json.loads` 결과를 그대로 돌려준다(가장 안전).
 3) 아니면 아래 `_LenientParser`가 한 글자씩 읽으며 복구한다(위 목록을 모두 허용).
    * 닫는 따옴표인지 판단: 따옴표 뒤에 (공백을 건너뛰고) `, : } ]` 또는 끝이 오면 닫는 것으로
      보고, 그 밖의 글자가 오면 문자열 안의 따옴표로 본다 → 이스케이프 안 된 따옴표도 살린다.
    * 작은따옴표 문자열 안의 어퍼스트로피(‘그는 ‘안녕’이라고’)도 같은 규칙으로 구분한다.
 4) 복구한 항목은 `notes`(한국어 목록)로 돌려줘 화면에 "무엇을 고쳤는지" 보여 줄 수 있다.
 5) 정말 구조가 깨져 읽을 수 없으면 `ScriptJSONError`에 줄·칼럼·해당 줄 스니펫·힌트를 담아 던진다.

[반환]
 parse_script_json(text) -> (value, notes)
   value : dict / list (대본이면 보통 dict)
   notes : ["끝 쉼표(,) 2곳", "스마트 따옴표(“ ” ‘ ’) 12곳", …]  (복구한 항목, 없으면 [])
"""

from __future__ import annotations

import json
import re
from collections import Counter

# ── 공개 예외 ──────────────────────────────────────────────────────────

class ScriptJSONError(ValueError):
    """대본 JSON을 읽지 못했을 때 — 어디가 문제인지 줄·칼럼·스니펫·힌트를 담는다."""

    def __init__(self, message: str, text: str = "", index: int = 0, hint: str = ""):
        self.message = str(message)
        self.text = text or ""
        self.index = max(0, min(int(index or 0), len(self.text)))
        self.hint = str(hint or "")
        self.line, self.column = _position(self.text, self.index)
        self.snippet = _snippet(self.text, self.line, self.column)
        super().__init__(self.summary())

    def summary(self) -> str:
        """한 줄 요약 — '대본(JSON) 형식이 올바르지 않습니다 (3번째 줄: …)' 같은 문장에 쓴다."""
        return f"{self.line}번째 줄 {self.column}번째 글자: {self.message}"

    def detail(self) -> str:
        """여러 줄 안내 — 오류 카드에 그대로 보여 준다."""
        lines = [f"📌 {self.line}번째 줄, {self.column}번째 글자 근처에서 문제를 찾았습니다.",
                 f"→ {self.message}"]
        if self.snippet:
            lines += ["", self.snippet]
        if self.hint:
            lines += ["", f"💡 {self.hint}"]
        return "\n".join(lines)

    def __str__(self) -> str:  # noqa: D105 — ValueError 기본 표현을 요약문으로
        return self.summary()


# ── 위치 · 스니펫 ───────────────────────────────────────────────────────

def _position(text: str, index: int) -> tuple[int, int]:
    """글자 위치 → (1부터 시작하는 줄 번호, 그 줄에서의 칼럼)."""
    index = max(0, min(index, len(text)))
    line = text.count("\n", 0, index) + 1
    line_start = text.rfind("\n", 0, index) + 1
    return line, index - line_start + 1


def _snippet(text: str, line: int, column: int, width: int = 70) -> str:
    """문제가 난 줄과 그 아래 ^ 표시(긴 줄은 문제 위치 중심으로 잘라 보여 준다)."""
    rows = text.splitlines()
    if not rows or line < 1 or line > len(rows):
        return ""
    raw = rows[line - 1].replace("\t", " ")
    if len(raw) <= width:
        shown, caret = raw, column
    else:
        start = max(0, column - 1 - width // 2)
        shown = raw[start:start + width]
        caret = column - start
        if start > 0:
            shown = "…" + shown
            caret += 1
        if start + width < len(raw):
            shown += "…"
    return f"    {shown}\n    {' ' * max(0, caret - 1)}^"


# ── 1단계: 텍스트 정리 ─────────────────────────────────────────────────

_FENCE_HEAD = re.compile(r"^\s*```[ \t]*(?:json|JSON|Json|javascript|js|text|txt)?[ \t]*\r?\n?")
_FENCE_TAIL = re.compile(r"\r?\n?[ \t]*```[ \t]*$")

# 전각·특수 공백 → ASCII (모바일 입력기·한글 자판에서 자주 섞인다)
_WIDTH_MAP = {
    "，": ",", "：": ":", "｛": "{", "｝": "}", "［": "[", "］": "]", "［": "[",
    "＂": '"', "＇": "'", "（": "(", "）": ")", "\u00a0": " ", "\u3000": " ",
}
_INVISIBLE = "\ufeff\u200b\u200c\u200d\u2060"


def _prepare(text: str) -> tuple[str, Counter]:
    """코드블록·전각 기호·보이지 않는 문자 정리. (정리한 텍스트, 복구 기록)"""
    notes: Counter = Counter()
    t = str(text or "")
    stripped = t.translate({ord(c): None for c in _INVISIBLE})
    if stripped != t:
        t = stripped
        notes["invisible"] += 1

    if "```" in t:
        before = t
        t = _FENCE_HEAD.sub("", t)
        t = _FENCE_TAIL.sub("", t)
        if "```" in t:                     # 닫히지 않은 코드블록 표시가 남아 있으면 지운다
            t = re.sub(r"```[A-Za-z]*", " ", t)
        if t != before:
            notes["fence"] += 1

    before = t
    for full, ascii_ in _WIDTH_MAP.items():
        if full in t:
            t = t.replace(full, ascii_)
    if t != before:
        notes["fullwidth"] += 1
    return t, notes


_LABELS = (
    ("fence", "코드블록(```)"),
    ("fullwidth", "전각 기호(，：｛｝)"),
    ("invisible", "보이지 않는 문자"),
    ("prefix", "앞쪽 설명 문장"),
    ("trailing_comma", "끝 쉼표(,)"),
    ("smart_quote", "스마트 따옴표(“ ” ‘ ’)"),
    ("single_quote", "작은따옴표(')"),
    ("inner_quote", "문자열 안의 따옴표"),
    ("unquoted_key", "따옴표 없는 키"),
    ("comment", "주석(// · /* */)"),
    ("python_literal", "True/False/None"),
    ("raw_newline", "문자열 안의 줄바꿈"),
)


def _labels(notes: Counter) -> list[str]:
    out: list[str] = []
    for key, label in _LABELS:
        count = int(notes.get(key) or 0)
        if count:
            out.append(f"{label} {count}곳" if count > 1 else label)
    return out


# ── 2단계: 관대한 파서 ─────────────────────────────────────────────────

_DQUOTES = '"“”„‟'
_SQUOTES = "'‘’‚‛"
_ALL_QUOTES = _DQUOTES + _SQUOTES
_STRUCT_AFTER_CLOSE = ",:}]"
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "/": "/",
            "\\": "\\", '"': '"', "'": "'", "0": "\0"}
_NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_DIGIT_START = set("+-.")


class _LenientParser:
    """한 글자씩 읽는 관대한 JSON 파서(복구한 항목은 self.notes에 기록)."""

    def __init__(self, text: str):
        self.text = str(text or "")
        self.i = 0
        self.notes: Counter = Counter()

    # ── 도움 ──────────────────────────────────────────────────────────
    def peek(self) -> str:
        return self.text[self.i] if self.i < len(self.text) else ""

    def error(self, message: str, hint: str = "", index: int | None = None) -> ScriptJSONError:
        pos = self.i if index is None else index
        if pos >= len(self.text):
            # 대본이 끝난 자리에서 난 오류는 '마지막으로 읽은 글자'를 가리키게 한다
            pos = len(self.text.rstrip()) - 1
        return ScriptJSONError(message, text=self.text, index=max(0, pos), hint=hint)

    def skip_ws(self) -> None:
        t = self.text
        while self.i < len(t):
            ch = t[self.i]
            if ch in " \t\r\n":
                self.i += 1
            elif t.startswith("//", self.i):
                self.notes["comment"] += 1
                nl = t.find("\n", self.i)
                self.i = len(t) if nl < 0 else nl + 1
            elif t.startswith("/*", self.i):
                self.notes["comment"] += 1
                end = t.find("*/", self.i + 2)
                if end < 0:
                    raise self.error("주석(/* … */)을 닫는 */ 가 없습니다.",
                                     hint="주석을 지우고 대본 JSON만 붙여넣어 주세요.")
                self.i = end + 2
            else:
                return

    # ── 문서 ──────────────────────────────────────────────────────────
    def parse_document(self):
        self.skip_ws()
        if self.i >= len(self.text):
            raise self.error("대본이 비어 있습니다. 대본(JSON)을 붙여넣어 주세요.", index=0)
        if self.peek() not in "{[":
            start = self._find_root_start()
            if start is None:
                raise self.error(
                    "JSON은 { }(객체) 또는 [ ](배열)로 시작해야 합니다. "
                    "지금 붙여넣은 내용에서 JSON 시작 부분을 찾지 못했습니다.",
                    hint='예: {"title": "제목", "scenes": [{"narration": "…", "heading": "…"}]}')
            self.notes["prefix"] += 1
            self.i = start
        value = self.parse_value()
        self.skip_ws()
        if self.i < len(self.text):
            rest = self.text[self.i:self.i + 40].strip()
            raise self.error(f"대본 JSON이 끝난 뒤에 읽을 수 없는 내용이 남아 있습니다: '{rest}'",
                             hint="대본 뒤에 붙은 설명·메모를 지우거나, 대본만 다시 복사해 주세요.")
        return value

    def _find_root_start(self) -> int | None:
        for idx, ch in enumerate(self.text):
            if ch in "{[":
                return idx
        return None

    # ── 값 ────────────────────────────────────────────────────────────
    def parse_value(self):
        self.skip_ws()
        if self.i >= len(self.text):
            raise self.error("값이 들어가야 할 자리에서 대본이 끝났습니다.",
                             hint="따옴표나 괄호가 닫혔는지 확인해 주세요.")
        ch = self.peek()
        if ch == "{":
            return self.parse_object()
        if ch == "[":
            return self.parse_array()
        if ch in _ALL_QUOTES:
            return self.parse_string()
        if ch.isdigit() or ch in _DIGIT_START:
            return self.parse_number()
        return self.parse_word()

    def parse_object(self) -> dict:
        self.i += 1  # {
        obj: dict = {}
        while True:
            self.skip_ws()
            ch = self.peek()
            if ch == "}":
                self.i += 1
                return obj
            if not ch:
                raise self.error("객체를 닫는 중괄호(})가 없습니다.",
                                 hint="대본이 중간에 잘렸는지 확인해 주세요.")
            if ch in _ALL_QUOTES:
                key = self.parse_string()
            elif ch == ",":                      # {, …} — 쉼표가 먼저 오는 실수
                self.notes["trailing_comma"] += 1
                self.i += 1
                continue
            else:
                key = self.parse_bare_key()
                self.notes["unquoted_key"] += 1
            self.skip_ws()
            if self.peek() != ":":
                raise self.error(f"키 '{key}' 뒤에 콜론(:)이 필요합니다.",
                                 hint='{"키": 값} 처럼 키와 값을 콜론으로 이어 주세요.')
            self.i += 1
            obj[key] = self.parse_value()
            self.skip_ws()
            ch = self.peek()
            if ch == ",":
                self.i += 1
                self.skip_ws()
                if self.peek() == "}":           # 끝 쉼표
                    self.notes["trailing_comma"] += 1
                    self.i += 1
                    return obj
                continue
            if ch == "}":
                self.i += 1
                return obj
            if not ch:
                raise self.error("객체를 닫는 중괄호(})가 없습니다.",
                                 hint="대본이 중간에 잘렸는지 확인해 주세요.")
            raise self.error(f"값 뒤에 쉼표(,)나 닫는 중괄호(}})가 필요합니다(지금: '{ch}').",
                             hint='예: {"heading": "장면 1", "narration": "문장"}')

    def parse_array(self) -> list:
        self.i += 1  # [
        arr: list = []
        while True:
            self.skip_ws()
            ch = self.peek()
            if ch == "]":
                self.i += 1
                return arr
            if not ch:
                raise self.error("배열을 닫는 대괄호(])가 없습니다.",
                                 hint="대본이 중간에 잘렸는지 확인해 주세요.")
            if ch == ",":
                self.notes["trailing_comma"] += 1
                self.i += 1
                continue
            arr.append(self.parse_value())
            self.skip_ws()
            ch = self.peek()
            if ch == ",":
                self.i += 1
                self.skip_ws()
                if self.peek() == "]":
                    self.notes["trailing_comma"] += 1
                    self.i += 1
                    return arr
                continue
            if ch == "]":
                self.i += 1
                return arr
            if not ch:
                raise self.error("배열을 닫는 대괄호(])가 없습니다.",
                                 hint="대본이 중간에 잘렸는지 확인해 주세요.")
            raise self.error(f"값 뒤에 쉼표(,)나 닫는 대괄호(])가 필요합니다(지금: '{ch}').",
                             hint='예: ["a", "b"]')

    def parse_bare_key(self) -> str:
        t = self.text
        start = self.i
        while self.i < len(t) and t[self.i] not in ":,[]{}\r\n" and t[self.i] not in _ALL_QUOTES:
            self.i += 1
        key = t[start:self.i].strip()
        if not key:
            raise self.error("키(이름)가 비어 있습니다.",
                             hint='{"제목": 값} 처럼 따옴표로 키를 감싸 주세요.', index=start)
        return key

    def parse_word(self):
        t = self.text
        start = self.i
        while self.i < len(t) and (t[self.i].isalnum() or t[self.i] in "_"):
            self.i += 1
        word = t[start:self.i]
        low = word.lower()
        if low in ("true", "false", "null", "none"):
            if word != low:
                self.notes["python_literal"] += 1
            return {"true": True, "false": False, "null": None, "none": None}[low]
        if not word:
            raise self.error(f"값을 읽을 수 없는 글자입니다: '{t[self.i:self.i + 1]}'",
                             hint="문자열은 큰따옴표로 감싸 주세요.")
        raise self.error(f"값을 알아볼 수 없습니다: '{word[:20]}'",
                         hint='문자열은 "큰따옴표"로 감싸 주세요(True/False/None은 그대로 써도 됩니다).',
                         index=start)

    def parse_number(self):
        m = _NUMBER_RE.match(self.text, self.i)
        if not m:
            raise self.error("숫자를 읽을 수 없습니다.")
        raw = m.group(0)
        self.i = m.end()
        try:
            return int(raw) if re.fullmatch(r"[-+]?\d+", raw) else float(raw)
        except ValueError:  # pragma: no cover — 정규식이 걸러 주므로 사실상 도달하지 않는다
            raise self.error(f"숫자를 읽을 수 없습니다: '{raw}'")

    # ── 문자열 ────────────────────────────────────────────────────────
    def parse_string(self) -> str:
        t = self.text
        opener = t[self.i]
        closers = _DQUOTES if opener in _DQUOTES else _SQUOTES
        if opener != '"':                       # 복구한 따옴표는 화면에 알린다
            self.notes["single_quote" if opener == "'" else "smart_quote"] += 1
        self.i += 1
        buf: list[str] = []
        while True:
            if self.i >= len(t):
                raise self.error("문자열을 닫는 따옴표가 없습니다.",
                                 hint='문장 끝에 따옴표(")를 하나 더 붙여 주세요.',
                                 index=max(0, len(t) - 1))
            ch = t[self.i]
            if ch == "\\":
                self.i = self._read_escape(buf, self.i)
                continue
            if ch in closers:
                if self._closes_here():
                    self.i += 1
                    return "".join(buf)
                # 뒤가 구조 문자가 아니면 문장 안에 그대로 쓴 따옴표로 본다.
                self.notes["inner_quote"] += 1
                buf.append(ch)
                self.i += 1
                continue
            if ch in "\r\n":
                self.notes["raw_newline"] += 1
                buf.append("\n")
                self.i += 1
                continue
            buf.append(ch)
            self.i += 1

    def _closes_here(self) -> bool:
        """지금 따옴표가 '닫는 따옴표'인지 — 뒤에 , : } ] 또는 끝이 오면 닫는 것으로 본다."""
        j = self.i + 1
        t = self.text
        while j < len(t) and t[j] in " \t":
            j += 1
        if j >= len(t):
            return True
        return t[j] in _STRUCT_AFTER_CLOSE or t[j] in "\r\n"

    def _read_escape(self, buf: list[str], pos: int) -> int:
        t = self.text
        if pos + 1 >= len(t):
            raise self.error("역슬래시(\\) 뒤에 문자가 없습니다.",
                             hint="문장 속 따옴표는 \\\" 처럼 역슬래시로 표시하거나, 그냥 두어도 됩니다.")
        nxt = t[pos + 1]
        if nxt == "u":
            hexs = t[pos + 2:pos + 6]
            if len(hexs) < 4 or not re.fullmatch(r"[0-9a-fA-F]{4}", hexs):
                raise self.error("\\u 뒤에는 16진수 4자리가 와야 합니다.", index=pos)
            buf.append(chr(int(hexs, 16)))
            return pos + 6
        buf.append(_ESCAPES.get(nxt, nxt))
        return pos + 2


# ── 공개 API ───────────────────────────────────────────────────────────

def parse_script_json(text) -> tuple[object, list[str]]:
    """대본 문자열 → (값, 복구 안내 목록). 읽을 수 없으면 ScriptJSONError."""
    raw = "" if text is None else str(text)
    if not raw.strip():
        raise ScriptJSONError("대본이 비어 있습니다. 대본(JSON)을 붙여넣어 주세요.", text=raw, index=0)

    prepared, notes = _prepare(raw)

    # 1) 정리한 텍스트가 그대로 유효한 JSON이면 가장 안전한 경로로 끝낸다.
    try:
        return json.loads(prepared), _labels(notes)
    except json.JSONDecodeError:
        pass

    # 2) 관대한 파서로 복구 시도
    parser = _LenientParser(prepared)
    value = parser.parse_document()
    notes += parser.notes
    return value, _labels(notes)


def looks_like_script(value) -> bool:
    """대본으로 쓸 수 있는 모양인지(객체 + scenes 목록). 앱 쪽 안내 문구용."""
    return isinstance(value, dict) and isinstance(value.get("scenes"), list) and bool(value.get("scenes"))


if __name__ == "__main__":  # 손으로 빠르게 확인할 때: python3 script_json.py '텍스트'
    import sys

    sample = sys.argv[1] if len(sys.argv) > 1 else '{"title": "테스트", "scenes": [{"narration": "안녕"},]}'
    try:
        parsed, notes = parse_script_json(sample)
        print("읽음:", parsed)
        print("복구:", notes or "없음")
    except ScriptJSONError as exc:
        print(exc.detail())
