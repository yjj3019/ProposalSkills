"""Regression tests for the defects found in the 2026-11-29 source analysis.

Each class names the defect it pins. The hook commands are strings handed to deny_reason(); nothing is executed.
"""
import contextlib
import copy
import importlib.util
import inspect
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent
DOC_SCRIPTS = REPO / "skills" / "create-proposal-document" / "scripts"
sys.path.insert(0, str(DOC_SCRIPTS))
sys.path.insert(0, str(REPO))

import gate_replay  # noqa: E402
import hook_guard_bash as guard  # noqa: E402
import install_skill  # noqa: E402
import ooxml_fixtures as fixtures  # noqa: E402
import quality_gate  # noqa: E402
import runtime_check  # noqa: E402

NAME = "ZETACORP"
RM = "rm -rf "
SHEET = "<worksheet><sheetData><row r=\"1\">{cells}</row></sheetData>{tail}</worksheet>"
SHARED = "<sst><si><t>{first}</t></si><si><t>합계</t></si></sst>"


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)

    def findings(self, path, names=(NAME,), stage="submission"):
        return quality_gate.run(path, list(names), set(), "ko", stage)

    def assertNamed(self, path, where):
        hits = [f for f in self.findings(path) if "[금지 명칭]" in f]
        self.assertTrue(any(where in f for f in hits), f"{where!r} not reported in {hits}")

    def slide(self, text="운영 범위와 일정", extra=""):
        return f"<p:sld><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody>{extra}</p:sld>"


class SpreadsheetCellTests(Workspace):
    """A cell with a style and no value is self-closing; it used to swallow the cell after it."""

    def workbook(self, cells, shared=SHARED.format(first=NAME), tail=""):
        return fixtures.xlsx(self.tmp / "book.xlsx", {
            "xl/workbook.xml": '<workbook><sheets><sheet name="견적" sheetId="1"/></sheets></workbook>',
            "xl/worksheets/sheet1.xml": SHEET.format(cells=cells, tail=tail), "xl/sharedStrings.xml": shared})

    def test_the_cell_after_an_empty_styled_cell_is_read(self):
        path = self.workbook('<c r="A1" s="1"/><c r="B1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c>')
        self.assertNamed(path, "시트 견적")

    def test_several_empty_cells_in_a_row_hide_nothing(self):
        path = self.workbook('<c r="A1" s="1"/><c r="B1" s="2"/><c r="C1" s="1"/><c r="D1" t="s"><v>0</v></c>')
        self.assertNamed(path, "시트 견적")

    def test_an_empty_shared_string_does_not_shift_the_index(self):
        path = self.workbook('<c r="A1" t="s"><v>1</v></c>', shared=f"<sst><si/><si><t>{NAME}</t></si></sst>")
        self.assertNamed(path, "시트 견적")

    def test_a_tab_name_a_print_header_and_a_formula_are_read(self):
        path = fixtures.xlsx(self.tmp / "tab.xlsx", {
            "xl/workbook.xml": f'<workbook><sheets><sheet name="{NAME}" sheetId="1"/></sheets></workbook>',
            "xl/worksheets/sheet1.xml": SHEET.format(cells='<c r="A1"><v>3</v></c>', tail="")})
        self.assertNamed(path, "탭 이름")
        path = self.workbook('<c r="A1"><v>3</v></c>', shared="<sst/>",
                             tail=f"<headerFooter><oddHeader>&amp;C{NAME} 제출용</oddHeader></headerFooter>")
        self.assertNamed(path, "머리말·바닥글")
        path = self.workbook(f'<c r="A1"><f>LEN("{NAME}")</f><v>8</v></c>', shared="<sst/>")
        self.assertNamed(path, "수식")

    def test_a_sheet_of_numbers_only_is_not_an_empty_document(self):
        path = self.workbook('<c r="A1"><v>3</v></c><c r="B1"><v>4.5</v></c>', shared="<sst/>")
        self.assertEqual(quality_gate.blocking(self.findings(path, names=())), [])


class HiddenNameTests(Workspace):
    """A forbidden name outside the visible text stays in the file that is submitted."""

    def test_names_in_metadata_shape_names_and_links_are_found(self):
        cases = {
            "문서속성(app)": {"docProps/app.xml": f"<Properties><Company>{NAME}</Company></Properties>"},
            "문서속성(custom)": {"docProps/custom.xml": f'<Properties><property name="Client"><lpwstr>{NAME}</lpwstr></property></Properties>'},
            "도식": {"ppt/diagrams/data1.xml": f"<dgm><a:t>{NAME}</a:t></dgm>"},
            "노트 마스터": {"ppt/notesMasters/notesMaster1.xml": f"<p:notesMaster><a:t>{NAME}</a:t></p:notesMaster>"},
            "링크 주소": {"ppt/slides/_rels/slide1.xml.rels": '<Relationships><Relationship Id="rId1" Type="hyperlink" '
                      f'Target="https://files.example/{NAME}/old.pptx" TargetMode="External"/></Relationships>'},
        }
        for where, extra in cases.items():
            with self.subTest(where=where):
                path = fixtures.pptx(self.tmp / "deck.pptx", raw={"ppt/slides/slide1.xml": self.slide(), **extra})
                self.assertNamed(path, where)

    def test_a_shape_name_and_its_alternative_text_are_found(self):
        for attribute in ("name", "descr", "title"):
            with self.subTest(attribute=attribute):
                shape = f'<p:nvSpPr><p:cNvPr id="2" {attribute}="{NAME} 로고"/></p:nvSpPr>'
                path = fixtures.pptx(self.tmp / "deck.pptx", raw={"ppt/slides/slide1.xml": self.slide(extra=shape)})
                self.assertNamed(path, "도형 이름·대체 텍스트")

    def test_diagrams_and_charts_of_a_document_and_a_workbook_are_read(self):
        chart = f"<c:chartSpace><c:v>{NAME}</c:v></c:chartSpace>"
        doc = fixtures.docx(self.tmp / "doc.docx", "<w:p><w:r><w:t>본문</w:t></w:r></w:p>")
        import zipfile
        with zipfile.ZipFile(doc, "a") as z:
            z.writestr("word/diagrams/data1.xml", fixtures.with_namespaces(f"<dgm><a:t>{NAME}</a:t></dgm>"))
            z.writestr("word/charts/chart1.xml", fixtures.with_namespaces(chart))
        hits = " ".join(self.findings(doc))
        self.assertIn("도식 1", hits)
        self.assertIn("차트 1", hits)
        book = fixtures.xlsx(self.tmp / "book.xlsx", {
            "xl/worksheets/sheet1.xml": SHEET.format(cells='<c r="A1"><v>3</v></c>', tail=""),
            "xl/drawings/drawing1.xml": f"<xdr><a:t>{NAME}</a:t></xdr>", "xl/charts/chart1.xml": chart})
        hits = " ".join(self.findings(book))
        self.assertIn("도형 1", hits)
        self.assertIn("차트 1", hits)

    def test_a_document_picture_description_is_found(self):
        body = f'<w:p><w:r><w:t>본문</w:t></w:r><wp:docPr xmlns:wp="x" id="1" name="Picture 1" descr="{NAME} 전경"/></w:p>'
        self.assertNamed(fixtures.docx(self.tmp / "doc.docx", body), "도형 이름·대체 텍스트")

    def test_a_short_name_does_not_match_inside_another_word(self):
        shape = '<p:nvSpPr><p:cNvPr id="2" name="Malgun Gothic lgDash Placeholder 2"/></p:nvSpPr>'
        path = fixtures.pptx(self.tmp / "deck.pptx", raw={"ppt/slides/slide1.xml": self.slide(extra=shape)})
        self.assertEqual(self.findings(path, names=("LG",)), [])
        shape = '<p:nvSpPr><p:cNvPr id="2" name="LG logo"/></p:nvSpPr>'
        path = fixtures.pptx(self.tmp / "deck.pptx", raw={"ppt/slides/slide1.xml": self.slide(extra=shape)})
        self.assertTrue(self.findings(path, names=("LG",)))

    def test_the_wording_lists_do_not_read_shape_names(self):
        shape = '<p:nvSpPr><p:cNvPr id="2" name="Content Placeholder 2" descr="TBD"/></p:nvSpPr>'
        path = fixtures.pptx(self.tmp / "deck.pptx", raw={"ppt/slides/slide1.xml": self.slide(extra=shape)})
        self.assertEqual(self.findings(path), [])

    def test_width_and_joining_marks_do_not_hide_a_name(self):
        for text in ("ＺＥＴＡＣＯＲＰ 납품", "ZETA-CORP 납품", "Zeta Corp 납품", "ZETA_CORP 납품"):
            with self.subTest(text=text):
                path = fixtures.pptx(self.tmp / "deck.pptx", raw={"ppt/slides/slide1.xml": self.slide(text)})
                self.assertNamed(path, "슬라이드 1")


class EmptyBodyTests(Workspace):
    """Layout and property text exist in every package, so 'no blocks' never fired for an image-only deck."""

    def test_a_deck_without_body_text_blocks_a_submission_and_only_warns_in_a_draft(self):
        path = fixtures.pptx(self.tmp / "empty.pptx", raw={
            "ppt/slides/slide1.xml": "<p:sld/>", "ppt/slideLayouts/slideLayout1.xml": "<p:sldLayout><a:t>제목</a:t></p:sldLayout>",
            "docProps/core.xml": "<cp:coreProperties xmlns:cp=\"x\"><t>작성자</t></cp:coreProperties>"})
        submission = quality_gate.blocking(self.findings(path, names=()))
        self.assertEqual(len(submission), 1)
        self.assertIn("[본문 없음]", submission[0])
        draft = self.findings(path, names=(), stage="draft")
        self.assertEqual(quality_gate.blocking(draft), [])
        self.assertTrue(any(f.startswith("[NOT INSPECTED]") for f in draft))

    def test_a_deck_with_body_text_is_unaffected(self):
        path = fixtures.pptx(self.tmp / "deck.pptx", raw={"ppt/slides/slide1.xml": self.slide()})
        self.assertEqual(self.findings(path, names=()), [])


class MarkerVocabularyTests(Workspace):
    def blockers(self, text):
        path = fixtures.pptx(self.tmp / "deck.pptx", raw={"ppt/slides/slide1.xml": self.slide(text)})
        return quality_gate.blocking(self.findings(path, names=()))

    def test_technical_terms_are_not_unresolved_markers(self):
        for text in ("미정의 동작은 오류 코드로 응답한다", "입력란의 placeholder 속성을 한글로 바꾼다", "미정산 금액은 다음 달에 정산한다"):
            with self.subTest(text=text):
                self.assertEqual(self.blockers(text), [])

    def test_the_bare_markers_still_block(self):
        for text in ("착수일은 미정", "일정 미정의 항목은 추후 통보", "Placeholder text here", "담당자: TBD"):
            with self.subTest(text=text):
                self.assertTrue(self.blockers(text))


class ProposalGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gate = load(REPO / "skills" / "create-winning-proposal" / "scripts" / "proposal_gate.py", "proposal_gate_findings")
        fixture = REPO / "skills" / "create-best-proposal" / "fixtures" / "audit_ready_financial.json"
        cls.ready = json.loads(fixture.read_text(encoding="utf-8-sig"))

    def audit(self):
        return copy.deepcopy(self.ready)

    def test_the_ready_fixture_passes(self):
        self.assertEqual(self.gate.evaluate(self.audit()), [])

    def test_an_injected_clock_cannot_clear_a_submission(self):
        data = self.audit()
        data["submission"]["deadline"] = "2020-01-01T00:00:00+09:00"
        self.assertTrue(any("deadline has passed" in f for f in self.gate.evaluate(data)))
        with mock.patch.dict(os.environ, {"PROPOSAL_GATE_NOW": "2000-01-01T00:00:00+00:00"}):
            failures = self.gate.evaluate(data)
            self.assertEqual(len(failures), 1)
            self.assertIn("PROPOSAL_GATE_NOW", failures[0])
            self.assertEqual(self.gate.readiness(data, failures)[0], "BLOCKED")

    def test_an_injected_clock_still_reports_a_passed_deadline(self):
        data = self.audit()
        with mock.patch.dict(os.environ, {"PROPOSAL_GATE_NOW": "2199-01-01T00:00:00+00:00"}):
            self.assertTrue(any("deadline has passed" in f for f in self.gate.evaluate(data)))
            self.assertFalse(any("PROPOSAL_GATE_NOW" in f for f in self.gate.evaluate(data)))

    def test_a_reference_must_name_something(self):
        for value in ("-", "x", ".", "?", " _ "):
            with self.subTest(value=value):
                data = self.audit()
                data["requirements"][0]["evidence_refs"] = [value]
                self.assertTrue(any("without evidence_refs" in f for f in self.gate.evaluate(data)))
        for value in ("p3", "별첨 2", "RFP 3.1"):
            with self.subTest(value=value):
                data = self.audit()
                data["requirements"][0]["evidence_refs"] = [value]
                self.assertEqual(self.gate.evaluate(data), [])

    def test_checks_that_apply_to_every_file_cannot_be_not_applicable(self):
        for name in self.gate.ALWAYS_APPLICABLE_PACKAGE_CHECKS:
            with self.subTest(name=name):
                data = self.audit()
                data["package"]["checks"][name] = "not-applicable"
                self.assertTrue(any(f"package check {name} cannot be not-applicable" in f for f in self.gate.evaluate(data)))
        data = self.audit()
        data["package"]["checks"]["notes"] = "not-applicable"  # a document has no speaker notes
        self.assertEqual(self.gate.evaluate(data), [])


class HookConsistencyTests(unittest.TestCase):
    def assertDenied(self, commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertIsNotNone(guard.deny_reason(command))

    def assertAllowed(self, commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertIsNone(guard.deny_reason(command))

    def test_creating_the_secrets_file_from_its_template_is_allowed(self):
        self.assertAllowed(["cp .env.example .env", "mv .env.sample .env", "cp -n config/.env.template config/.env", "source .env",
                            "touch .env", "test -f .env", "cat *", "grep -n KEY *", "cat .editorconfig", "ls .e*"])

    def test_taking_the_secrets_out_stays_denied(self):
        self.assertDenied(["cp .env /tmp/x", "mv .env x", "cp .env .env.bak", "cp .env.example .env.local out/", "cat < .env",
                           "python - < .env", "cat .e*", "cat .en?", "head -1 ./.e[n]v", "git add -f .env", "git add --force config/.env.local",
                           "while read l; do echo $l; done < .env"])
        self.assertDenied(["cp -t /tmp/x .env", "cat <.env", "sort < config/.env.local"])
        self.assertAllowed(["git add .env.example", "git add -f dist/out.bin", "cat < notes.txt", "diff <(sort a) <(sort b)"])

    def test_text_that_only_mentions_the_secrets_file_is_not_a_read(self):
        self.assertAllowed(['git commit -m "deny cat < .env in the hook"', 'grep -n "< .env" hook_guard_bash.py',
                            "echo 'run: cat < .env' >> NOTES.md", 'git commit -m "rm -rf / is denied"'])

    def test_a_folder_emptied_or_reached_through_dot_dot_is_judged_as_that_folder(self):
        self.assertDenied([RM + "/home/u1/Desktop/*", RM + "/home/u1/Documents/..", RM + "/home/u1/proj/../..", RM + "/home/u1/proj/build/..", RM + "/tmp/x/../..", RM + "/etc/nginx/*",
                           RM + "C:/Users/u1/Documents/*", RM + ".git/*", RM + "~/*", RM + "~/Documents/*", RM + "/opt/app/*"])
        self.assertAllowed([RM + "/tmp/*", RM + "build/*", RM + "/home/u1/proj/build/*", RM + "/home/u1/proj/build/tmp/..",
                            RM + "./dist/*", RM + "/var/tmp/x/*"])

    def test_every_spelling_of_the_home_folder_follows_the_same_depth_rule(self):
        for home in ("~", "$HOME", "${HOME}", "$USERPROFILE", "$env:USERPROFILE", "%USERPROFILE%"):
            with self.subTest(home=home):
                self.assertDenied([RM + home, RM + f'"{home}"', RM + home + "/", RM + home + "/Documents", RM + home + "/*"])
                self.assertAllowed([RM + home + "/proj/build", RM + home + "/.cache/pip", "mv report.docx " + home + "/Documents"])
        self.assertDenied(["mv report.docx ~", "Remove-Item -Recurse -Force $env:USERPROFILE", "Remove-Item -Recurse -Force $HOME"])
        self.assertAllowed(["Remove-Item -Recurse -Force $env:USERPROFILE/proj/build"])

    def test_a_signal_number_is_not_a_process(self):
        self.assertAllowed(["kill -1 1234", "kill -HUP 1234", "kill -9 4321", "kill -s HUP 1234", "kill 1234"])
        self.assertDenied(["kill -9 -1", "kill -- -1", "kill 0", "kill -s KILL -1", "kill -TERM 0", "sudo kill -9 -1"])

    def test_unstaging_is_not_discarding(self):
        self.assertAllowed(["git restore --staged .", "git restore -S .", "git restore --staged file.py"])
        self.assertDenied(["git restore .", "git restore --staged --worktree .", "git restore -SW .", "git checkout .", "git restore -W ."])

    def test_the_repository_host_cli(self):
        self.assertDenied(["gh repo delete owner/name --yes", "gh pr merge 5 --admin --merge", "sudo gh repo delete x/y"])
        # Deliberate: a plain merge is routine work that the user approves in the conversation (design decision D04).
        self.assertAllowed(["gh pr merge 5 --merge", "gh pr view 5", "gh repo view", "gh pr checks 5 --watch"])


class InstallerBackupTests(unittest.TestCase):
    SKILL = "create-winning-proposal"

    def install(self, dest, force=False):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            install_skill.install(dest, self.SKILL, force=force)
        return err.getvalue()

    def test_force_keeps_a_copy_of_a_locally_edited_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            self.install(dest)
            edited = dest / self.SKILL / "SKILL.md"
            original = edited.read_bytes()
            edited.write_bytes(original + b"\nLOCAL NOTE\n")
            note = self.install(dest, force=True)
            self.assertEqual(edited.read_bytes(), original, "the release file is installed")
            backup = edited.with_name("SKILL.md" + install_skill.BACKUP_SUFFIX)
            self.assertTrue(backup.is_file())
            self.assertIn(b"LOCAL NOTE", backup.read_bytes())
            self.assertIn("SKILL.md", note)
            self.assertEqual(install_skill.verify(dest / self.SKILL), [])

    def test_an_unedited_install_is_updated_without_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            self.install(dest)
            self.assertEqual(self.install(dest, force=True), "")
            self.assertEqual(list((dest / self.SKILL).rglob("*" + install_skill.BACKUP_SUFFIX)), [])


class FrontMatterTests(unittest.TestCase):
    """What the dependency-free YAML subset cannot read must stop the load instead of being dropped."""

    def test_unsupported_syntax_raises(self):
        for label, text in (("block list", "tags:\n  - a\n  - b\n"), ("wrapped value", "description: first line\n  second line\n"),
                            ("duplicate key", "name: a\nname: b\n"), ("tab indent", "a:\n\tb: 1\n")):
            with self.subTest(label=label), self.assertRaises(ValueError):
                install_skill._parse_simple_yaml(text)

    def test_comments_and_supported_values(self):
        parse = install_skill._parse_simple_yaml
        self.assertEqual(parse("name: abc # note\n"), {"name": "abc"})
        self.assertEqual(parse('name: "abc # kept" # dropped\n'), {"name": "abc # kept"})
        self.assertEqual(parse("description: Use when: x happens (C#)\n"), {"description": "Use when: x happens (C#)"})
        self.assertEqual(parse("a:\n  b: 1\n  c: [\"x\", \"y\"]\nd: true\n"), {"a": {"b": 1, "c": ["x", "y"]}, "d": True})
        self.assertEqual(parse("a:\n  name: x\nb:\n  name: y\n"), {"a": {"name": "x"}, "b": {"name": "y"}})

    def test_every_shipped_skill_still_loads(self):
        skills = [skill for skill in sorted((REPO / "skills").iterdir()) if (skill / "SKILL.md").is_file()]
        self.assertEqual(len(skills), 3, "the three shipped skills were not found, so nothing below would be checked")
        for skill in skills:
            if (skill / "SKILL.md").is_file():
                with self.subTest(skill=skill.name):
                    self.assertTrue(install_skill.parse_frontmatter((skill / "SKILL.md").read_text(encoding="utf-8")).get("name"))
                    self.assertEqual(install_skill.skill_schema_problems(skill), [])


class RendererLookupTests(unittest.TestCase):
    """deck_check and xlsx_check looked on PATH only and reported 'no renderer' where render_delta found one."""

    def test_every_script_that_renders_uses_the_same_lookup(self):
        import deck_check
        import render_delta
        import xlsx_check
        sources = {module.__name__: inspect.getsource(module.find_soffice) for module in (deck_check, render_delta, xlsx_check, runtime_check)}
        self.assertEqual(len(set(sources.values())), 1, sources.keys())
        self.assertEqual(len({module.WINDOWS_SOFFICE for module in (deck_check, render_delta, xlsx_check, runtime_check)}), 1)
        for module in (deck_check, xlsx_check):
            code = inspect.getsource(module)
            self.assertNotIn('shutil.which("soffice") or shutil.which("libreoffice")\n', code.replace(sources[module.__name__], ""))

    def test_the_default_install_folder_is_found_when_path_has_nothing(self):
        import deck_check
        with mock.patch.object(deck_check.shutil, "which", return_value=None), \
                mock.patch.object(deck_check.os.path, "isfile", side_effect=lambda p: p == deck_check.WINDOWS_SOFFICE[0]):
            self.assertEqual(deck_check.find_soffice(), deck_check.WINDOWS_SOFFICE[0])
        with mock.patch.object(deck_check.shutil, "which", return_value=None), mock.patch.object(deck_check.os.path, "isfile", return_value=False):
            self.assertIsNone(deck_check.find_soffice())


class ContainerPinTests(unittest.TestCase):
    def test_the_base_image_is_pinned_by_digest_and_dependabot_raises_it(self):
        docker = REPO / "Dockerfile"
        if not docker.is_file():
            self.skipTest("installed copy without the Dockerfile")
        lines = [line for line in docker.read_text(encoding="utf-8").splitlines() if line.startswith("FROM ")]
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"^FROM python:3\.\d+-slim@sha256:[0-9a-f]{64}$")
        self.assertIn("package-ecosystem: docker", (REPO / ".github" / "dependabot.yml").read_text(encoding="utf-8"))


class GitTimeoutTests(unittest.TestCase):
    def test_a_hung_git_is_an_error_not_an_empty_repository(self):
        with mock.patch.object(gate_replay.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 1)), \
                self.assertRaises(gate_replay.ReplayError):
            gate_replay.seed_documents(REPO)

    def test_the_probe_stops_instead_of_copying_every_file(self):
        import gate_mutation_probe
        # A folder of its own with a .git entry: the test must not depend on being run from a checkout
        # (revert_proof.py runs it in an extracted copy that has no .git).
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".git").mkdir()
            Path(tmp, "a.txt").write_text("x", encoding="utf-8")
            with mock.patch.object(gate_mutation_probe.subprocess, "run",
                                   side_effect=subprocess.TimeoutExpired("git", 1)), \
                    self.assertRaises(SystemExit):
                gate_mutation_probe.tracked_files(Path(tmp))


if __name__ == "__main__":
    unittest.main()
