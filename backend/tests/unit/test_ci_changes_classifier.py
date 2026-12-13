"""The CI change classifier and gate must not let a lane go quiet."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


changes = _load("ci_changes")
gate = _load("ci_gate")


def test_light_only_when_every_path_is_light():
    assert changes.classify(["marketing-site/a.html", ".github/CODEOWNERS"])
    assert not changes.classify(["marketing-site/a.html", "backend/app/x.py"])
    assert not changes.classify(["docs/guide.md"])
    assert not changes.classify(["README.md"])


def test_no_diff_is_never_light():
    assert not changes.classify(None)
    assert not changes.classify([])


@pytest.mark.parametrize(
    ("event", "requested", "expected"),
    [
        ("pull_request", "", False),
        ("merge_group", "", True),
        ("push", "", True),
        ("schedule", "", True),
        ("workflow_dispatch", "true", True),
        ("workflow_dispatch", "false", False),
        ("workflow_call", "true", True),
        ("workflow_call", "", False),
    ],
)
def test_windows_and_macos_legs_by_event(event, requested, expected):
    assert changes.full_os(event, requested) is expected


def test_gate_accepts_recorded_skips_only():
    needs = {
        "changes": {"result": "success"},
        "frontend": {"result": "skipped"},
        "backend-cross-os": {"result": "skipped"},
    }
    assert gate.evaluate(needs, light=True, full_os=False) == []
    assert gate.evaluate(needs, light=False, full_os=False) == ["frontend: skipped"]
    assert gate.evaluate({"backend-cross-os": {"result": "skipped"}}, light=False, full_os=True) == [
        "backend-cross-os: skipped"
    ]
    assert gate.evaluate({"backend-cross-os": {"result": "skipped"}}, light=False, full_os=False) == []


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_gate_never_forgives_the_always_lanes(result):
    assert gate.evaluate({"version-sync": {"result": result}}, light=True, full_os=True)


def test_no_test_or_build_reads_a_light_path():
    """Skipping lanes for these paths is safe only while nothing reads them."""
    needles = [p.rstrip("/") for p in changes.LIGHT_PREFIXES] + sorted(changes.LIGHT_FILES)
    suffixes = {".py", ".ts", ".tsx", ".mjs", ".cjs"}
    listing = subprocess.run(
        ["git", "ls-files", "-z", "backend/tests", "frontend/src", "frontend/tests"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    this = Path(__file__).resolve()
    hits: list[str] = []
    for name in filter(None, listing):
        path = ROOT / name
        parts = Path(name).parts
        # Playwright specs are not part of the PR lanes; locale bundles are data.
        if path.suffix not in suffixes or path.resolve() == this or "e2e" in parts or "locales" in parts:
            continue
        # Frontend sources only count when they are tests: a comment in a
        # component that names a path is not a read of it.
        if parts[0] == "frontend" and parts[1] == "src" and ".test." not in path.name:
            continue
        try:
            if path.stat().st_size > 400_000:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        hits.extend(f"{name} mentions {n}" for n in needles if n in text)
    assert not hits, "A light path is read by a test; remove it from scripts/ci_changes.py:\n" + "\n".join(hits[:20])
