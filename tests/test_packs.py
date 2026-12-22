import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from mo2_path_wizard import packs
from mo2_path_wizard.packs import find_pack, packs_in, pack_above

from test_other_packs import _base, _make_pack


def _pack(folder: Path) -> Path:
    _make_pack(folder)
    (folder / "ModOrganizer.exe").write_bytes(b"")
    (folder / "ModOrganizer.ini").write_text("[General]\n", encoding="utf-8")
    return folder


class TestFindPack(unittest.TestCase):
    def test_any_reasonable_choice_finds_the_pack(self) -> None:
        with TemporaryDirectory() as td:
            pack = _pack(_base(td) / "Games" / "Pack")
            for chosen in (
                pack,
                pack / "mods",
                pack / "mods" / "SKSE",
                pack / "Stock Game",
                pack / "ModOrganizer.exe",
                pack / "ModOrganizer.ini",
                pack.parent,
                pack.parent.parent,
                f'"{pack}"',
                f" {pack} ",
            ):
                with self.subTest(chosen=str(chosen)):
                    self.assertEqual(pack, find_pack(chosen).root)

    def test_separate_mo2_folder_belongs_to_the_pack_above_it(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(_base(td) / "Games" / "Pack")
            mo2 = pack / "My MO2"
            mo2.mkdir()
            (pack / "ModOrganizer.exe").rename(mo2 / "ModOrganizer.exe")
            ini = mo2 / "ModOrganizer.ini"
            ini.write_text("[General]\n", encoding="utf-8")
            for chosen in (pack, pack / "mods", mo2, ini, pack.parent):
                with self.subTest(chosen=str(chosen)):
                    search = find_pack(chosen)
                    self.assertEqual((pack, ini), (search.root, search.ini))

    def test_mods_folder_with_its_own_name_beside_mo2(self) -> None:
        with TemporaryDirectory() as td:
            pack = _base(td) / "Pack"
            _pack(pack / "MO2")
            (pack / "MO2" / "mods").rename(pack / "moved")
            for part in ("profiles", "Stock Game", "tools"):
                (pack / "MO2" / part).rename(pack / f"unused {part}")
            (pack / "My Mods").mkdir()
            (pack / "moved").rename(pack / "My Mods" / "mods")
            ini = pack / "MO2" / "ModOrganizer.ini"
            ini.write_text("[Settings]\nbase_directory=D:/Old/My Mods\n", encoding="utf-8")
            self.assertEqual((pack, ini), (find_pack(pack).root, find_pack(pack).ini))
            self.assertEqual(pack, find_pack(pack / "MO2").root)

    def test_several_packs_are_offered_and_none_is_picked(self) -> None:
        with TemporaryDirectory() as td:
            games = _base(td) / "Games"
            one, two = _pack(games / "One"), _pack(games / "Two")
            # 모드를 다른 폴더에 둔 인스턴스는 INI만 있다. 빼면 사용자가 고를 수 없다.
            linked = games / "Linked"
            linked.mkdir()
            (linked / "ModOrganizer.ini").write_text("[General]\n", encoding="utf-8")

            search = find_pack(games)

            self.assertIsNone(search.root)
            self.assertEqual((one, two, linked), search.choices)
            for choice in search.choices:  # 고르면 바로 그 모드팩이다. 다시 고르라고 하지 않는다.
                self.assertEqual(choice, find_pack(choice).root)

    def test_backups_inside_a_pack_are_not_other_packs(self) -> None:
        with TemporaryDirectory() as td:
            pack = _pack(_base(td) / "Games" / "Pack")
            backup = pack / "_backups" / "old"
            backup.mkdir(parents=True)
            (backup / "ModOrganizer.ini").write_text("[General]\n", encoding="utf-8")
            self.assertEqual(pack, find_pack(pack.parent).root)

    def test_leftover_ini_does_not_claim_the_folders_below_it(self) -> None:
        with TemporaryDirectory() as td:
            drive = _base(td)
            (drive / "ModOrganizer.ini").write_text("[General]\n", encoding="utf-8")
            pack = _pack(drive / "Pack")
            (drive / "Downloads").mkdir()

            self.assertEqual(pack, find_pack(pack).root)
            self.assertIsNone(find_pack(drive / "Downloads").root)
            self.assertIsNone(pack_above(drive / "Downloads"))
            self.assertEqual(pack, find_pack(drive).root)

    def test_folder_with_only_an_ini_can_still_be_chosen(self) -> None:
        with TemporaryDirectory() as td:
            linked = _base(td) / "Linked"
            for folder in (linked, linked / "backup"):
                folder.mkdir()
                (folder / "ModOrganizer.ini").write_text("[General]\n", encoding="utf-8")
            self.assertEqual(linked, find_pack(linked).root)

    def test_each_mistake_gets_its_own_explanation(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            (base / "Empty").mkdir()
            fresh = base / "Fresh"
            fresh.mkdir()
            (fresh / "ModOrganizer.exe").write_bytes(b"")

            searches = [find_pack(chosen) for chosen in ("", base / "missing", base / "Empty", fresh)]

            for search in searches:
                self.assertIsNone(search.root)
                self.assertEqual((), search.choices)
                self.assertTrue(search.advice)
            self.assertEqual(4, len({search.problem for search in searches}))

    def test_folder_outside_any_pack_has_no_pack_above(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            pack = _pack(base / "Pack")
            self.assertEqual((pack, pack / "ModOrganizer.ini"), pack_above(pack / "tools"))
            self.assertIsNone(pack_above(base))


class TestPacksIn(unittest.TestCase):
    def test_finds_every_pack_once_and_skips_what_is_not_one(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            one, two = _make_pack(base / "One"), _make_pack(base / "Games" / "Two")
            split = base / "Split"  # MO2만 따로 둔 구성
            for folder in ("MO2", "mods", "profiles"):
                (split / folder).mkdir(parents=True)
            (split / "MO2" / "ModOrganizer.exe").write_bytes(b"")
            mods = _make_pack(base / "Elsewhere" / "Mods")
            linked = base / "AppData" / "Instance"  # 모드를 다른 곳에 둔 인스턴스
            for home in (one, two, split / "MO2", one / "backup", base / "Leftover"):
                home.mkdir(exist_ok=True)
                (home / "ModOrganizer.ini").write_text("[General]\n", encoding="utf-8")
            linked.mkdir(parents=True)
            (linked / "ModOrganizer.ini").write_text(f"[Settings]\nbase_directory={mods.as_posix()}\n", encoding="utf-8")
            _make_pack(base / "Windows" / "Hidden")
            (base / "Windows" / "Hidden" / "ModOrganizer.ini").write_text("[General]\n", encoding="utf-8")

            found = list(packs_in([base / "Games", base, base / "missing"]))
            self.assertEqual({one, two, split}, {root for root, _ in found})
            self.assertEqual(split / "MO2" / "ModOrganizer.ini", dict(found)[split])
            self.assertEqual(3, len(found))
            self.assertEqual([linked], [root for root, _ in packs_in([base / "AppData"])])

    def test_backup_ini_is_not_taken_for_the_real_one(self) -> None:
        with TemporaryDirectory() as td:
            pack = _base(td) / "Pack"
            for folder in ("0backup", "MO2", "mods"):
                (pack / folder).mkdir(parents=True)
            (pack / "MO2" / "ModOrganizer.exe").write_bytes(b"")
            for home in ("0backup", "MO2"):
                (pack / home / "ModOrganizer.ini").write_text(f"[Settings]\nbase_directory={pack.as_posix()}\n", encoding="utf-8")
            with mock.patch.object(packs, "_child_dirs", lambda folder: sorted(d for d in folder.iterdir() if d.is_dir())):
                self.assertEqual([(pack, pack / "MO2" / "ModOrganizer.ini")], list(packs_in([pack.parent])))

    def test_near_packs_come_first(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            for name in ("A/B/Deep", "Z"):
                (_make_pack(base / name) / "ModOrganizer.ini").write_text("[General]\n", encoding="utf-8")
            self.assertEqual(["Z", "Deep"], [root.name for root, _ in packs_in([base])])


if __name__ == "__main__":
    unittest.main()
