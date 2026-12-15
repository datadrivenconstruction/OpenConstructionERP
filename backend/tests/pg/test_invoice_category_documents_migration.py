# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Revision vinv01 adds invoice category and document ids; list filters by category within a project.

The throwaway database is cloned from the model schema; the new columns are dropped to
reproduce the previous shape, an old invoice is inserted, then the revision runs up, down, up.
"""

from __future__ import annotations

import importlib.util
import re
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.modules.finance.invoice_capture_models import CapturedInvoice
from app.modules.finance.models import Invoice
from app.modules.finance.repository import InvoiceRepository
from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
INVOICE = Invoice.__tablename__
CAPTURE = CapturedInvoice.__tablename__


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_rev = _load("vinv01_invoice_category_docs")


def _run(sync_conn, direction) -> None:
    with Operations.context(MigrationContext.configure(sync_conn)):
        direction()


def _cols(sync_conn, table: str) -> dict[str, bool]:
    return {c["name"]: c["nullable"] for c in sa.inspect(sync_conn).get_columns(table)}


def _drop_new(sync_conn) -> None:
    sync_conn.execute(sa.text(f"DROP INDEX IF EXISTS {_rev._INDEX}"))
    sync_conn.execute(sa.text(f"ALTER TABLE {INVOICE} DROP COLUMN IF EXISTS category"))
    sync_conn.execute(sa.text(f"ALTER TABLE {INVOICE} DROP COLUMN IF EXISTS document_ids"))
    sync_conn.execute(sa.text(f"ALTER TABLE {CAPTURE} DROP COLUMN IF EXISTS category"))


async def test_chain_has_one_head_after_the_previous_revision() -> None:
    assert len(_rev.revision) <= 32
    parent = _rev.down_revision
    children = [
        p.name
        for p in VERSIONS.glob("*.py")
        if re.search(rf'^down_revision[^=]*=\s*"{parent}"', p.read_text(encoding="utf-8"), re.M)
    ]
    assert children == ["vinv01_invoice_category_docs.py"], f"{parent} must have exactly one child"
    own_children = [
        p.name
        for p in VERSIONS.glob("*.py")
        if re.search(rf'^down_revision[^=]*=\s*"{_rev.revision}"', p.read_text(encoding="utf-8"), re.M)
    ]
    assert own_children == [] or len(own_children) == 1


async def test_upgrade_keeps_old_invoices_and_gives_them_no_category_and_no_documents() -> None:
    async with isolated_engine() as engine:
        invoice_id = str(uuid.uuid4())
        async with engine.begin() as conn:
            await conn.run_sync(_drop_new)
            await conn.execute(
                sa.text(
                    f"INSERT INTO {INVOICE} (id, project_id, invoice_direction, invoice_number, invoice_date, "
                    "currency_code, amount_subtotal, tax_amount, retention_amount, amount_total, status, "
                    "metadata, created_at, updated_at) VALUES (:i, :p, 'payable', 'OLD-1', '2026-01-02', 'EUR', "
                    "100.10, 19.02, 0, 119.12, 'draft', '{}', now(), now())"
                ),
                {"i": invoice_id, "p": str(uuid.uuid4())},
            )
        async with engine.begin() as conn:
            await conn.run_sync(_run, _rev.upgrade)
            row = (
                await conn.execute(
                    sa.text(f"SELECT category, document_ids, amount_total FROM {INVOICE} WHERE id = :i"),
                    {"i": invoice_id},
                )
            ).one()
            invoice_cols = await conn.run_sync(lambda c: _cols(c, INVOICE))
            capture_cols = await conn.run_sync(lambda c: _cols(c, CAPTURE))
        assert row.category is None
        assert row.document_ids == []
        assert Decimal(str(row.amount_total)) == Decimal("119.12")
        assert invoice_cols["document_ids"] is False
        assert invoice_cols["category"] is True
        assert "category" in capture_cols


async def test_upgrade_twice_is_a_no_op_and_down_up_round_trips() -> None:
    async with isolated_engine() as engine:
        async with engine.begin() as conn:
            from_models = {t: await conn.run_sync(lambda c, t=t: _cols(c, t)) for t in (INVOICE, CAPTURE)}
            await conn.run_sync(_drop_new)
        async with engine.begin() as conn:
            await conn.run_sync(_run, _rev.upgrade)
            await conn.run_sync(_run, _rev.upgrade)
            up = {t: await conn.run_sync(lambda c, t=t: _cols(c, t)) for t in (INVOICE, CAPTURE)}
        async with engine.begin() as conn:
            await conn.run_sync(_run, _rev.downgrade)
            down = {t: await conn.run_sync(lambda c, t=t: _cols(c, t)) for t in (INVOICE, CAPTURE)}
            await conn.run_sync(_run, _rev.downgrade)
        async with engine.begin() as conn:
            await conn.run_sync(_run, _rev.upgrade)
            again = {t: await conn.run_sync(lambda c, t=t: _cols(c, t)) for t in (INVOICE, CAPTURE)}
        assert "category" not in down[INVOICE]
        assert "document_ids" not in down[INVOICE]
        assert "category" not in down[CAPTURE]
        assert up == again == from_models


async def test_upgrade_without_the_tables_is_a_no_op() -> None:
    async with isolated_engine() as engine:
        async with engine.begin() as conn:
            await conn.execute(sa.text(f"DROP TABLE IF EXISTS {CAPTURE} CASCADE"))
            await conn.execute(sa.text(f"DROP TABLE IF EXISTS {INVOICE} CASCADE"))
        async with engine.begin() as conn:
            await conn.run_sync(_run, _rev.upgrade)
            await conn.run_sync(_run, _rev.downgrade)


def _invoice(project_id: uuid.UUID, number: str, category: str | None) -> Invoice:
    return Invoice(
        project_id=project_id,
        invoice_direction="payable",
        invoice_number=number,
        invoice_date="2026-03-01",
        currency_code="EUR",
        amount_subtotal=Decimal("100.10"),
        tax_amount=Decimal("19.02"),
        retention_amount=Decimal("0"),
        amount_total=Decimal("119.12"),
        status="draft",
        category=category,
        metadata_={},
    )


async def test_list_filters_by_category_inside_one_project_only(pg_session) -> None:
    mine, other = uuid.uuid4(), uuid.uuid4()
    for number, project, category in (
        ("A", mine, "material"),
        ("B", mine, "equipment"),
        ("C", mine, None),
        ("D", other, "material"),
    ):
        pg_session.add(_invoice(project, number, category))
    await pg_session.flush()
    repo = InvoiceRepository(pg_session)

    rows, total = await repo.list(project_id=mine, category="material")
    assert [r.invoice_number for r in rows] == ["A"]
    assert total == 1
    _, everything = await repo.list(project_id=mine)
    assert everything == 3
    rows, total = await repo.list(project_id=mine, category="subcontractor")
    assert (rows, total) == ([], 0)
    scoped, _ = await repo.list(project_ids={other}, category="material")
    assert [r.invoice_number for r in scoped] == ["D"]


async def test_new_invoice_without_documents_stores_an_empty_list(pg_session) -> None:
    invoice = _invoice(uuid.uuid4(), "E", None)
    pg_session.add(invoice)
    await pg_session.flush()
    await pg_session.refresh(invoice)
    assert invoice.document_ids == []
    invoice.document_ids = [str(uuid.uuid4())]
    await pg_session.flush()
    await pg_session.refresh(invoice)
    assert len(invoice.document_ids) == 1
