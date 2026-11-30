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


class VerdictExitCodeTests(Workspace):
    """The second sample changed every plain failing exit line and every `return 1 if problems else 0`. These are the lines
    where no test failed: the tool printed its finding and nothing checked that it also ended with the failing code."""

    def test_a_failing_test_run_exits_1(self):
        class Fails(unittest.TestCase):
            def test_fails(self):
                self.fail("a failing test")

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Fails)
        with mock.patch.object(unittest.defaultTestLoader, "discover", return_value=suite):
            code, out = quiet(run_repo_tests.main, ["--min-tests", "0", "--min-files", "0"])
        self.assertEqual(code, 1, out)
        self.assertIn("TEST-RUN: FAILED", out)

    def test_a_handoff_note_with_problems_exits_1(self):
        note = self.tmp / "handoff.md"
        note.write_text("# Hand-off\n\nnothing else\n", encoding="utf-8")
        code, out = quiet(skill_script("handoff_lint").main, [str(note), "--root", str(self.tmp)])
        self.assertEqual(code, 1, out)
        self.assertIn("HANDOFF-LINT: PROBLEMS", out)

    def test_a_blocked_audit_scores_no_go_and_exits_1(self):
        import json
        fixture = REPO / "skills/create-best-proposal/fixtures/audit_ready_financial.json"
        data = json.loads(fixture.read_text(encoding="utf-8"))
        tool = skill_script("score_completeness")
        ready = self.tmp / "ready.json"
        ready.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out = quiet(tool.main, ["score_completeness.py", str(ready)])
        self.assertEqual(code, 0, out)
        data["requirements"][0]["state"] = "pending"
        blocked = self.tmp / "blocked.json"
        blocked.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out = quiet(tool.main, ["score_completeness.py", str(blocked)])
        self.assertEqual(code, 1, out)
        self.assertIn('"status": "NO-GO"', out)

    def test_the_probe_exits_2_for_an_unknown_mutation_and_for_a_failed_baseline(self):
        import gate_mutation_probe as probe
        code, out = quiet(probe.main, ["--only", "no-such-mutation"])
        self.assertEqual(code, 2, out)
        self.assertIn("Unknown mutation", out)
        with mock.patch.object(probe, "run_probe", return_value=([], "baseline tests fail before any mutation")):
            code, out = quiet(probe.main, ["--only", probe.MUTATIONS[0].name])
        self.assertEqual(code, 2, out)
        self.assertIn("baseline tests fail", out)

    def test_the_skill_audit_exits_2_when_the_repository_license_is_unknown(self):
        import skill_audit
        with mock.patch.object(skill_audit, "root_license_id", return_value=""):
            code, out = quiet(skill_audit.main, [str(REPO / "skills")])
        self.assertEqual(code, 2, out)
        self.assertIn("license is unknown", out)
        code, out = quiet(skill_audit.main, [str(self.tmp / "absent")])
        self.assertEqual(code, 2, out)


class DocumentToolExitCodeTests(Workspace):
    """The same sample over the document tools: sixteen lines whose exit code no test read."""

    def ledger(self, content):
        path = self.tmp / "audit.json"
        path.write_text(content, encoding="utf-8")
        return path

    def with_argv(self, tool, *args):
        with mock.patch.object(sys, "argv", [tool.__name__ + ".py", *map(str, args)]):
            return quiet(tool.main)

    def test_a_numbers_ledger_that_is_not_an_array_exits_2(self):
        doc = self.tmp / "deck.pptx"
        doc.write_bytes(b"any file")
        code, out = quiet(skill_script("check_numbers").main, [str(doc), "--audit", str(self.ledger('{"numbers": "x"}'))])
        self.assertEqual(code, 2, out)
        self.assertIn("배열이 아니다", out)
        code, out = quiet(skill_script("cross_format_numbers").main,
                          [str(doc), str(doc), "--audit", str(self.ledger('{"numbers": {"a": 1}}'))])
        self.assertEqual(code, 2, out)
        self.assertIn("must be an array", out)

    def test_a_matrix_without_requirement_ids_exits_2(self):
        matrix, doc = self.tmp / "matrix.md", self.tmp / "body.md"
        matrix.write_text("| 요구사항 | 페이지 |\n|---|---|\n| 로그인 | 3 |\n", encoding="utf-8")
        doc.write_text("본문 REQ-001\n", encoding="utf-8")
        code, out = self.with_argv(skill_script("mapping_check"), matrix, "--doc", doc)
        self.assertEqual(code, 2, out)
        self.assertIn("REQ-ID를 찾지 못함", out)
        code, out = quiet(skill_script("plan_coverage").main, [str(matrix), str(doc), str(doc)])
        self.assertEqual(code, 2, out)
        self.assertIn("No REQ-ID", out)

    def test_a_mismatch_reported_as_json_still_exits_1(self):
        matrix, doc = self.tmp / "matrix.md", self.tmp / "body.md"
        matrix.write_text("| ID | 요구사항 | 페이지 |\n|---|---|---|\n| REQ-001 | 로그인 | 3 |\n| REQ-002 | 백업 | 4 |\n",
                          encoding="utf-8")
        doc.write_text("본문 REQ-001\n", encoding="utf-8")
        tool = skill_script("mapping_check")
        code, out = self.with_argv(tool, matrix, "--doc", doc, "--json")
        self.assertEqual(code, 1, out)
        self.assertIn("REQ-002", out)
        doc.write_text("본문 REQ-001 REQ-002\n", encoding="utf-8")
        code, out = self.with_argv(tool, matrix, "--doc", doc, "--json")
        self.assertEqual(code, 0, out)

    def test_package_blockers_reported_as_json_still_exit_1(self):
        tool = skill_script("package_inspect")
        package = self.tmp / "deck.pptx"
        package.write_bytes(b"read by the patched run")
        with mock.patch.object(tool, "run", return_value=["숨김 슬라이드 1장"]), \
                mock.patch.object(tool, "blocking", return_value=["숨김 슬라이드 1장"]):
            code, out = self.with_argv(tool, package, "--json")
        self.assertEqual(code, 1, out)
        self.assertIn('"blocking"', out)
        with mock.patch.object(tool, "run", return_value=["정보 1건"]), mock.patch.object(tool, "blocking", return_value=[]):
            code, out = self.with_argv(tool, package, "--json")
        self.assertEqual(code, 0, out)

    def test_a_deck_that_cannot_be_opened_exits_2(self):
        deck_check = skill_script("deck_check")
        code, out = quiet(deck_check.main, [str(self.tmp / "absent.pptx")])
        self.assertEqual(code, 2, out)
        broken = self.tmp / "broken.pptx"
        broken.write_bytes(b"not a package")
        code, out = quiet(deck_check.main, [str(broken)])
        self.assertEqual(code, 2, out)
        self.assertIn("검사 불가", out)

    def test_a_deck_the_loader_refuses_exits_2(self):
        try:
            from pptx import Presentation
        except ImportError:
            self.skipTest("python-pptx is not installed")
        deck_check = skill_script("deck_check")
        deck = self.tmp / "deck.pptx"
        Presentation().save(str(deck))
        with mock.patch.object(deck_check.quality_gate, "load_check", return_value="관계 파일이 가리키는 부분이 없다"):
            code, out = quiet(deck_check.main, [str(deck)])
        self.assertEqual(code, 2, out)
        self.assertIn("관계 파일", out)

    def test_a_template_python_pptx_cannot_open_exits_2(self):
        build_deck = skill_script("build_deck")
        spec = self.tmp / "slides.json"
        spec.write_text('{"meta": {"title": "t"}, "slides": []}', encoding="utf-8")
        refusal = type("PackageNotFoundError", (Exception,), {})
        with mock.patch.object(build_deck, "DeckBuilder", side_effect=refusal("Package not found")):
            code, out = quiet(build_deck.main, [str(spec), "-o", str(self.tmp / "out.pptx")])
        self.assertEqual(code, 2, out)
        self.assertIn("python-pptx", out)
        self.assertFalse((self.tmp / "out.pptx").exists())

    def test_a_contact_sheet_without_pillow_exits_2(self):
        tool = skill_script("contact_sheet")
        pages = self.tmp / "pages"
        pages.mkdir()
        (pages / "page-01.png").write_bytes(b"png")
        with mock.patch.object(tool, "build_sheets", side_effect=ImportError("No module named PIL")):
            code, out = quiet(tool.main, [str(pages), "-o", str(self.tmp / "sheet.png")])
        self.assertEqual(code, 2, out)
        self.assertIn("Pillow is required", out)

    def test_tidy_audit_without_python_pptx_exits_2(self):
        tool = skill_script("tidy_audit")
        deck = self.tmp / "deck.pptx"
        deck.write_bytes(b"x")
        with mock.patch.dict(sys.modules, {"pptx.exc": None}):
            code, out = quiet(tool.main, [str(deck)])
        self.assertEqual(code, 2, out)
        self.assertIn("python-pptx is required", out)

    def test_setting_a_slide_the_ledger_does_not_have_exits_2(self):
        ledger = self.tmp / "ledger.json"
        ledger.write_text('{"deck": "deck.pptx", "slides": [{"slide": 1}]}', encoding="utf-8")
        code, out = quiet(skill_script("review_ledger").main, ["set", str(ledger), "--slide", "5", "--viewed", "full"])
        self.assertEqual(code, 2, out)
        self.assertIn("no slide 5", out)

    def test_render_delta_reports_not_inspected_with_exit_2(self):
        tool = skill_script("render_delta")
        deck, out_dir = self.tmp / "deck.pptx", self.tmp / "render"
        deck.write_bytes(b"deck")
        out_dir.mkdir()
        state = out_dir / "render_state.json"
        common = (mock.patch.object(tool, "find_soffice", return_value="soffice"),
                  mock.patch.object(tool, "claim_output", return_value=None))
        for content, message in (("{not json", "cannot read render state"), ('["a list"]', "invalid render state")):
            with self.subTest(state=content), common[0], common[1]:
                state.write_text(content, encoding="utf-8")
                code, out = quiet(tool.main, [str(deck), "-o", str(out_dir)])
                self.assertEqual(code, 2, out)
                self.assertIn(message, out)
                self.assertEqual(state.read_text(encoding="utf-8"), content)
        state.unlink()
        with common[0], common[1], mock.patch.object(tool, "environment", return_value={}), \
                mock.patch.object(tool, "to_pdf", side_effect=RuntimeError("converter stopped")):
            code, out = quiet(tool.main, [str(deck), "-o", str(out_dir)])
        self.assertEqual(code, 2, out)
        self.assertIn("rendering failed", out)
        import review_ledger
        with common[0], common[1], mock.patch.object(tool, "environment", return_value={}), \
                mock.patch.object(review_ledger, "slide_hashes", return_value=["a", "b"]), \
                mock.patch.object(tool, "to_pdf", return_value=self.tmp / "deck.pdf"), \
                mock.patch.object(tool, "to_pngs", return_value=[self.tmp / "page-1.png"]):
            code, out = quiet(tool.main, [str(deck), "-o", str(out_dir)])
        self.assertEqual(code, 2, out)
        self.assertIn("2 slides but 1 rendered pages", out)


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


class SlideReferenceTests(unittest.TestCase):
    """A response or evidence location such as `slide:99` was never compared with the deck it points into."""

    @classmethod
    def setUpClass(cls):
        cls.gate = skill_script("unified_gate")

    def deck(self, slides: int) -> Path:
        import zipfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)  # enterContext needs Python 3.11; the floor is 3.10
        path = Path(folder.name) / "proposal.pptx"
        with zipfile.ZipFile(path, "w") as archive:
            for number in range(1, slides + 1):
                archive.writestr(f"ppt/slides/slide{number}.xml", "<p/>")
            archive.writestr("ppt/slideLayouts/slideLayout1.xml", "<p/>")
        return path

    def failures(self, refs, field="response_refs", slides=17, kind="requirements"):
        data = {kind: [{"id": "R1", field: refs}]}
        return self.gate.check_slide_refs(data, self.deck(slides))

    def test_a_slide_the_deck_does_not_have_is_named(self):
        for ref in ("slide:99", "proposal.pptx#slide-18", "deck:slide18 표", "Slide 0", "slide: 40"):
            with self.subTest(ref=ref):
                failures = self.failures([ref])
                self.assertEqual(len(failures), 1, failures)
                self.assertIn("17 slides", failures[0])
        self.assertTrue(self.failures(["slide:99"], field="evidence_refs"))
        self.assertTrue(self.failures(["slide:99"], kind="claims", field="evidence_refs"))

    def test_a_slide_the_deck_has_passes(self):
        for ref in ("slide:1", "slide:17", "proposal.pptx#slide-17", "deck:slide11 Wave 표", "Slide 12"):
            with self.subTest(ref=ref):
                self.assertEqual(self.failures([ref]), [])

    def test_a_reference_into_another_file_or_free_text_is_not_judged(self):
        for ref in ("reference_case.pptx#slide-40", "인증서 p.99", "kickoff.pdf slide:99", "slides 99", "미리슬라이드99"):
            with self.subTest(ref=ref):
                self.assertEqual(self.failures([ref]), [])
        self.assertEqual(self.failures("slide:99", slides=0), [])  # a deck with no slides is the document gates' finding
        for odd in (None, 5, [None, 5], {"a": 1}):
            with self.subTest(odd=odd):
                self.assertEqual(self.failures(odd), [])

    def test_only_a_readable_pptx_is_judged(self):
        data = {"requirements": [{"id": "R1", "response_refs": ["slide:99"]}]}
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("proposal.docx", "broken.pptx"):
                path = Path(tmp, name)
                path.write_bytes(b"not a zip")
                with self.subTest(name=name):
                    self.assertEqual(self.gate.check_slide_refs(data, path), [])


class InstallerRefusalTests(Workspace):
    """Every refusal in install_skill must stop with a message, not with exit status 0 (SystemExit(0) is success)."""

    NAME = "create-winning-proposal"

    def refusal(self, function, *args, **kwargs):
        import install_skill  # noqa: F401  (imported here so the module-level path setup above has run)
        with self.assertRaises(SystemExit) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception.code, str, "a refusal must carry its message, exit status 0 is success")
        return caught.exception.code

    def as_symlink(self, path):
        """Make Path.is_symlink() true for one path: creating real links needs a privilege some accounts lack."""
        real = Path.is_symlink
        return mock.patch.object(Path, "is_symlink", lambda p: p == path or real(p))

    def test_a_destination_that_is_a_file_is_refused(self):
        import install_skill
        blocker = self.tmp / "file"
        blocker.write_text("x", encoding="utf-8")
        self.assertIn("not a directory", self.refusal(install_skill.install, blocker, self.NAME))

    def test_a_skill_target_that_is_a_file_is_refused(self):
        import install_skill
        (self.tmp / self.NAME).write_text("x", encoding="utf-8")
        self.assertIn("not a regular directory", self.refusal(install_skill.install, self.tmp, self.NAME))

    def test_an_unknown_skill_name_is_refused(self):
        import install_skill
        self.assertIn("Unknown skill", self.refusal(install_skill.install, self.tmp, "no-such-skill"))

    def test_a_missing_destination_setting_is_refused(self):
        import os
        import install_skill
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIn("--dest", self.refusal(install_skill.destination_root, None))

    def test_source_metadata_that_is_invalid_is_refused_before_anything_is_installed(self):
        import install_skill
        with mock.patch.object(install_skill, "skill_schema_problems", return_value=["bad field"]):
            message = self.refusal(install_skill.install_all, self.tmp, [self.NAME], False)
        self.assertIn("Invalid source metadata", message)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_an_install_without_its_skill_file_is_refused(self):
        import install_skill
        with mock.patch.object(install_skill, "skill_release", return_value=([], [])):
            message = self.refusal(install_skill.install, self.tmp, self.NAME)
        self.assertIn("verification failed", message)

    def test_an_update_path_that_is_a_symlink_is_refused(self):
        import install_skill
        target = install_skill.install(self.tmp, self.NAME)
        with self.as_symlink(target / "SKILL.md"):
            self.assertIn("symlink", self.refusal(install_skill.install, self.tmp, self.NAME, True))

    def test_a_backup_path_that_is_a_symlink_is_refused(self):
        import install_skill
        target = install_skill.install(self.tmp, self.NAME)
        skill_file = target / "SKILL.md"
        skill_file.write_text(skill_file.read_text(encoding="utf-8") + "\nlocal edit\n", encoding="utf-8")
        backup = skill_file.with_name(skill_file.name + install_skill.BACKUP_SUFFIX)
        with self.as_symlink(backup):
            self.assertIn("Backup path is a symlink", self.refusal(install_skill.install, self.tmp, self.NAME, True))
        self.assertFalse(backup.exists())


class ExitStatusTableTests(Workspace):
    def test_each_visual_comparison_status_has_its_own_exit_status(self):
        visual = skill_script("visual_compare")
        expected = {"SAME": 0, "DIFFERENT": 1, "ERROR": 2, "NOT-RUN": 2, "INCOMPARABLE": 3}
        for status, code in expected.items():
            with self.subTest(status=status), \
                    mock.patch.object(visual, "compare", return_value={"status": status}), \
                    mock.patch.object(sys, "argv", ["visual_compare.py", "compare", "a.png", "b.png",
                                                    "--output", str(self.tmp), "--max-changed-ratio", "0.1"]):
                self.assertEqual(quiet(visual.main)[0], code)

    def test_a_control_run_on_a_host_without_file_reading_is_not_verified(self):
        import trigger_eval_run
        code, out = quiet(trigger_eval_run.main, ["--host", "claude", "--control", "neutral-descriptions"])
        self.assertEqual(code, trigger_eval_run.EXIT["NOT VERIFIED"], out)
        self.assertEqual(trigger_eval_run.EXIT["NOT VERIFIED"], 2)
        self.assertIn("NOT VERIFIED", out)


if __name__ == "__main__":
    unittest.main()
