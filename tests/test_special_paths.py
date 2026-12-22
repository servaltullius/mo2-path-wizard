"""폴더 이름에 `,` `;` `=`가 있어도 Qt(MO2)가 INI에서 같은 경로를 읽어야 한다."""

import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mo2_path_wizard import qtini
from mo2_path_wizard.external import ExternalTarget, plan_change
from mo2_path_wizard.patcher import (
    PatchOptions,
    _apply_replacements,
    _build_replacements,
    inspect_custom_executables,
    patch_modorganizer_ini,
)
from mo2_path_wizard.paths import find_absolute_paths

SPECIAL_NAMES = ("Pack, v2", "Pack; v2", "Pack=v2", "Pack,v2;x=1", "팩, 새 버전", "Pack v2", "Pack - v2")


def qt_read(raw: str) -> str | list[str]:
    """QSettings(IniFormat)의 읽기 규칙. 따옴표 밖의 `;`는 줄을 끝내고, `,`는 목록을 나눈다."""
    items: list[str] = [""]
    in_quotes = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\":
            items[-1] += raw[i : i + 2]
            i += 2
            continue
        if ch == '"':
            in_quotes = not in_quotes
        elif not in_quotes and ch == ";":
            break
        elif not in_quotes and ch == ",":
            items.append("")
            i += 1
            continue
        items[-1] += ch
        i += 1
    values = [qtini.unescape_string(item.strip()) for item in items]
    return values[0] if len(values) == 1 else values


def _posix(path: Path) -> str:
    return str(path).replace("\\", "/")


def _win(path: Path) -> str:
    return str(path).replace("/", "\\")


def _make_pack(base: Path, name: str) -> Path:
    pack = base / name
    for rel in (
        "ModOrganizer.exe",
        "mods/SKSE/Root/skse64_loader.exe",
        "mods/FNIS/tools/GenerateFNIS.exe",
        "tools/SSEEdit/SSEEdit.exe",
        "tools/BethINI/Bethini.exe",
        "Stock Game/SkyrimSE.exe",
        "Stock Game/Data/Skyrim.esm",
        "downloads/a.7z",
        "profiles/Default/modlist.txt",
    ):
        path = pack / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    return pack


def _ini_values(old: str) -> dict[str, dict[str, str]]:
    """MO2가 기록하는 모양의 INI 값(실제 문자열). 쓸 때 qtini로 인코딩한다."""
    win = old.replace("/", "\\")
    return {
        "General": {"gameName": "Skyrim Special Edition"},
        "customExecutables": {
            "size": "2",
            "1\\arguments": "",
            "1\\binary": f"{old}/mods/SKSE/Root/skse64_loader.exe",
            "1\\title": "SKSE",
            "1\\workingDirectory": f"{old}/Stock Game",
            "2\\arguments": f'-D:"{win}\\Stock Game\\Data" -l:korean',
            "2\\binary": f"{old}/tools/SSEEdit/SSEEdit.exe",
            "2\\title": "Edit",
            "2\\workingDirectory": f"{old}/tools/SSEEdit",
        },
        "recentDirectories": {"size": "1", "1\\directory": f"{old}/mods/FNIS"},
        "Settings": {
            "base_directory": old,
            "download_directory": f"{old}/downloads",
            "executable_blacklist": "Chrome.exe;Firefox.exe",
        },
        "Plugins": {"FNIS\\fnis-path": f"{old}/mods/FNIS/tools/GenerateFNIS.exe"},
    }


def _write_ini(pack: Path, old: str) -> Path:
    lines: list[str] = []
    for section, values in _ini_values(old).items():
        lines.append(f"[{section}]")
        if section == "General":
            lines.append("gamePath=" + qtini.encode_path_bytearray(f"{old}/Stock Game"))
        lines.extend(f"{k}={qtini.escape_string(v)}" for k, v in values.items())
        lines.append("")
    ini = pack / "ModOrganizer.ini"
    ini.write_bytes("\r\n".join(lines).encode("utf-8"))
    return ini


def _read_ini(ini: Path) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    section = ""
    for line in ini.read_bytes().decode("utf-8").split("\r\n"):
        if line.startswith("["):
            section = line[1:-1]
            out[section] = {}
        elif "=" in line:
            key, raw = line.split("=", 1)
            out[section][key] = raw
    return out


def _patch(ini: Path, **opts):
    report = patch_modorganizer_ini(
        ini_path=ini,
        instance_root=None,
        game_path=None,
        tool_root=None,
        options=PatchOptions(backup=False, **opts),
    )
    assert report.ok, report.summary
    return report


class TestSpecialFolderNames(unittest.TestCase):
    def _assert_all_point_to(self, ini: Path, pack: Path) -> None:
        raw = _read_ini(ini)
        self.assertEqual(f"{_win(pack)}\\Stock Game", qtini.decode_path_bytearray(raw["General"]["gamePath"]))
        for section, values in _ini_values(_posix(pack)).items():
            for key, expected in values.items():
                with self.subTest(key=key):
                    self.assertEqual(expected, qt_read(raw[section][key]))

    def test_every_moved_value_reads_back_as_one_path(self) -> None:
        for name in SPECIAL_NAMES:
            with self.subTest(name=name), TemporaryDirectory() as td:
                pack = _make_pack(Path(td), name)
                ini = _write_ini(pack, "D:/Old")
                _patch(ini)
                self._assert_all_point_to(ini, pack)
                self.assertFalse(_patch(ini).changed, "두 번째 실행은 변경이 없어야 한다")

    def test_random_names(self) -> None:
        rng = random.Random(20261222)
        alphabet = "ab1,;= -()한"
        for _ in range(60):
            name = "P" + "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 8))) + "z"
            with self.subTest(name=name), TemporaryDirectory() as td:
                pack = _make_pack(Path(td), name)
                ini = _write_ini(pack, "D:/Old")
                _patch(ini)
                self._assert_all_point_to(ini, pack)

    def test_values_already_at_the_new_location_are_kept(self) -> None:
        # 폴더 이름만 'Pack' -> 'Pack, v2'로 바꾸고 일부 항목을 MO2에서 직접 고친 경우
        for new in ("D:/Pack, v2", "D:/Pack; v2", "D:/Pack,v2", "D:/Pack;", "D:/Pack,", "D:/Pack -v2"):
            rules = _build_replacements("D:/Pack", new)
            for tail in ("", "/mods/a.exe"):
                path = new + tail
                for value in (
                    path,
                    path.replace("/", "\\"),
                    path.replace("/", "\\\\"),
                    f'"{path}"',
                    f'-o:"{path}" -sse',
                ):
                    with self.subTest(value=value):
                        self.assertEqual(value, _apply_replacements(value, rules))

    def test_only_paths_change_in_what_qt_reads(self) -> None:
        # 목록, 주석, 따옴표가 섞인 값이라도 Qt가 읽는 내용은 옛 경로가 새 경로로 바뀌는 것 말고는 같아야 한다.
        rng = random.Random(20261222)
        pieces = ("D:/Old/a", '"D:/Old/b"', '"E:/x, y"', '-o:\\"D:\\\\Old\\\\c\\" -q', "--mode=fast", "E:/keep", "D:/Older/z")
        for new in ("G:/Pack, v2", "G:/Pack; v2", "G:/Pack"):
            rules = _build_replacements("D:/Old", new)
            roots = {path for _, path in rules}

            def moved(text: str, new: str = new) -> str:
                return text.replace("D:/Old/", f"{new}/").replace("D:\\Old\\", new.replace("/", "\\") + "\\")

            for _ in range(300):
                raw = ", ".join(rng.choice(pieces) for _ in range(rng.randint(1, 4))) + rng.choice(("", " ; note, D:/Old/n"))
                with self.subTest(raw=raw, new=new):
                    before = qt_read(raw)
                    want = moved(before) if isinstance(before, str) else [moved(item) for item in before]
                    self.assertEqual(want, qt_read(qtini.quote_paths(_apply_replacements(raw, rules), roots)))

    def test_lines_without_the_moved_path_are_untouched(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(Path(td), "Pack, v2")
            ini = _write_ini(pack, "D:/Old")
            kept = (
                b"3\\binary=E:/Shared/X.exe ; note\r\n3\\arguments=--mode=fast -x a,b\r\n3\\workingDirectory=E:/Shared ; dir\r\n"
                b"4\\binary=E:/Build=1/X.exe\r\n4\\workingDirectory=\r\n"
            )
            ini.write_bytes(ini.read_bytes().replace(b"[recentDirectories]", kept + b"[recentDirectories]"))
            _patch(ini)
            self.assertIn(kept, ini.read_bytes())

    def test_another_pack_with_a_similar_name_is_kept(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(Path(td), "Pack, v2")
            ini = _write_ini(pack, "D:/Pack, v2")
            other = (
                b'3\\binary="D:/Pack, v3/mods/SKSE/Root/skse64_loader.exe"\r\n'
                b'4\\binary="D:/Pack, v3/tools/SSEEdit/SSEEdit.exe"\r\n'
            )
            ini.write_bytes(ini.read_bytes().replace(b"[recentDirectories]", other + b"[recentDirectories]"))
            _patch(ini)
            self.assertIn(other, ini.read_bytes())
            self._assert_all_point_to(ini, pack)

    def test_names_with_separators_are_found_in_every_notation(self) -> None:
        for name in ("Pack, v2", "Pack, 모드", "Pack;", "모드; 팩"):
            path = f"D:/{name}/mods/a/b.exe"
            for separator in ("/", "\\", "\\\\"):
                with self.subTest(name=name, separator=separator):
                    self.assertIn(path, find_absolute_paths(path.replace("/", separator)))

    def test_web_addresses_and_comments_are_not_network_paths(self) -> None:
        # `//github.com/...`를 폴더로 보고 있는지 확인하면 Windows가 그 서버에 접속하느라 수십 초를 기다린다.
        for text in ('"https://github.com/a/b"', "url=http://example.com/a/b.json", "// see tools/readme"):
            with self.subTest(text=text):
                self.assertEqual([], find_absolute_paths(text))
        self.assertEqual(["D:/a/b.exe"], find_absolute_paths('"file:///D:/a/b.exe"'))
        self.assertEqual(["//nas/share/a.exe"], find_absolute_paths('"\\\\\\\\nas\\\\share\\\\a.exe"'))

    def test_plugin_path_broken_by_v1_1_1_can_move_again(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(Path(td), "New")
            ini = _write_ini(pack, "D:/Pack, v2")
            text = ini.read_bytes().decode("utf-8")
            good = '"D:/Pack, v2/mods/FNIS/tools/GenerateFNIS.exe"'
            self.assertIn(good, text)
            ini.write_bytes(text.replace(good, good.strip('"')).encode("utf-8"))
            _patch(ini)
            self._assert_all_point_to(ini, pack)

    def test_qt_tool_config_is_quoted_and_others_are_not(self) -> None:
        rules = _build_replacements("D:/Old", "G:/Pack, v2")
        with TemporaryDirectory() as td:
            config = Path(td) / "settings.ini"
            config.write_bytes(b"[General]\r\nuserPath=D:/Old/mods/Ships\r\nother=a,b\r\n")
            for tool, line in (
                ("Cathedral Assets Optimizer", b'userPath="G:/Pack, v2/mods/Ships"'),
                ("DynDOLOD", b"userPath=G:/Pack, v2/mods/Ships"),
            ):
                with self.subTest(tool=tool):
                    change = plan_change(ExternalTarget(tool=tool, path=config), rules)
                    self.assertEqual(b"[General]\r\n" + line + b"\r\nother=a,b\r\n", change.new_bytes)

    def test_plugin_lists_stay_lists(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(Path(td), "Pack, v2")
            ini = _write_ini(pack, "D:/Old")
            with ini.open("ab") as f:
                f.write(b'Tool\\dirs=D:/Old/mods, "E:/a, b", D:/Old/tools\r\nTool\\ext=".txt;.hkx"\r\n')
            _patch(ini)
            plugins = _read_ini(ini)["Plugins"]
            self.assertEqual([f"{_posix(pack)}/mods", "E:/a, b", f"{_posix(pack)}/tools"], qt_read(plugins["Tool\\dirs"]))
            self.assertEqual('".txt;.hkx"', plugins["Tool\\ext"])

    def test_values_written_unquoted_by_v1_1_1_are_repaired(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(Path(td), "Pack, v2")
            ini = _write_ini(pack, _posix(pack))
            broken = f"1\\binary={_posix(pack)}/mods/SKSE/Root/skse64_loader.exe"
            good = f'1\\binary="{_posix(pack)}/mods/SKSE/Root/skse64_loader.exe"'
            text = ini.read_bytes().decode("utf-8")
            self.assertIn(good, text)
            ini.write_bytes(text.replace(good, broken).encode("utf-8"))
            _patch(ini)
            self._assert_all_point_to(ini, pack)

    def test_empty_working_directory_is_filled_with_a_readable_path(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(Path(td), "Pack, v2")
            ini = _write_ini(pack, "D:/Old")
            text = ini.read_bytes().decode("utf-8")
            ini.write_bytes(text.replace("2\\workingDirectory=D:/Old/tools/SSEEdit", "2\\workingDirectory=").encode("utf-8"))
            _patch(ini)
            self._assert_all_point_to(ini, pack)

    def test_auto_added_entries_are_readable(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(Path(td), "Pack, v2")
            ini = pack / "ModOrganizer.ini"
            ini.write_bytes(b"[General]\r\ngameName=Skyrim Special Edition\r\n")
            report = _patch(ini, auto_add_missing=True)
            self.assertIn("Edit", report.added)
            entries = _read_ini(ini)["customExecutables"]
            idx = next(k.split("\\")[0] for k, v in entries.items() if k.endswith("\\title") and v == "Edit")
            tool = f"{_posix(pack)}/tools/SSEEdit"
            self.assertEqual(f"{tool}/SSEEdit.exe", qt_read(entries[f"{idx}\\binary"]))
            self.assertEqual(tool, qt_read(entries[f"{idx}\\workingDirectory"]))
            self.assertEqual(f'-D:"{_win(pack)}\\Stock Game\\Data" -l:korean', qt_read(entries[f"{idx}\\arguments"]))

    def test_quoted_entries_are_read_back_by_the_tool(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(Path(td), "Pack, v2")
            config = pack / "tools" / "BethINI" / "Bethini.ini"
            config.write_bytes(b"sGamePath=D:\\Old\\Stock Game\\\r\n")
            ini = _write_ini(pack, "D:/Old")
            text = ini.read_bytes().decode("utf-8")
            text = text.replace("D:/Old/tools/SSEEdit/SSEEdit.exe", "D:/Old/tools/BethINI/Bethini.exe")
            text = text.replace("D:/Old/mods/SKSE/Root/skse64_loader.exe", '"E:/Else, where/gone.exe"')
            ini.write_bytes(text.encode("utf-8"))
            report = _patch(ini)
            # 툴 설정 파일을 찾고, 실행 파일이 없는 항목을 알리고, 화면에는 따옴표 없이 보여 준다.
            self.assertEqual([config], [c.path for c in report.external])
            self.assertEqual(f"sGamePath={_win(pack)}\\Stock Game\\\r\n".encode(), config.read_bytes())
            self.assertEqual(["E:/Else, where/gone.exe"], [e.binary for e in report.missing_binaries])
            self.assertEqual(f"{_posix(pack)}/Stock Game", inspect_custom_executables(ini)[0].working_directory)


if __name__ == "__main__":
    unittest.main()
