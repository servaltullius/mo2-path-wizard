"""경로 문자열 정규화와 '옛 경로 -> 새 경로' 치환 엔진.

INI/JSON/XML 어디에 들어 있든 같은 규칙으로 치환할 수 있도록, 규칙 하나는 세 가지 표기를 만든다.
- posix:   D:/Pack/mods
- windows: D:\\Pack\\mods
- escaped: D:\\\\Pack\\\\mods   (Qt INI 값 안의 인자, JSON 문자열)
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

Rule = tuple[str, str]


def normalize_slashes(value: str) -> str:
    return value.replace("\\", "/")


def to_posix(path: Path | str) -> str:
    return str(path).replace("\\", "/")


def to_windows(path: Path | str) -> str:
    return str(path).replace("/", "\\")


def escape_backslashes(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def split_segments(value: str) -> list[str]:
    """경로를 구간으로 나눈다. 앞쪽 `/`(POSIX)나 `//`(UNC)는 첫 구간에 붙여 보존한다."""
    norm = normalize_slashes(value.strip().strip('"'))
    lead = ""
    if norm.startswith("//"):
        lead = "//"
    elif norm.startswith("/"):
        lead = "/"
    parts = [p for p in norm.split("/") if p]
    if parts and lead:
        parts[0] = lead + parts[0]
    return parts


def join_segments(parts: list[str]) -> str:
    return "/".join(parts)


def same_path_text(a: str, b: str) -> bool:
    return [p.lower() for p in split_segments(a)] == [p.lower() for p in split_segments(b)]


def is_under(path: str, root: str) -> bool:
    p = [s.lower() for s in split_segments(path)]
    r = [s.lower() for s in split_segments(root)]
    return bool(r) and p[: len(r)] == r


def path_forms(path: Path | str) -> tuple[str, str, str]:
    """한 경로의 세 가지 표기(escaped, posix, windows)."""
    posix = normalize_slashes(str(path)).rstrip("/")
    windows = posix.replace("/", "\\")
    return escape_backslashes(windows), posix, windows


def build_replacements(old_path: str, new_path: str) -> list[Rule]:
    old_posix = normalize_slashes(old_path).rstrip("/")
    new_posix = normalize_slashes(new_path).rstrip("/")
    if not old_posix or old_posix.lower() == new_posix.lower():
        return []
    # 드라이브 루트(D:/)는 규칙이 "D:"만 남아 xEdit의 -D: 같은 인자까지 바꿔 버리므로 다루지 않는다.
    if len(split_segments(old_posix)) < 2:
        return []
    return list(zip(path_forms(old_posix), path_forms(new_posix)))


_BOUNDARY_CHARS = frozenset('/\\"\'()[]{}<>,;|\r\n')
# 공백 뒤가 이런 형태면 경로가 끝난 것으로 본다(다음 인자 시작). 그 외 공백은 폴더 이름의 일부일 수 있다
# (예: "D:\\TAKEALOOK - Outputs"가 "D:\\TAKEALOOK" 규칙에 걸리면 안 됨).
# "-v2\\mods"처럼 경로 구분자가 이어지면 다음 인자가 아니라 폴더 이름이다.
_ARG_AFTER_SPACE_RE = re.compile(r'[ \t]+(?:$|[\r\n]|-{1,2}[A-Za-z][^ \t"\\/]*(?=$|[ \t\r\n"]|\\")|\\?")')


def _has_end_boundary(value: str, index: int) -> bool:
    if index >= len(value):
        return True
    ch = value[index]
    if ch in _BOUNDARY_CHARS:
        return True
    if ch in " \t":
        return _ARG_AFTER_SPACE_RE.match(value, index) is not None
    return False


def _has_start_boundary(value: str, index: int) -> bool:
    if index == 0:
        return True
    prev = value[index - 1]
    return not (prev.isalnum() or prev in "/\\._~")


def _matches_path(value: str, index: int, path: str) -> bool:
    """value의 index에서 path가 시작하고 경로 경계에서 끝나는지(대소문자 무시)."""
    end = index + len(path)
    return value[index:end].lower() == path.lower() and _has_end_boundary(value, end)


def path_spans(value: str, paths: Iterable[str]) -> list[tuple[int, int]]:
    """value 안에서 paths가 경로 경계에 맞게 나타나는 구간들."""
    spans: list[tuple[int, int]] = []
    for path in paths:
        for i in range(len(value) - len(path) + 1):
            if _has_start_boundary(value, i) and _matches_path(value, i, path):
                spans.append((i, i + len(path)))
    return spans


def mentions_path(text: str, path: Path | str) -> bool:
    """text에 path 자신이나 그 아래 경로가 적혀 있는지(폴더 이름의 `,` `;`도 이름의 일부로 본다)."""
    return any(
        _has_start_boundary(text, m.start())
        for form in path_forms(path)
        for m in re.finditer(re.escape(form) + r"(?=[\\/\"'<>\r\n]|$)", text, re.IGNORECASE)
    )


def keep_rules(path: str) -> list[Rule]:
    """더 짧은 규칙이 있어도 path와 그 아래는 그대로 두는 규칙."""
    return [(form, form) for form in path_forms(path)]


def new_paths(rules: Iterable[Rule]) -> set[str]:
    """규칙이 옮겨 갈 새 경로(그대로 두는 규칙은 제외)."""
    return {new for old, new in rules if old != new}


def _extends_name(old: str, new: str) -> bool:
    """new가 old와 같은 자리에 있고 폴더 이름만 더 긴지(예: D:/Pack -> D:/Pack, v2)."""
    return new.lower().startswith(old.lower()) and new[len(old)] not in "/\\"


def apply_replacements(value: str, replacements: list[Rule]) -> str:
    """경로 경계에서만, 한 번에(single pass) 치환한다.

    - 각 위치에서 가장 긴 규칙 하나만 적용하고 치환된 결과는 다시 검사하지 않는다
      (새 경로가 옛 경로를 포함할 때 .../Pack/Pack/Pack 처럼 중복 치환되는 문제 방지).
    - Windows 경로이므로 대소문자를 구분하지 않는다.
    - 같은 옛 경로 규칙이 여러 개면 먼저 추가된 규칙이 우선한다.
    - 폴더 이름 뒤에 말만 붙인 이동이면, 이미 새 경로인 곳은 그대로 둔다.
    - 옛 경로와 새 경로가 같은 규칙(keep_rules)에 걸린 곳은 원문 그대로 둔다.
    """
    rules: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for old, new in replacements:
        key = old.lower()
        if not old or key in seen:
            continue
        seen.add(key)
        rules.append((old, key, new))
    if not rules:
        return value
    rules.sort(key=lambda r: len(r[0]), reverse=True)
    first_chars = {r[1][0] for r in rules}

    out: list[str] = []
    i = 0
    n = len(value)
    while i < n:
        if value[i].lower() in first_chars and _has_start_boundary(value, i):
            for old, old_l, new in rules:
                if not _matches_path(value, i, old_l):
                    continue
                if old == new or (_extends_name(old, new) and _matches_path(value, i, new)):
                    out.append(value[i : i + len(new)])
                    i += len(new)
                else:
                    out.append(new)
                    i += len(old)
                break
            else:
                out.append(value[i])
                i += 1
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


# 텍스트(INI 값, JSON, XML 등) 안의 Windows 절대 경로 후보: 드라이브 문자 또는 UNC로 시작.
# `https://`의 `//`나 `// 주석`은 UNC가 아니다.
_ABS_PATH_RE = re.compile(r'(?<![A-Za-z0-9])(?:[A-Za-z]:|\\\\\\\\|\\\\|(?<![:/])//(?=[^\s/]))(?:\\\\|\\|/)?[^"<>|\r\n*?]*')


_LINE_RE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+$")


def split_lines_keepends(text: str) -> list[str]:
    """\r\n, \n, \r에서만 줄을 나눈다(str.splitlines는 \x0c, \x85 등에서도 나눈다)."""
    return _LINE_RE.findall(text)


# 한 값 안에서 이어지는 다음 절대 경로. `\`를 두 번씩 적은(escaped) 글에서는 폴더 구분자도 `\\`라, 네 개일 때만 UNC다.
_NEXT_PATH_RE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]:|\\\\|//)")
_NEXT_ESCAPED_PATH_RE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]:|\\\\\\\\|//)")
_ESCAPED_PATH_RE = re.compile(r"[A-Za-z]:\\\\|\\\\\\\\")
# 경로가 끝났을 수 있는 자리. 폴더 이름에도 들어가는 글자라 뒤가 경로로 이어지는지 함께 본다.
_MAYBE_END_RE = re.compile(r"[ \t]+-{1,2}[A-Za-z]|[,;]")


def may_be_cut(path: str) -> bool:
    """path 안에 경로가 끝났을 수 있는 자리가 있는지(이름에 구분자가 든 폴더일 수도, 두 값이 붙은 것일 수도 있다)."""
    return _MAYBE_END_RE.search(path) is not None


def find_absolute_paths(text: str) -> list[str]:
    """텍스트 안의 절대 경로 후보를 posix 표기로 뽑는다(끝의 인자/구분자는 대략 잘라낸다).

    `D:/Pack, v2/mods`처럼 `,` `;` ` -v2` 뒤에도 경로가 이어지면 폴더 이름의 일부일 수 있다. 이때는 끊은 것과
    이어 붙인 것을 차례로 모두 낸다(continues_path로 같은 자리에서 나온 후보인지 알 수 있다).
    """
    found: list[str] = []
    for m in _ABS_PATH_RE.finditer(text):
        raw = m.group(0).split('\\"', 1)[0]
        next_path = _NEXT_ESCAPED_PATH_RE if _ESCAPED_PATH_RE.match(raw) else _NEXT_PATH_RE
        start = 0
        for cut in [*_MAYBE_END_RE.finditer(raw), None]:
            end = cut.start() if cut else len(raw)
            piece = raw[start:end]
            if start and next_path.search(piece):
                break  # 뒤쪽은 다른 경로다
            if not start or "/" in piece or "\\" in piece:
                norm = normalize_slashes(raw[:end].replace("\\\\", "\\")).rstrip(" /")
                if len(split_segments(norm)) >= 2:
                    found.append(norm)
                start = end
            if cut and _ARG_AFTER_SPACE_RE.match(raw, end):
                break  # 다음 인자다
    return found


def continues_path(path: str, previous: str) -> bool:
    """path가 previous의 끝에 구분자와 나머지 이름을 이어 붙인 후보인지."""
    return path.startswith(previous) and path[len(previous) : len(previous) + 1] in (" ", "\t", ",", ";")
