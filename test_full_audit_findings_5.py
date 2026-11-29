"""Regression tests from the fifth pass of the source audit: the tests themselves.

The pass changed a failing exit code to 0 in one shipped script at a time and ran every test file that names the script.
Where no test failed, nothing would have noticed the tool going quiet. Each test here is the one that was missing: it
drives the tool into the failing verdict and asserts the exit code, so a tool that reports and then returns 0 fails.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
for scripts in sorted((REPO / "skills").glob("*/scripts")):
    sys.path.insert(0, str(scripts))

import package_plugin  # noqa: E402
import repo_records  # noqa: E402
import run_repo_tests  # noqa: E402


def skill_script(name):
    """A shipped skill script loaded from its own file, whatever else on the path has the same name."""
    (path,) = (REPO / "skills").glob(f"*/scripts/{name}.py")
    spec = importlib.util.spec_from_file_location(f"audit5_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def quiet(function, *args, **kwargs):
    """(return value, printed text) of a call."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        value = function(*args, **kwargs)
    return value, out.getvalue()


class Workspace(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()


class RepositoryToolExitCodeTests(Workspace):
    def test_records_with_a_finding_exit_1(self):
        (self.tmp / "references").mkdir()
        (self.tmp / repo_records.DECISIONS).write_text("### D01 Example\n\n- **Decision:** x.\n", encoding="utf-8")
        code, out = quiet(repo_records.main, [str(self.tmp)])
        self.assertEqual(code, 1, out)
        self.assertIn("REPO-RECORDS: FINDINGS", out)

    def test_a_package_that_cannot_be_written_exits_1(self):
        existing = self.tmp / "out.zip"
        existing.write_bytes(b"an archive the user already has")
        with mock.patch.object(sys, "argv", ["package_plugin.py", "-o", str(existing)]):
            code, out = quiet(package_plugin.main)
        self.assertEqual(code, 1, out)
        self.assertIn("Package failed", out)
        self.assertEqual(existing.read_bytes(), b"an archive the user already has")

    def test_a_run_below_the_test_floor_exits_1(self):
        class One(unittest.TestCase):
            def test_passes(self):
                pass

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(One)
        with mock.patch.object(unittest.defaultTestLoader, "discover", return_value=suite):
            code, out = quiet(run_repo_tests.main, ["--min-tests", "1000000", "--min-files", "0"])
        self.assertEqual(code, 1, out)
        self.assertIn("floor 1000000", out)


class SkillToolExitCodeTests(Workspace):
    """A tool that cannot read its input, or finds the record broken, must not end like a tool that passed."""

    def missing(self, name="absent.json"):
        return str(self.tmp / name)

    def test_no_argument_is_a_usage_error(self):
        for name in ("eval_metrics", "retry_guard", "deck_stage_gate"):
            with self.subTest(script=name):
                code, out = quiet(skill_script(name).main, [])
                self.assertEqual(code, 2, out)
        code, out = quiet(skill_script("score_completeness").main, ["score_completeness.py"])
        self.assertEqual(code, 2, out)
        self.assertIn("usage", out)

    def test_a_score_that_cannot_be_computed_exits_2(self):
        tool = skill_script("score_completeness")
        audit = self.tmp / "audit.json"
        audit.write_text("{}", encoding="utf-8")
        with mock.patch.object(tool, "score", side_effect=RuntimeError("gate unavailable")):
            code, out = quiet(tool.main, ["score_completeness.py", str(audit)])
        self.assertEqual(code, 2, out)
        self.assertIn("gate unavailable", out)

    def test_an_invalid_audit_scores_invalid_and_exits_2(self):
        audit = self.tmp / "audit.json"
        audit.write_text("{}", encoding="utf-8")
        code, out = quiet(skill_script("score_completeness").main, ["score_completeness.py", str(audit)])
        self.assertEqual(code, 2, out)
        self.assertIn('"status": "INVALID"', out)

    def test_a_missing_input_file_exits_2(self):
        audit = self.tmp / "audit.json"
        audit.write_text("{}", encoding="utf-8")
        code, out = quiet(skill_script("handoff_lint").main, [self.missing("handoff.md")])
        self.assertEqual(code, 2, out)
        self.assertIn("Cannot read input", out)
        code, out = quiet(skill_script("check_numbers").main, [self.missing("deck.pptx"), "--audit", str(audit)])
        self.assertEqual(code, 2, out)
        tool = skill_script("package_inspect")
        with mock.patch.object(sys, "argv", ["package_inspect.py", self.missing("deck.pptx")]):
            code, out = quiet(tool.main)
        self.assertEqual(code, 2, out)

    def test_an_extraction_that_fails_exits_2_and_says_no_ledger_was_produced(self):
        tool = skill_script("extract_rfp")
        argv = ["extract_rfp.py", self.missing("rfp.pdf"), "--output", str(self.tmp / "out")]
        with mock.patch.object(sys, "argv", argv):
            code, out = quiet(tool.main)
        self.assertEqual(code, 2, out)
        self.assertIn("no approved ledger was produced", out)
        self.assertNotIn("EXTRACTED-UNREVIEWED", out)

    def test_rerun_on_an_edited_evidence_log_exits_1(self):
        chain = skill_script("evidence_chain")
        log, artifact = self.tmp / "chain.jsonl", self.tmp / "deck.txt"
        artifact.write_text("v1", encoding="utf-8")
        chain.append(log, "check deck", 0, [artifact])
        log.write_text(log.read_text(encoding="utf-8").replace('"exit_code": 0', '"exit_code": 5'), encoding="utf-8")
        code, out = quiet(chain.main, ["rerun", str(log)])
        self.assertEqual(code, 1, out)
        self.assertIn("[BROKEN]", out)

    def test_a_contract_that_cannot_be_saved_exits_2(self):
        tool = skill_script("task_contract")
        contract = self.tmp / "contract.json"
        contract.write_text("{}", encoding="utf-8")
        moved = {"state": "Running", "max_attempts": 3}
        with mock.patch.object(tool, "advance", return_value=moved),                 mock.patch.object(Path, "write_text", side_effect=PermissionError("read-only")):
            code, out = quiet(tool.main, ["advance", str(contract), "Running"])
        self.assertEqual(code, 2, out)
        self.assertIn("Cannot write the contract", out)
        self.assertNotIn("->", out)

    def test_an_audit_that_cannot_be_written_exits_2(self):
        meta = self.tmp / "meta.json"
        meta.write_text("{}", encoding="utf-8")
        tool = skill_script("build_audit_from_meta")
        with mock.patch.object(tool, "build_audit", return_value={}):
            code, out = quiet(tool.main, [str(meta), "-o", str(self.tmp)])  # a folder is not a file to write
        self.assertEqual(code, 2, out)
        self.assertIn("cannot write", out)
        self.assertNotIn("wrote", out)

    def test_a_derived_palette_that_fails_its_own_check_exits_1(self):
        tool = skill_script("palette_from_image")
        with mock.patch.object(tool, "dominant_colors", return_value=[]),                 mock.patch.object(tool, "derive", return_value=({}, [])),                 mock.patch.object(tool, "check_palette", return_value=["text on background is 1.0:1"]):
            code, out = quiet(tool.main, [self.missing("logo.png")])
        self.assertEqual(code, 1, out)
        self.assertIn("[BUG]", out)
        self.assertNotIn('"palette"', out)


class NothingAsProofTests(Workspace):
    """`none` and `없음` are nonempty strings. A rendered pass with tool "none" and evidence ["none"] was a valid report,
    and a task entered Verified on evidence_links of ["없음"]."""

    NOTHING = ("none", "None.", "n/a", "TBD", "no", "pending", "not run", "없음", "(없음)", "도구 없음", "예정", "실행 예정")

    def report_problems(self, tool, evidence):
        vreport = skill_script("verification_report")
        check = {"name": "render", "level": "rendered", "status": "pass", "tool": tool, "evidence": evidence}
        report = {"artifact": "deck.pptx", "artifact_sha256": "0" * 64, "scope": "all pages", "checks": [check],
                  "not_inspected": []}
        problems, _ = vreport.validate_data(report, self.tmp)
        return [p for p in problems if "needs a tool and evidence" in p]

    def test_a_rendered_pass_needs_a_tool_and_evidence_that_name_something(self):
        self.assertEqual(self.report_problems("soffice 24", ["out/png"]), [])
        self.assertEqual(self.report_problems("no-op renderer v2", ["검토 회의록 2026-06-01"]), [])
        for word in self.NOTHING:
            with self.subTest(word=word):
                self.assertTrue(self.report_problems(word, ["out/png"]))
                self.assertTrue(self.report_problems("soffice 24", [word]))
                self.assertTrue(self.report_problems("soffice 24", ["out/png", word]))

    def test_verified_needs_evidence_links_that_name_something(self):
        contract = skill_script("task_contract")
        for links, refused in ((["report.json"], False), (["없음", "report.json"], False), (["없음"], True),
                               (["none", "예정"], True), (["TBD"], True)):
            with self.subTest(links=links):
                problems = contract._verified_problems({"evidence_links": links, "results": {}, "test_oracle": []})
                self.assertEqual(any("name something" in p for p in problems), refused)


class ArchitectureRunnerEvidenceTests(unittest.TestCase):
    """The runner says its findings are checks against the files. It read the 14-line root entry point as the scorer, so
    `dual_axis` was False on every run, and its backlog table and diagram were fixed text that named a default installer
    and a missing option long after both had changed."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("audit5_runner", REPO / "references" / "architecture-review-runner.py")
        cls.runner = importlib.util.module_from_spec(spec)
        sys.modules["audit5_runner"] = cls.runner
        spec.loader.exec_module(cls.runner)
        cls.data = cls.runner.run_all()
        cls.report = cls.runner.render_markdown(cls.data)

    def test_the_scorer_that_is_read_is_the_implementation(self):
        evidence = self.data["meta"]["evidence"]
        self.assertTrue(self.runner.SCORER.is_file())
        self.assertIn("quality_score", self.runner.SCORER.read_text(encoding="utf-8"))
        self.assertNotIn("quality_score", (REPO / "score_completeness.py").read_text(encoding="utf-8"))
        self.assertTrue(evidence["dual_axis"])
        self.assertFalse(evidence["default_install"])

    def test_the_report_says_what_the_evidence_says(self):
        evidence, means = self.data["meta"]["evidence"], self.data["dimension_means"]
        self.assertIn("default=flagship", self.report)
        self.assertNotIn("default=winning", self.report)
        self.assertNotIn("Default install not flagship", self.report)
        self.assertNotIn("a4cc4a3", self.report)
        self.assertNotIn("origin/main", self.report)
        rows = self.runner.backlog_rows(evidence, means)
        self.assertEqual(any("Status vocab drift" in row for row in rows), means["consistency"] < 8)
        flipped = dict(evidence, default_install=True, explain=False, has_vendor=True, rel_count=0)
        rows = self.runner.backlog_rows(flipped, {"consistency": 9})
        self.assertEqual(len(rows), 2)
        self.assertIn("Default install not flagship", rows[1])
        self.assertEqual(len(self.runner.backlog_rows(dict(flipped, default_install=False, explain=True), {})), 1)


if __name__ == "__main__":
    unittest.main()
