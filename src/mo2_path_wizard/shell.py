"""Windows의 창, 설정, 탐색기에 관한 일. 다른 운영체제에서는 기본값을 쓰거나 아무것도 하지 않는다."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path

WINDOWS = sys.platform == "win32"

_WM_DROPFILES = 0x0233
_kept_alive: list[object] = []  # Windows가 부르는 함수는 창이 사라질 때까지 지워지면 안 된다


def use_real_pixels() -> None:
    """화면 배율이 100%가 아닐 때 Windows가 창을 확대해 흐려지지 않게 한다. 창을 만들기 전에 부른다."""
    if WINDOWS:
        try:
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(1)
        except OSError:
            pass  # Windows 8 이전에는 없다


def prefers_dark() -> bool:
    if not WINDOWS:
        return False
    import winreg

    try:
        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as opened:
            return winreg.QueryValueEx(opened, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def wants_motion() -> bool:
    """Windows 설정에서 애니메이션 효과를 끄지 않았는지."""
    if not WINDOWS:
        return False
    enabled = ctypes.c_int(1)
    ctypes.WinDLL("user32").SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)  # SPI_GETCLIENTAREAANIMATION
    return bool(enabled.value)


def _top_window(window: tk.Tk) -> int:
    get_ancestor = ctypes.WinDLL("user32").GetAncestor
    get_ancestor.restype = ctypes.c_void_p
    get_ancestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    return get_ancestor(window.winfo_id(), 2)  # GA_ROOT


def paint_title_bar(window: tk.Tk, color: str, *, dark: bool) -> None:
    """제목 표시줄을 화면과 같은 색으로 칠한다. 지원하지 않는 Windows에서는 원래 색으로 남는다."""
    if not WINDOWS:
        return
    red, green, blue = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    set_attribute = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
    set_attribute.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint)
    for attribute, value in ((20, int(dark)), (35, red | green << 8 | blue << 16)):  # 어두운 모드, 제목 표시줄 색
        number = ctypes.c_int(value)
        set_attribute(_top_window(window), attribute, ctypes.byref(number), 4)


def accept_drops(window: tk.Tk, dropped: Callable[[list[str]], None]) -> Callable[[], None]:
    """탐색기에서 창에 끌어다 놓은 경로를 dropped로 넘긴다. 돌려주는 함수는 창을 없애기 전에 부른다."""
    if not WINDOWS:
        return lambda: None
    from ctypes import wintypes

    user32, shell32 = ctypes.WinDLL("user32"), ctypes.WinDLL("shell32")
    result, procedure = ctypes.c_ssize_t, ctypes.c_void_p
    set_procedure = user32.SetWindowLongPtrW
    set_procedure.restype, set_procedure.argtypes = procedure, (wintypes.HWND, ctypes.c_int, procedure)
    message = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.CallWindowProcW.restype, user32.CallWindowProcW.argtypes = result, (procedure, *message)
    shell32.DragQueryFileW.argtypes = (ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
    shell32.DragFinish.argtypes = (ctypes.c_void_p,)
    shell32.DragAcceptFiles.argtypes = (wintypes.HWND, wintypes.BOOL)

    waiting: list[list[str]] = []
    handle = _top_window(window)

    @ctypes.WINFUNCTYPE(result, *message)
    def receive(hwnd, kind, wparam, lparam):  # noqa: ANN001, ANN202
        if kind != _WM_DROPFILES:
            return user32.CallWindowProcW(original, hwnd, kind, wparam, lparam)
        paths = []
        for index in range(shell32.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0)):
            text = ctypes.create_unicode_buffer(shell32.DragQueryFileW(wparam, index, None, 0) + 1)
            shell32.DragQueryFileW(wparam, index, text, len(text))
            paths.append(text.value)
        shell32.DragFinish(wparam)
        waiting.append(paths)  # 여기서 Tk를 부르면 프로그램이 멎을 수 있어 poll이 넘겨준다
        return 0

    _kept_alive.append(receive)
    original = set_procedure(handle, -4, ctypes.cast(receive, procedure))  # GWLP_WNDPROC
    shell32.DragAcceptFiles(handle, True)

    def poll() -> None:
        nonlocal timer
        timer = window.after(100, poll)
        while waiting:
            dropped(waiting.pop(0))

    timer = window.after(100, poll)

    def stop() -> None:
        window.after_cancel(timer)
        set_procedure(handle, -4, original)

    return stop


def work_area(window: tk.Tk) -> tuple[int, int]:
    """작업 표시줄을 뺀 화면 크기."""
    if WINDOWS:
        rect = (ctypes.c_long * 4)()
        if ctypes.WinDLL("user32").SystemParametersInfoW(0x30, 0, rect, 0):  # SPI_GETWORKAREA
            return rect[2] - rect[0], rect[3] - rect[1]
    return window.winfo_screenwidth(), window.winfo_screenheight()


def places_to_search() -> list[Path]:
    """모드팩이 있을 만한 곳. 네트워크와 이동식 드라이브는 느리거나 잠들어 있을 수 있어 뺀다."""
    if not WINDOWS:
        return []
    kernel32 = ctypes.WinDLL("kernel32")
    letters = [chr(ord("A") + i) for i in range(26) if kernel32.GetLogicalDrives() >> i & 1]
    drives = [Path(f"{letter}:\\") for letter in letters if kernel32.GetDriveTypeW(f"{letter}:\\") == 3]  # DRIVE_FIXED
    home = Path.home()
    folders = [Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "ModOrganizer"]
    return [*folders, *(home / name for name in ("Desktop", "Documents", "Downloads")), *drives]


def open_with_explorer(path: Path) -> None:
    """폴더를 열거나 프로그램을 켠다. 직접 켜면 이 exe가 쓰는 DLL 위치가 그 프로그램에 물려진다."""
    if WINDOWS:
        subprocess.Popen(f'explorer.exe "{path}"')
