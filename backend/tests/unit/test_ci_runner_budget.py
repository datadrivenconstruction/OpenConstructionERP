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


_LISTED = r"fromJSON\('(\[[\d, ]+\])'\)\[strategy\.job-index\]"
_SLOT = re.compile(r"\$\{\{ github\.ref_type == 'tag' && (.+) \|\| (.+) \}\}")


def _slots(job: dict, *, tag: bool = False) -> list[int]:
    concurrency = job["concurrency"]
    # The default queue keeps one pending job and cancels the others.
    assert concurrency["queue"] == "max"
    assert not concurrency.get("cancel-in-progress")
    slot = concurrency["group"].removeprefix(budget.POOL + "-")
    split = _SLOT.fullmatch(slot)
    if split:
        slot = split[1] if tag else split[2]
    listed = re.search(_LISTED, slot)
    return json.loads(listed[1]) if listed else [int(slot)]


def _jobs(cap: int | None = None):
    """The jobs that share the slots of CAP."""
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        text = text if cap is None else budget.render(path.name, text, cap)
        for name, job in yaml.safe_load(text)["jobs"].items():
            key = f"{path.stem}:{name}"
            if "uses" not in job and key not in budget.OWN_POOLS:
                yield key, job


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_workflow_matches_the_budget(path):
    text = path.read_text(encoding="utf-8")  # a Windows checkout has CRLF line ends
    assert budget.render(path.name, text) == text, "run python scripts/ci_runner_budget.py"
    for name, job in yaml.safe_load(text)["jobs"].items():
        if "uses" in job:
            assert "concurrency" not in job, f"{name} would wait for a slot its own jobs need"
            continue
        if f"{path.stem}:{name}" in budget.OWN_POOLS:
            continue
        for tag in (False, True):
            slots = _slots(job, tag=tag)
            assert len(slots) == budget.matrix_legs(job), name
            assert set(slots) <= set(range(1, budget.CAP + 1)), name


def test_slot_table_names_only_real_jobs():
    real = {f"{p.stem}:{j}" for p in FILES for j in yaml.safe_load(p.read_text(encoding="utf-8"))["jobs"]}
    assert set(budget.SLOTS) | set(budget.TAG_SLOTS) | budget.RELEASE_JOBS | set(budget.OWN_POOLS) <= real
    assert not set(budget.OWN_POOLS) & (set(budget.SLOTS) | set(budget.TAG_SLOTS) | budget.RELEASE_JOBS)
    assert not set(budget.TAG_SLOTS) & budget.RELEASE_JOBS


@pytest.mark.parametrize("cap", [None, 2, 3, 8, 10])
def test_on_a_tag_one_slot_belongs_to_the_release(cap):
    last = cap or budget.CAP
    slots = {key: set(_slots(job, tag=True)) for key, job in _jobs(cap)}
    assert {key for key, used in slots.items() if last in used} == budget.RELEASE_JOBS
    assert all(slots[key] == {last} for key in budget.RELEASE_JOBS)
    shared = set().union(*(used for key, used in slots.items() if key not in budget.RELEASE_JOBS))
    assert shared == set(range(1, last))


@pytest.mark.parametrize("key", budget.OWN_POOLS)
def test_an_own_pool_gives_the_runs_its_slots_in_turn(key):
    stem, name = key.split(":")
    text = (budget.WORKFLOWS / f"{stem}.yml").read_text(encoding="utf-8")
    job = yaml.safe_load(text)["jobs"][name]
    assert job["concurrency"] == {"group": budget.own_group(key), "queue": "max"}
    assert len(budget.OWN_POOLS[key]) == budget.matrix_legs(job)
    turns = {}
    for digits, slots in re.findall(r"\(([^&]+)\) && (\d+|fromJSON\('[^']+'\))", job["concurrency"]["group"]):
        legs = [int(slot) for slot in re.findall(r"\d+", slots)]
        turns |= dict.fromkeys(map(int, re.findall(r"endsWith\(github\.run_number, '(\d)'\)", digits)), legs)
    own = budget.QUICK_SLOTS if key in budget.ALWAYS_SECOND else budget.OWN_SLOTS
    for run_number in range(20):
        offsets = budget.OWN_POOLS[key]
        assert turns[run_number % 10] == [(run_number + offset) % own + 1 for offset in offsets]


def test_installers_wait_half_an_hour_for_the_release_page():
    text = (budget.WORKFLOWS / "desktop-release.yml").read_text(encoding="utf-8")
    steps = [
        step["run"]
        for job in yaml.safe_load(text)["jobs"].values()
        for step in job["steps"]
        if step.get("name") == "Find the release release.yml published for this tag"
    ]
    assert len(steps) == 2
    for run in steps:
        attempts, pause = int(re.search(r"seq 1 (\d+)", run)[1]), int(re.search(r"sleep (\d+)", run)[1])
        assert attempts * pause >= 30 * 60
        assert f"of {attempts})" in run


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
        for name, job in new["jobs"].items():
            if "uses" not in job and f"{path.stem}:{name}" not in budget.OWN_POOLS:
                used |= set(_slots(job))
        assert bare(new) == bare(yaml.safe_load(text))
    assert used == set(range(1, cap + 1))
