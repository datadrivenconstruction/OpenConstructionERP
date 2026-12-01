# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed dayworks and agreed measurements stay as signed; a claim settled at 0 is worth 0.

A signed daywork sheet carries the total the owner signed and it flows into the
final account; an agreed site measurement is the quantity both parties put
their names to. Neither is rewritten by an edit afterwards (409, as for a
completed variation order). A disputed sheet goes back to draft to be changed.
A disruption claim agreed at nothing adds nothing to the final account.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.modules.variations.schemas import (
    DayworkSheetCreate,
    DayworkSheetLineCreate,
    DayworkSheetLineUpdate,
    DayworkSheetUpdate,
    DisruptionClaimCreate,
    DisruptionClaimUpdate,
    ExtensionOfTimeClaimCreate,
    ExtensionOfTimeClaimUpdate,
    FinalAccountCreate,
    SiteMeasurementCreate,
    SiteMeasurementUpdate,
)
from tests.unit.test_variations import _make_service

PROJECT_ID = uuid.UUID("00000000-0000-0000-0000-00000000da01")
PUBLISH = "app.modules.variations.service.event_bus.publish_detached"


def _line(sheet_id: uuid.UUID, qty: str = "2") -> DayworkSheetLineCreate:
    return DayworkSheetLineCreate(
        sheet_id=sheet_id,
        line_type="labor",
        description="labour",
        quantity=Decimal(qty),
        unit="h",
        unit_rate=Decimal("50"),
    )


async def _signed_sheet() -> tuple[Any, Any, Any]:
    svc = _make_service()
    with patch(PUBLISH):
        sheet = await svc.create_daywork_sheet(DayworkSheetCreate(project_id=PROJECT_ID, currency="EUR"), user_id="u1")
        line = await svc.add_daywork_line(_line(sheet.id))
        await svc.sign_daywork_sheet(sheet.id, signer_id="u1")
    assert sheet.total_amount == Decimal("100")
    return svc, sheet, line


@pytest.mark.asyncio
async def test_a_signed_sheet_refuses_an_edit() -> None:
    svc, sheet, _ = await _signed_sheet()
    with pytest.raises(HTTPException) as exc:
        await svc.update_daywork_sheet(sheet.id, DayworkSheetUpdate(markup_percent=Decimal("15")))
    assert exc.value.status_code == 409


_LINE_CHANGES = {
    "add": lambda svc, sheet, line: svc.add_daywork_line(_line(sheet.id, "5")),
    "update": lambda svc, sheet, line: svc.update_daywork_line(line.id, DayworkSheetLineUpdate(quantity=Decimal("9"))),
    "delete": lambda svc, sheet, line: svc.delete_daywork_line(line.id),
    "bulk": lambda svc, sheet, line: svc.bulk_daywork_lines(sheet.id, [_line(sheet.id, "1")]),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("change", sorted(_LINE_CHANGES))
async def test_a_signed_sheet_refuses_line_changes_and_keeps_its_total(change: str) -> None:
    svc, sheet, line = await _signed_sheet()
    with pytest.raises(HTTPException) as exc, patch(PUBLISH):
        await _LINE_CHANGES[change](svc, sheet, line)
    assert exc.value.status_code == 409
    assert sheet.total_amount == Decimal("100")


@pytest.mark.asyncio
async def test_a_signed_sheet_is_not_deleted() -> None:
    svc, sheet, _ = await _signed_sheet()
    with pytest.raises(HTTPException) as exc:
        await svc.delete_daywork_sheet(sheet.id)
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_a_draft_sheet_is_still_edited() -> None:
    svc = _make_service()
    with patch(PUBLISH):
        sheet = await svc.create_daywork_sheet(DayworkSheetCreate(project_id=PROJECT_ID, currency="EUR"), user_id="u1")
        line = await svc.add_daywork_line(_line(sheet.id))
        await svc.update_daywork_line(line.id, DayworkSheetLineUpdate(quantity=Decimal("3")))
        await svc.update_daywork_sheet(sheet.id, DayworkSheetUpdate(description="Pump hire"))
    assert sheet.total_amount == Decimal("150")


async def _measurement(svc: Any) -> Any:
    with patch(PUBLISH):
        return await svc.record_site_measurement(
            SiteMeasurementCreate(
                project_id=PROJECT_ID, location="Block A", unit="m2", measured_quantity=Decimal("12.5")
            ),
            user_id="u1",
        )


@pytest.mark.asyncio
async def test_an_agreed_measurement_refuses_an_edit_and_a_delete() -> None:
    svc = _make_service()
    sm = await _measurement(svc)
    with patch(PUBLISH):
        await svc.agree_site_measurement(sm.id, user_id="u1")
    with pytest.raises(HTTPException) as exc:
        await svc.update_site_measurement(sm.id, SiteMeasurementUpdate(measured_quantity=Decimal("40")))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        await svc.delete_site_measurement(sm.id)
    assert exc.value.status_code == 409
    assert sm.measured_quantity == Decimal("12.5")


@pytest.mark.asyncio
async def test_an_unagreed_measurement_is_still_edited() -> None:
    svc = _make_service()
    sm = await _measurement(svc)
    await svc.update_site_measurement(sm.id, SiteMeasurementUpdate(measured_quantity=Decimal("13")))
    assert sm.measured_quantity == Decimal("13")


@pytest.mark.asyncio
async def test_a_claim_agreed_at_zero_adds_nothing_to_the_final_account() -> None:
    svc = _make_service()
    with patch(PUBLISH):
        await svc.create_final_account(
            FinalAccountCreate(
                project_id=PROJECT_ID,
                original_contract_value=Decimal("1000000"),
                currency="EUR",
                retention_held=Decimal("0"),
                retention_released=Decimal("0"),
            ),
        )
        claim = await svc.submit_disruption_claim(
            DisruptionClaimCreate(
                project_id=PROJECT_ID, description="x", cost_amount=Decimal("25000"), currency="EUR", status="agreed"
            ),
        )
        claim.decided_amount = Decimal("0")
        fa = await svc.recompute_final_account(PROJECT_ID)
    assert fa.claims_total == Decimal("0")
    assert fa.final_value == Decimal("1000000")


async def _submitted_claim(svc: Any) -> Any:
    with patch(PUBLISH):
        claim = await svc.submit_disruption_claim(
            DisruptionClaimCreate(project_id=PROJECT_ID, description="x", cost_amount=Decimal("25000"), currency="EUR"),
        )
        await svc.transition_disruption(claim.id, "submitted")
    return claim


@pytest.mark.asyncio
async def test_an_agreed_claim_refuses_an_edit_and_a_delete() -> None:
    svc = _make_service()
    claim = await _submitted_claim(svc)
    with patch(PUBLISH):
        await svc.transition_disruption(claim.id, "agreed", decided_amount=Decimal("18000"))
    with pytest.raises(HTTPException) as exc:
        await svc.update_disruption_claim(claim.id, DisruptionClaimUpdate(decided_amount=Decimal("40000")))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        await svc.delete_disruption_claim(claim.id)
    assert exc.value.status_code == 409
    assert claim.decided_amount == Decimal("18000")


@pytest.mark.asyncio
async def test_a_submitted_claim_is_still_edited() -> None:
    svc = _make_service()
    claim = await _submitted_claim(svc)
    await svc.update_disruption_claim(claim.id, DisruptionClaimUpdate(cost_amount=Decimal("26000")))
    assert claim.cost_amount == Decimal("26000")


async def _submitted_eot(svc: Any) -> Any:
    with patch(PUBLISH):
        claim = await svc.submit_eot_claim(
            ExtensionOfTimeClaimCreate(project_id=PROJECT_ID, description="x", requested_days=20),
        )
        await svc.transition_eot(claim.id, "submitted")
    return claim


@pytest.mark.asyncio
async def test_a_granted_eot_claim_refuses_an_edit_and_a_delete() -> None:
    svc = _make_service()
    claim = await _submitted_eot(svc)
    with patch(PUBLISH):
        await svc.transition_eot(claim.id, "granted", granted_days=12)
    with pytest.raises(HTTPException) as exc:
        await svc.update_eot_claim(claim.id, ExtensionOfTimeClaimUpdate(granted_days=30))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        await svc.delete_eot_claim(claim.id)
    assert exc.value.status_code == 409
    assert claim.granted_days == 12


@pytest.mark.asyncio
async def test_a_submitted_eot_claim_is_still_edited() -> None:
    svc = _make_service()
    claim = await _submitted_eot(svc)
    await svc.update_eot_claim(claim.id, ExtensionOfTimeClaimUpdate(requested_days=25))
    assert claim.requested_days == 25
