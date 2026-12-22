"""화면을 이루는 큰 조각들. 왼쪽 상태 판, 오른쪽 내용, 누를 수 있는 줄."""

from __future__ import annotations

import time
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk
from typing import Literal

from .look import STATE_COLORS, Look, blend


@dataclass(frozen=True)
class Stop:
    """왼쪽 판의 길에 찍는 점."""

    label: str
    path: str = ""


Link = Literal["broken", "whole", "moving"]

INSET = 12  # 줄의 배경이 글보다 양옆으로 넓은 만큼. 글의 왼쪽은 제목과 나란하다


def shorten(path: str, fits: Callable[[str], bool]) -> str:
    """긴 경로의 가운데를 줄인다. 드라이브와 마지막 폴더들은 남긴다."""
    if fits(path):
        return path
    first, *rest = path.split("\\")
    kept: list[str] = []
    while rest and fits("\\".join([first, "…", rest[-1], *kept])):
        kept.insert(0, rest.pop())
    if kept:
        return "\\".join([first, "…", *kept])
    while path and not fits("…" + path):
        path = path[1:]
    return "…" + path


def fold(text: str, font: tkfont.Font, width: int) -> str:
    """한 줄에 들어가지 않는 경로를 폴더 이름 중간이 아니라 역슬래시 뒤에서 줄바꿈한다."""
    lines: list[str] = []
    for line in text.split("\n"):
        parts = [line] if font.measure(line) <= width else line.replace("\\", "\\\n").split("\n")
        lines.append("")
        for part in parts:
            if lines[-1] and font.measure(lines[-1] + part) > width:
                lines.append("")
            lines[-1] += part
    return "\n".join(lines)


class Panel(tk.Canvas):
    """상태를 색으로 보여 주고, 옛 위치에서 지금 위치로 이어지는 길을 그린다."""

    def __init__(self, parent: tk.Misc, look: Look, *, motion: bool) -> None:
        super().__init__(parent, width=look.px(320), highlightthickness=0, borderwidth=0, background=STATE_COLORS["plain"])
        self.look = look
        self.motion = motion
        self._color = STATE_COLORS["plain"]
        self._headline = self._text = ""
        self._stops: tuple[Stop, ...] = ()
        self._link: Link = "broken"
        self._grown = 1.0  # 이어진 선이 옛 위치에서 얼마나 내려왔는지
        self._middle = look.px(37)  # 길의 가로 위치
        self._routes: list[tuple[int, int]] = []  # 점과 점 사이의 (위, 아래)
        self._timer: str | None = None
        self.back = tk.Label(
            self, foreground="#FFFFFF", font=look.body, image=look.icon("back", 16, "#FFFFFF"), compound="left",
            cursor="hand2", takefocus=1, highlightthickness=look.px(2), padx=look.px(4), pady=look.px(3),
        )  # fmt: skip
        for event in ("<Button-1>", "<Return>", "<space>"):
            self.back.bind(event, lambda _event: self._go_back())
        self._go_back: Callable[[], None] = lambda: None
        self.bind("<Configure>", lambda _event: self._draw())

    def show(
        self,
        tone: str,
        headline: str,
        text: str = "",
        *,
        stops: tuple[Stop, ...] = (),
        link: Link = "broken",
        back: tuple[str, Callable[[], None]] | None = None,
    ) -> None:
        before, was_broken = self._color, self._link != "whole"
        self._headline, self._text, self._stops, self._link = headline, text, stops, link
        if back:
            label, self._go_back = back
            self.back.configure(text=label)
            self.back.place(x=self.look.px(22), y=self.look.px(22))
        else:
            self.back.place_forget()
        if self._timer:
            self.after_cancel(self._timer)
            self._timer = None
        goal = STATE_COLORS[tone]
        growing = self.motion and link == "whole" and was_broken and tone == "good"
        self._grown = 0.0 if growing else 1.0
        self._draw()

        def begin() -> None:
            self._timer = self.after(1, lambda: self._move(time.perf_counter(), before, goal, growing=growing))

        if self.motion:
            self._timer = self.after_idle(begin)  # 화면 배치가 끝나기 전에 시작하면 그동안 멈췄다가 건너뛴다
        else:
            self._paint(goal, 1.0)

    def _move(self, start: float, before: str, goal: str, *, growing: bool) -> None:
        def ease(seconds: float) -> float:
            return 1 - (1 - min((time.perf_counter() - start) / seconds, 1)) ** 3

        self._paint(blend(goal, before, ease(0.35)), ease(0.8) if growing else 1.0, time.perf_counter() - start)
        if self._link == "moving" or time.perf_counter() - start < 0.8:
            # Windows의 타이머는 약 16ms마다 울린다. 16으로 적으면 한 번씩 건너뛰어 움직임이 끊긴다.
            self._timer = self.after(10, lambda: self._move(start, before, goal, growing=growing))
        else:
            self._timer = None

    def _paint(self, color: str, grown: float, elapsed: float = 0.0) -> None:
        self._color, self._grown = color, grown
        self.configure(background=color)
        self.back.configure(
            background=color, activebackground=color, highlightbackground=color, highlightcolor="#FFFFFF",
        )  # fmt: skip
        self.itemconfigure("soft", fill=self._soft())
        self.delete("link")
        for start, end in self._routes:
            self._draw_link(start, end, elapsed)

    def _soft(self) -> str:
        return blend("#FFFFFF", self._color, 0.84)

    def _draw(self) -> None:
        self.delete("all")
        px, look = self.look.px, self.look
        left, width, height = px(28), self.winfo_width(), self.winfo_height()
        wrap = max(width - 2 * left, px(120))
        title = self.create_text(left, px(76), anchor="nw", width=wrap, text=self._headline, font=look.title, fill="#FFFFFF")
        below = self.bbox(title)[3] + px(14)
        text = self.create_text(left, below, anchor="nw", width=wrap, text=self._text, font=look.body, fill=self._soft(), tags="soft")
        self._draw_route(left, wrap, self.bbox(text)[3] if self._text else below, height - px(30))

    def _draw_route(self, left: int, wrap: int, ceiling: int, bottom: int) -> None:
        px, look = self.look.px, self.look
        centers: list[int] = []
        for number, stop in reversed(list(enumerate(self._stops))):
            last = number == len(self._stops) - 1
            name = self.create_text(
                left + px(30), 0, anchor="nw", width=wrap - px(30), text=stop.label, font=look.strong,
                fill="#FFFFFF" if last else self._soft(), tags="" if last else "soft",
            )  # fmt: skip
            tall = self.bbox(name)[3] - self.bbox(name)[1]
            path = self.create_text(
                left + px(30), tall + px(2), anchor="nw", width=wrap - px(30), font=look.small, fill=self._soft(), tags="soft",
                text=fold(shorten(stop.path, lambda text: len(text) <= 88), look.small, wrap - px(30)),
            )  # fmt: skip
            size = tall + (self.bbox(path)[3] - self.bbox(path)[1] + px(2) if stop.path else 0)
            top = bottom - size
            self.move(name, 0, top)
            self.move(path, 0, top)
            centers.insert(0, top + tall // 2)
            bottom = top - min(max((bottom - ceiling) // 3, px(34)), px(120))  # 자리가 넉넉하면 길을 길게 그린다
        self._routes = [(start + px(13), end - px(13)) for start, end in zip(centers, centers[1:])]
        for start, end in self._routes:
            self._draw_link(start, end, 0.0)
        for number, center in enumerate(centers):
            last = number == len(centers) - 1
            self.create_image(self._middle, center, image=look.dot(17, "#FFFFFF" if last else None, "#FFFFFF", 2.6))

    def _draw_link(self, start: int, end: int, elapsed: float) -> None:
        px = self.look.px
        middle, half = self._middle, max(1, px(1.4))
        solid = start + round((end - start) * self._grown) if self._link == "whole" else start
        if solid > start:
            self.create_rectangle(middle - half, start, middle + half, solid, fill="#FFFFFF", width=0, tags="link")
        dash, step = px(5), px(10)
        for top in range(start + (solid - start + step - 1) // step * step, end, step):
            self.create_rectangle(middle - half, top, middle + half, min(top + dash, end), fill="#FFFFFF", width=0, tags="link")
        if self._link == "moving":
            along = (elapsed / 1.1) % 1
            self.create_image(middle, start + round((end - start) * along), image=self.look.dot(9, "#FFFFFF"), tags="link")


class Row(tk.Frame):
    """목록의 한 줄. command가 있으면 누를 수 있고, 마우스를 올리거나 Tab으로 오면 표시가 난다."""

    def __init__(self, parent: tk.Misc, look: Look, command: Callable[[], None] | None = None) -> None:
        c = look.colors
        super().__init__(
            parent, background=c.surface, takefocus=int(command is not None), cursor="hand2" if command else "",
            highlightthickness=look.px(2), highlightbackground=c.surface, highlightcolor=c.good, padx=look.px(INSET) - look.px(2),
            pady=look.px(10),
        )  # fmt: skip
        self.look = look
        self.command = command
        if command is None:
            return
        for event in ("<Return>", "<space>"):
            self.bind(event, lambda _event: self.command())
        self.bind("<Enter>", lambda _event: self._paint(c.hover))
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", lambda _event: self.command())

    def label(self, *, text: str = "", font: object = None, color: str = "", **options: object) -> tk.Label:
        label = tk.Label(
            self, text=text, font=font or self.look.body, foreground=color or self.look.colors.text,
            background=self["background"], anchor="w", justify="left", borderwidth=0, padx=0, pady=0, **options,
        )  # fmt: skip
        if self.command:
            label.bind("<Button-1>", lambda _event: self.command())
        return label

    def _on_leave(self, event: tk.Event) -> None:
        inside = 0 <= event.x_root - self.winfo_rootx() < self.winfo_width()
        if not (inside and 0 <= event.y_root - self.winfo_rooty() < self.winfo_height()):
            self._paint(self.look.colors.surface)

    def _paint(self, color: str) -> None:
        for widget in (self, *self.winfo_children()):
            widget.configure(background=color)
        self.configure(highlightbackground=color)


Button = tuple[str, Callable[[], None], str]  # (글, 할 일, 모양)


class Page(ttk.Frame):
    """오른쪽 면. 위에는 도구, 가운데에는 스크롤되는 내용, 아래에는 지금 누를 버튼을 둔다."""

    def __init__(self, parent: tk.Misc, look: Look) -> None:
        super().__init__(parent)
        self.look = look
        self.columnconfigure(0, weight=1)
        # 도구나 버튼이 없는 화면에서도 내용의 위치가 움직이지 않게 자리를 비워 둔다.
        for row, size in ((0, 56), (3, 74)):
            self.rowconfigure(row, minsize=look.px(size))
        self.rowconfigure(2, weight=1)
        self._wrapped: list[tuple[ttk.Label | tk.Label, str, tkfont.Font, int, tk.Widget | None]] = []
        self._bar: tuple[ttk.Label, list[ttk.Button]] | None = None
        self._clicked: tuple[tk.Widget, int] | None = None
        pad = look.px(34)

        self.tools = ttk.Frame(self)
        self.tools.grid(row=0, column=0, sticky="e", padx=(pad, look.px(22)), pady=(look.px(18), 0))
        self.head = ttk.Frame(self)
        self.head.grid(row=1, column=0, sticky="ew", padx=pad, pady=(look.px(10), look.px(12)))
        self.holder = ttk.Frame(self)
        self.holder.grid(row=2, column=0, sticky="nsew")
        self.holder.columnconfigure(0, weight=1)
        self.holder.rowconfigure(0, weight=1)
        self.foot = ttk.Frame(self, style="Bar.TFrame", padding=(pad, look.px(16)))
        self.foot.grid(row=3, column=0, sticky="nsew")
        self.foot.columnconfigure(0, weight=1)
        self.body = ttk.Frame(self.holder)
        self._canvas: tk.Canvas | None = None
        self.bind("<Configure>", lambda _event: self._rewrap())
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(event, self._on_wheel, add="+")

    def begin(self, title: str, subtitle: str = "", *, tools: tuple[Button, ...] = (), scroll: bool = True) -> ttk.Frame:
        """내용을 지우고 새로 쓸 자리를 돌려준다."""
        self._wrapped.clear()
        self._bar = None
        for area in (self.tools, self.head, self.holder, self.foot):
            for child in area.winfo_children():
                child.destroy()
        for column, (label, command, _) in enumerate(tools):
            ttk.Button(self.tools, text=label, style="Tool.TButton", command=command).grid(row=0, column=column)
        self.text(self.head, title, "Heading").pack(anchor="w")
        if subtitle:
            self.text(self.head, subtitle, "Small").pack(anchor="w", pady=(self.look.px(4), 0))
        self.body = self._scrolling() if scroll else ttk.Frame(self.holder)
        if not scroll:
            self._canvas = None
            self.body.grid(row=0, column=0, sticky="nsew", padx=self.look.px(34), pady=(0, self.look.px(16)))
        self.body.columnconfigure(0, weight=1)
        return self.body

    def text(
        self, parent: tk.Misc, text: str, style: str = "Muted", *, indent: int = 0, beside: tk.Widget | None = None
    ) -> ttk.Label:
        """창 너비에 맞춰 줄이 바뀌는 글. beside는 같은 줄의 오른쪽에 둔 위젯이다."""
        label = ttk.Label(parent, style=f"{style}.TLabel", justify="left")
        self.wrap(label, text, self.look.fonts[style], indent=indent, beside=beside)
        return label

    def wrap(self, label, text: str, font: tkfont.Font, *, indent: int = 0, beside: tk.Widget | None = None) -> None:  # noqa: ANN001
        how = label, text, font, indent, beside
        self._wrapped.append(how)
        self._wrap(*how)
        if beside:  # 너비는 배치가 끝나야 알 수 있다
            beside.bind("<Configure>", lambda _event: self._wrap(*how), add="+")

    def bar(self, text: str, *buttons: Button, off: tuple[str, ...] = ()) -> None:
        """아래쪽 버튼 줄. off에 적은 버튼은 누를 수 없게 둔다."""
        for child in self.foot.winfo_children():
            child.destroy()
        made = []
        for name, command, style in buttons:
            made.append(ttk.Button(self.foot, text=name, style=f"{style}.TButton", command=command))
            made[-1].bind("<Button-1>", self._skip_double)
            if name in off:
                made[-1].state(["disabled"])
        self._bar = ttk.Label(self.foot, text=text, style="Bar.TLabel", justify="left"), made
        self._fit_bar()

    def _skip_double(self, event: tk.Event) -> str | None:
        """버튼을 두 번 눌렀을 때 두 번째가 그 자리에 새로 나온 다른 버튼을 누르지 않게 한다."""
        before, self._clicked = self._clicked, (event.widget, event.time)
        return "break" if before and before[0] is not event.widget and event.time - before[1] < 500 else None

    def _fit_bar(self) -> None:
        """글을 버튼 왼쪽에 둔다. 자리가 좁아 글이 기둥처럼 접히면 버튼 위로 올린다."""
        px = self.look.px
        label, buttons = self._bar
        width = self.winfo_width() - 2 * px(34)
        room = width - px(16) - sum(button.winfo_reqwidth() + px(8) for button in buttons)
        above = room < min(self.look.body.measure(label["text"]), px(260))
        self.foot.rowconfigure(0, weight=int(not above))
        label.configure(wraplength=max(width if above else room, px(80)))
        label.grid(row=0, column=0, columnspan=len(buttons) + 1 if above else 1, sticky="w", pady=(0, px(10) if above else 0))
        for column, button in enumerate(buttons, 1):
            button.grid(row=int(above), column=column, padx=(px(8), 0))

    def _wrap(self, label, text: str, font: tkfont.Font, indent: int, beside: tk.Widget | None) -> None:  # noqa: ANN001
        px = self.look.px
        width = self.winfo_width() - 2 * px(34) - px(12 + indent) - (beside.winfo_reqwidth() + px(12) if beside else 0)
        width = max(width, px(180))
        label.configure(wraplength=width, text=fold(text, font, width))

    def _rewrap(self) -> None:
        for label, *how in self._wrapped:
            if label.winfo_exists():
                self._wrap(label, *how)
        if self._bar:
            self._fit_bar()

    def _scrolling(self) -> ttk.Frame:
        px = self.look.px
        canvas = tk.Canvas(self.holder, highlightthickness=0, borderwidth=0, background=self.look.colors.surface)
        canvas.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(self.holder, orient="vertical", command=canvas.yview, style="Slim.Vertical.TScrollbar")
        canvas.configure(yscrollcommand=bar.set, yscrollincrement=px(20))
        inner = ttk.Frame(canvas, padding=(px(34) - px(INSET), 0, px(34) - px(INSET), px(20)))
        window = canvas.create_window((0, 0), window=inner, anchor="nw")

        def fit(_event: object = None) -> None:
            canvas.itemconfigure(window, width=canvas.winfo_width())
            canvas.configure(scrollregion=(0, 0, 1, max(inner.winfo_reqheight(), canvas.winfo_height())))
            if inner.winfo_reqheight() > canvas.winfo_height() > 1:
                bar.place(relx=1, x=-px(3), rely=0, relheight=1, anchor="ne")
            else:
                bar.place_forget()

        inner.bind("<Configure>", fit)
        canvas.bind("<Configure>", fit)
        self._canvas = canvas
        return inner

    def _on_wheel(self, event: tk.Event) -> None:
        canvas = self._canvas
        if canvas is None or not canvas.winfo_exists() or not str(event.widget).startswith(str(self.holder)):
            return
        canvas.yview_scroll(-3 if event.delta > 0 or event.num == 4 else 3, "units")

    def see(self, widget: tk.Widget) -> None:
        """Tab으로 옮겨 간 줄이 화면 밖에 있으면 보이게 한다."""
        canvas = self._canvas
        if canvas is None or not str(widget).startswith(str(self.body)):
            return
        top = widget.winfo_rooty() - self.body.winfo_rooty()
        shown = canvas.canvasy(0)
        if top < shown or top + widget.winfo_height() > shown + canvas.winfo_height():
            canvas.yview_moveto(max(top - self.look.px(20), 0) / max(self.body.winfo_reqheight(), 1))
