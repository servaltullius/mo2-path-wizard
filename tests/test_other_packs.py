"""따로 쓰는 다른 모드팩의 경로는 그대로 두고, 이 모드팩의 옛 위치만 새 위치로 바꿔야 한다."""

import itertools
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mo2_path_wizard import qtini
from mo2_path_wizard.patcher import PatchOptions, patch_modorganizer_ini

EXES = ("mods/SKSE/Root/skse64_loader.exe", "mods/Pandora/Pandora.exe", "tools/SSEEdit/SSEEdit.exe", "tools/LOOT/LOOT.exe")


def _base(td: str) -> Path:
    # 옛 경로 추론은 `D:/...`나 `//...` 꼴만 절대 경로로 본다. POSIX에서는 `//tmp/...`로 같은 조건을 만든다.
    return Path(td if os.name == "nt" else "/" + td)


def _make_pack(path: Path) -> Path:
    for rel in (*EXES, "Stock Game/SkyrimSE.exe", "profiles/Default/modlist.txt", "ModOrganizer.exe"):
        file = path / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"")
    return path


def _write_ini(pack: Path, binaries: list[str], *, game: Path, base_directory: Path | None = None) -> Path:
    lines = ["[General]", "gameName=Skyrim Special Edition", f"gamePath={qtini.encode_path_bytearray(str(game))}", ""]
    if base_directory is not None:
        lines += ["[Settings]", f"base_directory={base_directory.as_posix()}", ""]
    lines += ["[customExecutables]", f"size={len(binaries)}"]
    for i, binary in enumerate(binaries, 1):
        lines += [f"{i}\\binary={binary}", f"{i}\\title=Tool {i}", f"{i}\\workingDirectory={binary.rpartition('/')[0]}"]
    ini = pack / "ModOrganizer.ini"
    ini.write_bytes("\r\n".join(lines + [""]).encode("utf-8"))
    return ini


def _binaries(ini: Path) -> list[str]:
    return [line.partition("=")[2] for line in ini.read_bytes().decode("utf-8").split("\r\n") if "\\binary=" in line]


def _under(root: Path, count: int = len(EXES)) -> list[str]:
    return [f"{root.as_posix()}/{rel}" for rel in EXES[:count]]


def _steam(base: Path, *packs: Path) -> Path:
    """모드팩 밖의 게임 폴더. gamePath로는 옛 위치를 알 수 없게 된다."""
    game = base / "Steam" / "Skyrim Special Edition"
    game.mkdir(parents=True)
    (game / "SkyrimSE.exe").write_bytes(b"")
    for pack in packs:
        (pack / "Stock Game" / "SkyrimSE.exe").unlink()
    return game


def _add_synthesis(pack: Path, refers_to: Path) -> tuple[Path, Path]:
    """pack에 Synthesis를 넣고, 그 설정 파일에는 refers_to의 경로를 적는다."""
    exe = pack / "tools" / "Synthesis" / "Synthesis.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    config = exe.with_name("PipelineSettings.json")
    config.write_text(f'{{"a": "{refers_to.as_posix()}/tools/LOOT/LOOT.exe"}}', encoding="utf-8")
    return exe, config


def _run(ini: Path):
    return patch_modorganizer_ini(
        ini_path=ini, instance_root=None, game_path=None, tool_root=None, options=PatchOptions(backup=False)
    )


def _patch(ini: Path):
    report = _run(ini)
    assert report.ok, report.summary
    return report


class TestOtherPacks(unittest.TestCase):
    def test_only_this_packs_old_location_is_replaced(self) -> None:
        for copied, has_base, renamed, other_same_name, others_first in itertools.product((False, True), repeat=5):
            with self.subTest(
                copied=copied, has_base=has_base, renamed=renamed, other_same_name=other_same_name, others_first=others_first
            ), TemporaryDirectory() as td:
                base = _base(td)
                old = base / "old" / ("Before" if renamed else "Pack")
                new = _make_pack(base / "new" / "Pack")
                other = _make_pack(base / "other" / ("Pack" if other_same_name else "PackB"))
                if copied:
                    _make_pack(old)
                mine, theirs = _under(old), _under(other, 3)
                binaries = theirs + mine if others_first else mine + theirs
                ini = _write_ini(new, binaries, game=old / "Stock Game", base_directory=old if has_base else None)
                report = _patch(ini)
                moved = _under(new)
                self.assertEqual(theirs + moved if others_first else moved + theirs, _binaries(ini))
                self.assertTrue(any(other.as_posix() in w for w in report.warnings), report.warnings)
                self.assertFalse(_patch(ini).changed)

    def test_pack_that_has_not_moved_keeps_entries_of_another_pack(self) -> None:
        for has_base in (False, True):
            with self.subTest(has_base=has_base), TemporaryDirectory() as td:
                base = _base(td)
                pack, other = _make_pack(base / "Pack"), _make_pack(base / "PackB")
                binaries = _under(pack, 1) + _under(other)
                ini = _write_ini(pack, binaries, game=pack / "Stock Game", base_directory=pack if has_base else None)
                before = ini.read_bytes()
                self.assertFalse(_patch(ini).changed)
                self.assertEqual(before, ini.read_bytes())

    def test_copy_is_fixed_when_the_original_is_the_only_candidate(self) -> None:
        # gamePath가 Steam 폴더라 옛 위치의 근거가 없어도, 디스크에 있는 후보가 원본뿐이면 고친다.
        with TemporaryDirectory() as td:
            base = _base(td)
            old, new = _make_pack(base / "Before"), _make_pack(base / "After")
            ini = _write_ini(new, _under(old, 2), game=_steam(base, old, new))
            _patch(ini)
            self.assertEqual(_under(new, 2), _binaries(ini))

    def test_original_is_recognized_by_its_ini(self) -> None:
        # 다른 모드팩의 항목이 더 많거나, 지워진 모드팩의 항목이 남아 있어도 원본을 알아본다.
        for mine, theirs, deleted in ((1, 1, 0), (2, 4, 0), (4, 2, 2)):
            with self.subTest(mine=mine, theirs=theirs, deleted=deleted), TemporaryDirectory() as td:
                base = _base(td)
                old, new, other = (_make_pack(base / name) for name in ("Before", "After", "PackB"))
                game = _steam(base, old, new, other)
                binaries = _under(old, mine) + _under(other, theirs) + _under(base / "Deleted", deleted)
                original = _write_ini(old, binaries + [(old / "ModOrganizer.exe").as_posix()], game=game)
                _write_ini(other, _under(other), game=game)
                before = original.read_bytes()
                ini = _write_ini(new, binaries, game=game)
                _patch(ini)
                self.assertEqual(_under(new, mine) + _under(other, theirs), _binaries(ini)[: mine + theirs])
                self.assertEqual(before, original.read_bytes())
                self.assertFalse(_patch(ini).changed)

    def test_nothing_is_guessed_when_two_packs_could_be_the_original(self) -> None:
        for mine, theirs in ((2, 2), (2, 4), (4, 2)):
            with self.subTest(mine=mine, theirs=theirs), TemporaryDirectory() as td:
                base = _base(td)
                old, new, other = (_make_pack(base / name) for name in ("Before", "After", "PackB"))
                binaries = _under(old, mine) + _under(other, theirs)
                ini = _write_ini(new, binaries, game=_steam(base, old, new, other))
                report = _patch(ini)
                self.assertFalse(report.changed)
                self.assertEqual(2, sum("이름을 잠시 바꾸고" in w for w in report.warnings), report.warnings)
                # 안내대로 원본의 이름을 바꾸면 원본 경로만 고친다.
                old.rename(old.with_name("Before-backup"))
                _patch(ini)
                self.assertEqual(_under(new, mine) + _under(other, theirs), _binaries(ini))

    def test_second_run_changes_nothing_for_folder_names_with_separators(self) -> None:
        for name in ("Pack, v2", "Pack; v2", "Pack -v2"):
            with self.subTest(name=name), TemporaryDirectory() as td:
                base = _base(td)
                old, new, other = base / "Before", _make_pack(base / name), _make_pack(base / "PackB")
                ini = _write_ini(new, _under(old) + _under(other), game=_steam(base, new, other))
                _patch(ini)
                once = ini.read_bytes()
                self.assertEqual(_under(other), _binaries(ini)[len(EXES) :])
                self.assertNotIn(old.as_posix().encode(), once)
                self.assertFalse(_patch(ini).changed)
                self.assertEqual(once, ini.read_bytes())

    def test_other_pack_whose_path_starts_with_the_old_location(self) -> None:
        for name, count in itertools.product(("Before(2)", "Before/PackB"), (1, len(EXES))):
            with self.subTest(name=name, count=count), TemporaryDirectory() as td:
                base = _base(td)
                old, new, other = (_make_pack(base / n) for n in ("Before", "After", name))
                for base_directory in (old, None):
                    ini = _write_ini(
                        new, _under(old) + _under(other, count), game=old / "Stock Game", base_directory=base_directory
                    )
                    _patch(ini)
                    self.assertEqual(_under(new) + _under(other, count), _binaries(ini))
                    self.assertEqual(count, ini.read_text(encoding="utf-8").count(f"workingDirectory={other.as_posix()}/"))

    def test_other_pack_left_inside_the_emptied_old_folder(self) -> None:
        # 옮긴 뒤 옛 폴더에는 다른 모드팩만 남았다. 폴더가 있다고 해서 그 안의 모드팩을 원본으로 보면 안 된다.
        with TemporaryDirectory() as td:
            base = _base(td)
            old, new, other = base / "Before", _make_pack(base / "After"), _make_pack(base / "Before" / "PackB")
            ini = _write_ini(new, _under(old) + _under(other), game=_steam(base, new, other))
            _patch(ini)
            self.assertEqual(_under(other), _binaries(ini)[len(EXES) :])

    def test_base_directory_decides_even_when_the_game_is_in_another_pack(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            old, new, other = (_make_pack(base / name) for name in ("Before", "After", "PackB"))
            ini = _write_ini(new, _under(old) + _under(other), game=other / "Stock Game", base_directory=old)
            _patch(ini)
            self.assertEqual(_under(new) + _under(other), _binaries(ini))

    def test_tool_config_inside_another_pack_is_not_touched(self) -> None:
        for count in (0, len(EXES)):
            with self.subTest(count=count), TemporaryDirectory() as td:
                base = _base(td)
                old, new, other = (_make_pack(base / name) for name in ("Before", "After", "PackB"))
                _add_synthesis(new, old)
                exe, config = _add_synthesis(other, old)
                before = config.read_bytes()
                ini = _write_ini(new, _under(old) + _under(other, count) + [exe.as_posix()], game=old / "Stock Game")
                report = _patch(ini)
                self.assertEqual(before, config.read_bytes())
                self.assertEqual([new / "tools/Synthesis/PipelineSettings.json"], [c.path for c in report.external])

    def test_tool_config_follows_what_was_decided_for_the_ini(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            one, same_name, new = _make_pack(base / "One"), _make_pack(base / "a" / "Pack"), _make_pack(base / "b" / "Pack")
            _, config = _add_synthesis(new, same_name)
            ini = _write_ini(new, _under(one, 2) + _under(same_name, 2), game=_steam(base, one, same_name, new))
            before = config.read_bytes()
            self.assertFalse(_patch(ini).changed)
            self.assertEqual(before, config.read_bytes())

    def test_apply_again_after_one_tool_config_could_not_be_written(self) -> None:
        from unittest import mock

        from mo2_path_wizard import external

        with TemporaryDirectory() as td:
            base = _base(td)
            old, new = _make_pack(base / "a" / "Pack"), _make_pack(base / "b" / "Pack")
            _, locked = _add_synthesis(new, old)
            bethini = new / "tools" / "BethINI" / "BethINI.exe"
            bethini.parent.mkdir()
            bethini.write_bytes(b"")
            config = bethini.with_name("Bethini.ini")
            config.write_text(f"sModOrganizerPath={old.as_posix()}/\n", encoding="utf-8")
            ini = _write_ini(new, [], game=_steam(base, old, new))

            def write(path: Path, data: bytes, real=external.write_file) -> None:
                if path == locked:
                    raise PermissionError(13, "in use", str(path))
                real(path, data)

            with mock.patch.object(external, "write_file", write):
                self.assertFalse(_run(ini).ok)
            self.assertIn(old.as_posix(), config.read_text(encoding="utf-8"))
            _patch(ini)
            for path in (config, locked):
                self.assertNotIn(old.as_posix(), path.read_text(encoding="utf-8"))
                self.assertIn(new.as_posix(), path.read_text(encoding="utf-8"))

    def test_tool_config_keeps_paths_of_another_pack_with_the_same_name(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            old = base / "old" / "Pack"
            new, other = _make_pack(base / "new" / "Pack"), _make_pack(base / "other" / "Pack")
            exe = new / "tools" / "Synthesis" / "Synthesis.exe"
            exe.parent.mkdir()
            exe.write_bytes(b"")
            config = exe.parent / "PipelineSettings.json"
            config.write_text(
                f'{{"a": "{old.as_posix()}/tools/LOOT/LOOT.exe",\n "b": "{other.as_posix()}/tools/LOOT/LOOT.exe"}}', encoding="utf-8"
            )
            ini = _write_ini(new, _under(old), game=old / "Stock Game")
            _patch(ini)
            self.assertFalse(_patch(ini).changed)
            text = config.read_text(encoding="utf-8")
            self.assertIn(f'"a": "{new.as_posix()}/tools/LOOT/LOOT.exe"', text)
            self.assertIn(f'"b": "{other.as_posix()}/tools/LOOT/LOOT.exe"', text)

    def test_renaming_the_original_lets_leftover_paths_be_fixed(self) -> None:
        # INI는 이미 고쳤고 툴 설정만 원본을 가리킬 때. 원본이 남아 있으면 다른 모드팩과 구분할 수 없어 안내만 한다.
        with TemporaryDirectory() as td:
            base = _base(td)
            original, copy = _make_pack(base / "a" / "Pack"), _make_pack(base / "b" / "Pack")
            exe = copy / "tools" / "Synthesis" / "Synthesis.exe"
            exe.parent.mkdir()
            exe.write_bytes(b"")
            config = exe.parent / "PipelineSettings.json"
            config.write_text(f'{{"a": "{original.as_posix()}/tools/LOOT/LOOT.exe"}}', encoding="utf-8")
            ini = _write_ini(copy, _under(copy), game=copy / "Stock Game")
            report = _patch(ini)
            self.assertFalse(report.changed)
            self.assertTrue(any("이름을 잠시 바꾸고" in w for w in report.warnings), report.warnings)
            original.rename(original.with_name("Pack-backup"))
            self.assertTrue(_patch(ini).changed)
            self.assertIn(f"{copy.as_posix()}/tools/LOOT/LOOT.exe", config.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
