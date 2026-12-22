"""The pre-push gate must account for every guard step the workflows run."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import prepush_fast_gate as gate  # noqa: E402


def test_every_guard_step_is_run_or_listed_ci_only() -> None:
    steps = gate.load_steps()
    assert steps, "no run steps were read from the workflow files"
    run, skipped = gate.split(steps)
    assert len(run) + len(skipped) == len(steps)
    # A step the gate would run must at least be a command it can hand to bash.
    assert all(s.run.strip() for s in run)


def test_ci_only_entries_name_real_steps_and_carry_a_reason() -> None:
    present = {(s.job, s.name) for s in gate.load_steps()}
    stale = sorted(k for k in gate.CI_ONLY if k not in present)
    assert not stale, f"CI_ONLY lists steps no workflow has any more: {stale}"
    assert all(len(reason) > 10 for reason in gate.CI_ONLY.values())


def test_the_structural_guards_are_not_all_ci_only() -> None:
    steps = [s for s in gate.load_steps() if s.job == "structural"]
    run, _ = gate.split(steps)
    scripts = " ".join(s.run for s in run)
    for guard in (
        "check_architecture_manifest.py",
        "check_no_new_bare_list_endpoints.py",
        "check_security_class_ratchets.py",
        "check_shared_test_clock.py",
    ):
        assert guard in scripts, f"{guard} is no longer run by the gate"
    ruff_fmt = [s for s in run if "ruff format --check" in s.run]
    assert ruff_fmt, "ruff format --check is no longer run by the gate"


def test_git_fetches_are_dropped_and_python3_is_spelled_python() -> None:
    out = gate.adapt('git fetch --no-tags --depth=1 origin "$base"\npython3 scripts/check_zero_width.py')
    assert "git fetch" not in out
    assert "python3" not in out
