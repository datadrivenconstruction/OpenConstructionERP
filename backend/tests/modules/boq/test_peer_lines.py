# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Linked occurrences of a recurring line (issue #593).

The worked example: one bill carries "RC wall C30/37, m3" three times, once
per storey, with 10, 4 and 6 m3. The estimator links the three from the first
one, priced at 185 per m3. From then on an edit of any of them reaches the
other two, and each keeps its own quantity and total. Row checks read the
table directly, past the identity map.

Run:
    cd backend
    python -m pytest tests/modules/boq/test_peer_lines.py -q
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.validation.engine import ValidationContext
from app.core.validation.rules import LinkedOccurrencesAgree
from app.modules.boq.models import BOQ, Position
from app.modules.boq.peer_lines import changed_meta_keys, peer_metadata
from app.modules.boq.schemas import BulkPositionUpdate, PositionCreate, PositionUpdate
from app.modules.boq.service import BOQService
from app.modules.projects.models import Project
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _bill(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    project = Project(name=f"Peers {uuid.uuid4().hex[:6]}", currency="EUR", region="DACH", owner_id=uuid.uuid4())
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Shell and core", status="draft", metadata_={})
    session.add(boq)
    await session.flush()
    ids = (project.id, boq.id)
    session.expunge(boq)
    return ids


async def _add(session: AsyncSession, boq_id: uuid.UUID, **fields: Any) -> uuid.UUID:
    pos = await BOQService(session).add_position(PositionCreate(boq_id=boq_id, **fields))
    return pos.id


async def _row(session: AsyncSession, pid: uuid.UUID) -> dict[str, Any]:
    row = (
        await session.execute(
            select(
                Position.description,
                Position.unit,
                Position.quantity,
                Position.unit_rate,
                Position.total,
                Position.reference_code,
                Position.cad_element_ids,
                Position.link_role,
                Position.link_group_id,
                Position.metadata_,
            ).where(Position.id == pid)
        )
    ).one()
    keys = (
        "description",
        "unit",
        "quantity",
        "unit_rate",
        "total",
        "reference_code",
        "cad_element_ids",
        "link_role",
        "link_group_id",
        "metadata",
    )
    return dict(zip(keys, row, strict=True))


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


async def _three_walls(session: AsyncSession) -> dict[str, Any]:
    _, boq_id = await _bill(session)
    a = await _add(
        session,
        boq_id,
        ordinal="01.010",
        description="RC wall C30/37",
        unit="m3",
        quantity=10,
        unit_rate=185,
        reference_code="W-01",
    )
    b = await _add(
        session,
        boq_id,
        ordinal="02.010",
        description="RC wall C30/37",
        unit="m3",
        quantity=4,
        unit_rate=170,
        reference_code="W-02",
        cad_element_ids=["wall-2F"],
    )
    c = await _add(session, boq_id, ordinal="03.010", description="RC wall C30/37 ", unit="m3", quantity=6, unit_rate=0)
    return {"boq": boq_id, "a": a, "b": b, "c": c}


async def _linked(session: AsyncSession) -> dict[str, Any]:
    w = await _three_walls(session)
    res = await BOQService(session).link_peer_lines(w["boq"], [w["b"], w["c"]], w["a"])
    w["group"] = res["link_group_id"]
    return w


# ── Linking ──────────────────────────────────────────────────────────────────


class TestLinking:
    async def test_the_occurrences_take_the_source_definition_and_keep_their_own_values(self, session) -> None:
        w = await _three_walls(session)
        res = await BOQService(session).link_peer_lines(w["boq"], [w["b"], w["c"]], w["a"])
        assert res["linked"] == 2
        assert res["member_count"] == 3
        a, b, c = [await _row(session, w[k]) for k in "abc"]
        for row in (a, b, c):
            assert row["link_role"] == "peer"
            assert row["link_group_id"] == res["link_group_id"]
            assert _d(row["unit_rate"]) == Decimal("185")
            assert row["description"] == "RC wall C30/37"
        assert (_d(a["total"]), _d(b["total"]), _d(c["total"])) == (Decimal("1850"), Decimal("740"), Decimal("1110"))
        assert _d(b["quantity"]) == Decimal("4")
        assert b["reference_code"] == "W-02"
        assert b["cad_element_ids"] == ["wall-2F"]

    async def test_a_detached_line_is_reconnected_by_linking_it_to_a_member(self, session) -> None:
        w = await _linked(session)
        svc = BOQService(session)
        await svc.unlink_position(w["c"])
        await svc.update_position(w["c"], PositionUpdate(unit_rate=Decimal("150")))
        res = await svc.link_peer_lines(w["boq"], [w["c"]], w["b"])
        assert res["link_group_id"] == w["group"]
        c = await _row(session, w["c"])
        assert c["link_group_id"] == w["group"]
        assert _d(c["unit_rate"]) == Decimal("185")

    async def test_a_line_measured_in_another_unit_is_refused(self, session) -> None:
        w = await _three_walls(session)
        other = await _add(session, w["boq"], ordinal="04.010", description="RC wall C30/37", unit="m2", quantity=3)
        with pytest.raises(HTTPException) as exc:
            await BOQService(session).link_peer_lines(w["boq"], [other], w["a"])
        assert exc.value.status_code == 422
        assert (await _row(session, w["a"]))["link_role"] is None

    async def test_a_line_that_follows_a_shared_code_is_refused(self, session) -> None:
        w = await _three_walls(session)
        await session.execute(
            update(Position).where(Position.id == w["b"]).values(link_role="instance", link_group_id=uuid.uuid4())
        )
        with pytest.raises(HTTPException) as exc:
            await BOQService(session).link_peer_lines(w["boq"], [w["b"]], w["a"])
        assert exc.value.status_code == 409

    async def test_a_line_already_linked_elsewhere_is_refused(self, session) -> None:
        w = await _three_walls(session)
        svc = BOQService(session)
        await svc.link_peer_lines(w["boq"], [w["b"]], w["a"])
        d = await _add(session, w["boq"], ordinal="05.010", description="RC wall C30/37", unit="m3", quantity=2)
        with pytest.raises(HTTPException) as exc:
            await svc.link_peer_lines(w["boq"], [w["b"]], d)
        assert exc.value.status_code == 409

    async def test_a_section_is_refused(self, session) -> None:
        w = await _three_walls(session)
        section = await _add(
            session, w["boq"], ordinal="01", description="Walls", unit="section", quantity=0, unit_rate=0
        )
        with pytest.raises(HTTPException) as exc:
            await BOQService(session).link_peer_lines(w["boq"], [section], w["a"])
        assert exc.value.status_code == 422

    async def test_a_line_of_another_bill_is_not_found(self, session) -> None:
        w = await _three_walls(session)
        _, other_boq = await _bill(session)
        stranger = await _add(session, other_boq, ordinal="01.010", description="RC wall C30/37", unit="m3", quantity=1)
        with pytest.raises(HTTPException) as exc:
            await BOQService(session).link_peer_lines(w["boq"], [stranger], w["a"])
        assert exc.value.status_code == 404

    async def test_a_locked_bill_refuses_the_link(self, session) -> None:
        w = await _three_walls(session)
        await session.execute(update(BOQ).where(BOQ.id == w["boq"]).values(is_locked=True, status="final"))
        with pytest.raises(HTTPException) as exc:
            await BOQService(session).link_peer_lines(w["boq"], [w["b"]], w["a"])
        assert exc.value.status_code == 409


# ── Propagation ──────────────────────────────────────────────────────────────


class TestPropagation:
    async def test_an_edit_of_any_line_reaches_the_others_without_detaching_it(self, session) -> None:
        w = await _linked(session)
        edited = await BOQService(session).update_position(
            w["b"], PositionUpdate(unit_rate=Decimal("200"), description="RC wall C35/45")
        )
        assert edited._link_propagation_info["peer_propagated_to"] == 2
        for key, qty in (("a", 10), ("b", 4), ("c", 6)):
            row = await _row(session, w[key])
            assert row["link_role"] == "peer", key
            assert row["description"] == "RC wall C35/45"
            assert _d(row["unit_rate"]) == Decimal("200")
            assert _d(row["total"]) == Decimal(200 * qty)

    async def test_a_quantity_stays_on_its_own_line(self, session) -> None:
        w = await _linked(session)
        await BOQService(session).update_position(w["a"], PositionUpdate(quantity=12))
        a, b = await _row(session, w["a"]), await _row(session, w["b"])
        assert _d(a["total"]) == Decimal("2220")
        assert _d(b["quantity"]) == Decimal("4")
        assert _d(b["total"]) == Decimal("740")

    async def test_resources_travel_and_each_line_keeps_its_own_measurement_source(self, session) -> None:
        w = await _linked(session)
        svc = BOQService(session)
        bim = {"model_id": "m1", "element_ids": ["wall-2F"]}
        await session.execute(update(Position).where(Position.id == w["b"]).values(metadata_={"bim_qty_source": bim}))
        resources = [
            {"name": "Concrete C30/37", "type": "material", "unit": "m3", "quantity": 1.02, "unit_rate": 120},
            {"name": "Formwork crew", "type": "labor", "unit": "h", "quantity": 1.5, "unit_rate": 40},
        ]
        await svc.update_position(w["a"], PositionUpdate(metadata={"resources": resources}))
        a, b = await _row(session, w["a"]), await _row(session, w["b"])
        assert _d(a["unit_rate"]) == Decimal("182.4")
        assert _d(b["unit_rate"]) == Decimal("182.4")
        assert _d(b["total"]) == Decimal("729.6")
        assert [r["name"] for r in b["metadata"]["resources"]] == ["Concrete C30/37", "Formwork crew"]
        assert b["metadata"]["bim_qty_source"] == bim

    async def test_a_key_that_belongs_to_one_line_does_not_travel(self, session) -> None:
        w = await _linked(session)
        svc = BOQService(session)
        stored = (await _row(session, w["a"]))["metadata"]
        await svc.update_position(w["a"], PositionUpdate(metadata={**stored, "custom_fields": {"floor": "1F"}}))
        assert "custom_fields" not in (await _row(session, w["b"]))["metadata"]

    async def test_undo_is_an_edit_back_and_reaches_the_group_too(self, session) -> None:
        w = await _linked(session)
        svc = BOQService(session)
        await svc.update_position(w["c"], PositionUpdate(unit_rate=Decimal("210")))
        await svc.update_position(w["c"], PositionUpdate(unit_rate=Decimal("185")))
        assert _d((await _row(session, w["a"]))["unit_rate"]) == Decimal("185")
        assert _d((await _row(session, w["b"]))["unit_rate"]) == Decimal("185")

    async def test_a_rate_factor_over_the_whole_group_is_applied_once(self, session) -> None:
        w = await _linked(session)
        res = await BOQService(session).bulk_update_positions(
            w["boq"], BulkPositionUpdate(ids=[w["a"], w["b"], w["c"]], rate_factor=1.1)
        )
        assert res.updated == 3
        for key in "abc":
            assert _d((await _row(session, w[key]))["unit_rate"]) == Decimal("203.5")


class TestWholeLineResources:
    """#555: a ``per_position`` line keeps its basis and its own whole-line quantities."""

    async def _mixed(self, session: AsyncSession) -> dict[str, Any]:
        w = await _three_walls(session)
        svc = BOQService(session)
        rows = [{"name": "Concrete", "type": "material", "unit": "m3", "quantity": 1, "unit_rate": 120}]
        await svc.update_position(w["a"], PositionUpdate(metadata={"resources": rows}))
        await session.execute(
            update(Position).where(Position.id == w["b"]).values(metadata_={"resource_quantity_basis": "per_position"})
        )
        await svc.link_peer_lines(w["boq"], [w["b"]], w["a"])
        return w

    async def test_linking_rebuilds_the_whole_line_quantities_from_the_shared_norms(self, session) -> None:
        w = await self._mixed(session)
        b = await _row(session, w["b"])
        assert b["metadata"]["resource_quantity_basis"] == "per_position"
        assert b["metadata"]["resources"][0]["quantity_for_position"] == 4
        assert _d(b["unit_rate"]) == Decimal("120")
        assert _d(b["total"]) == Decimal("480")

    async def test_a_new_quantity_rescales_the_line_and_keeps_the_group_price(self, session) -> None:
        w = await self._mixed(session)
        await BOQService(session).update_position(w["b"], PositionUpdate(quantity=5))
        a, b = await _row(session, w["a"]), await _row(session, w["b"])
        assert b["metadata"]["resources"][0]["quantity_for_position"] == 5
        assert _d(b["unit_rate"]) == Decimal("120")
        assert _d(b["total"]) == Decimal("600")
        assert _d(a["unit_rate"]) == Decimal("120")
        assert "quantity_for_position" not in a["metadata"]["resources"][0]


# ── Leaving the group, and keeping it through copies ─────────────────────────


class TestMembership:
    async def test_unlinking_one_of_three_keeps_the_other_two_linked(self, session) -> None:
        w = await _linked(session)
        await BOQService(session).unlink_position(w["c"])
        c, a = await _row(session, w["c"]), await _row(session, w["a"])
        assert c["link_role"] is None
        assert _d(c["unit_rate"]) == Decimal("185")
        assert a["link_group_id"] == w["group"]

    async def test_a_group_left_with_one_line_is_dissolved_on_unlink(self, session) -> None:
        w = await _three_walls(session)
        svc = BOQService(session)
        await svc.link_peer_lines(w["boq"], [w["b"]], w["a"])
        await svc.unlink_position(w["b"])
        assert (await _row(session, w["a"]))["link_group_id"] is None

    async def test_a_group_left_with_one_line_is_dissolved_on_delete(self, session) -> None:
        w = await _three_walls(session)
        svc = BOQService(session)
        await svc.link_peer_lines(w["boq"], [w["b"]], w["a"])
        await svc.delete_position(w["b"])
        a = await _row(session, w["a"])
        assert (a["link_role"], a["link_group_id"]) == (None, None)

    async def test_a_duplicate_of_an_occurrence_joins_its_group(self, session) -> None:
        w = await _linked(session)
        copy = await BOQService(session).duplicate_position(w["b"])
        row = await _row(session, copy.id)
        assert (row["link_role"], row["link_group_id"]) == ("peer", w["group"])
        assert "_link_src" not in row["metadata"]

    async def test_a_copy_of_the_bill_keeps_the_groups_under_new_ids(self, session) -> None:
        w = await _linked(session)
        copy = await BOQService(session).duplicate_boq(w["boq"])
        rows = (
            await session.execute(select(Position.link_role, Position.link_group_id).where(Position.boq_id == copy.id))
        ).all()
        groups = {g for role, g in rows if role == "peer"}
        assert len(rows) == 3
        assert len(groups) == 1
        assert w["group"] not in groups

    async def test_a_restored_snapshot_brings_the_links_back(self, session) -> None:
        w = await _linked(session)
        svc = BOQService(session)
        snap = await svc.create_snapshot(w["boq"], name="Before tender")
        await svc.unlink_position(w["c"])
        await svc.restore_snapshot(w["boq"], snap.id)
        rows = (
            await session.execute(select(Position.link_role, Position.link_group_id).where(Position.boq_id == w["boq"]))
        ).all()
        assert {r for r, _ in rows} == {"peer"}
        assert len({g for _, g in rows}) == 1

    async def test_the_links_answer_counts_the_occurrences(self, session) -> None:
        w = await _linked(session)
        links = await BOQService(session).list_links(w["a"])
        assert links.peer_count == 3
        assert links.master_id is None
        assert links.linked is True


# ── Pure pieces ──────────────────────────────────────────────────────────────


class TestDefinitionDiff:
    def test_a_new_whole_line_quantity_alone_is_not_a_change_of_the_definition(self) -> None:
        before = {"resources": [{"name": "Concrete", "quantity": 1, "quantity_for_position": 4}]}
        after = {"resources": [{"name": "Concrete", "quantity": 1, "quantity_for_position": 5}]}
        assert changed_meta_keys(before, after) == set()

    def test_only_definition_keys_count(self) -> None:
        assert changed_meta_keys({}, {"custom_fields": {"a": 1}, "cost_item_id": "x"}) == {"cost_item_id"}

    def test_a_key_the_source_dropped_is_dropped_on_the_target(self) -> None:
        out = peer_metadata({"cost_item_id": "old", "note": "keep"}, {}, {"cost_item_id"}, 3)
        assert out == {"note": "keep"}


class TestLinkedOccurrencesAgreeRule:
    async def _run(self, positions: list[dict[str, Any]]) -> list[Any]:
        return await LinkedOccurrencesAgree().validate(
            ValidationContext(data={"positions": positions}, metadata={"locale": "en"})
        )

    async def test_a_group_that_agrees_passes(self) -> None:
        rows = [
            {"id": "1", "ordinal": "01", "unit": "m3", "unit_rate": 185.0, "link_role": "peer", "link_group_id": "g"},
            {"id": "2", "ordinal": "02", "unit": "M3", "unit_rate": 185.0, "link_role": "peer", "link_group_id": "g"},
        ]
        (result,) = await self._run(rows)
        assert result.passed

    async def test_a_group_priced_twice_is_flagged(self) -> None:
        rows = [
            {"id": "1", "ordinal": "01", "unit": "m3", "unit_rate": 185.0, "link_role": "peer", "link_group_id": "g"},
            {"id": "2", "ordinal": "02", "unit": "m3", "unit_rate": 170.0, "link_role": "peer", "link_group_id": "g"},
            {"id": "3", "ordinal": "03", "unit": "m3", "unit_rate": 99.0, "link_role": None, "link_group_id": None},
        ]
        (result,) = await self._run(rows)
        assert not result.passed
        assert "01, 02" in result.message
        assert result.details["position_ids"] == ["1", "2"]
