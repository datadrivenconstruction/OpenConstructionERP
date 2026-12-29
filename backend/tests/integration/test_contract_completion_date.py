"""The contractual completion date: agreed, extended by what was granted, beside the forecast.

It is worked out on reading, each extension counted once, and it moves no activity.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.audit_log import ActivityLog
from app.core.validation.engine import ValidationContext
from app.modules.contracts import validators
from app.modules.contracts.service import ContractsService
from app.modules.projects.models import Project
from app.modules.schedule.models import Activity
from app.modules.schedule_advanced.models import Calendar
from tests.integration.test_schedule_approved_changes import _quiet, ref, world  # noqa: F401

pytestmark = pytest.mark.asyncio


async def _call(w, method: str, path: str, status: int = 200, **body):
    response = await w.client.request(method, f"/contracts{path}", json=body or None)
    assert response.status_code == status, response.text
    return response.json()


async def _agree(w, contract, day: str = "2026-06-30", **over) -> dict:
    return await _call(w, "PUT", f"/contracts/{contract.id}/completion", completion_date=day, **over)


async def _read(w, contract) -> dict:
    return await _call(w, "GET", f"/contracts/{contract.id}/completion")


async def test_a_contract_without_the_date_says_nothing(monkeypatch):
    async with world(monkeypatch) as w:
        contract = await w.contract(end_date="2027-12-31")
        await w.contract_eot(contract, 10)
        body = await _read(w, contract)
        assert (body["completion_date"], body["revised_date"], body["extensions"]) == (None, None, [])
        page = await _call(w, "GET", f"/completion-dates?project_id={w.project.id}")
        assert (page["items"], page["total"]) == ([], 0)
        assert await ContractsService(w.session).run_contract_rules(contract)


async def test_granted_days_extend_the_date_and_each_has_its_source(monkeypatch):
    async with world(monkeypatch) as w:
        schedule = await w.schedule()
        activity = await w.add(
            Activity(schedule_id=schedule.id, name="Roof", start_date="2026-07-01", end_date="2026-07-20")
        )
        contract = await w.contract(end_date="2027-12-31")
        await w.contract_eot(contract, 10)
        await w.change("CO-1", 4, metadata_={"contract_id": str(contract.id)})
        await w.change("CO-2", -2, metadata_={"contract_id": str(contract.id)})
        await w.change("CO-3", 5)
        other = await w.contract()
        await w.contract_eot(other, 30, eot_number="EOT-9")

        body = await _agree(w, contract, source="Clause 8.2")
        assert body["source"] == "Clause 8.2"
        assert sorted((e["code"], e["days"]) for e in body["extensions"]) == [("CO-1", 4), ("CO-2", -2), ("EOT-1", 10)]
        assert (body["granted_days"], body["revised_date"]) == (12, "2026-07-12")
        # The one naming no contract is offered, not counted.
        assert [e["code"] for e in body["unassigned"]] == ["CO-3"]
        assert [(f["finish"], f["difference_days"]) for f in body["forecasts"]] == [("2026-07-20", 8)]
        await w.session.refresh(activity)
        assert (activity.end_date, contract.end_date) == ("2026-07-20", "2027-12-31")

        page = await _call(w, "GET", f"/completion-dates?project_id={w.project.id}")
        assert page["total"] == 1
        (line,) = page["items"]
        assert (line["code"], line["revised_date"]) == (contract.code, "2026-07-12")
        assert line["forecasts"] == body["forecasts"]

        await _agree(w, other)
        pages = [
            await _call(w, "GET", f"/completion-dates?project_id={w.project.id}&limit=1&offset={n}") for n in range(3)
        ]
        assert [p["total"] for p in pages] == [2, 2, 2]
        assert {i["code"] for p in pages for i in p["items"]} == {contract.code, other.code}
        assert pages[2]["items"] == []


async def test_an_extension_naming_no_contract_is_counted_only_when_a_person_says_so(monkeypatch):
    async with world(monkeypatch) as w:
        contract, other = await w.contract(), await w.contract()
        change = await w.change("CO-1", 5)
        await _agree(w, contract)
        await _agree(w, other)
        path = f"/contracts/{contract.id}/completion/extensions"
        body = await _call(w, "POST", path, **ref("change_order", change))
        assert (body["revised_date"], body["extensions"][0]["assigned"]) == ("2026-07-05", True)
        assert (await _read(w, other))["unassigned"] == []
        await _call(w, "POST", f"/contracts/{other.id}/completion/extensions", 404, **ref("change_order", change))
        body = await _call(w, "POST", path, **ref("change_order", change), counted=False)
        assert (body["revised_date"], len(body["unassigned"])) == ("2026-06-30", 1)
        # One that names its contract is settled by its own record.
        named = await w.contract_eot(other, 3)
        await _call(w, "POST", path, 404, **ref("contract_eot", named))


async def test_a_linked_extension_is_counted_once(monkeypatch):
    async with world(monkeypatch) as w:
        schedule, contract = await w.schedule(), await w.contract()
        claim = await w.contract_eot(contract, 10)
        change = await w.change("CO-1", 10, metadata_={"contract_id": str(contract.id)})
        body = await _agree(w, contract)
        assert body["granted_days"] == 20
        assert sorted(e["may_repeat"][0] for e in body["extensions"]) == ["CO-1", "EOT-1"]
        report = await ContractsService(w.session).run_contract_rules(contract)
        assert "contracts.extension_counted_once" in {r.rule_id for r in report.results if not r.passed}

        await w.post(schedule, "link", change=ref("change_order", change), same_as=ref("contract_eot", claim))
        body = await _read(w, contract)
        assert (body["granted_days"], body["revised_date"]) == (10, "2026-07-10")
        assert [(e["also"], e["may_repeat"]) for e in body["extensions"]] == [(["CO-1"], [])]


async def test_an_extension_without_a_figure_leaves_the_revised_date_open(monkeypatch):
    async with world(monkeypatch) as w:
        contract = await w.contract()
        granted = await w.variation_eot(None)
        await _agree(w, contract)
        path = f"/contracts/{contract.id}/completion/extensions"
        body = await _call(w, "POST", path, **ref("variation_eot", granted))
        assert (body["granted_days"], body["revised_date"]) == (None, None)


async def test_working_days_follow_the_chosen_calendar(monkeypatch):
    async with world(monkeypatch) as w:
        contract = await w.contract()
        await w.contract_eot(contract, 3)
        calendar = await w.add(
            Calendar(project_id=w.project.id, name="Site", work_days=[0, 1, 2, 3, 4], holidays=["2026-07-02"])
        )
        # Tuesday 30 June: Wednesday, (Thursday is a holiday), Friday, Monday.
        body = await _agree(w, contract, day_basis="working", calendar_id=str(calendar.id))
        assert body["revised_date"] == "2026-07-06"
        assert (await _agree(w, contract, day_basis="working"))["revised_date"] == "2026-07-03"

        await _agree(w, contract, day_basis="working", calendar_id=str(calendar.id))
        await w.session.delete(calendar)
        await w.session.flush()
        body = await _read(w, contract)
        assert (body["calendar_missing"], body["revised_date"]) == (True, None)


async def test_the_date_a_decision_states_is_shown_where_it_differs(monkeypatch):
    async with world(monkeypatch) as w:
        contract = await w.contract(start_date="2026-09-01")
        await w.contract_eot(contract, 10, revised_completion_date="2026-07-14")
        body = await _agree(w, contract)
        assert (body["revised_date"], body["stated_date"], body["stated_source"]) == (
            "2026-07-10",
            "2026-07-14",
            "EOT-1",
        )
        report = await ContractsService(w.session).run_contract_rules(contract)
        failed = {r.rule_id for r in report.results if not r.passed}
        assert {"contracts.completion_after_start", "contracts.completion_matches_decision"} <= failed


async def test_recording_the_date_is_audited_and_can_be_cleared(monkeypatch):
    async with world(monkeypatch) as w:
        contract = await w.contract()
        await _agree(w, contract, source="Award letter")
        await _agree(w, contract, source="Award letter")
        body = await _call(w, "PUT", f"/contracts/{contract.id}/completion", completion_date=None)
        assert (body["completion_date"], body["source"]) == (None, None)
        rows = await w.session.execute(
            select(ActivityLog).where(ActivityLog.entity_id == str(contract.id)).order_by(ActivityLog.created_at)
        )
        assert len(rows.scalars().all()) == 2


@pytest.mark.tenant_isolation
async def test_another_project_is_out_of_reach(monkeypatch):
    async with world(monkeypatch) as w:
        contract = await w.contract()
        elsewhere = await w.add(Project(name="Elsewhere", owner_id=w.outsider.id))
        theirs = await w.contract(project_id=elsewhere.id)
        calendar = await w.add(Calendar(project_id=elsewhere.id, name="Theirs"))
        foreign = await w.change("CO-900", project_id=elsewhere.id)
        day = {"completion_date": "2026-06-30"}
        path = f"/contracts/{contract.id}/completion"
        await _call(w, "PUT", path, 404, **day, day_basis="working", calendar_id=str(calendar.id))
        await _call(w, "POST", f"{path}/extensions", 404, **ref("change_order", foreign))
        await _call(w, "GET", f"/contracts/{theirs.id}/completion", 404)
        await _call(w, "PUT", f"/contracts/{theirs.id}/completion", 404, **day)
        await _call(w, "GET", f"/contracts/{uuid.uuid4()}/completion", 404)
        await _call(w, "GET", f"/completion-dates?project_id={elsewhere.id}", 404)
        w.caller["role"] = "viewer"
        await _call(w, "PUT", path, 403, **day)


async def test_the_rules_are_silent_without_a_date():
    for rule in validators.COMPLETION_RULES:
        assert await rule().validate(ValidationContext(data={"contract": {"id": "x"}, "completion": None})) == []
