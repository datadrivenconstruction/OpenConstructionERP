"""A bill of quantities read as a requirement source: technical text only, one project only."""

from __future__ import annotations

import uuid

import pytest

from app.modules.boq.models import BOQ, Position
from app.modules.requirement_spec.boq_source import BOQ_COLUMNS, position_row, read_boq
from app.modules.requirement_spec.errors import RequirementSpecError
from app.modules.requirement_spec.service import RequirementSpecService
from tests._pg import transactional_session


def _pos(**kw) -> Position:
    base = {"id": uuid.uuid4(), "ordinal": "01.01", "description": "Concrete C25/30", "unit": "m3"}
    return Position(**{**base, **kw})


def test_a_priced_item_becomes_one_technical_row_without_money():
    row = position_row(_pos(unit_rate="123.45", total="999", quantity="8", classification={"din276": "330"}, unit="m3"))
    assert row == {
        "entity": "01.01",
        "attribute": "description",
        "constraint_type": "equals",
        "constraint_value": "Concrete C25/30",
        "unit": "m3",
        "category": "330",
        "source_ref": "boq:01.01",
    }
    assert set(row) == set(BOQ_COLUMNS)
    assert "123" not in "".join(row.values()) and "999" not in "".join(row.values())


@pytest.mark.parametrize("kw", [{"unit": ""}, {"description": "  "}, {"ordinal": ""}])
def test_sections_and_empty_items_give_no_row(kw):
    assert position_row(_pos(**kw)) is None


@pytest.mark.parametrize(("ordinal", "unit"), [("A.2", "m2"), ("пп-7", "шт")])
def test_ordinals_and_units_of_any_country_pass_through(ordinal, unit):
    row = position_row(_pos(ordinal=ordinal, unit=unit))
    assert (row["entity"], row["unit"], row["source_ref"]) == (ordinal, unit, f"boq:{ordinal}")


@pytest.mark.asyncio
async def test_read_boq_is_scoped_to_the_project_and_ingests_through_a_profile():
    project, other = uuid.uuid4(), uuid.uuid4()
    async with transactional_session(disable_fks=True) as session:
        boq = BOQ(id=uuid.uuid4(), project_id=project, name="Structure")
        session.add(boq)
        session.add_all(
            [
                _pos(boq_id=boq.id, ordinal="01", description="Substructure", unit="", sort_order=0),
                _pos(boq_id=boq.id, ordinal="01.01", sort_order=1),
                _pos(boq_id=boq.id, ordinal="01.02", description="Rebar B500B", unit="kg", sort_order=2),
            ]
        )
        await session.flush()
        data = await read_boq(session, project, boq.id)
        assert [r["entity"] for r in data["rows"]] == ["01.01", "01.02"]
        assert data["skipped"] == 1 and data["source_ref"] == f"boq:{boq.id}"
        again = await read_boq(session, project, boq.id)
        assert again["source_hash"] == data["source_hash"]
        with pytest.raises(RequirementSpecError) as exc:
            await read_boq(session, other, boq.id)
        assert exc.value.status_code == 404

        svc = RequirementSpecService(session)
        actor = uuid.uuid4()
        await svc.create_profile(project, actor, code="boq", source_kind="boq")
        out = await svc.ingest_source(
            project,
            actor,
            profile_code="boq",
            source_ref=data["source_ref"],
            source_hash=data["source_hash"],
            rows=data["rows"],
            dry_run=True,
        )
        assert out["created"] == 2 and out["rejected"] == []
