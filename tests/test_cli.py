import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from mo2_path_wizard.cli import main


def _write_bytes(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8"))


class TestCli(unittest.TestCase):
    def test_no_behavior_engine_auto_detect_allows_nemesis_auto_add(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            instance = tmp / "Modpack"
            mods = instance / "mods"
            pandora_dir = mods / "Pandora"
            nemesis_dir = mods / "Nemesis Unlimited Behavior Engine"
            pandora_dir.mkdir(parents=True)
            nemesis_dir.mkdir(parents=True)
            (pandora_dir / "Pandora Behaviour Engine+.exe").write_bytes(b"")
            (nemesis_dir / "Nemesis Unlimited Behavior Engine.exe").write_bytes(b"")

            ini_path = instance / "ModOrganizer.ini"
            _write_bytes(
                ini_path,
                "[customExecutables]\r\n"
                "size=1\r\n"
                "1\\arguments=\r\n"
                "1\\binary=G:/Pack/mods/Pandora/Pandora Behaviour Engine+.exe\r\n"
                "1\\title=Pandora Behaviour Engine+\r\n"
                "1\\workingDirectory=G:/Pack/mods/Pandora\r\n",
            )

            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    [
                        "--ini",
                        str(ini_path),
                        "--instance-root",
                        str(instance),
                        "--auto-add-missing",
                        "--no-behavior-engine-auto-detect",
                        "--dry-run",
                    ]
                )

        self.assertEqual(code, 0)
        output = out.getvalue()
        self.assertIn("title=Nemesis", output)
        self.assertIn("auto-add: Nemesis", output)

    def test_skip_nemesis_excludes_nemesis_auto_add(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            instance = tmp / "Modpack"
            mods = instance / "mods"
            nemesis_dir = mods / "Nemesis Unlimited Behavior Engine"
            nemesis_dir.mkdir(parents=True)
            (nemesis_dir / "Nemesis Unlimited Behavior Engine.exe").write_bytes(b"")

            ini_path = instance / "ModOrganizer.ini"
            _write_bytes(
                ini_path,
                "[customExecutables]\r\n"
                "size=0\r\n",
            )

            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    [
                        "--ini",
                        str(ini_path),
                        "--instance-root",
                        str(instance),
                        "--auto-add-missing",
                        "--skip-nemesis",
                        "--dry-run",
                    ]
                )

        self.assertEqual(code, 0)
        output = out.getvalue()
        self.assertNotIn("title=Nemesis", output)
        self.assertNotIn("auto-add: Nemesis", output)


    def test_cli_entry_does_not_import_gui(self) -> None:
        # tkinter가 없는 환경에서도 `python -m mo2_path_wizard --root ...`가 동작해야 한다.
        import mo2_path_wizard

        src = str(Path(mo2_path_wizard.__file__).parent.parent)
        code = "import sys, mo2_path_wizard.__main__; print('mo2_path_wizard.gui' in sys.modules)"
        out = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, env={"PYTHONPATH": src}, check=True
        )
        self.assertEqual("False", out.stdout.strip())

    def test_korean_output_survives_a_pipe_that_cannot_encode_it(self) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
        with TemporaryDirectory() as td:
            ini = Path(td) / "ModOrganizer.ini"
            (ini.parent / "mods").mkdir()
            ini.write_text("[General]\ngameName=Skyrim Special Edition\n", encoding="utf-8")
            for args, code, text in (
                (["--help"], 0, "모드팩"),
                (["--ini", str(ini), "--dry-run"], 0, "변경 없음"),
                (["--dry-run"], 1, "필수입니다"),
            ):
                with self.subTest(args=args):
                    command = [sys.executable, "-m", "mo2_path_wizard", *args]
                    done = subprocess.run(command, env=env, capture_output=True, check=False)
                    self.assertEqual(code, done.returncode, done.stderr)
                    self.assertIn(text, (done.stdout + done.stderr).decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
