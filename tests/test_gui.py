import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from mo2_path_wizard import gui
from mo2_path_wizard.external import ExternalChange
from mo2_path_wizard.gui import _App, _PreviewContext, _format_run_output
from mo2_path_wizard.mo2proc import Mo2Status
from mo2_path_wizard.patcher import CustomExecutableEntry, PatchReport

from test_other_packs import _add_synthesis, _base, _make_pack, _under, _write_ini


class TestGuiPreviewOutput(unittest.TestCase):
    def test_preview_output_includes_current_executables_before_diff(self) -> None:
        context = _PreviewContext(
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

        output = _format_run_output(dry_run=True, context=context, discovery_warnings=(), report=report)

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
        context = _PreviewContext(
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
                    new_bytes=b"",
                ),
                ExternalChange(
                    tool="SSE-AT",
                    path=Path("G:/Pack/TOOLS/SSE-AT/data/user/config.json"),
                    changed_lines=(),
                    count=3,
                    sensitive=True,
                    new_bytes=b"",
                ),
            ),
        )

        output = _format_run_output(dry_run=True, context=context, discovery_warnings=(), report=report)

        self.assertIn("[MO2 실행 상태]", output)
        self.assertIn("이 모드팩의 MO2가 실행 중입니다", output)
        self.assertIn("24. EasyNPC  [warn] 실행 파일 없음", output)
        self.assertIn("[외부 툴 설정 파일]", output)
        self.assertIn("[BethINI]", output)
        self.assertIn("민감한 정보", output)
        self.assertIn("[실행 파일이 없는 항목]", output)


class ScreenCase(unittest.TestCase):
    """버튼을 누르고 작업이 끝날 때까지 기다린 뒤, 사용자가 보는 것을 확인한다."""

    def setUp(self) -> None:
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = _base(td.name)
        self.app = _App()
        self.addCleanup(self.app.destroy)
        # 실제 대화 상자가 뜨면 테스트가 멈춘다.
        self.confirm = mock.patch.object(gui.messagebox, "askokcancel", return_value=True).start()
        self.confirm_running = mock.patch.object(gui.messagebox, "askyesno", return_value=False).start()
        self.addCleanup(mock.patch.stopall)

    def _moved_pack(self, name: str = "Pack") -> Path:
        pack = _make_pack(self.base / name)
        _write_ini(pack, _under(self.base / "Old"), game=self.base / "Old" / "Stock Game")
        return pack

    def _correct_pack(self, name: str = "Pack") -> Path:
        pack = _make_pack(self.base / name)
        _write_ini(pack, _under(pack), game=pack / "Stock Game")
        return pack

    def _wait(self) -> None:
        def poll() -> None:
            if self.app._checking or self.app._writing:
                self.app.after(10, poll)
            else:
                self.app.quit()

        self.app.after(10, poll)
        timeout = self.app.after(20_000, self.app.quit)
        self.app.mainloop()
        self.app.after_cancel(timeout)
        self.assertFalse(self.app._checking or self.app._writing, "작업이 끝나지 않았다")

    def _open(self, folder: Path) -> None:
        self.app.open_pack(folder)
        self._wait()

    def _press(self, button) -> None:
        button.invoke()
        self._wait()

    def _enabled(self, button) -> bool:
        return str(button.cget("state")) == "normal"

    def _shown(self, widget) -> bool:
        return bool(widget.winfo_manager())


class TestScreen(ScreenCase):
    def test_first_screen_says_what_to_do_and_hides_the_rest(self) -> None:
        app = self.app
        self.assertIn("골라 주세요", app.headline.cget("text"))
        self.assertFalse(self._enabled(app.btn_apply))
        for hidden in (app.btn_undo, app.settings_side, app.pack_row, app.original_row):
            self.assertFalse(self._shown(hidden))

    def test_choosing_a_folder_checks_it_without_writing(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        with mock.patch.object(gui.filedialog, "askdirectory", return_value=str(pack)):
            self._press(self.app.btn_browse_pack)
        self.assertEqual("고칠 것을 찾았습니다", self.app.headline.cget("text"))
        self.assertIn("실행 항목", self.app.advice_lines.cget("text"))
        self.assertTrue(self._enabled(self.app.btn_apply))
        self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())

    def test_cancelling_the_folder_dialog_changes_nothing(self) -> None:
        self._open(self._moved_pack())
        with mock.patch.object(gui.filedialog, "askdirectory", return_value=""):
            self.app.btn_browse_pack.invoke()
        self.assertEqual("고칠 것을 찾았습니다", self.app.headline.cget("text"))

    def test_folder_inside_the_pack_is_corrected(self) -> None:
        pack = self._moved_pack()
        self._open(pack / "mods")
        self.assertEqual(str(pack), self.app.pack_root.get())
        self.assertEqual(str(pack / "ModOrganizer.ini"), self.app.ini_path.get())
        self.assertTrue(self._enabled(self.app.btn_apply))

    def test_several_packs_wait_for_a_choice(self) -> None:
        one, two = self._moved_pack("Games/One"), self._moved_pack("Games/Two")
        self._open(one.parent)
        self.assertTrue(self._shown(self.app.pack_row))
        self.assertEqual((str(one), str(two)), self.app.pack_choice.cget("values"))
        self.assertFalse(self._enabled(self.app.btn_apply))

        self.app.pack_choice.set(str(two))
        self.app.pack_choice.event_generate("<<ComboboxSelected>>")
        self._wait()
        self.assertEqual(str(two / "ModOrganizer.ini"), self.app.ini_path.get())
        self.assertFalse(self._shown(self.app.pack_row))

    def test_folder_without_mo2_explains_what_to_choose(self) -> None:
        (self.base / "Empty").mkdir()
        self._open(self.base / "Empty")
        self.assertIn("MO2를 찾지 못했습니다", self.app.headline.cget("text"))
        self.assertIn("ModOrganizer.exe", self.app.advice_lines.cget("text"))
        self.assertFalse(self._enabled(self.app.btn_apply))

    def test_correct_pack_is_told_apart_from_an_unsolved_one(self) -> None:
        self._open(self._correct_pack("Good"))
        self.assertEqual(("good", "고칠 것이 없습니다"), (self.app.advice.tone, self.app.headline.cget("text")))
        self.assertFalse(self._enabled(self.app.btn_apply))

        broken = self._correct_pack("Broken")
        (broken / "tools" / "LOOT" / "LOOT.exe").unlink()
        self._open(broken)
        self.assertEqual("attention", self.app.advice.tone)
        self.assertIn("실행 파일을 찾지 못한 항목이 1개", self.app.advice_notes.cget("text"))

    def test_confirmation_names_the_pack_and_the_changes(self) -> None:
        pack = self._moved_pack()
        self._open(pack)
        before = (pack / "ModOrganizer.ini").read_bytes()
        self.confirm.return_value = False
        self._press(self.app.btn_apply)
        text = self.confirm.call_args.args[1]
        self.assertIn(str(pack), text)
        self.assertIn("실행 항목", text)
        self.assertIn(".bak", text)
        self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())
        self.assertEqual("고칠 것을 찾았습니다", self.app.headline.cget("text"))

    def test_apply_then_undo_restores_every_file(self) -> None:
        pack = self._moved_pack()
        _, config = _add_synthesis(pack, self.base / "Old")
        files = (pack / "ModOrganizer.ini", config)
        before = [f.read_bytes() for f in files]
        self._open(pack)
        self._press(self.app.btn_apply)
        self.assertEqual("고쳤습니다", self.app.headline.cget("text"))
        for file, old in zip(files, before):
            self.assertNotEqual(old, file.read_bytes())
        self.assertFalse(self._enabled(self.app.btn_apply))

        self._press(self.app.btn_undo)
        self.assertEqual("되돌렸습니다", self.app.headline.cget("text"))
        self.assertEqual(before, [f.read_bytes() for f in files])
        self.assertFalse(self._shown(self.app.btn_undo))

        self._press(self.app.btn_check)
        self.assertEqual("고칠 것을 찾았습니다", self.app.headline.cget("text"))

    def test_undo_warns_when_the_file_changed_after_applying(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        before = ini.read_bytes()
        self._open(pack)
        self._press(self.app.btn_apply)
        later = ini.read_bytes() + b"[Extra]\r\nadded=1\r\n"
        ini.write_bytes(later)

        self.confirm.return_value = False
        self._press(self.app.btn_undo)
        self.assertIn("다른 프로그램이 바꾼 파일", self.confirm.call_args.args[1])
        self.assertEqual(later, ini.read_bytes())
        self.assertTrue(self._shown(self.app.btn_undo))

        self.confirm.return_value = True
        self._press(self.app.btn_undo)
        self.assertEqual(before, ini.read_bytes())
        self.assertIn(later, [f.read_bytes() for f in pack.glob("ModOrganizer.ini.bak*")])

    def test_running_mo2_needs_an_explicit_yes(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        running = Mo2Status(supported=True, running=(pack / "ModOrganizer.exe",), same_instance=True)
        with mock.patch.object(gui, "check_mo2_status", return_value=running):
            self._open(pack)
            self.assertIn("MO2를 종료해 주세요", self.app.advice_notes.cget("text"))
            self._press(self.app.btn_apply)
            self.assertIn(str(pack), self.confirm_running.call_args.args[1])
            self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())
            self.confirm_running.return_value = True
            self._press(self.app.btn_apply)
        self.assertNotEqual(before, (pack / "ModOrganizer.ini").read_bytes())
        self.confirm.assert_not_called()

    def test_mo2_started_during_the_confirmation_is_asked_about(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        self._open(pack)
        stopped = Mo2Status(supported=True, running=(), same_instance=False)
        running = Mo2Status(supported=True, running=(pack / "ModOrganizer.exe",), same_instance=True)
        with mock.patch.object(gui, "check_mo2_status", side_effect=[stopped, running, running]):
            self._press(self.app.btn_apply)
        self.confirm_running.assert_called_once()
        self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())
        self.assertTrue(self._enabled(self.app.btn_apply))

    def test_read_only_file_is_reported_before_applying(self) -> None:
        pack = self._moved_pack()
        real = os.access
        ini = pack / "ModOrganizer.ini"
        with mock.patch.object(os, "access", lambda path, mode: Path(path) != ini and real(path, mode)):
            self._open(pack)
        self.assertIn("읽기 전용", self.app.advice_notes.cget("text"))
        self.assertFalse(self._enabled(self.app.btn_apply))

    def test_failed_write_is_explained_and_can_be_retried(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        self._open(pack)
        with mock.patch("mo2_path_wizard.patcher.write_backup", side_effect=PermissionError(13, "in use")):
            self._press(self.app.btn_apply)
        self.assertEqual("적용하지 못했습니다", self.app.headline.cget("text"))
        self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())
        self._press(self.app.btn_check)
        self.assertTrue(self._enabled(self.app.btn_apply))

    def test_window_stays_open_while_writing(self) -> None:
        self.app._writing = True
        self.app._close()
        self.assertTrue(self.app.winfo_exists())
        self.app._writing = False

    def test_changing_an_option_checks_again(self) -> None:
        pack = self._moved_pack()
        _add_synthesis(pack, self.base / "Old")
        self._open(pack)
        self.assertIn("툴 설정 파일 1개", self.app.advice_lines.cget("text"))
        self.app.external_configs.set(False)
        self._wait()
        self.assertNotIn("툴 설정 파일", self.app.advice_lines.cget("text"))

    def test_setting_typed_after_the_check_is_used(self) -> None:
        pack = self._moved_pack()
        self._open(pack)
        game = self.base / "Elsewhere"
        game.mkdir()
        (game / "SkyrimSE.exe").write_bytes(b"")
        self.app.game_path.set(str(game))
        self._press(self.app.btn_apply)
        self.assertIn(game.name, self.confirm.call_args.args[1])

    def test_choosing_another_pack_does_not_keep_the_previous_target(self) -> None:
        app = self.app
        packs = [self._moved_pack(name) for name in ("One", "Two")]
        for pack in packs:
            self._open(pack)
            self.assertEqual(str(pack / "ModOrganizer.ini"), app.ini_path.get())
        # 직접 고른 INI도 이전 모드팩의 것이다.
        app.ini_path.set(str(packs[1] / "ModOrganizer.ini"))
        app.game_path.set("E:/My Game")
        app.pack_root.set(str(packs[0]))
        self.assertEqual(("", ""), (app.ini_path.get(), app.game_path.get()))
        self.assertFalse(self._enabled(app.btn_apply))
        self._press(app.btn_check)
        self.assertEqual(str(packs[0] / "ModOrganizer.ini"), app.ini_path.get())

    def test_choosing_an_ini_switches_to_its_pack(self) -> None:
        one, two = self._moved_pack("One"), self._moved_pack("Two")
        self._open(one)
        with mock.patch.object(gui.filedialog, "askopenfilename", return_value=str(two / "ModOrganizer.ini")):
            self.app._browse(self.app.ini_path, "ini")
        self._wait()
        self.assertEqual(str(two), self.app.pack_root.get())
        self.assertEqual(str(two), self.app.instance_root.get())
        self.assertEqual(str(two / "Stock Game"), self.app.game_path.get())
        shown = self.app.advice_lines.cget("text").replace("\\", "/")
        self.assertIn(two.as_posix(), shown)
        self.assertNotIn(one.as_posix(), shown)

    def test_result_of_the_previous_pack_is_dropped(self) -> None:
        one, two = self._moved_pack("One"), self._correct_pack("Two")
        self.app.open_pack(one)  # 끝나기 전에 바꾼다
        self._open(two)
        self.app.after(300, self.app.quit)
        self.app.mainloop()
        self.assertEqual(str(two / "ModOrganizer.ini"), self.app.ini_path.get())
        self.assertEqual("고칠 것이 없습니다", self.app.headline.cget("text"))

    def test_original_choice_appears_only_when_needed(self) -> None:
        app = self.app
        original, copy = _make_pack(self.base / "a" / "Pack"), self._correct_pack("b/Pack")
        other = self._correct_pack("Other")
        _add_synthesis(copy, original)
        self._open(copy)
        self.assertTrue(self._shown(app.original_row))
        self.assertIn(original.as_posix(), app.original_choice.cget("values"))
        self.assertIn("원래 폴더", app.advice_notes.cget("text"))

        app.original_root.set(original.as_posix())
        app.original_choice.event_generate("<<ComboboxSelected>>")
        self._wait()
        self.assertIn("툴 설정 파일 1개", app.advice_lines.cget("text"))
        self.assertTrue(self._shown(app.original_row))  # 잘못 골랐으면 되돌릴 수 있다

        self._open(other)
        self.assertFalse(self._shown(app.original_row))
        self.assertIsNone(app._snapshot_inputs(dry_run=True)["original_root"])

    def test_details_open_at_the_summary(self) -> None:
        self._open(self._moved_pack())
        self.app.update()
        self.assertIsNotNone(self.app.output.bbox(self.app.output.search("[적용 예정 요약]", "1.0", "end")))

    def test_buttons_stay_visible_in_the_smallest_window_with_settings_open(self) -> None:
        app = self.app
        app.geometry("980x660")
        self._open(self._moved_pack())
        app.btn_settings.invoke()
        app.update()
        right, bottom = app.winfo_rootx() + app.winfo_width(), app.winfo_rooty() + app.winfo_height()
        for button in (app.btn_browse_pack, app.btn_check, app.btn_apply, app.btn_settings):
            self.assertTrue(button.winfo_viewable())
            self.assertLessEqual(button.winfo_rootx() + button.winfo_width(), right)
            self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), bottom)

    def test_exe_inside_a_pack_finds_it(self) -> None:
        pack = self._moved_pack()
        for folder in (pack, pack / "tools"):
            with mock.patch.multiple(gui.sys, create=True, frozen=True, executable=str(folder / "gui.exe")):
                self.assertEqual(pack, gui._pack_around_exe())
        self.assertIsNone(gui._pack_around_exe())  # 파이썬으로 켰을 때


if __name__ == "__main__":
    unittest.main()
