# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue #953: approved extra time nobody worked into a schedule is a gap until it is marked, and nothing else is."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.modules.contracts.models import EOTClaim
from app.modules.dataflow import live, service
from app.modules.schedule.models import Schedule, ScheduleChangeRecord
from app.modules.variations.models import ExtensionOfTimeClaim
from tests.modules.dataflow.test_a_path_is_missing_only_when_a_record_needs_it import (  # noqa: F401
    _add,
    _change,
    _clean_cache,
    _contract,
    _health,
    graph,
)


async def _need(session, graph, module, project_id, seen_from=None):  # noqa: F811
    """The answer of the path from ``module`` to the schedule, read on either side."""
    service.clear_cache()
    data = await service.module_paths(session, graph, seen_from or module, project_id, lambda _m: True, lambda _m: True)
    other = module if seen_from else "oe_schedule"
    (path,) = [p for p in data.paths if p.via == "ScheduleChangeRecord.source_id" and p.module == other]
    return path.live


def _schedule(project_id, **over) -> Schedule:
    return Schedule(**{"project_id": project_id, "name": "P", "schedule_type": "master", "status": "active", **over})


def _handled(project_id, kind, source_id) -> ScheduleChangeRecord:
    return ScheduleChangeRecord(
        project_id=project_id,
        source_kind=kind,
        source_id=source_id,
        handled_at=datetime.now(UTC),
        handled_by=str(uuid.uuid4()),
    )


CO = ("oe_changeorders", "oe_schedule")


async def test_unplanned_extra_time_is_missing_until_it_is_marked(session, graph, project_id) -> None:  # noqa: F811
    change = await _add(session, _change(project_id, "0", days=5))
    await _add(session, _schedule(project_id))
    for seen_from in (None, "oe_schedule"):
        got = await _need(session, graph, "oe_changeorders", project_id, seen_from)
        assert (got.count, got.need, got.missing_count) == (0, "missing", 1)
    assert (await _health(session, graph, project_id))[CO] == 1

    await _add(session, _handled(project_id, "change_order", change.id))
    got = await _need(session, graph, "oe_changeorders", project_id)
    assert (got.count, got.need) == (1, "met")
    assert CO not in await _health(session, graph, project_id)


@pytest.mark.parametrize("days", [0, -3])
async def test_a_change_without_extra_time_is_no_gap(session, graph, project_id, days) -> None:  # noqa: F811
    await _add(session, _change(project_id, "900", days=days), _schedule(project_id))
    assert (await _need(session, graph, "oe_changeorders", project_id)).need == "not_applicable"
    assert CO not in await _health(session, graph, project_id)


@pytest.mark.parametrize("over", [None, {"status": "archived"}, {"schedule_type": "what_if"}])
async def test_no_schedule_to_revise_is_no_gap(session, graph, project_id, over) -> None:  # noqa: F811
    await _add(session, _change(project_id, "0", days=5))
    if over is not None:
        await _add(session, _schedule(project_id, **over))
    assert (await _need(session, graph, "oe_changeorders", project_id)).need == "not_applicable"
    assert CO not in await _health(session, graph, project_id)


async def test_time_still_being_decided_is_not_due(session, graph, project_id) -> None:  # noqa: F811
    await _add(session, _change(project_id, "0", status="submitted", days=5), _schedule(project_id))
    assert (await _need(session, graph, "oe_changeorders", project_id)).need == "not_yet_due"


async def test_every_register_answers_for_its_own_extensions(session, graph, project_id) -> None:  # noqa: F811
    contract = await _add(session, _contract(project_id))
    raised = await _add(
        session, ExtensionOfTimeClaim(project_id=project_id, description="x", status="granted", granted_days=4)
    )
    claim = await _add(
        session,
        EOTClaim(
            contract_id=contract.id,
            eot_number="EOT-1",
            days_claimed=4,
            days_granted=4,
            status="granted",
            linked_delay_event_id=raised.id,
        ),
    )
    await _add(session, _schedule(project_id))
    # One extension in two registers is asked for once, where it counts.
    assert (await _need(session, graph, "oe_contracts", project_id)).missing_count == 1
    assert (await _need(session, graph, "oe_variations", project_id)).need == "not_applicable"
    assert (await _need(session, graph, "oe_changeorders", project_id)).need is None

    await _add(session, _handled(project_id, "contract_eot", claim.id))
    assert (await _need(session, graph, "oe_contracts", project_id)).need == "met"


def test_a_planner_decision_drops_the_cached_answers(graph, monkeypatch) -> None:  # noqa: F811
    dropped: set[str] = set()
    monkeypatch.setattr(live.path_cache, "drop_module", dropped.add)
    service.invalidate_for_event("schedule.changes.planned", graph)
    assert {"oe_schedule", "oe_changeorders", "oe_contracts", "oe_variations"} <= dropped
