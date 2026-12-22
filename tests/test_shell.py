import ctypes
import struct
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path

from mo2_path_wizard import look, shell


@unittest.skipUnless(shell.WINDOWS, "Windows의 창 메시지를 쓴다")
class TestDrops(unittest.TestCase):
    def _drop(self, window: tk.Tk, *paths: str) -> None:
        """탐색기가 보내는 것과 같은 메시지를 보낸다."""
        data = struct.pack("<IiiII", 20, 0, 0, 0, 1) + "".join(f"{p}\0" for p in paths).encode("utf-16-le") + b"\0\0"
        kernel32 = ctypes.WinDLL("kernel32")
        for name in ("GlobalAlloc", "GlobalLock"):
            getattr(kernel32, name).restype = ctypes.c_void_p
        memory = kernel32.GlobalAlloc(0x42, ctypes.c_size_t(len(data)))
        ctypes.memmove(kernel32.GlobalLock(ctypes.c_void_p(memory)), data, len(data))
        kernel32.GlobalUnlock(ctypes.c_void_p(memory))
        post = ctypes.WinDLL("user32").PostMessageW
        post.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p)
        self.assertTrue(post(shell._top_window(window), 0x233, memory, None))

    def test_dropped_paths_arrive_and_the_window_still_works(self) -> None:
        window = tk.Tk()
        self.addCleanup(window.destroy)
        window.update()
        got: list[list[str]] = []
        stop = shell.accept_drops(window, got.append)
        self._drop(window, "D:\\모드팩\\새 폴더", "E:\\Pack")
        self._drop(window, "F:\\Two")
        window.after(600, window.quit)
        window.mainloop()
        self.assertEqual([["D:\\모드팩\\새 폴더", "E:\\Pack"], ["F:\\Two"]], got)
        for size in ("500x300", "700x500"):  # 바꿔 끼운 함수를 거쳐도 창의 다른 일은 그대로다
            window.geometry(size)
            window.update()
            self.assertEqual(size, f"{window.winfo_width()}x{window.winfo_height()}")
        stop()

    def test_places_to_search_are_real_folders_on_this_pc(self) -> None:
        places = shell.places_to_search()
        self.assertIn(Path(sys.executable).anchor, [str(p) for p in places])


class TestLook(unittest.TestCase):
    def test_text_is_readable_on_its_background(self) -> None:
        def light(color: str) -> float:
            parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        def contrast(a: str, b: str) -> float:
            high, low = sorted((light(a), light(b)), reverse=True)
            return (high + 0.05) / (low + 0.05)

        pairs = [("왼쪽 판", look.blend("#FFFFFF", color, 0.84), color) for color in look.STATE_COLORS.values()]
        for p in (look.LIGHT, look.DARK):
            for behind in (p.surface, p.hover):
                pairs += [(f"{name} {behind}", getattr(p, name), behind) for name in ("text", "muted", "good", "warn", "bad")]
            pairs += [("버튼 줄", p.muted, p.bar), ("버튼", p.on_ink, p.ink), ("버튼", p.on_ink, p.ink_hover), ("기록", p.text, p.field)]
        for name, text, behind in pairs:
            with self.subTest(name=name, text=text, behind=behind):
                self.assertGreaterEqual(contrast(text, behind), 4.5)

    def test_icon_file_holds_every_size(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "icon.ico"
            look.write_app_icon(path)
            data = path.read_bytes()
        count = struct.unpack("<HHH", data[:6])[2]
        for index in range(count):
            size, start = struct.unpack("<II", data[6 + 16 * index + 8 : 6 + 16 * index + 16])
            self.assertEqual(b"\x89PNG", data[start : start + 4])
            self.assertLessEqual(start + size, len(data))
        self.assertEqual(8, count)


if __name__ == "__main__":
    unittest.main()
