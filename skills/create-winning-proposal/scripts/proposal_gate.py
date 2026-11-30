#!/usr/bin/env python3
"""Return 0 only when a proposal audit JSON passes deterministic gates."""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


def _unique_json_members(pairs):
    """Reject ambiguous JSON at every object level without exposing input values."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


REQUIRED_FIELDS = {
    "mode", "bid_decision", "bid_conditions", "requirements", "claims",
    "unresolved_tokens", "attachments", "source_conflicts", "checks",
    "inputs", "defects", "artifact_required", "render", "package", "submission",
}
ARRAY_FIELDS = {
    "bid_conditions", "requirements", "claims", "unresolved_tokens",
    "attachments", "source_conflicts", "inputs", "defects",
}
OBJECT_FIELDS = {"checks", "render", "package", "submission"}
MODES = {"submission", "draft", "review", "analysis"}
BID_DECISIONS = {"bid", "conditional-bid", "intake-incomplete", "no-bid"}
INPUT_CLASSES = {"blocking", "non-blocking", "assumption"}
DEFECT_SEVERITIES = {"critical", "major", "minor", "note"}
ITEM_STATUSES = {"open", "closed"}
ARTIFACT_MODES = {"submission-candidate", "simulation-only"}
# An intentional stop decision is a decision memo, not a defect.
DECISION_STOP = {"no-bid", "intake-incomplete"}
REQUIRED_PACKAGE_CHECKS = {
    "metadata", "notes", "comments", "hidden-content", "embedded-files",
    "external-links", "macros", "stale-customer-data", "price-leakage",
}
ALWAYS_APPLICABLE_PACKAGE_CHECKS = ("metadata", "hidden-content", "stale-customer-data")
# Optional fields: validate only when present for backward compatibility.
OPTIONAL_ARRAY_FIELDS = {"regulatory_checks", "vendor_confirmations", "eligibility", "numbers"}
REGULATORY_STATUSES = {"met", "gap", "in-progress", "not-applicable"}
VENDOR_KINDS = {"support", "supply"}
# Convert fixed elapsed durations only; do not infer business-day/month/year hours without calendar evidence.
DURATION_HOURS = {"분": 1 / 60, "시간": 1.0, "일": 24.0, "주": 168.0}
CLAIM_KINDS = {"material", "commitment", "informational"}
# Real notices distinguish required/recommended/optional/conditional/reference strength; one mandatory bool
# gives recommended-length overruns the same weight as mandatory violations. Retain it for compatibility.
STRENGTHS = {"required", "recommended", "optional", "conditional", "informational"}
# Submission bundles contain multiple artifacts with different rules
# (named originals, anonymous copies, sealed prices, separate worksheets); roles activate those rules.
ATTACHMENT_ROLES = {"proposal", "proposal-anonymous", "price", "form", "certificate",
                    "presentation", "appendix", "other"}
# Anonymous submissions: residual bidder-identifying content can cause immediate disqualification.
ANONYMOUS_ROLES = {"proposal-anonymous"}
# Roles allowed to contain prices; many notices disqualify prices mixed into technical volumes.
PRICE_ROLES = {"price"}

# Outline archetypes must reflect engagement type. These three types are extracted from
# actual winning proposals and documented in references/proposal-structure.md.
# Do not invent unsupported outlines or force archetypes on unmapped engagements.
ARCHETYPES = {"build", "maintenance", "technical-response"}
ARCHETYPE_OF_ENGAGEMENT = {
    "build": "build",                    # Type A: implementation.
    "migrate": "build",                  # Migration also uses implementation outlines (current → target, transition, acceptance).
    "operate": "maintenance",            # Type B: maintenance and technical support.
    "service-improvement": "maintenance",
    "product-selection": "technical-response",  # Type C: technical response.
}
# Required archetype sections; omission loses an entire subject the engagement must address.
# Values come from proposal-structure.md; matching any section keyword satisfies the requirement.
ARCHETYPE_SECTIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "build": {
        "사업 범위": ("범위", "scope"),
        "구축 방안": ("구축", "구성도", "아키텍처", "설계"),
        "추진 일정": ("일정", "간트", "로드맵", "단계별"),
        "시험·검수": ("시험", "테스트", "검수", "검증"),
        "이행 조직": ("조직", "인력", "추진체계", "r&r"),
    },
    "maintenance": {
        "지원 범위·대상": ("지원 대상", "지원범위", "지원 범위", "대상 제품", "서비스 범위"),
        "지원 체계": ("지원 체계", "에스컬레이션", "1선", "조직"),
        "SLA": ("sla", "응답", "복구 시간", "서비스 수준"),
        "장애 대응": ("장애", "비상", "인시던트"),
    },
    "technical-response": {
        "요구 대응표": ("대응표", "조견표", "요구사항"),
        "제품·규격": ("제품", "규격", "사양", "명세"),
        "근거·증빙": ("근거", "증빙", "인증", "시험 성적"),
    },
}
MANDATORY_STRENGTHS = {"required", "conditional"}
STRENGTH_OF_MANDATORY = {True: "required", False: "optional"}


def requirement_strength(item: dict) -> str:
    """Requirement strength; derive from mandatory when absent (missing means mandatory, fail-closed)."""
    strength = item.get("strength")
    if isinstance(strength, str) and strength in STRENGTHS:
        return strength
    return STRENGTH_OF_MANDATORY[item.get("mandatory", True) is not False]
# Human-readable fields explaining a ledger item; at least one suffices.
LEDGER_TEXT_FIELDS = ("text", "label", "title", "summary", "description")
# Strict booleans: only JSON true is true. Reject strings such as "yes"/"pending"/"no"
# as schema errors, preventing P0 false passes caused by truthy nonempty strings.
STRICT_BOOL_FIELDS = {
    "bid_conditions": ("accepted",),
    "requirements": ("mandatory",),
    "claims": ("owner_approved",),
    "attachments": ("required", "present"),
    "vendor_confirmations": ("required", "present"),
    "eligibility": ("met", "curable", "mandatory"),
}
STRICT_BOOL_OBJECT_FIELDS = {
    "render": ("verified", "render_succeeded", "layout_checked", "visual_review_approved"),
    "package": ("required", "inspected"),
    "submission": ("cleared",),
}


def _true(value: object) -> bool:
    return value is True


# Placeholder evidence/hashes: 'TBD' and '[NEEDS INPUT]' are not evidence.
# 미정 is the word itself ("미정", "금액 미정", "일정미정"), not the last two syllables of a three-syllable name:
# "김미정 주무관" named a real reviewer and was refused as a placeholder. A name is one Hangul syllable, then 미정,
# at the start of a word.
_PLACEHOLDER_RE = re.compile(
    r"(?:^|[^A-Za-z])(?:tbd|tba|todo|n/?a|xxx+|\?\?+|lorem|placeholder|dummy)(?:$|[^A-Za-z])"
    r"|needs\s*input|입력\s*요망|(?:(?<![가-힣])|(?<=[가-힣]{2}))미정(?!산)|추후|확인\s*필요|○○○|OOO",
    re.IGNORECASE)


# A cell that says, as a whole, that there is nothing or that it will come later. '없음', 'none', '자료 없음' and
# '확인 예정' filled evidence_refs and counted as evidence. Only the whole cell is matched: '장애 없음 확인서 2026-05'
# names a document and stays.
_NOTHING_RE = re.compile(
    r"(?:no|none|null|nil|unknown|pending|tbd|tba|todo|n/?\.?a\.?"
    r"|not\s+(?:available|applicable|yet|provided|determined|confirmed|run|checked)"
    r"|to\s+be\s+(?:provided|determined|confirmed|added|supplied)"
    r"|(?:자료|증빙|근거|증적|해당|첨부|문서|파일|내용|사유|도구|담당자?|검토자?|승인자?)?\s*"
    r"(?:없\s*음|없다|없습니다|미확보|미제출|미첨부|미비|미상|미정|모름)"
    r"|(?:확인|제출|첨부|보완|확보|작성|추가|검토|승인|협의|발급|실행)?\s*(?:예정|대기|진행\s*중|중))",
    re.IGNORECASE)


def _is_placeholder(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return True
    if _NOTHING_RE.fullmatch(value.strip().strip("()[]<>.-·:;!~ \t")):
        return True
    return _PLACEHOLDER_RE.search(value) is not None


def _evidence_ok(values: object) -> bool:
    """At least one nonempty, non-placeholder string evidence reference."""
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        return False
    # A reference has to name something: '-', 'x' and '.' filled the field and named nothing.
    return any(isinstance(v, str) and not _is_placeholder(v) and len(re.sub(r"[\W_]+", "", v)) >= 2 for v in values)


class GateEnvironmentError(RuntimeError):
    """Execution environment error, such as PROPOSAL_GATE_NOW format; a usage error, not a gate decision."""


def reference_now() -> datetime:
    """Reference current time; inject PROPOSAL_GATE_NOW (ISO) for deterministic tests."""
    override = os.environ.get("PROPOSAL_GATE_NOW")
    if override:
        try:
            dt = datetime.fromisoformat(override.replace("Z", "+00:00"))
        except ValueError as exc:
            # Do not silently fall back to wall-clock time and pass tests against real time; raise explicit errors.
            raise GateEnvironmentError(f"PROPOSAL_GATE_NOW is not ISO datetime: {override!r}") from exc
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def deadline_in_future(value: str) -> bool:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt > reference_now()


def is_iso_datetime(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return "T" in value and parsed.tzinfo is not None
    except ValueError:
        return False


def _enum_ok(value: object, allowed: "set[str] | frozenset[str]") -> bool:
    """Check enumerated values; reject nonstrings such as lists/dicts without TypeError from unhashable `value in allowed` inputs."""
    return isinstance(value, str) and value in allowed


def validate_schema(data: object) -> list[str]:
    if not isinstance(data, dict):
        return ["audit root must be an object"]
    failures = [f"missing field: {name}" for name in sorted(REQUIRED_FIELDS - data.keys())]
    failures += [f"{name} must be an array" for name in sorted(ARRAY_FIELDS)
                 if name in data and not isinstance(data[name], list)]
    failures += [f"{name} must be an object" for name in sorted(OBJECT_FIELDS)
                 if name in data and not isinstance(data[name], dict)]
    if "artifact_required" in data and not isinstance(data["artifact_required"], bool):
        failures.append("artifact_required must be a boolean")
    if "artifact_mode" in data and not _enum_ok(data["artifact_mode"], ARTIFACT_MODES):
        failures.append(f"unsupported artifact_mode: {data['artifact_mode']}")
    for name in ("bid_conditions", "requirements", "claims", "attachments", "inputs", "defects"):
        if isinstance(data.get(name), list) and any(not isinstance(item, dict) for item in data[name]):
            failures.append(f"{name} entries must be objects")
    for condition in data.get("bid_conditions", []) if isinstance(data.get("bid_conditions"), list) else []:
        if isinstance(condition, dict) and not is_iso_datetime(condition.get("deadline")):
            failures.append(f"bid condition {condition.get('id', '?')} lacks ISO deadline with timezone")
    if "mode" in data and not _enum_ok(data["mode"], MODES):
        failures.append(f"unsupported mode: {data['mode']}")
    if "bid_decision" in data and not _enum_ok(data["bid_decision"], BID_DECISIONS):
        failures.append(f"unsupported bid_decision: {data['bid_decision']}")
    for item in data.get("inputs", []) if isinstance(data.get("inputs"), list) else []:
        if not isinstance(item, dict):
            continue
        if not _enum_ok(item.get("class"), INPUT_CLASSES):
            failures.append(f"input {item.get('id', '?')} has unsupported class: {item.get('class')}")
        if not _enum_ok(item.get("status"), ITEM_STATUSES):
            failures.append(f"input {item.get('id', '?')} has unsupported status: {item.get('status')}")
    for defect in data.get("defects", []) if isinstance(data.get("defects"), list) else []:
        if not isinstance(defect, dict):
            continue
        if not _enum_ok(defect.get("severity"), DEFECT_SEVERITIES):
            failures.append(
                f"defect {defect.get('id', '?')} has unsupported severity: {defect.get('severity')}")
        if not _enum_ok(defect.get("status"), ITEM_STATUSES):
            failures.append(f"defect {defect.get('id', '?')} has unsupported status: {defect.get('status')}")
        if _enum_ok(defect.get("severity"), {"critical", "major"}) and defect.get("status") == "closed":
            if not _evidence_ok(defect.get("closure_evidence")):
                failures.append(f"defect {defect.get('id', '?')} lacks closure evidence")
            if _is_placeholder(defect.get("reviewer")):  # "TBD" names nobody who closed it
                failures.append(f"defect {defect.get('id', '?')} lacks closure reviewer")
            if not is_iso_datetime(defect.get("closed_at")):
                failures.append(f"defect {defect.get('id', '?')} lacks ISO closed_at")
            if not isinstance(defect.get("reverified_scope"), list) or not defect["reverified_scope"]:
                failures.append(f"defect {defect.get('id', '?')} lacks reverified scope")
    package = data.get("package")
    if isinstance(package, dict) and "checks" in package and not isinstance(package["checks"], dict):
        failures.append("package checks must be an object")
    render = data.get("render")
    if isinstance(render, dict) and "evidence" in render and not isinstance(render["evidence"], list):
        failures.append("render evidence must be an array")
    for name in OPTIONAL_ARRAY_FIELDS:
        if name in data and not isinstance(data[name], list):
            failures.append(f"{name} must be an array")
        elif isinstance(data.get(name), list) and any(not isinstance(x, dict) for x in data[name]):
            failures.append(f"{name} entries must be objects")
    if "flags" in data and not isinstance(data["flags"], dict):
        failures.append("flags must be an object")
    for check in data.get("regulatory_checks", []) if isinstance(data.get("regulatory_checks"), list) else []:
        if isinstance(check, dict) and not _enum_ok(check.get("status"), REGULATORY_STATUSES):
            failures.append(f"regulatory check {check.get('id', '?')} has unsupported status: {check.get('status')}")
    for vc in data.get("vendor_confirmations", []) if isinstance(data.get("vendor_confirmations"), list) else []:
        if isinstance(vc, dict) and not _enum_ok(vc.get("kind"), VENDOR_KINDS):
            failures.append(f"vendor confirmation {vc.get('id', '?')} has unsupported kind: {vc.get('kind')}")
    # STRICT_BOOL_FIELDS validates eligibility met/curable booleans together.
    sub = data.get("submission")
    if isinstance(sub, dict) and "deadline" in sub and not is_iso_datetime(sub["deadline"]):
        failures.append("submission deadline must be ISO datetime with timezone")
    for list_name, keys in STRICT_BOOL_FIELDS.items():
        items = data.get(list_name)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in keys:
                if key in item and not isinstance(item[key], bool):
                    label = {"eligibility": "eligibility"}.get(list_name, list_name[:-1])
                    failures.append(
                        f"{label} {item.get('id', item.get('name', '?'))}."
                        f"{key} must be a boolean (got {item[key]!r})")
    for obj_name, keys in STRICT_BOOL_OBJECT_FIELDS.items():
        obj = data.get(obj_name)
        if not isinstance(obj, dict):
            continue
        for key in keys:
            if key in obj and not isinstance(obj[key], bool):
                failures.append(f"{obj_name}.{key} must be a boolean (got {obj[key]!r})")
    failures += validate_context(data.get("context"))
    for i, req in enumerate(data.get("requirements", []) if isinstance(data.get("requirements"), list) else []):
        # An unknown fit ('공백', 'G', a number) was not GAP, so the approved-but-not-met check never ran for it.
        if isinstance(req, dict) and req.get("fit") not in (None, "") \
                and not (isinstance(req["fit"], str) and req["fit"].strip().upper() in FIT_VALUES):
            failures.append(f"requirement {req.get('id', i)} has unsupported fit: {req['fit']!r} "
                            f"(allowed: {', '.join(sorted(FIT_VALUES))})")
        # A support cell the gate cannot read ('불가능', '지원 안 함') is not one of its words for "no", so it passed as met.
        if isinstance(req, dict) and read_support(req.get("support")) is None:
            failures.append(f"requirement {req.get('id', i)} has unreadable support: {req['support']!r} "
                            f"(write one of: {', '.join(SUPPORT_CODES)}; a remark may follow in brackets)")
        if isinstance(req, dict) and read_compliance(req.get("compliance")) is None:
            failures.append(f"requirement {req.get('id', i)} has unreadable compliance: {req['compliance']!r} "
                            f"(allowed: {', '.join(COMPLIANCE_VALUES)})")
        if not isinstance(req, dict) or "strength" not in req:
            continue
        rid = req.get("id", i)
        strength = req["strength"]
        if not _enum_ok(strength, STRENGTHS):
            failures.append(f"requirement {rid} has unsupported strength: {strength!r} "
                            f"(allowed: {', '.join(sorted(STRENGTHS))})")
            continue
        # When representations disagree, the gate cannot choose which is correct.
        if "mandatory" in req and isinstance(req["mandatory"], bool) \
                and (strength in MANDATORY_STRENGTHS) != req["mandatory"]:
            failures.append(f"requirement {rid} strength={strength} contradicts "
                            f"mandatory={req['mandatory']} — 한쪽을 지운다")
        if strength == "conditional" and _is_placeholder(req.get("condition")):
            failures.append(f"requirement {rid} is conditional but lacks a condition "
                            "— 어떤 조건에서 필수가 되는지 적는다")
    for claim in data.get("claims", []) if isinstance(data.get("claims"), list) else []:
        if isinstance(claim, dict) and "kind" in claim and not _enum_ok(claim["kind"], CLAIM_KINDS):
            failures.append(f"claim {claim.get('id', '?')} has unsupported kind: {claim['kind']}")
    # ID integrity enables ledger tracing and comparison. Missing IDs make defects unidentifiable,
    # while duplicate IDs mix evidence between entries.
    for name in ("requirements", "claims"):
        items = data.get(name)
        if not isinstance(items, list):
            continue
        seen: set[str] = set()
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            rid = item.get("id")
            if not isinstance(rid, str) or not rid.strip():
                failures.append(f"{name}[{i}] lacks a non-empty id")
            elif rid in seen:
                failures.append(f"duplicate id in {name}: {rid}")
            else:
                seen.add(rid)
            # Block hollow ledgers containing IDs without content. An approved R1 is verifiable only
            # if the record states what R1 means. Require content only for submission, allowing partial
            # draft ledgers so authors can run the gate during writing.
            if data.get("mode") == "submission" \
                    and not any(not _is_placeholder(item.get(f)) for f in LEDGER_TEXT_FIELDS):
                failures.append(
                    f"{name} {rid if isinstance(rid, str) and rid.strip() else i} lacks a "
                    f"human-readable text ({'/'.join(LEDGER_TEXT_FIELDS)} 중 하나에 내용을 적는다)")
            # informational is the only kind exempt from evidence checks; require an exemption reason
            # to prevent unsupported claims escaping through reclassification.
            if name == "claims" and _enum_ok(item.get("kind"), {"informational"}) \
                    and _is_placeholder(item.get("rationale")):
                failures.append(
                    f"claim {item.get('id', i)} is informational but lacks a rationale "
                    "— 근거 면제 사유를 적는다(주장이면 material/commitment로 분류한다)")
    return sorted(set(failures), key=failures.index)


_DIGEST_RE = re.compile(r"^(?:sha256:)?[0-9a-f]{64}$", re.IGNORECASE)


def is_digest(value: object) -> bool:
    """Check sha256:<64 hex> format; submission artifact_hash must be comparable with the actual file."""
    return isinstance(value, str) and _DIGEST_RE.match(value.strip()) is not None


def normalize_digest(value: object) -> str:
    """Normalize comparison hashes by stripping the prefix and lowercasing; invalid formats yield an empty string."""
    if not is_digest(value):
        return ""
    return str(value).strip().lower().removeprefix("sha256:")


def _exception_granted(item: object) -> bool:
    """Recognize buyer-authorized exceptions only with both approver and evidence."""
    if not isinstance(item, dict):
        return False
    return not _is_placeholder(item.get("granted_by")) and _evidence_ok(item.get("evidence"))


def _is_number(value: object) -> bool:
    """Accept only JSON numbers (excluding bool); the string "3,700,000,000" is not arithmetic input."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# Use tight absolute currency tolerances; relative tolerance confuses rounding with large errors
# and could allow an 18-million-won discrepancy on 3.7 billion won.
CURRENCY_UNITS = {"KRW", "원", "USD", "EUR", "JPY", "달러", "엔"}
CURRENCY_ABS_TOLERANCE = 1.0


def _is_finite(value: object) -> bool:
    import math
    try:
        return _is_number(value) and math.isfinite(float(value))
    except OverflowError:
        return False


# Money written in a larger unit (천원, 백만원, 억원) or with another spelling of the currency (won, ￦). These were not in
# CURRENCY_UNITS, so a total in 백만원 got the relative tolerance: 3,700 against components of 3,690 passed, a gap of
# ten million won.
_MONEY_WORDS = {"WON", "KRW", "USD", "EUR", "JPY", "₩", "￦", "$", "€", "¥", "원", "달러", "엔", "유로", "불"}
_SCALED_MONEY = re.compile(r"(?:^|[\s(/])(?:US\s?)?(천|만|십만|백만|천만|억|십억|백억|천억|조)\s?(?:원|달러|엔|유로|불|KRW|USD|WON)\)?$",
                           re.IGNORECASE)
_BASE_MONEY = re.compile(r"(?:^|[\s(/])(?:원|달러|엔|유로)\)?$")
_CODE = r"(?:KRW|USD|EUR|JPY|WON|[$€¥₩￦])"
_ENGLISH_SCALE = r"(?:thousand|million|billion|trillion|mn|bn|k|m|b)"
_ENGLISH_SCALED_MONEY = re.compile(rf"(?:{_CODE}\s*{_ENGLISH_SCALE}|{_ENGLISH_SCALE}\s*{_CODE})", re.IGNORECASE)
_RATE_SUFFIX = re.compile(r"\s*/\s*(?:월|년|연|일|식|인|명|건|회|month|year|mo|yr)$", re.IGNORECASE)


def money_unit(unit: object) -> str:
    """'base' for a currency unit, 'scaled' for money counted in thousands or more, '' for anything else."""
    text = str(unit if isinstance(unit, str) else "").strip()
    text = re.split("[(（[]", text, maxsplit=1)[0].strip() or text  # a remark after the unit: 백만원(VAT 별도)
    text = _RATE_SUFFIX.sub("", text)  # a rate is still money: 천원/월, 백만원/년
    if text in CURRENCY_UNITS or text.upper() in _MONEY_WORDS:
        return "base"
    if _SCALED_MONEY.search(text) or _ENGLISH_SCALED_MONEY.fullmatch(text):
        return "scaled"
    return "base" if _BASE_MONEY.search(text) else ""


def _last_place(values) -> float:
    """One step of the finest decimal place the values are written in, at most 1."""
    from decimal import Decimal
    places = 0
    for value in values:
        exponent = Decimal(str(value)).normalize().as_tuple().exponent
        if isinstance(exponent, int) and exponent < 0:
            places = max(places, min(-exponent, 9))
    return 10.0 ** -places


def _tolerance_for(item: dict, value: float, tol: float, parts: tuple = (), explicit: bool = False) -> float:
    """Choose tolerance by item type: absolute for money, relative otherwise.

    Money in its base unit may differ by one unit. Money in a larger unit may differ by one step of the last place written
    (1 for whole 백만원, 0.1 for 11.9억원): that is rounding, and anything larger is a wrong sum.
    """
    kind = money_unit(item.get("unit"))
    if kind == "base":
        return CURRENCY_ABS_TOLERANCE
    if kind == "scaled":
        if len(parts) < 2:
            return 1e-9  # one component and its total are the same figure; rounding cannot make them differ
        return _last_place((value, *parts)) * (1 + 1e-9)  # the step itself is allowed; float noise must not decide
    relative = max(tol * max(abs(value), 1), 1e-9)
    if explicit:
        return relative  # the author chose this tolerance for this entry
    # The default 0.5% of 10,000 명 is 50 persons: a wrong count, not rounding. Without a tolerance of its own an entry
    # may differ by one step of the last place written, as scaled money does.
    if len(parts) < 2:
        return min(relative, 1e-9)
    return min(relative, _last_place((value, *parts)) * (1 + 1e-9))


def _to_hours(item: dict) -> float | None:
    """Convert durations to hours; return None for non-duration units (do not compare)."""
    unit = str(item.get("unit", "")).strip()
    factor = DURATION_HOURS.get(unit)
    value = item.get("value")
    if factor is None or not _is_finite(value):
        return None
    return float(value) * factor


def check_numbers(entries: object) -> list[str]:
    """Recalculate numerical-ledger arithmetic. checks.arithmetic: true is a human self-declaration that cannot detect body text such as 100+200=900. Linked ledger components let this function recalculate sums and ratios.

    entry = {id, label, value, unit, source?, components?[ids], percent_of?, tolerance?}
"""
    failures: list[str] = []
    if not isinstance(entries, list):
        return ["numbers must be an array"]
    by_id: dict[str, dict] = {}
    for i, item in enumerate(entries):
        if not isinstance(item, dict):
            failures.append(f"numbers[{i}] must be an object")
            continue
        nid = item.get("id")
        if not isinstance(nid, str) or not nid.strip():
            failures.append(f"numbers[{i}] lacks a non-empty id")
            continue
        if nid in by_id:
            failures.append(f"duplicate id in numbers: {nid}")
            continue
        by_id[nid] = item
        if not _is_finite(item.get("value")):
            failures.append(f"number {nid} value must be a finite JSON number "
                            f"(got {item.get('value')!r})")
        if not isinstance(item.get("unit"), str) or not item["unit"].strip():
            failures.append(f"number {nid} lacks a unit")
        if _is_placeholder(item.get("label")):
            failures.append(f"number {nid} lacks a label")
        if "source" in item and _is_placeholder(item["source"]):
            failures.append(f"number {nid} has a source that names nothing: {item['source']!r}")
        if "match_label" in item and not isinstance(item["match_label"], bool):
            failures.append(f"number {nid} match_label must be a boolean")
    for nid, item in by_id.items():
        tol = item.get("tolerance", 0.005)
        if not _is_finite(tol) or tol < 0:
            failures.append(f"number {nid} tolerance must be a finite non-negative number")
            tol = 0.005
        if not isinstance(item.get("unit"), str):
            # Nonstring units were blocked above; continuing would insert unhashable dict/list values
            # into sets and crash the gate with TypeError.
            continue
        parts = item.get("components")
        if parts is not None:
            if not isinstance(parts, list) or not parts:
                failures.append(f"number {nid} components must be a non-empty array")
                continue
            missing = [p for p in parts if not isinstance(p, str) or p not in by_id]
            if missing:
                failures.append(f"number {nid} references unknown components: {missing}")
                continue
            if nid in parts:
                failures.append(f"number {nid} lists itself as a component — 검산이 성립하지 않는다")
                continue
            if not all(isinstance(by_id[p].get("unit"), str) for p in parts):
                continue  # Nonstring component units were already blocked above.
            units = {by_id[p].get("unit") for p in parts} | {item.get("unit")}
            if len(units) > 1:
                failures.append(f"number {nid} mixes units in a sum: {sorted(str(u) for u in units)}")
                continue
            if not all(_is_finite(by_id[p].get("value")) for p in parts) or not _is_finite(item.get("value")):
                continue
            try:
                total = sum(by_id[p]["value"] for p in parts)
                delta = abs(total - item["value"])
                allowed = _tolerance_for(item, item["value"], tol, tuple(by_id[p]["value"] for p in parts),
                                         explicit="tolerance" in item)
            except OverflowError:
                failures.append(f"number {nid} sum or tolerance exceeds the supported finite range")
                continue
            if not all(_is_finite(v) for v in (total, delta, allowed)):
                failures.append(f"number {nid} sum or tolerance exceeds the supported finite range")
            elif delta > allowed:
                failures.append(
                    f"number {nid} ({item.get('label', '')}) is {item['value']} but its components "
                    f"sum to {total} — 합계가 맞지 않는다")
        # SLA relationships require initial response ≤ ongoing response and longer times at lower severity;
        # checking values separately misses entries swapped during table transcription.
        for field, comparator, label in (("at_most", "<=", "이하"), ("at_least", ">=", "이상")):
            other_id = item.get(field)
            if other_id is None:
                continue
            if not isinstance(other_id, str) or other_id not in by_id:
                failures.append(f"number {nid} references unknown {field}: {other_id!r}")
                continue
            if other_id == nid:
                failures.append(f"number {nid} compares itself with {field}")
                continue
            other = by_id[other_id]
            mine = _to_hours(item)
            theirs = _to_hours(other)
            if any(v is not None and not _is_finite(v) for v in (mine, theirs)):
                failures.append(f"number {nid} duration conversion exceeds the supported finite range")
                continue
            if mine is None or theirs is None:
                # If fixed-time conversion is unavailable, compare only identical units.
                if item.get("unit") != other.get("unit"):
                    failures.append(
                        f"number {nid} cannot be compared with {other_id}: units differ "
                        f"({item.get('unit')!r} vs {other.get('unit')!r}) — "
                        "달력·업무시간 기준 없는 기간 환산은 하지 않는다")
                    continue
                mine, theirs = item.get("value"), other.get("value")
                if not (_is_finite(mine) and _is_finite(theirs)):
                    continue
            if (comparator == "<=" and mine > theirs) or (comparator == ">=" and mine < theirs):
                failures.append(
                    f"number {nid} ({item.get('label', '')}) must be {label} "
                    f"{other_id} ({other.get('label', '')}) but {item.get('value')}"
                    f"{item.get('unit')} vs {other.get('value')}{other.get('unit')} — "
                    "표를 옮기며 값이 뒤바뀌었는지 확인한다")
        base = item.get("percent_of")
        if base is not None:
            if not isinstance(base, str) or base not in by_id:
                failures.append(f"number {nid} references unknown percent_of: {base!r}")
                continue
            if item.get("unit") != "%":
                failures.append(f"number {nid} uses percent_of but its unit is not '%'")
                continue
            if base == nid:
                failures.append(f"number {nid} is a percentage of itself")
                continue
            share, whole = item.get("value"), by_id[base].get("value")
            amount = item.get("amount")
            # Uncomputable means unverified, not passed; silently skipping leaves ratios unchecked.
            if not _is_finite(amount):
                failures.append(f"number {nid} uses percent_of but lacks a finite 'amount' "
                                "(분자) — 검산할 수 없다")
            elif not _is_finite(whole) or whole == 0:
                failures.append(f"number {nid} percent_of {base} has a zero or non-numeric base "
                                "— 나눗셈이 성립하지 않는다")
            elif _is_finite(share):
                try:
                    expected = amount / whole * 100
                    delta, allowed = abs(expected - share), max(tol * max(abs(share), 1), 1e-9)
                except OverflowError:
                    failures.append(f"number {nid} ratio exceeds the supported finite range")
                    continue
                if not all(_is_finite(v) for v in (expected, delta, allowed)):
                    failures.append(f"number {nid} ratio or tolerance exceeds the supported finite range")
                elif delta > allowed:
                    failures.append(
                        f"number {nid} ({item.get('label', '')}) says {share}% but "
                        f"{amount}/{whole} = {expected:.4g}% — 비율이 맞지 않는다")
    return failures


# Classification uses multiple axes, not institution names alone; public hospitals and national
# universities overlap, and evidence needs vary by engagement and procurement stage.
BUYER_TYPES = {"public", "private", "education", "healthcare"}
ENGAGEMENTS = {"build", "operate", "migrate", "education", "consulting",
               "service-improvement", "product-selection", "policy"}
STAGES = {"explore", "internal-review", "rfp-response", "presentation", "final-submission"}
READING_MODES = {"screen-presentation", "print-evaluation", "individual-review", "appendix"}
CONSTRAINTS = {"sensitive-data", "business-continuity", "closed-network", "regulated-industry"}
# Reading conditions → deck_profiles; detect presentation decks using print-level density.
# Reading environments force specifications only when the environment determines them.
# Projected slides need back-row readability; printed evaluation needs evidence density within page limits.
# individual-review may mean an executive summary or detailed technical evaluation, so do not
# map environment alone to document role (reading environment ≠ document role).
READING_MODE_PROFILE = {
    "screen-presentation": "presentation",
    "print-evaluation": "detailed-submission",
}
SUBMISSION_STAGES = {"rfp-response", "final-submission"}
# Document kind and procurement stage are separate axes. RFI responses can still have qualification
# and format requirements; specify differences instead of disabling checks merely because of RFI.
RFX_TYPES = {"rfp", "rfi", "rfq"}
KNOWN_DECK_PROFILES = set(READING_MODE_PROFILE.values())


def validate_context(context: object) -> list[str]:
    """Validate classification-axis values; skip absent axes for backward compatibility."""
    if context is None:
        return []
    if not isinstance(context, dict):
        return ["context must be an object"]
    failures: list[str] = []
    buyers = context.get("buyer_types")
    if buyers is not None:
        if not isinstance(buyers, list) or not buyers:
            failures.append("context.buyer_types must be a non-empty array "
                            "(복수 속성 허용: 공공병원 → [\"public\", \"healthcare\"])")
        else:
            bad = [b for b in buyers if not _enum_ok(b, BUYER_TYPES)]
            if bad:
                failures.append(f"context.buyer_types has unsupported values: {bad} "
                                f"(allowed: {', '.join(sorted(BUYER_TYPES))})")
    for field, allowed in (("engagement", ENGAGEMENTS), ("stage", STAGES),
                           ("reading_mode", READING_MODES), ("rfx_type", RFX_TYPES)):
        value = context.get(field)
        if value is not None and not _enum_ok(value, allowed):
            failures.append(f"context.{field} has unsupported value: {value!r} "
                            f"(allowed: {', '.join(sorted(allowed))})")
    limits = context.get("constraints")
    if limits is not None:
        if not isinstance(limits, list):
            failures.append("context.constraints must be an array")
        else:
            bad = [c for c in limits if not _enum_ok(c, CONSTRAINTS)]
            if bad:
                failures.append(f"context.constraints has unsupported values: {bad} "
                                f"(allowed: {', '.join(sorted(CONSTRAINTS))})")
    return failures


_AS_OF_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?$")


def _is_iso_date(value: object) -> bool:
    """YYYY-MM or YYYY-MM-DD; free text such as '2026년 여름' is not a reference date."""
    return isinstance(value, str) and _AS_OF_RE.match(value.strip()) is not None


def _vendor_confirmed(data: dict, vendor: str) -> bool:
    """Check that the manufacturer's commitment was submitted; compare names ignoring case and whitespace."""
    want = vendor.strip().casefold()
    for vc in data.get("vendor_confirmations", []) if isinstance(
            data.get("vendor_confirmations"), list) else []:
        if not isinstance(vc, dict):
            continue
        if str(vc.get("vendor", "")).strip().casefold() == want and _true(vc.get("present")):
            return True
    return False


def check_outline(data: dict) -> list[str]:
    """Check that the outline archetype matches context.engagement and contains required sections. A mismatch indicates an implementation outline reused for maintenance. Do not force archetypes on unmapped training, consulting, or policy work without repository evidence; require justification if A/B/C is nevertheless selected."""
    failures: list[str] = []
    archetype = data.get("proposal_archetype")
    if archetype is not None and not _enum_ok(archetype, ARCHETYPES):
        return [f"proposal_archetype has unsupported value: {archetype!r} "
                f"(allowed: {', '.join(sorted(ARCHETYPES))})"]
    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    engagement = context.get("engagement")
    expected = ARCHETYPE_OF_ENGAGEMENT.get(str(engagement)) if engagement else None
    mode = data.get("mode")
    if archetype is None:
        if mode == "submission" and expected:
            failures.append(
                f"submission requires proposal_archetype — engagement={engagement}이면 "
                f"'{expected}' 목차가 표준이다(다르게 쓸 수 있으나 무엇을 썼는지 기록한다)")
        return failures
    explained = not _is_placeholder(data.get("archetype_rationale"))
    if expected and archetype != expected and not explained:
        failures.append(
            f"proposal_archetype '{archetype}' does not match engagement '{engagement}' "
            f"(expected '{expected}') — 사업 성격과 목차가 어긋난다. 발주처가 목차를 "
            "지정했다면 archetype_rationale에 근거를 적는다")
    elif engagement and not expected and not explained:
        failures.append(
            f"engagement '{engagement}' has no standard outline in this repository but "
            f"proposal_archetype '{archetype}' was used — archetype_rationale에 이 목차를 "
            "쓰는 이유를 적는다(IT 구축 목차를 교육·컨설팅 사업에 그대로 쓰지 않는다)")
    # Inspect outline ledgers when present; conversion populates titles from meta slides[], so the
    # documented workflow automatically activates these checks.
    sections = data.get("sections")
    if sections is None:
        return failures
    if not isinstance(sections, list):
        return failures + ["sections must be an array"]
    titles = " ".join(
        str(s.get("title", "")) if isinstance(s, dict) else str(s) for s in sections).lower()
    for label, keywords in ARCHETYPE_SECTIONS.get(archetype, {}).items():
        if not any(k in titles for k in keywords):
            failures.append(f"outline is missing a '{label}' section for the "
                            f"'{archetype}' archetype — 이 사업에서 반드시 답해야 할 항목이다")
    return failures


def check_attachments(data: dict) -> list[str]:
    """Submission-bundle ledger; submission includes multiple artifacts.

    항목 = {name, required?, present?, role?, format?, sha256?, copies?, channel?,
            anonymity_checked?, price_screened?, reviewer?}

Roles add rules: anonymous copies require identification checks and price-free artifacts require price screening. Without roles, check presence only for backward compatibility."""
    items = data.get("attachments")
    if not isinstance(items, list):
        return []
    mode = data.get("mode")
    failures: list[str] = []
    roles: dict[str, list[str]] = {}
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            failures.append(f"attachments[{i}] must be an object")
            continue
        name = item.get("name") or f"attachments[{i}]"
        if item.get("required", True) is not False and not _true(item.get("present")):
            failures.append(f"missing attachment: {name}")
        role = item.get("role")
        if role is not None:
            if not _enum_ok(role, ATTACHMENT_ROLES):
                failures.append(f"attachment {name} has unsupported role: {role!r} "
                                f"(allowed: {', '.join(sorted(ATTACHMENT_ROLES))})")
                continue
            roles.setdefault(role, []).append(name)
        digest = item.get("sha256")
        if digest is not None and not is_digest(digest):
            failures.append(f"attachment {name} sha256 must be a sha256 digest (got {digest!r})")
        if mode == "submission" and _true(item.get("present")) and digest is None:
            failures.append(f"attachment {name} is submitted without a sha256 "
                            "— 역할과 관계없이 검사한 파일의 해시를 남긴다")
        if "file" in item and (not isinstance(item["file"], str) or not item["file"].strip()):
            failures.append(f"attachment {name} file must be a non-empty string")
        for field in ("format", "channel", "reviewer"):
            if field in item and not isinstance(item[field], str):
                failures.append(f"attachment {name} {field} must be a string")
        copies = item.get("copies")
        if copies is not None and (not isinstance(copies, int) or isinstance(copies, bool) or copies < 1):
            failures.append(f"attachment {name} copies must be a positive integer (got {copies!r})")
        if mode != "submission" or not _true(item.get("present")) or role is None:
            continue
        # Submitted files need role-specific inspection records; absent records mean not inspected.
        if role in ANONYMOUS_ROLES:
            if not _true(item.get("anonymity_checked")):
                failures.append(
                    f"attachment {name} is an anonymous copy but anonymity_checked is not true "
                    "— 본문뿐 아니라 노트·문서속성·파일명의 식별 표기를 검사한다"
                    "(quality_gate.py --names)")
            if _is_placeholder(item.get("reviewer")):
                failures.append(f"attachment {name} is an anonymous copy without a reviewer "
                                "— 로고·그림 속 표기는 사람이 확인한다")
        if role not in PRICE_ROLES and not _true(item.get("price_screened")):
            failures.append(
                f"attachment {name} lacks a price screening record (price_screened) "
                "— 가격을 담으면 안 되는 산출물에 가격이 섞였는지 확인한다")
    if mode == "submission" and roles:
        # Anonymous-submission notices require both named originals and anonymous copies; one alone means
        # either an omitted counterpart or incomplete anonymization.
        if "proposal-anonymous" in roles and "proposal" not in roles:
            failures.append("bundle has an anonymous copy but no named original "
                            "— 기명 원본이 함께 요구되는지 공고를 확인한다")
        for role, names in roles.items():
            if role in {"proposal", "proposal-anonymous", "price"} and len(names) > 1:
                failures.append(f"bundle has {len(names)} attachments with role {role}: {names} "
                                "— 어느 파일이 제출본인지 하나로 정한다")
    return failures


def check_evaluation_criteria(data: dict) -> list[str]:
    """Evaluation-criteria ledger: the basis for public-proposal outlines, space, and evidence allocation.

    항목 = {id, label, weight, parent?, stage?, minimum_ratio?, minimum_score?,
            disclosed?(기본 true), source?}

disclosed defaults to true. Evaluation is not always a total of 100: technical 90 plus a separate price 10, quantitative 20 plus qualitative 80 under a technical stage, and sectional cutoffs can coexist. Top-level weights must sum to data.evaluation_total (default 100); child weights sum to their parent without double counting. Record undisclosed weights with disclosed:false and no invented 80:20 ratio. Preserve minimum_ratio/minimum_score without predicting evaluation scores."""
    entries = data.get("evaluation_criteria")
    if entries is None:
        return []
    if not isinstance(entries, list):
        return ["evaluation_criteria must be an array"]
    failures: list[str] = []
    total_scale = data.get("evaluation_total", 100)
    if not _is_finite(total_scale) or total_scale <= 0:
        failures.append(f"evaluation_total must be a positive number (got {total_scale!r})")
        total_scale = 100
    by_id: dict[str, dict] = {}
    for i, item in enumerate(entries):
        if not isinstance(item, dict):
            failures.append(f"evaluation_criteria[{i}] must be an object")
            continue
        cid = item.get("id")
        if not isinstance(cid, str) or not cid.strip():
            failures.append(f"evaluation_criteria[{i}] lacks a non-empty id")
            continue
        if cid in by_id:
            failures.append(f"duplicate id in evaluation_criteria: {cid}")
            continue
        by_id[cid] = item
        if _is_placeholder(item.get("label")):
            failures.append(f"evaluation criterion {cid} lacks a label")
        disclosed = item.get("disclosed", True)
        if not isinstance(disclosed, bool):
            failures.append(f"evaluation criterion {cid} disclosed must be a boolean")
            disclosed = True
        weight = item.get("weight")
        if disclosed:
            if not _is_finite(weight) or weight < 0:
                failures.append(f"evaluation criterion {cid} weight must be a non-negative number "
                                f"(got {weight!r}) — 배점이 공개되지 않았으면 disclosed:false로 적는다")
        elif weight is not None:
            failures.append(f"evaluation criterion {cid} is undisclosed but carries a weight "
                            f"({weight!r}) — 미공개 배점을 지어내지 않는다")
        ratio = item.get("minimum_ratio")
        if ratio is not None and (not _is_finite(ratio) or not 0 < ratio <= 1):
            failures.append(f"evaluation criterion {cid} minimum_ratio must be in (0, 1] "
                            f"(got {ratio!r}) — 85%는 0.85로 적는다")
        score = item.get("minimum_score")
        if score is not None:
            if not _is_finite(score) or score < 0:
                failures.append(f"evaluation criterion {cid} minimum_score must be a non-negative number")
            elif _is_finite(weight) and score > weight:
                failures.append(f"evaluation criterion {cid} minimum_score {score} exceeds its weight {weight}")
        for field in ("source", "stage", "method"):
            if field in item and not isinstance(item[field], str):
                failures.append(f"evaluation criterion {cid} {field} must be a string")
    # Parent-child hierarchy.
    for cid, item in by_id.items():
        parent = item.get("parent")
        if parent is None:
            continue
        if not isinstance(parent, str) or parent not in by_id:
            failures.append(f"evaluation criterion {cid} references unknown parent: {parent!r}")
            item["_bad_parent"] = True
            continue
        seen_chain = {cid}
        node = parent
        # The chain ends at an ancestor that is not in the ledger; that ancestor's own entry reports the unknown parent.
        while node is not None and node in by_id:
            if node in seen_chain:
                failures.append(f"evaluation criterion {cid} has a cyclic parent chain")
                item["_bad_parent"] = True
                break
            seen_chain.add(node)
            node = by_id[node].get("parent") if isinstance(by_id[node].get("parent"), str) else None

    def _weights(items: list[dict]) -> tuple[float, bool]:
        """Return (sum, whether every entry was disclosed and numeric)."""
        total, complete = 0.0, True
        for it in items:
            w = it.get("weight")
            if it.get("disclosed", True) is False or not _is_finite(w):
                complete = False
            else:
                total += w
        return total, complete

    top = [it for it in by_id.values() if it.get("parent") is None]
    children: dict[str, list[dict]] = {}
    for cid, it in by_id.items():
        if isinstance(it.get("parent"), str) and not it.get("_bad_parent"):
            children.setdefault(it["parent"], []).append(it)
    if top:
        total, complete = _weights(top)
        if complete and abs(total - total_scale) > 0.5:
            failures.append(
                f"evaluation_criteria top-level weights sum to {total:g}, not {total_scale:g} "
                "— 배점표를 그대로 옮겼는지 확인한다(가격 별책이면 evaluation_total로 만점을 적는다)")
    for pid, subs in children.items():
        parent_w = by_id[pid].get("weight")
        total, complete = _weights(subs)
        if complete and _is_finite(parent_w) and abs(total - parent_w) > 0.5:
            failures.append(
                f"evaluation criterion {pid} is {parent_w:g} but its sub-criteria sum to {total:g} "
                "— 하위 배점의 합이 상위 배점과 다르다")
    for it in by_id.values():
        it.pop("_bad_parent", None)
    # Map evaluation criteria to requirements; an unmapped criterion is an entirely unaddressed outline item.
    # Parents with children are covered through children; inspect leaves only.
    referenced: set[str] = set()
    for req in data.get("requirements", []) if isinstance(data.get("requirements"), list) else []:
        if isinstance(req, dict):
            for cid in _as_str_list(req.get("criterion_ids")):
                referenced.add(cid)
    unknown = sorted(referenced - set(by_id))
    if unknown:
        failures.append(f"requirements reference unknown evaluation criteria: {unknown}")
    leaves = {cid for cid in by_id if cid not in children}
    orphan = sorted(leaves - referenced)
    if by_id and orphan:
        failures.append(f"evaluation criteria with no requirement mapped: {orphan} "
                        "— 배점 항목에 대응하는 요구가 없다(목차 누락 가능성)")
    return failures


def _as_str_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str) and v.strip()]
    return []


UNSUPPORTED_CODES = {"X", "미지원", "NO", "N", "불가", "미수용", "부적합", "지원불가", "수용불가", "UNSUPPORTED"}
NOT_APPLICABLE_CODES = ("N/A", "NA", "해당없음", "해당 없음")
# Every cross a person types for "no". bulk_matrix.py read the multiplication sign as X while this gate did not, so a row the
# matrix counted as unsupported was accepted here as approved.
CROSS_MARKS = "✗✘✕✖×❌Ｘ"
FIT_VALUES = frozenset({"STRONG", "PARTIAL", "GAP"})
# What a support cell may say besides "no". The whole cell, up to a bracketed remark, has to be one of these: a cell is not
# read as supported because the word 지원 occurs in it ('미 지원', '지원 안 함'). bulk_matrix.py keeps the same aliases and
# a test compares the two lists in both directions.
SUPPORT_READINGS = {
    "O": ("O", "○", "Y", "YES", "지원", "수용", "FULL", "준수", "O 수용"),
    "부분": ("부분", "PARTIAL", "P", "◐", "△", "부분지원", "부분수용", "부분준수", "△ 부분"),
    "조건부": ("조건부", "CONDITIONAL", "C", "조건부준수", "△ 조건부"),
    "N/A": ("N/A", "NA", "해당없음", "해당 없음", "-"),
    "확인필요": ("확인필요", "TBD", "?", "검토"),
}
SUPPORT_CODES = ("O", "부분", "조건부", "X", "N/A", "확인필요")
_SUPPORT_BY_ALIAS = {alias: code for code, aliases in SUPPORT_READINGS.items() for alias in aliases}
# requirements-and-evidence.md names the same state `compliance` in the requirement ledger. The gate did not read the field,
# so `compliance: non-compliant` on an approved requirement passed.
COMPLIANCE_VALUES = {"compliant": "O", "partially-compliant": "부분", "non-compliant": "X",
                     "not-applicable": "N/A", "needs-confirmation": "확인필요"}


def read_compliance(value: object) -> str | None:
    """The support code a `compliance` value stands for: '' when absent, None when it is not one of the five words."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    text = "-".join(value.strip().lower().replace("_", " ").split())
    return COMPLIANCE_VALUES.get(text) if text else ""


def is_unsupported(value: object) -> bool:
    """Determine whether support notation means unsupported.

    'X', 'X 미수용', '미수용', '✗', '×', 'X(대안 제시)', 'X.' and '지원불가' are one state, so notation cannot bypass the
    approval consistency check. Not applicable is not unsupported, with or without a reason after it ('N/A (사유)').
    """
    if not isinstance(value, str):
        return False
    text = value.strip().upper()
    for mark in CROSS_MARKS:
        text = text.replace(mark, "X")
    text = re.sub(r"\s*/\s*", "/", text)
    if not text:
        return False
    for code in NOT_APPLICABLE_CODES:
        if text.startswith(code) and not text[len(code):len(code) + 1].isalnum():
            return False
    if text.startswith("NOT SUPPORTED"):
        return True
    # A bracket ends a code ('X(대안 제시)'); a full stop or colon only at the end of one, so 'X.509 지원' stays a product name.
    # The letters and cross marks are codes only before the bracket: in a remark they are text ('O (별첨 No. 3)',
    # 'O (10G × 2식)', 'O (Type X 장비)'), and reading them as "no" blocked a supported requirement. A Korean word for no
    # counts in the remark too ('O (일부 미지원)').
    head_words, remark_words = _no_words(text)
    return bool(head_words or remark_words)


def _no_words(text: str) -> tuple[set[str], set[str]]:
    """The words of 'no' found in the head of a normalised support cell and in its bracketed remark."""
    head, _, remark = re.sub(r"[\[（]", "(", text).partition("(")
    codes = {c.upper() for c in UNSUPPORTED_CODES}

    def words(part: str) -> set[str]:
        return {t.strip(" ·-.:;") for t in re.split(r"[\s/,()\[\]（）]+", part)} - {""}

    return words(head) & codes, words(remark) & {c for c in codes if not c.isascii()}


def _unsupported_cause(value: object) -> str:
    """Name the word in a bracketed remark that made the cell read as 'no', so the author can act on the message.

    A remark such as '(미지원 기능 없음)' has the same shape as '(미지원 보완책 없음)', the second of which is a real no, so the
    reading stays closed and the message says how to write it instead.
    """
    if not isinstance(value, str):
        return ""
    text = value.strip().upper()
    for mark in CROSS_MARKS:
        text = text.replace(mark, "X")
    head_words, remark_words = _no_words(re.sub(r"\s*/\s*", "/", text))
    if head_words or not remark_words:
        return ""
    return (f" — the remark contains {', '.join(sorted(remark_words))}, which reads as not supported; "
            "write the code alone (O) and move the remark to a field that is not read as support")


def read_support(value: object) -> str | None:
    """The state a support cell records: '' when absent, one of SUPPORT_CODES, or None when it cannot be read.

    "No" is read wherever a listed word for it stands in the cell and wins over anything else ('O (일부 미지원)' is X).
    Every other state needs the whole cell, up to a bracketed remark, to be a listed code. A cell outside both lists
    ('불가능', '미 지원', '지원 안 함', a number, a list) is not a blank and not a yes: the gate refuses it.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    text = value.strip().upper()
    if not text:
        return ""
    if is_unsupported(value):
        return "X"
    for mark in CROSS_MARKS:
        text = text.replace(mark, "X")
    text = re.sub(r"\s*/\s*", "/", text)
    for code in NOT_APPLICABLE_CODES:
        if text.startswith(code) and not text[len(code):len(code) + 1].isalnum():
            return "N/A"
    head = " ".join(re.split(r"[(\[（]", text, maxsplit=1)[0].split())
    if head not in _SUPPORT_BY_ALIAS:
        head = head.rstrip(" .:;·")
    return _SUPPORT_BY_ALIAS.get(head)


def readiness(data: dict, failures: list[str]) -> tuple[str, int]:
    """Return (display label, exit code), the shared decision point for purpose, stage, and blockers. CLI, explain, and score reports use it to prevent draft audits being described as submission-ready."""
    decision = str(data.get("bid_decision", ""))
    mode = str(data.get("mode", "")) or "draft"
    if any(str(f).startswith("DECISION_MEMO_ONLY") for f in failures):
        return "DECISION_MEMO_ONLY", 1
    if decision in DECISION_STOP and failures:
        return "DECISION_MEMO_ONLY", 1
    if failures:
        return "BLOCKED", 1
    if decision == "conditional-bid":
        return "CONDITIONAL-GO", 0
    return ("SUBMISSION-READY" if mode == "submission" else f"{mode.upper()}-READY"), 0


def _check_bid_decision(data: dict) -> list[str]:
    """Bid decision and its accepted conditions."""
    decision = data["bid_decision"]
    mode = data["mode"]
    failures: list[str] = []
    mode = data["mode"]
    if decision == "conditional-bid":
        if not data["bid_conditions"]:
            failures.append("conditional-bid requires conditions")
        for condition in data["bid_conditions"]:
            # An owner is someone who can be held to the deadline: "미정" or "TBD" is nobody.
            if _is_placeholder(condition.get("owner")) or not condition.get("deadline") \
                    or not _true(condition.get("accepted")):
                failures.append(f"bid condition {condition.get('id', '?')} is not accepted")
            elif not deadline_in_future(condition["deadline"]):
                failures.append(
                    f"bid condition {condition.get('id', '?')} deadline has passed: {condition['deadline']}")
        if mode == "submission":
            # Conditional status permits internal continuation, not external submission clearance.
            failures.append("submission mode requires bid_decision 'bid' (conditional-bid is internal only)")
    elif decision != "bid":
        failures.append("bid_decision must be 'bid' or accepted 'conditional-bid'")
    return failures


def _check_requirements(data: dict) -> list[str]:
    """Mandatory and recommended requirement ledger."""
    mode = data["mode"]
    failures: list[str] = []
    mandatory_count = 0
    for item in data["requirements"]:
        # Fail closed: missing strength means mandatory, preventing bypass by omission.
        strength = requirement_strength(item)
        if strength not in MANDATORY_STRENGTHS:
            # Recommendations may be declined, but submission records must explain why; otherwise a deliberate
            # recommended-length overrun cannot be distinguished from a forgotten requirement.
            if strength == "recommended" and mode == "submission" \
                    and item.get("state") != "approved" and _is_placeholder(item.get("rationale")):
                failures.append(f"recommended requirement {item.get('id', '?')} is not met "
                                "and lacks a rationale — 권장 사항을 따르지 않은 사유를 적는다")
            continue
        mandatory_count += 1
        if item.get("state") == "approved":
            # Avoid optimism: approved self-declarations need nonempty string evidence.
            if not _evidence_ok(item.get("evidence_refs")):
                failures.append(f"requirement {item.get('id', '?')} approved without evidence_refs")
            # Review status (approved) and compliance (support/fit) are separate axes. Confirming unsupported
            # status must not become confirmation that a mandatory requirement is satisfied.
            fit = str(item.get("fit", "")).strip().upper()
            if (is_unsupported(item.get("support")) or fit == "GAP"
                    or read_compliance(item.get("compliance")) == "X") \
                    and not _exception_granted(item.get("exception")):
                failures.append(
                    f"requirement {item.get('id', '?')} is approved but not met "
                    f"(support={item.get('support', '')!r}, fit={item.get('fit', '')!r}, "
                    f"compliance={item.get('compliance', '')!r}); "
                    "needs a buyer-granted exception with evidence" + _unsupported_cause(item.get("support")))
            # "Needs confirmation" is the one state that says the answer is not known yet. A reviewer cannot approve a
            # requirement whose own support cell says so, and no buyer exception clears it: the remedy is to confirm.
            elif "확인필요" in (read_support(item.get("support")), read_compliance(item.get("compliance"))):
                failures.append(
                    f"requirement {item.get('id', '?')} is approved while its support is unconfirmed "
                    f"(support={item.get('support', '')!r}, compliance={item.get('compliance', '')!r}) — "
                    "확인을 마친 뒤 support/compliance를 확정 값으로 고친다")
            continue
        # A mandatory requirement leaves the count only with a reason and a named reviewer; "TBD" is neither.
        if item.get("state") == "not-applicable" and not _is_placeholder(item.get("rationale")) \
                and not _is_placeholder(item.get("reviewer")):
            continue
        failures.append(f"requirement {item.get('id', '?')} is not approved")
    if mode == "submission" and mandatory_count == 0:
        failures.append("submission requires at least one mandatory requirement in the ledger")
    return failures


def _check_claims(data: dict) -> list[str]:
    """Material claims and commitments."""
    mode = data["mode"]
    failures: list[str] = []
    for claim in data["claims"]:
        # Missing kind means material, preventing bypass by omission.
        kind = claim.get("kind", "material")
        if kind not in {"material", "commitment"}:
            continue
        if not _enum_ok(claim.get("status"), {"supported", "qualified", "removed"}):
            failures.append(f"claim {claim.get('id', '?')} is unsupported")
        if kind == "commitment" and not _true(claim.get("owner_approved")):
            failures.append(f"commitment {claim.get('id', '?')} lacks owner approval")
        # Time-dependent lifecycle, EOL, version, and certification claims become outdated without
        # a reference date; require the document to state "기준: YYYY-MM".
        if _true(claim.get("time_sensitive")) and mode == "submission" \
                and not _is_iso_date(claim.get("as_of")):
            failures.append(
                f"claim {claim.get('id', '?')} is time-sensitive but lacks a valid 'as_of' date "
                "(YYYY-MM 또는 YYYY-MM-DD) — 라이프사이클·EOL·버전 주장은 기준일이 없으면 "
                "시간이 지나 거짓이 된다")
        # Third-party commitments cannot rely only on bidder evidence. Manufacturer SLAs and supply terms
        # apply only to the relevant contract/subscription tier; citing public documentation differs from
        # obtaining confirmation that it applies to this engagement.
        vendor = claim.get("depends_on_vendor")
        if vendor is not None and mode == "submission":
            if not isinstance(vendor, str) or not vendor.strip():
                failures.append(f"claim {claim.get('id', '?')} depends_on_vendor must be "
                                "a non-empty vendor name")
            elif not _vendor_confirmed(data, vendor):
                failures.append(
                    f"claim {claim.get('id', '?')} depends on {vendor} but no matching "
                    f"vendor_confirmation is present — 제조사 공개 문서 인용은 확약이 아니다"
                    "(vendor_confirmations에 present:true 항목을 둔다)")
        # Submission declarations of supported/qualified require actual evidence.
        # Status-only passing would release unsupported performance and experience claims.
        if mode == "submission" and _enum_ok(claim.get("status"), {"supported", "qualified"}) \
                and not _evidence_ok(claim.get("evidence_refs")):
            failures.append(
                f"claim {claim.get('id', '?')} is {claim.get('status')} without evidence_refs")
    return failures


def _check_open_items(data: dict) -> list[str]:
    """Open tokens, conflicts, inputs, defects, attachments, outline and required checks."""
    mode = data["mode"]
    failures: list[str] = []
    failures.extend(f"unresolved token: {token}" for token in data["unresolved_tokens"])
    failures.extend(f"source conflict: {item}" for item in data["source_conflicts"])

    for item in data["inputs"]:
        if item.get("class") == "blocking" and item.get("status") != "closed":
            failures.append(f"blocking input {item.get('id', '?')} is open")

    for defect in data["defects"]:
        if _enum_ok(defect.get("severity"), {"critical", "major"}) and defect.get("status") != "closed":
            failures.append(f"{defect.get('severity')} defect {defect.get('id', '?')} is open")

    failures.extend(check_attachments(data))
    failures.extend(check_outline(data))

    # Require submission filename/format/copy-count rules only in submission mode; enforcing them in
    # draft/review makes Pink/Red checkpoints unreachable. Consistency/arithmetic apply in every mode.
    required_checks = ("consistency", "arithmetic") + (("submission",) if mode == "submission" else ())
    for name in required_checks:
        if data["checks"].get(name) is not True:
            failures.append(f"check failed or missing: {name}")
    return failures


def _check_context_rules(data: dict) -> list[str]:
    """Rules that depend on buyer, stage, RFx type and reading conditions."""
    mode = data["mode"]
    failures: list[str] = []
    # Classification changes evidence requirements by institution, procurement stage, and reading conditions.
    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    buyers = {b for b in _as_str_list(context.get("buyer_types"))}
    stage_ctx = context.get("stage")
    limits = set(_as_str_list(context.get("constraints")))
    rfx = context.get("rfx_type", "rfp")
    if mode == "submission":
        # Missing submission classification disables every classification-dependent rule; absence is missing data,
        # not a valid value (draft/review retain backward compatibility).
        for field in ("buyer_types", "stage"):
            if context.get(field) is None:
                failures.append(f"submission requires context.{field} "
                                "— 분류가 없으면 공공 평가표·규격 대조 같은 검사가 조용히 꺼진다")
    failures.extend(check_evaluation_criteria(data))
    if rfx == "rfi":
        # RFI responses are not contract proposals; estimates must not become commitments.
        for claim in data["claims"]:
            if claim.get("kind") == "commitment":
                failures.append(f"claim {claim.get('id', '?')} is a commitment in an RFI response "
                                "— RFI에는 확약을 싣지 않는다(material + 추정 범위로 기술)")
    if "public" in buyers and rfx != "rfi" and (mode == "submission" or stage_ctx in SUBMISSION_STAGES):
        # Public-bid evaluation matrices guide outline, space, and evidence allocation; without one,
        # authors do not know which subjects carry scores.
        if not data.get("evaluation_criteria"):
            failures.append(
                "public procurement requires an evaluation_criteria ledger "
                "— 평가표(배점)를 옮겨 적고 각 요구를 criterion_ids로 연결한다")
    # Detect mismatches between reading conditions and actual slide specifications.
    expected_profile = READING_MODE_PROFILE.get(str(context.get("reading_mode", "")))
    actual_profile = data["render"].get("output_profile")
    if actual_profile is not None and not _enum_ok(actual_profile, KNOWN_DECK_PROFILES):
        failures.append(f"render.output_profile has unsupported value: {actual_profile!r} "
                        f"(allowed: {', '.join(sorted(KNOWN_DECK_PROFILES))})")
    elif expected_profile and actual_profile is None and mode == "submission":
        # Missing values formerly bypassed invalid-value checks; missing = uninspected = blocked, like layout_checked.
        # Require this only for submission because drafts may not yet have artifacts.
        failures.append(
            f"reading_mode={context.get('reading_mode')} expects deck profile "
            f"'{expected_profile}' but render.output_profile is missing "
            "— deck_check.py --emit-render 결과의 output_profile을 옮긴다")
    elif expected_profile and actual_profile is not None and actual_profile != expected_profile:
        failures.append(
            f"reading_mode={context.get('reading_mode')} expects deck profile "
            f"'{expected_profile}' but the artifact was built as '{actual_profile}' "
            "— 발표본과 상세본 규격이 뒤바뀌었는지 확인한다")
    if "sensitive-data" in limits and mode == "submission":
        checks = data["package"].get("checks", {})
        for name in ("metadata", "hidden-content", "stale-customer-data"):
            if isinstance(checks, dict) and checks.get(name) != "pass":
                failures.append(
                    f"context.constraints includes sensitive-data: package check {name} "
                    f"must be 'pass' (got {checks.get(name)!r})")
    return failures


def _check_number_ledger(data: dict) -> list[str]:
    """Arithmetic ledger."""
    mode = data["mode"]
    failures: list[str] = []
    # Recalculate arithmetic from the ledger. Submission cannot pass on checks.arithmetic=true
    # alone without a ledger; arithmetic completion without showing what was checked
    # is not verification.
    numbers = data.get("numbers")
    if numbers is not None:
        failures.extend(check_numbers(numbers))
        if mode == "submission" and isinstance(numbers, list) and not numbers:
            # An empty ledger does not remove arithmetic obligations. If no values need checking,
            # record that fact with supporting evidence.
            if not _evidence_ok(data.get("numbers_not_applicable")):
                failures.append(
                    "numbers ledger is empty — 금액·기간·수량이 없는 문서라면 "
                    "numbers_not_applicable에 사유를 기록한다")
    elif mode == "submission":
        failures.append(
            "checks.arithmetic is self-declared without a numbers ledger — "
            "금액·기간·수량을 numbers[]에 적으면 게이트가 합계·비율을 다시 계산한다")
    return failures


def _check_artifacts(data: dict) -> list[str]:
    """Render, package and submission evidence."""
    mode = data["mode"]
    failures: list[str] = []
    # Simulation artifacts are for internal inspection; never promote them to external submission readiness.
    if mode == "submission" and data.get("artifact_mode") == "simulation-only":
        failures.append("artifact_mode 'simulation-only' cannot clear submission "
                        "(use 'submission-candidate' with a real artifact)")
    # In submission mode, artifact_required cannot cancel verification obligations.
    # Prevent a single external input from bypassing all rendering and hash checks.
    artifact_required = data["artifact_required"] or mode == "submission"
    if artifact_required and not _true(data["render"].get("verified")):
        failures.append("render verification is missing or failed")
    if artifact_required and _true(data["render"].get("verified")):
        for field in ("artifact_hash", "tool"):
            if _is_placeholder(data["render"].get(field)):
                failures.append(f"render verification lacks {field}")
        if not _evidence_ok(data["render"].get("evidence")):
            failures.append("render verification lacks evidence")
    # Submission requires both automated layout inspection and human visual approval.
    # Rendering success (PDF conversion) is not design approval; never assume uninspected means passed.
    if mode == "submission":
        render_block = data["render"]
        if not _true(render_block.get("layout_checked")):
            # Prevent requirements disappearing when fields are removed (missing = uninspected = blocked).
            failures.append("layout check is missing — deck_check.py로 레이아웃을 검사하고 "
                            "render.layout_checked=true를 기록한다")
        if "render_succeeded" in render_block and _true(render_block.get("verified")) \
                and not _true(render_block.get("render_succeeded")):
            failures.append("render.verified=true contradicts render_succeeded=false "
                            "— 렌더가 실패했는데 검증 완료로 기록됐다")
        if not _true(render_block.get("visual_review_approved")):
            failures.append(
                "visual review is not approved — 렌더 썸네일을 사람이 확인한 뒤 "
                "render.visual_review_approved=true와 visual_reviewer를 기록한다")
        elif _is_placeholder(render_block.get("visual_reviewer")):
            failures.append("visual review lacks a named reviewer (render.visual_reviewer)")
    # Submission hashes must match actual files. Invalid hashes or render/package hashes
    # pointing to different files leave the reviewed artifact unidentified.
    if mode == "submission":
        render_hash = data["render"].get("artifact_hash")
        package_hash = data["package"].get("artifact_hash")
        for field, value in (("render", render_hash), ("package", package_hash)):
            if not is_digest(value):
                failures.append(
                    f"{field}.artifact_hash must be a sha256 digest for submission (got {value!r})")
        if is_digest(render_hash) and is_digest(package_hash) \
                and normalize_digest(render_hash) != normalize_digest(package_hash):
            failures.append("render and package artifact_hash differ — "
                            "두 검사가 서로 다른 파일을 대상으로 했다")
    package_required = _true(data["package"].get("required")) or mode == "submission"
    if package_required and not _true(data["package"].get("inspected")):
        failures.append("package inspection is missing or failed")
    if package_required and _true(data["package"].get("inspected")):
        for field in ("artifact_hash", "tool", "reviewer"):
            if _is_placeholder(data["package"].get(field)):
                failures.append(f"package inspection lacks {field}")
        if not data["package"].get("checks"):
            failures.append("package inspection lacks checks")
        for name, status in data["package"].get("checks", {}).items():
            if not _enum_ok(status, {"pass", "fail", "not-inspected", "not-applicable"}):
                failures.append(f"package check {name} has unsupported status: {status}")
            elif status == "fail" or (data["mode"] == "submission" and status == "not-inspected"):
                failures.append(f"package check {name} is {status}")
        if data["mode"] == "submission":
            for name in sorted(REQUIRED_PACKAGE_CHECKS - data["package"].get("checks", {}).keys()):
                failures.append(f"missing required package check: {name}")
            # Every file has properties, can hide content and can carry an earlier customer's data, so these three
            # cannot be waved off as not applicable; the other checks depend on the format and the proposal.
            for name in ALWAYS_APPLICABLE_PACKAGE_CHECKS:
                if data["package"].get("checks", {}).get(name) == "not-applicable":
                    failures.append(f"package check {name} cannot be not-applicable for a submission "
                                    "— 모든 파일에 해당하는 검사다. 검사한 뒤 pass 또는 fail로 적는다")
    if data["mode"] == "submission":
        if not _true(data["submission"].get("cleared")):
            failures.append("submission is not cleared")
        if not _evidence_ok(data["submission"].get("rehearsal_evidence")):
            failures.append("submission rehearsal evidence is missing")
        if _is_placeholder(data["submission"].get("receipt_plan")):
            failures.append("submission receipt plan is missing")
    return failures


def _check_deadline_and_eligibility(data: dict) -> list[str]:
    """Submission deadline and eligibility ledger."""
    decision = data["bid_decision"]
    failures: list[str] = []
    # Anti-optimism guard 1: deadline versus current time; submission requires a future deadline.
    deadline = data["submission"].get("deadline")
    if data["mode"] == "submission" and not deadline:
        failures.append("submission deadline is missing")
    elif deadline and is_iso_datetime(deadline) and not deadline_in_future(deadline):
        failures.append(f"submission deadline has passed: {deadline}")

    # Anti-optimism guard 3: quantitative eligibility; unmet and incurable forbids bids,
    # while unmet and curable permits only conditional-bid/no-bid. Submission requires a ledger.
    eligibility = data.get("eligibility", [])
    for e in eligibility:
        if data["mode"] == "submission" and _is_placeholder(e.get("criterion")):
            failures.append(f"eligibility {e.get('id', '?')} requires a non-placeholder criterion")
        if e.get("mandatory", True) is False or _true(e.get("met")):
            continue
        # Fail closed: missing curable means incurable, preventing omission-based bypass.
        if not _true(e.get("curable")):
            if decision != "no-bid":
                failures.append(
                    f"eligibility {e.get('id', '?')} unmet and incurable; bid not permitted")
        elif decision == "bid":
            failures.append(
                f"eligibility {e.get('id', '?')} unmet; requires conditional-bid or no-bid")
    if data["mode"] == "submission" and not eligibility:
        failures.append("submission requires eligibility ledger")
    return failures


def _check_confirmations(data: dict) -> list[str]:
    """Vendor confirmations and regulatory checks."""
    failures: list[str] = []
    # Required vendor_confirmations block when absent, addressing problematic pre-contract terms.
    for vc in data.get("vendor_confirmations", []):
        if vc.get("required", True) is not False and not _true(vc.get("present")):
            failures.append(f"vendor confirmation {vc.get('id', '?')} ({vc.get('kind', '?')}) is missing")

    # Regulatory completion evidence: explicit gap/in-progress blocks; met requires evidence.
    # Financial submissions with the financial flag enabled require a regulatory-check ledger.
    reg_checks = data.get("regulatory_checks", [])
    for check in reg_checks:
        # Optional, but a field that is present has to name something: "없음" as an owner is nobody, and as the requirement
        # it leaves the check without a subject.
        for key in ("owner", "requirement"):
            if key in check and _is_placeholder(check[key]):
                failures.append(f"regulatory check {check.get('id', '?')} has a {key} that names nothing: {check[key]!r}")
        status = check.get("status")
        if status in {"gap", "in-progress"}:
            failures.append(f"regulatory check {check.get('id', '?')} is {status}")
        elif status == "met" and not _evidence_ok(check.get("evidence")):
            failures.append(f"regulatory check {check.get('id', '?')} claims met without evidence")
    if data.get("flags", {}).get("financial") and data["mode"] == "submission" and not reg_checks:
        failures.append("financial submission requires regulatory_checks")
    return failures


def evaluate(data: dict) -> list[str]:
    """Return every blocker in a stable order; schema failures stop the remaining checks."""
    failures = validate_schema(data)
    if failures:
        return failures
    for check in (_check_bid_decision, _check_requirements, _check_claims, _check_open_items,
                  _check_context_rules, _check_number_ledger, _check_artifacts, _check_deadline_and_eligibility, _check_confirmations):
        failures.extend(check(data))
    if not failures and data["mode"] == "submission" and os.environ.get("PROPOSAL_GATE_NOW"):
        # The injected clock exists for tests. It may show that a deadline has passed; it must never clear a
        # submission, or one environment variable turns a missed deadline into a ready verdict.
        failures.append("PROPOSAL_GATE_NOW is set — a submission is cleared on the real clock only; "
                        "환경변수를 지우고 다시 실행한다")
    return failures




def remediation_hint(failure: str) -> str:
    """One-line corrective action per blocker, enabling authors to act immediately."""
    f = failure.lower()
    table = [
        ("approved without evidence_refs", "해당 요구에 근거(evidence_refs: 제안서 위치·산출물 해시)를 채운다"),
        ("deadline has passed", "마감이 지났다 — 제출 불가. 차기 공고 대응 또는 no-bid로 전환한다"),
        ("deadline is missing", "submission.deadline(ISO/tz)을 RFP 마감으로 채운다"),
        ("requires eligibility ledger", "eligibility 원장(기준·보유값·치유수단)을 작성한다"),
        ("incurable; bid not permitted", "치유 불가 자격 미달 — bid를 no-bid로 정정한다"),
        ("requires conditional-bid or no-bid", "치유 가능 미달 — accepted 조건을 단 conditional-bid로 바꾼다"),
        ("vendor confirmation", "제조사 기술지원·공급 확약서를 확보해 present=true로 갱신한다"),
        ("regulatory check", "해당 규제 항목을 met+증거로 완결하거나 gap을 해소한다"),
        ("missing attachment", "누락 필수 서식을 제출물에 포함한다"),
        ("missing required package check", "패키지 무결성 검사 항목을 수행해 결과를 기록한다"),
        ("is not approved", "해당 필수 요구를 검토자 승인(approved) 상태로 완결한다"),
        ("is not cleared", "제출 리허설·접수 증적 계획을 완료해 submission.cleared=true로 한다"),
        ("rehearsal evidence", "제출 파일 생성·업로드 리허설을 수행하고 증적을 남긴다"),
        ("receipt plan", "접수 확인(수신증) 캡처 계획을 채운다"),
        ("unresolved token", "미해결 토큰(NEEDS INPUT 등)을 실제 값으로 채운다"),
        ("source conflict", "수정공고·Q&A 우선순위로 충돌 값을 정리한다"),
        ("blocking input", "미결 blocking 입력을 확보해 closed 처리한다"),
        ("defect", "미해결 Critical/Major 결함을 조치·재검증한다"),
        ("owner approval", "커밋먼트(약속) 항목에 책임 owner 승인을 받는다"),
        ("must be 'bid'", "no-bid/intake-incomplete는 제출 대상이 아니다 — 결정 메모로 종료한다"),
        ("conditional-bid is internal only", "조건을 모두 해소한 뒤 bid_decision=bid로 정정하거나 mode=draft로 내부 진행한다"),
        ("at least one mandatory requirement", "요구 원장이 비었다 — RFP 필수 요구를 추출해 requirements에 채운다"),
        ("bid condition", "조건 owner·ISO 기한(미래)·accepted=true를 채우거나 기한을 재협의한다"),
    ]
    for key, hint in table:
        if key in f:
            return hint
    return "해당 항목을 audit-schema.md 기준으로 완결한다"


def explain_markdown(data: dict, schema_failures: list[str], failures: list[str],
                     label: str | None = None, document_verified: bool = False) -> str:
    """Explain gate results as actionable Markdown. Use a supplied label unchanged: unified_gate knows whether actual files were inspected, which the audit alone cannot establish. Recalculation previously produced AUDIT-VALID headings with submission-ready body text."""
    if schema_failures:
        lines = ["## 게이트 결과: INVALID AUDIT (스키마 오류)", "",
                 "| # | 스키마 오류 | 조치 |", "|---|---|---|"]
        for i, f in enumerate(schema_failures, 1):
            lines.append(f"| {i} | {f} | audit-schema.md의 필드 타입·필수값을 확인한다 |")
        return "\n".join(lines)
    decision = data.get("bid_decision")
    if not failures:
        # Labels and explanations share one decision; caller-supplied labels take precedence.
        label = label or readiness(data, failures)[0]
        mode = str(data.get("mode", "")) or "draft"
        if label == "SUBMISSION-READY" and document_verified:
            body = ("제출 가능. 모든 결정론적 게이트를 통과했고 실제 파일과 해시가 일치한다. "
                    "최종 수치·화면·패키지는 사람이 한 번 더 확인한다.")
        elif label == "SUBMISSION-READY":
            # This caller has not inspected files; audit-only checks cannot grant submission approval.
            body = ("audit의 결정론적 게이트는 통과했다. **실제 파일을 검사하지 않았으므로 "
                    "제출 승인이 아니다** — `unified_gate.py --doc <최종파일>`로 해시 대조를 받는다.")
        elif label == "AUDIT-VALID":
            body = ("audit 자체는 유효하다 — **제출 판정이 아니다.** 실제 문서를 검사하지 "
                    "않았으므로 제출 준비 상태로 볼 수 없다. `--doc <최종파일>`로 다시 실행한다.")
        elif label == "CONDITIONAL-GO":
            body = ("내부 계속 진행만 가능하다 — 외부 제출 클리어가 아니다. "
                    "조건 해소 후 mode=submission audit으로 다시 판정한다.")
        else:
            body = (f"{mode} 단계 게이트를 통과했다 — 내부 진행용이다. 제출 판정은 "
                    "mode=submission audit + 실제 파일 대조로 별도로 받는다.")
        return f"## 게이트 결과: {label}\n\n{body}"
    # no-bid/intake-incomplete are intentional stops presented as decision memos, not defects.
    if decision in DECISION_STOP:
        residual = [f for f in failures if "must be 'bid'" not in f.lower()
                    and "check failed or missing: submission" not in f.lower()]
        lines = [f"## 게이트 결과: DECISION_MEMO ({decision})", "",
                 f"이 audit은 **{decision}** 결정이다 — 제출하지 않는 것이 정상이며, 아래는 결함이 아니라 결정 근거다.",
                 "", "| # | 판단 근거 | 비고 |", "|---|---|---|"]
        basis = residual or ["자격·마감·필수 증빙 미충족으로 참여하지 않음"]
        for i, f in enumerate(basis, 1):
            lines.append(f"| {i} | {f} | 정상적인 불참/보류 결정 |")
        return "\n".join(lines)
    header = "## 게이트 결과: BLOCKED"
    if decision == "conditional-bid":
        header += "\n\n> 주의: `conditional-bid`이지만 미결 항목으로 **CONDITIONAL-GO → NO-GO 다운그레이드**됨. 아래를 해소하면 CONDITIONAL-GO로 회복된다."
    lines = [header, "", "| # | 차단 사유 | 조치 |", "|---|---|---|"]
    for i, f in enumerate(failures, 1):
        lines.append(f"| {i} | {f} | {remediation_hint(f)} |")
    return "\n".join(lines)


def _utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str]) -> int:
    import argparse
    _utf8_console()
    ap = argparse.ArgumentParser(
        prog="proposal_gate.py",
        description="Deterministic proposal submission gate. exit 0=READY/CONDITIONAL-GO, "
                    "1=BLOCKED/DECISION_MEMO, 2=invalid audit or usage error.")
    ap.add_argument("audit", type=Path, help="audit JSON (see references/audit-schema.md)")
    ap.add_argument("--explain", action="store_true", help="print Markdown remediation table")
    try:
        ns = ap.parse_args(argv[1:])
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    explain = ns.explain
    try:
        data = json.loads(ns.audit.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_json_members)
    except (OSError, ValueError, RecursionError) as exc:  # Includes JSONDecodeError and UnicodeDecodeError.
        print(f"invalid audit file: {exc}", file=sys.stderr)
        return 2
    schema_failures = validate_schema(data)
    try:
        failures = [] if schema_failures else evaluate(data)
    except GateEnvironmentError as exc:
        print(f"gate environment error: {exc}", file=sys.stderr)
        return 2
    if explain:
        print(explain_markdown(data, schema_failures, failures))
        return 2 if schema_failures else (1 if failures else 0)
    if schema_failures:
        print("INVALID AUDIT")
        for failure in schema_failures:
            print(f"- {failure}")
        return 2
    if failures:
        decision = data.get("bid_decision")
        # S5: show no-bid/intake-incomplete as intentional stops even in the default CLI without explain.
        if decision in DECISION_STOP:
            print("DECISION_MEMO")
            for failure in failures:
                if failure == "bid_decision must be 'bid' or accepted 'conditional-bid'":
                    print(
                        f"- DECISION_MEMO_ONLY: bid_decision={decision}; "
                        "full proposal drafting blocked; deliver decision memo only")
                else:
                    print(f"- {failure}")
        else:
            print("BLOCKED")
            for failure in failures:
                print(f"- {failure}")
        return 1
    if data.get("bid_decision") == "conditional-bid":
        print("CONDITIONAL-GO")
        print("internal continuation only — not external submission clearance")
    else:
        print("READY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
