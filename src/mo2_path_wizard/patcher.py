"""ModOrganizer.ini 경로 패처.

처리 순서
1. INI 읽기(줄 단위, 원문 보존)
2. 새 위치 결정: 인스턴스 루트 / 게임 루트 / Tools 루트
3. 치환 규칙 만들기: base_directory, gamePath, Tools 추정 + 옛 경로들로부터 이동 추론(relocate)
4. INI 갱신: base_directory, gamePath, [customExecutables], [recentDirectories], [Settings] *_directory, [Plugins]
5. (옵션) 누락 실행 파일 자동 추가, arguments 프리셋
6. (옵션) 외부 툴 설정 파일 갱신
7. diff/백업/쓰기
"""

from __future__ import annotations

import difflib
import os
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import qtini
from .executables import DEFAULT_EXECUTABLE_SPECS, ExecutableSpec, _FileIndex, locate_executable
from .external import (
    ExternalChange,
    check_change,
    find_config_targets,
    is_writable,
    plan_change,
    read_text,
    write_change,
)
from .fileio import WrittenFile, write_backup, write_file
from .paths import (
    Rule,
    apply_replacements,
    build_replacements,
    find_absolute_paths,
    is_under,
    keep_rules,
    may_be_cut,
    mentions_path,
    new_paths,
    normalize_slashes,
    path_forms,
    same_path_text,
    split_lines_keepends,
    split_segments,
    to_posix,
)
from .presets import ArgContext, arg_preset_for, edition_from_game_name
from .relocate import Origin, RootMove, infer_root_moves, looks_like_pack_dir, packs_on_disk

# 테스트/외부 코드 호환용 이름
_apply_replacements = apply_replacements
_build_replacements = build_replacements


@dataclass(frozen=True)
class PatchOptions:
    apply_arg_presets: bool = False
    # False면 arguments가 이미 있는 항목은 프리셋으로 덮어쓰지 않고 경로만 갱신한다.
    overwrite_existing_args: bool = False
    auto_add_missing: bool = False
    behavior_engine_auto_detect: bool = True
    skip_auto_add_titles: tuple[str, ...] = ()
    skip_arg_preset_titles: tuple[str, ...] = ()
    edition: str = "sse"  # "sse" | "vr" | "le" | "auto"(INI의 gameName으로 판단)
    language: str = "korean"
    dry_run: bool = False
    backup: bool = True
    non_interactive: bool = False
    args_overrides: dict[str, str] = field(default_factory=dict)
    # DynDOLOD/BodySlide/Synthesis 등 툴 설정 파일에 남은 옛 경로도 갱신
    external_configs: bool = True
    # 이 모드팩을 복사하거나 옮기기 전의 폴더. 다른 모드팩과 구분할 수 없을 때 알려 준다.
    original_root: Path | None = None


@dataclass(frozen=True)
class CustomExecutableEntry:
    index: int
    title: str
    binary: str
    working_directory: str
    arguments: str


@dataclass(frozen=True)
class PatchReport:
    ok: bool
    changed: bool
    summary: str
    diff: str
    warnings: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    not_found: tuple[str, ...] = ()
    root_moves: tuple[tuple[str, str], ...] = ()  # (옛 경로, 새 경로)
    missing_binaries: tuple[CustomExecutableEntry, ...] = ()  # 적용 후에도 실행 파일이 없는 항목
    external: tuple[ExternalChange, ...] = ()
    backups: tuple[Path, ...] = ()
    # 경로를 그대로 둔 폴더 가운데 이 모드팩의 원래 폴더일 수도 있는 것. 맞으면 PatchOptions.original_root로 알려 준다.
    original_candidates: tuple[str, ...] = ()
    fixed: tuple[str, ...] = ()  # 값을 고친 기존 실행 항목의 제목
    fixed_values: tuple[tuple[tuple[str, str, str], ...], ...] = ()  # fixed와 같은 순서로, 항목마다 바뀐 (키, 이전 값, 새 값)
    unchecked: tuple[str, ...] = ()  # 경로가 비었거나 절대 경로가 아니라 실행 파일이 있는지 모르는 항목의 제목
    kept_packs: tuple[str, ...] = ()  # 다른 모드팩으로 보고 경로를 그대로 둔 폴더
    unsolved: tuple[str, ...] = ()  # 고치지 못했거나 건너뛴 것의 설명. 위의 다른 항목에 든 것은 뺀다
    base_change: tuple[str, str] | None = None  # (이전, 이후)
    game_change: tuple[str, str] | None = None
    other_changes: int = 0  # recentDirectories, Settings, Plugins에서 고친 값의 수
    executable_count: int = 0
    game_found: bool = True
    unwritable: tuple[Path, ...] = ()  # 고쳐야 하지만 쓸 수 없는 파일. 있으면 적용에 실패한다
    files: tuple[WrittenFile, ...] = ()  # 적용하면서 바꾼 파일


class PlanChangedError(RuntimeError):
    """확인받은 뒤에 파일이 바뀌어, 쓰려는 내용이 확인받은 내용과 다르다."""


_KEPT_PACK = "다른 모드팩의 경로로 보고 그대로 둡니다: "
_NO_GAME = "게임 루트(Stock Game)를 찾지 못해 gamePath는 바꾸지 않았습니다."

_SECTION_RE = re.compile(r"^﻿?\[(?P<name>[^\]]+)\]\s*$")
_CUSTOM_ENTRY_RE = re.compile(r"^(?P<idx>\d+)\\(?P<key>[^=]+)=(?P<value>.*)$")
_PANDORA_CANONICAL_TITLE = "pandora behaviour engine+"
_NEMESIS_CANONICAL_TITLE = "nemesis"
_INSTANCE_DIR_KEYS = ("download_directory", "mod_directory", "cache_directory", "profiles_directory", "overwrite_directory")


# ---------------------------------------------------------------------------
# INI 텍스트 다루기
# ---------------------------------------------------------------------------


def _read_text_preserve(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="surrogateescape")
    newline = "\r\n" if "\r\n" in text else "\n"
    return text, newline


def _strip_eol(line: str) -> str:
    return line.rstrip("\r\n")


def _line_eol(line: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    if line.endswith("\n"):
        return "\n"
    return ""


def _to_bytearray_path(path: Path) -> str:
    return qtini.encode_path_bytearray(str(path))


def _parse_bytearray_path(value: str) -> str | None:
    return qtini.decode_path_bytearray(value)


def _escape_qsettings(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


class _Ini:
    """줄 목록 + 섹션 위치. 줄을 끼워 넣으면 섹션 위치를 다시 계산한다."""

    def __init__(self, text: str, newline: str) -> None:
        self.lines = split_lines_keepends(text)
        self.newline = newline
        self.sections: dict[str, tuple[int, int]] = {}
        self.reindex()

    def reindex(self) -> None:
        headers: list[tuple[str, int]] = []
        for i, line in enumerate(self.lines):
            m = _SECTION_RE.match(_strip_eol(line))
            if m:
                headers.append((m.group("name"), i))
        self.sections = {}
        for n, (name, start) in enumerate(headers):
            end = headers[n + 1][1] if n + 1 < len(headers) else len(self.lines)
            self.sections.setdefault(name, (start, end))

    def items(self, section: str):
        """(줄 번호, 키, 값) — 값은 원문(Qt 이스케이프 포함)."""
        if section not in self.sections:
            return
        start, end = self.sections[section]
        for i in range(start + 1, end):
            raw = _strip_eol(self.lines[i])
            if "=" not in raw or raw.lstrip().startswith((";", "#")):
                continue
            key, value = raw.split("=", 1)
            yield i, key, value

    def get(self, section: str, key: str) -> tuple[str | None, int | None]:
        for i, k, v in self.items(section):
            if k == key:
                return v, i
        return None, None

    def set_line(self, index: int, key: str, value: str) -> None:
        eol = _line_eol(self.lines[index]) or self.newline
        self.lines[index] = f"{key}={value}{eol}"

    def insert_point(self, section: str) -> int:
        """섹션 끝의 빈 줄 앞(마지막 내용 줄 바로 뒤)."""
        start, end = self.sections[section]
        i = end
        while i - 1 > start and not self.lines[i - 1].strip():
            i -= 1
        return i

    def set(self, section: str, key: str, value: str) -> bool:
        """값을 바꾸거나(섹션 안에 키가 있으면) 섹션 끝에 추가한다. 섹션이 없으면 False."""
        if section not in self.sections:
            return False
        _, idx = self.get(section, key)
        if idx is not None:
            self.set_line(idx, key, value)
        else:
            self.insert(self.insert_point(section), [f"{key}={value}"])
        return True

    def insert(self, index: int, raw_lines: list[str]) -> None:
        if index > 0 and not _line_eol(self.lines[index - 1]):
            self.lines[index - 1] += self.newline
        self.lines[index:index] = [line + self.newline for line in raw_lines]
        self.reindex()

    def append_section(self, section: str, raw_lines: list[str]) -> None:
        if self.lines and not _line_eol(self.lines[-1]):
            self.lines[-1] += self.newline
        block = [f"[{section}]"] + raw_lines
        if self.lines and self.lines[-1].strip():
            block.insert(0, "")
        self.lines.extend(line + self.newline for line in block)
        self.reindex()

    def text(self) -> str:
        return "".join(self.lines)


def _parse_int(value: str) -> int | None:
    try:
        return int(value.strip())
    except Exception:
        return None


def _custom_entries(ini: _Ini) -> dict[str, dict[str, tuple[str, int]]]:
    entries: dict[str, dict[str, tuple[str, int]]] = {}
    if "customExecutables" not in ini.sections:
        return entries
    start, end = ini.sections["customExecutables"]
    for i in range(start + 1, end):
        m = _CUSTOM_ENTRY_RE.match(_strip_eol(ini.lines[i]))
        if m:
            entries.setdefault(m.group("idx"), {})[m.group("key")] = (m.group("value"), i)
    return entries


def _iter_custom_values(ini: _Ini, key: str):
    for idx, kv in _custom_entries(ini).items():
        if key in kv:
            yield idx, kv[key][0]


def inspect_custom_executables(ini_path: Path) -> tuple[CustomExecutableEntry, ...]:
    """Return current [customExecutables] entries without looking at recentDirectories."""
    if not ini_path.exists():
        return ()
    text, newline = _read_text_preserve(ini_path)
    entries = _custom_entries(_Ini(text, newline))

    out: list[CustomExecutableEntry] = []
    for idx, values in entries.items():
        parsed_idx = _parse_int(idx)
        if parsed_idx is None:
            continue
        out.append(
            CustomExecutableEntry(
                index=parsed_idx,
                title=values.get("title", ("", -1))[0].strip(),
                binary=qtini.plain_text(values.get("binary", ("", -1))[0]),
                working_directory=qtini.plain_text(values.get("workingDirectory", ("", -1))[0]),
                arguments=values.get("arguments", ("", -1))[0].strip(),
            )
        )
    return tuple(sorted(out, key=lambda entry: entry.index))


# ---------------------------------------------------------------------------
# 새 위치 결정
# ---------------------------------------------------------------------------


def _looks_like_instance(path: Path) -> bool:
    return path.is_dir() and ((path / "mods").is_dir() or (path / "profiles").is_dir())


def _resolve_instance_root(ini_path: Path, old_base_dir: str | None) -> tuple[Path | None, str | None]:
    """인스턴스 루트(=새 base_directory)를 정한다. 못 정하면 (None, 이유).

    옛 base_directory가 디스크에 아직 있어도(복사 후 수정하는 경우) INI 근처의 인스턴스를 우선한다.
    """
    ini_dir = ini_path.parent
    # INI 폴더가 곧 인스턴스(포터블 기본 구성)면 그대로 쓴다. 옛 폴더를 옆에 복사해 둔 경우에도 옛 폴더를 고르지 않는다.
    if _looks_like_instance(ini_dir):
        return ini_dir, None
    usable_old = old_base_dir if old_base_dir and "%" not in old_base_dir else None
    if usable_old:
        # 인스턴스가 INI 옆 폴더에 있는 구성(예: MO2/ModOrganizer.ini + "File Mod Skyrim SE/")
        segs = split_segments(usable_old)
        name = segs[-1] if segs else ""
        for candidate in (ini_dir / name, ini_dir.parent / name):
            if name and _looks_like_instance(candidate):
                return candidate, None
    if usable_old and Path(normalize_slashes(usable_old)).is_dir():
        return Path(normalize_slashes(usable_old)), None
    if (ini_dir / "ModOrganizer.exe").is_file():
        return ini_dir, None
    return None, (
        "MO2 인스턴스 루트(mods/profiles가 있는 폴더)를 찾지 못했습니다. "
        "그 폴더를 '세부 설정'의 '인스턴스 루트'(명령줄은 --instance-root)에서 지정해 주세요."
    )


def _expected_game_exes(edition: str) -> tuple[str, tuple[str, ...]]:
    if edition == "vr":
        return "SkyrimVR.exe", ("SkyrimVRLauncher.exe",)
    if edition == "le":
        return "TESV.exe", ()
    return "SkyrimSE.exe", ("SkyrimSELauncher.exe",)


def _has_game_exe(path: Path, edition: str) -> bool:
    main_exe, fallback_exes = _expected_game_exes(edition)
    return (path / main_exe).is_file() or any((path / e).is_file() for e in fallback_exes)


_GAME_DIR_NAMES = ("stock game", "stockgame", "stock_game", "game root", "gameroot", "game")


def _auto_game_path(instance_root: Path, edition: str) -> Path | None:
    """인스턴스 루트(없으면 그 부모) 바로 아래 Stock Game 류 폴더에서 게임 루트를 찾는다.

    Windows에서 대소문자만 다른 이름은 같은 폴더이므로, 실제 폴더 목록을 보고 판단해 중복을 피한다.
    """
    for base in (instance_root, instance_root.parent):
        found: dict[str, Path] = {}
        try:
            children = sorted(d for d in base.iterdir() if d.is_dir())
        except OSError:
            continue
        for d in children:
            if d.name.lower() not in _GAME_DIR_NAMES:
                continue
            if _has_game_exe(d, edition):
                found.setdefault(str(d).lower(), d)
                continue
            try:
                for child in sorted(d.iterdir()):
                    if child.is_dir() and _has_game_exe(child, edition):
                        found.setdefault(str(child).lower(), child)
            except OSError:
                continue
        if len(found) == 1:
            return next(iter(found.values()))
        if found:
            return None
    return None


def _find_file_under(root: Path, filenames: tuple[str, ...], max_depth: int) -> Path | None:
    if not filenames:
        return None
    wanted = {f.lower() for f in filenames}
    for dirpath, dirnames, files in os.walk(str(root)):
        try:
            depth = len(Path(dirpath).relative_to(root).parts)
        except ValueError:
            depth = 0
        if depth >= max_depth:
            dirnames[:] = []
        dirnames.sort()
        for f in files:
            if f.lower() in wanted:
                return Path(dirpath) / f
    return None


def _normalize_game_dir(game_path: Path | None, edition: str) -> tuple[Path | None, str | None]:
    """사용자가 준 게임 경로를 실제 게임 루트(exe가 있는 폴더)로 맞춘다. 다른 폴더를 뒤지러 가지 않는다."""
    if game_path is None:
        return None, None
    main_exe, fallback_exes = _expected_game_exes(edition)
    gp = game_path.expanduser()
    if gp.is_file() and gp.suffix.lower() == ".exe":
        gp = gp.parent
    if gp.is_dir():
        if _has_game_exe(gp, edition):
            return gp, None
        # 선택한 폴더 아래에 실제 게임 루트가 더 깊게 있는 경우(예: STOCKGAME/Skyrim Special Edition/)
        found = _find_file_under(gp, (main_exe,), max_depth=3) or _find_file_under(gp, fallback_exes, max_depth=3)
        if found:
            return found.parent, None
    return None, f"게임 실행 파일({main_exe})을 찾지 못했습니다: {game_path}"


def _guess_tool_root_from_binaries(binaries: list[str]) -> str | None:
    """옛 실행 파일 경로들에서 Tools 폴더를 추정한다. mods 아래의 tools(예: FNIS)는 제외."""
    counts: Counter[str] = Counter()
    for b in binaries:
        parts = split_segments(b)
        for i, seg in enumerate(parts):
            low = seg.lower()
            if low == "mods":
                break
            if low in {"tool", "tools"}:
                counts["/".join(parts[: i + 1])] += 1
                break
    if not counts:
        return None
    return counts.most_common(1)[0][0]


def _child_dirs(base: Path) -> list[Path]:
    try:
        return [d for d in sorted(base.iterdir()) if d.is_dir()]
    except OSError:
        return []


def _find_tool_root(instance_root: Path, old_tool_root: str | None) -> Path | None:
    old_segs = split_segments(old_tool_root) if old_tool_root else []
    old_name = old_segs[-1] if old_segs else ""
    for base in (instance_root, instance_root.parent):
        try:
            dirs = [d for d in sorted(base.iterdir()) if d.is_dir() and d.name.lower() in {"tools", "tool"}]
        except OSError:
            continue
        if dirs:
            # 옛 Tools 폴더와 이름이 정확히 같은 폴더를 우선한다(Tool / TOOLS가 함께 있는 경우).
            return next((d for d in dirs if d.name == old_name), dirs[0])
    if old_tool_root:
        candidate = Path(normalize_slashes(old_tool_root))
        if candidate.is_dir():
            return candidate
    return None


def _pack_root(paths: list[Path]) -> Path | None:
    """여러 새 경로의 공통 상위 폴더(드라이브 바로 아래보다 깊을 때만)."""
    seg_lists = [split_segments(to_posix(p)) for p in paths]
    if not seg_lists:
        return None
    common = seg_lists[0]
    for segs in seg_lists[1:]:
        n = 0
        while n < len(common) and n < len(segs) and common[n].lower() == segs[n].lower():
            n += 1
        common = common[:n]
    if len(common) < 2:
        return None
    return Path("/".join(common))


# ---------------------------------------------------------------------------
# 치환 규칙
# ---------------------------------------------------------------------------


@dataclass
class _Plan:
    instance_root: Path
    game_path: Path | None
    tool_root: Path | None
    edition: str
    rules: list[Rule]
    moves: list[tuple[str, str]]
    anchors: list[Path]
    warnings: list[str]
    origin: Origin
    texts: list[str]  # 고치기 전 INI에서 경로가 들어가는 값들과 툴 설정 파일의 내용

    def new_roots(self) -> set[str]:
        """새 위치를 나타내는 경로들의 모든 표기."""
        roots = new_paths(self.rules)
        for path in (self.instance_root, self.game_path, self.tool_root):
            if path is not None:
                roots.update(path_forms(path))
        return roots


def _collect_ini_texts(ini: _Ini) -> list[str]:
    return [
        value
        for section in ("customExecutables", "recentDirectories", "Settings", "Plugins")
        for _, key, value in ini.items(section)
        if section != "Settings" or key.endswith("_directory")
    ]


def _add_move(rules: list[Rule], moves: list[tuple[str, str]], old: str | None, new: Path | None) -> None:
    if not old or new is None or "%" in old:
        return
    new_posix = to_posix(new)
    built = build_replacements(old, new_posix)
    if not built:
        return
    old_posix = normalize_slashes(old).rstrip("/")
    if all(o.lower() != old_posix.lower() for o, _ in moves):
        moves.append((old_posix, new_posix))
    rules.extend(built)


def _keep_old_location(old_root: str, moves: list[tuple[str, str]]) -> bool:
    """옛 폴더를 그대로 둘지 판단한다.

    옛 폴더가 아직 있고, 그것이 모드팩 자체(복사 전 원본)도 아니고 옮겨지는 옛 모드팩 안쪽도 아니면
    일부러 따로 쓰는 폴더(예: 여러 모드팩이 같이 쓰는 툴 폴더)로 보고 바꾸지 않는다.
    원본이 아닌 다른 모드팩은 Origin이 먼저 걸러 낸다.
    """
    old_dir = Path(normalize_slashes(old_root))
    try:
        if not old_dir.is_dir():
            return False
    except OSError:
        return False
    if looks_like_pack_dir(old_dir):
        return False
    return not any(is_under(old_root, moved_old) for moved_old, _ in moves)


def _relocation(old: str, new: Path, old_paths: list[str]) -> RootMove:
    """이미 아는 이동. 새 위치에도 있는 경로를 근거로 담아 옛 폴더가 비었는지 볼 수 있게 한다."""
    move = RootMove(normalize_slashes(old).rstrip("/"), new, votes=0)
    return replace(move, paths=tuple(p for p in old_paths if is_under(p, old) and Path(move.new_path(p)).exists()))


def _add_known_move(
    rules: list[Rule], moves: list[tuple[str, str]], old: str, new: Path, old_paths: list[str]
) -> None:
    move = _relocation(old, new, old_paths)
    if move.is_gone():
        for path in move.left_behind(old_paths):
            rules.extend(keep_rules(path))
    _add_move(rules, moves, old, new)


def _original_target(original: str, old_paths: list[str], anchors: list[Path], instance_root: Path) -> Path:
    """사용자가 고른 원본이 새 모드팩의 어느 폴더에 해당하는지(MO2 폴더 자체인지, 그 위의 모드팩 폴더인지)."""
    for move in infer_root_moves(old_paths, anchors, min_votes=1):
        if same_path_text(move.old_root, original):
            return move.new_root
    outer = [a for a in anchors if a != instance_root and instance_root.is_relative_to(a)]
    for anchor in outer:
        if looks_like_pack_dir(Path(original) / instance_root.relative_to(anchor)):
            return anchor
    return instance_root


def _add_checked_move(
    rules: list[Rule], moves: list[tuple[str, str]], move: RootMove, old_paths: list[str], warnings: list[str]
) -> None:
    old, new = move.old_root, move.new_root
    if same_path_text(old, to_posix(new)):
        return  # 옮겨지지 않았다
    if move.is_gone():
        # 폴더만 남았으면 옮긴 것으로 보되, 새 위치에는 없고 옛 폴더에 아직 있는 것은 그대로 둔다.
        for path in move.left_behind(old_paths):
            rules.extend(keep_rules(path))
    elif _keep_old_location(old, moves):
        note = f"옛 경로가 아직 있어 그대로 둡니다: {normalize_slashes(old)}"
        if note not in warnings:
            warnings.append(note)
        return
    _add_move(rules, moves, old, new)


def _add_inferred_moves(
    rules: list[Rule],
    moves: list[tuple[str, str]],
    old_paths: list[str],
    anchors: list[Path],
    warnings: list[str],
    *,
    require_name_match: bool = False,
    origin: Origin | None = None,
    texts: Iterable[str] = (),
) -> None:
    origin = origin or Origin(anchors[0])
    found = infer_root_moves(old_paths, anchors, require_name_match=require_name_match)
    nearby = infer_root_moves(old_paths, anchors, min_votes=1)
    if origin.known:
        # 옛 위치를 이미 알면, 이름에 구분자가 든 폴더는 아는 이동과 맞을 때만 옮긴다(D:/Pack, v2와 D:/Pack, v3는 다르다).
        found = [m for m in found if not may_be_cut(m.old_root) or origin.fits(m)]
    # 툴 설정에 적혀 있을 뿐인 다른 서버의 폴더는 열어 보지 않는다(꺼진 서버면 오래 기다린다).
    server = split_segments(to_posix(anchors[0]))[0].lower()
    reachable = [
        p for p in old_paths if not (require_name_match and p.startswith("//")) or split_segments(p)[0].lower() == server
    ]
    found = origin.judge(found, nearby, packs_on_disk(reachable, anchors), texts)
    for root in sorted(origin.other_packs):
        rules.extend(keep_rules(root))
    for root in sorted({m.old_root for m in (found if require_name_match else nearby)} & origin.other_packs):
        note = _KEPT_PACK + root
        if note not in warnings:
            warnings.append(note)
    # 바깥(짧은) 루트부터 처리해야 '옮겨지는 옛 모드팩 안쪽인지'를 판단할 수 있다.
    for move in sorted(found, key=lambda m: len(split_segments(m.old_root))):
        _add_checked_move(rules, moves, move, old_paths, warnings)


def _build_plan(
    ini: _Ini,
    *,
    ini_path: Path,
    instance_root: Path,
    game_path: Path | None,
    tool_root: Path | None,
    edition: str,
    old_base_dir: str | None,
    old_game: str | None,
    original_root: Path | None = None,
) -> _Plan:
    warnings: list[str] = []

    # 게임 루트: 새 인스턴스 안의 Stock Game을 먼저 찾고, 없으면 기존 gamePath가 유효할 때만 유지
    if game_path is None:
        game_path = _auto_game_path(instance_root, edition)
        if game_path is None and old_game:
            candidate = Path(normalize_slashes(old_game))
            if candidate.is_dir() and _has_game_exe(candidate, edition):
                game_path = candidate
        if game_path is None:
            warnings.append(_NO_GAME)
    else:
        game_path, warn = _normalize_game_dir(game_path, edition)
        if warn:
            warnings.append(warn)

    old_tool_root = _guess_tool_root_from_binaries([v for _, v in _iter_custom_values(ini, "binary")])
    if tool_root is None:
        tool_root = _find_tool_root(instance_root, old_tool_root)

    rules: list[Rule] = []
    moves: list[tuple[str, str]] = []
    if old_base_dir and len(split_segments(old_base_dir)) < 2:
        warnings.append(f"드라이브 루트({old_base_dir})에 있던 모드팩은 경로를 자동으로 옮기지 않습니다.")

    # 옛 경로들의 뒷부분이 새 모드팩 아래에 실제로 있는지로 '어디서 어디로 옮겼는지' 추론
    pack = _pack_root([p for p in (instance_root, ini_path.parent, game_path, tool_root) if p is not None])
    anchors: list[Path] = []
    for a in (instance_root, pack, tool_root):
        if a is not None and all(str(a).lower() != str(b).lower() for b in anchors):
            anchors.append(a)
    old_locations = [p for p in (old_base_dir, old_game) if p and "%" not in p]
    texts = _collect_ini_texts(ini)
    old_paths = old_locations + [p for text in texts for p in find_absolute_paths(text)]
    texts += old_locations

    origin = Origin(instance_root, tool_root, ini.text())
    if original_root is not None:
        original = to_posix(original_root)
        target = _original_target(original, old_paths, anchors, instance_root)
        origin.moves.append((original, to_posix(target)))
        origin.known = origin.settled = True
        _add_known_move(rules, moves, original, target, old_paths)
    if old_base_dir in old_locations:
        origin.moves.append((old_base_dir, to_posix(instance_root)))
        origin.known = origin.known or not same_path_text(old_base_dir, to_posix(instance_root))
        origin.settled = True
        _add_known_move(rules, moves, old_base_dir, instance_root, old_paths)
    elif old_game in old_locations and game_path is not None and not same_path_text(old_game, to_posix(game_path)):
        origin.game_move = (old_game, to_posix(game_path))
    known_rules, known_moves = len(rules), len(moves)
    _add_inferred_moves(rules, moves, old_paths, anchors, warnings, origin=origin, texts=texts)
    if old_game and not origin.is_other(old_game):
        # 게임 폴더의 새 이름은 확실히 알므로 추론한 이동보다 앞세운다.
        game_rules: list[Rule] = []
        game_moves: list[tuple[str, str]] = []
        _add_move(game_rules, game_moves, old_game, game_path)
        rules[known_rules:known_rules] = game_rules
        moves[known_moves:known_moves] = [m for m in game_moves if m not in moves]

    if old_tool_root and tool_root is not None and not origin.is_other(old_tool_root):
        # 새 모드팩에 옛 Tools 폴더와 이름이 같은 폴더가 있으면 그쪽으로 옮긴 것으로 본다.
        tool_target = tool_root
        old_name = split_segments(old_tool_root)[-1]
        for base in (instance_root, instance_root.parent):
            same_name = [d for d in _child_dirs(base) if d.name == old_name]
            if same_name:
                tool_target = same_name[0]
                break
        _add_checked_move(rules, moves, _relocation(old_tool_root, tool_target, old_paths), old_paths, warnings)

    return _Plan(
        instance_root=instance_root,
        game_path=game_path,
        tool_root=tool_root,
        edition=edition,
        rules=rules,
        moves=moves,
        anchors=anchors,
        warnings=warnings,
        origin=origin,
        texts=texts,
    )


# ---------------------------------------------------------------------------
# customExecutables
# ---------------------------------------------------------------------------


def _render_args_override(title: str, template: str, ctx: ArgContext, tool_root: Path | None) -> str | None:
    values: dict[str, str] = {
        "title": title,
        "instance": str(ctx.instance_root).replace("/", "\\"),
        "mods": str(ctx.instance_root / "mods").replace("/", "\\"),
    }
    if tool_root:
        values["tools"] = str(tool_root).replace("/", "\\")
    if ctx.game_path:
        values["game"] = str(ctx.game_path).replace("/", "\\")
    if ctx.data_path:
        values["data"] = str(ctx.data_path).replace("/", "\\")

    try:
        rendered = template.format(**values)
    except (KeyError, IndexError, ValueError):
        return None
    return _escape_qsettings(rendered)


def _replace_paths(raw: str, plan: _Plan) -> str:
    """기존 값의 경로를 바꾼다. 새 경로에 `,` `;`가 있으면 Qt가 한 경로로 읽도록 따옴표로 감싼다."""
    return qtini.quote_paths(apply_replacements(raw, plan.rules), plan.new_roots())


def _is_pandora_value(value: str) -> bool:
    return "pandora" in value.strip().lower()


def _is_nemesis_value(value: str) -> bool:
    return "nemesis" in value.strip().lower()


def _entry_has(kv: dict[str, tuple[str, int]], pred) -> bool:
    return pred(kv.get("title", ("", -1))[0]) or pred(kv.get("binary", ("", -1))[0])


def _title_is_skipped(title: str, skip_titles: set[str]) -> bool:
    normalized = title.strip().lower()
    if normalized in skip_titles:
        return True
    if _PANDORA_CANONICAL_TITLE in skip_titles and _is_pandora_value(normalized):
        return True
    if _NEMESIS_CANONICAL_TITLE in skip_titles and _is_nemesis_value(normalized):
        return True
    return False


def _custom_size_line(ini: _Ini) -> tuple[int | None, int]:
    """[customExecutables]의 size= 줄 위치와 값. 없으면 (None, 0)."""
    for i, key, value in ini.items("customExecutables"):
        if key == "size":
            return i, _parse_int(value) or 0
    return None, 0


def _next_free_custom_index(used: set[int], size: int) -> tuple[int, int]:
    """새 항목 번호와 갱신된 size. 이미 쓰는 번호(size보다 큰 번호 포함)는 절대 재사용하지 않는다."""
    for i in range(1, size + 1):
        if i not in used:
            return i, size
    idx = max([size, *used]) + 1
    return idx, idx


def _existing_executable_basenames(entries: dict[str, dict[str, tuple[str, int]]]) -> set[str]:
    basenames: set[str] = set()
    for kv in entries.values():
        segs = split_segments(kv.get("binary", ("", -1))[0])
        if segs:
            basenames.add(segs[-1].lower())
    return basenames


def _new_entry_lines(idx: int, spec: ExecutableSpec, binary: Path, args: str) -> list[str]:
    def b(v: bool) -> str:
        return "true" if v else "false"

    return [
        f"{idx}\\arguments={qtini.quote_if_needed(args)}",
        f"{idx}\\binary={qtini.quote_if_needed(to_posix(binary))}",
        f"{idx}\\hide={b(spec.hide)}",
        f"{idx}\\ownicon={b(spec.ownicon)}",
        f"{idx}\\steamAppID={spec.steam_app_id}",
        f"{idx}\\title={spec.title}",
        f"{idx}\\toolbar={b(spec.toolbar)}",
        f"{idx}\\workingDirectory={qtini.quote_if_needed(to_posix(binary.parent))}",
    ]


@dataclass
class _ExeResult:
    fixed: list[str] = field(default_factory=list)
    fixed_values: list[tuple[tuple[str, str, str], ...]] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)


def _patch_custom_executables(ini: _Ini, plan: _Plan, options: PatchOptions) -> _ExeResult:
    result = _ExeResult()
    entries = _custom_entries(ini)
    arg_ctx = ArgContext(
        instance_root=plan.instance_root, game_path=plan.game_path, edition=plan.edition, language=options.language
    )

    skip_auto_add = {t.strip().lower() for t in options.skip_auto_add_titles}
    skip_presets = {t.strip().lower() for t in options.skip_arg_preset_titles}
    if options.behavior_engine_auto_detect:
        if any(_entry_has(kv, _is_pandora_value) for kv in entries.values()):
            skip_auto_add.add(_NEMESIS_CANONICAL_TITLE)
            skip_presets.add(_PANDORA_CANONICAL_TITLE)
        if any(_entry_has(kv, _is_nemesis_value) for kv in entries.values()):
            skip_auto_add.add(_PANDORA_CANONICAL_TITLE)

    # 1) 기존 항목 갱신 — 줄 번호가 바뀌지 않도록 새 항목 추가보다 먼저 한다.
    for idx, kv in entries.items():
        title = kv.get("title", ("", -1))[0]
        original_lines = [(key, line, ini.lines[line]) for key, (_, line) in kv.items()]

        binary_changed = False
        new_bin = kv["binary"][0] if "binary" in kv else ""
        if "binary" in kv:
            old_bin, line = kv["binary"]
            binary_changed = apply_replacements(old_bin, plan.rules) != old_bin
            new_bin = _replace_paths(old_bin, plan)
            if new_bin != old_bin:
                ini.set_line(line, f"{idx}\\binary", new_bin)

        if "workingDirectory" in kv:
            old_wd, line = kv["workingDirectory"]
            new_wd = _replace_paths(old_wd, plan)
            # 비어 있으면 binary가 옮겨진 경우에만 채운다(불필요한 변경 방지)
            if not new_wd.strip() and binary_changed and new_bin.strip():
                folder = normalize_slashes(qtini.plain_text(new_bin)).rpartition("/")[0]
                new_wd = qtini.quote_if_needed(folder)
            if new_wd != old_wd:
                ini.set_line(line, f"{idx}\\workingDirectory", new_wd)

        if "arguments" in kv:
            old_args, line = kv["arguments"]
            new_args = _replace_paths(old_args, plan)
            override_tmpl = options.args_overrides.get(title.strip().lower())
            if override_tmpl:
                override = _render_args_override(title, override_tmpl, arg_ctx, plan.tool_root)
                if override is not None:
                    new_args = qtini.quote_if_needed(override)
            elif (
                options.apply_arg_presets
                and (options.overwrite_existing_args or not old_args.strip())
                and not _title_is_skipped(title, skip_presets)
            ):
                preset = arg_preset_for(title, new_bin, arg_ctx)
                if preset is not None:
                    new_args = qtini.quote_if_needed(preset)
            if new_args != old_args:
                ini.set_line(line, f"{idx}\\arguments", new_args)

        changed = [(key, before, ini.lines[line]) for key, line, before in original_lines if ini.lines[line] != before]
        if changed:
            result.fixed.append(qtini.unescape_string(title) or f"{idx}번 항목")
            result.fixed_values.append(
                tuple((key, *(qtini.plain_text(text.strip().partition("=")[2]) for text in texts)) for key, *texts in changed)
            )

    # 2) 누락 실행 파일 자동 추가 — 기존 항목 뒤(섹션 끝)에만 넣는다.
    if options.auto_add_missing:
        size_line, size = _custom_size_line(ini)
        used = {int(k) for k in entries if k.isdigit()}
        existing_titles = {kv.get("title", ("", -1))[0].strip().lower() for kv in entries.values()}
        existing_basenames = _existing_executable_basenames(entries)
        index = _FileIndex()
        new_lines: list[str] = []
        for spec in DEFAULT_EXECUTABLE_SPECS:
            if _title_is_skipped(spec.title, skip_auto_add):
                continue
            if existing_basenames.intersection(n.lower() for n in spec.exe_names):
                continue
            if spec.title.strip().lower() in existing_titles:
                continue
            binary = locate_executable(spec, instance_root=plan.instance_root, tool_root=plan.tool_root, index=index)
            if not binary:
                result.not_found.append(spec.title)
                continue
            idx, size = _next_free_custom_index(used, size)
            used.add(idx)
            existing_titles.add(spec.title.strip().lower())
            existing_basenames.add(binary.name.lower())

            override_tmpl = options.args_overrides.get(spec.title.strip().lower())
            if override_tmpl:
                args = _render_args_override(spec.title, override_tmpl, arg_ctx, plan.tool_root) or ""
            else:
                args = arg_preset_for(spec.title, binary.name, arg_ctx) or ""
            new_lines.extend(_new_entry_lines(idx, spec, binary, args))
            result.added.append(spec.title)

        if result.added:
            if "customExecutables" not in ini.sections:
                ini.append_section("customExecutables", [f"size={size}"] + new_lines)
            else:
                at = ini.insert_point("customExecutables")
                if size_line is not None:
                    ini.set_line(size_line, "size", str(size))
                    ini.insert(at, new_lines)
                else:
                    ini.insert(at, [f"size={size}"] + new_lines)

    return result


_ABS_BINARY_RE = re.compile(r"^(?:[A-Za-z]:|//|\\\\)")


def _missing_binaries(ini: _Ini) -> tuple[list[CustomExecutableEntry], list[str]]:
    """(실행 파일이 없는 항목, 확인할 수 없는 항목의 제목)"""
    out: list[CustomExecutableEntry] = []
    unchecked: list[str] = []
    for idx, kv in _custom_entries(ini).items():
        binary = qtini.plain_text(kv.get("binary", ("", -1))[0])
        if not binary or not _ABS_BINARY_RE.match(binary):
            unchecked.append(qtini.unescape_string(kv.get("title", ("", -1))[0]) or f"{idx}번 항목")
            continue
        try:
            exists = Path(normalize_slashes(binary)).is_file()
        except OSError:
            exists = False
        if not exists:
            out.append(
                CustomExecutableEntry(
                    index=_parse_int(idx) or 0,
                    title=kv.get("title", ("", -1))[0].strip(),
                    binary=binary,
                    working_directory=qtini.plain_text(kv.get("workingDirectory", ("", -1))[0]),
                    arguments=kv.get("arguments", ("", -1))[0].strip(),
                )
            )
    return sorted(out, key=lambda e: e.index), unchecked


# ---------------------------------------------------------------------------
# 외부 툴 설정
# ---------------------------------------------------------------------------


def _plan_external(ini: _Ini, plan: _Plan) -> list[ExternalChange]:
    binaries = [qtini.plain_text(b) for _, b in _iter_custom_values(ini, "binary")]
    exes: list[Path] = [Path(normalize_slashes(b)) for b in binaries if b]
    index = _FileIndex()
    for spec in DEFAULT_EXECUTABLE_SPECS:
        found = locate_executable(spec, instance_root=plan.instance_root, tool_root=plan.tool_root, index=index)
        if found:
            exes.append(found)

    # 다른 모드팩에 있는 툴의 설정은 그 모드팩의 것이다.
    targets = find_config_targets([exe for exe in exes if not plan.origin.is_other(to_posix(exe))])
    if not targets:
        return []

    # INI는 이미 고쳐졌어도 설정 파일에는 옛 경로가 남아 있을 수 있으므로, 설정 파일 내용으로도 추론한다.
    rules = list(plan.rules)
    texts = [read_text(t) for t in targets]
    old_paths = [p for text in texts for p in find_absolute_paths(text)]
    plan.texts += texts
    # 설정 파일에는 다른 모드팩 경로(예: zEdit의 다른 프로필)가 섞여 있을 수 있어 이름이 같은 이동만 인정한다.
    _add_inferred_moves(
        rules,
        plan.moves,
        old_paths,
        plan.anchors,
        plan.warnings,
        require_name_match=True,
        origin=plan.origin,
        texts=plan.texts,
    )

    changes: list[ExternalChange] = []
    for t in targets:
        problem = check_change(t, rules)
        if problem:
            change = plan_change(t, rules)
            if change is not None:  # 고칠 내용이 있는데 안전하게 쓸 수 없는 파일만 알린다
                plan.warnings.append(f"툴 설정 파일을 건너뜀({problem}): {t.path}")
            continue
        change = plan_change(t, rules)
        if change is not None:
            changes.append(change)
    return changes


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


def _format_summary(
    *,
    dry_run: bool,
    ini_path: Path,
    ini_changed: bool,
    plan: _Plan,
    base_change: tuple[str, str] | None,
    game_change: tuple[str, str] | None,
    exe: _ExeResult,
    external: list[ExternalChange],
    missing: list[CustomExecutableEntry],
    warnings: list[str],
) -> str:
    lines = ["dry-run: 파일은 수정하지 않았습니다." if dry_run else "적용 완료: 변경 내용을 파일에 썼습니다."]
    lines.append(f"- ini: {ini_path}" + ("" if ini_changed else " (변경 없음)"))
    for old, new in plan.moves:
        lines.append(f"- 경로 이동: {old} -> {new}")
    if base_change:
        lines.append(f"- base_directory: {base_change[0] or '(없음)'} -> {base_change[1]}")
    if game_change:
        lines.append(f"- gamePath: {game_change[0] or '(없음)'} -> {game_change[1]}")
    if exe.added:
        lines.append(f"- auto-add: {', '.join(exe.added)}")
    if exe.not_found:
        lines.append(f"- not found: {', '.join(exe.not_found)}")
    if external:
        lines.append(f"- 외부 툴 설정: {len(external)}개 파일")
    if missing:
        lines.append(f"- 실행 파일 없음: {', '.join(e.title or str(e.index) for e in missing)}")
    for w in warnings:
        lines.append(f"- warn: {w}")
    return "\n".join(lines)


def patch_modorganizer_ini(
    *,
    ini_path: Path,
    instance_root: Path | None,
    game_path: Path | None,
    tool_root: Path | None,
    options: PatchOptions,
    confirmed: PatchReport | None = None,
    before_write: Callable[[], None] | None = None,
) -> PatchReport:
    """confirmed를 주면 그 검사 결과와 똑같은 내용일 때만 쓰고, 다르면 PlanChangedError를 낸다.

    before_write는 첫 파일을 쓰기 바로 전에 부른다. 여기서 예외를 내면 아무것도 쓰지 않는다.
    """
    if not ini_path.exists():
        return PatchReport(ok=False, changed=False, summary=f"INI not found: {ini_path}", diff="")

    original_text, newline = _read_text_preserve(ini_path)
    ini = _Ini(original_text, newline)

    old_base_raw, _ = ini.get("Settings", "base_directory")
    old_base_dir = qtini.unescape_string(old_base_raw) if old_base_raw is not None else None
    old_game_raw, _ = ini.get("General", "gamePath")
    old_game = None
    if old_game_raw:
        old_game = _parse_bytearray_path(old_game_raw) or qtini.unescape_string(old_game_raw)

    edition = options.edition
    if edition not in ("sse", "vr", "le"):
        game_name, _ = ini.get("General", "gameName")
        edition = edition_from_game_name(qtini.unescape_string(game_name or ""))

    if instance_root is None:
        instance_root, err = _resolve_instance_root(ini_path, old_base_dir)
        if instance_root is None:
            return PatchReport(ok=False, changed=False, summary=err or "instance root not found", diff="")

    plan = _build_plan(
        ini,
        ini_path=ini_path,
        instance_root=instance_root,
        game_path=game_path,
        tool_root=tool_root,
        edition=edition,
        old_base_dir=old_base_dir,
        old_game=old_game,
        original_root=options.original_root,
    )
    warnings = list(plan.warnings)

    # base_directory: 포터블이고 INI 폴더가 곧 인스턴스이며 원래 키가 없으면 굳이 추가하지 않는다.
    base_change: tuple[str, str] | None = None
    new_base_dir = to_posix(plan.instance_root)
    usable_old_base = old_base_dir is None or "%" not in old_base_dir
    should_set_base = bool(old_base_dir) or not same_path_text(new_base_dir, to_posix(ini_path.parent))
    if should_set_base and usable_old_base and not (old_base_dir and same_path_text(old_base_dir, new_base_dir)):
        if ini.set("Settings", "base_directory", qtini.escape_string(new_base_dir)):
            base_change = (old_base_dir or "", new_base_dir)

    game_change: tuple[str, str] | None = None
    if plan.game_path and not (old_game and same_path_text(old_game, to_posix(plan.game_path))):
        if ini.set("General", "gamePath", _to_bytearray_path(plan.game_path)):
            game_change = (old_game or "", to_posix(plan.game_path))

    exe = _patch_custom_executables(ini, plan, options)

    # [recentDirectories], [Settings] *_directory, [Plugins]: 경로 치환만
    other_changes = 0
    for section, key_filter in (
        ("recentDirectories", lambda k: k.endswith("\\directory")),
        ("Settings", lambda k: k in _INSTANCE_DIR_KEYS),
        ("Plugins", lambda k: True),
    ):
        for line, key, value in list(ini.items(section)):
            if not key_filter(key):
                continue
            new_value = _replace_paths(value, plan)
            if new_value != value:
                ini.set_line(line, key, new_value)
                other_changes += 1

    new_text = ini.text()
    ini_changed = new_text != original_text
    external = _plan_external(ini, plan) if options.external_configs else []
    if options.original_root and not any(mentions_path(text, options.original_root) for text in plan.texts):
        plan.warnings.append(f"원본으로 고른 폴더를 가리키는 경로가 없습니다: {to_posix(options.original_root)}")
    targets = ([ini_path] if ini_changed else []) + [change.path for change in external]
    unwritable = [path for path in targets if not is_writable(path)]
    kept_packs = [w.removeprefix(_KEPT_PACK) for w in plan.warnings if w.startswith(_KEPT_PACK)]
    unsolved = [w for w in plan.warnings if w != _NO_GAME and not w.startswith(_KEPT_PACK)]
    plan.warnings.extend(f"쓰기 권한이 없는 파일이 있어 이대로는 적용할 수 없습니다: {path}" for path in unwritable)
    warnings = list(plan.warnings)
    missing, unchecked = _missing_binaries(ini)

    report_fields = dict(
        warnings=tuple(warnings),
        added=tuple(exe.added),
        not_found=tuple(exe.not_found),
        root_moves=tuple(plan.moves),
        missing_binaries=tuple(missing),
        external=tuple(external),
        original_candidates=tuple(sorted(plan.origin.unsure)),
        fixed=tuple(exe.fixed),
        fixed_values=tuple(exe.fixed_values),
        unchecked=tuple(unchecked),
        kept_packs=tuple(kept_packs),
        unsolved=tuple(unsolved),
        base_change=base_change,
        game_change=game_change,
        other_changes=other_changes,
        executable_count=len(_custom_entries(ini)),
        game_found=plan.game_path is not None,
        unwritable=tuple(unwritable),
    )

    if not ini_changed and not external:
        doubtful = missing or unchecked or unsolved or plan.origin.unsure or plan.game_path is None
        reason = "자동으로 고칠 수 있는 경로가 없습니다." if doubtful else "경로가 이미 올바릅니다."
        lines = [f"변경 없음: {reason}"]
        if missing:
            lines.append(f"- 실행 파일 없음: {', '.join(e.title or str(e.index) for e in missing)}")
        lines.extend(f"- warn: {w}" for w in warnings)
        return PatchReport(ok=True, changed=False, summary="\n".join(lines), diff="", **report_fields)

    diff = ""
    if ini_changed:
        diff = "".join(
            difflib.unified_diff(
                original_text.splitlines(True), new_text.splitlines(True), fromfile=str(ini_path), tofile=str(ini_path)
            )
        )

    summary = _format_summary(
        dry_run=options.dry_run,
        ini_path=ini_path,
        ini_changed=ini_changed,
        plan=plan,
        base_change=base_change,
        game_change=game_change,
        exe=exe,
        external=external,
        missing=missing,
        warnings=warnings,
    )
    if options.dry_run:
        return PatchReport(ok=True, changed=True, summary=summary, diff=diff, **report_fields)

    before, after = (text.encode("utf-8", errors="surrogateescape") for text in (original_text, new_text))
    if confirmed is not None and (
        (diff, tuple(external)) != (confirmed.diff, confirmed.external) or ini_path.read_bytes() != before
    ):
        raise PlanChangedError("확인하는 사이에 파일이 바뀌었습니다.")
    if before_write is not None:
        before_write()

    # INI를 마지막에 쓰고, 하나라도 못 쓰면 이미 쓴 것도 되돌린다. 일부만 새 위치를 가리키면
    # 다시 적용할 때 남은 옛 경로가 원본인지 다른 모드팩인지 구분할 수 없다.
    backups: list[Path] = []
    written: list[WrittenFile] = []
    write_errors: list[str] = []
    for change in external:
        try:
            bak = write_change(change, backup=options.backup)
        except OSError as e:
            write_errors.append(f"툴 설정 파일을 쓰지 못함: {change.path} ({e})")
            continue
        written.append(WrittenFile(change.path, change.old_bytes, change.new_bytes))
        if bak:
            backups.append(bak)

    def failed(lines: list[str], errors: list[str]) -> PatchReport:
        left: list[WrittenFile] = []
        for file in written:
            try:
                write_file(file.path, file.before)
            except OSError as e:
                errors.append(f"이미 고친 툴 설정 파일을 되돌리지 못함: {file.path} ({e})")
                left.append(file)
        report_fields["external"] = tuple(c for c in external if any(c.path == file.path for file in left))
        report_fields["warnings"] = tuple(warnings) + tuple(errors)
        lines += [f"- warn: {w}" for w in errors]
        if left:
            lines.append(f"- 이미 고친 툴 설정 파일: {len(left)}개")
        return PatchReport(
            ok=False,
            changed=bool(left),
            summary="\n".join(lines),
            diff=diff,
            backups=tuple(backups),
            files=tuple(left),
            **report_fields,
        )

    if write_errors:
        return failed(
            [
                "쓰지 못한 툴 설정 파일이 있어 ModOrganizer.ini와 다른 툴 설정도 고치지 않았습니다.",
                "그 파일을 쓰는 프로그램을 닫거나 읽기 전용을 풀고 다시 적용하면 고칩니다.",
                "툴 설정 파일 고치기를 끄면 INI만 고칩니다.",
            ],
            write_errors,
        )

    if ini_changed:
        try:
            if ini_path.read_bytes() != before:
                raise OSError("고치는 사이에 다른 프로그램이 바꿨습니다")
            if options.backup:
                backups.append(write_backup(ini_path, before))
            write_file(ini_path, after)
            written.append(WrittenFile(ini_path, before, after))
        except OSError as e:
            return failed([f"ModOrganizer.ini를 쓰지 못했습니다(파일은 그대로입니다): {e}"], [])

    return PatchReport(
        ok=True, changed=True, summary=summary, diff=diff, backups=tuple(backups), files=tuple(written), **report_fields
    )
