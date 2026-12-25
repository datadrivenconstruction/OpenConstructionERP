# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The final account's value is the contract value; retention only changes what is due.

Worked example: 2,000,000 original, 80,000 of variation orders, 12,500 of
signed daywork and 7,500 of agreed claims make a final contract value of
2,100,000. Retention held 100,000 of which 40,000 is already released leaves
60,000 still held, so 2,040,000 is due.
"""

from __future__ import annotations

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
import sqlalchemy as sa

from app.modules.variations.models import FinalAccount
from app.modules.variations.schemas import (
    DayworkSheetCreate,
    DisruptionClaimCreate,
    FinalAccountCreate,
    FinalAccountResponse,
    VariationOrderCreate,
)
from app.modules.variations.service import final_contract_value
from tests.unit.test_variations import _make_service

PROJECT_ID = uuid.UUID("00000000-0000-0000-0000-00000000fa02")
PUBLISH = "app.modules.variations.service.event_bus.publish_detached"


def test_final_contract_value_adds_the_components_and_ignores_retention() -> None:
    assert final_contract_value("2000000", "80000", "12500", "7500") == Decimal("2100000")


def test_amount_due_takes_off_only_the_retention_still_held() -> None:
    fa = FinalAccount(
        final_value=Decimal("2100000"), retention_held=Decimal("100000"), retention_released=Decimal("40000")
    )
    assert fa.amount_due == Decimal("2040000")


@pytest.mark.asyncio
async def test_recompute_keeps_final_value_gross_and_reports_amount_due() -> None:
    svc = _make_service()
    with patch(PUBLISH):
        fa = await svc.create_final_account(
            FinalAccountCreate(
                project_id=PROJECT_ID,
                original_contract_value=Decimal("2000000"),
                currency="EUR",
                retention_held=Decimal("100000"),
                retention_released=Decimal("40000"),
            ),
        )
        await svc.create_order(
            VariationOrderCreate(project_id=PROJECT_ID, title="VO", final_cost_impact=Decimal("80000"), currency="EUR")
        )
        sheet = await svc.create_daywork_sheet(DayworkSheetCreate(project_id=PROJECT_ID, currency="EUR"), user_id="u1")
        sheet.status = "signed"
        sheet.total_amount = Decimal("12500")
        claim = await svc.submit_disruption_claim(
            DisruptionClaimCreate(
                project_id=PROJECT_ID, description="x", cost_amount=Decimal("7500"), currency="EUR", status="agreed"
            ),
        )
        claim.decided_amount = Decimal("7500")
        fa = await svc.recompute_final_account(PROJECT_ID)

    assert fa.final_value == Decimal("2100000")
    assert fa.retention_held == Decimal("100000")
    assert fa.amount_due == Decimal("2040000")


def test_the_response_carries_final_value_retention_and_amount_due_as_strings() -> None:
    from datetime import UTC, datetime

    fa = FinalAccount(
        id=uuid.uuid4(),
        project_id=PROJECT_ID,
        original_contract_value=Decimal("2000000"),
        variations_total=Decimal("80000"),
        daywork_total=Decimal("12500"),
        claims_total=Decimal("7500"),
        retention_held=Decimal("100000"),
        retention_released=Decimal("40000"),
        final_value=Decimal("2100000"),
        currency="EUR",
        status="draft",
    )
    fa.created_at = fa.updated_at = datetime(2026, 12, 20, tzinfo=UTC)
    body = FinalAccountResponse.model_validate(fa).model_dump(mode="json")
    assert body["final_value"] == "2100000"
    assert body["retention_held"] == "100000"
    assert body["amount_due"] == "2040000"


def _load_migration():
    path = Path(__file__).resolve().parents[3] / "alembic" / "versions" / "vvar01_final_value_gross.py"
    spec = importlib.util.spec_from_file_location("vvar01_final_value_gross", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_the_migration_restates_stored_rows_gross_and_back() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE TABLE oe_variations_final_account (id TEXT PRIMARY KEY, original_contract_value TEXT, "
                "variations_total TEXT, daywork_total TEXT, claims_total TEXT, retention_held TEXT, "
                "retention_released TEXT, final_value TEXT)"
            )
        )
        # The old net value: 2,100,000 - 100,000 + 40,000.
        conn.execute(
            sa.text(
                "INSERT INTO oe_variations_final_account VALUES "
                "('a', '2000000', '80000', '12500', '7500', '100000', '40000', '2040000')"
            )
        )
        migration = _load_migration()
        with patch.object(migration.op, "get_bind", return_value=conn, create=True):
            migration.upgrade()
            assert Decimal(conn.execute(sa.text("SELECT final_value FROM oe_variations_final_account")).scalar()) == (
                Decimal("2100000")
            )
            migration.upgrade()  # idempotent
            assert Decimal(conn.execute(sa.text("SELECT final_value FROM oe_variations_final_account")).scalar()) == (
                Decimal("2100000")
            )
            migration.downgrade()
            assert Decimal(conn.execute(sa.text("SELECT final_value FROM oe_variations_final_account")).scalar()) == (
                Decimal("2040000")
            )


def test_the_migration_leaves_a_negotiated_value_alone_both_ways() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE TABLE oe_variations_final_account (id TEXT PRIMARY KEY, original_contract_value TEXT, "
                "variations_total TEXT, daywork_total TEXT, claims_total TEXT, retention_held TEXT, "
                "retention_released TEXT, final_value TEXT)"
            )
        )
        # Neither the gross 2,100,000 nor the old net 2,040,000: agreed at a round figure.
        conn.execute(
            sa.text(
                "INSERT INTO oe_variations_final_account VALUES "
                "('a', '2000000', '80000', '12500', '7500', '100000', '40000', '2075000')"
            )
        )
        migration = _load_migration()
        with patch.object(migration.op, "get_bind", return_value=conn, create=True):
            for step in (migration.upgrade, migration.downgrade):
                step()
                stored = conn.execute(sa.text("SELECT final_value FROM oe_variations_final_account")).scalar()
                assert stored == "2075000"
