# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Finance data access layer.

All database queries for finance entities live here.
No business logic - pure data access.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.orm_write import apply_update
from app.modules.finance.models import (
    EVM_SNAPSHOT_SOURCE_SCHEDULE_PROGRESS,
    EVMSnapshot,
    Invoice,
    InvoiceLineItem,
    LedgerAccount,
    LedgerEntry,
    Payment,
    ProjectBudget,
)


class InvoiceRepository:
    """Data access for Invoice model."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, invoice_id: uuid.UUID) -> Invoice | None:
        """Get invoice by ID (with line items and payments via selectin)."""
        stmt = (
            select(Invoice)
            .where(Invoice.id == invoice_id)
            .options(
                selectinload(Invoice.line_items),
                selectinload(Invoice.payments),
            )
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        project_id: uuid.UUID | None = None,
        project_ids: set[uuid.UUID] | None = None,
        direction: str | None = None,
        status: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Invoice], int]:
        """List invoices with filters and pagination.

        ``project_ids`` restricts the result to a set of projects (the
        accessible-projects scope of a non-admin caller) when ``project_id`` is
        not given. An empty set returns nothing, which is the safe default for a
        caller with no projects - never fall back to "all rows".
        """
        base = select(Invoice)

        if project_id is not None:
            base = base.where(Invoice.project_id == project_id)
        elif project_ids is not None:
            base = base.where(Invoice.project_id.in_(project_ids))
        if direction is not None:
            base = base.where(Invoice.invoice_direction == direction)
        if status is not None:
            base = base.where(Invoice.status == status)
        if category is not None:
            base = base.where(Invoice.category == category)

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        stmt = base.order_by(Invoice.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        items = list(result.scalars().all())

        return items, total

    async def create(self, invoice: Invoice) -> Invoice:
        """Insert a new invoice."""
        self.session.add(invoice)
        await self.session.flush()
        return invoice

    async def find_by_source_claim(self, claim_id: uuid.UUID) -> Invoice | None:
        """Return the receivable invoice auto-created from *claim_id*, or None.

        Gap E idempotency anchor: ``create_receivable_from_claim`` calls this
        first so a second ``contracts.claim.certified`` (event replay, double
        click, concurrent certification) returns the existing AR invoice rather
        than writing a duplicate. Line items / payments are eager-loaded so the
        caller can serialise the row straight back through ``InvoiceResponse``.
        """
        stmt = (
            select(Invoice)
            .where(Invoice.source_claim_id == claim_id)
            .options(
                selectinload(Invoice.line_items),
                selectinload(Invoice.payments),
            )
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def update(self, invoice_id: uuid.UUID, **fields: object) -> None:
        """Update specific fields on an invoice."""
        await apply_update(self.session, Invoice, invoice_id, **fields)

    async def next_invoice_number(self, project_id: uuid.UUID, direction: str) -> str:
        """Generate the next invoice number for a project and direction.

        Takes the highest existing number and increments its numeric suffix.
        Using MAX rather than COUNT is what makes this survive deletions: with
        COUNT, removing an invoice makes the next one reuse a number already
        issued.

        It does NOT make the generation atomic, and the docstring here used to
        claim it did. Two callers racing both read the same MAX and both derive
        the same next number, because nothing between the read and the insert
        holds a lock or a constraint. Closing that window needs a unique
        constraint on the column, which cannot be added until existing data is
        swept for duplicates. Until then this is best effort, and callers must
        not treat the result as guaranteed unique.

        A project that names its legal entity numbers under the entity's code,
        ``DE01-INV-R-001``, so the companies of a group never issue the same
        number. A project that names none keeps the plain prefix, and numbers
        already issued are never rewritten.
        """
        prefix = "INV-P" if direction == "payable" else "INV-R"
        try:
            from app.modules.legal_entities.lookup import assigned_entity_code

            entity_code = await assigned_entity_code(self.session, project_id)
        except ImportError:
            entity_code = None
        if entity_code:
            prefix = f"{entity_code}-{prefix}"
        stmt = (
            select(func.max(Invoice.invoice_number))
            .where(Invoice.project_id == project_id)
            .where(Invoice.invoice_direction == direction)
            .where(Invoice.invoice_number.like(f"{prefix}-%"))
        )
        max_number = (await self.session.execute(stmt)).scalar_one_or_none()

        if max_number:
            # Extract numeric suffix, e.g. "INV-P-003" -> 3
            try:
                suffix = int(max_number.rsplit("-", 1)[-1])
            except (ValueError, IndexError):
                suffix = 0
            return f"{prefix}-{suffix + 1:03d}"

        return f"{prefix}-001"

    async def invoice_number_taken(
        self,
        project_id: uuid.UUID,
        direction: str,
        invoice_number: str,
    ) -> bool:
        """Whether this number is already issued on this project and direction.

        There is no unique constraint behind invoice_number, so a caller could
        supply one that already existed and get a second invoice carrying it.
        Two documents with the same number in the same ledger is not a display
        problem: it is what reconciliation, payment matching and any external
        accounting export key on.
        """
        stmt = (
            select(func.count())
            .select_from(Invoice)
            .where(Invoice.project_id == project_id)
            .where(Invoice.invoice_direction == direction)
            .where(Invoice.invoice_number == invoice_number)
        )
        if direction == "payable":
            # A withdrawn supplier invoice frees the supplier's number; our own numbers are never reused.
            stmt = stmt.where(Invoice.status != "cancelled")
        return bool((await self.session.execute(stmt)).scalar_one())

    async def aggregate_for_dashboard(
        self,
        *,
        project_id: uuid.UUID | None = None,
        project_ids: set[uuid.UUID] | None = None,
    ) -> dict:
        """Aggregate invoice KPIs using SQL instead of loading all rows.

        Returns dict with payable/receivable/overdue totals and status counts,
        computed entirely in the database for performance.

        ``project_ids`` scopes the aggregation to a set of projects (the
        accessible-projects scope of a non-admin caller) when ``project_id`` is
        not given. An empty set aggregates nothing - the safe default for a
        caller with no projects, never every tenant's rows.
        """
        from sqlalchemy import Numeric, cast

        # Group by currency as well so the caller can FX-convert each
        # currency's subtotal into the project base currency rather than
        # blindly summing mixed currencies (domain money rule).
        base = select(
            Invoice.invoice_direction,
            Invoice.status,
            Invoice.currency_code,
            func.count().label("cnt"),
            func.sum(cast(Invoice.amount_total, Numeric)).label("total"),
        )
        if project_id is not None:
            base = base.where(Invoice.project_id == project_id)
        elif project_ids is not None:
            base = base.where(Invoice.project_id.in_(project_ids))
        base = base.group_by(
            Invoice.invoice_direction,
            Invoice.status,
            Invoice.currency_code,
        )

        result = await self.session.execute(base)
        rows = result.all()

        # Per-currency subtotals: {currency_code: amount}. Empty currency_code
        # is kept under "" so the service treats it as the base currency.
        payable_by_currency: dict[str, Decimal] = {}
        receivable_by_currency: dict[str, Decimal] = {}
        status_counts: dict[str, int] = {
            "draft": 0,
            "pending": 0,
            "approved": 0,
            # Legacy rows may still carry "sent"; keep both so dashboard
            # approved counts stay accurate.
            "sent": 0,
            "credit_note_issued": 0,
            "paid": 0,
            "cancelled": 0,
        }

        for direction, status, currency_code, cnt, total in rows:
            if status in status_counts:
                status_counts[status] += cnt
            if status not in ("paid", "cancelled"):
                code = currency_code or ""
                amount = Decimal(str(total or 0))
                if direction == "payable":
                    payable_by_currency[code] = payable_by_currency.get(code, Decimal("0")) + amount
                elif direction == "receivable":
                    receivable_by_currency[code] = receivable_by_currency.get(code, Decimal("0")) + amount

        # Overdue count + per-currency amount
        from datetime import date

        today = date.today().isoformat()
        overdue_base = select(
            Invoice.currency_code,
            func.count().label("cnt"),
            func.coalesce(func.sum(cast(Invoice.amount_total, Numeric)), 0).label("total"),
        ).where(
            Invoice.due_date < today,
            Invoice.status.notin_(("paid", "cancelled")),
            Invoice.due_date.isnot(None),
            # due_date is a VARCHAR; an empty string is a valid persisted value
            # (a draft with no due date set). Lexically "" < today is True, so
            # without this guard blank-due-date invoices pollute the overdue KPI
            # as phantom overdues. Exclude them.
            Invoice.due_date != "",
        )
        if project_id is not None:
            overdue_base = overdue_base.where(Invoice.project_id == project_id)
        elif project_ids is not None:
            overdue_base = overdue_base.where(Invoice.project_id.in_(project_ids))
        overdue_base = overdue_base.group_by(Invoice.currency_code)

        overdue_rows = (await self.session.execute(overdue_base)).all()
        overdue_by_currency: dict[str, Decimal] = {}
        overdue_count = 0
        for currency_code, cnt, total in overdue_rows:
            overdue_by_currency[currency_code or ""] = overdue_by_currency.get(
                currency_code or "", Decimal("0")
            ) + Decimal(str(total or 0))
            overdue_count += cnt

        # Dominant invoice currency - used as a dashboard fallback when no
        # budget line carries a currency yet.
        cur_stmt = (
            select(Invoice.currency_code, func.count().label("cnt"))
            .where(Invoice.currency_code != "")
            .group_by(Invoice.currency_code)
            .order_by(func.count().desc())
        )
        if project_id is not None:
            cur_stmt = cur_stmt.where(Invoice.project_id == project_id)
        elif project_ids is not None:
            cur_stmt = cur_stmt.where(Invoice.project_id.in_(project_ids))
        cur_row = (await self.session.execute(cur_stmt)).first()
        currency = cur_row[0] if cur_row else ""

        return {
            "payable_by_currency": payable_by_currency,
            "receivable_by_currency": receivable_by_currency,
            "overdue_by_currency": overdue_by_currency,
            "overdue_count": overdue_count,
            "status_counts": status_counts,
            "currency": currency,
        }


class InvoiceLineItemRepository:
    """Data access for InvoiceLineItem model."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, item: InvoiceLineItem) -> InvoiceLineItem:
        """Insert a new line item."""
        self.session.add(item)
        await self.session.flush()
        return item

    async def delete_by_invoice(self, invoice_id: uuid.UUID) -> None:
        """Delete all line items for an invoice."""
        from sqlalchemy import delete

        stmt = delete(InvoiceLineItem).where(InvoiceLineItem.invoice_id == invoice_id)
        await self.session.execute(stmt)
        await self.session.flush()


class PaymentRepository:
    """Data access for Payment model."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, payment_id: uuid.UUID) -> Payment | None:
        """Get payment by ID."""
        return await self.session.get(Payment, payment_id)

    async def list(
        self,
        *,
        invoice_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[Payment], int]:
        """List payments with optional invoice / project filter.

        ``project_id`` scopes payments to a single project by joining to the
        parent invoice (``Payment.invoice_id`` → ``Invoice.project_id``).
        Without it (and without ``invoice_id``) the query is unscoped - the
        router must therefore always supply one of the two so payments don't
        leak across tenants.
        """
        base = select(Payment)
        if invoice_id is not None:
            base = base.where(Payment.invoice_id == invoice_id)
        if project_id is not None:
            base = base.where(Payment.invoice_id.in_(select(Invoice.id).where(Invoice.project_id == project_id)))

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        stmt = base.order_by(Payment.created_at.desc()).offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)
        result = await self.session.execute(stmt)
        items = list(result.scalars().all())

        return items, total

    async def create(self, payment: Payment) -> Payment:
        """Insert a new payment."""
        self.session.add(payment)
        await self.session.flush()
        return payment

    async def aggregate_total(self, *, invoice_id: uuid.UUID | None = None) -> Decimal:
        """Sum all payment amounts using SQL aggregation.

        Returns the exact Decimal total. Much faster than loading all rows.
        """
        from sqlalchemy import Numeric, cast

        base = select(func.coalesce(func.sum(cast(Payment.amount, Numeric)), 0))
        if invoice_id is not None:
            base = base.where(Payment.invoice_id == invoice_id)
        result = (await self.session.execute(base)).scalar_one()
        return Decimal(str(result))

    async def aggregate_by_currency(
        self,
        *,
        project_id: uuid.UUID | None = None,
        project_ids: set[uuid.UUID] | None = None,
    ) -> dict[str, Decimal]:
        """Sum payment amounts grouped by currency, scoped to a project.

        Payments inherit their currency from ``currency_code`` (or "" when
        blank → treated as base by the caller). Scoped to a single project by
        joining to the parent invoice so a project dashboard never blends in
        other tenants' payments. ``project_ids`` applies the same invoice-join
        scope to a set of projects (the accessible-projects scope of a non-admin
        caller) when ``project_id`` is not given; an empty set sums nothing.
        """
        from sqlalchemy import Numeric, case, cast

        # Net out refunds. Refunds are stored as a positive ``amount`` with
        # ``is_refund=True`` (see service.create_payment), and the refund guard
        # treats them as reducing net cash. Summing them positively would
        # inflate total_payments (a 100 payment + 100 refund must net to 0, not
        # 200), so subtract refund rows instead of adding them.
        net_amount = case(
            (Payment.is_refund.is_(True), -cast(Payment.amount, Numeric)),
            else_=cast(Payment.amount, Numeric),
        )
        base = select(
            Payment.currency_code,
            func.coalesce(func.sum(net_amount), 0),
        )
        if project_id is not None:
            base = base.where(Payment.invoice_id.in_(select(Invoice.id).where(Invoice.project_id == project_id)))
        elif project_ids is not None:
            base = base.where(Payment.invoice_id.in_(select(Invoice.id).where(Invoice.project_id.in_(project_ids))))
        base = base.group_by(Payment.currency_code)

        rows = (await self.session.execute(base)).all()
        out: dict[str, Decimal] = {}
        for currency_code, total in rows:
            key = currency_code or ""
            out[key] = out.get(key, Decimal("0")) + Decimal(str(total or 0))
        return out

    async def aggregate_net_cash_by_direction(
        self,
        *,
        project_id: uuid.UUID | None = None,
        project_ids: set[uuid.UUID] | None = None,
    ) -> dict[str, dict[str, Decimal]]:
        """Cash actually moved, net of refunds, per invoice direction and payment currency.

        ``receivable`` is money received from clients, ``payable`` money paid
        to suppliers. Scoped like :meth:`aggregate_by_currency`.
        """
        from sqlalchemy import Numeric, case, cast

        net_amount = case(
            (Payment.is_refund.is_(True), -cast(Payment.amount, Numeric)),
            else_=cast(Payment.amount, Numeric),
        )
        stmt = (
            select(Invoice.invoice_direction, Payment.currency_code, func.coalesce(func.sum(net_amount), 0))
            .join(Invoice, Invoice.id == Payment.invoice_id)
            .group_by(Invoice.invoice_direction, Payment.currency_code)
        )
        if project_id is not None:
            stmt = stmt.where(Invoice.project_id == project_id)
        elif project_ids is not None:
            stmt = stmt.where(Invoice.project_id.in_(project_ids))
        out: dict[str, dict[str, Decimal]] = {"receivable": {}, "payable": {}}
        for direction, currency_code, total in (await self.session.execute(stmt)).all():
            bucket = out.setdefault(direction or "", {})
            key = currency_code or ""
            bucket[key] = bucket.get(key, Decimal("0")) + Decimal(str(total or 0))
        return out

    async def get_by_idempotency_key(self, key: str) -> Payment | None:
        """Return an existing payment that matches *key*, or None.

        Used by create_payment() to implement idempotency: a second POST
        with the same key returns the existing row without writing a duplicate.
        """
        stmt = select(Payment).where(Payment.idempotency_key == key).limit(1)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_by_source_claim(self, claim_id: uuid.UUID) -> list[Payment]:
        """Return every payment recorded against the certified claim *claim_id*.

        Gap E: a certified claim can be paid in instalments (each holding its own
        retainage), so this returns a list ordered oldest-first. Used by the
        retainage-release flow and the claim → receivable lookup endpoint.
        """
        stmt = select(Payment).where(Payment.source_claim_id == claim_id).order_by(Payment.created_at.asc())
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


class BudgetRepository:
    """Data access for ProjectBudget model."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, budget_id: uuid.UUID) -> ProjectBudget | None:
        """Get budget by ID."""
        return await self.session.get(ProjectBudget, budget_id)

    async def list(
        self,
        *,
        project_id: uuid.UUID | None = None,
        project_ids: set[uuid.UUID] | None = None,
        category: str | None = None,
    ) -> tuple[list[ProjectBudget], int]:
        """List budgets with filters.

        ``project_ids`` restricts the result to a set of projects (the
        accessible-projects scope of a non-admin caller) when ``project_id`` is
        not given. An empty set returns nothing, which is the safe default for a
        caller with no projects - never fall back to "all rows".
        """
        base = select(ProjectBudget)
        if project_id is not None:
            base = base.where(ProjectBudget.project_id == project_id)
        elif project_ids is not None:
            base = base.where(ProjectBudget.project_id.in_(project_ids))
        if category is not None:
            base = base.where(ProjectBudget.category == category)

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        stmt = base.order_by(ProjectBudget.created_at.desc())
        result = await self.session.execute(stmt)
        items = list(result.scalars().all())

        return items, total

    async def aggregate_for_dashboard(
        self,
        *,
        project_id: uuid.UUID | None = None,
        project_ids: set[uuid.UUID] | None = None,
    ) -> dict:
        """Aggregate budget totals using SQL instead of loading all rows.

        Returns dict with original/revised/committed/actual/outturn totals.

        ``project_ids`` scopes the aggregation to a set of projects (the
        accessible-projects scope of a non-admin caller) when ``project_id`` is
        not given. An empty set aggregates nothing - the safe default for a
        caller with no projects, never every tenant's rows.

        A change order's budget row is a delta (``original`` 0, ``revised`` the
        effect). For a project whose rows are all such deltas the original
        budget comes from the project itself, see
        :meth:`_change_order_only_baselines`.
        """
        from sqlalchemy import Numeric, case, cast

        # Expected outturn, decided per row and then summed, because the header
        # total has to agree with the sum of the column underneath it. Deciding
        # it on the sums instead would answer a different question and quietly
        # come out lower.
        #
        # This mirrors `expected_outturn` in `variance.py` and has to be read
        # against it. A `case` rather than GREATEST so the expression does not
        # depend on which database is underneath, and the casts sit inside the
        # comparison and the sum: `MoneyType` is NUMERIC on PostgreSQL but a
        # string column elsewhere, and comparing money as text makes 9 larger
        # than 33.40.
        forecast_col = cast(ProjectBudget.forecast_final, Numeric)
        committed_col = cast(ProjectBudget.committed, Numeric)
        actual_col = cast(ProjectBudget.actual, Numeric)
        outturn_col = case(
            (forecast_col > 0, forecast_col),
            else_=committed_col + actual_col,
        )

        # Group by currency so the caller can FX-convert each currency's
        # subtotals into the project base currency instead of summing mixed
        # currencies as if 1 EUR == 1 USD (domain money rule).
        base = select(
            ProjectBudget.currency_code,
            func.coalesce(func.sum(cast(ProjectBudget.original_budget, Numeric)), 0),
            func.coalesce(func.sum(cast(ProjectBudget.revised_budget, Numeric)), 0),
            func.coalesce(func.sum(cast(ProjectBudget.committed, Numeric)), 0),
            func.coalesce(func.sum(cast(ProjectBudget.actual, Numeric)), 0),
            func.coalesce(func.sum(outturn_col), 0),
        )
        if project_id is not None:
            base = base.where(ProjectBudget.project_id == project_id)
        elif project_ids is not None:
            base = base.where(ProjectBudget.project_id.in_(project_ids))
        base = base.group_by(ProjectBudget.currency_code)

        rows = (await self.session.execute(base)).all()

        original_by_currency: dict[str, Decimal] = {}
        revised_by_currency: dict[str, Decimal] = {}
        committed_by_currency: dict[str, Decimal] = {}
        actual_by_currency: dict[str, Decimal] = {}
        outturn_by_currency: dict[str, Decimal] = {}
        for currency_code, original, revised, committed, actual, outturn in rows:
            code = currency_code or ""
            original_by_currency[code] = original_by_currency.get(code, Decimal("0")) + Decimal(str(original))
            revised_by_currency[code] = revised_by_currency.get(code, Decimal("0")) + Decimal(str(revised))
            committed_by_currency[code] = committed_by_currency.get(code, Decimal("0")) + Decimal(str(committed))
            actual_by_currency[code] = actual_by_currency.get(code, Decimal("0")) + Decimal(str(actual))
            outturn_by_currency[code] = outturn_by_currency.get(code, Decimal("0")) + Decimal(str(outturn))

        # A project whose only budget rows are change order deltas has no row
        # carrying its original budget, so the sums above would show it as
        # zero. Its budget lives on the project instead; add it to both columns.
        for code, baseline in (
            await self._change_order_only_baselines(project_id=project_id, project_ids=project_ids)
        ).items():
            original_by_currency[code] = original_by_currency.get(code, Decimal("0")) + Decimal(str(baseline))
            revised_by_currency[code] = revised_by_currency.get(code, Decimal("0")) + Decimal(str(baseline))

        # Resolve the dominant currency for the dashboard so the UI does
        # not have to hardcode one. We pick the most-used non-empty
        # currency_code among this project's budget lines. Empty when no
        # budget line carries a currency (the UI then leaves it unstamped
        # rather than mislabelling totals).
        cur_stmt = (
            select(
                ProjectBudget.currency_code,
                func.count().label("cnt"),
            )
            .where(ProjectBudget.currency_code != "")
            .group_by(ProjectBudget.currency_code)
            .order_by(func.count().desc())
        )
        if project_id is not None:
            cur_stmt = cur_stmt.where(ProjectBudget.project_id == project_id)
        elif project_ids is not None:
            cur_stmt = cur_stmt.where(ProjectBudget.project_id.in_(project_ids))
        cur_row = (await self.session.execute(cur_stmt)).first()
        currency = cur_row[0] if cur_row else ""

        return {
            "original_by_currency": original_by_currency,
            "revised_by_currency": revised_by_currency,
            "committed_by_currency": committed_by_currency,
            "actual_by_currency": actual_by_currency,
            "outturn_by_currency": outturn_by_currency,
            "currency": currency,
        }

    async def _change_order_only_baselines(
        self,
        *,
        project_id: uuid.UUID | None,
        project_ids: set[uuid.UUID] | None,
    ) -> dict[str, Decimal]:
        """Original budgets for projects whose only budget rows are change order deltas.

        An approved change order writes a delta row: ``original`` 0 and
        ``revised`` the order's effect. Summed with a project's baseline rows
        that is exactly right. A project that has no baseline rows at all - its
        budget is the figure on the project, nothing was locked into the cost
        model - is left with no row carrying the original budget, and its
        Finance tab read a total budget of zero after its first change order.

        17.7.0 answered that by carrying the project budget forward into each
        delta row's ``original``, and every reader sums every row, so the budget
        was counted once per change order. The answer here is to leave the rows
        as deltas and supply the missing baseline once, from the project.

        ``Project.budget_estimate`` already includes every change order the
        approval could write back to it, so the original budget is that figure
        less those changes. The approval writes a change back only when it is in
        the project's base currency or can be converted with a configured FX
        rate, and the same test is applied here: a foreign change order with no
        rate never reached the figure, so it is not taken out of it either. A
        converted one is taken out at today's rate, which is the rate the
        dashboard converts the delta row at too.

        Only projects with at least one change order row and no other row are
        touched. A project with no budget rows at all keeps its empty totals,
        and a project with any baseline row is read from its rows alone.

        Args:
            project_id: Single project scope, as passed to the aggregate.
            project_ids: Accessible-projects scope, as passed to the aggregate.

        Returns:
            ``{currency_code: original_budget}`` in each project's own base
            currency, summed per currency. Empty when no project qualifies. A
            project whose budget figure is missing, unreadable, or not above the
            change orders it already carries contributes nothing.
        """
        from decimal import InvalidOperation

        from sqlalchemy import case

        from app.modules.projects.models import Project

        # Every row of the project is linked to a change order, and there is at
        # least one row, which grouping guarantees.
        linked = ProjectBudget.metadata_["change_order_id"].as_string().is_not(None)
        stmt = (
            select(ProjectBudget.project_id)
            .group_by(ProjectBudget.project_id)
            .having(func.count() == func.sum(case((linked, 1), else_=0)))
        )
        if project_id is not None:
            stmt = stmt.where(ProjectBudget.project_id == project_id)
        elif project_ids is not None:
            stmt = stmt.where(ProjectBudget.project_id.in_(project_ids))
        candidates = set((await self.session.execute(stmt)).scalars().all())
        if not candidates:
            return {}

        from app.modules.finance.service import _convert_to_base, _project_fx_map

        deltas: dict[uuid.UUID, list[tuple[str, Decimal]]] = {}
        for row_project_id, row_currency, original, revised in (
            await self.session.execute(
                select(
                    ProjectBudget.project_id,
                    ProjectBudget.currency_code,
                    ProjectBudget.original_budget,
                    ProjectBudget.revised_budget,
                ).where(ProjectBudget.project_id.in_(candidates))
            )
        ).all():
            # The row's effect is what it adds to the revised budget over the
            # original, which is the whole of ``revised`` on a delta row.
            effect = Decimal(str(revised or 0)) - Decimal(str(original or 0))
            deltas.setdefault(row_project_id, []).append(((row_currency or "").strip().upper(), effect))

        projects = (
            await self.session.execute(
                select(Project.id, Project.currency, Project.budget_estimate, Project.fx_rates).where(
                    Project.id.in_(candidates)
                )
            )
        ).all()

        out: dict[str, Decimal] = {}
        for project in projects:
            try:
                budget = Decimal(str(project.budget_estimate)) if project.budget_estimate else None
            except (InvalidOperation, ValueError):
                budget = None
            if budget is None:
                continue
            base = (project.currency or "").strip().upper()
            fx_map = _project_fx_map(project)
            written_back = Decimal("0")
            for code, effect in deltas.get(project.id, []):
                if code and base and code != base:
                    converted, missing = _convert_to_base({code: effect}, base_currency=base, fx_rates_map=fx_map)
                    if code in missing:
                        # The approval could not convert it, so it never
                        # reached the project's budget figure.
                        continue
                    effect = Decimal(converted)
                written_back += effect
            baseline = budget - written_back
            if baseline > 0:
                out[base] = out.get(base, Decimal("0")) + baseline
        return out

    async def create(self, budget: ProjectBudget) -> ProjectBudget:
        """Insert a new budget line."""
        self.session.add(budget)
        await self.session.flush()
        return budget

    async def update(self, budget_id: uuid.UUID, **fields: object) -> None:
        """Update specific fields on a budget."""
        await apply_update(self.session, ProjectBudget, budget_id, **fields)


class EVMSnapshotRepository:
    """Data access for EVMSnapshot model."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(
        self,
        *,
        project_id: uuid.UUID | None = None,
        project_ids: set[uuid.UUID] | None = None,
    ) -> tuple[list[EVMSnapshot], int]:
        """List EVM snapshots for a project.

        ``project_ids`` restricts the result to a set of projects (the
        accessible-projects scope of a non-admin caller) when ``project_id`` is
        not given. An empty set returns nothing, which is the safe default for a
        caller with no projects - never fall back to "all rows".
        """
        base = select(EVMSnapshot)
        if project_id is not None:
            base = base.where(EVMSnapshot.project_id == project_id)
        elif project_ids is not None:
            base = base.where(EVMSnapshot.project_id.in_(project_ids))

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        # created_at breaks a tie on the date, so the newest row for a day
        # comes first, the same order every "latest snapshot" reader uses.
        stmt = base.order_by(EVMSnapshot.snapshot_date.desc(), EVMSnapshot.created_at.desc())
        result = await self.session.execute(stmt)
        items = list(result.scalars().all())

        return items, total

    async def create(self, snapshot: EVMSnapshot) -> EVMSnapshot:
        """Insert a new EVM snapshot."""
        self.session.add(snapshot)
        await self.session.flush()
        return snapshot

    async def delete_automatic_for_date(self, project_id: uuid.UUID, snapshot_date: str) -> int:
        """Remove the schedule progress subscriber's rows for one project and day.

        Returns how many rows went. Rows a person recorded are never touched.
        """
        rows = (
            (
                await self.session.execute(
                    select(EVMSnapshot).where(
                        EVMSnapshot.project_id == project_id,
                        EVMSnapshot.snapshot_date == snapshot_date,
                    )
                )
            )
            .scalars()
            .all()
        )
        automatic = [
            row for row in rows if (row.metadata_ or {}).get("source") == EVM_SNAPSHOT_SOURCE_SCHEDULE_PROGRESS
        ]
        for row in automatic:
            await self.session.delete(row)
        if automatic:
            await self.session.flush()
        return len(automatic)


class LedgerAccountRepository:
    """Data access for the chart of accounts (:class:`LedgerAccount`)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, account_id: uuid.UUID) -> LedgerAccount | None:
        """Get a chart-of-accounts row by id."""
        return await self.session.get(LedgerAccount, account_id)

    async def get_by_code(
        self,
        account_code: str,
        *,
        project_id: uuid.UUID | None = None,
    ) -> LedgerAccount | None:
        """Resolve an account by code within a scope.

        A project-scoped account (``project_id`` set) takes precedence; when no
        project-scoped row exists the workspace account (``project_id IS NULL``)
        with the same code is returned. This lets a project override a shared
        account while still inheriting the default chart.
        """
        if project_id is not None:
            stmt = select(LedgerAccount).where(
                LedgerAccount.project_id == project_id,
                LedgerAccount.account_code == account_code,
            )
            row = (await self.session.execute(stmt)).scalar_one_or_none()
            if row is not None:
                return row
        stmt = select(LedgerAccount).where(
            LedgerAccount.project_id.is_(None),
            LedgerAccount.account_code == account_code,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list(
        self,
        *,
        project_id: uuid.UUID | None = None,
        include_workspace: bool = True,
        account_type: str | None = None,
        active_only: bool = False,
    ) -> tuple[list[LedgerAccount], int]:
        """List chart-of-accounts rows for a scope.

        When ``include_workspace`` is True the project-scoped accounts are
        unioned with the shared workspace accounts (``project_id IS NULL``), so
        a project sees the default chart plus its own overrides.
        """
        base = select(LedgerAccount)
        if project_id is not None:
            if include_workspace:
                base = base.where((LedgerAccount.project_id == project_id) | (LedgerAccount.project_id.is_(None)))
            else:
                base = base.where(LedgerAccount.project_id == project_id)
        elif not include_workspace:
            base = base.where(LedgerAccount.project_id.isnot(None))
        if account_type is not None:
            base = base.where(LedgerAccount.account_type == account_type)
        if active_only:
            base = base.where(LedgerAccount.is_active.is_(True))

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        stmt = base.order_by(LedgerAccount.account_code.asc())
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def create(self, account: LedgerAccount) -> LedgerAccount:
        """Insert a new chart-of-accounts row."""
        self.session.add(account)
        await self.session.flush()
        return account

    async def update(self, account_id: uuid.UUID, **fields: object) -> None:
        """Update specific fields on a chart-of-accounts row."""
        await apply_update(self.session, LedgerAccount, account_id, **fields)

    async def count_for_scope(self, project_id: uuid.UUID | None) -> int:
        """Count accounts in exactly one scope (used to decide whether to seed)."""
        stmt = select(func.count()).select_from(LedgerAccount)
        if project_id is None:
            stmt = stmt.where(LedgerAccount.project_id.is_(None))
        else:
            stmt = stmt.where(LedgerAccount.project_id == project_id)
        return (await self.session.execute(stmt)).scalar_one()


class LedgerRepository:
    """Read access to posted :class:`LedgerEntry` rows for the GAAP statements."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_entries(
        self,
        *,
        project_id: uuid.UUID | None = None,
        currency_code: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        include_reversals: bool = True,
    ) -> list[LedgerEntry]:
        """Return posted ledger rows for a scope and (optional) period.

        ``date_from`` / ``date_to`` filter on ``posted_at`` (ISO strings, so a
        lexical comparison matches chronological order). ``date_to`` is
        inclusive of the whole day: a bare ``YYYY-MM-DD`` is bumped to the end
        of that day so an entry posted at ``...T14:00`` is not dropped.
        Reversals are included by default so corrected transactions net to zero
        in every derivation.
        """
        stmt = select(LedgerEntry)
        if project_id is not None:
            stmt = stmt.where(LedgerEntry.project_id == project_id)
        if currency_code is not None:
            stmt = stmt.where(LedgerEntry.currency_code == currency_code)
        if date_from:
            stmt = stmt.where(LedgerEntry.posted_at >= date_from)
        if date_to:
            upper = date_to if "T" in date_to else f"{date_to}T23:59:59.999999"
            stmt = stmt.where(LedgerEntry.posted_at <= upper)
        if not include_reversals:
            stmt = stmt.where(LedgerEntry.is_reversal.is_(False))
        stmt = stmt.order_by(LedgerEntry.posted_at.asc())
        return list((await self.session.execute(stmt)).scalars().all())
