import unittest
from tempfile import TemporaryDirectory

from mo2_path_wizard.advice import describe
from mo2_path_wizard.patcher import CustomExecutableEntry, PatchReport

from test_other_packs import _add_synthesis, _base, _make_pack, _run, _under, _write_ini


def _report(**fields) -> PatchReport:
    return PatchReport(**{"ok": True, "changed": False, "summary": "", "diff": "", **fields})


def _missing(*titles: str) -> tuple[CustomExecutableEntry, ...]:
    return tuple(CustomExecutableEntry(i, title, "D:/x.exe", "", "") for i, title in enumerate(titles, 1))


class TestAdvice(unittest.TestCase):
    def test_counts_match_what_is_really_changed(self) -> None:
        with TemporaryDirectory() as td:
            base = _base(td)
            pack = _make_pack(base / "New")
            old = base / "Old"
            _add_synthesis(pack, old)
            binaries = _under(old)
            ini = _write_ini(pack, binaries, game=old / "Stock Game")

            check = _run(ini, dry_run=True, auto_add_missing=False)
            verdict = describe(check)
            titles = [change.title for change in verdict.changes]

            self.assertEqual(tuple(f"Tool {i}" for i in range(1, len(binaries) + 1)), check.fixed)
            self.assertEqual([f"실행 항목 {len(binaries)}개", "게임 폴더", "툴 설정 파일 1개"], titles)
            self.assertIn(f"{len(binaries) + 2}곳", verdict.headline)
            self.assertEqual(f"{len(binaries) + 2}곳 고치기", verdict.action)
            shown = {(item.before.replace("\\", "/"), item.after.replace("\\", "/")) for item in verdict.changes[0].items}
            moved = [*binaries, *(binary.rpartition("/")[0] for binary in binaries)]  # 실행 파일과 작업 폴더
            self.assertEqual({(b, b.replace(old.as_posix(), pack.as_posix())) for b in moved}, shown)

            applied = _run(ini, auto_add_missing=False)
            done = describe(applied, done=True)
            self.assertEqual(("good", ""), (done.tone, done.action))
            self.assertIn(f"{len(binaries) + 2}곳을 고쳤습니다", done.headline)
            self.assertEqual({ini, pack / "tools" / "Synthesis" / "PipelineSettings.json"}, {f.path for f in applied.files})
            again = describe(_run(ini, dry_run=True, auto_add_missing=False))
            self.assertEqual(("good", "고칠 것이 없습니다"), (again.tone, again.headline))

    def test_only_new_tools_is_not_called_a_broken_path(self) -> None:
        verdict = describe(_report(changed=True, added=("LOOT",)))
        self.assertEqual(("good", "툴 1개 추가하기"), (verdict.tone, verdict.action))
        self.assertIn("경로는 고칠 것이 없습니다", verdict.text)
        # 확인할 것이 남아 있으면 경로가 괜찮다고 단정하지 않는다.
        unsure = describe(_report(changed=True, added=("LOOT",), original_candidates=("D:/Old",)))
        self.assertEqual("attention", unsure.tone)
        self.assertNotIn("경로는 고칠 것이 없습니다", unsure.text)

    def test_long_lists_are_shortened_but_nothing_is_lost(self) -> None:
        values = tuple((("binary", f"D:/{n}", f"E:/{n}"),) for n in "ABCDEF")
        change = describe(_report(changed=True, fixed=tuple("ABCDEF"), fixed_values=values)).changes[0]
        self.assertEqual("A, B, C, D 외 2개", change.summary)
        self.assertEqual(list("ABCDEF"), [item.name for item in change.items])

    def test_unsolved_results_are_never_called_fine(self) -> None:
        for fields in (
            {"missing_binaries": _missing("LOOT")},
            {"game_found": False},
            {"original_candidates": ("D:/Old",)},
            {"unchecked": ("LOOT",)},
            {"unsolved": ("건너뜀",)},
        ):
            with self.subTest(fields=fields):
                verdict = describe(_report(executable_count=3, **fields))
                self.assertEqual(("attention", 1), (verdict.tone, len(verdict.tasks)))
                self.assertNotIn("정상", verdict.status)
                self.assertNotIn("정상", describe(_report(changed=True, fixed=("A",), **fields), done=True).status)

    def test_paths_are_shown_as_windows_writes_them(self) -> None:
        network = ("binary", "\\\\\\\\nas\\\\p\\\\x.exe", "E:\\\\x.exe")
        report = _report(changed=True, fixed=("A", "B"), fixed_values=((("binary", "D:/a b/x.exe", "E:/x.exe"),), (network,)))
        items = describe(report).changes[0].items
        self.assertEqual([("D:\\a b\\x.exe", "E:\\x.exe"), ("\\\\nas\\p\\x.exe", "E:\\x.exe")], [(i.before, i.after) for i in items])

    def test_missing_quotes_are_explained_instead_of_showing_the_same_path_twice(self) -> None:
        with TemporaryDirectory() as td:
            pack = _make_pack(_base(td) / "Pack, v2")
            ini = _write_ini(pack, [f"{pack.as_posix()}/tools/LOOT/LOOT.exe"], game=pack / "Stock Game")
            quoted = ini.read_bytes()
            ini.write_bytes(quoted.replace(b'"', b""))  # 예전 버전은 따옴표 없이 썼다
            self.assertNotEqual(quoted, ini.read_bytes())
            verdict = describe(_run(ini, dry_run=True, auto_add_missing=False))
        self.assertEqual("fix", verdict.tone)
        item = verdict.changes[0].items[0]
        self.assertIn("따옴표", item.name)
        self.assertEqual("", item.before)
        self.assertTrue(item.after.endswith("Pack, v2\\tools\\LOOT\\LOOT.exe"), item.after)

    def test_failure_keeps_the_reasons(self) -> None:
        verdict = describe(_report(ok=False, summary="ModOrganizer.ini를 쓰지 못했습니다\n- warn: 사용 중"), done=True)
        self.assertEqual(("bad", "고치지 못했습니다", "ModOrganizer.ini를 쓰지 못했습니다\n사용 중"), (verdict.tone, verdict.headline, verdict.text))


if __name__ == "__main__":
    unittest.main()
