#!/usr/bin/env python3
"""slides.json → proposal PPTX generator (deterministic implementation of visual-style.md).

Usage:
    python3 build_deck.py slides.json -o 제안서.pptx [--template 사내양식.pptx] [--strict]

Draw a fixed slide structure (header breadcrumb → title → lead → body → caption/source/REQ-ID → footer) with fixed coordinates and tokens rather than reinventing layouts, colors, and fonts each run. Role names (HEADER/TITLE/LEAD/BODY/CAPTION/REQID/FOOTER) let deck_check.py verify leads and REQ-IDs.

slides.json schema summary (details: references/deck-production.md):
  {"meta": {"title","subtitle","buyer","bidder","date","doc_name","page_limit","palette":{...},"font","theme":"standard|editorial"},
   "slides": [ {"type": "cover|toc|section|matrix|table|process|zones|gantt|staff|cards|bullets|scoreboard|triage|weights|closing",
                "breadcrumb","title","lead","caption","source","req_ids":[...],"notes","status_tag", ...} ]}

Exit codes: 0=generated, 1=--strict violation (such as a body slide without a lead), 2=input error.
"""
from __future__ import annotations

import argparse
import json
import math
import unicodedata
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import deck_profiles

try:
    import color_contrast
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Emu, Pt
    from lxml import etree
except ImportError:  # pragma: no cover
    print("python-pptx가 필요합니다: pip install python-pptx", file=sys.stderr)
    raise SystemExit(2)

# ---- Tokens (matching visual-style.md §0 fallback tokens) ----
DEFAULT_PALETTE = {
    "primary": "1F3864", "tint1": "8FAADC", "tint2": "D6E0F0", "tint3": "EDF1F8",
    "text": "202020", "muted": "595959", "warn": "C00000", "ok": "1F7A3D", "white": "FFFFFF",
    "side_b": "A5471F",   # second side of scoreboard / triage / weights; dark enough for white text (color_contrast)
    "bg": "FFFFFF",       # slide background
}
# Optional look (meta.theme). "standard" is the default and changes nothing. "editorial" is for briefings and comparisons
# (see references/editorial-deck-design.md); a buyer-prescribed template or palette always overrides it. The fonts are named,
# not bundled: without them PowerPoint substitutes others, so share a PDF or set meta.font / meta.title_font.
THEMES = {
    "standard": {},
    "editorial": {
        "palette": {"primary": "0E1830", "tint1": "D2B67E", "tint2": "E9E4D9", "tint3": "F3EEE3", "text": "14181F",
                    "muted": "4B5563", "warn": "B4532F", "ok": "2F7D5B", "side_b": "A5471F", "bg": "FAF8F4"},
        "font": "Noto Sans KR", "title_font": "Noto Serif KR SemiBold", "lead_font": "Noto Sans KR Light",
    },
}
DEFAULT_FONT = "맑은 고딕"
# Define specifications only in deck_profiles.py so generator and checker read the same values
# and cannot disagree on whether output passes.
_DEFAULT_SPEC = deck_profiles.get(deck_profiles.DEFAULT_PROFILE)
SIZE = _DEFAULT_SPEC["sizes"]                      # Backward compatibility: default profile sizes.
LEAD_MAX_CHARS = _DEFAULT_SPEC["lead_max_chars"]   # writing-style.md: lead within 60 characters.
MATRIX_ROWS_PER_SLIDE = _DEFAULT_SPEC["matrix_rows_per_slide"]

# Fixed 16:9 (13.333in × 7.5in) grid; coordinates in EMU.
IN = 914400
W, H = int(13.333 * IN), int(7.5 * IN)
M = int(0.5 * IN)                     # Left and right margins.
HEADER_Y, HEADER_H = int(0.25 * IN), int(0.3 * IN)
TITLE_Y, TITLE_H = int(0.6 * IN), int(0.55 * IN)
LEAD_Y, LEAD_H = int(1.2 * IN), int(0.65 * IN)
BODY_Y = int(1.95 * IN)
CAPTION_Y, CAPTION_H = int(6.55 * IN), int(0.35 * IN)
FOOTER_Y, FOOTER_H = int(6.95 * IN), int(0.3 * IN)
BODY_H = CAPTION_Y - BODY_Y - int(0.1 * IN)
BODY_W = W - 2 * M

# Fields that must be arrays. A string here was iterated letter by letter: "REQ-001" became "R, E, Q, -, 0, 0, 1"
# on the slide, and the build still reported success.
LIST_FIELDS = ("req_ids", "items", "rows", "columns", "steps", "zones", "tasks", "people", "segments", "legend",
               "month_labels", "keys")
NESTED_LIST_FIELDS = ("items", "milestones", "req_ids")
BODY_TYPES = {"matrix", "table", "process", "zones", "gantt", "staff", "cards", "bullets", "scoreboard", "triage", "weights"}
ALL_TYPES = BODY_TYPES | {"cover", "toc", "section", "closing"}


def rgb(hex6: str) -> RGBColor:
    return RGBColor.from_string(hex6.lstrip("#").upper())


def _estimated_text_width(text: str, size: float) -> int:
    # shortcut: glyph widths are approximate, check final renders for custom fonts.
    units = max((sum(1 if unicodedata.east_asian_width(c) in "WF" else 0.6 for c in line)
                 for line in text.splitlines()), default=0)
    return int((units * size / 72 + 0.2) * IN)


class DeckBuilder:
    def __init__(self, spec: dict, template: Path | None, strict: bool,
                 profile: str | None = None):
        self.spec = spec
        self.template = template
        self.meta = spec.get("meta", {})
        if not isinstance(self.meta, dict):
            raise ValueError("meta must be an object")
        if self.meta.get("palette") is not None and not isinstance(self.meta["palette"], dict):
            raise ValueError("meta.palette must be an object")
        # Priority: CLI --profile > meta.output_profile > default detailed evaluation profile.
        self.profile = profile or self.meta.get("output_profile") or deck_profiles.DEFAULT_PROFILE
        # Buyer specifications (meta.output_spec) override profile defaults. The checker uses the same
        # resolver to keep generation and validation aligned; reject unknown values before generation.
        self.output_spec = deck_profiles.resolve_output_spec(self.meta.get("output_spec"), self.profile)
        legacy_limit = self.meta.get("page_limit")
        spec_limit = self.output_spec.get("page_limit")
        if legacy_limit is not None and spec_limit is not None and int(legacy_limit) != spec_limit:
            raise ValueError(f"meta.page_limit {legacy_limit} ≠ output_spec.page_limit {spec_limit} "
                             "— 공고 원문 값 하나로 맞춘다")
        self.page_limit = spec_limit if spec_limit is not None else legacy_limit
        self.style = deck_profiles.effective_style(self.profile, self.output_spec)
        self.size = self.style["sizes"]
        self.theme = self.meta.get("theme") or "standard"
        if self.theme not in THEMES:
            raise ValueError(f"meta.theme은 {sorted(THEMES)} 중 하나여야 한다 (현재 {self.theme!r})")
        look = THEMES[self.theme]
        self.editorial = self.theme == "editorial"
        self.pal = {**DEFAULT_PALETTE, **look.get("palette", {}), **{k: str(v).lstrip("#").upper()
                                                                    for k, v in (self.meta.get("palette") or {}).items()}}
        if self.meta.get("palette"):
            # A palette that is not valid hex would crash later with an obscure error; a low-contrast one is legible on
            # screen but fails the checker. palette_from_image.py derives palettes that pass (and checks any palette).
            import palette_from_image
            problems = palette_from_image.check_palette(self.pal)
            if any("not a 6-digit hex" in problem for problem in problems):
                raise ValueError("meta.palette: " + "; ".join(problems))
            self._palette_warnings = [f"meta.palette 색상 대비: {problem}" for problem in problems]
        else:
            self._palette_warnings = []
        self.font = self.meta.get("font") or look.get("font") or DEFAULT_FONT
        self.title_font = self.meta.get("title_font") or look.get("title_font") or self.font
        self.lead_font = look.get("lead_font") or self.font
        self.strict = strict
        self.violations: list[str] = []
        self.warnings: list[str] = []
        self.warnings.extend(self._palette_warnings)
        self.page = 0
        # (slides.json matrix specification, actual table row count) for loss detection.
        self.matrix_rows: list[tuple[dict, int]] = []
        if template:
            self.prs = Presentation(str(template))
            self.warnings.append(f"사용자 템플릿 사용: {template.name} — 마스터 배경·로고는 템플릿 것을 따른다")
            if abs(int(self.prs.slide_width) - W) > IN // 10 or abs(int(self.prs.slide_height) - H) > IN // 10:
                raise ValueError("템플릿은 16:9(13.333in×7.5in)여야 한다 — 다른 비율은 좌표 그리드와 맞지 않는다")
            # Reject templates containing slides; otherwise previous customer names and amounts remain
            # in the final deck (confidentiality leak), and counters count only new pages, invalidating limits.
            if len(self.prs.slides._sldIdLst) > 0:
                raise ValueError(
                    f"템플릿에 슬라이드 {len(self.prs.slides._sldIdLst)}장이 이미 있다 — "
                    "이전 제안서 내용이 그대로 남는다. 마스터·레이아웃만 있는 빈 템플릿을 쓰거나 "
                    "기존 장표를 삭제한 사본을 지정한다")
        else:
            self.prs = Presentation()
            self.prs.slide_width, self.prs.slide_height = Emu(W), Emu(H)
        self.blank = self._blank_layout()

    def _font(self, run, name: str | None = None) -> None:
        """Set the Latin, East Asian and complex-script typeface: Korean text otherwise falls back to the theme font."""
        face = name or self.font
        run.font.name = face
        r_pr = run._r.get_or_add_rPr()
        for tag in ("a:ea", "a:cs"):
            for old in r_pr.findall(qn(tag)):
                r_pr.remove(old)
        ea, cs = etree.Element(qn("a:ea")), etree.Element(qn("a:cs"))
        ea.set("typeface", face)
        cs.set("typeface", face)
        latin = r_pr.find(qn("a:latin"))
        latin.addnext(ea)
        ea.addnext(cs)

    def _cell_border(self, cell, color: str, width: int, sides=("b",)) -> None:
        tc_pr = cell._tc.get_or_add_tcPr()
        for side in ("l", "r", "t", "b"):
            tag = qn("a:ln" + side.upper())
            for old in tc_pr.findall(tag):
                tc_pr.remove(old)
            line = etree.SubElement(tc_pr, tag)
            if side in sides:
                line.set("w", str(width))
                fill = etree.SubElement(line, qn("a:solidFill"))
                etree.SubElement(fill, qn("a:srgbClr")).set("val", color)
            else:
                line.set("w", "0")
                etree.SubElement(line, qn("a:noFill"))
        for tag in ("a:solidFill", "a:noFill"):    # schema order: borders first, fill last
            for el in tc_pr.findall(qn(tag)):
                tc_pr.remove(el)
                tc_pr.append(el)

    # ---- Basic shape helpers ----
    def _blank_layout(self):
        for layout in self.prs.slide_layouts:
            if layout.name.lower() in {"blank", "빈 화면", "빈화면"}:
                return layout
        return self.prs.slide_layouts[len(self.prs.slide_layouts) - 1]

    def _text(self, slide, name, x, y, w, h, text, size, *, bold=False, color=None,
              align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, fill=None, wrap=True, font=None):
        box = slide.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
        box.name = name
        if fill:
            box.fill.solid()
            box.fill.fore_color.rgb = rgb(fill)
        tf = box.text_frame
        tf.word_wrap = wrap
        tf.auto_size = MSO_AUTO_SIZE.NONE  # Disable renderer auto-shrinking to keep box height fixed.
        tf.vertical_anchor = anchor
        for attr in ("margin_left", "margin_right"):
            setattr(tf, attr, Emu(int(0.05 * IN)))
        tf.margin_top = tf.margin_bottom = Emu(int(0.03 * IN))
        lines = text if isinstance(text, list) else [text]
        for i, line in enumerate(lines):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            r = p.add_run()
            r.text = str(line)
            self._font(r, font)
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.color.rgb = rgb(color or self.pal["text"])
        return box

    def _rect(self, slide, name, x, y, w, h, fill, *, line=None, shape=MSO_SHAPE.RECTANGLE):
        s = slide.shapes.add_shape(shape, Emu(x), Emu(y), Emu(w), Emu(h))
        s.name = name
        s.fill.solid()
        s.fill.fore_color.rgb = rgb(fill)
        if line:
            s.line.color.rgb = rgb(line)
            s.line.width = Pt(0.75)
        else:
            s.line.fill.background()
        s.shadow.inherit = False
        if self.editorial:    # no theme-style shadow or outline reference: flat shapes
            style = s._element.find(qn("p:style"))
            if style is not None:
                s._element.remove(style)
        return s

    def _shape_text(self, shape, text, size, *, bold=False, color=None, align=PP_ALIGN.CENTER):
        tf = shape.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        lines = text if isinstance(text, list) else [text]
        for i, line in enumerate(lines):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            r = p.add_run()
            r.text = str(line)
            self._font(r)
            r.font.size = Pt(size)
            r.font.bold = bold if i == 0 else False
            r.font.color.rgb = rgb(color or self.pal["text"])

    def _table(self, slide, name, x, y, w, h, columns, rows, *, col_widths=None,
               size=None, align_right_cols=()):
        if not isinstance(columns, list) or not columns:
            raise ValueError(f"{name}: columns는 비어 있지 않은 배열이어야 한다")
        if not isinstance(rows, list) or any(not isinstance(row, list) or len(row) != len(columns)
                                            for row in rows):
            raise ValueError(f"{name}: 모든 행의 셀 수는 columns {len(columns)}개와 같아야 한다 — 데이터 유실 방지")
        try:
            if col_widths is not None and (not isinstance(col_widths, list)
                    or len(col_widths) != len(columns)
                    or any(isinstance(v, bool) or not isinstance(v, (int, float))
                           or not math.isfinite(v) or v <= 0 for v in col_widths)):
                raise ValueError(f"{name}: col_widths는 열 수와 같은 길이의 양수 배열이어야 한다")
        except OverflowError as exc:
            raise ValueError(f"{name}: col_widths 값이 너무 크다") from exc
        if not isinstance(align_right_cols, (list, tuple)) or any(isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < len(columns)
               for v in align_right_cols):
            raise ValueError(f"{name}: right_cols는 범위 안의 열 번호(0부터)여야 한다")
        size = self.size["table"] if size is None else size
        n_rows, n_cols = len(rows) + 1, len(columns)
        gt = slide.shapes.add_table(n_rows, n_cols, Emu(x), Emu(y), Emu(w), Emu(h))
        gt.name = name
        table = gt.table
        if col_widths:
            scale = max(col_widths)
            scaled = [cw / scale for cw in col_widths]
            total = sum(scaled)
            for i, cw in enumerate(scaled):
                table.columns[i].width = Emu(int(w * cw / total))
        row_h = int(h / n_rows)
        for r in range(n_rows):
            table.rows[r].height = Emu(row_h)
        for c, col in enumerate(columns):
            cell = table.cell(0, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(self.pal["bg"] if self.editorial else self.pal["primary"])
            self._cell(cell, col, size, bold=True, color=self.pal["text"] if self.editorial else self.pal["white"],
                       align=PP_ALIGN.LEFT if self.editorial else PP_ALIGN.CENTER)
            if self.editorial:
                self._cell_border(cell, self.pal["primary"], 12700)
        for r, row in enumerate(rows, 1):
            for c in range(n_cols):
                cell = table.cell(r, c)
                cell.fill.solid()
                cell.fill.fore_color.rgb = rgb(self.pal["bg"] if self.editorial
                                               else self.pal["tint3"] if r % 2 == 0 else self.pal["white"])
                if self.editorial:
                    self._cell_border(cell, self.pal["tint2"], 9525)
                val = row[c]
                align = PP_ALIGN.RIGHT if c in align_right_cols else PP_ALIGN.LEFT
                self._cell(cell, val, size, align=align)
        return gt

    def _cell(self, cell, text, size, *, bold=False, color=None, align=PP_ALIGN.LEFT):
        cell.margin_left = cell.margin_right = Emu(int(0.05 * IN))
        cell.margin_top = cell.margin_bottom = Emu(int(0.02 * IN))
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf = cell.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.alignment = align
        r = p.add_run()
        r.text = "" if text is None else str(text)
        self._font(r)
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.color.rgb = rgb(color or self.pal["text"])

    # ---- Shared frame ----
    def _frame(self, s: dict):
        """Header → title → lead → body supplied by caller → caption/REQ-ID → footer."""
        slide = self.prs.slides.add_slide(self.blank)
        self.page += 1
        doc = self.meta.get("doc_name") or self.meta.get("title") or ""
        crumb = s.get("breadcrumb", "")
        self._text(slide, "HEADER", M, HEADER_Y, BODY_W - int(2.2 * IN), HEADER_H,
                   f"{doc}  |  {crumb}" if crumb else doc, self.size["header"], color=self.pal["muted"])
        if s.get("status_tag"):  # Type C: upper-right item number and status.
            self._text(slide, "STATUS", W - M - int(2.2 * IN), HEADER_Y, int(2.2 * IN), HEADER_H,
                       s["status_tag"], self.size["header"], bold=True, color=self.pal["primary"],
                       align=PP_ALIGN.RIGHT)
        self._text(slide, "TITLE", M, TITLE_Y, BODY_W, TITLE_H, s.get("title", ""), self.size["title"],
                   bold=not self.editorial, color=self.pal["text"] if self.editorial else self.pal["primary"],
                   anchor=MSO_ANCHOR.MIDDLE, font=self.title_font)
        if not self.editorial:
            self._rect(slide, "TITLE_RULE", M, TITLE_Y + TITLE_H, BODY_W, int(0.02 * IN), self.pal["primary"])
        lead = s.get("lead", "")
        if not lead and s.get("type") in BODY_TYPES:
            self.violations.append(f"슬라이드 {self.page} '{s.get('title', '')}': 리드문 없음")
        if lead and len(lead) > self.style['lead_max_chars']:
            self.warnings.append(f"슬라이드 {self.page}: 리드문 {len(lead)}자 (권장 ≤{self.style['lead_max_chars']})")
        self._text(slide, "LEAD", M, LEAD_Y, BODY_W, LEAD_H, lead, self.size["lead"], bold=not self.editorial,
                   color=self.pal["muted"] if self.editorial else None, anchor=MSO_ANCHOR.MIDDLE, font=self.lead_font)
        cap_parts = []
        if s.get("caption"):
            cap_parts.append(s["caption"])
        if s.get("source"):
            cap_parts.append(f"출처: {s['source']}")
        req = s.get("req_ids") or []
        req_text = ("대응 요구: " + ", ".join(map(str, req))) if req else ""
        req_width = max(int(3.2 * IN), _estimated_text_width(req_text, self.size["caption"]))
        if req_width > BODY_W - IN or "\n" in req_text or "\r" in req_text:
            self.violations.append(f"슬라이드 {self.page}: 하단 요구 ID가 한 줄 영역을 넘는다 — 대응표로 분리한다")
        req_width = min(req_width, BODY_W - IN)
        caption = "  ·  ".join(cap_parts)
        caption_width = _estimated_text_width(caption, self.size["caption"])
        if caption_width > BODY_W - req_width:
            if req_width > int(3.2 * IN) and caption_width <= BODY_W - int(3.2 * IN):
                self.violations.append(f"슬라이드 {self.page}: 요구 ID 확대로 하단 캡션 영역이 부족하다 — 출처를 간결화하거나 장표를 분리한다")
            else:
                self.warnings.append(f"슬라이드 {self.page}: 하단 캡션 줄바꿈 가능 — 렌더에서 푸터와 겹침을 확인한다")
        self._text(slide, "CAPTION", M, CAPTION_Y, BODY_W - req_width, CAPTION_H,
                   caption, self.size["caption"], color=self.pal["muted"])
        self._text(slide, "REQID", W - M - req_width, CAPTION_Y, req_width, CAPTION_H,
                   req_text, self.size["caption"],
                   color=self.pal["muted"], align=PP_ALIGN.RIGHT)
        if not req and s.get("type") in BODY_TYPES and self.meta.get("require_req_ids", True):
            self.warnings.append(f"슬라이드 {self.page} '{s.get('title', '')}': REQ-ID 없음 (공공·금융 A/B 유형은 필수)")
        bidder = self.meta.get("bidder", "")
        self._text(slide, "FOOTER", M, FOOTER_Y, BODY_W - int(1.0 * IN), FOOTER_H, bidder,
                   self.size["footer"], color=self.pal["muted"])
        self._text(slide, "PAGENO", W - M - int(1.0 * IN), FOOTER_Y, int(1.0 * IN), FOOTER_H,
                   str(self.page), self.size["footer"], color=self.pal["muted"], align=PP_ALIGN.RIGHT)
        return slide

    # ---- Slide types ----
    def cover(self, s):
        slide = self.prs.slides.add_slide(self.blank)
        self.page += 1
        self._rect(slide, "COVER_BAND", 0, int(2.3 * IN), W, int(2.6 * IN), self.pal["primary"])
        self._text(slide, "TITLE", M, int(2.5 * IN), BODY_W, int(1.3 * IN),
                   s.get("title") or self.meta.get("title", ""), self.size["cover_title"], bold=True,
                   color=self.pal["white"], anchor=MSO_ANCHOR.MIDDLE)
        self._text(slide, "SUBTITLE", M, int(3.8 * IN), BODY_W, int(0.9 * IN),
                   s.get("subtitle") or self.meta.get("subtitle", ""), self.size["cover_sub"],
                   color=self.pal["white"], anchor=MSO_ANCHOR.MIDDLE)
        lines = [f"제출: {self.meta.get('buyer', '')}", f"제안: {self.meta.get('bidder', '')}",
                 self.meta.get("date", "")]
        self._text(slide, "COVER_META", M, int(5.4 * IN), BODY_W, int(1.2 * IN),
                   [line for line in lines if line.strip(": ")], self.size["body"], color=self.pal["muted"])
        return slide

    def toc(self, s):
        slide = self._frame({**s, "type": "toc", "title": s.get("title", "목차"), "lead": s.get("lead", "")})
        items = s.get("items", [])
        half = math.ceil(len(items) / 2)
        for col, chunk in enumerate((items[:half], items[half:])):
            if not chunk:
                continue
            x = M + col * (BODY_W // 2 + int(0.2 * IN))
            self._text(slide, f"BODY_TOC{col}", x, BODY_Y, BODY_W // 2 - int(0.2 * IN), BODY_H,
                       [str(i) for i in chunk], self.size["body"] + 1)
        return slide

    def section(self, s):
        slide = self.prs.slides.add_slide(self.blank)
        self.page += 1
        self._rect(slide, "SECTION_BAND", 0, 0, int(0.35 * IN), H, self.pal["primary"])
        self._text(slide, "SECTION_NO", M + int(0.3 * IN), int(2.4 * IN), BODY_W, int(0.8 * IN),
                   s.get("no", ""), self.size["section"], bold=True, color=self.pal["primary"])
        self._text(slide, "TITLE", M + int(0.3 * IN), int(3.2 * IN), BODY_W, int(1.0 * IN),
                   s.get("title", ""), self.size["section"], bold=True, color=self.pal["primary"])
        if s.get("items"):
            self._text(slide, "SECTION_ITEMS", M + int(0.3 * IN), int(4.3 * IN), BODY_W, int(2.2 * IN),
                       [f"{i}" for i in s["items"]], self.size["body"], color=self.pal["muted"])
        return slide

    def table(self, s):
        slide = self._frame(s)
        columns, rows = s.get("columns", []), s.get("rows", [])
        if not isinstance(columns, list) or not columns:
            raise ValueError("table: columns는 비어 있지 않은 배열이어야 한다")
        if not columns or not rows:
            self.violations.append(f"슬라이드 {self.page}: table에 columns/rows 없음")
            return slide
        h = min(BODY_H, int((len(rows) + 1) * 0.38 * IN))
        self._table(slide, "BODY_TABLE", M, BODY_Y, BODY_W, h, columns, rows,
                    col_widths=s.get("col_widths"), align_right_cols=s.get("right_cols", []))
        if len(rows) > self.style["table_rows_max"]:
            self.warnings.append(f"슬라이드 {self.page}: 표 {len(rows)}행 — 분할 권장(visual-style §4)")
        return slide

    def matrix(self, s):
        """Requirements response matrix: split large rows automatically, repeat headers, and mark '(계속)'."""
        rows = s.get("rows", [])
        columns = s.get("columns") or ["ID", "제안요건", "수용여부", "제안내용/응답위치", "비고"]
        keys = s.get("keys") or ["id", "text", "support", "response_loc", "note"]
        per_raw = s.get("rows_per_slide")
        if per_raw is None or per_raw == "":
            per = self.style["matrix_rows_per_slide"]
        else:
            # Zero, negative, or string values discard entire rows; raise input errors instead.
            if isinstance(per_raw, bool) or not isinstance(per_raw, int) or per_raw < 1:
                raise ValueError(f"matrix.rows_per_slide must be a positive integer (got {per_raw!r})")
            per = per_raw
        if per > self.style["table_rows_max"]:
            # Remove the asymmetry where generation passed and only the checker warned.
            self.warnings.append(
                f"조견표 rows_per_slide={per} > {self.style['label']} 표 한계 "
                f"{self.style['table_rows_max']}행 — deck_check도 경고한다. 분할을 늘린다")
        chunks = [rows[i:i + per] for i in range(0, len(rows), per)] or [[]]
        self.matrix_rows.append((s, sum(len(c) for c in chunks)))
        row_ids = [r.get("id", "") for r in rows]
        explicit = s.get("req_ids") or []
        per_row_scope = (bool(row_ids) and all(isinstance(r, str) and r.strip() for r in row_ids)
                         and len(set(row_ids)) == len(row_ids) and explicit == row_ids)
        for i, chunk in enumerate(chunks):
            title = s.get("title", "요구사항 대응표(조견표)") + (f" (계속 {i + 1}/{len(chunks)})" if len(chunks) > 1 and i else
                                                          (f" (1/{len(chunks)})" if len(chunks) > 1 else ""))
            sub = {**s, "title": title,
                   "req_ids": ([r.get("id", "") for r in chunk]
                               if per_row_scope or not explicit else explicit)}
            slide = self._frame(sub)
            data = [[r.get(k, "") for k in keys] for r in chunk]
            h = min(BODY_H, int((len(data) + 1) * 0.36 * IN))
            self._table(slide, "BODY_MATRIX", M, BODY_Y, BODY_W, h, columns, data,
                        col_widths=s.get("col_widths") or [1, 5, 1.3, 4, 2.5])
        return None

    def process(self, s):
        """Phased process: horizontal chevrons/boxes plus phase descriptions."""
        slide = self._frame(s)
        steps = s.get("steps", [])
        if not steps:
            self.violations.append(f"슬라이드 {self.page}: process에 steps 없음")
            return slide
        n = len(steps)
        gap = int(0.12 * IN)
        bw = int((BODY_W - gap * (n - 1)) / n)
        top_h = int(0.9 * IN)
        for i, st in enumerate(steps):
            x = M + i * (bw + gap)
            box = self._rect(slide, f"BODY_STEP{i + 1}", x, BODY_Y, bw, top_h,
                             self.pal["primary"] if i == 0 else self.pal["tint1"], shape=MSO_SHAPE.CHEVRON if n <= 6 else MSO_SHAPE.RECTANGLE)
            self._shape_text(box, [f"{i + 1}. {st.get('title', '')}"], self.size["body"], bold=True,
                             color=self.pal["white"] if i == 0 else self.pal["text"])
            desc = st.get("desc", [])
            desc_h = min(BODY_H - top_h - int(0.15 * IN), int(2.6 * IN))
            self._text(slide, f"BODY_STEPDESC{i + 1}", x, BODY_Y + top_h + int(0.15 * IN), bw, desc_h,
                       [f"• {d}" for d in (desc if isinstance(desc, list) else [desc])], self.size["body"] - 1,
                       fill=self.pal["tint3"])
        return slide

    def zones(self, s):
        """Architecture: stacked zone boxes containing component cards, including a legend."""
        slide = self._frame(s)
        zones = s.get("zones", [])
        if not zones:
            self.violations.append(f"슬라이드 {self.page}: zones 없음")
            return slide
        legend_h = int(0.35 * IN) if s.get("legend") else 0
        gap = int(0.1 * IN)
        zh = int((BODY_H - legend_h - gap * (len(zones) - 1)) / len(zones))
        label_w = int(1.6 * IN)
        for zi, z in enumerate(zones):
            y = BODY_Y + zi * (zh + gap)
            self._rect(slide, f"BODY_ZONE{zi + 1}", M, y, BODY_W, zh, self.pal["tint3"], line=self.pal["tint1"])
            lab = self._rect(slide, f"BODY_ZONELABEL{zi + 1}", M, y, label_w, zh, self.pal["primary"])
            self._shape_text(lab, [z.get("title", "")], self.size["body"], bold=True, color=self.pal["white"])
            items = z.get("items", [])
            if items:
                iw = int((BODY_W - label_w - gap * (len(items) + 1)) / len(items))
                ih = zh - 2 * gap
                for ii, it in enumerate(items):
                    x = M + label_w + gap + ii * (iw + gap)
                    card = self._rect(slide, f"BODY_Z{zi + 1}I{ii + 1}", x, y + gap, iw, ih, self.pal["white"],
                                      line=self.pal["tint1"], shape=MSO_SHAPE.ROUNDED_RECTANGLE)
                    if isinstance(it, dict):
                        self._shape_text(card, [it.get("title", "")] + [str(d) for d in it.get("desc", [])],
                                         self.size["body"] - 1, bold=True)
                    else:
                        self._shape_text(card, [str(it)], self.size["body"] - 1, bold=True)
        if s.get("legend"):
            self._text(slide, "BODY_LEGEND", M, BODY_Y + BODY_H - legend_h, BODY_W, legend_h,
                       # Legends are diagram content subject to inspection; draw at or above the body minimum.
                       "범례: " + "  ·  ".join(s["legend"]), self.size["table"] - 1,
                       color=self.pal["muted"])
        return slide

    def gantt(self, s):
        """Schedule Gantt: monthly columns, phase rows, and ◆ milestones."""
        slide = self._frame(s)
        months = int(s.get("months") or 0)
        tasks = s.get("tasks", [])
        if not months or not tasks:
            self.violations.append(f"슬라이드 {self.page}: gantt에 months/tasks 없음")
            return slide
        label_w = int(2.6 * IN)
        grid_x = M + label_w
        grid_w = BODY_W - label_w
        head_h = int(0.35 * IN)
        row_h = min(int(0.42 * IN), int((BODY_H - head_h) / len(tasks)))
        mw = grid_w / months
        labels = s.get("month_labels") or [f"M{i + 1}" for i in range(months)]
        for mi in range(months):
            x = int(grid_x + mi * mw)
            hdr = self._rect(slide, f"BODY_GM{mi + 1}", x, BODY_Y, int(mw), head_h,
                             self.pal["primary"], line=self.pal["white"])
            self._shape_text(hdr, [labels[mi] if mi < len(labels) else f"M{mi + 1}"], self.size["table"] - 1,
                             bold=True, color=self.pal["white"])
        for ti, t in enumerate(tasks):
            y = BODY_Y + head_h + ti * row_h
            self._rect(slide, f"BODY_GROW{ti + 1}", M, y, BODY_W, row_h,
                       self.pal["tint3"] if ti % 2 else self.pal["white"], line=self.pal["tint2"])
            self._text(slide, f"BODY_GLABEL{ti + 1}", M, y, label_w, row_h, t.get("name", ""),
                       self.size["table"], bold=bool(t.get("phase")), anchor=MSO_ANCHOR.MIDDLE)
            start, end = float(t.get("start", 1)), float(t.get("end", t.get("start", 1)))
            bx = int(grid_x + (start - 1) * mw)
            bw = max(int((end - start + 1) * mw) - int(0.04 * IN), int(0.08 * IN))
            bar = self._rect(slide, f"BODY_GBAR{ti + 1}", bx, y + int(row_h * 0.25), bw, int(row_h * 0.5),
                             self.pal["primary"] if t.get("phase") else self.pal["tint1"])
            if t.get("label"):
                self._shape_text(bar, [t["label"]], self.size["table"] - 1, color=self.pal["white"] if t.get("phase") else self.pal["text"])
            for ms in t.get("milestones", []):
                mx = int(grid_x + (float(ms.get("at", end)) - 0.5) * mw)
                dia = self._rect(slide, f"BODY_GMS{ti + 1}", mx - int(0.09 * IN), y + int(row_h * 0.2),
                                 int(0.18 * IN), int(row_h * 0.6), self.pal["warn"], shape=MSO_SHAPE.DIAMOND)
                if ms.get("label"):
                    # Final-month milestone labels cross the right margin; flip them to the diamond's
                    # left so they remain visible in rendered output.
                    lw = min(int(1.6 * IN), _estimated_text_width(str(ms["label"]), self.size["table"] - 1))
                    lx = mx + int(0.1 * IN)
                    align = PP_ALIGN.LEFT
                    if lx + lw > W - M:
                        lx, align = mx - int(0.1 * IN) - lw, PP_ALIGN.RIGHT
                    self._text(slide, f"BODY_GMSL{ti + 1}", max(M, lx), y, lw, row_h,
                               ms["label"], self.size["table"] - 1, color=self.pal["warn"],
                               anchor=MSO_ANCHOR.MIDDLE, align=align, fill=self.pal["white"])
        return slide

    def staff(self, s):
        """Staff profile table: name | role | grade | experience | qualifications | effort (M/M)."""
        people = s.get("people", [])
        columns = s.get("columns") or ["성명", "역할", "등급", "경력", "보유 자격", "투입(M/M)"]
        keys = s.get("keys") or ["name", "role", "grade", "years", "certs", "mm"]
        rows = [[(", ".join(p[k]) if isinstance(p.get(k), list) else p.get(k, "")) for k in keys] for p in people]
        return self.table({**s, "columns": columns, "rows": rows, "col_widths": s.get("col_widths") or [1.2, 2.2, 1, 1, 3.5, 1.1],
                           "right_cols": [len(columns) - 1]})

    def cards(self, s):
        """Differentiator/benefit cards (2~4 columns): title, value/one line, and evidence."""
        slide = self._frame(s)
        items = s.get("items", [])
        if not items:
            self.violations.append(f"슬라이드 {self.page}: cards에 items 없음")
            return slide
        n = len(items)
        cols = min(n, 4)
        rows_n = math.ceil(n / cols)
        gap = int(0.15 * IN)
        cw = int((BODY_W - gap * (cols - 1)) / cols)
        ch = min(int((BODY_H - gap * (rows_n - 1)) / rows_n), int(3.4 * IN))
        for i, it in enumerate(items):
            r, c = divmod(i, cols)
            x, y = M + c * (cw + gap), BODY_Y + r * (ch + gap)
            if self.editorial:
                self._rect(slide, f"BODY_CARDHDR{i + 1}", x, y, cw, int(0.03 * IN), self.pal["primary"])
                self._text(slide, f"BODY_CARDTITLE{i + 1}", x, y + int(0.08 * IN), cw, int(0.4 * IN), it.get("title", ""),
                           self.size["body"] + 1, bold=True, anchor=MSO_ANCHOR.MIDDLE)
            else:
                self._rect(slide, f"BODY_CARD{i + 1}", x, y, cw, ch, self.pal["tint3"], line=self.pal["tint1"])
                hdr = self._rect(slide, f"BODY_CARDHDR{i + 1}", x, y, cw, int(0.45 * IN), self.pal["primary"])
                self._shape_text(hdr, [it.get("title", "")], self.size["body"], bold=True, color=self.pal["white"])
            body_lines = []
            if it.get("value"):
                body_lines.append(str(it["value"]))
            for d in it.get("desc", []) if isinstance(it.get("desc"), list) else [it.get("desc", "")]:
                if d:
                    body_lines.append(f"• {d}")
            if it.get("evidence"):
                body_lines.append(f"근거: {it['evidence']}")
            self._text(slide, f"BODY_CARDTXT{i + 1}", x, y + int(0.5 * IN), cw, ch - int(0.55 * IN), body_lines,
                       self.size["body"] - 1)
        return slide

    def scoreboard(self, s):
        """Head-to-head scoreboard: item, value A, a three-position track with the winner marked, value B, verdict.

        rows[{item, a, b, win}] with win in "a" / "b" / "=". The verdict rule must be stated (`rule`) so the marks are
        not read as a score of quality.
        """
        slide = self._frame(s)
        rows = s.get("rows", [])
        a_name, b_name = str(s.get("a_name", "A")), str(s.get("b_name", "B"))
        if not rows:
            self.violations.append(f"슬라이드 {self.page}: scoreboard에 rows 없음")
            return slide
        if len(rows) > 10:
            self.violations.append(f"슬라이드 {self.page}: scoreboard {len(rows)}행 > 10 — 장표를 분리한다")
        if not s.get("rule"):
            self.warnings.append(f"슬라이드 {self.page}: scoreboard에 판정 기준(rule) 없음 — 우위가 품질 점수로 읽힌다")
        bad = [r for r in rows if r.get("win") not in {"a", "b", "="}]
        if bad:
            self.violations.append(f"슬라이드 {self.page}: scoreboard win은 a, b, = 중 하나여야 한다")
        cols = [int(v * IN) for v in (2.9, 3.0, 1.7, 3.0, 1.7)]
        xs = [M]
        for w in cols[:-1]:
            xs.append(xs[-1] + w)
        head_h = int(0.35 * IN)
        for i, (label, color, al) in enumerate(((s.get("item_label", "항목"), self.pal["muted"], PP_ALIGN.LEFT),
                                                (a_name, self.pal["primary"], PP_ALIGN.RIGHT), ("", self.pal["muted"], PP_ALIGN.LEFT),
                                                (b_name, self.pal["side_b"], PP_ALIGN.LEFT), ("판정", self.pal["muted"], PP_ALIGN.RIGHT))):
            if label:
                self._text(slide, f"BODY_SCOREHEAD{i + 1}", xs[i], BODY_Y, cols[i], head_h, label, self.size["body"] - 1,
                           bold=True, color=color, align=al, anchor=MSO_ANCHOR.MIDDLE)
        top = BODY_Y + head_h + int(0.05 * IN)
        rule_h = int(0.3 * IN) if s.get("rule") else 0
        row_h = min(int(0.5 * IN), int((BODY_H - head_h - int(0.05 * IN) - rule_h) / max(len(rows), 1)))
        tally = {"a": 0, "b": 0, "=": 0}
        for i, r in enumerate(rows):
            y = top + i * row_h
            win = r.get("win")
            tally[win] = tally.get(win, 0) + 1
            self._rect(slide, f"BODY_SCORELINE{i + 1}", M, y + row_h - int(0.015 * IN), BODY_W, int(0.01 * IN), self.pal["tint2"])
            self._text(slide, f"BODY_SCOREITEM{i + 1}", xs[0], y, cols[0], row_h - int(0.02 * IN), str(r.get("item", "")), self.size["body"],
                       bold=True, anchor=MSO_ANCHOR.MIDDLE)
            self._text(slide, f"BODY_SCOREA{i + 1}", xs[1], y, cols[1], row_h - int(0.02 * IN), str(r.get("a", "")), self.size["body"],
                       bold=win == "a", align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)
            self._text(slide, f"BODY_SCOREB{i + 1}", xs[3], y, cols[3], row_h - int(0.02 * IN), str(r.get("b", "")), self.size["body"],
                       bold=win == "b", anchor=MSO_ANCHOR.MIDDLE)
            yc = y + row_h // 2
            self._rect(slide, f"BODY_SCORETRACK{i + 1}", xs[2] + int(0.2 * IN), yc, cols[2] - int(0.4 * IN), int(0.015 * IN), self.pal["tint1"])
            for k, (key, color) in enumerate((("a", self.pal["primary"]), ("=", self.pal["muted"]), ("b", self.pal["side_b"]))):
                d = int((0.2 if win == key else 0.08) * IN)
                cx = xs[2] + int(0.3 * IN) + k * int((cols[2] - int(0.6 * IN)) / 2)
                self._rect(slide, f"BODY_SCOREDOT{i + 1}_{k + 1}", cx - d // 2, yc - d // 2, d, d,
                           color if win == key else self.pal["tint1"], shape=MSO_SHAPE.OVAL)
            verdict = {"a": f"{a_name} 우위", "b": f"{b_name} 우위", "=": "동일"}.get(win, "")
            self._text(slide, f"BODY_SCOREVERDICT{i + 1}", xs[4], y, cols[4], row_h - int(0.02 * IN), verdict, self.size["body"], bold=True,
                       color={"a": self.pal["primary"], "b": self.pal["side_b"]}.get(win, self.pal["muted"]),
                       align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)
        if s.get("rule"):
            self._text(slide, "BODY_SCORERULE", M, top + len(rows) * row_h + int(0.05 * IN), BODY_W, rule_h,
                       f"판정 기준: {s['rule']}   (우위 {a_name} {tally['a']} · {b_name} {tally['b']} · 동일 {tally['=']})",
                       self.size["body"] - 1, color=self.pal["muted"])
        return slide

    def triage(self, s):
        """Three-way (or two-way) triage: which option first for which situation, each with one line of evidence.

        columns[{head, models, items[{situation, evidence}]}], 2 or 3 columns.
        """
        slide = self._frame(s)
        columns = s.get("columns", [])
        if not 2 <= len(columns) <= 3:
            self.violations.append(f"슬라이드 {self.page}: triage는 2~3열이어야 한다 (현재 {len(columns)})")
            return slide
        n = len(columns)
        gap = int(0.3 * IN)
        cw = int((BODY_W - gap * (n - 1)) / n)
        colors = [self.pal["primary"], self.pal["side_b"], self.pal["text"]]
        for c, col in enumerate(columns):
            x = M + c * (cw + gap)
            color = colors[c]
            self._text(slide, f"BODY_TRIAGEHEAD{c + 1}", x, BODY_Y, cw, int(0.3 * IN), col.get("head", ""), self.size["body"] - 1,
                       bold=True, color=color, anchor=MSO_ANCHOR.MIDDLE)
            self._text(slide, f"BODY_TRIAGEMODELS{c + 1}", x, BODY_Y + int(0.3 * IN), cw, int(0.5 * IN), col.get("models", ""),
                       self.size["body"] + 2, bold=True, anchor=MSO_ANCHOR.MIDDLE)
            self._rect(slide, f"BODY_TRIAGERULE{c + 1}", x, BODY_Y + int(0.85 * IN), cw, int(0.025 * IN), color)
            items = col.get("items", [])
            if not items:
                self.violations.append(f"슬라이드 {self.page}: triage {c + 1}열에 items 없음")
                continue
            pitch = min(int(1.05 * IN), int((BODY_H - int(1.05 * IN)) / len(items)))
            for k, it in enumerate(items):
                y = BODY_Y + int(1.05 * IN) + k * pitch
                self._rect(slide, f"BODY_TRIAGEDOT{c + 1}_{k + 1}", x, y + int(0.08 * IN), int(0.12 * IN), int(0.12 * IN), color,
                           shape=MSO_SHAPE.OVAL)
                self._text(slide, f"BODY_TRIAGEITEM{c + 1}_{k + 1}", x + int(0.25 * IN), y, cw - int(0.25 * IN), int(0.32 * IN),
                           str(it.get("situation", "")), self.size["body"], bold=True)
                self._text(slide, f"BODY_TRIAGEWHY{c + 1}_{k + 1}", x + int(0.25 * IN), y + int(0.34 * IN), cw - int(0.25 * IN),
                           max(pitch - int(0.4 * IN), int(0.3 * IN)), str(it.get("evidence", "")), self.size["body"] - 1,
                           color=self.pal["muted"])
        return slide

    def weights(self, s):
        """One stacked bar split by weight (evaluation points, scoring weights, effort shares).

        segments[{label, pct, note}]; the percentages must add up to 100. Mark example weights with `caption`.
        """
        slide = self._frame(s)
        segs = s.get("segments", [])
        if not segs:
            self.violations.append(f"슬라이드 {self.page}: weights에 segments 없음")
            return slide
        total = sum(float(g.get("pct", 0)) for g in segs)
        if abs(total - 100) > 0.5:
            self.violations.append(f"슬라이드 {self.page}: weights 합계 {total:g}% ≠ 100%")
        if len(segs) > 5:
            self.violations.append(f"슬라이드 {self.page}: weights {len(segs)}구간 > 5 — 묶거나 장표를 분리한다")
        tones = [self.pal["primary"], self.pal["side_b"], self.pal["ok"], self.pal["muted"], self.pal["text"]]
        x = M
        bar_y, bar_h = BODY_Y + int(0.9 * IN), int(1.1 * IN)
        for i, g in enumerate(segs):
            w = int(BODY_W * float(g.get("pct", 0)) / 100)
            box = self._rect(slide, f"BODY_WEIGHT{i + 1}", x, bar_y, max(w - int(0.04 * IN), 1), bar_h, tones[i % len(tones)])
            wide = w >= int(1.6 * IN)
            self._shape_text(box, [f"{g.get('label', '')}  {g.get('pct', 0):g}%" if wide else f"{g.get('pct', 0):g}%"],
                             self.size["body"] + 1, bold=True, color=self.pal["white"])
            note = str(g.get("note", "")) if wide or not g.get("label") else f"{g.get('label')}: {g.get('note', '')}"
            self._text(slide, f"BODY_WEIGHTNOTE{i + 1}", x, bar_y + bar_h + int(0.12 * IN), max(w - int(0.12 * IN), int(1.2 * IN)),
                       int(1.4 * IN), note, self.size["body"] - 1, color=self.pal["text"])
            x += w
        return slide

    def bullets(self, s):
        slide = self._frame(s)
        items = s.get("items", [])
        self.warnings.append(f"슬라이드 {self.page}: bullets 유형 — 텍스트 나열은 최소화(도식·표 권장)")
        self._text(slide, "BODY_BULLETS", M, BODY_Y, BODY_W, BODY_H, [f"• {i}" for i in items], self.size["body"] + 1)
        if sum(len(str(i)) for i in items) > self.style["bullets_max_chars"]:
            self.warnings.append(f"슬라이드 {self.page}: 텍스트 과밀({sum(len(str(i)) for i in items)}자) — 분할 권장")
        return slide

    def closing(self, s):
        slide = self.prs.slides.add_slide(self.blank)
        self.page += 1
        self._rect(slide, "COVER_BAND", 0, int(2.8 * IN), W, int(1.8 * IN), self.pal["primary"])
        self._text(slide, "TITLE", M, int(3.0 * IN), BODY_W, int(1.4 * IN), s.get("title", "감사합니다"),
                   self.size["cover_title"], bold=True, color=self.pal["white"], anchor=MSO_ANCHOR.MIDDLE,
                   align=PP_ALIGN.CENTER)
        if s.get("lead"):
            self._text(slide, "LEAD", M, int(4.8 * IN), BODY_W, int(0.8 * IN), s["lead"], self.size["lead"],
                       align=PP_ALIGN.CENTER, color=self.pal["muted"])
        return slide

    # ---- Execution ----
    def build(self) -> None:
        slides = self.spec.get("slides")
        if not isinstance(slides, list) or not slides:
            raise ValueError("slides must be a non-empty array")
        for i, s in enumerate(slides, 1):
            if not isinstance(s, dict):
                raise ValueError(f"slide {i} must be an object")
            t = s.get("type")
            if t not in ALL_TYPES:
                raise ValueError(f"slide {i}: unsupported type {t!r} (allowed: {sorted(ALL_TYPES)})")
            for field in LIST_FIELDS:
                if s.get(field) is not None and not isinstance(s[field], list):
                    raise ValueError(f"slide {i} ({t}): {field} must be an array (got {type(s[field]).__name__}: {s[field]!r:.40}) "
                                     "— 문자열을 주면 글자 단위로 쪼개진다")
                for item in s.get(field) or []:
                    for nested in NESTED_LIST_FIELDS:
                        if isinstance(item, dict) and item.get(nested) is not None and not isinstance(item[nested], list):
                            raise ValueError(f"slide {i} ({t}): {field}[].{nested} must be an array "
                                             f"(got {type(item[nested]).__name__})")
            first = len(self.prs.slides)
            try:
                getattr(self, t)(s)
            except (AttributeError, TypeError, KeyError, IndexError) as exc:
                # A wrong shape inside a slide (a string where an object belongs, a number as the lead) is an input
                # error (exit 2), not a traceback that exits with the --strict violation code.
                raise ValueError(f"slide {i} ({t}): 입력 형식 오류 — {type(exc).__name__}: {exc}") from exc
            for index in range(first, len(self.prs.slides)):
                slide = self.prs.slides[index]
                if not self.template:
                    slide.background.fill.solid()
                    slide.background.fill.fore_color.rgb = rgb(self.pal["bg"])
                if s.get("notes"):
                    slide.notes_slide.notes_text_frame.text = str(s["notes"])
        for index, slide in enumerate(self.prs.slides, 1):
            problems, skipped = color_contrast.slide_issues(slide)
            self.violations.extend(f"슬라이드 {index}: {problem}" for problem in problems)
            if skipped:
                self.warnings.append(f"슬라이드 {index}: 색상 대비 {skipped}개 run 미검사 — 테마·배경·폰트 육안 확인")
        # Count pages from the actual file; internal counters miss retained template pages
        # and split slides, invalidating limit checks.
        actual = len(self.prs.slides._sldIdLst)
        if actual != self.page:
            self.violations.append(f"내부 카운터 {self.page}장 ≠ 실제 슬라이드 {actual}장 — 생성 로직 확인")
        self.page = actual
        limit = self.page_limit
        if limit and actual > int(limit):
            self.violations.append(f"총 {actual}장 > 페이지 제한 {limit}장 (표지·간지 포함 여부는 RFP 규정 확인)")
        # Verify matrix rows did not silently disappear (input rows = output rows).
        for slide_spec, produced in self.matrix_rows:
            expected = len(slide_spec.get("rows", []))
            if produced != expected:
                self.violations.append(
                    f"조견표 '{slide_spec.get('title', '')}': 입력 {expected}행 → 출력 {produced}행 "
                    "— 요구사항이 유실됐다")

    def save(self, out: Path) -> None:
        out.parent.mkdir(parents=True, exist_ok=True)
        # Stamp the specification in the file itself so deck_check applies matching criteria
        # even when arguments are omitted, avoiding presentation checks under detailed-profile rules.
        try:
            # The bundled template carries a stranger's name as author and a "generated using python-pptx" comment.
            props = self.prs.core_properties
            props.author = props.last_modified_by = str(self.meta.get("author", ""))
            props.comments = ""
            props.title = str(self.meta.get("title", ""))
        except (AttributeError, ValueError):
            pass
        try:
            self.prs.core_properties.category = deck_profiles.stamp(self.profile)
            if self.output_spec:
                self.prs.core_properties.keywords = deck_profiles.spec_stamp(self.output_spec)
        except (AttributeError, ValueError):  # Older python-pptx versions and similar compatibility cases.
            self.warnings.append("프로파일 표시를 파일에 남기지 못했다 — deck_check에 --profile을 준다")
        self.prs.save(str(out))



def drm_hint() -> str:
    """Enterprise DRM agents encrypt .pptx files (including python-pptx's bundled default template) in place."""
    try:
        import pptx
        head = (Path(pptx.__file__).parent / "templates" / "default.pptx").read_bytes()[:3]
    except (ImportError, OSError):
        return ""
    if head == b"<##":
        return (" [원인: python-pptx 기본 템플릿이 사내 DRM 헤더('<##')로 암호화돼 있다. 재설치해도 DRM이 다시 암호화할 수 있으니 "
                "DRM 제외 경로의 가상환경(python -m venv)에 python-pptx를 설치해 쓴다]")
    return ""

def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec", type=Path, help="slides.json")
    ap.add_argument("-o", "--output", type=Path, required=True, help="Output PPTX path")
    ap.add_argument("--template", type=Path, help="Corporate template PPTX (use masters/backgrounds; requires a blank layout)")
    ap.add_argument("--strict", action="store_true", help="Exit 1 on violations such as missing leads")
    ap.add_argument("--profile", choices=sorted(deck_profiles.PROFILES),
                    help="산출물 종류별 시각 규격(기본: meta.output_profile 또는 "
                         f"{deck_profiles.DEFAULT_PROFILE})")
    a = ap.parse_args(argv)
    try:
        spec = json.loads(a.spec.read_text(encoding="utf-8-sig"))
        if not isinstance(spec, dict):
            raise ValueError("slides.json의 최상위는 {\"meta\":..., \"slides\":[...]} 객체여야 한다")
        if a.template and not a.template.is_file():
            raise ValueError(f"템플릿 없음: {a.template}")
        b = DeckBuilder(spec, a.template, a.strict, a.profile)
        b.build()
        b.save(a.output)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"error: {str(exc)[:400]}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - python-pptx raises its own type for a damaged default template
        if type(exc).__name__ == "PackageNotFoundError":
            print("error: python-pptx가 열 수 없는 패키지(템플릿)다. 설치가 손상됐을 수 있다 — "
                  "`pip install --force-reinstall python-pptx`로 복구하고, --template을 쓴 경우 그 파일을 확인한다"
                  + drm_hint(), file=sys.stderr)
            return 2
        raise
    print(f"wrote {a.output} ({b.page} slides, {b.style['label']} 규격"
          + (f", 발주처 지정 규격: {b.output_spec['source']}" if b.output_spec else "") + ")")
    limit_mb = b.output_spec.get("file_size_limit_mb")
    if limit_mb and a.output.stat().st_size > limit_mb * 1024 * 1024:
        b.violations.append(f"파일 {a.output.stat().st_size / 1048576:.1f}MB > 지정 한도 {limit_mb:g}MB")
    for w in b.warnings:
        print(f"  경고: {w}")
    for v in b.violations:
        print(f"  위반: {v}")
    if b.violations and a.strict:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
