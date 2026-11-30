"""Every tracked Python file must run on the oldest Python the project supports (3.10).

CI runs 3.10, but a developer machine usually has a newer Python, so a call that exists only in 3.11 or 3.12 passes
locally and fails in CI (PR #88: `TestCase.enterContext`, three jobs). This reads the source instead of running it:

- the syntax is parsed as 3.10 (`except*` and similar are refused);
- a quote of the same kind inside an f-string replacement field is refused (valid since 3.12 only);
- a list of standard-library names that were added after 3.10 is looked for in calls, attributes and imports.

The list is a denylist: it catches what is on it, not every newer API. A name that cannot be told apart from an older
one (`walk` on `os` versus on `Path`) is matched by the receiver. When CI finds a new case, add its name here.
"""
from __future__ import annotations

import ast
import io
import subprocess
import tokenize
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent

# attribute or method names that exist only after 3.10, with the version that added them
NEWER_ATTRIBUTES = {
    "enterContext": "3.11", "enterClassContext": "3.11", "enterAsyncContext": "3.11", "add_note": "3.11",
    "file_digest": "3.11", "getmembers_static": "3.11", "getLevelNamesMapping": "3.11", "NOFLAG": "3.11",
    "cbrt": "3.11", "exp2": "3.11", "TaskGroup": "3.11", "Runner": "3.11", "chdir": "3.11", "ExceptionGroup": "3.11", "BaseExceptionGroup": "3.11", "StrEnum": "3.11",
    "ReprEnum": "3.11", "tomllib": "3.11", "batched": "3.12", "splitroot": "3.12", "process_cpu_count": "3.13", "relative_to_walk_up": "3.12", "override": "3.12",
}
# names that are newer only on one receiver (the same word is old on another): attribute -> receivers that make it new
NEWER_ON_RECEIVER = {"UTC": {"datetime"}, "timeout": {"asyncio"}, "walk": {"Path", "PurePath", "path", "p", "root", "target"}}
# (`is_junction` is left off the list: this repository calls it behind `hasattr`, which is the correct 3.10 form)
# `from <module> import <name>` that does not exist in 3.10
NEWER_IMPORTS = {
    "typing": {"Self", "LiteralString", "Never", "assert_never", "assert_type", "reveal_type", "Required", "NotRequired",
               "Unpack", "TypeVarTuple", "dataclass_transform", "get_overloads", "clear_overloads", "override",
               "TypeAliasType", "ReadOnly", "TypeIs"},
    "enum": {"StrEnum", "ReprEnum", "verify", "member", "nonmember", "global_enum"},
    "datetime": {"UTC"},
    "contextlib": {"chdir"},
    "itertools": {"batched"},
    "asyncio": {"TaskGroup", "Runner", "timeout"},
}
NEWER_MODULES = {"tomllib": "3.11", "wsgiref.types": "3.11"}
NEWER_KEYWORDS = {"onexc": "3.12 (shutil.rmtree)"}


def read_tracked_python() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.py"], cwd=str(REPO),
                         capture_output=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {out.stderr.decode('utf-8', 'replace').strip()}")
    return [REPO / n for n in out.stdout.decode("utf-8", "replace").split("\0") if n and (REPO / n).is_file()]


def newer_than_310(source: str) -> list[str]:
    """What in this source needs a Python newer than 3.10 (empty when nothing on the lists is used)."""
    found: list[str] = []
    try:
        tree = ast.parse(source, feature_version=(3, 10))
    except SyntaxError as exc:
        return [f"line {exc.lineno}: syntax not valid in 3.10 ({exc.msg})"]
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Attribute):
            if node.attr in NEWER_ATTRIBUTES:
                found.append(f"line {line}: .{node.attr} needs {NEWER_ATTRIBUTES[node.attr]}")
            elif node.attr in NEWER_ON_RECEIVER:
                receiver = node.value
                if isinstance(receiver, ast.Call):
                    receiver = receiver.func
                name = receiver.id if isinstance(receiver, ast.Name) else getattr(receiver, "attr", "")
                if name in NEWER_ON_RECEIVER[node.attr]:
                    found.append(f"line {line}: {name}.{node.attr} needs 3.11 or later")
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                if alias.name in NEWER_IMPORTS.get(node.module, ()):
                    found.append(f"line {line}: from {node.module} import {alias.name} needs 3.11 or later")
            if node.module in NEWER_MODULES:
                found.append(f"line {line}: module {node.module} needs {NEWER_MODULES[node.module]}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in NEWER_MODULES:
                    found.append(f"line {line}: module {alias.name} needs {NEWER_MODULES[alias.name]}")
        elif isinstance(node, ast.keyword) and node.arg in NEWER_KEYWORDS:
            found.append(f"line {getattr(node.value, 'lineno', 0)}: keyword {node.arg}= needs {NEWER_KEYWORDS[node.arg]}")
    found.extend(_nested_quotes(source))
    return found


def _nested_quotes(source: str) -> list[str]:
    """An f-string whose replacement field holds a string quoted like the f-string itself: valid from 3.12 only."""
    found: list[str] = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return found
    stack: list[str] = []
    for token in tokens:
        name = tokenize.tok_name.get(token.type, "")
        if name == "FSTRING_START":
            stack.append(token.string[-1] if token.string[-1] in "'\"" else "")
        elif name == "FSTRING_END":
            if stack:
                stack.pop()
        elif name == "STRING" and stack:
            outer = stack[-1]
            if outer and token.string.lstrip("rbuRBU")[:1] == outer:
                found.append(f"line {token.start[0]}: a {outer} string inside an f-string quoted with {outer} needs 3.12")
    return found


class FloorScannerTests(unittest.TestCase):
    """Each rule must fire on a planted example and stay quiet on the 3.10 spelling."""

    def test_each_newer_construct_is_found(self):
        cases = {
            "self.enterContext(x)": "enterContext",
            "import tomllib": "tomllib",
            "from typing import Self": "Self",
            "from enum import StrEnum": "StrEnum",
            "from datetime import UTC": "UTC",
            "import datetime\ndatetime.UTC": "UTC",
            "import itertools\nitertools.batched([], 2)": "batched",
            "from pathlib import Path\nPath('.').walk()": "walk",
            "import shutil\nshutil.rmtree('x', onexc=print)": "onexc",
            "try:\n    pass\nexcept* ValueError:\n    pass": "syntax not valid",
            "x = 1\nprint(f\"{x + len(\"ab\")}\")": ("inside an f-string", "syntax not valid"),  # 3.10 and 3.11 refuse the parse
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                wanted = (expected,) if isinstance(expected, str) else expected
                self.assertTrue(any(w in finding for w in wanted for finding in newer_than_310(source)), newer_than_310(source))

    def test_the_3_10_spellings_are_quiet(self):
        quiet = [
            "import os\nfor a, b, c in os.walk('.'):\n    pass",
            "import datetime\ndatetime.timezone.utc",
            "from typing import Optional",
            "x = 1\nprint(f\"{x + len('ab')}\")",
            "import contextlib\nwith contextlib.ExitStack() as stack:\n    stack.enter_context(open('f'))",
            "name = 'a'\nprint(f'{name}' 'b')",
        ]
        for source in quiet:
            with self.subTest(source=source):
                self.assertEqual(newer_than_310(source), [])


class TrackedFilesRunOnTheFloorTests(unittest.TestCase):
    def test_no_tracked_python_file_needs_more_than_3_10(self):
        problems = []
        for path in read_tracked_python():
            for finding in newer_than_310(path.read_text(encoding="utf-8", errors="replace")):
                problems.append(f"{path.relative_to(REPO).as_posix()} {finding}")
        self.assertEqual(problems, [], "the project supports Python 3.10; write the 3.10 form or raise the floor on purpose")


if __name__ == "__main__":
    unittest.main()
