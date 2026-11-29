"""Regression tests for the defects found in the full source audit of 2026-11-29 (third pass).

Each class names the defect it pins. Sample secrets are assembled from parts so this file holds no secret-shaped text.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent
DOC_SCRIPTS = REPO / "skills" / "create-proposal-document" / "scripts"
BEST_SCRIPTS = REPO / "skills" / "create-best-proposal" / "scripts"
sys.path.insert(0, str(DOC_SCRIPTS))
sys.path.insert(0, str(BEST_SCRIPTS))
sys.path.insert(0, str(REPO))

import bulk_matrix  # noqa: E402
import check_numbers  # noqa: E402
import ooxml_fixtures as fixtures  # noqa: E402
import quality_gate  # noqa: E402
import sensitive_scan  # noqa: E402

MAIL = "hong.gildong" + "@" + "realcorp-sample.co.kr"
ACCESS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
PRIVATE_KEY = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nabc\n"
REVIEWER = "홍길동"
ROW = '<worksheet><sheetData><row r="1">{}</row></sheetData></worksheet>'
BOOK = '<workbook><sheets><sheet name="{}" sheetId="1"/></sheets></workbook>'
LABEL = '<c r="A1" t="inlineStr"><is><t>{}</t></is></c>'


def run(script, *args, env=None):
    """(exit code, output) of one script. The child is told to use a console that cannot encode Korean unless it sets
    UTF-8 itself, so the output is decoded as UTF-8 with replacement."""
    done = subprocess.run([sys.executable, str(script), *map(str, args)], capture_output=True,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})}, timeout=180)
    return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)

    def ledger(self, value, unit="", label="총액", **more):
        path = self.tmp / "numbers.json"
        path.write_text(json.dumps([{"id": "N1", "label": label, "value": value, "unit": unit, **more}], ensure_ascii=False),
                        encoding="utf-8")
        return path

    def book(self, cells, tab="가격", styles=None, name="book.xlsx"):
        parts = {"xl/workbook.xml": BOOK.format(tab), "xl/worksheets/sheet1.xml": ROW.format(cells)}
        if styles:
            parts["xl/styles.xml"] = styles
        return fixtures.xlsx(self.tmp / name, parts)


class SpreadsheetNumberTests(Workspace):
    """check_numbers.py never read a number cell, so every ledger value of a real price sheet was 'not found'."""

    def check(self, book, ledger):
        with contextlib.redirect_stdout(io.StringIO()):
            return check_numbers.main([str(book), "--numbers", str(ledger)])

    def test_a_number_cell_is_found(self):
        book = self.book(LABEL.format("총액") + '<c r="B1"><v>3700000000</v></c>')
        self.assertEqual(self.check(book, self.ledger(3700000000, "KRW")), 0)

    def test_a_number_cell_with_another_value_still_blocks(self):
        book = self.book(LABEL.format("총액") + '<c r="B1"><v>4000000000</v></c>')
        self.assertEqual(self.check(book, self.ledger(3700000000, "KRW")), 1)

    def test_scientific_notation_and_float_noise_are_read_as_the_number(self):
        book = self.book('<c r="A1" t="n"><v>3.7E9</v></c><c r="B1"><v>0.30000000000000004</v></c>')
        text = dict(quality_gate.extract_labeled_blocks(book))["시트 가격"]
        self.assertEqual(text.split("\n"), ["3700000000", "0.3"])

    def test_a_percent_cell_is_read_as_its_percentage(self):
        styles = ('<styleSheet><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="10"/></cellXfs></styleSheet>')
        book = self.book(LABEL.format("가동률") + '<c r="B1" s="1"><v>0.995</v></c>', styles=styles)
        self.assertEqual(self.check(book, self.ledger(99.5, "%", "가동률")), 0)
        # no "%" is written, so a figure in a price sheet is not read as the wording claim "100%"
        full = self.book('<c r="A1" s="1"><v>1</v></c>', styles=styles, name="full.xlsx")
        self.assertEqual(quality_gate.blocking(quality_gate.run(full, [], set(), "ko", "submission")), [])

    def test_the_label_and_its_value_in_the_next_cell_match_by_label(self):
        book = self.book(LABEL.format("구축비") + '<c r="B1"><v>2500000000</v></c>'
                         '<c r="C1" t="inlineStr"><is><t>유지보수비</t></is></c><c r="D1"><v>1200000000</v></c>')
        self.assertEqual(self.check(book, self.ledger(2500000000, "KRW", "구축비", match_label=True)), 0)
        self.assertEqual(self.check(book, self.ledger(1200000000, "KRW", "구축비", match_label=True)), 1)

    def test_a_boolean_or_error_cell_is_not_a_number(self):
        book = self.book('<c r="A1" t="b"><v>1</v></c><c r="B1" t="e"><v>#REF!</v></c>' + LABEL.replace("A1", "C1").format("내용"))
        self.assertEqual(dict(quality_gate.extract_labeled_blocks(book))["시트 가격"], "내용")

    def test_a_value_only_in_the_tab_name_or_print_header_is_not_in_the_body(self):
        book = self.book(LABEL.format("내용"), tab="2027")
        self.assertEqual(self.check(book, self.ledger(2027, "", "기간")), 1)
        header = fixtures.xlsx(self.tmp / "h.xlsx", {
            "xl/workbook.xml": BOOK.format("가격"),
            "xl/worksheets/sheet1.xml": "<worksheet><sheetData><row r=\"1\">" + LABEL.format("내용")
            + "</row></sheetData><headerFooter><oddHeader>&amp;C2027</oddHeader></headerFooter></worksheet>"})
        self.assertEqual(self.check(header, self.ledger(2027, "", "기간")), 1)

    def test_a_sheet_whose_tab_is_called_name_is_still_a_sheet(self):
        book = self.book(LABEL.format("총액") + '<c r="B1"><v>55</v></c>', tab="이름")
        self.assertEqual(self.check(book, self.ledger(55)), 0)


class BodyDefinitionTests(Workspace):
    """Two lists of 'body' labels disagreed; a deck whose text is all SmartArt was refused as having no body."""

    def blockers(self, path):
        return quality_gate.blocking(quality_gate.run(path, [], set(), "ko", "submission"))

    def test_there_is_one_definition_of_the_printed_body(self):
        self.assertIs(check_numbers.is_printed_body, quality_gate.is_printed_body)
        self.assertFalse(hasattr(check_numbers, "BODY_LABELS"))
        for label, body in (("슬라이드 1", True), ("문단 3", True), ("시트 가격", True), ("도식 1", True), ("도형 1", True),
                            ("탭 이름", False), ("인쇄 머리말·바닥글 (시트 가격)", False), ("노트 1", False), ("차트 1", False),
                            ("레이아웃 1", False), ("문서속성", False)):
            self.assertEqual(check_numbers._is_body(label), body, label)

    def test_smartart_chart_and_drawing_text_count_as_a_body(self):
        smart = fixtures.pptx(self.tmp / "s.pptx", raw={
            "ppt/slides/slide1.xml": "<p:sld><p:graphicFrame/></p:sld>",
            "ppt/diagrams/data1.xml": "<dgm><a:p><a:r><a:t>운영 절차 안내</a:t></a:r></a:p></dgm>"})
        chart = fixtures.pptx(self.tmp / "c.pptx", raw={
            "ppt/slides/slide1.xml": "<p:sld><p:graphicFrame/></p:sld>",
            "ppt/charts/chart1.xml": "<c:chartSpace><c:v>월별 처리량</c:v></c:chartSpace>"})
        drawing = fixtures.xlsx(self.tmp / "d.xlsx", {"xl/drawings/drawing1.xml": "<xdr><a:p><a:r><a:t>운영 절차 안내</a:t></a:r></a:p></xdr>"})
        for path in (smart, chart, drawing):
            self.assertEqual(self.blockers(path), [], path.name)

    def test_a_document_with_no_content_at_all_still_blocks(self):
        empty = fixtures.pptx(self.tmp / "e.pptx", raw={"ppt/slides/slide1.xml": "<p:sld><p:pic/></p:sld>"})
        self.assertTrue(any("[본문 없음]" in item for item in self.blockers(empty)))

    def test_a_part_with_a_dtd_is_not_inspected_as_if_it_were_clean(self):
        deck = fixtures.pptx(self.tmp / "ok.pptx", {"ppt/slides/slide1.xml": "본문 내용"})
        hidden = self.tmp / "dtd.pptx"
        with zipfile.ZipFile(deck) as source, zipfile.ZipFile(hidden, "w") as out:
            for name in source.namelist():
                data = source.read(name)
                if name.endswith("slide1.xml"):
                    data = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "ZETACORP">]><p:sld xmlns:p="p">&a;</p:sld>'
                out.writestr(name, data)
        code, out = run(DOC_SCRIPTS / "quality_gate.py", hidden)
        self.assertEqual(code, 2, out)


class ReviewerNameTests(Workspace):
    """Reviewer names stay in the file after comments are deleted; neither the name check nor the package check saw them."""

    def setUp(self):
        super().setUp()
        self.names = self.tmp / "names.txt"
        self.names.write_text(REVIEWER + "\n", encoding="utf-8")
        self.deck = fixtures.pptx(self.tmp / "a.pptx", {"ppt/slides/slide1.xml": "본문 내용"}, raw={
            "ppt/commentAuthors.xml": f'<p:cmAuthorLst><p:cmAuthor id="0" name="{REVIEWER}" initials="홍"/></p:cmAuthorLst>'})
        self.tracked = fixtures.docx(self.tmp / "t.docx",
                                     f'<w:p><w:ins w:id="1" w:author="{REVIEWER}"><w:r><w:t>본문 내용</w:t></w:r></w:ins></w:p>')
        self.people = fixtures.docx(self.tmp / "p.docx", "<w:p><w:r><w:t>본문 내용</w:t></w:r></w:p>")
        with zipfile.ZipFile(self.people, "a") as z:
            z.writestr("word/people.xml", f'<w15:people xmlns:w15="x"><w15:person w15:author="{REVIEWER}"/></w15:people>')

    def test_the_name_check_reads_comment_authors_tracked_changes_and_the_people_part(self):
        for path in (self.deck, self.tracked, self.people):
            hits = [f for f in quality_gate.run(path, [REVIEWER], set(), "ko", "submission") if "[금지 명칭]" in f]
            self.assertTrue(any("검토자" in f for f in hits), f"{path.name}: {hits}")

    def test_a_name_that_is_not_listed_is_not_reported(self):
        self.assertEqual(quality_gate.blocking(quality_gate.run(self.deck, ["다른이름"], set(), "ko", "submission")), [])

    def test_the_package_check_reports_the_leftover_names(self):
        for path in (self.deck, self.tracked, self.people):
            code, out = run(DOC_SCRIPTS / "package_inspect.py", path)
            self.assertEqual(code, 1, out)
            self.assertIn("이름", out)
            self.assertNotIn(REVIEWER, out.replace("lastModifiedBy", ""))  # the count is reported, not the names

    def test_a_zip_that_is_not_the_document_type_is_not_reported_as_inspected(self):
        fake = self.tmp / "fake.pptx"
        with zipfile.ZipFile(fake, "w") as z:
            z.writestr("hello.txt", "x")
        code, out = run(DOC_SCRIPTS / "package_inspect.py", fake)
        self.assertEqual(code, 2, out)
        self.assertNotIn("검사 완료", out)


class MatrixEncodingTests(Workspace):
    """A requirement matrix saved with a byte-order mark lost its header row: every row was 'page missing'."""

    def setUp(self):
        super().setUp()
        self.doc = self.tmp / "doc.md"
        self.doc.write_text("REQ-001 대응 내용\n", encoding="utf-8")

    def test_a_markdown_matrix_with_a_byte_order_mark(self):
        matrix = self.tmp / "m.md"
        matrix.write_text("| REQ-ID | 요구 | 페이지 |\n|---|---|---|\n| REQ-001 | 보안 | 3 |\n", encoding="utf-8-sig")
        code, out = run(DOC_SCRIPTS / "mapping_check.py", matrix, "--doc", self.doc)
        self.assertEqual(code, 0, out)

    def test_a_json_matrix_and_a_text_document_with_a_byte_order_mark(self):
        matrix = self.tmp / "m.json"
        matrix.write_text('[{"id": "REQ-001", "page": "3"}]', encoding="utf-8-sig")
        self.doc.write_text("REQ-001 대응 내용\n", encoding="utf-8-sig")
        code, out = run(DOC_SCRIPTS / "mapping_check.py", matrix, "--doc", self.doc)
        self.assertEqual(code, 0, out)

    def test_a_missing_page_is_still_reported(self):
        matrix = self.tmp / "m.md"
        matrix.write_text("| REQ-ID | 요구 | 페이지 |\n|---|---|---|\n| REQ-001 | 보안 | |\n", encoding="utf-8-sig")
        code, out = run(DOC_SCRIPTS / "mapping_check.py", matrix, "--doc", self.doc)
        self.assertEqual(code, 1, out)


class ScannerCoverageTests(Workspace):
    """sensitive_scan.py read a fixed list of parts and tags and called everything else clean."""

    def kinds(self, path):
        findings, unscanned = sensitive_scan.scan_file(path, frozenset())
        return [f.kind for f in findings], unscanned

    def test_text_outside_the_slides_and_cells_is_read(self):
        para = f"<a:p><a:r><a:t>{MAIL}</a:t></a:r></a:p>"
        slide = {"ppt/slides/slide1.xml": "본문"}
        link = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" '
                f'Type="x" Target="mailto:{MAIL}" TargetMode="External"/></Relationships>')
        cases = {
            "SmartArt": fixtures.pptx(self.tmp / "1.pptx", slide, raw={"ppt/diagrams/data1.xml": f"<dgm>{para}</dgm>"}),
            "slide master": fixtures.pptx(self.tmp / "2.pptx", {**slide, "ppt/slideMasters/slideMaster1.xml": MAIL}),
            "slide layout": fixtures.pptx(self.tmp / "3.pptx", {**slide, "ppt/slideLayouts/slideLayout1.xml": MAIL}),
            "inline string cell": fixtures.xlsx(self.tmp / "4.xlsx", {"xl/worksheets/sheet1.xml": ROW.format(LABEL.format(MAIL))}),
            "cell comment": fixtures.xlsx(self.tmp / "5.xlsx", {
                "xl/comments1.xml": f"<comments><commentList><comment><text><r><t>{MAIL}</t></r></text></comment></commentList></comments>"}),
            "drawing text box": fixtures.xlsx(self.tmp / "6.xlsx", {"xl/drawings/drawing1.xml": f"<xdr>{para}</xdr>"}),
            "tab name": fixtures.xlsx(self.tmp / "7.xlsx", {"xl/workbook.xml": BOOK.format(MAIL)}),
            "custom property": fixtures.xlsx(self.tmp / "8.xlsx", {
                "docProps/custom.xml": f'<Properties><property name="담당"><lpwstr>{MAIL}</lpwstr></property></Properties>'}),
            "print header": fixtures.xlsx(self.tmp / "9.xlsx", {
                "xl/worksheets/sheet1.xml": f"<worksheet><sheetData/><headerFooter><oddHeader>&amp;C {MAIL}</oddHeader></headerFooter></worksheet>"}),
            "link address": fixtures.pptx(self.tmp / "10.pptx", slide, raw={"ppt/slides/_rels/slide1.xml.rels": link}),
            "alternative text": fixtures.pptx(self.tmp / "11.pptx", raw={
                "ppt/slides/slide1.xml": f'<p:sld><p:pic><p:nvPicPr><p:cNvPr id="2" name="그림" descr="{MAIL}"/></p:nvPicPr></p:pic></p:sld>'}),
            "reviewer name part": fixtures.pptx(self.tmp / "12.pptx", slide, raw={
                "ppt/commentAuthors.xml": f'<p:cmAuthorLst><p:cmAuthor id="0" name="{MAIL}"/></p:cmAuthorLst>'}),
        }
        for where, path in cases.items():
            kinds, unscanned = self.kinds(path)
            self.assertEqual(kinds, ["email"], where)
            self.assertEqual(unscanned, [], where)

    def test_a_text_box_inside_a_paragraph_is_reported_once(self):
        doc = fixtures.docx(self.tmp / "b.docx", "<w:p><w:r><w:pict><w:txbxContent><w:p><w:r><w:t>" + MAIL
                            + "</w:t></w:r></w:p></w:txbxContent></w:pict></w:r></w:p>")
        self.assertEqual(self.kinds(doc)[0], ["email"])

    def test_nested_paragraphs_are_separate_lines(self):
        phone = "010-1234-5678"
        box = "<w:txbxContent><w:p><w:r><w:t>{}</w:t></w:r></w:p></w:txbxContent>"
        # Word writes a text box twice (Choice and Fallback); glued together the two numbers would touch.
        twice = fixtures.docx(self.tmp / "w.docx", "<w:p><w:r><w:pict>" + box.format(phone) + box.format(phone) + "</w:pict></w:r></w:p>")
        self.assertEqual(set(self.kinds(twice)[0]), {"mobile-phone"})
        after_digit = fixtures.docx(self.tmp / "d.docx", "<w:p><w:r><w:pict><w:txbxContent><w:p><w:r><w:t>제5</w:t></w:r></w:p>"
                                    "<w:p><w:r><w:t>" + phone + "</w:t></w:r></w:p></w:txbxContent></w:pict></w:r></w:p>")
        self.assertEqual(self.kinds(after_digit)[0], ["mobile-phone"])
        comment = fixtures.xlsx(self.tmp / "c.xlsx", {"xl/comments1.xml": "<comments><commentList><comment><text><r><t>담당 5</t></r>"
                                                      "<r><t> " + phone + "</t></r></text></comment></commentList></comments>"})
        self.assertEqual(self.kinds(comment)[0], ["mobile-phone"])

    def test_a_number_split_across_runs_is_still_joined(self):
        phone = "010-1234-5678"
        deck = fixtures.pptx(self.tmp / "r.pptx", {"ppt/slides/slide1.xml": phone})  # one run per character
        self.assertEqual(self.kinds(deck)[0], ["mobile-phone"])

    def test_a_clean_generated_deck_stays_clean(self):
        deck = fixtures.submission_pptx(self.tmp / "clean.pptx", "운영 범위와 일정을 설명합니다.")
        self.assertEqual(self.kinds(deck), ([], []))

    def test_a_zip_that_is_not_an_office_package_is_unscanned(self):
        fake = self.tmp / "fake.pptx"
        with zipfile.ZipFile(fake, "w") as z:
            z.writestr("notes.txt", MAIL)
        findings, unscanned = sensitive_scan.scan_file(fake, frozenset())
        self.assertEqual(findings, [])
        self.assertEqual(len(unscanned), 1)

    def test_a_member_that_is_not_read_is_reported(self):
        deck = fixtures.pptx(self.tmp / "m.pptx", {"ppt/slides/slide1.xml": "본문"})
        with zipfile.ZipFile(deck, "a") as z:
            z.writestr("ppt/vbaProject.bin", b"\x00\x01")
            z.writestr("docProps/thumbnail.jpeg", b"\xff\xd8")
        unscanned = self.kinds(deck)[1]
        self.assertEqual(len(unscanned), 1)
        self.assertIn("vbaProject.bin", unscanned[0].reason)
        self.assertNotIn("thumbnail", unscanned[0].reason)

    def test_a_folder_walk_reads_environment_files_keys_logs_and_scripts(self):
        tree = self.tmp / "tree"
        tree.mkdir()
        (tree / ".env").write_text(f"AWS_KEY={ACCESS_KEY}\n", encoding="utf-8")
        (tree / ".env.local").write_text(f"AWS_KEY={ACCESS_KEY}\n", encoding="utf-8")
        (tree / "id_rsa").write_text(PRIVATE_KEY, encoding="utf-8")
        (tree / "server.pem").write_text(PRIVATE_KEY, encoding="utf-8")
        (tree / "deploy.log").write_text(f"key {ACCESS_KEY}\n", encoding="utf-8")
        (tree / "run.ps1").write_text(f"$k='{ACCESS_KEY}'\n", encoding="utf-8")
        (tree / "메모.dat").write_bytes(f"담당 {MAIL}".encode("cp949"))
        (tree / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 32)
        findings, problems, count = sensitive_scan.scan_paths([tree])
        self.assertEqual(sorted(Path(f.path).name for f in findings),
                         [".env", ".env.local", "deploy.log", "id_rsa", "run.ps1", "server.pem", "메모.dat"])
        self.assertEqual(problems, [])
        self.assertEqual(count, 7)  # the image is not text and is not listed

    def test_a_folder_of_binaries_only_reads_nothing_and_says_so_in_the_count(self):
        tree = self.tmp / "bin"
        tree.mkdir()
        (tree / "a.png").write_bytes(b"\x89PNG\x00\x00")
        self.assertEqual(sensitive_scan.scan_paths([tree]), ([], [], 0))


class ConsoleEncodingTests(Workspace):
    """A console in another code page (cp1252) turned --help and Korean reports into UnicodeEncodeError tracebacks."""

    OTHER_CONSOLE = {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}

    def scripts(self):
        tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "*.py"], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60).stdout.split()
        found = [REPO / name for name in tracked] if tracked else sorted(REPO.rglob("*.py"))
        return [p for p in found if p.is_file() and not p.name.startswith("test_") and "__main__" in p.read_text(encoding="utf-8")]

    def test_every_command_line_script_sets_its_console_encoding(self):
        scripts = self.scripts()
        self.assertGreater(len(scripts), 40)
        # hook_guard_bash.py writes a JSON protocol for the host; score_completeness.py at the root only forwards.
        exempt = {"hook_guard_bash.py"}
        missing = [p.relative_to(REPO).as_posix() for p in scripts if p.name not in exempt
                   and "reconfigure" not in p.read_text(encoding="utf-8") and "_utf8_console" not in p.read_text(encoding="utf-8")
                   and "def main" in p.read_text(encoding="utf-8")]
        self.assertEqual(missing, [])

    def test_help_does_not_crash_on_another_code_page(self):
        for script in (REPO / "install_skill.py", DOC_SCRIPTS / "package_inspect.py", DOC_SCRIPTS / "deck_story_check.py",
                       DOC_SCRIPTS / "edit_preservation.py", DOC_SCRIPTS / "plain_language_check.py"):
            code, out = run(script, "--help", env=self.OTHER_CONSOLE)
            self.assertEqual(code, 0, f"{script.name}: {out[-300:]}")
            self.assertNotIn("UnicodeEncodeError", out)

    def test_korean_reports_do_not_crash_on_another_code_page(self):
        deck = fixtures.pptx(self.tmp / "a.pptx", {"ppt/slides/slide1.xml": "본문 내용"})
        code, out = run(DOC_SCRIPTS / "package_inspect.py", deck, env=self.OTHER_CONSOLE)
        self.assertEqual(code, 0, out[-300:])
        rows = self.tmp / "rows.json"
        rows.write_text(json.dumps([{"id": "R1", "item": "보안", "support": "O"}], ensure_ascii=False), encoding="utf-8")
        code, out = run(BEST_SCRIPTS / "bulk_matrix.py", rows, env=self.OTHER_CONSOLE)
        self.assertEqual(code, 0, out[-300:])
        self.assertIn("보안", out)
        folder = self.tmp / "한글폴더"
        folder.mkdir()
        (folder / "메모.txt").write_text("연락처 010-1234-5678\n", encoding="utf-8")
        code, out = run(BEST_SCRIPTS / "sensitive_scan.py", folder, env=self.OTHER_CONSOLE)
        self.assertEqual(code, 1, out[-300:])
        self.assertIn("mobile-phone", out)


class DeckInputTests(Workspace):
    """build_deck.py split a string into letters where it expected a list, and crashed with the --strict exit code on a wrong shape."""

    def build(self, slide):
        spec = self.tmp / "slides.json"
        spec.write_text(json.dumps({"meta": {"title": "t", "bidder": "b"}, "slides": [slide]}, ensure_ascii=False), encoding="utf-8")
        return run(DOC_SCRIPTS / "build_deck.py", spec, "-o", self.tmp / "out.pptx")

    def test_a_string_where_a_list_belongs_is_refused(self):
        base = {"type": "bullets", "title": "T", "lead": "L", "items": ["a"]}
        for slide, field in (({**base, "req_ids": "REQ-001"}, "req_ids"), ({**base, "items": "가나다"}, "items"),
                             ({"type": "zones", "title": "T", "lead": "L", "zones": [{"title": "z", "items": ["a"]}], "legend": "범례"}, "legend"),
                             ({"type": "zones", "title": "T", "lead": "L", "zones": [{"title": "z", "items": "abc"}]}, "items"),
                             ({"type": "process", "title": "T", "lead": "L", "steps": "abc"}, "steps")):
            code, out = self.build(slide)
            self.assertEqual(code, 2, out)
            self.assertIn(field, out)
            self.assertFalse((self.tmp / "out.pptx").exists())

    def test_a_wrong_shape_inside_a_slide_is_an_input_error_and_names_the_slide(self):
        for slide in ({"type": "cards", "title": "T", "lead": "L", "items": ["a"]},
                      {"type": "matrix", "title": "T", "lead": "L", "rows": ["R1"]},
                      {"type": "bullets", "title": "T", "lead": 5, "items": ["a"]},
                      {"type": "gantt", "title": "T", "lead": "L", "months": 3, "tasks": ["a"]}):
            code, out = self.build(slide)
            self.assertEqual(code, 2, out)
            self.assertNotIn("Traceback", out)
            self.assertIn("slide 1", out)

    def test_a_correct_slide_still_builds(self):
        code, out = self.build({"type": "bullets", "title": "T", "lead": "L", "items": ["a", "b"], "req_ids": ["REQ-001"]})
        self.assertEqual(code, 0, out)
        with zipfile.ZipFile(self.tmp / "out.pptx") as z:
            self.assertIn("대응 요구: REQ-001", z.read("ppt/slides/slide1.xml").decode("utf-8"))


class MalformedInputTests(Workspace):
    """Wrong-shaped or hostile JSON ended in a traceback (exit 1, the 'blocked' code) instead of a usage error (exit 2)."""

    def test_a_review_ledger_that_is_not_a_ledger(self):
        for text in ("null", "[]", '"x"', "3", '{"slides": "x"}', '{"slides": [1]}'):
            path = self.tmp / "ledger.json"
            path.write_text(text, encoding="utf-8")
            code, out = run(DOC_SCRIPTS / "review_ledger.py", "check", path)
            self.assertEqual(code, 2, f"{text}: {out}")
            self.assertNotIn("Traceback", out)

    def test_a_deck_that_is_not_a_package_cannot_start_a_review_ledger(self):
        fake = self.tmp / "fake.pptx"
        fake.write_bytes(b"<## DRM header" + b"x" * 64)
        code, out = run(DOC_SCRIPTS / "review_ledger.py", "init", fake, "-o", self.tmp / "ledger.json")
        self.assertEqual(code, 2, out)
        self.assertNotIn("Traceback", out)

    def test_deeply_nested_json_is_a_usage_error(self):
        deep = self.tmp / "deep.json"
        # deep enough for every interpreter: 3.12 on Linux parses 5,000 levels without complaint
        deep.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        text = self.tmp / "x.md"
        text.write_text("내용\n", encoding="utf-8")
        for script, args in ((DOC_SCRIPTS / "build_deck.py", [deep, "-o", self.tmp / "o.pptx"]),
                             (DOC_SCRIPTS / "deck_story_check.py", [deep]),
                             (DOC_SCRIPTS / "mapping_check.py", [deep, "--doc", text]),
                             (DOC_SCRIPTS / "plan_coverage.py", [deep, text, text]),
                             (DOC_SCRIPTS / "review_ledger.py", ["check", deep]),
                             (BEST_SCRIPTS / "build_audit_from_meta.py", [deep]),
                             (BEST_SCRIPTS / "bulk_matrix.py", [deep]),
                             (BEST_SCRIPTS / "task_contract.py", ["validate", deep]),
                             (BEST_SCRIPTS / "retry_guard.py", [deep]),
                             (BEST_SCRIPTS / "evidence_chain.py", ["verify", deep])):
            code, out = run(script, *args)
            self.assertEqual(code, 2, f"{script.name}: {out[-200:]}")
            self.assertNotIn("Traceback", out, script.name)


class ReviewRunnerTests(Workspace):
    """references/architecture-review-runner.py took no arguments: `--help` replaced two tracked reports and wrote
    the local folder path into them."""

    RUNNER = REPO / "references" / "architecture-review-runner.py"

    def test_help_writes_nothing(self):
        reports = [REPO / "references" / "architecture-review-10x.json", REPO / "references" / "architecture-review-10x.md"]
        before = [p.read_bytes() for p in reports]
        code, out = run(self.RUNNER, "--help")
        self.assertEqual(code, 0, out)
        self.assertIn("--output-dir", out)
        self.assertEqual([p.read_bytes() for p in reports], before)

    def test_a_report_never_holds_the_local_path(self):
        code, out = run(self.RUNNER, "--output-dir", self.tmp / "out")
        self.assertEqual(code, 0, out[-300:])
        data = json.loads((self.tmp / "out" / "architecture-review-10x.json").read_text(encoding="utf-8"))
        self.assertEqual(data["meta"]["root"], "<repo root>")
        for name in ("architecture-review-10x.json", "architecture-review-10x.md"):
            text = (self.tmp / "out" / name).read_text(encoding="utf-8")
            self.assertNotIn(str(REPO), text)
            self.assertNotIn(REPO.as_posix(), text)
            self.assertNotIn(json.dumps(str(REPO))[1:-1], text)


class MatrixInputTests(Workspace):
    """bulk_matrix.py read the digit 0 as 'supported' and refused a CSV saved by Excel on Korean Windows."""

    def test_zero_is_not_supported(self):
        with self.assertRaises(ValueError):
            bulk_matrix.normalize_support("0", "R1")
        self.assertEqual(bulk_matrix.normalize_support("O", "R1"), "O")
        self.assertEqual(bulk_matrix.normalize_support("o", "R1"), "O")

    def test_a_csv_in_the_korean_code_page_is_read(self):
        path = self.tmp / "rows.csv"
        path.write_bytes("id,item,support\nR1,보안,O\n".encode("cp949"))
        rows = bulk_matrix.load_rows(path)
        self.assertEqual(rows[0]["item"], "보안")

    def test_json_that_is_not_utf8_is_still_refused(self):
        path = self.tmp / "rows.json"
        path.write_bytes('[{"id": "R1", "item": "보안"}]'.encode("cp949"))
        with self.assertRaises(ValueError):
            bulk_matrix.load_rows(path)


if __name__ == "__main__":
    unittest.main()
