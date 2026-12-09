"""A test module must not read the clock while it is being imported.

A constant such as ``TODAY = datetime.now(UTC).date()`` is fixed when pytest
collects the module. If collection happens before UTC midnight and the test runs
after it, the test and the code under test disagree about the day. Read the clock
inside the test, or take ``SUITE_CLOCK`` from tests/conftest.py and mark the test
``frozen_clock``. Modules that already do this are listed below; the list may
only shrink.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TESTS = ROOT / "backend" / "tests"

CLOCK_CALLS = {("datetime", "now"), ("datetime", "utcnow"), ("date", "today"), ("datetime", "today")}

# Existing modules, recorded when this guard was added. Convert and delete; never add.
BASELINE = Path(__file__).with_name("no_clock_read_at_import.baseline")
EXISTING = frozenset(BASELINE.read_text(encoding="utf-8").split())


def _reads_clock_at_import(tree: ast.Module) -> bool:
    class Finder(ast.NodeVisitor):
        found = False

        def visit_FunctionDef(self, node):  # noqa: N802 - ast visitor API
            return

        visit_AsyncFunctionDef = visit_FunctionDef  # noqa: N815
        visit_Lambda = visit_FunctionDef  # noqa: N815

        def visit_Call(self, node):  # noqa: N802
            fn = node.func
            if (
                isinstance(fn, ast.Attribute)
                and isinstance(fn.value, ast.Name)
                and (fn.value.id, fn.attr) in CLOCK_CALLS
            ):
                self.found = True
            self.generic_visit(node)

    finder = Finder()
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef):
            # class bodies run at import; their methods do not
            for inner in stmt.body:
                if not isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef):
                    finder.visit(inner)
        elif not isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            finder.visit(stmt)
    return finder.found


def _offenders() -> set[str]:
    listing = subprocess.run(
        ["git", "ls-files", "-z", "backend/tests"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split("\0")
    found: set[str] = set()
    for name in filter(None, listing):
        if not name.endswith(".py"):
            continue
        try:
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        if _reads_clock_at_import(tree):
            found.add(name.removeprefix("backend/tests/"))
    return found


def test_no_new_module_reads_the_clock_at_import():
    new = sorted(_offenders() - EXISTING)
    assert not new, "These modules read the clock at import (see the module docstring):\n" + "\n".join(new)


def test_the_baseline_has_no_entry_that_was_fixed():
    stale = sorted(EXISTING - _offenders())
    assert not stale, "Delete these from no_clock_read_at_import.baseline, they are clean now:\n" + "\n".join(stale)
