# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Which bills make up a project's estimate: ``boq.project_bills``."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

from app.modules.boq.project_bills import select_governing_bills

PROJECT = uuid.uuid4()


def _bill(created: str, status: str = "draft", **over: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "project_id": PROJECT,
        "status": status,
        "approved_at": None,
        "created_at": created,
        "estimate_type": None,
        "parent_estimate_id": None,
        "branch_of_id": None,
        "variation_request_id": None,
        "metadata_": {},
    }
    return SimpleNamespace(**{**values, **over})


def _chosen(*bills: SimpleNamespace) -> set[uuid.UUID]:
    ids = select_governing_bills(bills)
    assert len(ids) == len(set(ids))
    return set(ids)


def test_the_approved_budget_restatement_stands_in_for_the_detailed_bill() -> None:
    detailed = _bill("2026-08-01")
    budget = _bill("2026-08-01", "final", estimate_type="budget")
    assert _chosen(detailed, budget) == {budget.id}


def test_the_budget_restatement_steps_back_once_the_detailed_bill_is_approved() -> None:
    detailed = _bill("2026-08-01", "final", approved_at="2026-08-05")
    budget = _bill("2026-08-01", "final", estimate_type="budget")
    assert _chosen(detailed, budget) == {detailed.id}


def test_the_latest_approved_revision_governs_and_archived_never_counts() -> None:
    r0 = _bill("2026-04-01", "final", approved_at="2026-05-01")
    r1 = _bill("2026-04-02", "final", approved_at="2026-09-01", parent_estimate_id=r0.id)
    r2 = _bill("2026-10-01", "archived", parent_estimate_id=r1.id)
    r3 = _bill("2026-10-02", parent_estimate_id=r2.id)
    assert _chosen(r0, r1, r2, r3) == {r1.id}


def test_the_latest_revision_counts_while_none_is_approved() -> None:
    r0 = _bill("2026-01-01")
    r1 = _bill("2026-01-02", parent_estimate_id=r0.id)
    assert _chosen(r1, r0) == {r1.id}


def test_a_chain_holds_together_when_the_source_revision_was_deleted() -> None:
    r0 = _bill("2026-01-01")
    r2 = _bill("2026-01-03", metadata_={"revision": {"number": 2, "root_id": str(r0.id)}})
    assert _chosen(r0, r2) == {r2.id}


def test_independent_bills_all_count_whether_approved_or_not() -> None:
    civil = _bill("2026-01-01", "final", approved_at="2026-02-01")
    services = _bill("2026-01-02", "final", approved_at="2026-03-01")
    fit_out = _bill("2026-01-03")
    assert _chosen(civil, services, fit_out) == {civil.id, services.id, fit_out.id}


def test_alternatives_and_variation_bills_are_not_the_estimate() -> None:
    main = _bill("2026-01-01")
    scenario = _bill("2026-01-02", parent_estimate_id=main.id, metadata_={"scenario": {"type": "what_if"}})
    from_scenario = _bill("2026-01-03", parent_estimate_id=scenario.id)
    branch = _bill("2026-01-04", branch_of_id=main.id)
    variation = _bill("2026-01-05", variation_request_id=uuid.uuid4())
    assert _chosen(main, scenario, from_scenario, branch, variation) == {main.id}


def test_projects_do_not_affect_each_other() -> None:
    a = _bill("2026-01-01", "final", estimate_type="budget")
    b = _bill("2026-01-01", project_id=uuid.uuid4())
    gone = _bill("2026-01-01", "archived", project_id=uuid.uuid4())
    assert _chosen(a, b, gone) == {a.id, b.id}
