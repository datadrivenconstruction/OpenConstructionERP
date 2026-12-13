"""A ratchet guard run against a base fails on new violations only."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("ci_no_new_violations", ROOT / "scripts" / "ci_no_new_violations.py")
mod = importlib.util.module_from_spec(spec)
sys.modules["ci_no_new_violations"] = mod
spec.loader.exec_module(mod)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _guard(lines: list[str]) -> str:
    body = "\n".join(f"print({line!r})" for line in ["info: varies", *lines])
    return f"import sys\n{body}\nsys.exit(1 if any(s.startswith(('FAIL','  ')) for s in {lines!r}) else 0)\n"


@pytest.fixture
def repo(tmp_path: Path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "check_x.py").write_text(_guard(["FAIL: 2 segments", "  a", "  b"]))
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path, _git(tmp_path, "rev-parse", "HEAD")


def _run(repo_dir: Path, base: str, monkeypatch) -> int:
    monkeypatch.setattr(mod, "ROOT", repo_dir)
    return mod.main(["--base", base, "--", sys.executable, "scripts/check_x.py"])


def test_violations_already_at_base_pass(repo, monkeypatch):
    path, base = repo
    (path / "scripts" / "check_x.py").write_text(_guard(["FAIL: 2 segments", "  a"]))
    assert _run(path, base, monkeypatch) == 0


def test_a_new_violation_fails(repo, monkeypatch):
    path, base = repo
    (path / "scripts" / "check_x.py").write_text(_guard(["FAIL: 2 segments", "  a", "  b", "  c"]))
    assert _run(path, base, monkeypatch) == 1


def test_a_worsened_count_fails(repo, monkeypatch):
    path, base = repo
    (path / "scripts" / "check_x.py").write_text(_guard(["FAIL: 3 segments", "  a", "  b"]))
    assert _run(path, base, monkeypatch) == 1


def test_a_guard_new_in_this_change_has_no_earlier_violations(repo, monkeypatch):
    path, base = repo
    (path / "scripts" / "check_y.py").write_text(_guard(["FAIL: new", "  z"]))
    monkeypatch.setattr(mod, "ROOT", path)
    assert mod.main(["--base", base, "--", sys.executable, "scripts/check_y.py"]) == 1


def test_without_a_base_the_guard_is_strict(repo, monkeypatch):
    path, _ = repo
    monkeypatch.setattr(mod, "ROOT", path)
    assert mod.main(["--", sys.executable, "scripts/check_x.py"]) == 1
