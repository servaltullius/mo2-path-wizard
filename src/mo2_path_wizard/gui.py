from __future__ import annotations

import json
import os
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from mo2_path_wizard import __version__
from mo2_path_wizard.advice import Advice, change_lines, describe_applied, describe_check, describe_search
from mo2_path_wizard.discovery import DiscoveredPaths, discover_from_root
from mo2_path_wizard.external import describe_changes
from mo2_path_wizard.fileio import WrittenFile, undo
from mo2_path_wizard.mo2proc import Mo2Status, check_mo2_status
from mo2_path_wizard.packs import PackSearch, find_pack, pack_above, pack_of
from mo2_path_wizard.patcher import (
    CustomExecutableEntry,
    PatchOptions,
    PatchReport,
    PlanChangedError,
    inspect_custom_executables,
    patch_modorganizer_ini,
)


@dataclass(frozen=True)
class _PreviewContext:
    ini_path: Path | None
    instance_root: Path | None
    game_path: Path | None
    tool_root: Path | None
    executables: tuple[CustomExecutableEntry, ...]
    behavior_engine_auto_detect: bool = True
    mo2_status: Mo2Status | None = None
    missing_indices: frozenset[int] = frozenset()


@dataclass(frozen=True)
class _Check:
    """마지막 검사. 적용할 때 입력이 그대로면 이 결과를 보여 주고 확인받는다."""

    inputs: dict
    context: _PreviewContext
    report: PatchReport


class _Mo2RunningError(RuntimeError):
    """같은 모드팩의 MO2가 실행 중이라 적용을 멈췄다."""


class _PackNotChosenError(RuntimeError):
    """고른 폴더에서 모드팩을 하나로 정하지 못했다."""

    def __init__(self, search: PackSearch) -> None:
        super().__init__(search.problem)
        self.search = search


_WELCOME = Advice(
    "plain",
    "모드팩 폴더를 골라 주세요",
    ("ModOrganizer.exe가 있는 폴더를 고르면 바로 검사합니다.", "검사만으로는 어떤 파일도 바뀌지 않습니다."),
)
_NOT_CHECKED = Advice("plain", "아직 검사하지 않았습니다", ("'검사'를 누르거나 폴더 칸에서 Enter 키를 누르세요.",))
_CHECKING = Advice("plain", "검사하는 중입니다", ("파일은 바꾸지 않습니다.",))
_WRITING = Advice("plain", "고치는 중입니다", ("끝날 때까지 창이 닫히지 않습니다.",))
_TONE_COLORS = {"plain": "#111827", "fix": "#1D4ED8", "good": "#15803D", "attention": "#B45309", "bad": "#B91C1C"}
_PREVIEW_HEADING = "[적용 예정 요약]"
_RESULT_HEADING = "[실행 결과]"
_ORIGINAL_LABEL = "원래 폴더"
_NO_ORIGINAL = "없음(다른 모드팩입니다)"


def _display_path(path: Path | None) -> str:
    if path is None:
        return "(감지 안 됨)"
    return str(path).replace("\\", "/")


def _display_ini_value(value: str) -> str:
    return value.replace("\\\\", "\\").replace("\\", "/")


def _entry_text(entry: CustomExecutableEntry) -> str:
    return " ".join((entry.title, entry.binary, entry.working_directory)).lower()


def _format_behavior_engine_detection(context: _PreviewContext) -> str:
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
        lines.append("- 등록된 Pandora/Nemesis가 없어 '실행 목록에 없는 툴 추가' 옵션을 그대로 따릅니다.")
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


def _format_preview_context(context: _PreviewContext) -> str:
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


def _format_run_output(
    *,
    dry_run: bool,
    context: _PreviewContext,
    discovery_warnings: tuple[str, ...],
    report: PatchReport,
) -> str:
    parts: list[str] = [_format_preview_context(context)] if dry_run else []

    if discovery_warnings:
        parts.append("[자동감지 경고]\n" + "\n".join(f"[warn] {w}" for w in discovery_warnings))

    summary = report.summary.rstrip("\n")
    if summary:
        parts.append(_PREVIEW_HEADING if dry_run else _RESULT_HEADING)
        parts.append(summary)

    if report.external:
        parts.append(
            "[외부 툴 설정 파일]\n"
            "DynDOLOD/BodySlide/Synthesis 등 툴 설정에 남은 옛 경로입니다. 적용하면 각 파일 옆에 .bak 백업을 만듭니다.\n\n"
            + describe_changes(report.external)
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
            f"이 중에 복사하거나 옮기기 전의 폴더가 있으면 위의 '{_ORIGINAL_LABEL}'에서 고르세요. 없으면 그대로 두면 됩니다.\n"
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


class _App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"MO2 Path Wizard {__version__}")
        self.geometry("1040x720")
        self.minsize(980, 660)

        self.pack_root = tk.StringVar()
        self.ini_path = tk.StringVar()
        self.instance_root = tk.StringVar()
        self.game_path = tk.StringVar()
        self.tool_root = tk.StringVar()
        self.original_root = tk.StringVar(value=_NO_ORIGINAL)

        self.apply_arg_presets = tk.BooleanVar(value=False)
        self.external_configs = tk.BooleanVar(value=True)
        self.overwrite_existing_args = tk.BooleanVar(value=False)
        self.auto_add_missing = tk.BooleanVar(value=True)
        self.behavior_engine_auto_detect = tk.BooleanVar(value=True)
        self.skip_pandora = tk.BooleanVar(value=False)
        self.skip_nemesis = tk.BooleanVar(value=False)
        self.no_backup = tk.BooleanVar(value=False)

        self.lang = tk.StringVar(value="korean")
        self.edition = tk.StringVar(value="auto")
        self.args_json = tk.StringVar()

        self.status = tk.StringVar(value="준비됨")
        self.advice = _WELCOME  # 화면의 '검사 결과'에 보이는 것
        self._job = 0  # 가장 최근에 시작한 작업. 그 전에 시작한 작업의 결과는 버린다
        self._checking = False
        self._writing = False
        self._last_check: _Check | None = None
        self._filling = False  # 찾은 경로를 칸에 채우는 중. 사용자가 바꾼 것으로 보지 않는다
        self._applied: list[tuple[WrittenFile, ...]] = []  # 적용할 때마다 바꾼 파일. 마지막 것부터 되돌린다

        self._configure_style()
        self._build()
        self._show_advice(_WELCOME)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.pack_root.trace_add("write", lambda *_: self._on_target_changed(self.ini_path))
        self.ini_path.trace_add("write", lambda *_: self._on_target_changed())
        for option in (
            self.apply_arg_presets,
            self.external_configs,
            self.overwrite_existing_args,
            self.auto_add_missing,
            self.behavior_engine_auto_detect,
            self.skip_pandora,
            self.skip_nemesis,
            self.lang,
            self.edition,
        ):
            option.trace_add("write", lambda *_: self._on_option_changed())

    def _pick_font_family(self, *candidates: str) -> str:
        families = {f.lower() for f in tkfont.families(self)}
        for name in candidates:
            if name.lower() in families:
                return name
        return "TkDefaultFont"

    def _configure_style(self) -> None:
        palette = {
            "bg": "#F4F6FA",
            "panel": "#FFFFFF",
            "panel_alt": "#F8FAFC",
            "text": "#111827",
            "muted": "#64748B",
            "line": "#D8DEE9",
            "accent": "#2563EB",
            "accent_hover": "#1D4ED8",
            "accent_dark": "#1E3A8A",
            "hero": "#172033",
            "hero_sub": "#CBD5E1",
            "console": "#0B1120",
            "console_text": "#D1D5DB",
        }
        self._palette = palette

        font_ui = self._pick_font_family("Segoe UI", "Inter", "Helvetica", "Arial")
        font_mono = self._pick_font_family("Cascadia Mono", "Consolas", "Menlo", "Courier New")

        # option_add("*Font")는 ttk 스타일의 글꼴보다 우선해서 제목도 본문 크기가 된다. 기본 글꼴 자체를 바꾼다.
        for name in ("TkDefaultFont", "TkTextFont"):
            tkfont.nametofont(name, root=self).configure(family=font_ui, size=10)
        self.option_add("*Text.font", (font_mono, 10))

        style = ttk.Style(self)
        theme = "clam" if "clam" in style.theme_names() else style.theme_use()
        style.theme_use(theme)

        style.configure("App.TFrame", background=palette["bg"])
        style.configure("Card.TFrame", background=palette["panel"])
        style.configure("Output.TFrame", background=palette["console"])
        style.configure("Status.TFrame", background=palette["panel_alt"], relief="flat")

        style.configure("TLabel", background=palette["bg"], foreground=palette["text"])
        style.configure("Card.TLabel", background=palette["panel"], foreground=palette["text"])
        style.configure("Hint.TLabel", background=palette["panel"], foreground=palette["muted"], font=(font_ui, 9))
        style.configure("PanelTitle.TLabel", background=palette["bg"], foreground=palette["text"], font=(font_ui, 10, "bold"))
        style.configure("Headline.TLabel", background=palette["panel"], font=(font_ui, 14, "bold"))
        style.configure("Note.TLabel", background=palette["panel"], foreground=_TONE_COLORS["attention"])
        style.configure("Status.TLabel", background=palette["panel_alt"], foreground=palette["muted"], font=(font_ui, 10))

        style.configure("Hero.TFrame", background=palette["hero"])
        style.configure("HeroTitle.TLabel", background=palette["hero"], foreground="#FFFFFF", font=(font_ui, 15, "bold"))
        style.configure("HeroSub.TLabel", background=palette["hero"], foreground=palette["hero_sub"], font=(font_ui, 10))

        style.configure("Card.TLabelframe", background=palette["panel"], bordercolor=palette["line"], padding=(14, 12))
        style.configure(
            "Card.TLabelframe.Label",
            background=palette["panel"],
            foreground=palette["text"],
            font=(font_ui, 10, "bold"),
        )

        style.configure("TCheckbutton", background=palette["bg"], foreground=palette["text"])
        style.configure("Card.TCheckbutton", background=palette["panel"], foreground=palette["text"])
        style.configure("TEntry", padding=(6, 4))
        style.configure("Path.TEntry", padding=(8, 6))
        style.configure("TButton", padding=(10, 6), font=(font_ui, 10))
        style.configure("Primary.TButton", padding=(16, 8), font=(font_ui, 10, "bold"), background=palette["accent"], foreground="#FFFFFF")
        style.configure("Secondary.TButton", padding=(16, 8), font=(font_ui, 10, "bold"))
        style.configure("Ghost.TButton", padding=(10, 5), font=(font_ui, 9))
        style.configure("Browse.TButton", padding=(9, 5), font=(font_ui, 9))
        style.map(
            "Primary.TButton",
            background=[("disabled", "#93C5FD"), ("pressed", palette["accent_dark"]), ("active", palette["accent_hover"])],
            foreground=[("disabled", "#EFF6FF"), ("pressed", "#FFFFFF"), ("active", "#FFFFFF")],
        )

        self.configure(background=palette["bg"])

    def _build(self) -> None:
        root = ttk.Frame(self, style="App.TFrame", padding=18)
        root.grid(row=0, column=0, sticky="nsew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)

        hero = ttk.Frame(root, style="Hero.TFrame", padding=(18, 12))
        hero.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        ttk.Label(hero, text="MO2 Path Wizard", style="HeroTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            hero, text="모드팩을 옮기거나 복사한 뒤 깨진 MO2 경로를 찾아 고칩니다.", style="HeroSub.TLabel"
        ).grid(row=1, column=0, sticky="w", pady=(3, 0))

        # 설정은 필요한 사람만 펼친다. 창이 작으면 이 안에서 스크롤된다.
        self.settings_side = ttk.Frame(root, style="App.TFrame")
        self.settings_side.grid(row=1, column=0, sticky="nsew", padx=(0, 16))
        self.settings_side.columnconfigure(0, weight=1)
        self.settings_side.rowconfigure(0, weight=1)
        settings, self._settings_canvas = self._build_scroll_area(self.settings_side, "App.TFrame", self._palette["bg"])
        self._build_settings(settings)
        self.settings_side.grid_remove()

        main = ttk.Frame(root, style="App.TFrame")
        main.grid(row=1, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        # 창이 작으면 자세한 내용이 먼저 줄고, 그래도 모자라면 검사 결과의 글이 스크롤된다. 버튼은 늘 보인다.
        main.rowconfigure(1, weight=1)
        main.rowconfigure(3, weight=1000)
        self._build_pack_card(main)
        self._build_result_card(main)
        self._build_details(main)

        status_bar = ttk.Frame(root, style="Status.TFrame", padding=(12, 8))
        status_bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Label(status_bar, textvariable=self.status, style="Status.TLabel").pack(side="left")
        self.progress = ttk.Progressbar(status_bar, mode="indeterminate", length=120)

    def _build_pack_card(self, parent: ttk.Frame) -> None:
        card = ttk.Labelframe(parent, text="1. 모드팩 폴더", style="Card.TLabelframe")
        card.grid(row=0, column=0, sticky="ew")
        card.columnconfigure(0, weight=1)

        row = ttk.Frame(card, style="Card.TFrame")
        row.grid(row=0, column=0, sticky="ew")
        row.columnconfigure(0, weight=1)
        self.pack_entry = ttk.Entry(row, textvariable=self.pack_root, style="Path.TEntry")
        self.pack_entry.grid(row=0, column=0, sticky="ew")
        self.pack_entry.bind("<Return>", lambda _event: self._check())
        self.btn_browse_pack = ttk.Button(row, text="폴더 찾기", style="Primary.TButton", command=self._browse_pack)
        self.btn_browse_pack.grid(row=0, column=1, padx=(8, 0))
        self.btn_check = ttk.Button(row, text="검사", style="Secondary.TButton", command=self._check)
        self.btn_check.grid(row=0, column=2, padx=(8, 0))

        # 아래 두 줄은 사용자가 골라야 할 때만 보인다.
        self.pack_row, self.pack_choice = self._choice_row(
            card, 1, "모드팩 고르기", "고른 폴더 안에 모드팩이 여러 개 있습니다. 고치려는 모드팩을 고르세요."
        )
        self.pack_choice.bind("<<ComboboxSelected>>", lambda _event: self.open_pack(self.pack_choice.get()))
        self.original_row, self.original_choice = self._choice_row(
            card, 2, _ORIGINAL_LABEL, "복사하거나 옮기기 전의 폴더가 있으면 고르세요. 그 폴더의 경로도 새 위치로 고칩니다."
        )
        self.original_choice.configure(textvariable=self.original_root)
        self.original_choice.bind("<<ComboboxSelected>>", lambda _event: self._check())

    def _choice_row(self, parent: ttk.Frame, row: int, label: str, hint: str) -> tuple[ttk.Frame, ttk.Combobox]:
        frame = ttk.Frame(parent, style="Card.TFrame")
        frame.grid(row=row, column=0, sticky="ew", pady=(10, 0))
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text=label, style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 10))
        choice = ttk.Combobox(frame, state="readonly")
        choice.grid(row=0, column=1, sticky="ew")
        note = ttk.Label(frame, text=hint, style="Hint.TLabel", justify="left")
        note.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        frame.bind("<Configure>", lambda event: note.configure(wraplength=max(200, event.width)))
        frame.grid_remove()
        return frame, choice

    def _build_result_card(self, parent: ttk.Frame) -> None:
        card = ttk.Labelframe(parent, text="2. 검사 결과", style="Card.TLabelframe")
        card.grid(row=1, column=0, sticky="new", pady=(12, 0))
        card.columnconfigure(0, weight=1)
        card.rowconfigure(1, weight=1)

        self.headline = ttk.Label(card, style="Headline.TLabel")
        self.headline.grid(row=0, column=0, sticky="w")
        body = ttk.Frame(card, style="Card.TFrame")
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        text, self._advice_canvas = self._build_scroll_area(body, "Card.TFrame", self._palette["panel"])
        self.advice_lines = ttk.Label(text, style="Card.TLabel", justify="left")
        self.advice_lines.grid(row=0, column=0, sticky="ew", pady=(6, 0))
        self.advice_notes = ttk.Label(text, style="Note.TLabel", justify="left")
        self.advice_notes.grid(row=1, column=0, sticky="ew", pady=(6, 0))

        def wrap(event: tk.Event) -> None:
            for label in (self.advice_lines, self.advice_notes):
                label.configure(wraplength=max(200, event.width - 8))

        self._advice_canvas.bind("<Configure>", wrap, add="+")
        card.bind("<Configure>", lambda event: self.headline.configure(wraplength=max(200, event.width - 40)))

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        actions.columnconfigure(2, weight=1)
        self.btn_apply = ttk.Button(actions, text="적용", style="Primary.TButton", command=self._apply)
        self.btn_apply.grid(row=0, column=0, sticky="w")
        self.btn_undo = ttk.Button(actions, text="되돌리기", style="Secondary.TButton", command=self._undo_apply)
        self.btn_undo.grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.btn_settings = ttk.Button(actions, text="세부 설정 열기", style="Ghost.TButton", command=self._toggle_settings)
        self.btn_settings.grid(row=0, column=3, sticky="e")

    def _build_settings(self, controls: ttk.Frame) -> None:
        options = ttk.Labelframe(controls, text="실행 옵션", style="Card.TLabelframe")
        options.grid(row=0, column=0, sticky="ew")
        options.columnconfigure(0, weight=1)

        option_grid = ttk.Frame(options, style="Card.TFrame")
        option_grid.grid(row=0, column=0, sticky="ew")
        option_grid.columnconfigure(0, weight=1)
        option_grid.columnconfigure(1, weight=1)
        ttk.Checkbutton(
            option_grid, text="실행 목록에 없는 툴 추가", variable=self.auto_add_missing, style="Card.TCheckbutton"
        ).grid(row=0, column=0, sticky="w", pady=3)
        ttk.Checkbutton(
            option_grid, text="빈 실행 인자 채우기", variable=self.apply_arg_presets, style="Card.TCheckbutton"
        ).grid(row=0, column=1, sticky="w", pady=3, padx=(12, 0))
        ttk.Checkbutton(
            option_grid,
            text="쓰는 Pandora/Nemesis에 맞추기",
            variable=self.behavior_engine_auto_detect,
            style="Card.TCheckbutton",
        ).grid(row=1, column=0, sticky="w", pady=3)
        ttk.Checkbutton(
            option_grid, text="백업(.bak) 만들지 않음", variable=self.no_backup, style="Card.TCheckbutton"
        ).grid(row=1, column=1, sticky="w", pady=3, padx=(12, 0))
        ttk.Checkbutton(
            option_grid,
            text="Pandora 추가하지 않기",
            variable=self.skip_pandora,
            style="Card.TCheckbutton",
        ).grid(row=2, column=0, sticky="w", pady=3)
        ttk.Checkbutton(
            option_grid,
            text="Nemesis 추가하지 않기",
            variable=self.skip_nemesis,
            style="Card.TCheckbutton",
        ).grid(row=2, column=1, sticky="w", pady=3, padx=(12, 0))
        ttk.Checkbutton(
            option_grid,
            text="이미 있는 실행 인자도 기본값으로 바꾸기",
            variable=self.overwrite_existing_args,
            style="Card.TCheckbutton",
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Checkbutton(
            option_grid,
            text="툴 설정 파일(DynDOLOD·BodySlide·Synthesis 등)의 옛 경로도 고치기",
            variable=self.external_configs,
            style="Card.TCheckbutton",
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=3)

        select_row = ttk.Frame(options, style="Card.TFrame")
        select_row.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        ttk.Label(select_row, text="게임 에디션", style="Card.TLabel").pack(side="left")
        ttk.Combobox(select_row, textvariable=self.edition, values=["auto", "sse", "vr", "le"], width=6, state="readonly").pack(
            side="left", padx=(6, 14)
        )
        ttk.Label(select_row, text="xEdit 언어", style="Card.TLabel").pack(side="left")
        ttk.Combobox(select_row, textvariable=self.lang, values=["korean", "english"], width=12).pack(
            side="left", padx=(6, 0)
        )

        advanced = ttk.Labelframe(controls, text="경로 직접 지정(비워 두면 자동으로 찾습니다)", style="Card.TLabelframe")
        advanced.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        advanced.columnconfigure(0, weight=1)
        self._path_row(advanced, "ModOrganizer.ini", self.ini_path, kind="ini", row=0)
        self._path_row(advanced, "인스턴스 루트", self.instance_root, kind="dir", row=1)
        self._path_row(advanced, "Stock Game 경로", self.game_path, kind="dir", row=2)
        self._path_row(advanced, "tools/Tool 경로", self.tool_root, kind="dir", row=3)
        self._path_row(advanced, "args JSON(옵션)", self.args_json, kind="json", row=4)

    def _build_details(self, parent: ttk.Frame) -> None:
        self.details = ttk.Frame(parent, style="App.TFrame")  # 보여 줄 내용이 있을 때만 보인다
        self.details.grid(row=3, column=0, sticky="nsew", pady=(12, 0))
        self.details.columnconfigure(0, weight=1)
        self.details.rowconfigure(1, weight=1)
        header = ttk.Frame(self.details, style="App.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        # 폭이 모자라면 나중에 pack한 위젯부터 잘리므로, 버튼을 먼저 놓고 제목을 마지막에 놓는다.
        ttk.Button(header, text="복사", style="Ghost.TButton", command=self._copy_output).pack(side="right")
        ttk.Label(header, text="자세한 내용", style="PanelTitle.TLabel").pack(side="left")

        out = ttk.Frame(self.details, style="Output.TFrame", padding=1)
        out.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        out.columnconfigure(0, weight=1)
        out.rowconfigure(0, weight=1)

        self.output = tk.Text(
            out,
            wrap="none",
            height=6,  # 창이 작을 때 줄어들 수 있는 크기. 남는 자리는 모두 채운다
            highlightthickness=0,
            borderwidth=0,
            padx=12,
            pady=10,
            background=self._palette["console"],
            foreground=self._palette["console_text"],
            insertbackground="#E5E7EB",
            selectbackground="#1D4ED8",
        )
        yscroll = ttk.Scrollbar(out, orient="vertical", command=self.output.yview)
        xscroll = ttk.Scrollbar(out, orient="horizontal", command=self.output.xview)
        self.output.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)

        self.output.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")

        self.output.tag_configure("diff_add", foreground="#86EFAC")
        self.output.tag_configure("diff_del", foreground="#FDA4AF")
        self.output.tag_configure("diff_hunk", foreground="#93C5FD")
        self.output.tag_configure("diff_file", foreground="#CBD5E1")
        self.output.tag_configure("warn", foreground="#FBBF24")
        self._set_output("")

    def _path_row(self, parent: ttk.Frame, label: str, var: tk.StringVar, *, kind: str, row: int) -> None:
        r = ttk.Frame(parent, style="Card.TFrame")
        r.grid(row=row, column=0, sticky="ew", pady=4)
        r.columnconfigure(1, weight=1)

        ttk.Label(r, text=label, style="Card.TLabel", width=15).grid(row=0, column=0, sticky="w", padx=(0, 8))
        entry = ttk.Entry(r, textvariable=var, style="Path.TEntry")
        entry.grid(row=0, column=1, sticky="ew")
        entry.bind("<Return>", lambda _event: self._check())
        ttk.Button(r, text="찾기", style="Browse.TButton", command=lambda: self._browse(var, kind)).grid(
            row=0, column=2, sticky="e", padx=(8, 0)
        )

    def _build_scroll_area(self, parent: ttk.Frame, style: str, background: str) -> tuple[ttk.Frame, tk.Canvas]:
        """세로 스크롤되는 영역을 만들고 (안쪽 프레임, 캔버스)를 돌려준다. 내용이 넘칠 때만 스크롤바를 보인다."""
        area = ttk.Frame(parent, style=style)
        area.grid(row=0, column=0, sticky="nsew")
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)

        canvas = tk.Canvas(area, highlightthickness=0, borderwidth=0, background=background)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(area, orient="vertical", command=canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        canvas.configure(yscrollcommand=scrollbar.set)

        inner = ttk.Frame(canvas, style=style)
        inner.columnconfigure(0, weight=1)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")

        def sync(_event=None) -> None:
            canvas.configure(scrollregion=(0, 0, inner.winfo_reqwidth(), inner.winfo_reqheight()))
            canvas.configure(width=inner.winfo_reqwidth(), height=inner.winfo_reqheight())
            canvas.itemconfigure(window, width=max(canvas.winfo_width(), inner.winfo_reqwidth()))
            if inner.winfo_reqheight() > canvas.winfo_height() > 1:
                scrollbar.grid()
            else:
                scrollbar.grid_remove()
                canvas.yview_moveto(0)

        inner.bind("<Configure>", sync)
        canvas.bind("<Configure>", sync)

        def on_wheel(event: tk.Event) -> str | None:
            if inner.winfo_reqheight() <= canvas.winfo_height():
                return None
            step = -1 if (getattr(event, "delta", 0) > 0 or getattr(event, "num", 0) == 4) else 1
            canvas.yview_scroll(step * 3, "units")
            return "break"

        # 마우스가 이 영역 위에 있을 때만 휠로 스크롤한다(다른 영역의 스크롤과 겹치지 않게).
        def bind_wheel(_event=None) -> None:
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                canvas.bind_all(seq, on_wheel)

        def unbind_wheel(_event=None) -> None:
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                canvas.unbind_all(seq)

        area.bind("<Enter>", bind_wheel)
        area.bind("<Leave>", unbind_wheel)

        return inner, canvas

    def _toggle_settings(self) -> None:
        opened = bool(self.settings_side.winfo_manager())
        if opened:
            self.settings_side.grid_remove()
        else:
            self.settings_side.grid()
        self.btn_settings.configure(text="세부 설정 열기" if opened else "세부 설정 닫기")

    # -- 화면 상태 ---------------------------------------------------------

    def _show_advice(self, advice: Advice) -> None:
        self.advice = advice
        self.headline.configure(text=advice.headline, foreground=_TONE_COLORS[advice.tone])
        for label, items in ((self.advice_lines, advice.lines), (self.advice_notes, advice.notes)):
            label.configure(text="\n".join(f"• {item}" for item in items))
            if items:
                label.grid()
            else:
                label.grid_remove()
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        busy = self._checking or self._writing
        found = self._last_check.report if self._last_check else None
        can_apply = found is not None and found.ok and found.changed and not found.unwritable
        self.btn_apply.configure(state="normal" if can_apply and not busy else "disabled")
        # 지금 누를 버튼 하나만 강조한다.
        self.btn_browse_pack.configure(style="Secondary.TButton" if can_apply else "Primary.TButton")
        for button in (self.btn_check, self.btn_undo):
            button.configure(state="disabled" if busy else "normal")
        # 쓰는 동안에는 대상을 바꾸지 못하게 한다. 검사는 언제든 다른 폴더로 바꿔 다시 할 수 있다.
        for widget in (self.btn_browse_pack, self.pack_entry):
            widget.configure(state="disabled" if self._writing else "normal")
        for choice in (self.pack_choice, self.original_choice):
            choice.configure(state="disabled" if self._writing else "readonly")
        if self._applied:
            self.btn_undo.grid()
        else:
            self.btn_undo.grid_remove()
        if busy:
            self.progress.pack(side="right")
            self.progress.start(10)
        else:
            self.progress.stop()
            self.progress.pack_forget()

    def _fill(self, values: list[tuple[tk.StringVar, str]]) -> None:
        self._filling = True
        try:
            for var, value in values:
                var.set(value)
        finally:
            self._filling = False

    def _on_target_changed(self, *also_clear: tk.StringVar) -> None:
        """고칠 대상을 바꾸면 이전 모드팩에서 찾거나 고른 것을 모두 지운다. 남으면 엉뚱한 모드팩을 고치게 된다."""
        if self._filling:
            return
        self._job += 1  # 이전 대상을 검사하던 결과는 버린다
        self._checking = False
        self._last_check = None
        self._fill([(var, "") for var in (*also_clear, self.instance_root, self.game_path, self.tool_root)])
        self.original_root.set(_NO_ORIGINAL)
        self.original_row.grid_remove()
        self.pack_row.grid_remove()
        self._set_output("")
        self.status.set("준비됨")
        chosen = self.pack_root.get().strip() or self.ini_path.get().strip()
        self._show_advice(_NOT_CHECKED if chosen else _WELCOME)

    def _on_option_changed(self) -> None:
        if self._last_check or self._checking:
            self._check()

    def _show_original_choices(self, candidates: tuple[str, ...]) -> None:
        if self.original_root.get() != _NO_ORIGINAL:
            return  # 이미 골랐다. 고른 것을 되돌릴 수 있게 목록을 그대로 둔다.
        if candidates:
            self.original_choice.configure(values=[_NO_ORIGINAL, *candidates])
            self.original_row.grid()
        else:
            self.original_row.grid_remove()

    def _close(self) -> None:
        if not self._writing:  # 쓰는 도중에 끝나면 일부 파일만 새 경로가 된다
            self.destroy()

    def open_pack(self, folder: Path | str) -> None:
        self.pack_root.set(str(folder))
        self._check()

    def _browse_pack(self) -> None:
        path = filedialog.askdirectory(title="모드팩 폴더 선택")
        if path:
            self.open_pack(Path(path))

    def _browse(self, var: tk.StringVar, kind: str) -> None:
        if kind == "ini":
            path = filedialog.askopenfilename(
                title="ModOrganizer.ini 선택",
                filetypes=[("INI", "*.ini"), ("All files", "*.*")],
            )
        elif kind == "json":
            path = filedialog.askopenfilename(
                title="args JSON 선택",
                filetypes=[("JSON", "*.json"), ("All files", "*.*")],
            )
        else:
            path = filedialog.askdirectory(title="폴더 선택")
        if path:
            var.set(path)
            self._check()

    def _tag_for_line(self, line: str) -> str | None:
        if line.startswith("[warn]") or "[warn]" in line or line.startswith("- warn:"):
            return "warn"
        if line.startswith("    - "):
            return "diff_del"
        if line.startswith("    + "):
            return "diff_add"
        if line.startswith(("- ", "+ ")):
            return None
        if line.startswith("@@"):
            return "diff_hunk"
        if line.startswith("+++ ") or line.startswith("--- "):
            return "diff_file"
        if line.startswith("+") and not line.startswith("+++"):
            return "diff_add"
        if line.startswith("-") and not line.startswith("---"):
            return "diff_del"
        return None

    def _set_output(self, text: str) -> None:
        if text:
            self.details.grid()
            self.update_idletasks()  # 크기가 정해져야 아래에서 요약 위치로 스크롤된다
        else:
            self.details.grid_remove()
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        for line in text.splitlines(True):
            tag = self._tag_for_line(line)
            if tag:
                self.output.insert("end", line, tag)
            else:
                self.output.insert("end", line)
        self.output.configure(state="disabled")
        # 무엇이 바뀌는지부터 보이게 요약을 맨 위에 둔다. 요약이 없으면 처음부터 보여 준다.
        self.output.yview("1.0")
        for heading in (_PREVIEW_HEADING, _RESULT_HEADING):
            found = self.output.search(heading, "1.0", "end")
            if found:
                self.output.yview(found)
                break

    def _copy_output(self) -> None:
        try:
            text = self.output.get("1.0", "end").rstrip("\n")
            self.clipboard_clear()
            self.clipboard_append(text)
            self.status.set("출력 복사됨")
        except Exception:
            self.status.set("복사 실패")

    def _snapshot_inputs(self, dry_run: bool, force: bool = False) -> dict:
        """Tk 변수는 메인 스레드에서만 읽는다. 작업 스레드에는 이 스냅샷만 넘긴다."""

        def opt_path(var: tk.StringVar) -> Path | None:
            v = var.get().strip()
            return Path(v).expanduser() if v else None

        return {
            "dry_run": dry_run,
            "force": force,
            "external_configs": bool(self.external_configs.get()),
            "pack": self.pack_root.get().strip(),
            "ini": opt_path(self.ini_path),
            "instance_root": opt_path(self.instance_root),
            "game_path": opt_path(self.game_path),
            "tool_root": opt_path(self.tool_root),
            "original_root": None if self.original_root.get() == _NO_ORIGINAL else opt_path(self.original_root),
            "args_json": opt_path(self.args_json),
            "edition": self.edition.get().strip() or "auto",
            "language": self.lang.get().strip() or "korean",
            "apply_arg_presets": bool(self.apply_arg_presets.get()),
            "overwrite_existing_args": bool(self.overwrite_existing_args.get()),
            "auto_add_missing": bool(self.auto_add_missing.get()),
            "behavior_engine_auto_detect": bool(self.behavior_engine_auto_detect.get()),
            "skip_pandora": bool(self.skip_pandora.get()),
            "skip_nemesis": bool(self.skip_nemesis.get()),
            "backup": not bool(self.no_backup.get()),
        }

    @staticmethod
    def _patch_job(
        inputs: dict, confirmed: PatchReport | None = None
    ) -> tuple[DiscoveredPaths, _PreviewContext, PatchReport]:
        # INI를 직접 골랐으면 모드팩도 그 INI로 정한다. 다른 모드팩의 폴더와 섞이면 엉뚱한 경로를 쓴다.
        ini = inputs["ini"]
        if ini is not None and ini.name.lower() != "modorganizer.ini":
            raise ValueError(f"MO2의 설정 파일이 아닙니다. ModOrganizer.ini를 골라 주세요: {ini}")
        if ini is not None and not ini.is_file():
            raise FileNotFoundError(f"고른 INI 파일이 없습니다: {ini}")
        if ini is None:
            search = find_pack(inputs["pack"])
            if search.ini is None:
                raise _PackNotChosenError(search)
            ini = search.ini
        ini = Path(os.path.abspath(ini))
        discovered = discover_from_root(pack_of(ini.parent), edition=inputs["edition"], ini_path=ini)

        mo2_status = check_mo2_status(ini)
        if not inputs["dry_run"] and mo2_status.same_instance and not inputs["force"]:
            raise _Mo2RunningError("이 모드팩의 MO2가 실행 중입니다.")

        edition = inputs["edition"] if inputs["edition"] != "auto" else discovered.edition
        instance_root = inputs["instance_root"] or discovered.instance_root
        game_path = inputs["game_path"] or discovered.game_path
        tool_root = inputs["tool_root"] or discovered.tool_root

        args_overrides: dict[str, str] = {}
        if inputs["args_json"]:
            try:
                raw = json.loads(inputs["args_json"].read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise ValueError(f"arguments JSON을 읽지 못했습니다: {e}") from e
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(k, str) and isinstance(v, str):
                        args_overrides[k.strip().lower()] = v

        skip_auto_add_titles: list[str] = []
        if inputs["skip_pandora"]:
            skip_auto_add_titles.append("Pandora Behaviour Engine+")
        if inputs["skip_nemesis"]:
            skip_auto_add_titles.append("Nemesis")

        options = PatchOptions(
            original_root=inputs["original_root"],
            apply_arg_presets=inputs["apply_arg_presets"],
            overwrite_existing_args=inputs["overwrite_existing_args"],
            auto_add_missing=inputs["auto_add_missing"],
            behavior_engine_auto_detect=inputs["behavior_engine_auto_detect"],
            skip_auto_add_titles=tuple(skip_auto_add_titles),
            skip_arg_preset_titles=("Pandora Behaviour Engine+",) if inputs["skip_pandora"] else (),
            language=inputs["language"],
            edition=edition,
            dry_run=inputs["dry_run"],
            external_configs=inputs["external_configs"],
            backup=inputs["backup"],
            non_interactive=True,
            args_overrides=args_overrides,
        )

        # 쓴 뒤에 오류가 나면 되돌릴 기록을 잃는다. 읽을 것은 쓰기 전에 모두 읽는다.
        executables = inspect_custom_executables(ini)
        report = patch_modorganizer_ini(
            ini_path=ini,
            instance_root=instance_root,
            game_path=game_path,
            tool_root=tool_root,
            options=options,
            confirmed=confirmed,
        )
        context = _PreviewContext(
            ini_path=ini,
            instance_root=instance_root,
            game_path=game_path,
            tool_root=tool_root,
            executables=executables,
            behavior_engine_auto_detect=inputs["behavior_engine_auto_detect"],
            mo2_status=mo2_status,
            missing_indices=frozenset(e.index for e in report.missing_binaries),
        )
        return discovered, context, report

    # -- 검사, 적용, 되돌리기 -------------------------------------------------

    def _in_background(self, work: Callable, done: Callable, failed: Callable[[Exception], None]) -> None:
        """work를 작업 스레드에서 돌리고 결과를 메인 스레드로 넘긴다. 그 사이 새 작업을 시작했으면 결과를 버린다."""
        self._job += 1
        job = self._job

        def deliver(callback: Callable, value: object) -> None:
            if job == self._job:
                callback(value)

        def worker() -> None:
            try:
                result = work()
            except Exception as e:
                # except 블록이 끝나면 e가 지워지므로 기본 인자로 묶어 둔다.
                self.after(0, lambda exc=e: deliver(failed, exc))
                return
            self.after(0, lambda: deliver(done, result))

        threading.Thread(target=worker, daemon=True).start()

    def _check(self, then: Callable[[], None] | None = None) -> None:
        """파일을 바꾸지 않고 검사한다. 고칠 것이 있는지 보여 준 뒤 then을 부른다."""
        if self._writing:
            return
        inputs = self._snapshot_inputs(dry_run=True)
        self._checking = True
        self._last_check = None
        self.status.set("검사하는 중...")
        self._show_advice(_CHECKING)

        def done(result: tuple) -> None:
            self._on_checked(inputs, *result)
            if then:
                then()

        self._in_background(lambda: self._patch_job(inputs), done, self._on_check_failed)

    def _on_checked(
        self, inputs: dict, discovered: DiscoveredPaths, context: _PreviewContext, report: PatchReport
    ) -> None:
        self._checking = False
        found = {
            "ini": (self.ini_path, context.ini_path),
            "instance_root": (self.instance_root, context.instance_root),
            "game_path": (self.game_path, context.game_path),
            "tool_root": (self.tool_root, context.tool_root),
        }
        empty = [(var, str(path)) for var, path in found.values() if path is not None and not var.get().strip()]
        # 모드팩 안쪽이나 바깥쪽 폴더를 골랐으면 실제로 검사한 모드팩을 보여 준다.
        self._fill([(self.pack_root, str(discovered.root)), *empty])
        self.pack_row.grid_remove()
        self._show_original_choices(report.original_candidates)
        self._last_check = _Check(
            inputs={
                **inputs,
                "pack": self.pack_root.get().strip(),
                **{name: path for name, (_, path) in found.items()},
            },
            context=context,
            report=report,
        )
        self._set_output(
            _format_run_output(
                dry_run=True, context=context, discovery_warnings=discovered.warnings, report=report
            )
        )
        self.status.set("검사 완료")
        running = context.mo2_status is not None and context.mo2_status.same_instance
        self._show_advice(describe_check(report, mo2_running=running))

    def _on_check_failed(self, exc: Exception) -> None:
        self._checking = False
        self._set_output("")
        if isinstance(exc, _PackNotChosenError):
            self.status.set("폴더 확인 필요")
            if exc.search.choices:
                self.pack_choice.configure(values=[str(path) for path in exc.search.choices])
                self.pack_choice.set("")
                self.pack_row.grid()
            self._show_advice(describe_search(exc.search))
            return
        self.status.set("오류")
        self._show_advice(Advice("bad", "검사하지 못했습니다", (str(exc),)))

    def _apply(self) -> None:
        if self._last_check and self._last_check.inputs == self._snapshot_inputs(dry_run=True):
            self._confirm_apply()
        else:
            self._check(then=self._confirm_apply)

    def _confirm_apply(self) -> None:
        check = self._last_check
        if check is None or not check.report.ok or not check.report.changed or check.report.unwritable:
            return  # 방금 다시 검사한 결과가 화면에 나와 있다
        target = str(check.context.ini_path)
        changes = "\n".join(f"• {line}" for line in change_lines(check.report))
        if check_mo2_status(check.context.ini_path).same_instance:
            if messagebox.askyesno(
                "MO2가 켜져 있습니다",
                f"{target}\n\n{changes}\n\n"
                "MO2는 종료할 때 ModOrganizer.ini를 다시 써서 지금 고친 내용을 덮어씁니다.\n"
                "'아니요'를 누르고 MO2를 종료한 뒤 다시 적용하는 것을 권장합니다.\n\n"
                "그래도 지금 적용할까요?",
                icon="warning",
                default="no",
            ):
                self._write(force=True)
            return
        kept = "고치기 전 파일은 .bak으로 남습니다. " if check.inputs["backup"] else ""
        if messagebox.askokcancel(
            "적용할까요?", f"{target}\n\n{changes}\n\n{kept}적용한 뒤 '되돌리기'로 되돌릴 수 있습니다."
        ):
            self._write(force=False)

    def _write(self, *, force: bool) -> None:
        confirmed = self._last_check.report
        inputs = {**self._last_check.inputs, "dry_run": False, "force": force}
        self._writing = True
        self.status.set("고치는 중...")
        self._show_advice(_WRITING)
        self._in_background(
            lambda: self._patch_job(inputs, confirmed), lambda result: self._on_written(*result), self._on_write_failed
        )

    def _on_written(self, discovered: DiscoveredPaths, context: _PreviewContext, report: PatchReport) -> None:
        self._writing = False
        self._last_check = None  # 파일이 바뀌었으니 다음 적용 전에 다시 검사한다
        if report.files:
            self._applied.append(report.files)
        self._set_output(
            _format_run_output(
                dry_run=False, context=context, discovery_warnings=discovered.warnings, report=report
            )
        )
        self.status.set("적용 완료" if report.ok else "적용하지 못함")
        self._show_advice(describe_applied(report))

    def _on_write_failed(self, exc: Exception) -> None:
        self._writing = False
        if isinstance(exc, _Mo2RunningError):  # 확인하는 사이에 MO2를 켰다
            self._show_advice(describe_check(self._last_check.report, mo2_running=True))
            self._confirm_apply()
            return
        if isinstance(exc, PlanChangedError):  # 확인받은 것과 다른 내용은 쓰지 않고 다시 보여 준다
            self._check(then=self._confirm_apply)
            return
        self.status.set("오류")
        self._show_advice(Advice("bad", "적용하지 못했습니다", (str(exc),)))

    def _undo_apply(self) -> None:
        files = self._applied[-1]
        text = f"고친 파일 {len(files)}개를 적용하기 전 내용으로 되돌립니다.\n\n" + "\n".join(f"• {f.path}" for f in files)
        changed = [f.path.name for f in files if f.changed_since()]
        if changed:
            text += (
                f"\n\n적용한 뒤에 다른 프로그램이 바꾼 파일이 있습니다: {', '.join(changed)}\n"
                "되돌리면 그 뒤에 바뀐 내용도 사라집니다. 지금 내용은 .bak으로 남겨 둡니다."
            )
        if any(f.path.name.lower() == "modorganizer.ini" and check_mo2_status(f.path).same_instance for f in files):
            text += "\n\nMO2가 켜져 있습니다. MO2를 종료한 뒤 되돌려야 다시 덮어쓰이지 않습니다."
        if not messagebox.askokcancel("되돌릴까요?", text):
            return
        self._last_check = None
        try:
            undo(files)
        except OSError as e:
            self.status.set("되돌리지 못함")
            self._show_advice(Advice("bad", "되돌리지 못했습니다", (str(e), "그 파일을 쓰는 프로그램을 닫고 다시 눌러 주세요.")))
            return
        self._applied.pop()
        self._set_output("")
        self.status.set("되돌리기 완료")
        self._show_advice(Advice("good", "되돌렸습니다", (f"파일 {len(files)}개가 적용하기 전 내용으로 돌아왔습니다.",)))


def _pack_around_exe() -> Path | None:
    """exe를 모드팩 안에 두고 켰으면 그 모드팩."""
    found = pack_above(Path(sys.executable).parent) if getattr(sys, "frozen", False) else None
    return found[0] if found else None


def main() -> None:
    app = _App()
    pack = _pack_around_exe()
    if pack is not None:
        app.after(0, lambda: app.open_pack(pack))
    app.mainloop()


if __name__ == "__main__":
    main()
