"""Every workflow job must hold a runner slot, or the runner budget is not a budget."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("ci_runner_budget", ROOT / "scripts" / "ci_runner_budget.py")
budget = importlib.util.module_from_spec(_spec)
sys.modules["ci_runner_budget"] = budget
_spec.loader.exec_module(budget)

FILES = sorted(budget.WORKFLOWS.glob("*.yml"))


def _slots(job: dict) -> list[int]:
    concurrency = job["concurrency"]
    # The default queue keeps one pending job and cancels the others.
    assert concurrency["queue"] == "max"
    assert not concurrency.get("cancel-in-progress")
    slot = concurrency["group"].removeprefix(budget.POOL + "-")
    listed = re.fullmatch(r"\$\{\{ fromJSON\('(\[.+\])'\)\[strategy\.job-index\] \}\}", slot)
    return json.loads(listed[1]) if listed else [int(slot)]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_workflow_matches_the_budget(path):
    text = path.read_bytes().decode("utf-8")
    assert budget.render(path.name, text) == text, "run python scripts/ci_runner_budget.py"
    for name, job in yaml.safe_load(text)["jobs"].items():
        if "uses" in job:
            assert "concurrency" not in job, f"{name} would wait for a slot its own jobs need"
            continue
        slots = _slots(job)
        assert len(slots) == budget.matrix_legs(job), name
        assert set(slots) <= set(range(1, budget.CAP + 1)), name


def test_slot_table_names_only_real_jobs():
    real = {f"{p.stem}:{j}" for p in FILES for j in yaml.safe_load(p.read_text(encoding="utf-8"))["jobs"]}
    assert set(budget.SLOTS) <= real


@pytest.mark.parametrize("cap", [1, 3, 5, 8, 10])
def test_another_cap_changes_only_slots_and_max_parallel(cap):
    def bare(document):
        for job in document["jobs"].values():
            job.pop("concurrency", None)
            (job.get("strategy") or {}).pop("max-parallel", None)
        return document

    used = set()
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        new = yaml.safe_load(budget.render(path.name, text, cap))
        for job in new["jobs"].values():
            if "uses" not in job:
                used |= set(_slots(job))
        assert bare(new) == bare(yaml.safe_load(text))
    assert used == set(range(1, cap + 1))
