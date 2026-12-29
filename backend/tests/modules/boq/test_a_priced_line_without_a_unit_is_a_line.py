# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One predicate tells a header from a line, and an export says what its total leaves out."""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.importers.excel import ExcelImporter
from app.modules.boq.models import BOQ
from app.modules.boq.pricing_mode import client_view_row
from app.modules.boq.router import _boq_list_items, _render_boq_csv, _render_boq_xlsx
from app.modules.boq.service import BOQService
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, add_markup, make_boq, make_project


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _odd_units(session: AsyncSession) -> uuid.UUID:
    """Headers spelled ``Section`` and `` ``, one m3 line of 100 and one line of 250 without a unit."""
    boq_id = await make_boq(session, await make_project(session))
    section = await add_line(session, boq_id, "1", unit="Section", description="Structure")
    await add_line(session, boq_id, "1.1", "1", "100", parent_id=section)
    await add_line(session, boq_id, "1.2", "1", "250", unit="", parent_id=section)
    await add_line(session, boq_id, "2", unit=" ", description="Finishes", sort_order=90)
    return boq_id


async def _exports(session: AsyncSession, boq_id: uuid.UUID) -> tuple[Any, bytes]:
    service = BOQService(session)
    structured = await service.get_boq_structured_for_export(boq_id)
    base, fx_map = await service.get_export_fx(boq_id)
    xlsx = _render_boq_xlsx(
        await service.get_boq_with_positions(boq_id),
        structured,
        custom_columns=[],
        project_line=None,
        base_ccy=base,
        fx_map=fx_map,
    )
    return xlsx, _render_boq_csv(structured, base, fx_map).encode("utf-8-sig")


@pytest.mark.asyncio
async def test_list_detail_and_statistics_count_the_same_lines(session: AsyncSession) -> None:
    boq_id = await _odd_units(session)
    service = BOQService(session)
    listed = (await _boq_list_items(service, [await session.get(BOQ, boq_id)]))[0]

    assert listed.position_count == 2
    assert (await service.get_boq_with_positions(boq_id)).position_count == 2
    assert (await service.get_statistics(boq_id)).position_count == 2


@pytest.mark.asyncio
async def test_the_workbook_prints_the_amount_of_a_line_without_a_unit(session: AsyncSession) -> None:
    xlsx, _ = await _exports(session, await _odd_units(session))

    rows = {row[0]: row for row in load_workbook(io.BytesIO(xlsx))["BOQ"].iter_rows(values_only=True) if row[0]}

    assert (rows["1.2"][3], rows["1.2"][4], rows["1.2"][5]) == (1, 250, 250)
    assert (rows["1"][3], rows["1"][5]) == (None, None)


@pytest.mark.asyncio
async def test_the_project_widgets_include_a_line_without_a_unit(session: AsyncSession) -> None:
    boq_id = await _odd_units(session)
    project_id = (await session.get(BOQ, boq_id)).project_id

    rows = await BOQService(session).get_line_items(project_id)

    assert [r["total_cost"] for r in rows] == [Decimal("250"), Decimal("100")]


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
async def test_an_export_names_the_money_it_leaves_out_and_reads_back(session: AsyncSession, fmt: str) -> None:
    boq_id = await make_boq(session, await make_project(session))
    await add_line(session, boq_id, "1", "1", "100")
    await add_line(session, boq_id, "2", "2", "250", currency="GBP")
    await add_markup(session, boq_id, "Overhead", "10")
    xlsx, csv_bytes = await _exports(session, boq_id)
    raw = xlsx if fmt == "xlsx" else csv_bytes

    if fmt == "xlsx":
        cells = [c for row in load_workbook(io.BytesIO(raw))["BOQ"].iter_rows(values_only=True) for c in row]
        text = "\n".join(str(c) for c in cells if c is not None)
    else:
        text = raw.decode("utf-8-sig")
    assert "Not in the total, no exchange rate: 500.00 GBP" in text

    imported = await ExcelImporter.parse(raw)
    assert [p.ordinal for p in imported.positions] == ["1", "2"]
    assert [m["name"] for m in imported.metadata["markup_items"]] == ["Overhead"]


@pytest.mark.asyncio
async def test_the_client_view_shows_a_line_without_a_unit_as_a_line(session: AsyncSession) -> None:
    boq_id = await _odd_units(session)
    rows = {p.ordinal: client_view_row(p) for p in await BOQService(session).position_repo.list_all_for_boq(boq_id)}

    assert {ordinal: row["is_section"] for ordinal, row in rows.items()} == {
        "1": True,
        "1.1": False,
        "1.2": False,
        "2": True,
    }
