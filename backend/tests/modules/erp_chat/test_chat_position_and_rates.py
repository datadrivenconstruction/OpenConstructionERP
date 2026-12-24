# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What the position copilot and the advisor did, done by the global chat.

A C30/37 wall, 10 m3 in a EUR project. The cost database row prices it at 215 EUR/m3 from
1 m3 concrete x 140 plus 2.5 h labour x 30 = 215. Another person's private row stays unseen.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import app.modules.erp_chat.models  # noqa: F401
from app.database import Base
from app.database import engine as app_engine
from app.modules.boq.models import BOQ, Position
from app.modules.boq.quantity_history_models import BOQQuantityHistory
from app.modules.costs.models import CostCatalog, CostItem
from app.modules.erp_chat import rates
from app.modules.erp_chat.actions import labels
from app.modules.erp_chat.actions.base import ActionContext, ActionError
from app.modules.erp_chat.actions.boq_add_resources import BOQAddResourcesSpec
from app.modules.erp_chat.actions.boq_update_position import BOQUpdatePositionSpec
from app.modules.erp_chat.context_providers import resolve_document
from app.modules.erp_chat.schemas import ChatDocumentContext, StreamChatRequest
from app.modules.erp_chat.service import ERPChatService, written_by_person
from app.modules.erp_chat.tools import handle_search_cwicr_database
from app.modules.projects.models import Project
from app.modules.users.models import User

PROJECT, USER, OTHER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
TAG = uuid.uuid4().hex[:8]
BUILD_UP = [
    {"name": "Concrete C30/37", "code": "MAT-1", "type": "material", "unit": "m3", "quantity": 1, "unit_rate": 140},
    {"name": "Labour", "code": "LAB-1", "type": "labour", "unit": "h", "quantity": 2.5, "unit_rate": 30},
]


@pytest.fixture
async def env(monkeypatch):
    def no_index(*_a, **_kw):
        raise RuntimeError("no vector index in this test")

    monkeypatch.setattr("app.core.vector.encode_texts", no_index)
    engine = create_async_engine(app_engine.url)
    modules = ("oe_users_", "oe_projects_", "oe_teams_", "oe_boq_", "oe_costs_", "oe_erp_chat_", "oe_ai_")
    tables = [t for n, t in Base.metadata.tables.items() if n.startswith(modules)]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables, checkfirst=True))
    async with AsyncSession(engine, expire_on_commit=False) as s:
        s.add_all(
            [
                User(id=USER, email=f"{USER.hex}@pos.test", hashed_password="x", role="editor"),
                User(id=OTHER, email=f"{OTHER.hex}@pos.test", hashed_password="x", role="viewer"),
            ]
        )
        await s.flush()
        s.add(Project(id=PROJECT, name="Wall House", owner_id=USER, currency="EUR", region="DE_BERLIN"))
        await s.flush()
        private = CostCatalog(name=f"Private {TAG}", currency="EUR", created_by=OTHER)
        bill = BOQ(project_id=PROJECT, name="Structure")
        s.add_all([private, bill])
        await s.flush()

        def item(code: str, rate: str, **kw) -> CostItem:
            values = {"unit": "m3", "currency": "EUR", "region": "DE_BERLIN", "source": "cwicr", "components": []} | kw
            return CostItem(code=f"{TAG}-{code}", description=f"Reinforced wall {TAG} {code}", rate=rate, **values)

        wall = item("WALL", "215", components=BUILD_UP)
        dollars = item("USD", "100", currency="USD", region="USA_USD")
        hidden = item("HIDDEN", "1", catalog_id=private.id)
        s.add_all([wall, dollars, hidden])
        line = Position(
            boq_id=bill.id,
            ordinal="03.012",
            description="Concrete wall C30/37",
            unit="m3",
            quantity="10",
            unit_rate="200",
            total="2000",
            source="manual",
            sort_order=2,
        )
        near = Position(
            boq_id=bill.id,
            ordinal="03.011",
            description="Formwork",
            unit="m2",
            quantity="80",
            unit_rate="35",
            sort_order=1,
        )
        s.add_all([line, near])
        await s.commit()
        bill_id, catalog_id = bill.id, private.id
        try:
            yield SimpleNamespace(s=s, bill=bill, line=line, wall=wall, dollars=dollars, hidden=hidden)
        finally:
            await s.rollback()
            await s.execute(delete(BOQQuantityHistory).where(BOQQuantityHistory.boq_id == bill_id))
            await s.execute(delete(Position).where(Position.boq_id == bill_id))
            await s.execute(delete(BOQ).where(BOQ.id == bill_id))
            await s.execute(delete(CostItem).where(CostItem.code.like(f"{TAG}-%")))
            await s.execute(delete(CostCatalog).where(CostCatalog.id == catalog_id))
            await s.execute(delete(Project).where(Project.id == PROJECT))
            await s.execute(delete(User).where(User.id.in_([USER, OTHER])))
            await s.commit()
    await engine.dispose()


def _ctx(env, user: uuid.UUID = USER, role: str = "admin") -> ActionContext:
    return ActionContext(session=env.s, user_id=user, role=role, project_id=PROJECT)


async def _accept(env, spec, args: dict):
    """Propose, then apply the way the service does: rebuilt from the stored payload."""
    draft = await spec.build(_ctx(env), {"position_id": str(env.line.id), **args})
    stored = SimpleNamespace(
        id=uuid.uuid4(), payload=draft.payload, before_state=draft.before_state, confidence=Decimal("0.9")
    )
    again = await spec.build(_ctx(env), draft.payload, prior=stored)
    applied = await spec.apply(_ctx(env), stored, again)
    await env.s.refresh(env.line)
    stored.applied_entity_id = applied.entity_id
    stored.result = {"after_state": applied.after_state}
    stored.before_state = applied.before_state
    return draft, stored


def _field(draft, key: str):
    for field in draft.fields:
        got = field["key"] if isinstance(field, dict) else field.key
        if got == key:
            return field
    raise AssertionError(f"no field {key}")


# ── grounding rules ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("rate", "current", "text", "given"),
    [
        ("185.5", "200", "set it to 185,50 EUR", True),
        ("1250", "200", "use 1.250 per piece", True),
        ("1250", "200", "use 1 250 per piece", True),
        ("220", "200", "raise the rate by 10 %", True),
        ("180", "200", "10% cheaper please", True),
        ("187", "200", "find a price for this wall", False),
        ("187", "200", "price this C30/37 wall", False),
        ("187", "0", "", False),
    ],
)
def test_a_rate_counts_as_given_only_when_the_person_wrote_it(rate, current, text, given) -> None:
    assert rates.rate_was_given(rate, current, text) is given


def test_only_the_persons_own_words_count() -> None:
    history = [{"role": "user", "content": "price it"}, {"role": "assistant", "content": "about 187 EUR"}]
    assert "187" not in written_by_person(history, "ok, do that")


def test_a_section_priced_per_tonne_is_read_per_metre() -> None:
    beam = SimpleNamespace(rate="2000", mass_basis="t", mass_per_unit="44.7")
    assert rates.rate_per_unit(beam) == Decimal("89.4")


def test_every_new_refusal_has_a_text() -> None:
    for code in ("rate_needs_source", "cost_item_not_found", "rate_no_fx", "no_resources"):
        assert labels.ERRORS[code]


# ── the cost database, as the advisor searched it ───────────────────────────


@pytest.mark.asyncio
async def test_a_search_names_currency_region_source_and_build_up(env) -> None:
    out = await handle_search_cwicr_database(
        env.s, {"query": f"reinforced wall {TAG}", "region": "DE_BERLIN", "unit": "m3"}, str(USER)
    )
    assert out["renderer"] == "cost_items_table", out
    items = out["data"]["items"]
    assert [i["code"] for i in items] == [f"{TAG}-WALL"]  # not the other region, not the private row
    assert (items[0]["rate"], items[0]["currency"], items[0]["region"]) == ("215", "EUR", "DE_BERLIN")
    assert [r["quantity"] for r in items[0]["resources"]] == [1.0, 2.5]
    [cite] = out["data"]["citations"]
    assert cite["deep_link"] == f"/costs?q={TAG}-WALL&region=DE_BERLIN" and "215.00 EUR/m3" in cite["quote"]

    # A region without a price base: the rates found elsewhere come with their own region, said plainly.
    missing = f"ZZ_{TAG}"
    other = await handle_search_cwicr_database(env.s, {"query": f"reinforced wall {TAG}", "region": missing}, str(USER))
    # Other tests' cost items share the database and the words; only this test's codes say anything here.
    assert {i["region"] for i in other["data"]["items"] if i["code"].startswith(TAG)} == {"DE_BERLIN", "USA_USD"}
    assert f"none of them in {missing}" in other["summary"]


# ── the position copilot's edits ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_selected_position_is_in_the_prompt_with_its_neighbours(env) -> None:
    doc = ChatDocumentContext(kind="boq", id=str(env.bill.id), selection=[str(env.line.id)])
    facts = (await resolve_document(env.s, str(USER), doc)).facts
    [chosen] = facts["selected_positions"]
    assert (chosen["ordinal"], chosen["quantity"], chosen["unit_rate"]) == ("03.012", "10", "200")
    assert facts["nearby_positions"] == ["03.011 Formwork (m2)"]


@pytest.mark.asyncio
async def test_a_rate_from_the_cost_database_is_read_there_and_marks_the_line(env) -> None:
    spec = BOQUpdatePositionSpec()
    # The model's own number is ignored: the row says 215.
    draft, action = await _accept(env, spec, {"cost_item_id": str(env.wall.id), "unit_rate": 1, "_user_text": ""})
    assert "215.00 EUR/m3" in str(_field(draft, "price_source"))
    assert float(env.line.unit_rate) == 215 and float(env.line.total) == 2150
    assert env.line.source == "ai_copilot_accepted" and float(env.line.confidence) == 0.9
    await spec.revert(_ctx(env), action)
    await env.s.refresh(env.line)
    assert float(env.line.unit_rate) == 200 and env.line.source == "manual"


@pytest.mark.asyncio
async def test_an_invented_rate_a_hidden_row_and_a_missing_exchange_rate_are_refused(env) -> None:
    cases = [
        ({"unit_rate": 187, "_user_text": "find a price"}, "rate_needs_source"),
        ({"cost_item_id": str(env.hidden.id)}, "cost_item_not_found"),
        ({"cost_item_id": "NO-SUCH-CODE"}, "cost_item_not_found"),
        ({"cost_item_id": str(env.dollars.id)}, "rate_no_fx"),
    ]
    for args, code in cases:
        with pytest.raises(ActionError) as exc:
            await BOQUpdatePositionSpec().build(_ctx(env), {"position_id": str(env.line.id), **args})
        assert exc.value.code == code


@pytest.mark.asyncio
async def test_a_rate_the_person_typed_keeps_the_line_marked_as_theirs(env) -> None:
    await _accept(env, BOQUpdatePositionSpec(), {"unit_rate": 190, "_user_text": "make it 190"})
    assert float(env.line.unit_rate) == 190 and env.line.source == "manual"


@pytest.mark.asyncio
async def test_resources_of_a_database_row_price_the_line_and_undo_removes_them(env) -> None:
    spec = BOQAddResourcesSpec()
    draft, action = await _accept(env, spec, {"cost_item_id": str(env.wall.id)})
    assert float(_field(draft, "unit_rate").value) == 215
    rows = env.line.metadata_["resources"]
    assert [(r["name"], r["type"], r["code"]) for r in rows] == [
        ("Concrete C30/37", "material", "MAT-1"),
        ("Labour", "labor", "LAB-1"),
    ]
    assert float(env.line.unit_rate) == 215 and float(env.line.total) == 2150
    assert env.line.source == "ai_copilot_accepted"
    await spec.revert(_ctx(env), action)
    await env.s.refresh(env.line)
    assert not env.line.metadata_.get("resources")
    assert float(env.line.unit_rate) == 200 and env.line.source == "manual"


@pytest.mark.asyncio
async def test_two_resource_suggestions_can_both_be_accepted(env) -> None:
    spec = BOQAddResourcesSpec()
    args = {"position_id": str(env.line.id), "cost_item_id": str(env.wall.id)}
    first, second = await spec.build(_ctx(env), args), await spec.build(_ctx(env), args)
    for draft in (first, second):
        action = SimpleNamespace(
            id=uuid.uuid4(), payload=draft.payload, before_state=draft.before_state, confidence=None
        )
        await spec.apply(_ctx(env), action, await spec.build(_ctx(env), draft.payload, prior=action))
    await env.s.refresh(env.line)
    assert len(env.line.metadata_["resources"]) == 4 and float(env.line.unit_rate) == 430


@pytest.mark.asyncio
async def test_a_resource_needs_a_database_row_or_a_price_the_person_wrote(env) -> None:
    row = {"name": "Crane", "type": "equipment", "unit": "h", "quantity": 0.5, "unit_rate": 90}
    args = {"position_id": str(env.line.id), "resources": [row]}
    with pytest.raises(ActionError) as exc:
        await BOQAddResourcesSpec().build(_ctx(env), {**args, "_user_text": "add a crane"})
    assert exc.value.code == "rate_needs_source"
    draft = await BOQAddResourcesSpec().build(_ctx(env), {**args, "_user_text": "add a crane, 90 EUR/h"})
    assert draft.payload["resources"][0]["unit_rate"] == 90


@pytest.mark.asyncio
async def test_a_locked_bill_and_a_person_without_edit_rights_are_refused(env) -> None:
    args = {"position_id": str(env.line.id), "cost_item_id": str(env.wall.id)}
    spec = BOQAddResourcesSpec()
    draft = await spec.build(_ctx(env), args)
    with pytest.raises(ActionError) as denied:
        await spec.check_apply_gates(_ctx(env, role="viewer"), draft.payload)
    assert denied.value.code == "forbidden"
    env.bill.is_locked = True
    await env.s.flush()
    with pytest.raises(ActionError) as locked:
        await spec.build(_ctx(env), args)
    assert locked.value.code == "locked"


# ── the advisor's permission ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_cost_advice_still_needs_the_advisors_permission(env) -> None:
    request = StreamChatRequest(message="What does plaster cost?", client_context={"module": "cost_advisor"})
    frames = [f async for f in ERPChatService(env.s).stream_response(str(OTHER), request)]
    assert any(f.startswith("event: error") and "cost advice" in f for f in frames)
    assert not any(f.startswith("event: session_id") for f in frames)
