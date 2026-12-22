"""사용자가 고른 곳에서 모드팩 폴더를 찾는다. 찾지 못하면 무엇을 해야 하는지 알려 준다."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from os.path import exists, isdir, isfile  # Path.is_file() 등과 달리 권한이 없는 폴더에서 오류를 내지 않는다
from pathlib import Path

from .discovery import base_directory, linked_instance, walk_dirs
from .paths import split_segments

_INI = "ModOrganizer.ini"
_EXE = "ModOrganizer.exe"
_MODS = ("mods", "profiles")
_GAMES = ("Stock Game", "StockGame", "Game Root", "GameRoot")
# 모드팩을 둘 리 없고 폴더가 아주 많은 곳
_NOT_SEARCHED = {
    "$recycle.bin", "$windows.~bt", "appdata", "node_modules", "perflogs", "program files", "program files (x86)",
    "programdata", "recovery", "system volume information", "windows", "windows.old", "windowsapps", "wpsystem",
}  # fmt: skip


@dataclass(frozen=True)
class PackSearch:
    """root(찾음), choices(여럿이라 골라야 함), problem(못 찾음) 가운데 하나만 채워진다."""

    root: Path | None = None
    ini: Path | None = None  # root의 ModOrganizer.ini
    choices: tuple[Path, ...] = ()
    problem: str = ""
    folder: Path | None = None  # problem일 때 찾아본 폴더
    advice: tuple[str, ...] = ()  # problem일 때 할 일


def find_pack(chosen: str | Path) -> PackSearch:
    """고른 폴더, 그 위쪽, 그 아래 순서로 ModOrganizer.ini가 있는 모드팩을 찾는다."""
    text = str(chosen).strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'" and not exists(text):
        text = text[1:-1].strip()  # 따옴표로 감싸 붙여 넣은 경로
    if not text:
        return PackSearch(problem="모드팩 폴더를 골라 주세요", advice=(f"{_EXE}가 있는 폴더를 고르면 됩니다.",))
    path = Path(os.path.abspath(Path(text).expanduser()))
    if not exists(path):
        return PackSearch(
            problem="폴더를 찾을 수 없습니다",
            folder=path,
            advice=("이름이 바뀌었거나 드라이브가 연결되지 않았을 수 있습니다. 다시 골라 주세요.",),
        )
    folder = path if isdir(path) else path.parent

    above = pack_above(folder)
    if above is not None:
        return PackSearch(*above)
    below = _packs_below(folder)
    if len(below) == 1:
        return PackSearch(*next(iter(below.items())))
    if below:
        return PackSearch(choices=tuple(below))

    if isfile(folder / _EXE):
        return PackSearch(
            problem=f"MO2는 있지만 설정 파일({_INI})이 없습니다",
            folder=folder,
            advice=(
                "MO2를 아직 켠 적이 없으면 한 번 실행해서 설정을 마친 뒤 다시 검사해 주세요.",
                "MO2에서 인스턴스를 따로 만들었으면 그 인스턴스 폴더를 고르세요. "
                "보통 %LOCALAPPDATA%\\ModOrganizer 아래에 있습니다.",
            ),
        )
    return PackSearch(
        problem="이 폴더에서 MO2를 찾지 못했습니다",
        folder=folder,
        advice=(f"{_EXE}와 {_INI}가 있는 폴더를 골라 주세요.", "모드팩 안의 mods나 tools 폴더, 또는 바로 윗폴더를 골라도 찾을 수 있습니다."),
    )


def packs_in(folders: Iterable[Path], max_depth: int = 3) -> Iterator[tuple[Path, Path]]:
    """폴더들의 아래를 얕은 곳부터 훑어, 찾는 대로 (모드팩, INI)를 내놓는다."""
    found: set[Path] = set()
    level = list(folders)
    for depth in range(max_depth + 1):
        below: list[Path] = []
        for folder in level:
            if isfile(folder / _INI):
                # 드라이브 맨 위 등에 INI만 남아 있기도 하므로, 모드가 어디 있는지 알 수 있을 때만 모드팩이다.
                linked = folder != folder.parent and linked_instance(base_directory(folder / _INI))
                if _is_pack(folder) or linked:
                    root = pack_of(folder)
                    if root not in found:
                        found.add(root)
                        best = find_pack(root)  # 먼저 만난 INI가 백업일 수 있다
                        yield root, best.ini if best.root == root else folder / _INI
                    continue  # 모드팩 안쪽의 백업 등은 다른 모드팩이 아니다
            if depth < max_depth:
                below += [d for d in _child_dirs(folder) if d.name.lower() not in _NOT_SEARCHED]
        level = below


def _is_pack(folder: Path) -> bool:
    """INI만 있는 폴더는 모드팩이 아닐 수 있다. 드라이브 맨 위에 옛 INI가 남아 있기도 하다."""
    return isfile(folder / _INI) and any(exists(folder / name) for name in (_EXE, *_MODS))


def _has_any(folder: Path, names: tuple[str, ...]) -> bool:
    return any(isdir(folder / name) for name in names)


def pack_of(home: Path) -> Path:
    """INI가 있는 폴더가 속한 모드팩. MO2만 따로 둔 구성(Pack/MO2, Pack/mods)이면 그 윗폴더다."""
    if _has_any(home, _MODS):
        return home
    base = base_directory(home / _INI)
    linked = linked_instance(base)
    parents = [p for p in list(home.parents)[:2] if p != p.parent]  # 드라이브 맨 위는 모드팩이 아니다
    for parent in parents:
        if linked and not linked.is_relative_to(parent):
            return home  # 모드가 전혀 다른 곳에 있다
        if _has_any(parent, _MODS):
            return parent
        # 게임 폴더는 여러 모드팩이 함께 쓸 수 있다.
        if _has_any(parent, _GAMES) and not any(
            _is_pack(d) for d in _child_dirs(parent) if d != home and d not in home.parents
        ):
            return parent
    # 모드 폴더가 MO2 옆에 다른 이름으로 있는 구성(Pack/MO2, Pack/My Mods/mods)
    name = split_segments(base or "")[-1:]
    if name and parents and _has_any(parents[0] / name[0], _MODS):
        return parents[0]
    return home


def pack_above(folder: Path) -> tuple[Path, Path] | None:
    """folder 자신이나 그것을 감싸는 모드팩과 그 INI."""
    for current in (folder, *folder.parents):
        if _is_pack(current):
            return pack_of(current), current / _INI
        if current == current.parent or current.name.lower() == "mods":
            continue  # MO2가 바로 아래에 있을 수 없고, mods에는 폴더가 수천 개일 수 있다
        homes = [d for d in _child_dirs(current) if isfile(d / _INI) and pack_of(d) == current]
        if homes:
            return current, min(homes, key=_rank) / _INI
    return None


def _child_dirs(folder: Path) -> list[Path]:
    try:
        return [d for d in folder.iterdir() if isdir(d)]
    except OSError:
        return []


def _rank(home: Path) -> tuple[bool, int, str]:
    return not _is_pack(home), len(home.parts), str(home).lower()


def _packs_below(folder: Path) -> dict[Path, Path]:
    """{모드팩: INI}. 진짜 모드팩이 먼저다."""
    homes: list[Path] = []
    for dirpath, dirnames, filenames in walk_dirs(folder, max_depth=3):
        if any(f.lower() == _INI.lower() for f in filenames):
            homes.append(dirpath)
            if _is_pack(dirpath):
                dirnames.clear()  # 모드팩 안쪽의 백업 등은 다른 모드팩이 아니다
    # 모드를 다른 폴더에 둔 인스턴스는 INI만 있어서 백업과 구분되지 않으므로 보여 준다.
    # 다만 아래에 진짜 모드팩이 있으면 드라이브 맨 위 등에 남은 옛 INI다.
    real = [h for h in homes if _is_pack(h)]
    homes = real + [h for h in homes if h not in real and not any(h in r.parents for r in real)]

    packs: dict[Path, Path] = {}
    for home in sorted(homes, key=_rank):
        packs.setdefault(pack_of(home), home / _INI)
    return {root: ini for root, ini in packs.items() if not any(other in root.parents for other in packs)}
