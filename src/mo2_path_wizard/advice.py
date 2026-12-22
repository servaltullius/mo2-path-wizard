"""검사와 적용 결과를 처음 쓰는 사람도 알 수 있는 말로 옮긴다."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .patcher import PatchReport

Tone = Literal["plain", "fix", "good", "attention", "bad"]
TaskKind = Literal["original", "game", "unwritable", "missing", "unchecked", "other"]


@dataclass(frozen=True)
class Item:
    """펼쳐 보았을 때 나오는 한 줄. 바뀌는 값이 있으면 before와 after를 채운다."""

    name: str
    before: str = ""
    after: str = ""


@dataclass(frozen=True)
class Change:
    title: str
    summary: str
    items: tuple[Item, ...] = ()


@dataclass(frozen=True)
class Task:
    """자동으로 고칠 수 없어 사용자가 확인하거나 해야 할 일."""

    kind: TaskKind
    title: str
    text: str
    items: tuple[Item, ...] = ()


@dataclass(frozen=True)
class Verdict:
    tone: Tone
    headline: str
    text: str
    status: str  # 모드팩 목록에 쓰는 짧은 말
    action: str = ""  # 고칠 것이 있을 때 버튼에 쓸 말
    moved: tuple[str, str] | None = None  # (옮기기 전, 지금)
    changes: tuple[Change, ...] = ()
    tasks: tuple[Task, ...] = ()
    kept: tuple[str, ...] = ()  # 다른 모드팩으로 보고 그대로 둔 폴더


def windows_path(path: object) -> str:
    return str(path).replace("/", "\\")


def _ini_path(value: str) -> str:
    """INI에 적힌 그대로의 경로. INI에서는 역슬래시를 두 번 쓴다."""
    return windows_path(value.replace("\\\\", "\\"))


def names(values: Iterable[str], limit: int = 4) -> str:
    unique = list(dict.fromkeys(v for v in values if v))
    more = f" 외 {len(unique) - limit}개" if len(unique) > limit else ""
    return ", ".join(unique[:limit]) + more


_KEYS = {"workingDirectory": ": 작업 폴더", "arguments": ": 실행 인자"}


def _changed(name: str, before: str, after: str, *, key: str = "") -> Item:
    if key == "arguments":  # 경로가 아닌 글도 있으므로 INI의 이스케이프만 푼다
        before, after = (value.replace("\\\\", "\\").replace('\\"', '"') for value in (before, after))
    else:
        before, after = _ini_path(before), _ini_path(after)
    name += _KEYS.get(key, "")
    if before == after:  # 이름에 쉼표나 세미콜론이 든 폴더는 따옴표가 없으면 MO2가 중간까지만 읽는다
        return Item(f"{name} (따옴표가 없어 MO2가 잘못 읽던 값)", after=after)
    return Item(name, before, after)


def _changes(report: PatchReport, *, done: bool) -> tuple[Change, ...]:
    out: list[Change] = []
    if report.fixed:
        items = tuple(
            _changed(title, before, after, key=key)
            for title, values in zip(report.fixed, report.fixed_values)
            for key, before, after in values
        )
        out.append(Change(f"실행 항목 {len(report.fixed)}개", names(report.fixed), items))
    for title, change in (("게임 폴더", report.game_change), ("모드팩 폴더", report.base_change)):
        if change:
            item = _changed(title, *change)
            out.append(Change(title, item.after, (item,)))
    if report.other_changes:
        out.append(Change(f"MO2 설정 {report.other_changes}곳", "다운로드 폴더, 최근에 연 폴더 등"))
    if report.external:
        items = tuple(
            Item(f"{c.tool} ({c.count}줄)", after=windows_path(c.path))
            for c in report.external
        )
        out.append(Change(f"툴 설정 파일 {len(report.external)}개", names(c.tool for c in report.external), items))
    if report.added:
        title = f"실행 목록에 {'추가한' if done else '추가할'} 툴 {len(report.added)}개"
        out.append(Change(title, names(report.added), tuple(map(Item, report.added)) if len(report.added) > 4 else ()))
    return tuple(out)


def _tasks(report: PatchReport) -> tuple[Task, ...]:
    out: list[Task] = []
    if report.unwritable:
        out.append(
            Task(
                "unwritable",
                "쓸 수 없는 파일이 있습니다",
                "파일 속성에서 '읽기 전용'을 푼 뒤 다시 검사해 주세요. 그 전에는 고칠 수 없습니다.",
                tuple(Item(windows_path(p)) for p in report.unwritable),
            )
        )
    if report.original_candidates:
        out.append(
            Task(
                "original",
                "이 모드팩이 원래 있던 폴더인가요?",
                "아래 폴더를 가리키는 경로가 남아 있습니다. 옮기거나 복사하기 전의 폴더면 알려 주세요. "
                "다른 모드팩이면 그대로 두면 됩니다.",
                tuple(Item(windows_path(folder)) for folder in report.original_candidates),
            )
        )
    if not report.game_found:
        out.append(
            Task("game", "게임 폴더를 찾지 못했습니다", "SkyrimSE.exe 같은 게임 실행 파일이 든 폴더를 골라 주세요. 보통 Stock Game이라는 이름입니다.")
        )
    if report.missing_binaries:
        out.append(
            Task(
                "missing",
                f"실행 파일이 없는 항목 {len(report.missing_binaries)}개",
                "지운 툴이면 MO2의 실행 파일 목록에서 빼고, 다른 곳에 있으면 그 위치로 바꿔 주세요.",
                tuple(Item(e.title or f"{e.index}번 항목", after=_ini_path(e.binary)) for e in report.missing_binaries),
            )
        )
    if report.unchecked:
        out.append(
            Task(
                "unchecked",
                f"실행되는지 알 수 없는 항목 {len(report.unchecked)}개",
                "경로가 비어 있거나 상대 경로라 파일이 있는지 확인하지 못했습니다. MO2에서 실행해 보세요.",
                tuple(map(Item, report.unchecked)),
            )
        )
    out.extend(Task("other", "고치지 못한 것이 있습니다", text) for text in report.unsolved)
    return tuple(out)


def places(report: PatchReport) -> int:
    """옛 위치에서 새 위치로 고치는 곳의 수. 새로 추가하는 툴은 세지 않는다."""
    paths = len(report.fixed) + bool(report.game_change) + bool(report.base_change)
    return paths + report.other_changes + len(report.external)


def describe(report: PatchReport, *, done: bool = False) -> Verdict:
    """done이 False면 검사 결과, True면 고친 결과를 설명한다."""
    if not report.ok:
        lines = [line.removeprefix("- warn: ") for line in report.summary.splitlines()]
        headline = "고치지 못했습니다" if done else "검사하지 못했습니다"
        return Verdict("bad", headline, "\n".join(lines), "검사하지 못함")

    count, added, tasks = places(report), len(report.added), _tasks(report)
    moved = None
    if report.root_moves:
        old, new = min(report.root_moves, key=lambda move: len(move[0]))
        moved = windows_path(old), windows_path(new)
    candidates = set(report.original_candidates)
    shown = {
        "moved": moved,
        "changes": _changes(report, done=done),
        "tasks": tasks,
        "kept": tuple(windows_path(folder) for folder in report.kept_packs if folder not in candidates),
    }
    to_check = f"확인할 것 {len(tasks)}가지"
    if done and report.changed:
        headline = f"{count}곳을 고쳤습니다" if count else f"툴 {added}개를 추가했습니다"
        text = "MO2를 켜서 확인해 보세요." + (" 직접 확인할 것이 남아 있습니다." if tasks else "")
        return Verdict("good", headline, text, to_check if tasks else "정상", **shown)
    if count:
        headline = f"{count}곳이 옛 위치를 가리킵니다" if moved else f"고칠 곳이 {count}군데 있습니다"
        text = "오른쪽 내용을 확인하고 고치면 됩니다. 고친 뒤에도 되돌릴 수 있습니다."
        return Verdict("fix", headline, text, f"고칠 곳 {count}군데", f"{count}곳 고치기", **shown)

    can_add = f"툴 {added}개 추가하기" if added else ""
    if tasks:
        text = "자동으로 고칠 수 있는 경로는 없습니다. 오른쪽 내용을 확인해 주세요."
        return Verdict("attention", f"확인할 것이 {len(tasks)}가지 있습니다", text, to_check, can_add, **shown)
    if added:
        text = "경로는 고칠 것이 없습니다. 원하면 설치된 툴을 MO2의 실행 목록에 추가할 수 있습니다."
        return Verdict("good", "경로가 모두 올바릅니다", text, f"정상, 추가할 툴 {added}개", can_add, **shown)
    text = f"실행 항목 {report.executable_count}개의 실행 파일을 모두 찾았습니다."
    text = text if report.executable_count else "MO2에 등록된 실행 항목이 없습니다."
    return Verdict("good", "고칠 것이 없습니다", text, "정상", **shown)
