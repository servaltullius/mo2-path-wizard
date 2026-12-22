from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

from . import __version__
from .discovery import discover_from_root
from .external import describe_changes
from .mo2proc import check_mo2_status
from .patcher import PatchOptions, patch_modorganizer_ini


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mo2-path-wizard",
        description="MO2(Mod Organizer 2) ModOrganizer.ini 경로/Executables 자동 패처",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--root", type=Path, default=None, help="모드팩 루트 폴더(자동 탐지)")
    parser.add_argument("--ini", type=Path, default=None, help="ModOrganizer.ini 경로(직접 지정)")
    parser.add_argument(
        "--instance-root",
        type=Path,
        default=None,
        help="MO2 인스턴스(모드팩) 루트. 기본값: ini가 있는 폴더",
    )
    parser.add_argument(
        "--game-path",
        type=Path,
        default=None,
        help="Stock Game(게임 루트) 경로. 기본값: 자동 탐지/기존 값",
    )
    parser.add_argument(
        "--tool-root",
        type=Path,
        default=None,
        help="tools/Tool 폴더 경로(선택). 외부 툴 경로가 깨졌을 때 매핑에 사용",
    )
    parser.add_argument(
        "--original",
        type=Path,
        default=None,
        help="이 모드팩을 복사하거나 옮기기 전의 폴더. 자동으로 구분하지 못할 때 지정",
    )
    parser.add_argument(
        "--auto-add-missing",
        action="store_true",
        help="누락된 executables(xEdit/DynDOLOD/Synthesis/Nemesis/Pandora/PGPatcher 등)을 자동으로 추가",
    )
    parser.add_argument(
        "--skip-pandora",
        action="store_true",
        help="Pandora Behaviour Engine+ 자동 추가와 arguments 프리셋 적용을 제외",
    )
    parser.add_argument(
        "--skip-nemesis",
        action="store_true",
        help="Nemesis 자동 추가를 제외",
    )
    parser.add_argument(
        "--no-behavior-engine-auto-detect",
        action="store_true",
        help="Pandora/Nemesis 자동 판단을 끔(수동 override가 필요할 때만 사용)",
    )
    parser.add_argument(
        "--apply-arg-presets",
        action="store_true",
        help="일부 툴(xEdit/DynDOLOD 등)의 비어 있는 arguments에 권장 템플릿을 적용",
    )
    parser.add_argument(
        "--overwrite-args",
        action="store_true",
        help="--apply-arg-presets 사용 시 이미 있는 arguments도 프리셋으로 덮어씀(기본: 기존 값 보존)",
    )
    parser.add_argument(
        "--args-json",
        type=Path,
        default=None,
        help="Executables title -> arguments 템플릿(JSON) 오버라이드. 예: {\"Edit\": \"-D:\\\"{data}\\\" -l:korean\"}",
    )
    parser.add_argument(
        "--lang",
        default="korean",
        help="xEdit 언어(-l:...). 기본: korean",
    )
    parser.add_argument(
        "--edition",
        default="auto",
        choices=["auto", "sse", "vr", "le"],
        help="게임 에디션. 기본: auto(INI의 gameName으로 판단)",
    )
    parser.add_argument(
        "--no-external-configs",
        action="store_true",
        help="DynDOLOD/BodySlide/Synthesis 등 툴 설정 파일의 경로는 고치지 않음(기본: 함께 고침)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="같은 모드팩의 MO2가 실행 중이어도 적용(권장하지 않음: MO2가 종료할 때 INI를 덮어씀)",
    )
    parser.add_argument("--dry-run", action="store_true", help="파일에 쓰지 않고 diff만 출력")
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="백업(.bak) 생성을 끔(기본: 켬)",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="자동 탐지 실패 시 종료(프롬프트/입력 없이)",
    )
    return parser


def _prepare_output() -> None:
    """한글을 표현하지 못하는 출력(영어 Windows에서 파일이나 다른 프로그램으로 넘길 때)은 UTF-8로 쓴다."""
    for stream in (sys.stdout, sys.stderr):
        if not isinstance(stream, io.TextIOWrapper):
            continue
        try:
            "가".encode(stream.encoding)
        except (UnicodeEncodeError, LookupError):
            stream.reconfigure(encoding="utf-8")
        stream.reconfigure(errors="backslashreplace")


def main(argv: list[str] | None = None) -> int:
    _prepare_output()
    args = _build_parser().parse_args(argv)

    if args.ini is None and args.root is None:
        raise SystemExit("Error: --root 또는 --ini 중 하나는 필수입니다.")

    discovery_warnings: list[str] = []
    edition = args.edition
    if args.root is not None:
        discovered = discover_from_root(args.root, edition=args.edition)
        discovery_warnings.extend(discovered.warnings)
        edition = discovered.edition if args.edition == "auto" else args.edition
        if args.ini is None:
            args.ini = discovered.ini_path
        if args.instance_root is None:
            args.instance_root = discovered.instance_root
        if args.game_path is None:
            args.game_path = discovered.game_path
        if args.tool_root is None:
            args.tool_root = discovered.tool_root

    if args.ini is None:
        for w in discovery_warnings:
            print(f"[warn] {w}")
        raise SystemExit("Error: ModOrganizer.ini를 찾지 못했습니다. --ini로 직접 지정해 주세요.")

    if not args.dry_run:
        status = check_mo2_status(args.ini)
        if status.same_instance and not args.force:
            print("Error: 이 모드팩의 MO2가 실행 중입니다. MO2를 종료한 뒤 다시 실행해 주세요.")
            print("       (MO2는 종료할 때 ModOrganizer.ini를 다시 써서 변경을 덮어씁니다. 무시하려면 --force)")
            return 3
        if status.any_running and not status.same_instance:
            discovery_warnings.append("다른 MO2가 실행 중입니다: " + ", ".join(str(p) for p in status.running))

    args_overrides: dict[str, str] = {}
    if args.args_json:
        try:
            raw = json.loads(args.args_json.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SystemExit(f"Error: --args-json을 읽지 못했습니다: {e}")
        if not isinstance(raw, dict):
            raise SystemExit("--args-json must be a JSON object")
        for k, v in raw.items():
            if not isinstance(k, str) or not isinstance(v, str):
                continue
            args_overrides[k.strip().lower()] = v

    skip_auto_add_titles: list[str] = []
    if args.skip_pandora:
        skip_auto_add_titles.append("Pandora Behaviour Engine+")
    if args.skip_nemesis:
        skip_auto_add_titles.append("Nemesis")

    options = PatchOptions(
        original_root=args.original,
        apply_arg_presets=args.apply_arg_presets,
        overwrite_existing_args=args.overwrite_args,
        auto_add_missing=args.auto_add_missing,
        behavior_engine_auto_detect=not args.no_behavior_engine_auto_detect,
        skip_auto_add_titles=tuple(skip_auto_add_titles),
        skip_arg_preset_titles=("Pandora Behaviour Engine+",) if args.skip_pandora else (),
        language=args.lang,
        edition=edition,
        external_configs=not args.no_external_configs,
        dry_run=args.dry_run,
        backup=not args.no_backup,
        non_interactive=args.non_interactive,
        args_overrides=args_overrides,
    )

    report = patch_modorganizer_ini(
        ini_path=args.ini,
        instance_root=args.instance_root,
        game_path=args.game_path,
        tool_root=args.tool_root,
        options=options,
    )

    if discovery_warnings:
        for w in discovery_warnings:
            print(f"[warn] {w}")

    if report.diff:
        print(report.diff)
    if report.external:
        print("[외부 툴 설정 파일]")
        print(describe_changes(report.external))
        print()
    if report.missing_binaries:
        print("[실행 파일이 없는 항목] MO2에서 경로를 확인하거나 항목을 정리해 주세요.")
        for e in report.missing_binaries:
            print(f"- {e.index}. {e.title}: {e.binary}")
        print()
    if report.original_candidates:
        print("[확인 필요] 아래 폴더를 가리키는 경로는 바꾸지 않았습니다. 이 모드팩을 복사하거나 옮기기 전의 폴더면 다음 옵션을 붙여 다시 실행해 주세요.")
        for folder in report.original_candidates:
            print(f'- --original "{folder}"')
        print()
    print(report.summary)

    return 0 if report.ok else 2
