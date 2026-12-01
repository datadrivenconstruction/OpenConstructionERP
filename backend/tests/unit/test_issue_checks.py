# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The issue-check registry: modules veto or warn about issuing revisions they own a view of."""

from __future__ import annotations

import uuid

import pytest

from app.core import issue_checks as ic

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _clean():
    saved = dict(ic._CHECKERS)
    ic._CHECKERS.clear()
    yield
    ic._CHECKERS.clear()
    ic._CHECKERS.update(saved)


async def test_no_checker_means_no_finding() -> None:
    assert await ic.run_issue_checkers(None, project_id=uuid.uuid4(), revision_ids=[uuid.uuid4()]) == []


async def test_findings_of_every_checker_are_returned_in_registration_order() -> None:
    async def first(session, project_id, revision_ids, context):
        return [ic.IssueFinding("a_error", "error", {"n": len(revision_ids)})]

    async def second(session, project_id, revision_ids, context):
        return [ic.IssueFinding("b_warn", "warning")]

    ic.register_issue_checker("first", first)
    ic.register_issue_checker("second", second)
    found = await ic.run_issue_checkers(None, project_id=uuid.uuid4(), revision_ids=[uuid.uuid4(), uuid.uuid4()])
    assert [(f.code, f.severity) for f in found] == [("a_error", "error"), ("b_warn", "warning")]
    assert found[0].detail == {"n": 2}
    assert ic.errors_of(found) == [found[0]]


async def test_a_failing_checker_is_skipped_not_fatal() -> None:
    async def broken(session, project_id, revision_ids, context):
        raise RuntimeError("boom")

    async def fine(session, project_id, revision_ids, context):
        return [ic.IssueFinding("ok_warn", "warning")]

    ic.register_issue_checker("broken", broken)
    ic.register_issue_checker("fine", fine)
    found = await ic.run_issue_checkers(None, project_id=uuid.uuid4(), revision_ids=[])
    assert [f.code for f in found] == ["ok_warn"]


async def test_register_replaces_by_name_and_unregister_removes() -> None:
    async def one(session, project_id, revision_ids, context):
        return [ic.IssueFinding("one", "warning")]

    async def two(session, project_id, revision_ids, context):
        return [ic.IssueFinding("two", "warning")]

    ic.register_issue_checker("x", one)
    ic.register_issue_checker("x", two)
    assert [f.code for f in await ic.run_issue_checkers(None, project_id=uuid.uuid4(), revision_ids=[])] == ["two"]
    ic.unregister_issue_checker("x")
    assert await ic.run_issue_checkers(None, project_id=uuid.uuid4(), revision_ids=[]) == []


async def test_context_reaches_the_checker() -> None:
    seen = {}

    async def spy(session, project_id, revision_ids, context):
        seen.update(context)
        return

    ic.register_issue_checker("spy", spy)
    await ic.run_issue_checkers(None, project_id=uuid.uuid4(), revision_ids=[], context={"source": "transmittal"})
    assert seen == {"source": "transmittal"}
