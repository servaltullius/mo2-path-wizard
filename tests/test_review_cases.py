"""독립 검수에서 찾은 문제가 다시 생기지 않는지 확인한다."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from mo2_path_wizard import fileio, gui
from mo2_path_wizard.advice import describe_check
from mo2_path_wizard.discovery import discover_from_root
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
                advice = describe_check(_run(ini, dry_run=True, auto_add_missing=False))
                self.assertEqual("attention", advice.tone)
                self.assertNotIn("모두 찾았습니다", "\n".join(advice.lines))
                self.assertIn("Tool 5", "\n".join(advice.notes))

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
            self.assertIn("Bethini.ini", "\n".join(describe_check(report).notes))

    def test_paths_left_for_another_pack_are_mentioned(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            pack, other = _make_pack(base / "New"), _make_pack(base / "Other")
            _write_ini(other, _under(other), game=other / "Stock Game")
            ini = _write_ini(pack, [*_under(base / "Old"), *_under(other, 1)], game=base / "Old" / "Stock Game")
            report = _run(ini, dry_run=True, auto_add_missing=False)
            self.assertTrue(report.changed)
            advice = describe_check(report)
            self.assertIn("Other", "\n".join((*advice.lines, *advice.notes)))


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
    def test_typed_ini_does_not_use_answers_about_the_previous_pack(self) -> None:
        original, one, two = _make_pack(self.base / "a" / "Pack"), self._correct_pack("b/Pack"), self._correct_pack("c/Pack")
        for pack in (one, two):
            _add_synthesis(pack, original)
        self._open(one)
        self.app.original_root.set(original.as_posix())
        self.app.original_choice.event_generate("<<ComboboxSelected>>")
        self._wait()
        self.app.ini_path.set(str(two / "ModOrganizer.ini"))
        self.assertIsNone(self.app._snapshot_inputs(dry_run=True)["original_root"])
        self.assertFalse(self._enabled(self.app.btn_apply))
        self._press(self.app.btn_check)
        self.assertEqual(str(two), self.app.pack_root.get())
        self.assertNotIn("툴 설정 파일", self.app.advice_lines.cget("text"))

    def test_ini_typed_during_a_check_drops_that_check(self) -> None:
        one, two = self._moved_pack("One"), self._moved_pack("Two")
        self.app.open_pack(one)
        self.app.ini_path.set(str(two / "ModOrganizer.ini"))
        self.app.after(500, self.app.quit)
        self.app.mainloop()
        self.assertEqual("", self.app.instance_root.get())
        self._press(self.app.btn_check)
        self.assertEqual((str(two), str(two)), (self.app.pack_root.get(), self.app.instance_root.get()))

    def test_only_what_was_confirmed_is_written(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        self._open(pack)
        before = ini.read_bytes()
        added = []

        def confirm(*_args, **_kwargs) -> bool:
            if not added:
                added.append(_add_synthesis(pack, self.base / "Old")[1])
                return True
            return False

        self.confirm.side_effect = confirm
        config_before = f'{{"a": "{(self.base / "Old").as_posix()}/tools/LOOT/LOOT.exe"}}'.encode()
        self._press(self.app.btn_apply)
        self.assertEqual(before, ini.read_bytes())
        self.assertEqual(config_before, added[0].read_bytes())
        self.assertEqual(2, self.confirm.call_count)  # 새 내용을 보여 주고 다시 묻는다
        self.assertIn("Synthesis", self.confirm.call_args.args[1])

    def test_other_ini_files_are_refused(self) -> None:
        pack = self._correct_pack()
        game_ini = pack / "profiles" / "Default" / "Skyrim.ini"
        game_ini.write_text("[General]\nsLanguage=KOREAN\n", encoding="utf-8")
        self.app.ini_path.set(str(game_ini))
        self._press(self.app.btn_check)
        self.assertEqual("bad", self.app.advice.tone)
        self.assertIn("ModOrganizer.ini", self.app.advice_lines.cget("text"))
        self.assertFalse(self._enabled(self.app.btn_apply))

    def test_confirmation_shows_the_file(self) -> None:
        pack = self._moved_pack()
        self._open(pack)
        self._press(self.app.btn_apply)
        self.assertIn(str(pack / "ModOrganizer.ini"), self.confirm.call_args.args[1])

    def test_error_after_writing_does_not_lose_the_undo(self) -> None:
        pack = self._moved_pack()
        ini = pack / "ModOrganizer.ini"
        before = ini.read_bytes()
        self.app.no_backup.set(True)
        self._open(pack)
        real = gui.inspect_custom_executables

        def inspect(path: Path):
            if path.read_bytes() != before:
                raise OSError("read error")
            return real(path)

        with mock.patch.object(gui, "inspect_custom_executables", inspect):
            self._press(self.app.btn_apply)
        self.assertNotEqual(before, ini.read_bytes())
        self._press(self.app.btn_undo)
        self.assertEqual(before, ini.read_bytes())

    def test_undo_survives_choosing_folders_and_applying_again(self) -> None:
        one, two = self._moved_pack("One"), self._moved_pack("Two")
        inis = [pack / "ModOrganizer.ini" for pack in (one, two)]
        before = [ini.read_bytes() for ini in inis]
        self.app.no_backup.set(True)
        self._open(one)
        self._press(self.app.btn_apply)
        self._open(one)
        self.assertTrue(self._shown(self.app.btn_undo))
        self._open(two)
        self._press(self.app.btn_apply)
        for ini, old in reversed(list(zip(inis, before))):  # 마지막에 적용한 것부터
            self._press(self.app.btn_undo)
            self.assertIn(str(ini), self.confirm.call_args.args[1])
            self.assertEqual(old, ini.read_bytes())
        self.assertFalse(self._shown(self.app.btn_undo))


if __name__ == "__main__":
    unittest.main()
