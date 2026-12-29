"""Adding bill lines to a request that exists, taking them out, and the budget by contract."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi import HTTPException

from app.modules.boq.models import BOQMarkup
from app.modules.projects.models import Project
from app.modules.rfq_bidding.budget_split import round_to_total
from app.modules.rfq_bidding.models import RFQ
from app.modules.rfq_bidding.resource_usage import load_usage
from app.modules.rfq_bidding.workspace_router import list_request_targets
from app.modules.rfq_bidding.workspace_schemas import WorkspaceSave
from app.modules.rfq_bidding.workspace_service import RequestWorkspaceService
from app.modules.tendering.models import TenderPackage
from app.modules.tendering.router import change_package_scope, discard_package_addendum
from app.modules.tendering.schemas import AddendumBOQChange, AddendumCreate, PackageUpdate, ScopeChangeRequest
from app.modules.tendering.scope_edit import ScopeEditor
from app.modules.tendering.service import TenderingService
from tests.modules.rfq_bidding.test_request_workspace import (  # noqa: F401
    _bill,
    _draft,
    _keys,
    _line,
    session,
)


async def _save(db: Any, boq: Any, *drafts: dict, accept: bool = False) -> Any:
    data = WorkspaceSave.model_validate({"drafts": list(drafts), "accept_excess": accept})
    return await RequestWorkspaceService(db).save(boq.id, data, None)


async def _package(db: Any, boq: Any, *lines: dict, state: str = "draft") -> TenderPackage:
    made = (await _save(db, boq, _draft("p", "tender_package", *lines))).created[0]
    package = await db.get(TenderPackage, made.id)
    package.status = state
    await db.flush()
    return package


def _component(row: Any, name: str) -> str:
    from app.modules.tendering.package_contents import line_components

    return next(c.key for c in line_components(row, None) if c.name == name)


async def _names(db: Any, boq: Any) -> set[str]:
    """The resources marked as already requested."""
    keys = {key: name for name, key in (await _keys(db, boq)).items()}
    return {keys[k] for k in await load_usage(db, boq.id)}


async def _parts(db: Any, boq: Any) -> dict[str, Decimal]:
    split = await RequestWorkspaceService(db).budget(boq.id)
    assert split.assigned - split.overlap + split.unassigned + split.not_requestable == split.direct_cost
    assert split.direct_cost + split.markups_total == split.grand_total
    return {c.request.title: c.amount for c in split.contracts}


# ── Adding ───────────────────────────────────────────────────────────────────


async def test_lines_join_a_draft_rfq_and_are_marked(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    first = (await _save(session, boq, _draft("a", "rfq", _line(rows["1.3"], "50")))).created[0]
    assert "Concrete" not in await _names(session, boq)

    more = _draft("b", "rfq", {"resource_key": keys["Concrete"]}, target_id=str(first.id))
    done = (await _save(session, boq, more)).created[0]

    assert (done.id, done.added) == (first.id, True)
    rfq = await session.get(RFQ, first.id)
    await session.refresh(rfq, ["lines"])
    assert [(x.line_no, x.description, x.quantity) for x in sorted(rfq.lines, key=lambda x: x.line_no)] == [
        (1, "Line 1.3", Decimal("50.0000")),
        (2, "Concrete", Decimal("10.0000")),
    ]
    assert await _names(session, boq) == {"Concrete"}


async def test_a_published_rfq_takes_no_more_lines(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    first = (await _save(session, boq, _draft("a", "rfq", _line(rows["1.3"], "50")))).created[0]
    (await session.get(RFQ, first.id)).status = "published"
    await session.flush()
    with pytest.raises(HTTPException) as refused:
        await _save(session, boq, _draft("b", "rfq", _line(rows["1.2"], "4"), target_id=str(first.id)))
    assert (refused.value.status_code, refused.value.detail["code"]) == (409, "tender_scope.rfq_published")


async def test_a_request_of_another_project_is_not_found(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    other, theirs = await _bill(session)
    foreign_rfq = (await _save(session, other, _draft("a", "rfq", _line(theirs["1.3"], "50")))).created[0]
    foreign_package = await _package(session, other, _line(theirs["1.2"], "4"))
    for kind, target in (("rfq", foreign_rfq.id), ("tender_package", foreign_package.id)):
        with pytest.raises(HTTPException) as refused:
            await _save(session, boq, _draft("b", kind, _line(rows["1.2"], "4"), target_id=str(target)))
        assert refused.value.status_code == 404
    listed, total = await RequestWorkspaceService(session).targets(boq.id)
    assert not {t.id for t in listed} & {foreign_rfq.id, foreign_package.id}
    assert total == len(listed)


async def test_the_list_of_requests_comes_in_pages_and_states_its_total(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    project = await session.get(Project, boq.project_id)
    rfq = (await _save(session, boq, _draft("a", "rfq", _line(rows["1.3"], "50")))).created[0]
    package = await _package(session, boq, _line(rows["1.2"], "4"))
    seen = []
    for offset in range(3):
        page = await list_request_targets(boq.id, str(project.owner_id), session, offset=offset, limit=1)
        assert (page.total, page.offset, page.limit) == (2, offset, 1)
        seen.append([t.id for t in page.items])
    assert seen == [[rfq.id], [package.id], []]


async def test_the_scope_routes_refuse_a_package_of_another_project(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    other, _ = await _bill(session)
    owner = str((await session.get(Project, boq.project_id)).owner_id)
    stranger = str((await session.get(Project, other.project_id)).owner_id)
    package = await _package(session, boq, _line(rows["1.2"], "4"), state="issued")
    data = ScopeChangeRequest.model_validate({"add": [{"position_id": str(rows["1.3"].id)}]})
    service = TenderingService(session)

    async def change(user: str) -> Any:
        return await change_package_scope(package.id, data, user, {"sub": user, "role": "admin"}, session, service)

    with pytest.raises(HTTPException) as refused:
        await change(stranger)
    assert refused.value.status_code == 404
    assert not package.metadata_.get("addenda")

    addendum = (await change(owner)).addendum_id
    with pytest.raises(HTTPException) as refused:
        await discard_package_addendum(addendum, stranger, session, service)
    assert refused.value.status_code == 404
    assert [a["id"] for a in package.metadata_["addenda"]] == [addendum]
    await discard_package_addendum(addendum, owner, session, service)
    assert package.metadata_["addenda"] == []


async def test_a_resource_that_is_out_elsewhere_is_refused_until_accepted(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    await _save(session, boq, _draft("a", "rfq", {"resource_key": keys["Concrete"]}))
    package = await _package(session, boq, _line(rows["1.2"], "4"))
    more = _draft("b", "tender_package", {"resource_key": keys["Concrete"]}, target_id=str(package.id))
    with pytest.raises(HTTPException) as refused:
        await _save(session, boq, more)
    assert refused.value.detail["code"] == "requested_twice"
    assert {r["title"] for r in refused.value.detail["items"][0]["requests"]} >= {"Draft b"}
    await _save(session, boq, more, accept=True)
    assert package.metadata_["accepted_excess"]["quantities"] == 1


async def test_a_resource_joins_a_draft_package_and_leaves_the_rest_of_the_line_out(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    package = await _package(session, boq, _line(rows["1.2"], "4"))
    await _save(
        session, boq, _draft("b", "tender_package", {"resource_key": keys["Concrete"]}, target_id=str(package.id))
    )
    preview = await TenderingService(session).package_preview(package.id)
    lines = {x.ordinal: x for x in preview.lines if x.kind != "section"}
    assert set(lines) == {"1.1", "1.2"}
    assert {c.name: c.included for c in lines["1.1"].components} == {"Concrete": True, "Crew": False}
    # 400 of the roof and the 60 in 100 of 1,000 that is concrete.
    assert Decimal(preview.budget_computed) == Decimal("1000")
    assert await _names(session, boq) == {"Roofer", "Concrete"}
    # The rest of the line can follow and completes it.
    await _save(session, boq, _draft("c", "tender_package", {"resource_key": keys["Crew"]}, target_id=str(package.id)))
    preview = await TenderingService(session).package_preview(package.id)
    assert Decimal(preview.budget_computed) == Decimal("1400")


async def test_adding_what_a_package_holds_already_changes_nothing(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    package = await _package(session, boq, _line(rows["1.2"], "4"))
    with pytest.raises(HTTPException) as refused:
        await _save(session, boq, _draft("b", "tender_package", _line(rows["1.2"], "4"), target_id=str(package.id)))
    assert refused.value.detail["code"] == "tender_scope.no_change"


# ── Issued packages ──────────────────────────────────────────────────────────


async def test_an_issued_package_changes_only_when_its_addendum_is_published(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    service = TenderingService(session)
    keys = await _keys(session, boq)
    package = await _package(session, boq, _line(rows["1.2"], "4"), state="issued")
    before = dict(package.metadata_)

    done = (
        await _save(
            session, boq, _draft("b", "tender_package", {"resource_key": keys["Concrete"]}, target_id=str(package.id))
        )
    ).created[0]

    assert done.addendum_no == 1
    assert package.metadata_["line_item_template"] == before["line_item_template"]
    # Nobody else should ask for it meanwhile.
    assert await _names(session, boq) == {"Roofer", "Concrete"}
    entry = (await service.list_addenda(package.id))[0]
    assert (entry.published_at, entry.boq_changes[0]["op"], entry.boq_changes[0]["description"]) == (
        None,
        "add",
        "Line 1.1: Concrete",
    )

    await service.publish_addendum(package, entry.id, None)
    preview = await service.package_preview(package.id)
    assert {x.ordinal for x in preview.lines if x.kind != "section"} == {"1.1", "1.2"}
    assert Decimal(preview.budget_computed) == Decimal("1000")
    assert package.metadata_["boq_revision_no"] == 1


async def test_a_discarded_addendum_frees_its_resources(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    service = TenderingService(session)
    package = await _package(session, boq, _line(rows["1.2"], "4"), state="issued")
    await _save(session, boq, _draft("b", "tender_package", _line(rows["1.1"], "10"), target_id=str(package.id)))
    assert "Crew" in await _names(session, boq)
    entry = (await service.list_addenda(package.id))[0]
    await service.discard_addendum(package, entry.id, None)
    assert await _names(session, boq) == {"Roofer"}

    await _save(session, boq, _draft("b", "tender_package", _line(rows["1.1"], "10"), target_id=str(package.id)))
    entry = (await service.list_addenda(package.id))[0]
    await service.publish_addendum(package, entry.id, None)
    with pytest.raises(HTTPException) as refused:
        await service.discard_addendum(package, entry.id, None)
    assert refused.value.status_code == 409


async def test_an_addendum_with_added_and_deleted_lines_reaches_a_package_made_from_a_bill(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    service = TenderingService(session)
    package = await _package(session, boq, _line(rows["1.2"], "4"), state="issued")
    entry = await service.create_addendum(
        package.id,
        AddendumCreate(
            title="Change",
            boq_changes=[
                AddendumBOQChange(op="add", position_id=str(rows["1.3"].id)),
                AddendumBOQChange(op="delete", position_id=str(rows["1.2"].id)),
            ],
        ),
    )
    await service.publish_addendum(package, entry.id, None)
    assert [x["position_id"] for x in package.metadata_["line_item_template"]] == [str(rows["1.3"].id)]


async def test_the_scope_of_an_issued_package_is_not_patched_silently(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    package = await _package(session, boq, _line(rows["1.1"], "10"), state="issued")
    patch = PackageUpdate(resource_scope={"kinds": ["material"], "excluded": {}})
    with pytest.raises(HTTPException) as refused:
        await TenderingService(session).update_package(package.id, patch)
    assert refused.value.detail["code"] == "tender_scope.issued"


async def test_a_package_under_evaluation_is_closed(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    package = await _package(session, boq, _line(rows["1.2"], "4"), state="evaluating")
    with pytest.raises(HTTPException) as refused:
        await ScopeEditor(session).change(package.id, {str(rows["1.3"].id): None}, {})
    assert refused.value.detail["code"] == "tender_scope.closed"


# ── Removing ─────────────────────────────────────────────────────────────────


async def test_removing_a_resource_and_a_line_clears_their_mark(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    package = await _package(session, boq, _line(rows["1.1"], "10"), _line(rows["1.2"], "4"))
    editor = ScopeEditor(session)
    crew = _component(rows["1.1"], "Crew")
    await editor.change(package.id, {}, {str(rows["1.1"].id): frozenset({crew})})
    assert await _names(session, boq) == {"Concrete", "Roofer"}
    await editor.change(package.id, {}, {str(rows["1.1"].id): None})
    assert await _names(session, boq) == {"Roofer"}
    # An empty package would read as the whole bill.
    with pytest.raises(HTTPException) as refused:
        await editor.change(package.id, {}, {str(rows["1.2"].id): None})
    assert refused.value.detail["code"] == "tender_scope.last_line"


async def test_a_line_leaves_a_package_over_the_whole_bill(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    package = TenderPackage(project_id=boq.project_id, boq_id=boq.id, name="All", status="draft", metadata_={})
    session.add(package)
    await session.flush()
    await ScopeEditor(session).change(package.id, {}, {str(rows["1.1"].id): None})
    ids = [x["position_id"] for x in package.metadata_["line_item_template"]]
    assert ids == [str(rows[o].id) for o in ("1", "1.2", "1.3")]
    assert await _names(session, boq) == {"Roofer"}


async def test_removing_from_an_issued_package_waits_for_the_addendum(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    package = await _package(session, boq, _line(rows["1.1"], "10"), _line(rows["1.2"], "4"), state="collecting")
    done = await ScopeEditor(session).change(package.id, {}, {str(rows["1.2"].id): None})
    assert done.addendum_id and "Roofer" in await _names(session, boq)
    with pytest.raises(HTTPException) as again:
        await ScopeEditor(session).change(package.id, {}, {str(rows["1.2"].id): None})
    assert again.value.detail["code"] == "tender_scope.no_change"
    await TenderingService(session).publish_addendum(package, done.addendum_id, None)
    assert "Roofer" not in await _names(session, boq)


# ── Budget by contract ───────────────────────────────────────────────────────


async def test_the_budget_splits_over_contracts_and_reconciles(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    session.add(BOQMarkup(boq_id=boq.id, name="Overhead", percentage="10", sort_order=0))
    await session.flush()
    await _save(session, boq, _draft("goods", "rfq", {"resource_key": keys["Concrete"]}))
    await _save(
        session,
        boq,
        _draft("works", "tender_package", {"resource_key": keys["Crew"]}, _line(rows["1.2"], "4")),
        _draft("half", "rfq", _line(rows["1.3"], "25")),
    )
    split = await RequestWorkspaceService(session).budget(boq.id)
    by_title = {c.request.title.removeprefix("Draft ").split("Draft ")[-1]: c for c in split.contracts}
    assert {k: (c.amount, c.nature) for k, c in by_title.items()} == {
        "goods": (Decimal("600.00"), "purchase"),
        "works": (Decimal("800.00"), "service"),
        # The bill names no resources for this line, so its kind stays open.
        "half": (Decimal("300.00"), None),
    }
    assert (split.assigned, split.overlap, split.unassigned) == (Decimal("1700.00"), Decimal("0"), Decimal("300.00"))
    assert (split.direct_cost, split.markups_total, split.grand_total) == (
        Decimal("2000.00"),
        Decimal("200.00"),
        Decimal("2200.00"),
    )
    assert [(x.ordinal, x.amount) for x in split.open_lines] == [("1.3", Decimal("300.00"))]
    assert all(r["passed"] for r in split.validation["results"])


async def test_what_is_assigned_twice_is_shown_once_in_the_total(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    await _save(session, boq, _draft("goods", "rfq", {"resource_key": keys["Concrete"]}))
    await _save(session, boq, _draft("all", "tender_package", _line(rows["1.1"], "10")), accept=True)
    split = await RequestWorkspaceService(session).budget(boq.id)
    assert (split.assigned, split.overlap, split.unassigned) == (
        Decimal("1600.00"),
        Decimal("600.00"),
        Decimal("1000.00"),
    )
    assert [(x.name, x.amount, len(x.requests)) for x in split.overlaps] == [("Concrete", Decimal("600.00"), 2)]
    assert sorted(c.nature for c in split.contracts) == ["mixed", "purchase"]
    assert all(c.shared == Decimal("600.00") for c in split.contracts)


async def test_money_without_a_rate_is_listed_by_itself(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    rows["1.3"].metadata_ = {"currency": "USD"}
    await session.flush()
    await _save(session, boq, _draft("all", "rfq", _line(rows["1.3"], "50")))
    split = await RequestWorkspaceService(session).budget(boq.id)
    assert split.direct_cost == Decimal("1400.00") and split.currency == "EUR"
    assert [(u.currency, u.amount, u.lines) for u in split.unconverted] == [("USD", Decimal("600.00"), 1)]
    assert [c.amount for c in split.contracts] == [Decimal("0.00")]
    assert await _parts(session, boq)


async def test_a_deduction_is_part_of_the_total_but_nobody_can_price_it(session) -> None:  # noqa: F811
    boq, rows = await _bill(session)
    rows["1.3"].quantity, rows["1.3"].total = "-1", "-12"
    await session.flush()
    split = await RequestWorkspaceService(session).budget(boq.id)
    assert (split.not_requestable, split.unassigned, split.direct_cost) == (
        Decimal("-12.00"),
        Decimal("1400.00"),
        Decimal("1388.00"),
    )


def test_rounding_keeps_the_sum() -> None:
    third = Decimal(100) / 3
    out = round_to_total([third, third, third, Decimal(0)], Decimal("100.00"), Decimal("0.01"))
    assert sum(out) == Decimal("100.00") and out[3] == 0
    assert round_to_total([Decimal("10.005"), Decimal("-0.005")], Decimal("10.00"), Decimal("0.01")) in (
        [Decimal("10.01"), Decimal("-0.01")],
        [Decimal("10.00"), Decimal("0.00")],
    )


async def test_the_routes_check_the_project(session) -> None:  # noqa: F811
    with pytest.raises(HTTPException) as missing:
        await RequestWorkspaceService(session).budget(uuid.uuid4())
    assert missing.value.status_code == 404
