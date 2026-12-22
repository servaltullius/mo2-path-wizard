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

from .paths import continues_path, is_under, join_segments, mentions_path, split_segments, to_posix


# 어느 모드팩에나 있는 흔한 폴더 이름은 '같은 폴더'라는 근거가 되지 못한다.
_GENERIC_NAMES = frozenset(
    {"tools", "tool", "mods", "data", "game", "stock game", "stockgame", "game root", "gameroot",
     "profiles", "downloads", "overwrite", "mo2", "modorganizer", "skyrim special edition"}
)


# 모드팩 폴더 바로 아래에 MO2를 따로 두는 구성에서 쓰는 이름
_MO2_SUBDIRS = ("MO2", "ModOrganizer", "ModOrganizer2", "Mod Organizer", "Mod Organizer 2")


def _distinct_name(name: str) -> str | None:
    low = name.lower()
    return None if low in _GENERIC_NAMES else low


def _exists(path: str) -> bool:
    try:
        return Path(path).exists()
    except OSError:
        return False


def _is_file(path: str) -> bool:
    try:
        return Path(path).is_file()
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

    def new_path(self, old_path: str) -> str:
        return join_segments([to_posix(self.new_root), *split_segments(old_path)[len(split_segments(self.old_root)) :]])

    def is_gone(self) -> bool:
        """옛 위치가 비었는지. 폴더가 남아 있어도 적혀 있던 파일이 하나도 없으면 옮겨 간 것이다."""
        if not _exists(self.old_root):
            return True
        files = [p for p in self.paths if _is_file(self.new_path(p))] or self.paths
        return bool(files) and not any(_exists(p) for p in files)

    def left_behind(self, old_paths: Iterable[str]) -> list[str]:
        """옛 폴더에 일부러 남겨 둔 경로. 옛 자리에는 아직 있고 새 자리에는 없다."""
        return [
            p
            for p in dict.fromkeys(old_paths)
            if is_under(p, self.old_root) and _exists(p) and not _exists(self.new_path(p))
        ]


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
    한 자리에서 나온 여러 후보(find_absolute_paths 참고)는 한 표로 센다.
    require_name_match=True면 이름이 같은 경우만 채택한다(다른 모드팩 경로가 섞일 수 있는 외부 설정 파일용).
    """
    anchors = [a for a in anchors if a is not None and len(split_segments(to_posix(a))) >= 2]
    if not anchors:
        return []

    cache = _ExistsCache()
    votes: dict[tuple[str, int], list[str]] = defaultdict(list)
    display: dict[str, str] = {}

    unique_paths: dict[str, tuple[str, int]] = {}
    place = 0
    previous = ""
    for p in old_paths:
        if not previous or not continues_path(p, previous):
            place += 1
        previous = p
        segs = split_segments(p)
        if len(segs) >= 2:
            unique_paths.setdefault(join_segments(segs).lower(), (join_segments(segs), place))

    places: dict[tuple[str, int], set[int]] = defaultdict(set)
    for path, place in unique_paths.values():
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
                    places[(key, ai)].add(place)
                    break

    best: dict[str, tuple[int, int]] = {}
    for (key, ai), voted in places.items():
        n = len(voted)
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


def _is_mo2_dir(path: Path) -> bool:
    """MO2 모드팩이 확실한 폴더인지. zEdit처럼 profiles 폴더만 있는 툴과 구분한다."""
    try:
        return (
            any((path / name).is_file() for name in ("ModOrganizer.exe", "ModOrganizer.ini"))
            or ((path / "mods").is_dir() and (path / "profiles").is_dir())
            or any((path / name / "ModOrganizer.exe").is_file() for name in _MO2_SUBDIRS)
        )
    except OSError:
        return False


def packs_on_disk(old_paths: Iterable[str], anchors: list[Path]) -> list[RootMove]:
    """옛 경로의 파일이 실제로 들어 있는 다른 폴더의 모드팩. 기준 폴더마다 하나씩, 그리로 옮겨 온 경우의 이동으로 낸다.

    새 모드팩(anchors의 첫 폴더) 안의 폴더와 그것을 감싸는 폴더는 다른 모드팩이 아니다.
    """
    here = to_posix(anchors[0])
    is_pack: dict[str, bool] = {}
    inside: dict[str, list[str]] = defaultdict(list)
    for path in dict.fromkeys(old_paths):
        if is_under(path, here) or not _exists(path):
            continue
        segs = split_segments(path)
        for k in range(len(segs), 1, -1):
            root = join_segments(segs[:k])
            if root not in is_pack:
                is_pack[root] = not is_under(here, root) and _is_mo2_dir(Path(root))
            if is_pack[root]:
                inside[root].append(path)
                break
    return [RootMove(root, a, votes=0, paths=tuple(paths)) for root, paths in inside.items() for a in anchors]


_BINARY_RE = re.compile(r"^\d+\\binary=(.+?)\r?$", re.MULTILINE)


def _binaries(ini_text: str) -> set[str]:
    return {value.lower() for value in _BINARY_RE.findall(ini_text)}


def _pack_binaries(pack: str) -> set[str] | None:
    """모드팩 폴더에 있는 INI의 실행 항목들. INI를 읽을 수 없으면 None."""
    try:
        text = (Path(pack) / "ModOrganizer.ini").read_bytes().decode("utf-8", errors="surrogateescape")
    except OSError:
        return None
    return _binaries(text)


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
    game_move: tuple[str, str] | None = None  # gamePath의 이동. 다른 모드팩의 게임 폴더일 수도 있어 약한 근거다
    moves: list[tuple[str, str]] = field(default_factory=list)  # 이 모드팩의 이동이라는 근거가 있는 것
    known: bool = False  # 옛 위치를 확실히 안다
    settled: bool = False  # 이미 판정했으므로 더 추측하지 않는다
    other_packs: set[str] = field(default_factory=set)
    unsure: set[str] = field(default_factory=set)  # 옮기지 않았지만 원래 폴더일 수도 있어 사용자에게 물을 것

    def judge(
        self, found: list[RootMove], nearby: list[RootMove], on_disk: list[RootMove], texts: Iterable[str]
    ) -> list[RootMove]:
        """추론한 옛 루트에서 다른 모드팩을 골라 other_packs에 넣고, 나머지를 돌려준다.

        found는 채택할 만큼 표를 얻은 루트, nearby는 표가 모자란 것까지 모두 담은 후보, on_disk는 packs_on_disk다.
        원본은 다음 순서로 알아본다.
        1. 이미 아는 이동(사용자가 고른 폴더, base_directory)과 맞는 루트
        2. 이 INI의 실행 항목을 모두 가진 INI가 있는 모드팩
        3. gamePath의 이동과 맞는 모드팩. 단, 이와 맞지 않는 사라진 옛 루트가 있거나, 후보가 더 있는데 이 모드팩의
           INI가 그 후보들의 항목을 하나도 모르면 남의 게임 폴더일 수 있으므로 근거로 쓰지 않는다.
        4. 디스크에 하나뿐인 후보. 단, 사라진 옛 루트가 있거나(옮긴 모드팩이다) 고치기 전 글(texts)에 이미 새 위치가
           적혀 있으면(이미 고쳤다) 추측하지 않는다.
        """
        packs = [m for m in nearby if m.old_root not in self.other_packs and looks_like_pack_dir(Path(m.old_root))]
        gone = [m for m in nearby if m.new_root != self.tool_root and m.is_gone()]
        found = [m for m in found if m.old_root not in self.other_packs]
        if self.game_move:
            # 표가 모자라도 gamePath가 같은 이동을 가리키고 옛 폴더가 사라졌으면 근거가 충분하다.
            found += [m for m in self._matching(gone, [self.game_move]) if m not in found]
        own = self._matching(found, self.moves)
        undecided = not self.settled
        if not own and undecided:
            likely = [m for m in packs if self._is_copied_from(m.old_root)]
            if not likely and self.game_move:
                same_game = self._matching(nearby, [self.game_move])
                hosts = [m for m in packs if m in same_game]
                rivals = [m.old_root for m in packs if m not in same_game]
                if all(m in same_game for m in gone) and all(self._may_know(m.old_root, rivals) for m in hosts):
                    likely = hosts
            if not likely and not gone:
                new_roots = {to_posix(m.new_root) for m in packs}
                if not any(mentions_path(text, root) for text in texts for root in new_roots):
                    likely = packs
            if likely:
                guess = self._matching(found, [likely[0].pair])
                own = guess if all(m in guess for m in likely) else []
        self.moves += [m.pair for m in own if m.pair not in self.moves]
        self.settled = self.settled or bool(gone or packs)

        mine = self._matching(packs, self.moves)
        others = {m.old_root for m in packs if m not in mine}
        self.known = self.known or bool(mine)

        # 새 모드팩에 없는 파일만 가리켜서 표를 얻지 못한 모드팩도 남의 것이면 지킨다.
        judged = {m.old_root for m in nearby} | {m.old_root for m in self._matching(on_disk, self.moves)}
        unvoted = [m for m in on_disk if not any(is_under(old, m.old_root) for old in (*judged, *(o for o, _ in self.moves)))]
        if not self.known:
            self.unsure |= others | {m.old_root for m in unvoted if any(_exists(m.new_path(p)) for p in m.paths)}
        self.other_packs |= others | {m.old_root for m in unvoted}
        in_use = any(mentions_path(text, m.new_root) for text in texts for m in gone)
        if undecided and not self.known and not in_use and not any(m in found for m in gone):
            # 옛 위치로 보이는 사라진 폴더가 있지만 근거가 경로 하나뿐이다. 이미 새 위치를 쓰는 INI의 묵은 항목이면 묻지 않는다.
            self.unsure |= {m.old_root for m in gone}
        # 폴더째 사라진 옛 루트는 지킬 것이 없다. 다른 모드팩 폴더 안에 있었더라도 이 모드팩의 옛 위치다.
        return [m for m in found if m.old_root not in self.other_packs and not (self.is_other(m.old_root) and _exists(m.old_root))]

    def _is_copied_from(self, pack: str) -> bool:
        """이 INI의 실행 항목이 그 모드팩의 INI에도 모두 있는지. 복사만 하고 고치지 않은 INI라면 그렇다."""
        mine = _binaries(self.ini_text)
        theirs = _pack_binaries(pack)
        return bool(mine) and theirs is not None and mine <= theirs

    def _may_know(self, pack: str, rivals: list[str]) -> bool:
        """그 모드팩의 INI에 이 INI가 가리키는 rivals의 항목이 있는지. 후보가 더 없거나 INI가 없으면 따질 것이 없다."""
        theirs = _pack_binaries(pack)
        if not rivals or theirs is None:
            return True
        return any(
            mentions_path(b, rival) and not (is_under(pack, rival) and mentions_path(b, pack))  # 바깥 폴더가 rival이면 자기 항목은 뺀다
            for b in theirs & _binaries(self.ini_text)
            for rival in rivals
        )

    def fits(self, move: RootMove) -> bool:
        """이미 아는 이동의 바깥이나 안쪽인지."""
        return bool(self._matching([move], self.moves))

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
