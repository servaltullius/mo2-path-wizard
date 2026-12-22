import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mo2_path_wizard.advice import describe_applied, describe_check, describe_search
from mo2_path_wizard.packs import PackSearch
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
            text = "\n".join(describe_check(check).lines)

            self.assertEqual(tuple(f"Tool {i}" for i in range(1, len(binaries) + 1)), check.fixed)
            self.assertIn(f"실행 항목 {len(binaries)}개", text)
            self.assertIn("게임 폴더", text)
            self.assertIn("툴 설정 파일 1개: Synthesis", text)
            self.assertNotIn("추가", text)

            applied = _run(ini, auto_add_missing=False)
            self.assertEqual("good", describe_applied(applied).tone)
            self.assertEqual({ini, pack / "tools" / "Synthesis" / "PipelineSettings.json"}, {f.path for f in applied.files})
            again = describe_check(_run(ini, dry_run=True, auto_add_missing=False))
            self.assertEqual(("good", "고칠 것이 없습니다"), (again.tone, again.headline))

    def test_only_new_tools_is_not_called_a_broken_path(self) -> None:
        advice = describe_check(_report(changed=True, added=("LOOT",)))
        self.assertIn("추가할 툴", advice.headline)
        self.assertIn("경로는 고칠 것이 없습니다.", advice.lines)
        # 확인할 것이 남아 있으면 경로가 괜찮다고 단정하지 않는다.
        unsure = describe_check(_report(changed=True, added=("LOOT",), original_candidates=("D:/Old",)))
        self.assertNotIn("경로는 고칠 것이 없습니다.", unsure.lines)

    def test_long_lists_are_shortened(self) -> None:
        notes = describe_check(_report(missing_binaries=_missing("A", "B", "C", "D", "E"))).notes
        self.assertEqual(1, len(notes))
        self.assertIn("5개", notes[0])
        self.assertIn("A, B, C 외 2개", notes[0])

    def test_unsolved_results_are_never_called_fine(self) -> None:
        for fields in (
            {"missing_binaries": _missing("LOOT")},
            {"game_found": False},
            {"original_candidates": ("D:/Old",)},
        ):
            with self.subTest(fields=fields):
                advice = describe_check(_report(executable_count=3, **fields))
                self.assertEqual("attention", advice.tone)
                self.assertTrue(advice.notes)

    def test_failure_separates_what_happened_from_the_reasons(self) -> None:
        summary = "ModOrganizer.ini를 쓰지 못했습니다\n- warn: 사용 중"
        advice = describe_applied(_report(ok=False, summary=summary))
        self.assertEqual(("bad", ("ModOrganizer.ini를 쓰지 못했습니다",), ("사용 중",)), (advice.tone, advice.lines, advice.notes))

    def test_search_result_says_what_to_do_next(self) -> None:
        choose = describe_search(PackSearch(choices=(Path("a"), Path("b"))))
        self.assertIn("2개", choose.headline)
        self.assertTrue(choose.lines)


if __name__ == "__main__":
    unittest.main()
