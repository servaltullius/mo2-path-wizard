"""고를 모드팩과 설정을 받아 검사하거나 고친다. 화면은 이 결과만 보여 준다."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .discovery import discover_from_root
from .mo2proc import check_mo2_status
from .packs import PackSearch, find_pack, pack_of
from .patcher import PatchOptions, PatchReport, inspect_custom_executables, patch_modorganizer_ini
from .runlog import RunContext, format_log

_PANDORA = "Pandora Behaviour Engine+"
_NEMESIS = "Nemesis"


@dataclass(frozen=True)
class Target:
    """고칠 모드팩. 비워 둔 폴더는 자동으로 찾는다."""

    pack: str = ""
    ini: Path | None = None  # 있으면 모드팩도 이 INI로 정한다
    instance_root: Path | None = None
    game_path: Path | None = None
    tool_root: Path | None = None
    original_root: Path | None = None  # 복사하거나 옮기기 전의 폴더
    args_json: Path | None = None  # {툴 이름: 실행 인자}. 이 모드팩의 경로가 적혀 있을 수 있어 다른 모드팩에는 쓰지 않는다


@dataclass(frozen=True)
class Options:
    """모드팩을 바꿔도 이어지는 설정."""

    external_configs: bool = True
    add_tools: bool = True
    engine: Literal["auto", "both", "pandora", "nemesis", "none"] = "auto"  # 없으면 추가할 애니메이션 엔진
    arguments: Literal["keep", "fill", "replace"] = "keep"
    language: str = "korean"
    edition: str = "auto"
    backup: bool = True


@dataclass(frozen=True)
class Outcome:
    """검사하거나 고친 결과. target의 폴더는 실제로 쓴 값으로 채워져 있다."""

    asked: Target
    target: Target
    options: Options
    report: PatchReport
    log: str


class Mo2RunningError(RuntimeError):
    """같은 모드팩의 MO2가 실행 중이라 고치지 않았다."""


class PackNotChosenError(RuntimeError):
    """고른 폴더에서 모드팩을 하나로 정하지 못했다."""

    def __init__(self, search: PackSearch) -> None:
        super().__init__(search.problem)
        self.search = search


def mo2_is_running(ini: Path) -> bool:
    return check_mo2_status(ini).same_instance


def inspect(target: Target, options: Options) -> Outcome:
    """파일을 바꾸지 않고 무엇을 고칠지 알아본다."""
    return _run(target, options, asked=target)


def repair(checked: Outcome, *, even_if_running: bool = False) -> Outcome:
    """검사해서 보여 준 내용 그대로 고친다. 그 사이에 달라졌으면 쓰지 않고 PlanChangedError를 낸다."""
    return _run(
        checked.target, checked.options, asked=checked.asked, confirmed=checked.report, even_if_running=even_if_running
    )


def _find_ini(target: Target) -> Path:
    # INI를 직접 골랐으면 모드팩도 그 INI로 정한다. 다른 모드팩의 폴더와 섞이면 엉뚱한 경로를 쓴다.
    ini = target.ini
    if ini is None:
        search = find_pack(target.pack)
        if search.ini is None:
            raise PackNotChosenError(search)
        ini = search.ini
    elif ini.name.lower() != "modorganizer.ini":
        raise ValueError(f"MO2의 설정 파일이 아닙니다. ModOrganizer.ini를 골라 주세요.\n{ini}")
    elif not ini.is_file():
        raise FileNotFoundError(f"고른 INI 파일이 없습니다.\n{ini}")
    return Path(os.path.abspath(ini))


def _args_overrides(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"실행 인자 파일(JSON)을 읽지 못했습니다.\n{e}") from e
    if not isinstance(raw, dict):
        raise ValueError(f'실행 인자 파일은 {{"툴 이름": "인자"}} 모양이어야 합니다.\n{path}')
    return {k.strip().lower(): v for k, v in raw.items() if isinstance(v, str)}


def _patch_options(options: Options, target: Target, edition: str, *, dry_run: bool) -> PatchOptions:
    skipped = {"pandora": (_NEMESIS,), "nemesis": (_PANDORA,), "none": (_PANDORA, _NEMESIS)}.get(options.engine, ())
    return PatchOptions(
        original_root=target.original_root,
        apply_arg_presets=options.arguments != "keep",
        overwrite_existing_args=options.arguments == "replace",
        auto_add_missing=options.add_tools,
        behavior_engine_auto_detect=options.engine == "auto",
        skip_auto_add_titles=skipped,
        skip_arg_preset_titles=(_PANDORA,),  # 이미 등록된 Pandora의 인자는 출력 폴더 등 직접 정한 것이라 바꾸지 않는다
        language=options.language,
        edition=edition,
        dry_run=dry_run,
        external_configs=options.external_configs,
        backup=options.backup,
        non_interactive=True,
        args_overrides=_args_overrides(target.args_json),
    )


def _run(
    target: Target,
    options: Options,
    *,
    asked: Target,
    confirmed: PatchReport | None = None,
    even_if_running: bool = False,
) -> Outcome:
    ini = _find_ini(target)
    found = discover_from_root(pack_of(ini.parent), edition=options.edition, ini_path=ini)
    status = check_mo2_status(ini)

    def stop_if_running() -> None:
        if not even_if_running and mo2_is_running(ini):
            raise Mo2RunningError("이 모드팩의 MO2가 실행 중입니다.")

    used = Target(
        pack=str(found.root),
        ini=ini,
        instance_root=target.instance_root or found.instance_root,
        game_path=target.game_path or found.game_path,
        tool_root=target.tool_root or found.tool_root,
        original_root=target.original_root,
        args_json=target.args_json,
    )
    edition = found.edition if options.edition == "auto" else options.edition
    # 쓴 뒤에 오류가 나면 되돌릴 기록을 잃는다. 읽을 것은 쓰기 전에 모두 읽는다.
    executables = inspect_custom_executables(ini)
    report = patch_modorganizer_ini(
        ini_path=ini,
        instance_root=used.instance_root,
        game_path=used.game_path,
        tool_root=used.tool_root,
        options=_patch_options(options, target, edition, dry_run=confirmed is None),
        confirmed=confirmed,
        before_write=stop_if_running,
    )
    context = RunContext(
        ini_path=ini,
        instance_root=used.instance_root,
        game_path=used.game_path,
        tool_root=used.tool_root,
        executables=executables,
        behavior_engine_auto_detect=options.engine == "auto",
        mo2_status=status,
        missing_indices=frozenset(e.index for e in report.missing_binaries),
    )
    log = format_log(
        dry_run=confirmed is None, context=context, discovery_warnings=found.warnings, report=report, backup=options.backup
    )
    return Outcome(asked, used, options, report, log)
