"""검사하거나 고친 내용을 빠짐없이 적은 기록. 문제를 물어볼 때 붙여 넣을 수 있다."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .external import describe_changes
from .mo2proc import Mo2Status
from .patcher import CustomExecutableEntry, PatchReport

PREVIEW_HEADING = "[적용 예정 요약]"
RESULT_HEADING = "[실행 결과]"


@dataclass(frozen=True)
class RunContext:
    ini_path: Path | None
    instance_root: Path | None
    game_path: Path | None
    tool_root: Path | None
    executables: tuple[CustomExecutableEntry, ...]
    behavior_engine_auto_detect: bool = True
    mo2_status: Mo2Status | None = None
    missing_indices: frozenset[int] = frozenset()


def _display_path(path: Path | None) -> str:
    if path is None:
        return "(감지 안 됨)"
    return str(path).replace("\\", "/")


def _display_ini_value(value: str) -> str:
    return value.replace("\\\\", "\\").replace("\\", "/")


def _entry_text(entry: CustomExecutableEntry) -> str:
    return " ".join((entry.title, entry.binary, entry.working_directory)).lower()


def _format_behavior_engine_detection(context: RunContext) -> str:
    lines = ["[Pandora/Nemesis 자동 판단]"]
    if not context.behavior_engine_auto_detect:
        lines.append("- 꺼짐: Pandora/Nemesis는 수동 제외 옵션만 사용합니다.")
        return "\n".join(lines)

    has_pandora = any("pandora" in _entry_text(entry) for entry in context.executables)
    has_nemesis = any("nemesis" in _entry_text(entry) for entry in context.executables)

    if has_pandora and has_nemesis:
        lines.append("- Pandora와 Nemesis가 모두 등록되어 있어 둘 다 자동 추가하지 않습니다.")
        lines.append("- Pandora arguments 프리셋 덮어쓰기도 자동으로 제외합니다.")
    elif has_pandora:
        lines.append("- Pandora 등록됨: Nemesis 자동 추가를 자동으로 제외합니다.")
        lines.append("- Pandora arguments 프리셋 덮어쓰기도 자동으로 제외합니다.")
    elif has_nemesis:
        lines.append("- Nemesis 등록됨: Pandora 자동 추가를 자동으로 제외합니다.")
    else:
        lines.append("- 등록된 Pandora/Nemesis가 없어 '없는 툴을 실행 목록에 추가' 설정을 그대로 따릅니다.")
    return "\n".join(lines)


def _format_mo2_status(status: Mo2Status | None) -> str:
    lines = ["[MO2 실행 상태]"]
    if status is None or not status.supported:
        lines.append("- 확인할 수 없음(Windows에서만 확인합니다). 적용 전에 MO2를 종료해 주세요.")
    elif status.same_instance:
        lines.append("- 이 모드팩의 MO2가 실행 중입니다. 적용하기 전에 MO2를 종료해 주세요.")
        lines.append("  (MO2는 종료할 때 ModOrganizer.ini를 다시 써서 변경을 덮어씁니다)")
    elif status.any_running:
        lines.append("- 다른 MO2가 실행 중입니다: " + ", ".join(str(p) for p in status.running))
    else:
        lines.append("- 실행 중인 MO2 없음")
    return "\n".join(lines)


def _format_preview_context(context: RunContext) -> str:
    lines = [
        _format_mo2_status(context.mo2_status),
        "",
        "[현재 감지된 경로]",
        f"- INI: {_display_path(context.ini_path)}",
        f"- 모드팩: {_display_path(context.instance_root)}",
        f"- Stock Game: {_display_path(context.game_path)}",
        f"- Tools: {_display_path(context.tool_root)}",
        "",
        _format_behavior_engine_detection(context),
        "",
        "[현재 등록된 실행 파일]",
    ]
    if not context.executables:
        lines.append("- 등록된 실행 파일을 찾지 못했습니다.")
    else:
        for entry in context.executables:
            title = entry.title or "(제목 없음)"
            mark = "  [warn] 실행 파일 없음" if entry.index in context.missing_indices else ""
            lines.append(f"{entry.index}. {title}{mark}")
            if entry.binary:
                lines.append(f"   실행 파일: {_display_ini_value(entry.binary)}")
            if entry.working_directory:
                lines.append(f"   작업 폴더: {_display_ini_value(entry.working_directory)}")
    return "\n".join(lines)


def format_log(
    *,
    dry_run: bool,
    context: RunContext,
    discovery_warnings: tuple[str, ...],
    report: PatchReport,
    backup: bool,
) -> str:
    parts: list[str] = [_format_preview_context(context)] if dry_run else []

    if discovery_warnings:
        parts.append("[자동감지 경고]\n" + "\n".join(f"[warn] {w}" for w in discovery_warnings))

    summary = report.summary.rstrip("\n")
    if summary:
        parts.append(PREVIEW_HEADING if dry_run else RESULT_HEADING)
        parts.append(summary)

    if report.external:
        parts.append(
            "[외부 툴 설정 파일]\n"
            "DynDOLOD/BodySlide/Synthesis 등 툴 설정에 남은 옛 경로입니다. "
            + ("적용하면 각 파일 옆에 .bak 백업을 만듭니다." if backup else "백업은 만들지 않습니다.")
            + "\n\n"
            + describe_changes(report.external, max_lines=None)
        )

    if report.missing_binaries:
        parts.append(
            "[실행 파일이 없는 항목]\n"
            "적용 후에도 실행 파일을 찾을 수 없습니다. MO2에서 경로를 확인하거나 항목을 정리해 주세요.\n"
            + "\n".join(f"[warn] {e.index}. {e.title}: {_display_ini_value(e.binary)}" for e in report.missing_binaries)
        )

    if report.original_candidates:
        parts.append(
            "[확인 필요] 이 모드팩이 원래 있던 폴더인가요?\n"
            "아래 폴더를 가리키는 경로는 다른 모드팩일 수 있어 그대로 두었습니다.\n"
            "이 중에 복사하거나 옮기기 전의 폴더가 있으면 결과 화면에서 알려 주세요. 없으면 그대로 두면 됩니다.\n"
            + "\n".join(f"[warn] {_display_ini_value(folder)}" for folder in report.original_candidates)
        )

    if report.diff:
        parts.append(
            "\n".join(
                [
                    "[변경 diff]",
                    "아래 diff에서 - 는 현재 파일, + 는 적용 후 내용입니다.",
                    "",
                    report.diff.rstrip("\n"),
                ]
            )
        )

    return "\n\n".join(p for p in parts if p) + "\n"
