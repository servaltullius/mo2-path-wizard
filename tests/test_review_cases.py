"""독립 검수에서 찾은 문제가 다시 생기지 않는지 확인한다."""

import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from mo2_path_wizard import fileio, gui, patcher, repair, shell
from mo2_path_wizard.advice import describe
from mo2_path_wizard.discovery import discover_from_root
from mo2_path_wizard.mo2proc import Mo2Status
from mo2_path_wizard.packs import find_pack, pack_above
from mo2_path_wizard.patcher import PatchOptions, patch_modorganizer_ini

from test_gui import ScreenCase
from test_other_packs import _add_synthesis, _base, _make_pack, _run, _under, _write_ini


def _linked(home: Path, mods: Path, *, game: Path) -> Path:
    """INI만 home에 있고 모드는 mods 폴더에 있는 인스턴스."""
    home.mkdir(parents=True)
    return _write_ini(home, _under(mods), game=game, base_directory=mods)


class TestOtherPacksStayUntouched(unittest.TestCase):
    def test_pack_sharing_a_folder_with_another_pack(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            shared, mods = base / "Shared", _make_pack(base / "ModsOfA")
            other = _make_pack(shared / "B")
            _write_ini(other, _under(other), game=other / "Stock Game")
            _, config = _add_synthesis(other, mods)
            (shared / "Stock Game").mkdir()
            ini = _linked(shared / "A", mods, game=mods / "Stock Game")

            search = find_pack(shared / "A")
            found = discover_from_root(search.root, edition="auto", ini_path=search.ini)
            report = patch_modorganizer_ini(
                ini_path=ini,
                instance_root=found.instance_root,
                game_path=found.game_path,
                tool_root=found.tool_root,
                options=PatchOptions(dry_run=True),
            )

            self.assertEqual((shared / "A", mods), (search.root, found.instance_root))
            self.assertNotIn(config, [change.path for change in report.external])
            self.assertFalse(report.changed, report.diff)

    def test_discovery_never_takes_another_pack_as_the_instance(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            mods = _make_pack(base / "ModsOfA")
            other = _make_pack(base / "Shared" / "B")
            _write_ini(other, _under(other), game=other / "Stock Game")
            ini = _linked(base / "Shared" / "A", mods, game=mods / "Stock Game")
            self.assertEqual(mods, discover_from_root(base / "Shared", edition="auto", ini_path=ini).instance_root)

    def test_leftover_folder_beside_the_ini_is_not_the_instance(self) -> None:
        for leftover in ("downloads", "overwrite", "profiles"):
            with self.subTest(leftover=leftover), TemporaryDirectory() as td:
                base = _base(td)
                mods = _make_pack(base / "Mods" / "Inst")
                ini = _linked(base / "AppData" / "ModOrganizer" / "Inst", mods, game=mods / "Stock Game")
                (ini.parent / leftover).mkdir()
                self.assertEqual(mods, discover_from_root(ini.parent, edition="auto").instance_root)

    def test_folder_name_ending_with_a_quote_is_itself(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            for name in ("Pack", "Pack'"):
                _write_ini(_make_pack(base / name), [], game=base / name / "Stock Game")
            self.assertEqual(base / "Pack'", find_pack(base / "Pack'").root)
            self.assertEqual(base / "Pack", find_pack(f"'{base / 'Pack'}'").root)


class TestSeparateMo2(unittest.TestCase):
    def test_every_folder_of_the_pack_finds_it(self) -> None:
        with TemporaryDirectory() as td:
            pack = _base(td) / "Games" / "Pack"
            for folder in ("MO2", "My Mods/mods", "tools/SSEEdit"):
                (pack / folder).mkdir(parents=True)
            ini = pack / "MO2" / "ModOrganizer.ini"
            ini.write_text("[Settings]\nbase_directory=D:/Old/My Mods\n", encoding="utf-8")
            (pack / "MO2" / "ModOrganizer.exe").write_bytes(b"")
            for folder in (pack, pack / "MO2", pack / "My Mods" / "mods", pack / "tools" / "SSEEdit"):
                with self.subTest(folder=folder.name):
                    self.assertEqual((pack, ini), pack_above(folder))
            self.assertIsNone(pack_above(pack.parent))


class TestHonestSummary(unittest.TestCase):
    def test_unchecked_programs_are_not_called_found(self) -> None:
        for binary in ("", "tools/gone.exe", "%BASE_DIR%/tools/LOOT/LOOT.exe"):
            with self.subTest(binary=binary), TemporaryDirectory() as td:
                pack = _make_pack(_base(td) / "Pack")
                ini = _write_ini(pack, [*_under(pack), binary], game=pack / "Stock Game")
                verdict = describe(_run(ini, dry_run=True, auto_add_missing=False))
                self.assertEqual("attention", verdict.tone)
                self.assertNotIn("모두 찾았습니다", verdict.text)
                self.assertIn("Tool 5", str(verdict.tasks))

    def test_skipped_tool_config_is_mentioned(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(_base(td) / "새 모드팩")
            old = _base(td) / "Old"
            config = pack / "tools" / "BethINI" / "Bethini.ini"
            config.parent.mkdir()
            config.with_name("Bethini.exe").write_bytes(b"")
            config.write_bytes(b"sName=\xe9\r\nsGamePath=" + str(old / "Stock Game").encode() + b"\r\n")
            ini = _write_ini(pack, _under(old), game=old / "Stock Game")
            report = _run(ini, dry_run=True)
            self.assertFalse(report.external)
            self.assertIn("Bethini.ini", str(describe(report).tasks))

    def test_paths_left_for_another_pack_are_mentioned(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            pack, other = _make_pack(base / "New"), _make_pack(base / "Other")
            _write_ini(other, _under(other), game=other / "Stock Game")
            ini = _write_ini(pack, [*_under(base / "Old"), *_under(other, 1)], game=base / "Old" / "Stock Game")
            report = _run(ini, dry_run=True, auto_add_missing=False)
            self.assertTrue(report.changed)
            verdict = describe(report)
            self.assertIn("Other", str((verdict.tasks, verdict.kept)))


class TestUndoKeepsDeletions(unittest.TestCase):
    def test_deleted_file_stays_deleted_when_undo_fails(self) -> None:
        with TemporaryDirectory() as td:
            files = [fileio.WrittenFile(Path(td) / name, b"old", b"new") for name in ("a", "b")]
            files[1].path.write_bytes(b"new")
            real = fileio.write_file

            def write(path: Path, data: bytes) -> None:
                if path.name == "b":
                    raise PermissionError(13, "in use", str(path))
                real(path, data)

            with mock.patch.object(fileio, "write_file", write), self.assertRaises(OSError):
                fileio.undo(files)
            self.assertFalse(files[0].path.exists())


class TestScreenKeepsItsWord(ScreenCase):
    def test_new_ini_does_not_use_answers_about_the_previous_pack(self) -> None:
        original, one, two = _make_pack(self.base / "a" / "Pack"), self._correct_pack("b/Pack"), self._correct_pack("c/Pack")
        for pack in (one, two):
            _add_synthesis(pack, original)
        self._open(one)
        self._press("여기서 옮겼습니다")
        self.app._set_path("ini", two / "ModOrganizer.ini")
        self._wait()
        self.assertIsNone(self.app.target.original_root)
        self.assertEqual(str(two), self.app.outcome.target.pack)
        self.assertNotIn("툴 설정 파일", self._text())

    def test_ini_chosen_during_a_check_drops_that_check(self) -> None:
        one, two = self._moved_pack("One"), self._moved_pack("Two")
        self.app.open_pack(one)
        self.app._set_path("ini", two / "ModOrganizer.ini")
        self._wait()
        self.app.after(300, self.app.quit)
        self.app.mainloop()
        target = self.app.outcome.target
        self.assertEqual((str(two), two), (target.pack, target.instance_root))

    def test_only_what_was_shown_is_written(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        self._open(pack)
        before = ini.read_bytes()
        _, config = _add_synthesis(pack, self.base / "Old")
        config_before = config.read_bytes()
        self._press("곳 고치기")
        self.assertEqual((before, config_before), (ini.read_bytes(), config.read_bytes()))
        self.assertIn("Synthesis", self._text())  # 새 내용을 보여 주고 다시 누르게 한다
        self._press("곳 고치기")
        self.assertNotEqual(config_before, config.read_bytes())

    def test_other_ini_files_are_refused(self) -> None:
        pack = self._correct_pack()
        game_ini = pack / "profiles" / "Default" / "Skyrim.ini"
        game_ini.write_text("[General]\nsLanguage=KOREAN\n", encoding="utf-8")
        self.app._set_path("ini", game_ini)
        self._wait()
        self.assertEqual("검사하지 못했습니다", self._headline())
        self.assertIn("ModOrganizer.ini를 골라 주세요", self._text())
        self.assertIsNone(self._button("고치기"))

    def test_error_after_writing_does_not_lose_the_undo(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        before = ini.read_bytes()
        self.app.options = repair.Options(backup=False)
        self._open(pack)
        real = repair.inspect_custom_executables

        def inspect(path: Path):
            if path.read_bytes() != before:
                raise OSError("read error")
            return real(path)

        with mock.patch.object(repair, "inspect_custom_executables", inspect):
            self._press("곳 고치기")
        self.assertNotEqual(before, ini.read_bytes())
        self._press("되돌리기")
        self.assertEqual(before, ini.read_bytes())

    def test_undo_survives_choosing_folders_and_applying_again(self) -> None:
        one, two = self._moved_pack("One"), self._moved_pack("Two")
        inis = [pack / "ModOrganizer.ini" for pack in (one, two)]
        before = [ini.read_bytes() for ini in inis]
        self.app.options = repair.Options(backup=False)
        self._open(one)
        self._press("곳 고치기")
        self._open(one)
        self.assertTrue(self._enabled("되돌리기"))
        self._open(two)
        self.assertTrue(self._enabled("One 되돌리기"))  # 다른 모드팩이면 이름을 밝힌다
        self._press("곳 고치기")
        for ini, old in reversed(list(zip(inis, before))):  # 마지막에 고친 것부터
            self._press("되돌리기")
            self.assertEqual(ini, self.app.outcome.target.ini)
            self.assertEqual(old, ini.read_bytes())
        self.assertIsNone(self._button("되돌리기"))



class TestWritingRaces(ScreenCase):
    """검사하고 쓰는 사이에 다른 프로그램이 끼어드는 경우."""

    def _during_apply(self, action):
        """고치기를 눌러 쓰기 직전까지 갔을 때 action을 한 번 한다."""
        real = patcher._plan_external
        waiting = [action]

        def plan(*args):
            changes = real(*args)
            if self.app.busy == "writing" and waiting:
                waiting.pop()()
            return changes

        return mock.patch.object(patcher, "_plan_external", plan)

    def test_line_added_to_the_ini_while_applying_is_not_lost(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        later = ini.read_bytes() + b"[Extra]\r\nadded=1\r\n"
        self._open(pack)
        with self._during_apply(lambda: ini.write_bytes(later)):
            self._press("곳 고치기")
        self.assertEqual(later, ini.read_bytes())
        self.assertIn("다시 검사했습니다", self._text())
        self._press("곳 고치기")
        self.assertIn(b"added=1", ini.read_bytes())

    def test_tool_config_changed_while_applying_is_not_lost(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        _, config = _add_synthesis(pack, self.base / "Old")
        before, later = ini.read_bytes(), config.read_bytes() + b"\n"
        self._open(pack)
        with self._during_apply(lambda: config.write_bytes(later)):
            self._press("곳 고치기")
        self.assertEqual("고치지 못했습니다", self._headline())
        self.assertEqual((before, later), (ini.read_bytes(), config.read_bytes()))

    def test_ini_changed_after_the_tool_configs_were_written_undoes_them(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        _, config = _add_synthesis(pack, self.base / "Old")
        before, later, real = config.read_bytes(), ini.read_bytes() + b"[Extra]\r\n", patcher.write_change

        def write(change, **options):
            backup = real(change, **options)
            ini.write_bytes(later)
            return backup

        self._open(pack)
        with mock.patch.object(patcher, "write_change", write):
            self._press("곳 고치기")
        self.assertEqual("고치지 못했습니다", self._headline())
        self.assertEqual((later, before), (ini.read_bytes(), config.read_bytes()))

    def test_mo2_started_while_applying_stops_the_write(self) -> None:
        pack = self._moved_pack()
        before = (pack / "ModOrganizer.ini").read_bytes()
        self._open(pack)
        running = []

        def status(_ini):
            return Mo2Status(supported=True, running=tuple(running), same_instance=bool(running))

        with mock.patch.object(repair, "check_mo2_status", status), self._during_apply(lambda: running.append(pack / "ModOrganizer.exe")):
            self._press("곳 고치기")
            self.assertEqual(before, (pack / "ModOrganizer.ini").read_bytes())
            self.assertIn("MO2가 켜져 있습니다", self._text())

    def test_mo2_started_after_the_undo_question_is_asked_about(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        before = ini.read_bytes()
        self._open(pack)
        self._press("곳 고치기")
        later = ini.read_bytes() + b"[Extra]\r\n"
        ini.write_bytes(later)
        self._press("되돌리기")
        self.assertNotIn("MO2가 켜져 있어", self._text())
        running = Mo2Status(supported=True, running=(pack / "ModOrganizer.exe",), same_instance=True)
        with mock.patch.object(repair, "check_mo2_status", return_value=running):
            self._press("그래도 되돌리기")
            self.assertIn("MO2가 켜져 있어", self._text())
            self.assertEqual(later, ini.read_bytes())
            self._press("그래도 되돌리기")
            self.assertEqual(before, ini.read_bytes())


class TestScreenMatchesThePack(ScreenCase):
    """화면의 내용이 지금 보는 모드팩의 것이고, 쓰는 내용을 모두 볼 수 있다."""

    def test_checking_again_does_not_move_to_another_pack(self) -> None:
        one, two = self._moved_pack("Holder/One"), self._moved_pack("Outside/Two")
        game = self.base / "Elsewhere"
        game.mkdir()
        (game / "SkyrimSE.exe").write_bytes(b"")
        self._open(one.parent)
        self.app._set_path("game_path", game)
        self._wait()
        one.rename(self.base / "One")
        two.rename(self.base / "Holder" / "Two")
        self.app._check_again()
        self._wait()
        self.assertEqual("검사하지 못했습니다", self._headline())
        self.assertNotIn("Holder/Two", self._text())

    def test_argument_file_is_used_only_for_the_pack_it_was_chosen_for(self) -> None:
        one, two = self._moved_pack("One"), self._moved_pack("Two")
        args = self.base / "args.json"
        args.write_text('{"Tool 4": "-only-for-one"}', encoding="utf-8")
        for pack in (one, two):
            ini = pack / "ModOrganizer.ini"
            ini.write_bytes(ini.read_bytes().replace(b"4\\title", b"4\\arguments=-mine\r\n4\\title"))
        self._open(one)
        self.app._set_path("args_json", args)
        self._wait()
        self.app.check()
        self._wait()
        self.assertIn("-only-for-one", self.app.outcome.log)
        self._open(two)
        self.assertNotIn("-only-for-one", self.app.outcome.log)

    def test_log_does_not_promise_a_backup_that_is_turned_off(self) -> None:
        pack = self._moved_pack()
        _add_synthesis(pack, self.base / "Old")
        for backup in (True, False):
            self.app.options = repair.Options(backup=backup)
            self._open(pack)
            self.assertEqual(backup, ".bak" in self.app.outcome.log)

    def test_every_written_value_can_be_seen(self) -> None:
        pack = self._moved_pack()
        ini, old = pack / "ModOrganizer.ini", (self.base / "Old").as_posix()
        ini.write_bytes(ini.read_bytes().replace(b"4\\title", f'4\\arguments="-o:\\"{old}/mods/Output\\""\r\n4\\title'.encode()))
        _, config = _add_synthesis(pack, self.base / "Old")
        config.write_text("\n".join(f'{{"{i}": "{old}/tools/LOOT/LOOT.exe"}}' for i in range(5)), encoding="utf-8")
        self._open(pack)
        self._row("실행 항목").command()
        text = self._text()
        self.assertIn(f"{old}/tools/LOOT\n", text)  # 작업 폴더
        self.assertIn(f'-o:"{old}/mods/Output"', text)
        for number in range(5):
            self.assertIn(f'"{number}": "{pack.as_posix()}/tools/LOOT/LOOT.exe"', self.app.outcome.log)

    def test_failed_check_does_not_show_the_previous_pack(self) -> None:
        pack = self._moved_pack()
        self._open(pack)
        self._press("곳 고치기")
        self._open(self.base / "Gone")
        self.assertIsNotNone(self._button("Pack 되돌리기"))  # 다른 모드팩을 되돌리는 것임을 밝힌다
        self.app._set_path("ini", self.base / "Skyrim.ini")
        self._wait()
        self._press("설정")
        self.assertNotIn(pack.as_posix(), self._text())

    def test_settings_stay_open_when_the_search_finishes(self) -> None:
        pack = self._correct_pack()
        with mock.patch.object(shell, "places_to_search", return_value=[self.base]):
            self.app.search_this_pc()
            self.app.show_settings()
            self._wait(lambda: not self.app.searching and all(k.tone != "plain" for k in self.app.known.values()))
        self.assertIn("툴 설정 파일도 고치기", self._text())
        self._press("완료")
        self.assertIn(pack.as_posix(), self._text())
        self.assertIn("정상", self._text())

    def test_slow_list_check_does_not_replace_a_newer_result(self) -> None:
        pack = self._moved_pack()
        started, release, real = threading.Event(), threading.Event(), gui.inspect
        self.addCleanup(release.set)

        def inspect(target, options):
            result = real(target, options)
            if not started.is_set():
                started.set()
                release.wait(10)  # 목록의 검사가 고치기보다 늦게 끝난다
            return result

        with mock.patch.object(gui, "inspect", inspect), mock.patch.object(shell, "places_to_search", return_value=[self.base]):
            self.app.search_this_pc()
            self._wait(started.is_set)
            self._open(pack)
            self._press("곳 고치기")
            release.set()
            self.app.after(300, self.app.quit)
            self.app.mainloop()
        self.assertEqual("good", self.app.known[pack].tone)

    def test_folder_chosen_for_a_pack_is_kept_when_it_is_opened_again(self) -> None:
        pack = self._moved_pack()
        game = self.base / "Elsewhere"
        game.mkdir()
        (game / "SkyrimSE.exe").write_bytes(b"")
        self._open(pack)
        self.app._set_path("game_path", game)
        self._wait()
        self.app.show_home()
        for again in (lambda: self._row("Pack").command(), self.app._check_again):
            again()
            self._wait()
            self.assertEqual(game, self.app.outcome.target.game_path)
            self.assertIn(game.as_posix(), self._text())
        self._press("곳 고치기")
        self.app.show_home()
        self._row("Pack").command()
        self._wait()
        self.assertEqual(game, self.app.outcome.asked.game_path)

    def test_broken_ini_does_not_stop_the_search(self) -> None:
        bad, good = self._correct_pack("A Bad"), self._correct_pack("Good")
        (bad / "ModOrganizer.ini").write_bytes(b"[Settings]\r\nbase_directory=D:\\xabcdef\\mods\r\n")
        with mock.patch.object(shell, "places_to_search", return_value=[self.base]):
            self.app.search_this_pc()
            self._wait(lambda: not self.app.searching and all(k.tone != "plain" for k in self.app.known.values()))
        self.assertEqual({bad, good}, set(self.app.known))
        self.assertEqual("good", self.app.known[good].tone)

    def test_engine_choice_does_not_rewrite_pandora_arguments(self) -> None:
        pack = self._correct_pack()
        ini = pack / "ModOrganizer.ini"
        ini.write_bytes(ini.read_bytes().replace(b"title=Tool 2", b"title=Pandora Behaviour Engine+\r\n2\\arguments=-mine"))
        for engine in ("auto", "pandora", "both"):
            self.app.options = repair.Options(add_tools=False, arguments="replace", engine=engine)
            self._open(pack)
            self.assertNotIn("-2\\arguments", self.app.outcome.report.diff, engine)

    def test_missing_game_message_fits_every_edition(self) -> None:
        pack = self._correct_pack()
        ini = pack / "ModOrganizer.ini"
        (pack / "Stock Game" / "SkyrimSE.exe").unlink()
        ini.write_bytes(ini.read_bytes().replace(b"[General]", b"[General]\r\ngameName=Skyrim VR"))
        self._open(pack)
        self.assertIn("게임 폴더를 찾지 못했습니다", self._text())
        self.assertNotIn("SkyrimSE.exe가 있는", self._text())


if __name__ == "__main__":
    unittest.main()
