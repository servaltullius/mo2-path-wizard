"""화면의 색, 글꼴, 크기와 둥근 모양. 그림 파일 없이 화면 배율에 맞는 크기로 직접 그린다."""

from __future__ import annotations

import struct
import tkinter as tk
import tkinter.font as tkfont
import zlib
from dataclasses import dataclass
from math import hypot
from pathlib import Path
from tkinter import ttk

STATE_COLORS = {  # 왼쪽 판의 색. 흰 글씨를 얹는다
    "plain": "#23424F",
    "fix": "#A5471F",
    "good": "#1E6958",
    "attention": "#7B5A12",
    "bad": "#8A2F3B",
}


@dataclass(frozen=True)
class Palette:
    surface: str
    bar: str
    hover: str
    line: str
    text: str
    muted: str
    field: str
    field_line: str
    ink: str  # 가장 중요한 버튼
    ink_hover: str
    on_ink: str
    off: str  # 누를 수 없는 버튼
    on_off: str
    good: str
    warn: str
    bad: str


LIGHT = Palette(
    surface="#F6F8F7", bar="#E9EEEC", hover="#EBF0EE", line="#D6DFDC", text="#1A272B", muted="#52666B",
    field="#FFFFFF", field_line="#9FAFAD", ink="#1A272B", ink_hover="#31464D", on_ink="#FFFFFF",
    off="#D3DBD9", on_off="#74868A", good="#1E6958", warn="#8A5200", bad="#A32F3D",
)  # fmt: skip
DARK = Palette(
    surface="#1A2428", bar="#212D32", hover="#243238", line="#32424A", text="#E8EFED", muted="#A3B4B7",
    field="#121A1D", field_line="#5B7079", ink="#F1F5F3", ink_hover="#FFFFFF", on_ink="#1A2428",
    off="#33424A", on_off="#84979C", good="#79CDB5", warn="#EDB566", bad="#F0909A",
)  # fmt: skip


def blend(over: str, under: str, amount: float) -> str:
    """amount만큼 over를 섞은 색."""
    pairs = ((int(over[i : i + 2], 16), int(under[i : i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(a * amount + b * (1 - amount)):02x}" for a, b in pairs)


# -- 그림 -------------------------------------------------------------------


def _png(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + pixels[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _box_distance(x: float, y: float, width: float, height: float, radius: float) -> float:
    """둥근 네모의 가장자리까지의 거리. 안쪽이면 음수다."""
    dx, dy = abs(x - width / 2) - width / 2 + radius, abs(y - height / 2) - height / 2 + radius
    return hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - radius


def box_png(width: int, height: int, radius: float, fill: str | None, line: str | None = None, thick: float = 0) -> bytes:
    """둥근 네모나 원. fill이 None이면 테두리만 그린다."""
    pixels = bytearray()
    inside, edge = _rgb(fill or line or "#000000"), _rgb(line or fill or "#000000")
    for y in range(height):
        for x in range(width):
            distance = _box_distance(x + 0.5, y + 0.5, width, height, radius)
            outer = min(max(0.5 - distance, 0), 1)
            inner = min(max(0.5 - distance - thick, 0), 1) if line else outer
            share = inner / outer if outer and fill else 0
            alpha = outer if fill else outer - inner
            pixels += bytes(round(a * share + b * (1 - share)) for a, b in zip(inside, edge))
            pixels.append(round(alpha * 255))
    return _png(width, height, bytes(pixels))


def _stroke_cover(x: float, y: float, points: list[tuple[float, float]], thick: float) -> float:
    nearest = float("inf")
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        dx, dy = bx - ax, by - ay
        along = min(max(((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy), 0), 1)
        nearest = min(nearest, hypot(x - ax - along * dx, y - ay - along * dy))
    return min(max(thick / 2 + 0.5 - nearest, 0), 1)


ICONS = {  # 1x1 칸 안의 꺾은선
    "back": [(0.62, 0.2), (0.32, 0.5), (0.62, 0.8)],
    "open": [(0.38, 0.2), (0.68, 0.5), (0.38, 0.8)],
    "down": [(0.2, 0.38), (0.5, 0.68), (0.8, 0.38)],
    "up": [(0.2, 0.62), (0.5, 0.32), (0.8, 0.62)],
    "check": [(0.18, 0.54), (0.41, 0.77), (0.84, 0.27)],
}


def icon_png(name: str, size: int, thick: float, color: str) -> bytes:
    points = [(x * size, y * size) for x, y in ICONS[name]]
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            pixels += bytes((*_rgb(color), round(255 * _stroke_cover(x + 0.5, y + 0.5, points, thick))))
    return _png(size, size, bytes(pixels))


def app_icon_png(size: int) -> bytes:
    """옛 위치(고리)에서 새 위치(점)로 이어지는 길."""
    pixels = bytearray()
    unit = size / 16
    path = [(4.5 * unit, 6.4 * unit), (4.5 * unit, 11.5 * unit), (11.5 * unit, 11.5 * unit)]
    for y in range(size):
        for x in range(size):
            px, py = x + 0.5, y + 0.5
            back = min(max(0.5 - _box_distance(px, py, size, size, 3.6 * unit), 0), 1)
            ring = abs(hypot(px - 4.5 * unit, py - 4.5 * unit) - 1.7 * unit) - 0.6 * unit
            dot = hypot(px - 11.5 * unit, py - 11.5 * unit) - 2.3 * unit
            white = max(min(max(0.5 - min(ring, dot), 0), 1), _stroke_cover(px, py, path, 1.2 * unit))
            pixels += bytes(round(255 * white + c * (1 - white)) for c in _rgb(STATE_COLORS["fix"]))
            pixels.append(round(back * 255))
    return _png(size, size, bytes(pixels))


def write_app_icon(path: Path) -> None:
    """exe에 넣을 .ico. 빌드할 때 만든다."""
    sizes = (16, 20, 24, 32, 40, 48, 64, 256)
    images = [app_icon_png(size) for size in sizes]
    offset = 6 + 16 * len(images)
    entries = b""
    for size, image in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    path.write_bytes(struct.pack("<HHH", 0, 1, len(images)) + entries + b"".join(images))


# -- 글꼴과 위젯 모양 ---------------------------------------------------------


class Look:
    """창 하나의 색, 글꼴, 위젯 모양. 크기는 배율 100% 기준으로 쓰고 px로 바꾼다."""

    def __init__(self, root: tk.Tk, *, dark: bool) -> None:
        self.root = root
        self.dark = dark
        self.colors = DARK if dark else LIGHT
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        self._images: dict[tuple, tk.PhotoImage] = {}

        families = {name.lower() for name in tkfont.families(root)}

        def family(*wanted: str) -> str:
            return next((name for name in wanted if name.lower() in families), "TkDefaultFont")

        # 맑은 고딕은 역슬래시를 원화 기호로 그리므로 경로가 섞이는 글에는 Segoe UI를 쓴다.
        plain, korean = family("Segoe UI", "Noto Sans CJK KR", "DejaVu Sans"), family("Malgun Gothic", "Noto Sans CJK KR")
        mono = family("Cascadia Mono", "Consolas", "DejaVu Sans Mono")

        def font(name: str, size: float, weight: str = "normal") -> tkfont.Font:
            return tkfont.Font(root=root, family=name, size=-self.px(size), weight=weight)

        self.title = font(korean, 25, "bold")
        self.heading = font(korean, 18, "bold")
        self.strong = font(korean, 14, "bold")
        self.body = font(plain, 14)
        self.small = font(plain, 12.5)
        self.mono = font(mono, 12.5)
        self.fonts = {  # 글의 종류마다 쓰는 글꼴
            "Heading": self.heading, "Strong": self.strong, "Warn": self.strong, "Plain": self.body, "Muted": self.body, "Small": self.small,
        }  # fmt: skip
        self._style()

    def px(self, size: float) -> int:
        return round(size * self.scale)

    def _keep(self, key: tuple, draw) -> tk.PhotoImage:  # noqa: ANN001
        if key not in self._images:
            self._images[key] = tk.PhotoImage(master=self.root, data=draw(), format="png")
        return self._images[key]

    def box(self, width: float, height: float, radius: float, fill: str | None, line: str | None = None, thick: float = 0):  # noqa: ANN201
        size = self.px(width), self.px(height), radius * self.scale, fill, line, thick * self.scale
        return self._keep(("box", *size), lambda: box_png(*size))

    def dot(self, size: float, fill: str | None, line: str | None = None, thick: float = 0):  # noqa: ANN201
        return self.box(size, size, size / 2, fill, line, thick)

    def icon(self, name: str, size: float, color: str):  # noqa: ANN201
        real = self.px(size), 1.8 * self.scale
        return self._keep(("icon", name, *real, color), lambda: icon_png(name, *real, color))

    def _style(self) -> None:
        c, px = self.colors, self.px
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=c.surface, foreground=c.text, font=self.body, borderwidth=0, focuscolor=c.surface)
        style.configure("Bar.TFrame", background=c.bar)
        style.configure("Line.TFrame", background=c.line)
        colors = {"Muted": c.muted, "Small": c.muted, "Warn": c.warn}
        for name, font in self.fonts.items():
            style.configure(f"{name}.TLabel", font=font, foreground=colors.get(name, c.text))
        style.configure("Bar.TLabel", background=c.bar, foreground=c.muted)

        def button(name: str, fill, hover: str, text: str, *, parent: str, line: str | None = None) -> None:  # noqa: ANN001
            def face(color: str | None, edge: str | None = line, thick: float = 1):  # noqa: ANN202
                return self.box(20, 20, 6, color, edge, thick)

            ring = c.text if fill is None else c.good
            style.element_create(
                f"{name}.face", "image", face(fill or parent),
                ("disabled", face(c.off if fill else parent)),
                ("focus", face(fill or hover, ring, 2)),
                ("pressed", face(hover)),
                ("active", face(hover)),
                border=px(8), sticky="nsew",
            )  # fmt: skip
            inner = [("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": ""})]})]
            style.layout(f"{name}.TButton", [(f"{name}.face", {"sticky": "nsew", "children": inner})])
            style.configure(
                f"{name}.TButton", background=parent, foreground=text, font=self.strong if fill else self.body,
                padding=(px(20), px(9)) if fill else (px(12), px(8)), anchor="center", width=0,
            )  # fmt: skip
            style.map(f"{name}.TButton", background=[("", parent)], foreground=[("disabled", c.on_off)])

        button("Primary", c.ink, c.ink_hover, c.on_ink, parent=c.bar)
        button("Quiet", None, blend(c.text, c.bar, 0.08), c.text, parent=c.bar)
        button("Tool", None, blend(c.text, c.surface, 0.07), c.muted, parent=c.surface)
        button("Outline", None, blend(c.text, c.surface, 0.07), c.text, parent=c.surface, line=c.field_line)

        off, on = self._switch(c.field_line, 9), self._switch(c.good, 25)
        style.element_create(
            "Switch.mark", "image", off, ("selected", "focus", self._switch(c.good, 25, c.text)), ("selected", on),
            ("focus", self._switch(c.field_line, 9, c.text)),
        )  # fmt: skip
        style.layout("Switch.TCheckbutton", [("Switch.mark", {"sticky": ""})])
        style.map("Switch.TCheckbutton", background=[("", c.surface)])

        self._choice_style(style)
        self._scrollbar_style(style)

    def _switch(self, color: str, knob: int, ring: str | None = None) -> tk.PhotoImage:
        """켜고 끄는 스위치. 손잡이 그림을 바탕 그림 위에 얹는다."""
        key = ("switch", color, knob, ring)
        if key not in self._images:
            base = self.box(38, 22, 11, color, ring, 2)
            image = tk.PhotoImage(master=self.root, width=base.width(), height=base.height())
            size = self.dot(14, "#FFFFFF")
            for source, x, y in ((base, 0, 0), (size, self.px(knob) - self.px(5), self.px(4))):
                self.root.tk.call(image, "copy", source, "-to", x, y, "-compositingrule", "overlay")
            self._images[key] = image
        return self._images[key]

    def _choice_style(self, style: ttk.Style) -> None:
        c, px = self.colors, self.px
        style.element_create(
            "Choice.face", "image", self.box(20, 20, 5, c.field, c.field_line, 1),
            ("focus", self.box(20, 20, 5, c.field, c.text, 2)), border=px(7), sticky="nsew",
        )  # fmt: skip
        style.element_create("Choice.arrow", "image", self.icon("down", 14, c.muted), sticky="")
        text = [("Combobox.textarea", {"sticky": "nswe"})]
        inside = [
            ("Choice.arrow", {"side": "right", "sticky": ""}),
            ("Combobox.padding", {"expand": "1", "sticky": "nswe", "children": text}),
        ]
        style.layout("TCombobox", [("Choice.face", {"sticky": "nswe", "children": inside})])
        style.configure("TCombobox", padding=(px(10), px(7)), foreground=c.text, selectbackground=c.field, selectforeground=c.text)
        style.map("TCombobox", fieldbackground=[("", c.field)], foreground=[("", c.text)])
        for option, value in (
            ("background", c.field), ("foreground", c.text), ("selectBackground", c.ink), ("selectForeground", c.on_ink),
            ("font", self.body), ("borderWidth", 0),
        ):  # fmt: skip
            self.root.option_add(f"*TCombobox*Listbox.{option}", value)

    def _scrollbar_style(self, style: ttk.Style) -> None:
        c = self.colors
        for name, parent in (("Slim", c.surface), ("Log", c.field)):
            style.element_create(f"{name}.trough", "image", self.box(10, 10, 0, parent), border=0, sticky="nsew")
            thumb = [self.box(10, 24, 5, blend(c.text, parent, amount), parent, 2) for amount in (0.28, 0.5)]
            style.element_create(f"{name}.thumb", "image", thumb[0], ("active", thumb[1]), border=self.px(5), sticky="nsew")
            inside = [(f"{name}.thumb", {"expand": "1", "sticky": "nswe"})]
            style.layout(f"{name}.Vertical.TScrollbar", [(f"{name}.trough", {"sticky": "ns", "children": inside})])
            style.configure(f"{name}.Vertical.TScrollbar", background=parent)
            style.map(f"{name}.Vertical.TScrollbar", background=[("", parent)])
