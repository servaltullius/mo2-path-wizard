from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import chain
from pathlib import Path
from tkinter import filedialog, ttk

from mo2_path_wizard import __version__, shell
from mo2_path_wizard.advice import Change, Task, Verdict, describe, windows_path
from mo2_path_wizard.fileio import WrittenFile, undo
from mo2_path_wizard.look import Look, app_icon_png
from mo2_path_wizard.packs import PackSearch, pack_above, packs_in
from mo2_path_wizard.patcher import PlanChangedError
from mo2_path_wizard.repair import (
    Mo2RunningError,
    Options,
    Outcome,
    PackNotChosenError,
    Target,
    inspect,
    mo2_is_running,
    repair,
)
from mo2_path_wizard.runlog import PREVIEW_HEADING, RESULT_HEADING
from mo2_path_wizard.widgets import INSET, Page, Panel, Row, Stop, shorten

_LANGUAGES = {
    "korean": "한국어", "english": "영어", "japanese": "일본어", "chinese": "중국어", "french": "프랑스어", "german": "독일어",
    "italian": "이탈리아어", "spanish": "스페인어", "polish": "폴란드어", "russian": "러시아어",
}  # fmt: skip
_ENGINES = {
    "auto": "쓰는 것에 맞추기", "pandora": "Pandora만", "nemesis": "Nemesis만", "both": "둘 다", "none": "추가하지 않기",
}  # fmt: skip
_ARGUMENTS = {"keep": "바꾸지 않기", "fill": "비어 있을 때만 넣기", "replace": "모두 권장값으로 바꾸기"}
_EDITIONS = {"auto": "자동", "sse": "SE / AE", "vr": "VR", "le": "LE"}
_MOST_ITEMS = 60  # 펼쳤을 때 보이는 줄. 나머지는 기록에 있다


@dataclass
class _Known:
    """목록에 있는 모드팩. outcome은 다시 검사하지 않고 바로 보여 줄 수 있는 결과다."""

    target: Target  # 이 모드팩에서 고른 폴더를 다시 열 때도 쓴다
    tone: str = "plain"
    status: str = "검사하는 중"
    outcome: Outcome | None = None


@dataclass(frozen=True)
class _Applied:
    pack: Path
    target: Target
    files: tuple[WrittenFile, ...]


class App(tk.Tk):
    """화면은 한 번에 하나다. 상태가 바뀌면 그 상태의 화면을 새로 그린다."""

    def __init__(self) -> None:
        shell.use_real_pixels()
        super().__init__()
        self.withdraw()  # 다 그린 뒤에 보여 준다
        self.title(f"MO2 Path Wizard {__version__}")
        self.look = Look(self, dark=shell.prefers_dark())
        self._icons = [tk.PhotoImage(master=self, data=app_icon_png(size), format="png") for size in (16, 32, 48)]
        self.iconphoto(True, *self._icons)

        self.target = Target()
        self.options = Options()
        self.outcome: Outcome | None = None  # 화면에 보이는 결과
        self.verdict: Verdict | None = None
        self.busy = ""  # "checking" 또는 "writing"
        self.known: dict[Path, _Known] = {}
        self.searching = False
        self.applied: list[_Applied] = []  # 고칠 때마다 쌓고, 마지막 것부터 되돌린다
        self._done = False  # outcome이 고친 결과인지
        self._job = 0  # 가장 최근에 시작한 작업. 그 전에 시작한 작업의 결과는 버린다
        self._survey = 0
        self._free = threading.Event()  # 사용자가 기다리는 작업이 없을 때만 목록의 모드팩을 검사한다
        self._free.set()
        self._screen: Callable[[], None] = self.show_home
        self._list: ttk.Frame | None = None  # 모드팩 목록을 그린 자리. 다른 화면을 띄우면 page.body와 달라진다
        self._rows: dict[Path, tuple[Row, dict[str, tk.Label]]] = {}
        self._watch: str | None = None
        self._close_overlay: Callable[[], None] | None = None  # 기록, 설정, 질문을 보고 있으면 닫는 방법
        self._before_settings: tuple[Target, Options] | None = None

        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self.configure(background=self.look.colors.surface)
        self.panel = Panel(self, self.look, motion=shell.wants_motion())
        self.panel.grid(row=0, column=0, sticky="nsew")
        self.page = Page(self, self.look)
        self.page.grid(row=0, column=1, sticky="nsew")
        self._fit_to_screen()
        self.show_home()

        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _event: self._go_back())
        self.bind("<F5>", lambda _event: self._check_again())
        self.bind("<Control-o>", lambda _event: self._browse_pack())
        self.bind("<Control-v>", lambda _event: self._paste())
        self.bind_class("TButton", "<Return>", lambda event: event.widget.invoke())
        self.bind_all("<FocusIn>", lambda event: isinstance(event.widget, tk.Widget) and self.page.see(event.widget), add="+")
        self.update_idletasks()
        shell.paint_title_bar(self, self.look.colors.surface, dark=self.look.dark)
        self._stop_drops = shell.accept_drops(self, self._on_drop)
        self.deiconify()

    def _fit_to_screen(self) -> None:
        px = self.look.px
        width, height = (int(size * 0.94) for size in shell.work_area(self))
        wide, tall = min(px(1060), width), min(px(720), height)
        self.minsize(min(px(860), width), min(px(560), height))
        self.geometry(f"{wide}x{tall}+{(width - wide) // 2 + px(12)}+{(height - tall) // 2}")

    def destroy(self) -> None:
        self._survey += 1
        self._free.set()
        self._stop_watching()
        self._stop_drops()
        super().destroy()

    def _close(self) -> None:
        if self.busy != "writing":  # 쓰는 도중에 끝나면 일부 파일만 새 경로가 된다
            self.destroy()

    # -- 작업 스레드 --------------------------------------------------------

    def _post(self, call: Callable[[], None]) -> None:
        """작업 스레드에서 화면을 바꿀 때 쓴다. 그 사이 창을 닫았으면 아무 일도 하지 않는다."""
        try:
            self.after(0, call)
        except (RuntimeError, tk.TclError):
            pass

    def _start(self, work: Callable[[], object], done: Callable, failed: Callable[[Exception], None]) -> None:
        """work를 작업 스레드에서 돌린다. 그 사이 새 작업을 시작했으면 결과를 버린다."""
        self._job += 1
        job = self._job
        self._free.clear()

        def deliver(callback: Callable, value: object) -> None:
            if job == self._job:
                self.busy = ""
                self._free.set()
                callback(value)

        def worker() -> None:
            try:
                result = work()
            except Exception as e:  # noqa: BLE001 어떤 오류든 화면에 알린다
                # except 블록이 끝나면 e가 지워지므로 기본 인자로 묶어 둔다.
                self._post(lambda exc=e: deliver(failed, exc))
                return
            self._post(lambda: deliver(done, result))

        threading.Thread(target=worker, daemon=True).start()

    # -- 첫 화면 ------------------------------------------------------------

    def show_home(self) -> None:
        self._leave()
        self.target, self.outcome, self.verdict = Target(), None, None
        self._screen = self.show_home
        self.panel.show(
            "plain",
            "끊긴 경로를 찾아\n새 위치로 이어 줍니다",
            "모드팩을 옮기거나 복사하면 MO2와 툴 설정에 옛 위치가 남습니다.\n\n검사만으로는 어떤 파일도 바뀌지 않습니다.",
            stops=(Stop("옮기기 전 위치"), Stop("지금 위치")),
        )
        self._list = self.page.begin(
            "이 PC의 모드팩",
            "고칠 모드팩을 고르세요.",
            tools=(("다시 찾기", self.search_this_pc, ""), ("설정", self.show_settings, "")),
        )
        self._draw_known()
        self._home_bar()

    def _home_bar(self) -> None:
        text = "목록에 없으면 모드팩 폴더를 이 창에 끌어다 놓거나 직접 고르세요."
        self.page.bar(text, *self._undo_button(), ("폴더 고르기", self._browse_pack, "Primary"))

    def _draw_known(self) -> None:
        body = self._list
        if body is not self.page.body:
            return
        for child in body.winfo_children():
            child.destroy()
        self._rows = {}
        for root, known in self.known.items():
            self._rows[root] = self._pack_row(body, root, lambda root=root: self._open_known(root))
            self._paint_status(root, known)
        if self.searching:
            self._note(body, "모드팩을 찾는 중입니다…", gap=14)
        elif not self.known:
            self._note(body, "모드팩을 찾지 못했습니다.", "Strong", gap=14)
            text = "네트워크 드라이브나 깊은 폴더 안에 있으면 여기에 나오지 않습니다. 아래 버튼으로 ModOrganizer.exe가 있는 폴더를 고르세요."
            self._note(body, text, gap=4)

    def _note(self, parent: ttk.Frame, text: str, style: str = "Muted", *, gap: int = 0) -> None:
        """줄이 아닌 글. 줄 안의 글과 왼쪽을 맞춘다."""
        self.page.text(parent, text, style).pack(anchor="w", padx=self.look.px(INSET), pady=(self.look.px(gap), 0))

    def _pack_row(self, parent: ttk.Frame, root: Path, open_it: Callable[[], None]) -> tuple[Row, dict[str, tk.Label]]:
        look, px = self.look, self.look.px
        row = Row(parent, look, open_it)
        row.pack(fill="x")
        row.columnconfigure(1, weight=1)
        mark = row.label(image=look.dot(12, None, look.colors.muted, 2))
        mark.grid(row=0, column=0, rowspan=2, padx=(0, px(14)))
        row.label(text=root.name or str(root), font=look.strong).grid(row=0, column=1, sticky="w")
        place = row.label(font=look.small, color=look.colors.muted)
        place.grid(row=1, column=1, sticky="ew")

        def fit(event: tk.Event) -> None:
            place.configure(text=shorten(windows_path(root), lambda text: look.small.measure(text) <= event.width))

        place.bind("<Configure>", fit)
        status = row.label(font=look.body)
        status.grid(row=0, column=2, rowspan=2, padx=px(12))
        row.label(image=look.icon("open", 16, look.colors.muted)).grid(row=0, column=3, rowspan=2)
        ttk.Frame(parent, style="Line.TFrame", height=1).pack(fill="x", padx=px(INSET))
        return row, {"mark": mark, "status": status}

    def _paint_status(self, root: Path, known: _Known) -> None:
        if self._list is not self.page.body or root not in self._rows:
            return
        look, c = self.look, self.look.colors
        color = {"fix": c.warn, "attention": c.warn, "good": c.good, "bad": c.bad}.get(known.tone, c.muted)
        labels = self._rows[root][1]
        whole = known.tone == "good"
        labels["mark"].configure(image=look.dot(12, color if whole else None, color, 2.4))
        labels["status"].configure(text=known.status, foreground=color)

    def search_this_pc(self) -> None:
        """이 PC의 모드팩을 찾아 하나씩 검사한다. 파일은 바꾸지 않는다."""
        self._survey += 1
        survey, options = self._survey, self.options
        before = {root: known.target for root, known in self.known.items()}  # 직접 고른 모드팩은 찾는 곳 밖에 있을 수 있다
        self.known.clear()
        self.searching = True
        self._draw_known()
        found: queue.SimpleQueue[tuple[Path, Target] | None] = queue.SimpleQueue()

        def tell(call: Callable[[], None]) -> None:
            self._post(lambda: survey == self._survey and call())

        def find() -> None:
            seen: set[Path] = set()
            try:
                chosen = ((root, target.ini) for root, target in before.items() if target.ini.is_file())
                for root, ini in chain(packs_in(shell.places_to_search()), chosen):
                    if survey != self._survey:
                        break
                    if root in seen:
                        continue
                    seen.add(root)
                    target = before.get(root)
                    if target is None or not target.ini.is_file():
                        target = Target(ini=ini)
                    tell(lambda root=root, target=target: self.known.setdefault(root, _Known(target)) and self._draw_known())
                    found.put((root, target))
            finally:
                found.put(None)
                tell(self._on_search_finished)

        def check() -> None:
            while (pack := found.get()) is not None:
                self._free.wait()
                if survey != self._survey:
                    return
                root, target = pack
                try:
                    outcome = inspect(target, options)
                    verdict = describe(outcome.report)
                    result = verdict.tone, verdict.status, outcome
                except Exception:  # noqa: BLE001 목록에는 상태만 적고, 이유는 고른 뒤에 보여 준다
                    result = "bad", "검사하지 못함", None
                tell(lambda root=root, result=result: self._on_surveyed(root, *result))

        for work in (find, check):
            threading.Thread(target=work, daemon=True).start()

    def _on_search_finished(self) -> None:
        self.searching = False
        self._draw_known()

    def _on_surveyed(self, root: Path, tone: str, status: str, outcome: Outcome | None) -> None:
        if self.known[root].tone == "plain":  # 그 사이 사용자가 열어 검사하거나 고쳤으면 그 결과가 더 새것이다
            self._remember(root, tone, status, outcome)

    def _remember(self, root: Path, tone: str, status: str, outcome: Outcome | None = None) -> None:
        known = self.known.get(root)
        if known:
            known.tone, known.status, known.outcome = tone, status, outcome
            self._paint_status(root, known)

    # -- 모드팩 고르기 --------------------------------------------------------

    def open_pack(self, folder: Path | str) -> None:
        if self.busy == "writing":
            return
        path = Path(folder)
        self.target = Target(ini=path) if path.name.lower() == "modorganizer.ini" else Target(pack=str(folder))
        self.check()

    def _open_known(self, root: Path) -> None:
        known = self.known[root]
        self.target = known.target
        if known.outcome and known.outcome.options == self.options:
            self._on_checked(known.outcome)
        else:
            self.check()

    def _browse_pack(self) -> None:
        if self.busy != "writing":
            path = filedialog.askdirectory(title="모드팩 폴더 고르기", mustexist=True)
            if path:
                self.open_pack(Path(path))

    def _on_drop(self, paths: list[str]) -> None:
        if paths:
            self.open_pack(paths[0])

    def _paste(self) -> None:
        """복사한 폴더 경로를 붙여 넣으면 그 모드팩을 연다."""
        try:
            text = self.clipboard_get().strip()
        except tk.TclError:
            return  # 글이 아닌 것을 복사했다
        if text and "\n" not in text:
            self.open_pack(text)

    # -- 검사 ---------------------------------------------------------------

    def check(self, notice: str = "") -> None:
        """파일을 바꾸지 않고 검사한다. notice는 결과 화면 아래에 함께 보여 줄 말이다."""
        self._leave()
        target, options = self.target, self.options
        self.outcome = self.verdict = None
        self._screen = self.check
        self.panel.show(
            "plain",
            "경로를 따라가 보고 있습니다",
            "파일은 바꾸지 않습니다.",
            stops=(Stop("검사 시작"), Stop("검사하는 모드팩", windows_path(target.ini.parent if target.ini else target.pack))),
            link="moving",
            back=("모드팩 목록", self.show_home),
        )
        self.page.begin("검사하는 중입니다", "모드가 많으면 몇 초 걸립니다.")
        self.page.bar("", ("그만두기", self.show_home, "Quiet"))
        self.busy = "checking"
        self._start(lambda: inspect(target, options), lambda outcome: self._on_checked(outcome, notice), self._on_check_failed)

    def _check_again(self) -> None:
        if self._screen == self.show_home:
            self.search_this_pc()
        elif self.busy != "writing":
            self.check()

    def _on_checked(self, outcome: Outcome, notice: str = "") -> None:
        self.outcome, self._done = outcome, False
        self.verdict = describe(outcome.report)
        root = Path(outcome.target.pack)
        # 윗폴더를 골랐으면 그 안의 모드팩이 바뀔 수 있다. 다시 검사할 때도 지금 본 모드팩을 본다.
        self.target = replace(outcome.asked, pack="", ini=outcome.target.ini)
        self.known.setdefault(root, _Known(self.target)).target = self.target
        self._remember(root, self.verdict.tone, self.verdict.status, outcome)
        self.show_result(notice)

    def _on_check_failed(self, exc: Exception) -> None:
        for root, known in self.known.items():
            if known.target.ini == self.target.ini:
                self._remember(root, "bad", "검사하지 못함")
        if isinstance(exc, PackNotChosenError):
            self._show_search(exc.search)
        else:
            self._show_failure("검사하지 못했습니다", "파일은 바꾸지 않았습니다.", str(exc))

    def _show_search(self, search: PackSearch) -> None:
        """고른 폴더에서 모드팩을 하나로 정하지 못했을 때."""
        self._leave()
        self._screen = lambda: self._show_search(search)
        back = ("모드팩 목록", self.show_home)
        if search.choices:
            self.panel.show("attention", f"모드팩이 {len(search.choices)}개 있습니다", "고칠 모드팩을 오른쪽에서 고르세요.", back=back)
            body = self.page.begin("어느 모드팩을 고칠까요?")
            for choice in search.choices:
                self._pack_row(body, choice, lambda choice=choice: self.open_pack(choice))
        else:
            self.panel.show("attention", search.problem, back=back)
            body = self.page.begin("이렇게 해 보세요", windows_path(search.folder or ""))
            for line in search.advice:
                self._note(body, line, gap=8)
        self.page.bar("폴더를 이 창에 끌어다 놓아도 됩니다.", *self._undo_button(), ("폴더 고르기", self._browse_pack, "Primary"))

    def _show_failure(self, headline: str, state: str, reason: str) -> None:
        self._leave()
        self._screen = lambda: self._show_failure(headline, state, reason)
        self.panel.show("bad", headline, state, back=("모드팩 목록", self.show_home))
        body = self.page.begin("이유", tools=(("설정", self.show_settings, ""),))
        self._note(body, reason)
        self.page.bar("문제를 없앤 뒤 다시 검사해 주세요.", *self._undo_button(), ("다시 검사", self.check, "Primary"))

    # -- 결과 ---------------------------------------------------------------

    def show_result(self, notice: str = "") -> None:
        outcome, verdict = self.outcome, self.verdict
        self._leave()
        self._screen = self.show_result
        here = Stop("지금 위치", windows_path(outcome.target.pack))
        stops = (here,)
        if verdict.moved:
            stops = Stop("옮기기 전 위치", verdict.moved[0]), replace(here, path=verdict.moved[1])
        self.panel.show(
            verdict.tone, verdict.headline, verdict.text, stops=stops,
            link="whole" if self._done and verdict.tone == "good" else "broken", back=("모드팩 목록", self.show_home),
        )  # fmt: skip

        needs_user = verdict.tone == "attention"
        what = "고친 것" if self._done else {"fix": "고칠 것", "attention": "확인할 것"}.get(verdict.tone, "확인한 것")
        body = self.page.begin(
            f"{Path(outcome.target.pack).name or outcome.target.pack}에서 {what}",
            windows_path(outcome.target.ini),
            tools=(
                ("다시 검사", self.check, ""),
                ("폴더 열기", lambda: shell.open_with_explorer(outcome.target.ini.parent), ""),
                ("기록", self.show_log, ""),
                ("설정", self.show_settings, ""),
            ),
        )
        if verdict.tone == "bad":
            self._note(body, "자세한 내용은 '기록'에 있습니다.")
        if needs_user:
            self._draw_tasks(body, verdict)
            if verdict.changes:
                self._note(body, "추가할 수 있는 것", "Heading", gap=24)
        for change in verdict.changes:
            self._change_row(body, change, fine=self._done)
        if verdict.tone == "good" and not verdict.changes:
            for change in self._facts():
                self._change_row(body, change, fine=True)
        if verdict.tasks and not needs_user:
            self._note(body, "직접 확인할 것", "Heading", gap=24)
            self._draw_tasks(body, verdict)
        if outcome.asked.original_root:
            self._draw_original_choice(body, outcome.asked.original_root)
        if verdict.kept:
            text = "다른 모드팩의 경로로 보여 그대로 두었습니다: " + ", ".join(verdict.kept)
            self._note(body, text, "Small", gap=18)
        self._result_bar(notice)

    def _change_row(self, parent: ttk.Frame, change: Change, *, fine: bool) -> None:
        look, px, c = self.look, self.look.px, self.look.colors
        details = ttk.Frame(parent, padding=(px(INSET), 0, 0, px(12)))

        def toggle() -> None:
            opened = bool(details.winfo_manager())
            if opened:
                details.pack_forget()
            else:
                if not details.winfo_children():
                    self._draw_items(details, change)
                details.pack(fill="x", after=row)
            arrow.configure(image=look.icon("down" if opened else "up", 16, c.muted))

        row = Row(parent, look, toggle if change.items else None)
        row.pack(fill="x")
        row.columnconfigure(1, weight=1)
        mark = look.icon("check", 16, c.good) if fine else look.dot(12, None, c.warn, 2.4)
        row.columnconfigure(0, minsize=px(30))
        row.label(image=mark).grid(row=0, column=0, sticky="w")
        row.label(text=change.title, font=look.strong).grid(row=0, column=1, sticky="w")
        summary = row.label(color=c.muted)
        summary.grid(row=1, column=1, sticky="w", pady=(px(2), 0))
        self.page.wrap(summary, change.summary, look.body, indent=46)
        arrow = row.label()
        arrow.grid(row=0, column=2)
        if change.items:
            arrow.configure(image=look.icon("down", 16, c.muted))
        ttk.Frame(parent, style="Line.TFrame", height=1).pack(fill="x", padx=px(INSET))

    def _draw_items(self, parent: ttk.Frame, change: Change) -> None:
        px = self.look.px
        for item in change.items[:_MOST_ITEMS]:
            block = ttk.Frame(parent, padding=(px(26), px(6), 0, px(4)))
            block.pack(fill="x")
            block.columnconfigure(1, weight=1)
            ttk.Label(block, text=item.name).grid(row=0, column=0, columnspan=2, sticky="w")
            both = (("전", item.before), ("후", item.after)) if item.before else (("", item.after),)
            for line, (name, value) in enumerate(both, 1):
                if value:
                    ttk.Label(block, text=name, style="Small.TLabel").grid(row=line, column=0, sticky="nw", padx=(0, px(8) if name else 0))
                    self.page.text(block, value, "Small", indent=80).grid(row=line, column=1, sticky="w")
        if len(change.items) > _MOST_ITEMS:
            text = f"외 {len(change.items) - _MOST_ITEMS}개는 '기록'에서 볼 수 있습니다."
            self.page.text(parent, text, "Small").pack(anchor="w", padx=px(26))

    def _facts(self) -> list[Change]:
        """고칠 것이 없을 때 무엇을 보고 그렇게 판단했는지."""
        report, target = self.outcome.report, self.outcome.target
        folders = ("게임 폴더", target.game_path), ("모드 폴더", target.instance_root)
        return [
            Change(f"실행 항목 {report.executable_count}개", "실행 파일이 모두 제자리에 있습니다." if report.executable_count else "등록된 툴이 없습니다."),
            *(Change(title, windows_path(folder)) for title, folder in folders if folder),
        ]

    def _draw_tasks(self, parent: ttk.Frame, verdict: Verdict) -> None:
        for task in verdict.tasks:
            self._draw_task(parent, task)

    def _draw_task(self, parent: ttk.Frame, task: Task) -> None:
        px = self.look.px
        block = ttk.Frame(parent, padding=(px(INSET), px(10), px(INSET), px(4)))
        block.pack(fill="x")
        self.page.text(block, task.title, "Warn").pack(anchor="w")
        self.page.text(block, task.text).pack(anchor="w", pady=(px(2), px(4)))
        for item in task.items[:_MOST_ITEMS]:
            line = ttk.Frame(block)
            line.pack(fill="x", pady=px(2))
            line.columnconfigure(0, weight=1)
            button = None
            if task.kind == "original":
                button = ttk.Button(
                    line, text="여기서 옮겼습니다", style="Outline.TButton", command=lambda folder=item.name: self._set_original(folder)
                )
                button.grid(row=0, column=1)
            self.page.text(line, item.name, "Muted" if item.after else "Plain", beside=button).grid(row=0, column=0, sticky="w")
            if item.after:
                self.page.text(line, item.after, "Small").grid(row=1, column=0, sticky="w")
        if len(task.items) > _MOST_ITEMS:
            self.page.text(block, f"외 {len(task.items) - _MOST_ITEMS}개", "Small").pack(anchor="w")
        if task.kind == "game":
            ttk.Button(block, text="게임 폴더 고르기", style="Outline.TButton", command=lambda: self._choose_path("game_path")).pack(
                anchor="w", pady=px(4)
            )

    def _draw_original_choice(self, parent: ttk.Frame, folder: Path) -> None:
        px = self.look.px
        line = ttk.Frame(parent, padding=(px(INSET), px(18), px(INSET), 0))
        line.pack(fill="x")
        line.columnconfigure(0, weight=1)
        button = None
        if not self._done:
            button = ttk.Button(line, text="취소", style="Outline.TButton", command=lambda: self._set_original(None))
            button.grid(row=0, column=1)
        text = f"옮기기 전 폴더로 알려 준 곳: {windows_path(folder)}"
        self.page.text(line, text, beside=button).grid(row=0, column=0, sticky="w")

    def _set_original(self, folder: str | None) -> None:
        self.target = replace(self.target, original_root=Path(folder) if folder else None)
        self.check()

    def _result_bar(self, notice: str = "") -> None:
        outcome, verdict = self.outcome, self.verdict
        buttons = [*self._undo_button()]
        blocked = any(task.kind == "unwritable" for task in verdict.tasks)
        if verdict.action and not self._done:
            running = mo2_is_running(outcome.target.ini)
            text = "고치기 전 파일은 .bak으로 남습니다." if outcome.options.backup else ".bak 파일은 남기지 않습니다."
            if blocked:
                text = "쓸 수 없는 파일이 있어 고칠 수 없습니다."
            elif running:
                text = "MO2가 켜져 있습니다. 끄면 바로 고칠 수 있습니다."
                buttons.append(("켜 둔 채 고치기", self._ask_running, "Quiet"))
            buttons.append((verdict.action, self.apply, "Primary"))
            locked = blocked or running
            if notice:
                text = f"{notice} {text}" if locked else notice
            self.page.bar(text, *buttons, off=(verdict.action,) if locked else ())
            # MO2를 끄거나 켜면 버튼도 따라 바뀐다.
            self._watch = self.after(1000, lambda: self._watch_mo2(running, notice))
            return
        program = outcome.target.ini.parent / "ModOrganizer.exe"
        if verdict.tone == "bad":
            buttons.append(("다시 검사", self.check, "Primary"))
        elif program.is_file():
            buttons.append(("MO2 켜기", lambda: self._start_mo2(program), "Primary"))
        else:
            buttons.append(("다른 모드팩 고르기", self.show_home, "Primary"))
        self.page.bar(notice, *buttons)

    def _watch_mo2(self, was_running: bool, notice: str) -> None:
        if mo2_is_running(self.outcome.target.ini) != was_running:
            self._result_bar(notice)
        else:
            self._watch = self.after(1000, lambda: self._watch_mo2(was_running, notice))

    def _start_mo2(self, program: Path) -> None:
        shell.open_with_explorer(program)
        self.page.bar("MO2를 켰습니다. 창이 뜰 때까지 잠시 기다려 주세요.", *self._undo_button())

    def _ask(self, question: str, yes: str, action: Callable[[], None]) -> None:
        """되돌리기 어려운 일은 버튼 줄에서 한 번 더 묻는다."""
        self._stop_watching()
        self._close_overlay = self._screen
        self.page.bar(question, ("취소", self._screen, "Quiet"), (yes, action, "Primary"))

    # -- 고치기와 되돌리기 -----------------------------------------------------

    def _ask_running(self) -> None:
        question = "MO2는 꺼질 때 설정을 다시 써서 지금 고친 내용을 덮어쓸 수 있습니다. 그래도 고칠까요?"
        self._ask(question, "그래도 고치기", lambda: self.apply(even_if_running=True))

    def apply(self, *, even_if_running: bool = False) -> None:
        checked = self.outcome
        self._leave()
        self.busy = "writing"
        self.panel.show(
            "fix", "고치는 중입니다", "끝날 때까지 창이 닫히지 않습니다.",
            stops=(Stop("옮기기 전 위치"), Stop("지금 위치", windows_path(checked.target.pack))), link="moving",
        )  # fmt: skip
        self.page.begin("파일을 쓰고 있습니다")
        self.page.bar("")
        self._start(lambda: repair(checked, even_if_running=even_if_running), self._on_written, self._on_write_failed)

    def _on_written(self, outcome: Outcome) -> None:
        self.outcome, self._done = outcome, True
        self.verdict = describe(outcome.report, done=True)
        root = Path(outcome.target.pack)
        if outcome.report.files:
            self.applied.append(_Applied(root, self.target, outcome.report.files))
        self._remember(root, self.verdict.tone, self.verdict.status)
        self.show_result()

    def _on_write_failed(self, exc: Exception) -> None:
        if isinstance(exc, Mo2RunningError):  # 결과를 보는 사이에 MO2를 켰다
            self.show_result()
        elif isinstance(exc, PlanChangedError):  # 화면에 보여 준 것과 다른 내용은 쓰지 않는다
            self.check("그 사이에 파일이 바뀌어 고치지 않고 다시 검사했습니다. 내용을 보고 다시 눌러 주세요.")
        else:
            self._show_failure("고치지 못했습니다", "오른쪽 이유를 확인해 주세요.", str(exc))

    def _undo_button(self) -> tuple[tuple[str, Callable[[], None], str], ...]:
        if not self.applied:
            return ()
        last = self.applied[-1]
        here = self.outcome is not None and self.outcome.target.ini == last.target.ini
        return (("되돌리기" if here else f"{last.pack.name} 되돌리기", self._ask_undo, "Quiet"),)

    def _ask_undo(self, agreed: tuple[str, ...] = ()) -> None:
        """agreed는 이미 묻고 답을 받은 것. 답하는 사이에 물을 것이 늘었으면 다시 묻는다."""
        last = self.applied[-1]
        changed = [f.path.name for f in last.files if f.changed_since()]
        reasons = []
        if changed:
            reasons.append(f"고친 뒤에 바뀐 파일이 있습니다: {', '.join(changed)}. 되돌리면 그 내용은 .bak에만 남습니다.")
        if mo2_is_running(last.target.ini):
            reasons.append("MO2가 켜져 있어 꺼질 때 다시 덮어쓸 수 있습니다.")
        if set(reasons) <= set(agreed):
            self._undo()
        else:
            self._ask(" ".join(reasons), "그래도 되돌리기", lambda: self._ask_undo(tuple(reasons)))

    def _undo(self) -> None:
        last = self.applied[-1]
        try:
            undo(last.files)
        except OSError as e:
            reason = f"{e}\n\n그 파일을 쓰는 프로그램을 닫고 '되돌리기'를 다시 눌러 주세요."
            self._show_failure("되돌리지 못했습니다", "고친 내용이 아직 남아 있습니다.", reason)
            return
        self.applied.pop()
        self.target = last.target
        self.check(f"되돌렸습니다. 파일 {len(last.files)}개가 고치기 전 내용으로 돌아왔습니다.")

    # -- 기록과 설정 ----------------------------------------------------------

    def show_log(self) -> None:
        self._stop_watching()
        self._close_overlay = self._screen
        body = self.page.begin("기록", "문제를 물어볼 때 이 내용을 복사해 붙이면 됩니다.", scroll=False)
        body.rowconfigure(0, weight=1)
        look, px, c = self.look, self.look.px, self.look.colors
        text = tk.Text(
            body, wrap="none", height=6, borderwidth=0, highlightthickness=1, highlightbackground=c.line, highlightcolor=c.line,
            padx=px(14), pady=px(12), background=c.field, foreground=c.text, font=look.mono, selectbackground=c.ink,
            selectforeground=c.on_ink,
        )  # fmt: skip
        text.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(body, orient="vertical", command=text.yview, style="Log.Vertical.TScrollbar")
        bar.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=bar.set)
        for tag, color in (("add", c.good), ("del", c.bad), ("quiet", c.muted), ("warn", c.warn)):
            text.tag_configure(tag, foreground=color)
        for line in self.outcome.log.splitlines(True):
            text.insert("end", line, _log_tag(line))
        text.configure(state="disabled")
        found = text.search(RESULT_HEADING if self._done else PREVIEW_HEADING, "1.0", "end")
        text.yview(found or "1.0")
        self.page.bar("옆으로 긴 줄은 Shift를 누른 채 휠을 돌리면 보입니다.", ("돌아가기", self._screen, "Quiet"), ("복사", self._copy_log, "Primary"))

    def _copy_log(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.outcome.log.rstrip("\n"))
        self.page.bar("복사했습니다.", ("돌아가기", self._screen, "Quiet"), ("복사", self._copy_log, "Primary"))

    def show_settings(self) -> None:
        self._stop_watching()
        self._close_overlay = self._finish_settings
        self._before_settings = self._before_settings or (self.target, self.options)
        body = self.page.begin("설정", "대부분은 바꾸지 않아도 됩니다.")
        self._switch(body, "external_configs", "툴 설정 파일도 고치기", "DynDOLOD, BodySlide, Synthesis 등의 설정에 남은 옛 경로를 고칩니다.")
        self._switch(body, "add_tools", "없는 툴을 실행 목록에 추가", "모드팩에 있는 xEdit, LOOT 등이 MO2 실행 목록에 없으면 추가합니다.")
        self._choice(body, "engine", "추가할 애니메이션 엔진", "보통 Pandora와 Nemesis 가운데 하나만 씁니다.", _ENGINES)
        self._switch(body, "backup", "고치기 전 파일 남기기", "고친 파일 옆에 .bak 파일을 만듭니다.")
        text = "xEdit, DynDOLOD 등에 게임 경로와 언어를 넣습니다. 이미 등록된 Pandora는 바꾸지 않습니다."
        self._choice(body, "arguments", "권장 실행 인자", text, _ARGUMENTS)
        self._choice(body, "language", "xEdit 언어", "권장 실행 인자를 넣을 때 씁니다.", _LANGUAGES)
        self._choice(body, "edition", "게임 에디션", "자동은 MO2에 적힌 게임 이름으로 정합니다.", _EDITIONS)
        if self.target != Target():
            self._note(body, "이 모드팩에만 쓰는 설정", "Heading", gap=26)
            found = self.outcome.target if self.outcome else Target()
            for name, title, text in (
                ("ini", "ModOrganizer.ini", "고칠 설정 파일입니다."),
                ("instance_root", "모드 폴더", "mods와 profiles가 있는 폴더입니다."),
                ("game_path", "게임 폴더", "SkyrimSE.exe 같은 게임 실행 파일이 있는 폴더입니다."),
                ("tool_root", "툴 폴더", "xEdit, LOOT 등이 있는 폴더입니다."),
                ("args_json", "실행 인자 파일", "툴마다 실행 인자를 직접 정한 JSON 파일입니다. 여기 적힌 툴은 위의 권장 실행 인자 설정과 상관없이 바꿉니다."),
            ):
                self._path_setting(body, name, title, text, getattr(self.target, name), getattr(found, name))
        self.page.bar("설정은 이 창을 닫을 때까지 쓰입니다.", ("완료", self._finish_settings, "Primary"))

    def _finish_settings(self) -> None:
        changed = self.options != self._before_settings[1]
        if changed:
            self.search_this_pc()  # 목록의 상태도 새 설정으로 다시 본다
        if changed and self.target != Target():
            self.check()
        else:
            self._screen()

    def _setting(self, parent: ttk.Frame) -> ttk.Frame:
        px = self.look.px
        line = ttk.Frame(parent, padding=(px(INSET), px(12)))
        line.pack(fill="x")
        line.columnconfigure(0, weight=1)
        ttk.Frame(parent, style="Line.TFrame", height=1).pack(fill="x", padx=px(INSET))
        return line

    def _explain(self, line: ttk.Frame, control: tk.Widget, title: str, text: str, value: str = "") -> list[ttk.Label]:
        """설정 한 줄의 오른쪽에 control을, 왼쪽에 설명을 놓는다."""
        control.grid(row=0, column=1, rowspan=3)
        labels = []
        for row, (words, style) in enumerate(((title, "Strong"), (text, "Muted"), (value, "Small"))):
            if words:
                labels.append(self.page.text(line, words, style, beside=control))
                labels[-1].grid(row=row, column=0, sticky="w", pady=(self.look.px(2 if row else 0), 0))
        return labels

    def _switch(self, parent: ttk.Frame, name: str, title: str, text: str) -> None:
        line = self._setting(parent)

        def change() -> None:
            self.options = replace(self.options, **{name: switch.instate(["selected"])})

        switch = ttk.Checkbutton(line, style="Switch.TCheckbutton", command=change)
        switch.state(["!alternate", "selected" if getattr(self.options, name) else "!selected"])
        for label in self._explain(line, switch, title, text):
            label.bind("<Button-1>", lambda _event: switch.invoke())

    def _choice(self, parent: ttk.Frame, name: str, title: str, text: str, choices: dict[str, str]) -> None:
        line = self._setting(parent)
        box = ttk.Combobox(line, state="readonly", values=list(choices.values()), width=20, font=self.look.body)
        box.set(choices[getattr(self.options, name)])
        self._explain(line, box, title, text)

        def change(_event: object) -> None:
            self.options = replace(self.options, **{name: list(choices)[box.current()]})
            box.selection_clear()

        box.bind("<<ComboboxSelected>>", change)
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):  # 스크롤하다가 값이 바뀌지 않게 한다
            box.bind(event, lambda event: (self.page._on_wheel(event), "break")[1])

    def _path_setting(self, parent: ttk.Frame, name: str, title: str, text: str, chosen: Path | None, found: Path | None) -> None:
        line = self._setting(parent)
        buttons = ttk.Frame(line)
        if chosen and name != "ini":
            clear = "자동으로" if name != "args_json" else "쓰지 않기"
            ttk.Button(buttons, text=clear, style="Tool.TButton", command=lambda: self._set_path(name, None)).pack(side="left")
        choose = ttk.Button(buttons, text="고르기", style="Outline.TButton", command=lambda: self._choose_path(name))
        choose.pack(side="left", padx=(self.look.px(6), 0))
        shown = f"직접 고름: {windows_path(chosen)}" if chosen else f"자동으로 찾음: {windows_path(found)}" if found else ""
        self._explain(line, buttons, title, text, shown)

    def _choose_path(self, name: str) -> None:
        if name == "ini":
            path = filedialog.askopenfilename(title="ModOrganizer.ini 고르기", filetypes=[("ModOrganizer.ini", "*.ini")])
        elif name == "args_json":
            path = filedialog.askopenfilename(title="실행 인자 파일 고르기", filetypes=[("JSON", "*.json")])
        else:
            path = filedialog.askdirectory(title="폴더 고르기", mustexist=True)
        if path:
            self._set_path(name, Path(path))

    def _set_path(self, name: str, path: Path | None) -> None:
        # INI를 바꾸면 다른 모드팩이므로 이전 모드팩에서 고른 것을 모두 지운다.
        self.target = Target(ini=path) if name == "ini" else replace(self.target, **{name: path})
        self.check()

    # -- 화면 옮기기 ----------------------------------------------------------

    def _stop_watching(self) -> None:
        if self._watch:
            self.after_cancel(self._watch)
            self._watch = None

    def _leave(self) -> None:
        """지금 화면에서 기다리던 것을 그만둔다."""
        self._stop_watching()
        self._close_overlay = self._before_settings = None
        if self.busy == "checking":
            self._job += 1
            self.busy = ""
            self._free.set()

    def _go_back(self) -> None:
        if self._close_overlay:
            self._close_overlay()
        elif self.busy != "writing":
            self.show_home()


def _log_tag(line: str) -> str:
    if "[warn]" in line or line.startswith("- warn:"):
        return "warn"
    if line.startswith("    - ") or (line.startswith("-") and not line.startswith(("- ", "---"))):
        return "del"
    if line.startswith("    + ") or (line.startswith("+") and not line.startswith(("+ ", "+++"))):
        return "add"
    return "quiet" if line.startswith(("@@", "+++", "---")) else ""


def _pack_around_exe() -> Path | None:
    """exe를 모드팩 안에 두고 켰으면 그 모드팩."""
    found = pack_above(Path(sys.executable).parent) if getattr(sys, "frozen", False) else None
    return found[0] if found else None


def main() -> None:
    app = App()
    pack = _pack_around_exe()
    app.after(0, app.search_this_pc)
    if pack is not None:
        app.after(0, lambda: app.open_pack(pack))
    app.mainloop()


if __name__ == "__main__":
    main()
