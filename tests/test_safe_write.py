"""쓰기가 도중에 실패하면 원본이 그대로 남고, 잘린 파일이나 임시 파일이 남지 않아야 한다."""

import os
import subprocess
import sys
import textwrap
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from mo2_path_wizard import fileio

_SRC = str(Path(__file__).resolve().parents[1] / "src")

# 파일 크기 제한으로 '쓰는 도중 공간 부족'을 실제로 일으킨다.
_LIMITED_PATCH = textwrap.dedent(
    """
    import resource, sys
    from pathlib import Path
    from mo2_path_wizard.patcher import PatchOptions, patch_modorganizer_ini

    limit = int(sys.argv[2])
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    report = patch_modorganizer_ini(
        ini_path=Path(sys.argv[1]), instance_root=None, game_path=None, tool_root=None, options=PatchOptions()
    )
    print(report.ok)
    print(report.summary)
    """
)


def _pack(base: Path) -> tuple[Path, Path]:
    pack = base / "a-much-longer-folder-name-than-before"
    exe = pack / "tools" / "BethINI" / "Bethini.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    (pack / "mods").mkdir()
    (pack / "ModOrganizer.exe").write_bytes(b"")  # 포터블로 알아봐야 이 PC에 켜진 다른 MO2와 섞이지 않는다
    ini = pack / "ModOrganizer.ini"
    ini.write_bytes(
        b"[customExecutables]\r\nsize=1\r\n1\\binary=D:/Old/tools/BethINI/Bethini.exe\r\n1\\title=BethINI\r\n"
        b"[Settings]\r\nbase_directory=D:/Old\r\n"
    )
    return pack, ini


@unittest.skipIf(os.name == "nt", "파일 크기 제한(RLIMIT_FSIZE)은 POSIX에만 있다")
class TestInterruptedWrite(unittest.TestCase):
    def _run_limited(self, ini: Path, limit: int) -> str:
        done = subprocess.run(
            [sys.executable, "-c", _LIMITED_PATCH, str(ini), str(limit)],
            env={**os.environ, "PYTHONPATH": _SRC, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(0, done.returncode, done.stderr)
        return done.stdout

    def test_ini_is_intact_when_the_write_fails(self) -> None:
        with TemporaryDirectory() as td:
            _, ini = _pack(Path(td))
            before = ini.read_bytes()
            out = self._run_limited(ini, len(before))  # 백업은 들어가고 더 길어진 INI는 들어가지 않는다
            self.assertTrue(out.startswith("False"), out)
            self.assertIn("파일은 그대로입니다", out)
            self.assertEqual(before, ini.read_bytes())
            self.assertEqual({"ModOrganizer.ini", "ModOrganizer.ini.bak"}, {p.name for p in ini.parent.glob("*.ini*")})

    def test_failed_backup_leaves_no_partial_backup(self) -> None:
        with TemporaryDirectory() as td:
            _, ini = _pack(Path(td))
            before = ini.read_bytes()
            out = self._run_limited(ini, len(before) - 1)
            self.assertTrue(out.startswith("False"), out)
            self.assertEqual(before, ini.read_bytes())
            self.assertEqual(["ModOrganizer.ini"], [p.name for p in ini.parent.glob("*.ini*")])

    def test_tool_config_is_intact_when_the_write_fails(self) -> None:
        with TemporaryDirectory() as td:
            pack, ini = _pack(Path(td))
            config = pack / "tools" / "BethINI" / "Bethini.ini"
            before = b"; keep\r\n" * 200 + b"sGamePath=D:\\Old\\Stock Game\\\r\n"
            config.write_bytes(before)
            out = self._run_limited(ini, len(before))
            self.assertIn("툴 설정 파일을 쓰지 못함", out)
            self.assertEqual(before, config.read_bytes())
            self.assertEqual({"Bethini.ini", "Bethini.ini.bak"}, {p.name for p in config.parent.glob("*.ini*")})


class TestRetryAfterFailure(unittest.TestCase):
    def test_failed_tool_config_can_be_fixed_by_applying_again(self) -> None:
        from mo2_path_wizard import external
        from mo2_path_wizard.cli import main
        from mo2_path_wizard.patcher import PatchOptions, patch_modorganizer_ini

        with TemporaryDirectory() as td:
            pack, ini = _pack(Path(td))
            exe = pack / "tools" / "Synthesis" / "Synthesis.exe"
            exe.parent.mkdir()
            exe.write_bytes(b"")
            locked = pack / "tools" / "BethINI" / "Bethini.ini"
            other = exe.parent / "PipelineSettings.json"
            locked.write_bytes(b"sGamePath=D:\\Old\\Stock Game\\\r\n")
            other.write_bytes(b'{"dir": "D:\\\\Old\\\\mods"}')
            before = ini.read_bytes()

            def write(path: Path, data: bytes, real=external.write_file) -> None:
                if path == locked:
                    raise PermissionError(13, "in use", str(path))
                real(path, data)

            out = StringIO()
            with mock.patch.object(external, "write_file", write), redirect_stdout(out):
                report = patch_modorganizer_ini(
                    ini_path=ini, instance_root=None, game_path=None, tool_root=None, options=PatchOptions(backup=False)
                )
                self.assertEqual(2, main(["--ini", str(ini), "--no-backup"]))
            self.assertFalse(report.ok)
            self.assertIn("다시 적용하면", report.summary)
            self.assertIn("다시 적용하면", out.getvalue())
            # 하나라도 못 쓰면 먼저 쓴 툴 설정도 되돌린다.
            self.assertEqual(((), False), (report.external, report.changed))
            self.assertEqual(b'{"dir": "D:\\\\Old\\\\mods"}', other.read_bytes())
            self.assertEqual(before, ini.read_bytes())

            report = patch_modorganizer_ini(
                ini_path=ini, instance_root=None, game_path=None, tool_root=None, options=PatchOptions(backup=False)
            )
            self.assertTrue(report.ok, report.summary)
            for path in (ini, locked, other):
                self.assertNotIn(b"D:", path.read_bytes())


    def test_tool_config_is_restored_when_the_ini_cannot_be_written(self) -> None:
        from mo2_path_wizard import patcher

        for name in ("write_file", "write_backup"):
            with self.subTest(name=name), TemporaryDirectory() as td:
                pack, ini = _pack(Path(td))
                config = pack / "tools" / "BethINI" / "Bethini.ini"
                config.write_bytes(b"sGamePath=D:\\Old\\Stock Game\\\r\n")
                before = config.read_bytes(), ini.read_bytes()

                def write(path: Path, data: bytes, real=getattr(patcher, name)) -> None:
                    if path == ini:
                        raise PermissionError(13, "in use", str(path))
                    real(path, data)

                with mock.patch.object(patcher, name, write):
                    report = patcher.patch_modorganizer_ini(
                        ini_path=ini, instance_root=None, game_path=None, tool_root=None, options=patcher.PatchOptions()
                    )
                self.assertEqual((False, False, ()), (report.ok, report.changed, report.external))
                self.assertEqual(before, (config.read_bytes(), ini.read_bytes()))


class TestBackup(unittest.TestCase):
    def test_two_programs_backing_up_at_once_keep_both_backups(self) -> None:
        import threading

        both_ready = threading.Barrier(2)

        def write(path: Path, data: bytes, real=fileio.write_file) -> None:
            both_ready.wait(5)  # 둘 다 백업 이름을 정한 뒤에 쓴다
            real(path, data)

        with TemporaryDirectory() as td, mock.patch.object(fileio, "write_file", write):
            path = Path(td) / "ModOrganizer.ini"
            backups: dict[bytes, Path] = {}
            threads = [
                threading.Thread(target=lambda data=data: backups.update({data: fileio.write_backup(path, data)}))
                for data in (b"first", b"second")
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual({b"first", b"second"}, {b.read_bytes() for b in backups.values()})
            self.assertEqual(2, len(set(backups.values())))

    def test_existing_backups_are_never_overwritten(self) -> None:
        from mo2_path_wizard.fileio import write_backup

        with TemporaryDirectory() as td:
            path = Path(td) / "ModOrganizer.ini"
            contents = [str(i).encode() for i in range(6)]  # 같은 초에 여러 번 적용
            backups = [write_backup(path, data) for data in contents]
            self.assertEqual(path.with_name("ModOrganizer.ini.bak"), backups[0])
            self.assertEqual(contents, [b.read_bytes() for b in backups])


class TestUndo(unittest.TestCase):
    def _applied(self, folder: Path, *names: str) -> list[fileio.WrittenFile]:
        files = [fileio.WrittenFile(folder / name, f"old {name}".encode(), f"new {name}".encode()) for name in names]
        for file in files:
            file.path.write_bytes(file.after)
        return files

    def test_everything_goes_back(self) -> None:
        with TemporaryDirectory() as td:
            files = self._applied(Path(td), "a", "b")
            files[1].path.unlink()  # 적용한 뒤 지워진 파일도 되살린다
            fileio.undo(files)
            self.assertEqual([f.before for f in files], [f.path.read_bytes() for f in files])
            self.assertEqual({"a", "b"}, {p.name for p in Path(td).iterdir()})

    def test_later_content_is_backed_up_first(self) -> None:
        with TemporaryDirectory() as td:
            [file] = self._applied(Path(td), "a")
            self.assertFalse(file.changed_since())
            file.path.write_bytes(b"later")
            self.assertTrue(file.changed_since())
            fileio.undo([file])
            self.assertEqual(file.before, file.path.read_bytes())
            self.assertIn(b"later", [p.read_bytes() for p in Path(td).glob("a.bak*")])

    def test_failure_leaves_every_file_as_it_was(self) -> None:
        with TemporaryDirectory() as td:
            files = self._applied(Path(td), "a", "b")
            real = fileio.write_file

            def write(path: Path, data: bytes) -> None:
                if path.name == "b":
                    raise PermissionError(13, "in use", str(path))
                real(path, data)

            with mock.patch.object(fileio, "write_file", write), self.assertRaises(OSError):
                fileio.undo(files)
            self.assertEqual([f.after for f in files], [f.path.read_bytes() for f in files])


class TestWriteFile(unittest.TestCase):
    def test_failure_at_the_last_step_keeps_the_original(self) -> None:
        with TemporaryDirectory() as td:
            path = Path(td) / "ModOrganizer.ini"
            path.write_bytes(b"old")
            with mock.patch.object(fileio.os, "replace", side_effect=PermissionError(13, "in use")):
                with self.assertRaisesRegex(PermissionError, "다른 프로그램이 열고 있는"):
                    fileio.write_file(path, b"new")
            self.assertEqual(b"old", path.read_bytes())
            self.assertEqual([path], list(Path(td).iterdir()))

    @unittest.skipUnless(os.name == "nt", "열린 파일을 바꾸지 못하는 것은 Windows의 동작이다")
    def test_file_opened_by_another_program_is_kept(self) -> None:
        from mo2_path_wizard.fileio import write_file

        with TemporaryDirectory() as td:
            path = Path(td) / "ModOrganizer.ini"
            path.write_bytes(b"old")
            with path.open("rb"):
                with self.assertRaisesRegex(PermissionError, "다른 프로그램이 열고 있는"):
                    write_file(path, b"new")
            self.assertEqual(b"old", path.read_bytes())
            self.assertEqual([path], list(Path(td).iterdir()))

    def test_replaces_content_and_creates_new_files(self) -> None:
        from mo2_path_wizard.fileio import write_file

        with TemporaryDirectory() as td:
            path = Path(td) / "ModOrganizer.ini"
            for data in (b"first", b"second, longer", b""):
                write_file(path, data)
                self.assertEqual(data, path.read_bytes())
            self.assertEqual([path], list(Path(td).iterdir()))

    def test_read_only_file_is_not_replaced(self) -> None:
        import stat

        from mo2_path_wizard.fileio import write_file

        if os.name != "nt" and os.geteuid() == 0:
            self.skipTest("root는 읽기 전용 파일도 쓸 수 있다")
        with TemporaryDirectory() as td:
            path = Path(td) / "ModOrganizer.ini"
            path.write_bytes(b"old")
            path.chmod(stat.S_IREAD)
            try:
                with self.assertRaises(PermissionError):
                    write_file(path, b"new")
                self.assertEqual(b"old", path.read_bytes())
                self.assertEqual([path], list(Path(td).iterdir()))
            finally:
                path.chmod(stat.S_IREAD | stat.S_IWRITE)

    @unittest.skipIf(os.name == "nt", "심볼릭 링크와 권한 비트는 POSIX에서 확인한다")
    def test_symlink_and_mode_are_kept(self) -> None:
        from mo2_path_wizard.fileio import write_file

        with TemporaryDirectory() as td:
            real = Path(td) / "real.ini"
            real.write_bytes(b"old")
            real.chmod(0o640)
            link = Path(td) / "ModOrganizer.ini"
            link.symlink_to(real)
            write_file(link, b"new")
            self.assertTrue(link.is_symlink())
            self.assertEqual(b"new", real.read_bytes())
            self.assertEqual(0o640, real.stat().st_mode & 0o777)


if __name__ == "__main__":
    unittest.main()
