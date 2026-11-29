#!/usr/bin/env python3
"""Build full requirement / response matrices for type-C proposals (SI-C1).

Usage:
  python bulk_matrix.py requirements.json -o matrix.md --summary-rows 8
  python bulk_matrix.py requirements.csv -o matrix.csv --format csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any


SUPPORT_CODES = {"O", "부분", "조건부", "X", "N/A", "확인필요", ""}
# Normalize input case and aliases; reject unknown codes so values such as 'o'/'Y'
# cannot become missing entries and disappear from risk rows (fail-open). The digit 0 is not an alias of the letter O:
# in a 0/1 column it means "no", and reading it as "supported" hid every unsupported row.
SUPPORT_ALIASES = {
    "O": "O", "○": "O", "Y": "O", "YES": "O", "지원": "O", "수용": "O", "FULL": "O",
    "부분": "부분", "PARTIAL": "부분", "P": "부분", "◐": "부분", "△": "부분", "부분지원": "부분", "부분수용": "부분",
    "조건부": "조건부", "CONDITIONAL": "조건부", "C": "조건부",
    "X": "X", "×": "X", "✗": "X", "✕": "X", "N": "X", "NO": "X", "미지원": "X", "불가": "X", "부적합": "X",
    "지원불가": "X", "수용불가": "X", "UNSUPPORTED": "X", "✘": "X", "✖": "X", "❌": "X", "Ｘ": "X",
    "N/A": "N/A", "NA": "N/A", "해당없음": "N/A", "해당 없음": "N/A", "-": "N/A",
    "확인필요": "확인필요", "TBD": "확인필요", "?": "확인필요", "검토": "확인필요",
    # Display-form Korean labels (bid-and-submission.md XLSX compliance levels).
    "준수": "O", "부분준수": "부분", "조건부준수": "조건부", "미지원": "X", "해당없음": "N/A",
    # Matrix notation conventions ("O 수용", "△ 조건부").
    "O 수용": "O", "수용": "O", "△ 조건부": "조건부", "△ 부분": "부분", "X 미수용": "X", "미수용": "X",
    "": "",
}


def _unique_json_members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def normalize_support(value: Any, rid: str) -> str:
    raw = str(value if value is not None else "").strip()
    code = SUPPORT_ALIASES.get(raw.upper(), SUPPORT_ALIASES.get(raw))
    if code is None:
        raise ValueError(
            f"row {rid}: unknown support code {raw!r} (allowed: {sorted(c for c in SUPPORT_CODES if c)})")
    return code


def normalize_mandatory(value: Any) -> bool:
    """Treat missing or blank values as mandatory (True), failing closed."""
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in {"", "1", "true", "yes", "y", "필수", "m", "mandatory", "o", "조건부", "조건", "conditional"}:
        return True
    if text in {"0", "false", "no", "n", "선택", "optional", "권고", "권장", "참고", "x"}:
        return False
    raise ValueError(f"unknown mandatory value {value!r}")


STRENGTH_WORDS = {
    "required": {"required", "필수", "의무", "mandatory", "m"},
    "recommended": {"recommended", "권장", "권고"},
    "optional": {"optional", "선택", "임의"},
    "conditional": {"conditional", "조건부", "조건"},
    "informational": {"informational", "참고", "정보"},
}


def normalize_strength(value: Any, mandatory: bool, fallback: Any = None) -> str:
    """Requirement strength: if absent, use terms such as 권장·참고 in the mandatory column; otherwise derive from mandatory status (필수 → required, otherwise optional)."""
    text = str(value if value is not None else "").strip().lower()
    if not text:
        fb = str(fallback if fallback is not None else "").strip().lower()
        for name, words in STRENGTH_WORDS.items():
            if fb and fb in words and name != "required":
                return name
        return "required" if mandatory else "optional"
    for name, words in STRENGTH_WORDS.items():
        if text in words:
            return name
    raise ValueError(f"unknown strength value {value!r} (필수/권장/선택/조건부/참고)")


def load_rows(path: Path) -> list[dict[str, Any]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        if path.suffix.lower() == ".json":
            raise
        text = raw.decode("cp949")  # Excel on Korean Windows saves "CSV" in the system code page
    # As read_text() did: line ends become one newline, so a quoted multi-line cell keeps a single line break.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if path.suffix.lower() == ".json":
        data = json.loads(text, object_pairs_hook=_unique_json_members)
        if isinstance(data, dict) and "requirements" in data:
            data = data["requirements"]
        if not isinstance(data, list):
            raise ValueError("JSON must be a list or {requirements: [...]}")
        rows = []
        for i, item in enumerate(data, 1):
            if not isinstance(item, dict):
                raise ValueError(f"row {i} must be an object")
            rows.append(item)
        return rows
    # CSV: use io.StringIO instead of splitlines to preserve quoted multiline cells.
    import io
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not reader.fieldnames:
        raise ValueError("CSV has no header")
    return [dict(row) for row in reader]


def normalize(row: dict[str, Any], index: int) -> dict[str, str]:
    rid = str(row.get("id") or row.get("ID") or f"R{index:03d}")
    support = normalize_support(row.get("support", row.get("지원여부")), rid)
    # S2: optional industry matrix columns (fit / eval weight / win theme / risk)
    mandatory = normalize_mandatory(row.get("mandatory", row.get("필수")))
    fit = str(row.get("fit") or row.get("적합") or "").strip().upper()
    if fit in {"STRONG", "S", "강"}:
        fit = "STRONG"
    elif fit in {"PARTIAL", "P", "부분"}:
        fit = "PARTIAL"
    elif fit in {"GAP", "G", "공백"}:
        fit = "GAP"
    elif fit:
        # An unknown support code is refused; an unknown fit went into the sidecar as written, where it was not GAP.
        raise ValueError(f"row {rid}: unknown fit {fit!r} (allowed: ['GAP', 'PARTIAL', 'STRONG'])")
    return {
        "id": rid,
        "section": str(row.get("section") or row.get("구분") or ""),
        "item": str(row.get("item") or row.get("항목") or ""),
        "text": str(row.get("text") or row.get("내용") or row.get("question") or ""),
        "mandatory": mandatory,
        "strength": normalize_strength(row.get("strength", row.get("강도")), mandatory,
                                       fallback=row.get("mandatory", row.get("필수"))),
        "support": support,
        "fit": fit,
        "eval_weight": str(row.get("eval_weight") or row.get("배점") or ""),
        "win_theme_id": str(row.get("win_theme_id") or row.get("theme") or ""),
        "risk": str(row.get("risk") or row.get("위험") or ""),
        "product": str(row.get("product") or row.get("제품명") or ""),
        "note": str(row.get("note") or row.get("추가설명") or ""),
        "source_loc": str(row.get("source_loc") or row.get("출처") or ""),
        "response_loc": str(row.get("response_loc") or row.get("응답위치") or ""),
    }


def risk_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    risk_support = {"X", "부분", "조건부", "확인필요"}
    ranked = [
        r for r in rows
        if r["support"] in risk_support or not r["support"] or r.get("fit") == "GAP"
    ]
    ranked.sort(key=lambda r: (0 if r["mandatory"] else 1, 0 if r.get("fit") == "GAP" else 1, r["id"]))
    return ranked


def to_markdown(rows: list[dict[str, str]], summary_rows: int) -> str:
    def cell(value: str) -> str:
        return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", "<br>").replace("\r", "<br>").replace("\n", "<br>")

    counts = Counter(r["support"] or "(미기입)" for r in rows)
    lines = [
        f"# 조견표 매트릭스 ({len(rows)}건 전수)",
        "",
        "## 지원 통계",
        "",
        "| 지원여부 | 건수 |",
        "|---|---:|",
    ]
    for key, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f"| {key} | {n} |")
    risks = risk_rows(rows)[:summary_rows]
    lines += [
        "",
        f"## 요약 장표용 Top {len(risks)} (리스크·미기입 우선)",
        "",
        "| ID | 항목 | 지원 | 비고 |",
        "|---|---|---|---|",
    ]
    for r in risks:
        item = r["item"] or r["text"][:40]
        lines.append(f"| {cell(r['id'])} | {cell(item)} | {cell(r['support'] or '미기입')} | {cell(r['note'][:60])} |")
    lines += [
        "",
        f"> 전체 {len(rows)}건은 아래 전수 표(또는 별첨 파일)를 따른다.",
        "",
        "## 전수 매트릭스",
        "",
        "| ID | 구분 | 항목 | 내용 | 지원 | fit | 배점 | theme | 위험 | 제품 | 비고 | 출처 | 응답위치 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        values = (r["id"], r["section"], r["item"], r["text"], r["support"], r.get("fit", ""),
                  r.get("eval_weight", ""), r.get("win_theme_id", ""), r.get("risk", ""),
                  r["product"], r["note"], r["source_loc"], r["response_loc"])
        lines.append("| " + " | ".join(cell(value) for value in values) + " |")
    lines.append("")
    return "\n".join(lines)


def to_csv(rows: list[dict[str, str]]) -> str:
    fields = ["id", "section", "item", "text", "mandatory", "strength", "support",
              "fit", "eval_weight", "win_theme_id", "risk",
              "product", "note", "source_loc", "response_loc"]
    from io import StringIO
    buf = StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in fields})
    return buf.getvalue()


def to_audit_requirements(rows: list[dict[str, str]]) -> list[dict]:
    """Sidecar for build_audit_from_meta / audit requirements[]."""
    out = []
    for r in rows:
        state = "pending"
        if r["support"] == "O":
            state = "drafted"
        elif r["support"] in {"X", "N/A"}:
            state = "drafted"
        item = {
            "id": r["id"],
            "mandatory": r["mandatory"],
            "strength": r.get("strength") or ("required" if r["mandatory"] else "optional"),
            "state": state,
            "text": r["text"] or r["item"],
            "support": r["support"],
            # Response locations describe where content was written, not what supports it. Combining them
            # in one field can promote 'slide:99' into factual evidence.
            "response_refs": [r["response_loc"]] if r["response_loc"] else [],
            "evidence_refs": [],
            "rationale": r["note"],
        }
        if r.get("fit"):
            item["fit"] = r["fit"]
        if r.get("eval_weight"):
            item["eval_weight"] = r["eval_weight"]
        if r.get("win_theme_id"):
            item["win_theme_id"] = r["win_theme_id"]
        if r.get("risk"):
            item["risk"] = r["risk"]
        out.append(item)
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a console in another code page must not turn a report into a crash
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", type=Path)
    ap.add_argument("-o", "--output", type=Path)
    ap.add_argument("--format", choices=["md", "csv", "json"], default="md")
    ap.add_argument("--summary-rows", type=int, default=8)
    ap.add_argument("--audit-sidecar", type=Path,
                    help="Also write requirements[] JSON for audit meta")
    args = ap.parse_args(argv)
    try:
        raw = load_rows(args.input)
        rows = [normalize(r, i) for i, r in enumerate(raw, 1)]
        seen = set()
        for row in rows:
            rid = row["id"].strip().upper().replace("_", "-")
            match = re.match(r"REQ-?(\d{1,6})", rid)
            key = f"REQ-{int(match.group(1)):03d}" if match else rid
            if not key or key in seen:
                raise ValueError(f"empty or duplicate requirement ID: {row['id']!r}")
            seen.add(key)
    except (OSError, json.JSONDecodeError, ValueError, csv.Error, RecursionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.format == "md":
        body = to_markdown(rows, args.summary_rows)
    elif args.format == "csv":
        body = to_csv(rows)
    else:
        body = json.dumps(rows, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(body if body.endswith("\n") else body + "\n", encoding="utf-8")
        print(f"wrote {args.output} ({len(rows)} rows)")
    else:
        print(body)
    if args.audit_sidecar:
        side = to_audit_requirements(rows)
        args.audit_sidecar.write_text(
            json.dumps(side, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.audit_sidecar}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
