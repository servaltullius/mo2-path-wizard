"""검사와 적용 결과를 처음 쓰는 사람도 알 수 있는 말로 옮긴다."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .packs import PackSearch
from .patcher import PatchReport

Tone = Literal["plain", "fix", "good", "attention", "bad"]


@dataclass(frozen=True)
class Advice:
    tone: Tone
    headline: str
    lines: tuple[str, ...] = ()  # 무엇이 어떻게 되는지
    notes: tuple[str, ...] = ()  # 사용자가 확인하거나 해야 할 일


def _windows(path: str) -> str:
    return path.replace("/", "\\")


def _names(names: Iterable[str], limit: int = 3) -> str:
    unique = list(dict.fromkeys(n for n in names if n))
    more = f" 외 {len(unique) - limit}개" if len(unique) > limit else ""
    return ", ".join(unique[:limit]) + more


def change_lines(report: PatchReport) -> tuple[str, ...]:
    """고치는(또는 고친) 것을 종류별로 한 줄씩."""
    lines: list[str] = []
    if report.root_moves:
        old, new = min(report.root_moves, key=lambda move: len(move[0]))
        lines.append(f"옮긴 위치: {_windows(old)} → {_windows(new)}")
    if report.fixed:
        lines.append(f"실행 항목 {len(report.fixed)}개: {_names(report.fixed)}")
    if report.game_change:
        lines.append(f"게임 폴더: {_windows(report.game_change[1])}")
    if report.base_change:
        lines.append(f"모드팩 폴더: {_windows(report.base_change[1])}")
    if report.other_changes:
        lines.append(f"MO2 설정 {report.other_changes}곳(다운로드 폴더, 최근에 연 폴더 등)")
    if report.external:
        lines.append(f"툴 설정 파일 {len(report.external)}개: {_names(c.tool for c in report.external)}")
    if report.added:
        lines.append(f"실행 목록에 없던 툴 {len(report.added)}개 추가: {_names(report.added)}")
    return tuple(lines)


def _kept_lines(report: PatchReport) -> tuple[str, ...]:
    kept = [_windows(folder) for folder in report.kept_packs if folder not in report.original_candidates]
    return (f"다른 모드팩의 경로로 보여 그대로 둔 폴더: {_names(kept)}",) if kept else ()


def _remaining_notes(report: PatchReport) -> list[str]:
    """고친 뒤에도 남아서 사용자가 봐야 할 것."""
    notes: list[str] = []
    if report.original_candidates:
        folders = _names(_windows(folder) for folder in report.original_candidates)
        notes.append(
            f"이 모드팩을 복사하거나 옮기기 전의 폴더인지 알 수 없어 그대로 둔 경로가 있습니다: {folders}. "
            "맞으면 위의 '원래 폴더'에서 고르고, 다른 모드팩이면 그대로 두세요."
        )
    if not report.game_found:
        notes.append("게임 폴더(Stock Game)를 찾지 못했습니다. '세부 설정'의 'Stock Game 경로'에서 골라 주세요.")
    if report.missing_binaries:
        names = _names(e.title or f"{e.index}번 항목" for e in report.missing_binaries)
        notes.append(
            f"실행 파일을 찾지 못한 항목이 {len(report.missing_binaries)}개 있습니다: {names}. "
            "지운 툴이면 MO2의 실행 파일 목록에서 빼고, 다른 곳에 있으면 그 위치로 바꿔 주세요."
        )
    if report.unchecked:
        notes.append(
            f"실행 파일이 있는지 확인할 수 없는 항목이 {len(report.unchecked)}개 있습니다: {_names(report.unchecked)}. "
            "MO2에서 실행되는지 확인해 주세요."
        )
    notes.extend(report.unsolved)
    return notes


def describe_check(report: PatchReport, *, mo2_running: bool = False) -> Advice:
    if not report.ok:
        return Advice("bad", "검사하지 못했습니다", tuple(report.summary.splitlines()))
    notes = _remaining_notes(report)
    if not report.changed:
        if notes:
            return Advice("attention", "자동으로 고칠 수 있는 경로가 없습니다", _kept_lines(report), tuple(notes))
        found = f"등록된 실행 항목 {report.executable_count}개의 실행 파일을 모두 찾았습니다."
        found = found if report.executable_count else "MO2에 등록된 실행 항목이 없습니다."
        return Advice("good", "고칠 것이 없습니다", (found, *_kept_lines(report)))

    before = []
    if mo2_running:
        before.append("이 모드팩의 MO2가 켜져 있습니다. 적용하기 전에 MO2를 종료해 주세요.")
    if report.unwritable:
        names = _names(p.name for p in report.unwritable)
        before.append(
            f"쓸 수 없는 파일이 있어 이대로는 적용할 수 없습니다: {names}. "
            "파일 속성에서 '읽기 전용'을 푼 뒤 다시 검사해 주세요."
        )
    lines = change_lines(report)
    if report.added and len(lines) == 1:
        paths_are_fine = () if notes else ("경로는 고칠 것이 없습니다.",)
        headline, lines = "실행 목록에 추가할 툴을 찾았습니다", (*lines, *paths_are_fine)
    else:
        headline = "고칠 것을 찾았습니다"
    return Advice("fix", headline, (*lines, *_kept_lines(report)), tuple(before + notes))


def describe_applied(report: PatchReport) -> Advice:
    if not report.ok:
        lines = report.summary.splitlines()
        reasons = tuple(line.removeprefix("- warn: ") for line in lines if line.startswith("- warn: "))
        return Advice("bad", "적용하지 못했습니다", tuple(line for line in lines if not line.startswith("- warn: ")), reasons)
    if not report.changed:
        return describe_check(report)
    closing = "MO2를 켜서 확인해 보세요. 이 창을 닫기 전에는 '되돌리기'로 되돌릴 수 있습니다."
    lines = (*change_lines(report), *_kept_lines(report), closing)
    return Advice("good", "고쳤습니다", lines, tuple(_remaining_notes(report)))


def describe_search(search: PackSearch) -> Advice:
    """모드팩을 하나로 정하지 못했을 때."""
    if search.choices:
        return Advice(
            "attention", f"모드팩이 {len(search.choices)}개 있습니다", ("위의 '모드팩 고르기'에서 고칠 모드팩을 골라 주세요.",)
        )
    return Advice("attention", search.problem, search.advice)
