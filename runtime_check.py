#!/usr/bin/env python3
"""Report which optional runtime pieces are present.

Prints JSON with ready, missing and probe_failures. A minimal in-memory PPTX creation and command version probes
are attempted; successful probes do not guarantee a later render or access to customer files.
Exit 0 only when nothing is missing and probes pass. Mirrors requirements.txt: only python-pptx and Pillow are Python
dependencies; LibreOffice (soffice) is optional and its absence only turns the render check into NOT INSPECTED.

Usage:
    python runtime_check.py
    python runtime_check.py --python-only
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys

MODULES = ["pptx", "PIL"]
COMMANDS = [("soffice", "libreoffice"), ("pdftoppm",)]  # any name in a group satisfies it
# LibreOffice's Windows installer does not add itself to PATH, so a PATH-only lookup reported "no renderer" on a
# machine that has one. Every script that renders uses this same lookup (pinned by test_analysis_findings.py).
WINDOWS_SOFFICE = (r"C:\Program Files\LibreOffice\program\soffice.exe",
                   r"C:\Program Files (x86)\LibreOffice\program\soffice.exe")


def find_soffice() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice") or next((p for p in WINDOWS_SOFFICE if os.path.isfile(p)), None)


def locate(group: tuple[str, ...]) -> str | None:
    """The executable for a command group, found the way the scripts that run it find it."""
    return find_soffice() if "soffice" in group else next((shutil.which(n) for n in group if shutil.which(n)), None)


def missing(python_only: bool = False) -> list[str]:
    absent = [f"python:{name}" for name in MODULES if importlib.util.find_spec(name) is None]
    if not python_only:
        absent += [f"command:{group[0]}" for group in COMMANDS if not locate(group)]
    return absent


def probe(python_only: bool = False) -> list[str]:
    """Exercise tools without customer data; no result proves future execution or rendering quality."""
    failures = []
    if importlib.util.find_spec("pptx") is not None:
        try:
            result = subprocess.run([sys.executable, "-c", "from io import BytesIO; from pptx import Presentation; Presentation().save(BytesIO())"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            if result.returncode:
                failures.append("probe:pptx")
        except (OSError, subprocess.TimeoutExpired):
            failures.append("probe:pptx")
    if not python_only:
        for group in COMMANDS:
            executable = locate(group)
            if executable:
                try:
                    result = subprocess.run([executable, "-v" if group[0] == "pdftoppm" else "--version"],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                    if result.returncode:
                        failures.append(f"probe:{group[0]}")
                except (OSError, subprocess.TimeoutExpired):
                    failures.append(f"probe:{group[0]}")
    return failures


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a console in another code page must not turn a report into a crash
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-only", action="store_true", help="skip the LibreOffice and Poppler command checks")
    python_only = parser.parse_args(argv).python_only
    absent = missing(python_only)
    failures = probe(python_only)
    print(json.dumps({"ready": not absent and not failures, "missing": absent, "probe_failures": failures}, ensure_ascii=False))
    return 1 if absent or failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
