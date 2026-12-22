"""옛 절대 경로들로부터 '모드팩이 어디서 어디로 옮겨졌는지'를 추론한다.

예: `D:/TAKEALOOK/mods/SKSE/Root/skse64_loader.exe`에서 뒷부분 `mods/SKSE/Root/skse64_loader.exe`가
새 모드팩 폴더 `G:/TAKEALOOK` 아래에 실제로 있으면, 옛 루트는 `D:/TAKEALOOK`로 본다.

INI에 base_directory가 없거나(포터블), INI는 이미 고쳤지만 외부 툴 설정에 옛 경로가 남은 경우에도
같은 방식으로 옛 루트를 찾을 수 있다.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .paths import is_under, join_segments, mentions_path, split_segments, to_posix


# 어느 모드팩에나 있는 흔한 폴더 이름은 '같은 폴더'라는 근거가 되지 못한다.
_GENERIC_NAMES = frozenset(
    {"tools", "tool", "mods", "data", "game", "stock game", "stockgame", "game root", "gameroot",
     "profiles", "downloads", "overwrite", "mo2", "modorganizer", "skyrim special edition"}
)


def _distinct_name(name: str) -> str | None:
    low = name.lower()
    return None if low in _GENERIC_NAMES else low


def _exists(path: str) -> bool:
    try:
        return Path(path).exists()
    except OSError:
        return False


@dataclass(frozen=True)
class RootMove:
    old_root: str  # posix 표기
    new_root: Path
    votes: int
    paths: tuple[str, ...] = ()  # 표를 준 옛 경로들

    @property
    def pair(self) -> tuple[str, str]:
        return self.old_root, to_posix(self.new_root)

    def is_gone(self) -> bool:
        """옛 위치가 비었는지. 폴더가 남아 있어도 적혀 있던 파일이 하나도 없으면 옮겨 간 것이다."""
        return not _exists(self.old_root) or (bool(self.paths) and not any(_exists(p) for p in self.paths))


class _ExistsCache:
    def __init__(self) -> None:
        self._cache: dict[str, tuple[bool, bool]] = {}

    def check(self, path: Path) -> tuple[bool, bool]:
        """(경로가 존재, 부모 폴더가 존재)."""
        key = str(path).lower()
        if key not in self._cache:
            try:
                exists = path.exists()
                parent_exists = exists or path.parent.is_dir()
            except OSError:
                exists = parent_exists = False
            self._cache[key] = (exists, parent_exists)
        return self._cache[key]


def infer_root_moves(
    old_paths: list[str], anchors: list[Path], *, min_votes: int = 2, require_name_match: bool = False
) -> list[RootMove]:
    """옛 경로 목록과 새 기준 폴더(anchors)로 '옛 루트 -> 새 기준 폴더' 이동을 추론한다.

    각 옛 경로에 대해, 앞부분(옛 루트)을 떼어 낸 뒷부분이 기준 폴더 아래에 있으면 한 표를 준다.
    - 뒷부분 전체가 존재하면 강한 증거(단, 뒷부분이 한 구간이면 폴더 이름이 같을 때만)
    - 부모 폴더만 존재하면 약한 증거(옛 루트와 기준 폴더의 이름이 같을 때만)
    폴더 이름이 같으면 한 표로도 채택하고, 다르면 min_votes 이상일 때만 채택한다.
    '이름이 같다'는 tools/mods 같은 흔한 이름이 아닐 때만 인정한다.
    require_name_match=True면 이름이 같은 경우만 채택한다(다른 모드팩 경로가 섞일 수 있는 외부 설정 파일용).
    """
    anchors = [a for a in anchors if a is not None and len(split_segments(to_posix(a))) >= 2]
    if not anchors:
        return []

    cache = _ExistsCache()
    votes: dict[tuple[str, int], list[str]] = defaultdict(list)
    display: dict[str, str] = {}

    unique_paths: dict[str, str] = {}
    for p in old_paths:
        segs = split_segments(p)
        if len(segs) >= 2:
            unique_paths.setdefault(join_segments(segs).lower(), join_segments(segs))

    for path in unique_paths.values():
        segs = split_segments(path)
        for ai, anchor in enumerate(anchors):
            anchor_posix = to_posix(anchor)
            if is_under(path, anchor_posix):
                continue  # 이미 새 위치를 가리킨다
            anchor_name = _distinct_name(split_segments(anchor_posix)[-1])
            # 옛 루트는 최소 '드라이브 + 폴더 1개'. 뒷부분이 긴 것(앞부분이 짧은 것)부터 시도한다.
            for k in range(2, len(segs)):
                prefix, suffix = segs[:k], segs[k:]
                name_match = anchor_name is not None and _distinct_name(prefix[-1]) == anchor_name
                exists, parent_exists = cache.check(anchor.joinpath(*suffix))
                strong = exists and (len(suffix) >= 2 or name_match)
                weak = parent_exists and name_match
                if strong or weak:
                    key = join_segments(prefix).lower()
                    display.setdefault(key, join_segments(prefix))
                    votes[(key, ai)].append(path)
                    break

    best: dict[str, tuple[int, int]] = {}
    for (key, ai), voters in votes.items():
        n = len(voters)
        if key not in best or n > best[key][1]:
            best[key] = (ai, n)

    moves: list[RootMove] = []
    for key, (ai, n) in best.items():
        anchor = anchors[ai]
        anchor_name = _distinct_name(split_segments(to_posix(anchor))[-1])
        name_match = anchor_name is not None and _distinct_name(split_segments(key)[-1]) == anchor_name
        if name_match or (n >= min_votes and not require_name_match):
            moves.append(RootMove(display[key], anchor, votes=n, paths=tuple(votes[(key, ai)])))
    moves.sort(key=lambda m: (-m.votes, m.old_root))
    return moves


def looks_like_pack_dir(path: Path) -> bool:
    try:
        return path.is_dir() and (
            (path / "mods").is_dir()
            or (path / "profiles").is_dir()
            or (path / "ModOrganizer.ini").is_file()
            or (path / "ModOrganizer.exe").is_file()
        )
    except OSError:
        return False


_BINARY_RE = re.compile(r"^\d+\\binary=(.+?)\r?$", re.MULTILINE)


def _binaries(ini_text: str) -> set[str]:
    return {value.lower() for value in _BINARY_RE.findall(ini_text)}


def _same_move(a: tuple[str, str], b: tuple[str, str]) -> bool:
    """두 이동이 같은 이동의 바깥과 안쪽인지. 예: D:/Old -> E:/New 와 D:/Old/Stock Game -> E:/New/Stock Game."""
    (old, new), (inner_old, inner_new) = sorted((a, b), key=lambda m: len(split_segments(m[0])))
    if not (is_under(inner_old, old) and is_under(inner_new, new)):
        return False
    old_tail = split_segments(inner_old)[len(split_segments(old)) :]
    new_tail = split_segments(inner_new)[len(split_segments(new)) :]
    return [s.lower() for s in old_tail] == [s.lower() for s in new_tail]


@dataclass
class Origin:
    """이 모드팩을 어디에서 옮겨 왔고, 디스크에 있는 어느 모드팩이 남의 것인지에 대한 판정.

    같은 툴을 쓰는 모드팩끼리는 상대 경로가 같아서, 뒷부분이 새 모드팩에 있다는 것만으로는 원본과 다른 모드팩을
    구분할 수 없다. INI와 툴 설정이 서로 다른 결론을 내지 않도록 판정은 여기에만 둔다.
    """

    instance_root: Path
    tool_root: Path | None = None
    ini_text: str = ""  # 고치기 전 INI
    moves: list[tuple[str, str]] = field(default_factory=list)  # 이 모드팩의 이동이라는 근거가 있는 것
    settled: bool = False  # 옛 위치를 이미 알거나 이미 판정했으므로 더 추측하지 않는다
    other_packs: set[str] = field(default_factory=set)

    def judge(self, found: list[RootMove], nearby: list[RootMove], texts: Iterable[str]) -> None:
        """추론한 옛 루트에서 다른 모드팩을 골라 other_packs에 넣는다.

        found는 채택할 만큼 표를 얻은 루트, nearby는 표가 모자란 것까지 모두 담은 후보다.
        원본으로 보는 것은 이미 아는 이동(base_directory, 없으면 gamePath)과 맞는 루트다. 그런 이동을 모르면
        이 INI의 실행 항목을 모두 가진 INI가 있는 모드팩, 그것도 없으면 디스크에 하나뿐인 후보를 원본으로 본다.
        다음은 원본이 따로 있거나 이미 고친 뒤라는 뜻이라, 후보가 하나뿐이어도 추측하지 않는다.
        - 사라진 옛 루트가 함께 나왔다(옮긴 모드팩이다)
        - 고치기 전 글(texts)에 이미 새 위치가 적혀 있다
        """
        packs = [m for m in nearby if m.old_root not in self.other_packs and looks_like_pack_dir(Path(m.old_root))]
        gone = any(m.new_root != self.tool_root and m.is_gone() for m in nearby)
        found = [m for m in found if m.old_root not in self.other_packs]
        own = self._matching(found, self.moves)
        if not own and not self.settled:
            likely = [m for m in packs if self._is_copied_from(m.old_root)]
            if not likely and not gone:
                new_roots = {to_posix(m.new_root) for m in packs}
                if not any(mentions_path(text, root) for text in texts for root in new_roots):
                    likely = packs
            if likely:
                guess = self._matching(found, [likely[0].pair])
                own = guess if all(m in guess for m in likely) else []
        self.moves += [m.pair for m in own if m.pair not in self.moves]
        self.settled = self.settled or gone or bool(packs)

        mine = self._matching(packs, self.moves)
        self.other_packs.update(m.old_root for m in packs if m not in mine)

    def _is_copied_from(self, pack: str) -> bool:
        """이 INI의 실행 항목이 그 모드팩의 INI에도 모두 있는지. 복사만 하고 고치지 않은 INI라면 그렇다."""
        mine = _binaries(self.ini_text)
        try:
            text = (Path(pack) / "ModOrganizer.ini").read_bytes().decode("utf-8", errors="surrogateescape")
        except OSError:
            return False
        return bool(mine) and mine <= _binaries(text)

    @staticmethod
    def _matching(candidates: list[RootMove], known: list[tuple[str, str]]) -> list[RootMove]:
        """known의 이동과 맞는 후보. 그 후보와 맞는 후보도 이어서 고른다."""
        picked: list[RootMove] = []
        moves = list(known)
        while True:
            more = [m for m in candidates if m not in picked and any(_same_move(m.pair, k) for k in moves)]
            if not more:
                return picked
            picked += more
            moves += [m.pair for m in more]

    def is_other(self, path: str) -> bool:
        """path를 감싸는 가장 가까운 모드팩이 다른 모드팩인지."""

        def depth(roots: Iterable[str]) -> int:
            return max((len(split_segments(r)) for r in roots if is_under(path, r)), default=0)

        own = [to_posix(self.instance_root), *(root for move in self.moves for root in move)]
        return depth(self.other_packs) > depth(own)
