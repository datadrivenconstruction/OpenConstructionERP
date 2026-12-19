"""A purchase order number is typed at creation or left to the generator, and corrected on a draft only."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.procurement.schemas import POUpdate
from tests.unit.test_procurement import _approvable_po_data, _make_service


async def _two_orders() -> tuple[Any, Any, Any]:
    svc = _make_service()
    first = await svc.create_po(_approvable_po_data())
    data = _approvable_po_data()
    data.po_number = "UAE-2026-77"
    second = await svc.create_po(data)
    return svc, first, second


@pytest.mark.asyncio
async def test_a_typed_number_is_kept_and_an_empty_one_is_generated() -> None:
    svc, first, second = await _two_orders()
    assert second.po_number == "UAE-2026-77"
    assert first.po_number.startswith("PO-")


@pytest.mark.asyncio
async def test_a_draft_can_be_renumbered() -> None:
    svc, first, _ = await _two_orders()
    updated = await svc.update_po(first.id, POUpdate(po_number="  SITE-A/0012 "))
    assert updated.po_number == "SITE-A/0012"


@pytest.mark.asyncio
async def test_renumbering_to_a_number_already_used_in_the_project_is_409() -> None:
    svc, first, second = await _two_orders()
    with pytest.raises(HTTPException) as exc:
        await svc.update_po(first.id, POUpdate(po_number=second.po_number))
    assert exc.value.status_code == 409
    assert "already exists" in exc.value.detail


@pytest.mark.asyncio
async def test_sending_the_current_number_back_is_not_a_collision() -> None:
    svc, first, _ = await _two_orders()
    updated = await svc.update_po(first.id, POUpdate(po_number=first.po_number, notes="x"))
    assert updated.po_number == first.po_number


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["approved", "issued", "cancelled"])
async def test_a_number_cannot_change_once_the_order_left_draft(status: str) -> None:
    svc, first, _ = await _two_orders()
    keep = first.po_number
    svc.po_repo.rows[first.id].status = status
    with pytest.raises(HTTPException) as exc:
        await svc.update_po(first.id, POUpdate(po_number="NEW-1"))
    assert exc.value.status_code == 409
    assert "draft" in exc.value.detail
    assert svc.po_repo.rows[first.id].po_number == keep


def test_a_blank_number_is_refused_by_the_schema() -> None:
    with pytest.raises(ValidationError):
        POUpdate(po_number="   ")
