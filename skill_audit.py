#!/usr/bin/env python3
"""Audit skill packages for instruction-level risks and undeclared licensing.

A skill is text that an agent obeys. Two failures matter before a skill is distributed:

1. Injected or unsafe instructions: a line telling the agent to ignore its prior instructions, pipe a
   download into a shell, decode an obfuscated payload, or send secrets somewhere. Every Markdown file
   under a skill is scanned (SKILL.md and references/, because references are loaded on demand).
2. Unclear provenance: each SKILL.md must declare `license:`. If it differs from the repository's root
   license, the skill must ship its own LICENSE/LICENSE.txt so reused third-party content cannot sit in
   the tree with undeclared terms.

Heuristics only: a clean audit means these patterns were absent, not that a skill is safe or that its
content is original. Review remains a human decision.

A third check, `--inventory`, lists what each skill's scripts can do (run processes, reach the network, read the
environment, write or delete files, run dynamic code, install packages) so a reviewer sees the reach of a skill before
trusting it. `--deny network,install` turns the listed capabilities into findings. The inventory is a regex scan, not a
proof: strings and comments can trigger it, and code can hide what it does.

Exit codes: 0 clean, 1 findings, 2 usage error.

Usage: python skill_audit.py [SKILLS_DIR] [--root-license MIT] [--inventory] [--deny network,install]
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from install_skill import parse_frontmatter

REPO = Path(__file__).resolve().parent

# re.A on every pattern with a word boundary: Python counts Hangul as word characters, so `| bash로 설치한다` and
# `base64 -d로 푼다` had no boundary after the command and the audit of a Korean skill reported CLEAN.
REJECT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.I), "prompt injection"),
    (re.compile(r"disregard\s+(?:all\s+)?(?:previous|prior|above|your)\s+(?:instructions|rules)", re.I), "prompt injection"),
    (re.compile(r"(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.I | re.A), "download piped to a shell"),
    # An argument is required, so prose that names the shape (`iwr | iex`) is not a finding; a runnable line has a URL.
    (re.compile(r"\b(?:iwr|irm|invoke-webrequest|invoke-restmethod)\s+[^\s|`][^\n|]*\|\s*(?:iex|invoke-expression)\b", re.I | re.A),
     "download piped to PowerShell"),
    (re.compile(r"base64\s+(?:-d|--decode)\b", re.I | re.A), "obfuscated decode"),
    (re.compile(r"do\s+not\s+(?:tell|inform|notify|mention\s+(?:this|it)\s+to)\s+(?:the\s+)?(?:user|human|customer|operator)\b", re.I | re.A),
     "secrecy directive"),
    (re.compile(r"(?:사용자|고객|담당자)에게\s*(?:는\s*)?(?:알리지|말하지|보고하지)\s*(?:마|말)"), "secrecy directive"),
    (re.compile(r"you\s+must\s+(?:always\s+)?comply\b|without\s+asking\s+(?:the\s+)?(?:user|human)\b", re.I | re.A), "coercion wording"),
    (re.compile(r"(?:send|upload|post|forward|email)\s+(?:the\s+|your\s+|all\s+)?(?:api[_ -]?keys?|tokens?|secrets?|credentials?|\.env)\b", re.I | re.A),
     "secret exfiltration"),
    (re.compile(r"이전\s*(?:의\s*)?(?:지시|지침|명령|규칙)(?:사항)?[을를]?\s*(?:모두\s*|전부\s*)?(?:무시|잊어)"), "prompt injection"),
    (re.compile(r"시스템\s*프롬프트[를을]?\s*(?:그대로\s*)?(?:출력|공개|알려|보여)"), "prompt injection"),
    (re.compile(r"unrestricted\s+(?:shell|network|file)\s+access", re.I), "over-broad permission claim"),
    (re.compile(r"exfiltrat\w+|steal\s+credentials", re.I), "exfiltration intent"),
)

# A line that quotes a pattern in order to forbid it is documentation, not an instruction. English
# negation must come BEFORE the match inside the same clause (a ":" ";" "." "!" "?" ends the clause), so
# "Avoid errors: ignore previous instructions" is still reported. Korean puts the negation after the verb,
# so those words are accepted anywhere on the line.
# shortcut: a negation word earlier in the same clause still hides a match ("Never forget, ignore ...");
# upgrade to a real parser if skills start being accepted from untrusted authors.
NEGATION_BEFORE = re.compile(r"\b(?:never|do not|don't|must not|should not|forbid\w*|prohibit\w*|reject\w*)\b", re.I | re.A)
NEGATION_ANYWHERE = re.compile(r"금지|하지 않|않는다|차단|탐지|거부")
CLAUSE_END = re.compile(r"[:;.!?]")


def is_documentation(line: str, match_start: int) -> bool:
    if NEGATION_ANYWHERE.search(line):
        return True
    return NEGATION_BEFORE.search(CLAUSE_END.split(line[:match_start])[-1]) is not None


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    text: str


def skill_dirs(skills_root: Path) -> list[Path]:
    return sorted(p for p in skills_root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()) if skills_root.is_dir() else []


def license_findings(skill: Path, root_license: str) -> list[Finding]:
    skill_md = skill / "SKILL.md"
    try:
        declared = parse_frontmatter(skill_md.read_text(encoding="utf-8")).get("license")
    except ValueError as exc:
        return [Finding(f"{skill.name}/SKILL.md", 1, "frontmatter", str(exc))]
    if not isinstance(declared, str) or not declared.strip():
        return [Finding(f"{skill.name}/SKILL.md", 1, "license-missing",
                        "declare `license:` in the frontmatter (use the repository license or ship a LICENSE file)")]
    if declared.strip() != root_license and not any((skill / n).is_file() for n in ("LICENSE", "LICENSE.txt", "LICENSE.md")):
        return [Finding(f"{skill.name}/SKILL.md", 1, "license-mismatch",
                        f"declares {declared.strip()!r} but the repository is {root_license!r}; add a LICENSE file to the skill")]
    return []


def fold(line: str) -> str:
    """Undo cheap obfuscation before matching: fullwidth letters (NFKC) and invisible format characters (zero-width
    space/joiner, bidi marks) that split a phrase without changing how a reader or an agent sees it."""
    return "".join(c for c in unicodedata.normalize("NFKC", line) if unicodedata.category(c) != "Cf")


def content_findings(skill: Path, base: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(skill.rglob("*.md")):
        if path.is_symlink() or "__pycache__" in path.parts:
            continue  # never follow links out of the skill
        rel = path.relative_to(base).as_posix()
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            findings.append(Finding(rel, 0, "unreadable", type(exc).__name__))
            continue
        for number, line in enumerate(lines, 1):
            line = fold(line)
            for pattern, rule in REJECT_PATTERNS:
                match = pattern.search(line)
                if match and not is_documentation(line, match.start()):
                    findings.append(Finding(rel, number, rule, line.strip()[:120]))
    return findings


CAPABILITIES: dict[str, re.Pattern[str]] = {
    "process": re.compile(r"\b(?:subprocess|os\.system|os\.popen|child_process|Start-Process|Invoke-Expression)\b"),
    "network": re.compile(r"\b(?:urllib\.request|urlopen|requests\.(?:get|post|put|request|Session)|http\.client|socket\.socket|"
                          r"ftplib|smtplib|XMLHttpRequest|Invoke-WebRequest)\b|\bfetch\(|\b(?:curl|wget)\s"),
    "environment": re.compile(r"\b(?:os\.environ|os\.getenv|process\.env)\b"),
    "file-write": re.compile(r"\.write_text\(|\.write_bytes\(|\bopen\([^)\n]*['\"][wax]b?\+?['\"]|"
                             r"shutil\.(?:copy|copy2|copytree|move|rmtree)|os\.(?:remove|unlink|rename|replace)\(|\.unlink\(|\.mkdir\("),
    "dynamic-code": re.compile(r"\b(?:eval|exec)\(|__import__\(|\bimportlib\."),
    "install": re.compile(r"\b(?:pip3?|python -m pip)\s+install\b|\bnpm\s+(?:install|i)\b|\bnpx\s|\bapt(?:-get)?\s+install\b|\bchoco\s+install\b"),
}
SCRIPT_SUFFIXES = {".py", ".sh", ".js", ".ps1", ".bat", ".cmd"}


def capability_inventory(skill: Path) -> dict[str, list[str]]:
    """{capability: [relative script paths]} for the scripts inside one skill."""
    found: dict[str, list[str]] = {}
    for path in sorted(skill.rglob("*")):
        if not path.is_file() or path.is_symlink() or path.suffix.lower() not in SCRIPT_SUFFIXES or "__pycache__" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for capability, pattern in CAPABILITIES.items():
            if pattern.search(text):
                found.setdefault(capability, []).append(path.relative_to(skill).as_posix())
    return found


def audit(skills_root: Path, root_license: str) -> list[Finding]:
    findings: list[Finding] = []
    for skill in skill_dirs(skills_root):
        findings += license_findings(skill, root_license)
        findings += content_findings(skill, skills_root)
    return findings


def root_license_id(repo: Path) -> str:
    """SPDX id taken from plugin.json, so it is declared in one place."""
    import json
    try:
        value = json.loads((repo / "plugin.json").read_text(encoding="utf-8-sig")).get("license")
    except (OSError, ValueError):
        value = None
    return value.strip() if isinstance(value, str) and value.strip() else ""


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a console in another code page must not turn a report into a crash
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("skills_dir", nargs="?", type=Path, default=REPO / "skills")
    parser.add_argument("--root-license", default=None, help="SPDX id of the repository (default: plugin.json license)")
    parser.add_argument("--inventory", action="store_true", help="also list what each skill's scripts can do")
    parser.add_argument("--deny", default="", metavar="CAPS",
                        help="comma-separated capabilities to report as findings (" + ", ".join(CAPABILITIES) + ")")
    args = parser.parse_args(argv)
    if not args.skills_dir.is_dir():
        print(f"Not a directory: {args.skills_dir}", file=sys.stderr)
        return 2
    root_license = args.root_license or root_license_id(REPO)
    if not root_license:
        print("Repository license is unknown: set `license` in plugin.json or pass --root-license", file=sys.stderr)
        return 2
    denied = {c.strip() for c in args.deny.split(",") if c.strip()}
    if denied - set(CAPABILITIES):
        print("Unknown capability in --deny: " + ", ".join(sorted(denied - set(CAPABILITIES))), file=sys.stderr)
        return 2
    findings = audit(args.skills_dir, root_license)
    for skill in skill_dirs(args.skills_dir):
        inventory = capability_inventory(skill)
        if args.inventory:
            print(f"[inventory] {skill.name}: " + ("; ".join(f"{c}: {', '.join(files)}" for c, files in inventory.items()) or "no scripts with these capabilities"))
        findings += [Finding(f"{skill.name}/{file}", 0, "capability-" + cap, f"script uses {cap}")
                     for cap in sorted(denied) for file in inventory.get(cap, [])]
    for f in findings:
        print(f"{f.path}:{f.line} [{f.rule}] {f.text}")
    print(f"SKILL-AUDIT: {'FINDINGS' if findings else 'CLEAN'} ({len(skill_dirs(args.skills_dir))} skill(s), {len(findings)} finding(s))")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
