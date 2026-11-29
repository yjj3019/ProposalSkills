#!/usr/bin/env python3
"""Build a proposal audit JSON from authoring meta (SI-B1).

Usage:
  python build_audit_from_meta.py META.json -o AUDIT.json
  python build_audit_from_meta.py META.json --strict
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


REQUIRED_PACKAGE_CHECKS = {
    "metadata": "not-inspected",
    "notes": "not-inspected",
    "comments": "not-inspected",
    "hidden-content": "not-inspected",
    "embedded-files": "not-applicable",
    "external-links": "not-inspected",
    "macros": "not-applicable",
    "stale-customer-data": "not-inspected",
    "price-leakage": "not-inspected",
}


LIST_FIELDS = ("requirements", "slides", "win_themes", "claims", "bid_conditions", "numbers",
               "evaluation_criteria",
               "unresolved_tokens", "attachments", "inputs", "defects", "eligibility",
               "regulatory_checks", "vendor_confirmations", "source_conflicts")


def _unique_json_members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _validate_meta_types(meta: dict) -> None:
    """Reject non-list fields instead of silently dropping them. Prevent false READY from ("requirements": "R1 R2 all approved" → requirements=[])."""
    bad = [k for k in LIST_FIELDS if k in meta and meta[k] is not None and not isinstance(meta[k], list)]
    if bad:
        raise ValueError(f"meta fields must be arrays: {', '.join(bad)}")
    for k in ("submission", "render", "package", "checks", "flags"):
        if k in meta and meta[k] is not None and not isinstance(meta[k], dict):
            raise ValueError(f"meta field must be an object: {k}")
    # Ledger entries must be objects. Report the location instead of dropping a string
    # requirement and passing with only 2 of 3 mandatory requirements.
    for name in ("requirements", "claims", "win_themes", "eligibility", "attachments",
                 "inputs", "defects", "bid_conditions", "slides", "numbers",
                 "evaluation_criteria"):
        for i, item in enumerate(_as_list(meta.get(name))):
            if not isinstance(item, dict):
                raise ValueError(f"{name}[{i}] must be an object (got {item!r}) — "
                                 "항목을 조용히 버리지 않는다")


def _str_list(container: dict, key: str, where: str) -> list:
    """Accept lists only. Wrapping a string in list() split 'TBD' → ['T','B','D'], letting individual characters bypass placeholder checks."""
    value = container.get(key)
    if value is None:
        return []
    if isinstance(value, str):
        raise ValueError(f"{where}.{key} must be an array of strings "
                         f"(got a string: {value!r} — 배열로 감싼다)")
    if not isinstance(value, list):
        raise ValueError(f"{where}.{key} must be an array (got {type(value).__name__})")
    return list(value)


def _bool(container: dict, key: str, default: bool, where: str) -> bool:
    """Accept JSON true/false only; reject strings such as 'yes'/'no'/'pending' to avoid bool('no')==True."""
    value = container.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{where}.{key} must be true/false (got {value!r})")
    return value


def _req_conflicts(meta: dict) -> list[str]:
    reqs = {r.get("id") for r in _as_list(meta.get("requirements")) if isinstance(r, dict)}
    conflicts: list[str] = []
    for slide in _as_list(meta.get("slides")):
        if not isinstance(slide, dict):
            continue
        for rid in _as_list(slide.get("req_ids")):
            if rid not in reqs:
                conflicts.append(
                    f"slide {slide.get('no', '?')} references unknown requirement {rid}")
    slide_req_ids: set[str] = set()
    for slide in _as_list(meta.get("slides")):
        if isinstance(slide, dict):
            slide_req_ids.update(
                rid for rid in _as_list(slide.get("req_ids")) if isinstance(rid, str))
    for req in _as_list(meta.get("requirements")):
        if not isinstance(req, dict):
            continue
        rid = req.get("id")
        if not rid or not req.get("mandatory"):
            continue
        slide = req.get("slide")
        refs = req.get("evidence_refs") or []
        if slide is None and rid not in slide_req_ids and not refs:
            conflicts.append(f"requirement {rid} has no slide mapping or evidence_refs")
    return conflicts


def _normalize_win_themes(meta: dict, strict: bool, warnings: list[str]) -> list[dict]:
    """S3: win themes must link to ≥1 requirement id (decorative themes rejected)."""
    reqs = {r.get("id") for r in _as_list(meta.get("requirements")) if isinstance(r, dict)}
    out: list[dict] = []
    for theme in _as_list(meta.get("win_themes")):
        if not isinstance(theme, dict):
            continue
        tid = theme.get("id") or "WT?"
        linked = [x for x in _as_list(theme.get("req_ids")) if isinstance(x, str) and x]
        unknown = [x for x in linked if x not in reqs]
        if unknown:
            msg = f"win theme {tid} references unknown requirements: {', '.join(unknown)}"
            if strict:
                raise ValueError(msg)
            warnings.append(msg)
        if not linked:
            msg = f"win theme {tid} has no req_ids (decorative theme)"
            if strict:
                raise ValueError(msg)
            warnings.append(msg)
        item = {
            "id": tid,
            "statement": theme.get("statement") or theme.get("text") or "",
            "req_ids": linked,
        }
        if theme.get("proof"):
            item["proof"] = theme["proof"]
        out.append(item)
    return out


def _normalize_requirements(meta: dict, strict: bool, warnings: list[str]) -> list[dict]:
    out: list[dict] = []
    for req in _as_list(meta.get("requirements")):
        if not isinstance(req, dict):
            continue
        item = {
            "id": req.get("id") or "R?",
            "mandatory": _bool(req, "mandatory", True, f"requirement {req.get('id', '?')}"),
            "state": req.get("state") or "pending",
            "rationale": req.get("rationale") or "",
            "reviewer": req.get("reviewer") or "",
        }
        if "text" in req:
            item["text"] = req["text"]
        if "basis" in req:
            item["basis"] = req["basis"]
        refs = req.get("evidence_refs")
        if isinstance(refs, list):
            item["evidence_refs"] = refs
        else:
            # Do not manufacture evidence from slide numbers; the builder previously bypassed
            # the approved-without-evidence check. Authors must supply evidence explicitly.
            item["evidence_refs"] = []
            if req.get("slide") is not None and req.get("state") == "approved":
                warnings.append(
                    f"requirement {item['id']}: slide={req['slide']} is a location, not evidence — "
                    "set evidence_refs explicitly")
        if item["state"] == "approved" and not any(
                isinstance(r, str) and r.strip() for r in item["evidence_refs"]):
            msg = f"requirement {item['id']} approved without evidence_refs"
            if strict:
                raise ValueError(msg)
            warnings.append(msg)
        # Keep response locations separate from evidence to avoid promoting locations into proof.
        if "response_refs" in req:
            item["response_refs"] = _str_list(req, "response_refs", f"requirement {item['id']}")
        # Buyer-approved exceptions affect the unsupported-but-approved decision;
        # dropping them during conversion would falsely block legitimate exceptions.
        if "exception" in req:
            exc = req["exception"]
            if not isinstance(exc, dict):
                raise ValueError(f"requirement {item['id']}.exception must be an object "
                                 f"(got {type(exc).__name__})")
            item["exception"] = {
                "granted_by": exc.get("granted_by") or "",
                "evidence": _str_list(exc, "evidence", f"requirement {item['id']}.exception"),
            }
            for key in ("note", "granted_at", "scope"):
                if key in exc:
                    item["exception"][key] = exc[key]
        # Optional S2 matrix fields passthrough
        if "criterion_ids" in req:
            item["criterion_ids"] = _str_list(req, "criterion_ids", f"requirement {item['id']}")
        # Preserve requirement strength and conditions to avoid making recommendations mandatory or losing conditions.
        for key in ("strength", "condition"):
            if key in req:
                if not isinstance(req[key], str):
                    raise ValueError(f"requirement {item['id']}.{key} must be a string")
                item[key] = req[key]
        # `compliance` is the ledger word for the state `support` records. Dropping it here hid `non-compliant` from the gate.
        for key in ("fit", "eval_weight", "win_theme_id", "risk", "support", "compliance", "text", "basis"):
            if key in req and key not in item:
                item[key] = req[key]
        out.append(item)
    return out


def _normalize_checks(meta: dict) -> dict:
    checks_in = meta.get("checks") if isinstance(meta.get("checks"), dict) else {}
    out = {}
    for name in ("consistency", "arithmetic", "submission"):
        out[name] = _bool(checks_in, name, False, "checks")
    for name, value in checks_in.items():
        out.setdefault(name, value)
    return out


def build_audit(meta: dict, strict: bool = False) -> dict:
    if not isinstance(meta, dict):
        raise ValueError("meta root must be an object")
    _validate_meta_types(meta)
    warnings: list[str] = []
    mode = meta.get("mode") or "draft"
    bid = meta.get("bid_decision") or "intake-incomplete"
    submission_in = meta.get("submission") if isinstance(meta.get("submission"), dict) else {}
    deadline = submission_in.get("deadline") or meta.get("deadline")
    submission = {
        "cleared": _bool(submission_in, "cleared", False, "submission"),
        "rehearsal_evidence": _str_list(submission_in, "rehearsal_evidence", "submission"),
        "receipt_plan": submission_in.get("receipt_plan") or "",
        "receipt_evidence": _str_list(submission_in, "receipt_evidence", "submission"),
    }
    if deadline:
        submission["deadline"] = deadline

    render_in = meta.get("render") if isinstance(meta.get("render"), dict) else {}
    render = {
        "verified": _bool(render_in, "verified", False, "render"),
        "artifact_hash": render_in.get("artifact_hash") or "",
        "tool": render_in.get("tool") or "",
        "evidence": _str_list(render_in, "evidence", "render"),
    }
    # Copy only supplied check and approval records. Dropping them blocks valid approved
    # paths as missing visual approval; never invent approvals.
    for flag in ("render_succeeded", "layout_checked", "visual_review_approved"):
        if flag in render_in:
            render[flag] = _bool(render_in, flag, False, "render")
    for text_field in ("visual_reviewer", "output_profile"):
        value = render_in.get(text_field)
        if value is not None:
            if not isinstance(value, str):
                raise ValueError(f"render.{text_field} must be a string (got {type(value).__name__})")
            render[text_field] = value

    package_in = meta.get("package") if isinstance(meta.get("package"), dict) else {}
    checks = dict(REQUIRED_PACKAGE_CHECKS)
    if isinstance(package_in.get("checks"), dict):
        checks.update(package_in["checks"])
    package = {
        "required": _bool(package_in, "required", mode == "submission", "package"),
        "inspected": _bool(package_in, "inspected", False, "package"),
        "artifact_hash": package_in.get("artifact_hash") or "",
        "tool": package_in.get("tool") or "",
        "checks": checks,
        "reviewer": package_in.get("reviewer") or "",
    }

    conflicts = _str_list(meta, "source_conflicts", "meta")
    conflicts.extend(_req_conflicts(meta))
    win_themes = _normalize_win_themes(meta, strict, warnings)

    audit: dict[str, Any] = {
        "mode": mode,
        "bid_decision": bid,
        "bid_conditions": _as_list(meta.get("bid_conditions")),
        "requirements": _normalize_requirements(meta, strict, warnings),
        "claims": _as_list(meta.get("claims")),
        "unresolved_tokens": _as_list(meta.get("unresolved_tokens")),
        "attachments": _as_list(meta.get("attachments")),
        "source_conflicts": conflicts,
        "inputs": _as_list(meta.get("inputs")),
        "defects": _as_list(meta.get("defects")),
        "checks": _normalize_checks(meta),
        # Require rendering and package checks by default only for submission candidates.
        # draft/review/analysis default to false so the Pink lead-map stage can reach DRAFT-READY.
        "artifact_required": _bool(meta, "artifact_required", mode == "submission", "meta"),
        "render": render,
        "package": package,
        "submission": submission,
        "eligibility": _as_list(meta.get("eligibility")),
        "flags": meta.get("flags") if isinstance(meta.get("flags"), dict) else {},
        "regulatory_checks": _as_list(meta.get("regulatory_checks")),
        "vendor_confirmations": _as_list(meta.get("vendor_confirmations")),
        "win_themes": win_themes,
    }
    # The numerical ledger supplies sums and ratios for gate recalculation; losing it
    # blocks submission as an arithmetic self-declaration without a ledger.
    if meta.get("numbers") is not None:
        audit["numbers"] = _as_list(meta.get("numbers"))
    # Classification and evaluation criteria change gate requirements; losing them lets public proposals
    # pass without evaluation criteria or hides reading-condition and slide-spec mismatches.
    if meta.get("context") is not None:
        if not isinstance(meta["context"], dict):
            raise ValueError("meta field must be an object: context")
        audit["context"] = meta["context"]
    if meta.get("evaluation_criteria") is not None:
        audit["evaluation_criteria"] = _as_list(meta.get("evaluation_criteria"))
    for field in ("proposal_archetype", "archetype_rationale"):
        if meta.get(field) is not None:
            if not isinstance(meta[field], str):
                raise ValueError(f"meta field must be a string: {field}")
            audit[field] = meta[field]
    if meta.get("sections") is not None:
        # Do not infer this from slides[]; that maps requirement responses, not the outline.
        # Treating partial mappings as an outline falsely reports existing sections as missing.
        audit["sections"] = _as_list(meta.get("sections"))
    if meta.get("evaluation_total") is not None:
        # Preserve totals other than 100, such as a separate price volume, or the gate requires 100.
        audit["evaluation_total"] = meta["evaluation_total"]
    if meta.get("artifact_mode"):
        audit["artifact_mode"] = meta["artifact_mode"]
    if warnings:
        audit["_builder_warnings"] = warnings
    # Optional trace fields (ignored by proposal_gate if unknown... actually unknown top-level is OK)
    for key in ("title", "buyer", "proposal_type"):
        if key in meta:
            audit[f"meta_{key}"] = meta[key]
    return audit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("meta", type=Path, help="Input meta JSON")
    parser.add_argument("-o", "--output", type=Path, help="Write audit JSON here")
    parser.add_argument("--strict", action="store_true",
                        help="Fail if approved requirements lack evidence_refs")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    try:
        meta = json.loads(args.meta.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_json_members)
        audit = build_audit(meta, strict=args.strict)
    except (OSError, ValueError, RecursionError) as exc:  # Includes JSONDecodeError and UnicodeDecodeError.
        print(f"error: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(audit, ensure_ascii=False, indent=2)
    if args.output:
        try:
            args.output.write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write {args.output}: {exc}", file=sys.stderr)
            return 2
        print(f"wrote {args.output}")
    else:
        print(text)
    if audit.get("_builder_warnings"):
        for w in audit["_builder_warnings"]:
            print(f"warning: {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
