import gc
import os
import threading
import tkinter as tk
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from mo2_path_wizard import gui, repair, shell
from mo2_path_wizard.external import ExternalChange
from mo2_path_wizard.gui import App
from mo2_path_wizard.look import Look
from mo2_path_wizard.mo2proc import Mo2Status
from mo2_path_wizard.patcher import CustomExecutableEntry, PatchReport
from mo2_path_wizard.runlog import RunContext, format_log
from mo2_path_wizard.widgets import Panel, Row, Stop, fold, shorten

from test_other_packs import _add_synthesis, _base, _make_pack, _under, _write_ini


class TestLog(unittest.TestCase):
    def test_preview_output_includes_current_executables_before_diff(self) -> None:
        context = RunContext(
            ini_path=Path("G:/TAKEALOOK/ModOrganizer.ini"),
            instance_root=Path("G:/TAKEALOOK"),
            game_path=Path("G:/TAKEALOOK/Stock Game"),
            tool_root=Path("G:/TAKEALOOK/TOOLS"),
            executables=(
                CustomExecutableEntry(
                    index=1,
                    title="SKSE",
                    binary="G:/TAKEALOOK/mods/SKSE/skse64_loader.exe",
                    working_directory="G:/TAKEALOOK/mods/SKSE",
                    arguments="",
                ),
                CustomExecutableEntry(
                    index=17,
                    title="Pandora Behaviour Engine+",
                    binary="G:/TAKEALOOK/mods/Pandora/Pandora Behaviour Engine+.exe",
                    working_directory="G:/TAKEALOOK/mods/Pandora",
                    arguments="",
                ),
            ),
        )
        report = PatchReport(
            ok=True,
            changed=True,
            summary="dry-run: 파일은 수정하지 않았습니다.\n- auto-add: Nemesis",
            diff="--- G:/TAKEALOOK/ModOrganizer.ini\n+++ G:/TAKEALOOK/ModOrganizer.ini\n+27\\title=Nemesis\n",
        )

        output = format_log(dry_run=True, context=context, discovery_warnings=(), report=report, backup=True)

        self.assertIn("[현재 감지된 경로]", output)
        self.assertIn("INI: G:/TAKEALOOK/ModOrganizer.ini", output)
        self.assertIn("[Pandora/Nemesis 자동 판단]", output)
        self.assertIn("Pandora 등록됨", output)
        self.assertIn("Nemesis 자동 추가", output)
        self.assertIn("[현재 등록된 실행 파일]", output)
        self.assertIn("1. SKSE", output)
        self.assertIn("G:/TAKEALOOK/mods/SKSE/skse64_loader.exe", output)
        self.assertIn("17. Pandora Behaviour Engine+", output)
        self.assertIn("[적용 예정 요약]", output)
        self.assertIn("- auto-add: Nemesis", output)
        self.assertIn("[변경 diff]", output)
        self.assertIn("- 는 현재 파일, + 는 적용 후 내용입니다.", output)
        self.assertLess(output.index("[현재 등록된 실행 파일]"), output.index("[변경 diff]"))


    def test_output_shows_mo2_status_external_configs_and_missing_executables(self) -> None:
        missing = CustomExecutableEntry(index=24, title="EasyNPC", binary="G:/Pack/TOOLS/EasyNPC/EasyNPC.exe", working_directory="", arguments="")
        context = RunContext(
            ini_path=Path("G:/Pack/ModOrganizer.ini"),
            instance_root=Path("G:/Pack"),
            game_path=None,
            tool_root=None,
            executables=(missing,),
            mo2_status=Mo2Status(supported=True, running=(Path("G:/Pack/ModOrganizer.exe"),), same_instance=True),
            missing_indices=frozenset({24}),
        )
        report = PatchReport(
            ok=True,
            changed=True,
            summary="dry-run: 파일은 수정하지 않았습니다.",
            diff="",
            missing_binaries=(missing,),
            external=(
                ExternalChange(
                    tool="BethINI",
                    path=Path("G:/Pack/TOOLS/BethINI/BethINI.ini"),
                    changed_lines=(("sGamePath=D:\\Pack\\Stock Game\\", "sGamePath=G:\\Pack\\Stock Game\\"),),
                    count=1,
                    sensitive=False,
                    old_bytes=b"",
                    new_bytes=b"",
                ),
                ExternalChange(
                    tool="SSE-AT",
                    path=Path("G:/Pack/TOOLS/SSE-AT/data/user/config.json"),
                    changed_lines=(),
                    count=3,
                    sensitive=True,
                    old_bytes=b"",
                    new_bytes=b"",
                ),
            ),
        )

        output = format_log(dry_run=True, context=context, discovery_warnings=(), report=report, backup=True)

        self.assertIn("[MO2 실행 상태]", output)
        self.assertIn("이 모드팩의 MO2가 실행 중입니다", output)
        self.assertIn("24. EasyNPC  [warn] 실행 파일 없음", output)
        self.assertIn("[외부 툴 설정 파일]", output)
        self.assertIn("[BethINI]", output)
        self.assertIn("민감한 정보", output)
        self.assertIn("[실행 파일이 없는 항목]", output)


class ScreenCase(unittest.TestCase):
    """화면에 보이는 글과 버튼만으로 쓰고, 작업이 끝날 때까지 기다린다."""

    def setUp(self) -> None:
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.addCleanup(mock.patch.stopall)
        self.base = _base(td.name)
        mock.patch.object(shell, "wants_motion", return_value=False).start()
        self.opened = mock.patch.object(shell, "open_with_explorer").start()
        self.app = App()
        self.addCleanup(self._close_app)

    def _close_app(self) -> None:
        # 그림과 글꼴은 만든 스레드에서 지워야 한다. 두면 다음 테스트의 작업 스레드가 지우려다 오래 기다린다.
        self.app.destroy()
        del self.app
        gc.collect()

    def _moved_pack(self, name: str = "Pack") -> Path:
        pack = _make_pack(self.base / name)
        _write_ini(pack, _under(self.base / "Old"), game=self.base / "Old" / "Stock Game")
        return pack

    def _correct_pack(self, name: str = "Pack") -> Path:
        pack = _make_pack(self.base / name)
        _write_ini(pack, _under(pack), game=pack / "Stock Game")
        return pack

    def _wait(self, ready=None) -> None:
        ready = ready or (lambda: not self.app.busy)

        def poll() -> None:
            if ready():
                self.app.quit()
            else:
                self.app.after(10, poll)

        self.app.after(10, poll)
        timeout = self.app.after(20_000, self.app.quit)
        self.app.mainloop()
        self.app.after_cancel(timeout)
        self.assertTrue(ready(), "작업이 끝나지 않았다")

    def _open(self, folder: Path) -> None:
        self.app.open_pack(folder)
        self._wait()

    def _widgets(self) -> list[tk.Widget]:
        self.app.update()
        found, waiting = [], [self.app]
        while waiting:
            widget = waiting.pop(0)
            found.append(widget)
            waiting += [w for w in widget.winfo_children() if w.winfo_manager() and isinstance(w, tk.Widget)]
        return found[1:]

    def _text(self) -> str:
        """화면에 보이는 모든 글. 경로는 비교하기 쉽게 /로 바꾸고, 자리가 좁아 바뀐 줄을 잇는다."""
        parts = []
        for widget in self._widgets():
            if "text" in widget.keys():
                parts.append(str(widget.cget("text")))
            elif isinstance(widget, tk.Text):
                parts.append(widget.get("1.0", "end"))
            elif isinstance(widget, tk.Canvas):
                parts += [widget.itemcget(i, "text") for i in widget.find_all() if widget.type(i) == "text"]
        return "\n".join(parts).replace("\\\n", "\\").replace("\\", "/")

    def _headline(self) -> str:
        return self.app.panel._headline

    def _button(self, text: str):
        """그 글이 적힌 버튼. 없으면 None."""
        return next((w for w in self._widgets() if w.winfo_class() == "TButton" and text in str(w.cget("text"))), None)

    def _enabled(self, text: str) -> bool:
        button = self._button(text)
        return button is not None and not button.instate(["disabled"])

    def _press(self, text: str) -> None:
        button = self._button(text)
        self.assertIsNotNone(button, f"'{text}' 버튼이 없다")
        button.invoke()
        self._wait()

    def _row(self, text: str) -> Row:
        rows = [w for w in self._widgets() if isinstance(w, Row)]
        return next(r for r in rows if any(text in str(c.cget("text")) for c in r.winfo_children()))


class TestScreen(ScreenCase):
    def test_first_screen_offers_only_choosing_a_pack(self) -> None:
        self.assertIn("이 PC의 모드팩", self._text())
        self.assertIn("어떤 파일도 바뀌지 않습니다", self._text())
        self.assertTrue(self._enabled("폴더 고르기"))
        for hidden in ("고치기", "되돌리기", "MO2 켜기", "기록"):
            self.assertIsNone(self._button(hidden))

    def test_choosing_a_folder_checks_it_without_writing(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        with mock.patch.object(gui.filedialog, "askdirectory", return_value=str(pack)):
            self._press("폴더 고르기")
        self.assertIn("옛 위치를 가리킵니다", self._headline())
        self.assertIn("실행 항목", self._text())
        self.assertTrue(self._enabled("곳 고치기"))
        self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())

    def test_cancelling_the_folder_dialog_changes_nothing(self) -> None:
        with mock.patch.object(gui.filedialog, "askdirectory", return_value=""):
            self._press("폴더 고르기")
        self.assertIn("이 PC의 모드팩", self._text())

    def test_folder_inside_the_pack_is_corrected(self) -> None:
        pack = self._moved_pack()
        self._open(pack / "mods")
        self.assertEqual((str(pack), pack / "ModOrganizer.ini"), (self.app.outcome.target.pack, self.app.outcome.target.ini))
        self.assertTrue(self._enabled("곳 고치기"))

    def test_several_packs_wait_for_a_choice(self) -> None:
        one, two = self._moved_pack("Games/One"), self._moved_pack("Games/Two")
        self._open(one.parent)
        self.assertIn("모드팩이 2개", self._headline())
        self.assertIn(one.as_posix(), self._text())
        self.assertIsNone(self._button("고치기"))

        self._row("Two").command()
        self._wait()
        self.assertEqual(two / "ModOrganizer.ini", self.app.outcome.target.ini)

    def test_folder_without_mo2_explains_what_to_choose(self) -> None:
        (self.base / "Empty").mkdir()
        self._open(self.base / "Empty")
        self.assertIn("MO2를 찾지 못했습니다", self._headline())
        self.assertIn("ModOrganizer.exe", self._text())
        self.assertIn((self.base / "Empty").as_posix(), self._text())
        self.assertTrue(self._enabled("폴더 고르기"))

    def test_folder_that_does_not_exist_is_explained(self) -> None:
        self._open(self.base / "Gone")
        self.assertIn("폴더를 찾을 수 없습니다", self._headline())
        self.assertIn((self.base / "Gone").as_posix(), self._text())
        self.assertIn("드라이브가 연결되지 않았을 수 있습니다", self._text())

    def test_correct_pack_is_told_apart_from_an_unsolved_one(self) -> None:
        self._open(self._correct_pack("Good"))
        self.assertEqual(("good", "고칠 것이 없습니다"), (self.app.verdict.tone, self._headline()))
        self.assertIsNone(self._button("고치기"))

        broken = self._correct_pack("Broken")
        (broken / "tools" / "LOOT" / "LOOT.exe").unlink()
        self._open(broken)
        self.assertEqual("attention", self.app.verdict.tone)
        self.assertIn("실행 파일이 없는 항목 1개", self._text())
        self.assertIn((broken / "tools/LOOT/LOOT.exe").as_posix(), self._text())

    def test_result_shows_the_file_and_every_change_before_the_button(self) -> None:
        pack = self._moved_pack()
        self._open(pack)
        text = self._text()
        for part in ((pack / "ModOrganizer.ini").as_posix(), (self.base / "Old").as_posix(), "실행 항목", "게임 폴더", ".bak"):
            self.assertIn(part, text)
        self.assertNotIn("Old/tools/LOOT/LOOT.exe", text)
        self._row("실행 항목").command()
        self.assertIn((self.base / "Old/tools/LOOT/LOOT.exe").as_posix(), self._text())
        self.assertIn((pack / "tools/LOOT/LOOT.exe").as_posix(), self._text())
        self._row("실행 항목").command()
        self.assertNotIn("Old/tools/LOOT/LOOT.exe", self._text())

    def test_apply_then_undo_restores_every_file(self) -> None:
        pack = self._moved_pack()
        _, config = _add_synthesis(pack, self.base / "Old")
        files = (pack / "ModOrganizer.ini", config)
        before = [f.read_bytes() for f in files]
        self._open(pack)
        self._press("곳 고치기")
        self.assertIn("고쳤습니다", self._headline())
        for file, old in zip(files, before):
            self.assertNotEqual(old, file.read_bytes())
        self.assertIsNone(self._button("고치기"))

        self._press("되돌리기")
        self.assertIn("되돌렸습니다", self._text())
        self.assertEqual(before, [f.read_bytes() for f in files])
        self.assertIsNone(self._button("되돌리기"))
        self.assertTrue(self._enabled("곳 고치기"))  # 바로 다시 고칠 수 있다

    def test_undo_asks_when_the_file_changed_after_applying(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        before = ini.read_bytes()
        self._open(pack)
        self._press("곳 고치기")
        later = ini.read_bytes() + b"[Extra]\r\nadded=1\r\n"
        ini.write_bytes(later)

        self._press("되돌리기")
        self.assertIn("고친 뒤에 바뀐 파일이 있습니다: ModOrganizer.ini", self._text())
        self._press("취소")
        self.assertEqual(later, ini.read_bytes())

        self._press("되돌리기")
        self._press("그래도 되돌리기")
        self.assertEqual(before, ini.read_bytes())
        self.assertIn(later, [f.read_bytes() for f in pack.glob("ModOrganizer.ini.bak*")])

    def test_failed_undo_can_be_tried_again(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        before = ini.read_bytes()
        self._open(pack)
        self._press("곳 고치기")
        repaired = ini.read_bytes()
        with mock.patch.object(gui, "undo", side_effect=PermissionError(13, "in use")):
            self._press("되돌리기")
        self.assertEqual("되돌리지 못했습니다", self._headline())
        self.assertIn("고친 내용이 아직 남아 있습니다", self._text())
        self.assertEqual(repaired, ini.read_bytes())
        self._press("되돌리기")
        self.assertEqual(before, ini.read_bytes())

    def test_running_mo2_blocks_the_button_until_it_closes(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        running = Mo2Status(supported=True, running=(pack / "ModOrganizer.exe",), same_instance=True)
        with mock.patch.object(repair, "check_mo2_status", return_value=running):
            self._open(pack)
            self.assertIn("MO2가 켜져 있습니다", self._text())
            self.assertFalse(self._enabled("곳 고치기"))
            self._press("켜 둔 채 고치기")
            self.assertIn("덮어쓸 수 있습니다", self._text())
            self._press("취소")
            self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())
        self._wait(lambda: self._enabled("곳 고치기"))  # MO2를 끄면 저절로 켜진다

        with mock.patch.object(repair, "check_mo2_status", return_value=running):
            self._wait(lambda: not self._enabled("곳 고치기"))
            self._press("켜 둔 채 고치기")
            self._press("그래도 고치기")
        self.assertNotEqual(before, (pack / "ModOrganizer.ini").read_bytes())

    def test_undo_while_mo2_runs_says_why_the_button_is_locked(self) -> None:
        pack = self._moved_pack()
        self._open(pack)
        self._press("곳 고치기")
        running = Mo2Status(supported=True, running=(pack / "ModOrganizer.exe",), same_instance=True)
        with mock.patch.object(repair, "check_mo2_status", return_value=running):
            self._press("되돌리기")
            self._press("그래도 되돌리기")
            self.assertIn("되돌렸습니다", self._text())
            self.assertIn("MO2가 켜져 있습니다", self._text())
            self.assertFalse(self._enabled("곳 고치기"))

    def test_mo2_started_just_before_writing_stops_it(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        self._open(pack)
        running = Mo2Status(supported=True, running=(pack / "ModOrganizer.exe",), same_instance=True)
        with mock.patch.object(repair, "check_mo2_status", return_value=running):
            self._press("곳 고치기")
            self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())
            self.assertFalse(self._enabled("곳 고치기"))
            self.assertIn("MO2가 켜져 있습니다", self._text())

    def test_read_only_file_is_reported_before_applying(self) -> None:
        pack = self._moved_pack()
        real = os.access
        ini = pack / "ModOrganizer.ini"
        with mock.patch.object(os, "access", lambda path, mode: Path(path) != ini and real(path, mode)):
            self._open(pack)
        self.assertIn("읽기 전용", self._text())
        self.assertFalse(self._enabled("곳 고치기"))
        self._press("다시 검사")
        self.assertTrue(self._enabled("곳 고치기"))

    def test_failed_write_is_explained_and_can_be_retried(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        self._open(pack)
        with mock.patch("mo2_path_wizard.patcher.write_backup", side_effect=PermissionError(13, "in use")):
            self._press("곳 고치기")
        self.assertEqual(("bad", "고치지 못했습니다"), (self.app.verdict.tone, self._headline()))
        self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())
        self._press("다시 검사")
        self.assertTrue(self._enabled("곳 고치기"))

    def test_nothing_interrupts_writing(self) -> None:
        self._open(self._moved_pack())
        screen = self._headline()
        self.app.busy = "writing"
        for interrupt in (self.app._close, self.app._go_back, self.app._check_again, self.app._browse_pack, lambda: self.app.open_pack("x")):
            interrupt()
            self.assertTrue(self.app.winfo_exists())
            self.assertEqual(screen, self._headline())
        self.app.busy = ""

    def test_second_click_does_not_press_the_button_that_replaced_the_first(self) -> None:
        pack = self._moved_pack()
        self._open(pack)

        def click(text: str, time: int) -> None:
            button = self._button(text)
            for event in ("<Enter>", "<Button-1>", "<ButtonRelease-1>"):
                button.event_generate(event, time=time, x=5, y=5)
            self._wait()

        click("곳 고치기", 1000)
        self.assertIn("고쳤습니다", self._headline())
        click("MO2 켜기", 1200)
        self.opened.assert_not_called()
        click("MO2 켜기", 3000)
        self.opened.assert_called_once_with(pack / "ModOrganizer.exe")

    def test_keys_press_the_focused_button_and_cancel_a_question(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        self._open(pack)
        self.app._ask_running()
        self.app.focus_force()
        self.app.update()
        self.app.event_generate("<Escape>")
        self.assertTrue(self._enabled("곳 고치기"))  # 목록으로 나가지 않고 질문만 닫는다
        self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())

        self._button("곳 고치기").focus_force()
        self.app.update()
        self._button("곳 고치기").event_generate("<Return>")
        self._wait()
        self.assertIn("고쳤습니다", self._headline())

    def test_changing_a_setting_checks_again(self) -> None:
        pack = self._moved_pack()
        _add_synthesis(pack, self.base / "Old")
        self._open(pack)
        self.assertIn("툴 설정 파일 1개", self._text())
        self._press("설정")
        next(w for w in self._widgets() if w.winfo_class() == "TCheckbutton").invoke()
        self._press("완료")
        self.assertNotIn("툴 설정 파일", self._text())
        self.assertFalse(self.app.options.external_configs)

    def test_leaving_settings_unchanged_returns_to_the_result(self) -> None:
        self._open(self._moved_pack())
        outcome = self.app.outcome
        for leave in (lambda: self._press("완료"), self.app._go_back):
            self._press("설정")
            leave()
            self.assertTrue(self._enabled("곳 고치기"))
            self.assertIs(outcome, self.app.outcome)

    def test_folder_chosen_in_settings_is_used(self) -> None:
        self._open(self._moved_pack())
        game = self.base / "Elsewhere"
        game.mkdir()
        (game / "SkyrimSE.exe").write_bytes(b"")
        with mock.patch.object(gui.filedialog, "askdirectory", return_value=str(game)):
            self.app._choose_path("game_path")
        self._wait()
        self.assertIn(game.as_posix(), self._text())
        self._press("곳 고치기")
        self.assertIn("Elsewhere", (self.base / "Pack" / "ModOrganizer.ini").read_text(encoding="utf-8"))

    def test_choosing_another_pack_does_not_keep_the_previous_choices(self) -> None:
        one, two = (self._moved_pack(name) for name in ("One", "Two"))
        self._open(one)
        self.app._set_path("game_path", self.base)
        self._wait()
        self._open(two)
        self.assertEqual(repair.Target(pack=str(two)), self.app.outcome.asked)
        self.assertEqual(two / "Stock Game", self.app.outcome.target.game_path)

    def test_choosing_an_ini_switches_to_its_pack(self) -> None:
        one, two = self._moved_pack("One"), self._moved_pack("Two")
        self._open(one)
        with mock.patch.object(gui.filedialog, "askopenfilename", return_value=str(two / "ModOrganizer.ini")):
            self.app._choose_path("ini")
        self._wait()
        target = self.app.outcome.target
        self.assertEqual((str(two), two, two / "Stock Game"), (target.pack, target.instance_root, target.game_path))
        self.assertIn(two.as_posix(), self._text())
        self.assertNotIn(one.as_posix(), self._text())

    def test_result_of_the_previous_pack_is_dropped(self) -> None:
        one, two = self._moved_pack("One"), self._correct_pack("Two")
        release, real = threading.Event(), gui.inspect
        self.addCleanup(release.set)

        def inspect(target, options):
            if target.pack == str(one):
                release.wait(10)  # 먼저 고른 모드팩의 검사가 나중에 끝난다
            return real(target, options)

        with mock.patch.object(gui, "inspect", inspect):
            self.app.open_pack(one)
            self._open(two)
            release.set()
            self.app.after(300, self.app.quit)
            self.app.mainloop()
        self.assertEqual(two / "ModOrganizer.ini", self.app.outcome.target.ini)
        self.assertEqual("고칠 것이 없습니다", self._headline())

    def test_leaving_during_a_check_stays_on_the_list(self) -> None:
        self.app.open_pack(self._moved_pack())
        self.app._go_back()
        self.app.after(300, self.app.quit)
        self.app.mainloop()
        self.assertIn("이 PC의 모드팩", self._text())
        self.assertEqual("", self.app.busy)

    def test_original_folder_is_asked_only_when_needed(self) -> None:
        original, copy = _make_pack(self.base / "a" / "Pack"), self._correct_pack("b/Pack")
        other = self._correct_pack("Other")
        _add_synthesis(copy, original)
        self._open(copy)
        self.assertIn("원래 있던 폴더인가요", self._text())
        self.assertIn(original.as_posix(), self._text())

        self._press("여기서 옮겼습니다")
        self.assertIn("툴 설정 파일 1개", self._text())
        self._press("취소")  # 잘못 골랐으면 되돌릴 수 있다
        self.assertNotIn("툴 설정 파일 1개", self._text())

        self._press("여기서 옮겼습니다")
        self._open(other)
        self.assertNotIn("원래 있던 폴더", self._text())
        self.assertIsNone(self.app.target.original_root)

    def test_log_opens_at_the_summary_and_can_be_copied(self) -> None:
        self._open(self._moved_pack())
        self._press("기록")
        text = next(w for w in self._widgets() if isinstance(w, tk.Text))
        self.assertIsNotNone(text.bbox(text.search("[적용 예정 요약]", "1.0", "end")))
        self._press("복사")
        self.assertIn("[변경 diff]", self.app.clipboard_get())
        self.app._go_back()
        self.assertTrue(self._enabled("곳 고치기"))

    def test_nothing_is_cut_off_in_the_smallest_window(self) -> None:
        one, two = (self._moved_pack(f"A Rather Long Folder Name For Mods/{name} Pack With A Long Name") for name in ("One", "Two"))
        _add_synthesis(one, self.base / "Old")
        with mock.patch.object(shell, "places_to_search", return_value=[self.base]):
            self.app.search_this_pc()
            self._wait(lambda: not self.app.searching and all(k.tone != "plain" for k in self.app.known.values()))
        self.app.geometry("{}x{}".format(*self.app.minsize()))
        self._open(one)
        self._press("곳 고치기")
        self._open(two)  # 버튼이 가장 많은 때는 다른 모드팩을 되돌릴 수 있고 MO2도 켜져 있을 때다
        running = Mo2Status(supported=True, running=(two / "ModOrganizer.exe",), same_instance=True)
        app = self.app
        with mock.patch.object(repair, "check_mo2_status", return_value=running):
            for screen in (app.show_result, app._ask_running, app.show_log, app.show_settings, app.show_home):
                screen()
                self.assertEqual([], self._cut_off(), screen.__name__)
                if shell.WINDOWS:  # 한글 글꼴이 없는 환경에서는 글의 너비를 잴 수 없다
                    words = next(w for w in app.page.foot.winfo_children() if w.winfo_class() == "TLabel")
                    lines = words.winfo_height() / app.look.body.metrics("linespace")
                    self.assertLess(lines, 3.5, "버튼 옆의 글이 기둥처럼 접혔다")

    def _cut_off(self) -> list[str]:
        """글이 다 보이지 않거나 버튼 줄이 창 밖으로 나간 위젯."""
        self.app.update()
        bottom, bad = self.app.winfo_rooty() + self.app.winfo_height(), []
        for widget in self._widgets():
            if widget.winfo_class() in ("TButton", "TLabel", "Label"):
                small = widget.winfo_width() < widget.winfo_reqwidth() or widget.winfo_height() < widget.winfo_reqheight()
                outside = widget.master is self.app.page.foot and widget.winfo_rooty() + widget.winfo_height() > bottom
                if small or outside:
                    bad.append(str(widget.cget("text")))
        return bad

    def test_exe_inside_a_pack_finds_it(self) -> None:
        pack = self._moved_pack()
        for folder in (pack, pack / "tools"):
            with mock.patch.multiple(gui.sys, create=True, frozen=True, executable=str(folder / "gui.exe")):
                self.assertEqual(pack, gui._pack_around_exe())
        self.assertIsNone(gui._pack_around_exe())  # 파이썬으로 켰을 때


class TestPackList(ScreenCase):
    def _search(self) -> None:
        with mock.patch.object(shell, "places_to_search", return_value=[self.base]):
            self.app.search_this_pc()
            self._wait(lambda: not self.app.searching and all(k.tone != "plain" for k in self.app.known.values()))

    def test_packs_of_this_pc_are_listed_with_their_state(self) -> None:
        moved, good = self._moved_pack("Games/Moved"), self._correct_pack("Good")
        before = [(p / "ModOrganizer.ini").read_bytes() for p in (moved, good)]
        self._search()
        self.assertEqual({moved: "fix", good: "good"}, {root: known.tone for root, known in self.app.known.items()})
        self.assertIn("고칠 곳", self._text())
        self.assertIn("정상", self._text())
        self.assertEqual(before, [(p / "ModOrganizer.ini").read_bytes() for p in (moved, good)])

    def test_listed_pack_opens_and_its_state_follows_the_repair(self) -> None:
        moved = self._moved_pack()
        self._search()
        self._row("Pack").focus_force()
        self.app.update()
        self._row("Pack").event_generate("<Return>")
        self._wait()
        self._press("곳 고치기")
        self.app._go_back()
        self.assertEqual("good", self.app.known[moved].tone)
        self.assertNotIn("고칠 곳", self._text())
        self._row("Pack").command()  # 고친 뒤에는 다시 검사한다
        self._wait()
        self.assertEqual("고칠 것이 없습니다", self._headline())

    def test_settings_changed_on_the_list_are_used(self) -> None:
        pack = self._moved_pack()
        _add_synthesis(pack, self.base / "Old")
        self._search()
        self.app.options = repair.Options(external_configs=False)
        self._row("Pack").command()
        self._wait()
        self.assertFalse(self.app.outcome.options.external_configs)
        self.assertNotIn("툴 설정 파일", self._text())

    def test_searching_again_drops_the_previous_search(self) -> None:
        pack = self._moved_pack()
        old, new = self.app.options, repair.Options(external_configs=False)
        started, again, release, real = threading.Event(), threading.Event(), threading.Event(), gui.inspect
        self.addCleanup(release.set)

        def inspect(target, options):
            if options == old:
                started.set()
                again.wait(10)
            else:
                again.set()
                release.wait(10)  # 다시 찾은 뒤에 첫 번째 검사의 결과가 먼저 온다
            return real(target, options)

        with mock.patch.object(gui, "inspect", inspect), mock.patch.object(shell, "places_to_search", return_value=[self.base]):
            self.app.search_this_pc()
            self._wait(started.is_set)
            self.app.options = new
            self.app.search_this_pc()
            self.app.after(300, self.app.quit)
            self.app.mainloop()
            release.set()
            self._wait(lambda: self.app.known[pack].outcome is not None)
        self.assertEqual(new, self.app.known[pack].outcome.options)

    def test_list_waits_while_the_user_is_waiting(self) -> None:
        listed, chosen = self._correct_pack("Listed"), self._correct_pack("Elsewhere/Chosen")
        checked, release, real = [], threading.Event(), gui.inspect
        self.addCleanup(release.set)

        def inspect(target, options):
            checked.append(target.pack or target.ini.parent.name)
            if target.pack:
                release.wait(10)  # 사용자가 고른 모드팩을 검사하는 중
            return real(target, options)

        with (
            mock.patch.object(gui, "inspect", inspect),
            mock.patch.object(gui, "packs_in", lambda _folders: iter([(listed, listed / "ModOrganizer.ini")])),
        ):
            self.app.open_pack(chosen)
            self.app.search_this_pc()
            self._wait(lambda: listed in self.app.known)
            self.app.after(300, self.app.quit)
            self.app.mainloop()
            self.assertEqual([str(chosen)], checked)
            release.set()
            self._wait(lambda: self.app.known[listed].tone == "good")
        self.assertEqual([str(chosen), "Listed"], checked)

    def test_searching_again_keeps_a_pack_chosen_by_hand(self) -> None:
        listed, chosen = self._correct_pack("Drive/Listed"), self._correct_pack("Network/Chosen")
        self._open(chosen)
        self.app.show_home()
        for expected in ({listed, chosen}, {listed}):
            with mock.patch.object(shell, "places_to_search", return_value=[listed.parent]):
                self._press("다시 찾기")
                self._wait(lambda: not self.app.searching and all(k.tone != "plain" for k in self.app.known.values()))
            self.assertEqual(expected, set(self.app.known))
            (chosen / "ModOrganizer.ini").unlink(missing_ok=True)  # 지운 모드팩은 다음에 찾을 때 빠진다

    def test_nothing_found_says_what_to_do(self) -> None:
        self._search()
        self.assertIn("모드팩을 찾지 못했습니다", self._text())
        self.assertTrue(self._enabled("폴더 고르기"))

    def test_stale_result_from_the_list_is_not_written(self) -> None:
        pack = self._moved_pack()
        self._search()
        _, config = _add_synthesis(pack, self.base / "Old")
        before = [f.read_bytes() for f in (pack / "ModOrganizer.ini", config)]
        self._row("Pack").command()
        self._wait()
        self._press("곳 고치기")
        self.assertEqual(before, [f.read_bytes() for f in (pack / "ModOrganizer.ini", config)])
        self.assertIn("다시 검사했습니다", self._text())
        self.assertIn("Synthesis", self._text())

    def test_unreadable_pack_does_not_stop_the_others(self) -> None:
        bad, good = self._correct_pack("Bad"), self._correct_pack("Good")
        real = gui.inspect

        def inspect(target, options):
            if target.ini.parent == bad:
                raise OSError("read error")
            return real(target, options)

        with mock.patch.object(gui, "inspect", inspect):
            self._search()
        self.assertEqual(("bad", "good"), (self.app.known[bad].tone, self.app.known[good].tone))


class TestWaysToOpen(ScreenCase):
    def test_dropped_or_pasted_path_opens_the_pack(self) -> None:
        pack = self._moved_pack()
        self.app.clipboard_clear()
        self.app.clipboard_append(f'"{pack}"')
        for way in (lambda: self.app._on_drop([str(pack / "tools")]), lambda: self.app._on_drop([str(pack / "ModOrganizer.ini")]), self.app._paste):
            self.app.show_home()
            way()
            self._wait()
            self.assertEqual(pack / "ModOrganizer.ini", self.app.outcome.target.ini)

    def test_mo2_starts_only_when_asked_and_only_if_it_is_there(self) -> None:
        pack = self._correct_pack()
        (pack / "ModOrganizer.exe").unlink()
        self._open(pack)
        self.assertIsNone(self._button("MO2 켜기"))
        (pack / "ModOrganizer.exe").write_bytes(b"")
        self._press("다시 검사")
        self.opened.assert_not_called()
        self._press("MO2 켜기")
        self.opened.assert_called_once_with(pack / "ModOrganizer.exe")
        self._press("폴더 열기")
        self.opened.assert_called_with(pack)


class TestPanel(unittest.TestCase):
    def test_motion_ends_in_the_same_picture_and_stops(self) -> None:
        root = tk.Tk()
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        look = Look(root, dark=False)
        panels = [Panel(root, look, motion=motion) for motion in (True, False)]
        for panel in panels:
            panel.pack(side="left", fill="y")
        stops = Stop("옮기기 전 위치", "D:\\Old"), Stop("지금 위치", "E:\\New")

        def picture(panel: Panel) -> list[tuple]:
            items = ((panel.type(i), panel.coords(i), panel.itemcget(i, "fill") if panel.type(i) != "image" else "") for i in panel.find_all())
            return [panel["background"].lower(), *sorted(items, key=str)]

        def wait(ms: int) -> None:
            root.after(ms, root.quit)
            root.mainloop()

        for tone, link in (("fix", "broken"), ("plain", "moving"), ("good", "whole"), ("attention", "broken")):
            for panel in panels:
                panel.show(tone, "제목", "설명", stops=stops, link=link)
            wait(300)
            if link == "moving":
                self.assertIsNotNone(panels[0]._timer)  # 끝날 때까지 계속 움직인다
                continue
            wait(1000)
            self.assertIsNone(panels[0]._timer)
            self.assertEqual(picture(panels[1]), picture(panels[0]))


class TestPaths(unittest.TestCase):
    def test_long_path_keeps_both_ends(self) -> None:
        def fits(text: str) -> bool:
            return len(text) <= 60

        short = shorten("D:\\" + "\\".join(f"folder{i}" for i in range(20)), fits)
        self.assertTrue(fits(short))
        self.assertTrue(short.startswith("D:\\…\\") and short.endswith("folder18\\folder19"))
        self.assertEqual("D:\\Pack", shorten("D:\\Pack", fits))
        self.assertEqual("…" + "x" * 59, shorten("D:\\" + "x" * 200, fits))
        self.assertEqual("…", shorten("D:\\Pack", lambda text: len(text) <= 1))

    def test_path_breaks_after_a_backslash(self) -> None:
        font = mock.Mock(measure=len)
        self.assertEqual("D:\\Games\\\nLorerim", fold("D:\\Games\\Lorerim", font, 10))
        self.assertEqual("이유\nD:\\Games\\\nLorerim", fold("이유\nD:\\Games\\Lorerim", font, 10))
        self.assertEqual("D:\\Games", fold("D:\\Games", font, 10))


if __name__ == "__main__":
    unittest.main()
