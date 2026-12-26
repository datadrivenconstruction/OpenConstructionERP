# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Finance API routes.

Endpoints:
    GET    /                    - List invoices with filters
    POST   /                    - Create invoice (auth required)
    GET    /invoices/export      - Export invoices as Excel
    GET    /invoices/{id}/br-pdf - Brazilian-styled invoice PDF (RPS layout)
    GET    /invoices/{id}/export/pdf/ - Printable PDF of one invoice
    GET    /payments/{id}/export/pdf/ - Printable PDF of one payment
    GET    /payments             - List payments
    POST   /payments             - Create payment (auth required)
    GET    /budgets              - List budgets
    POST   /budgets              - Create budget (auth required)
    PATCH  /budgets/{id}         - Update budget (auth required)
    POST   /budgets/import/file  - Import budgets from Excel/CSV (auth required)
    GET    /budgets/export       - Export budgets as Excel
    GET    /evm                  - List EVM snapshots
    POST   /evm/snapshot         - Create EVM snapshot (auth required)
    GET    /{id}                - Get single invoice
    PATCH  /{id}                - Update invoice (auth required)
    POST   /{id}/approve        - Approve invoice (auth required)
    POST   /{id}/pay            - Mark invoice as paid (auth required)

NOTE: Fixed-path routes (/payments, /budgets, /evm, /invoices/export) are
registered BEFORE the parametric /{invoice_id} route so that FastAPI does not
try to parse those path segments as UUIDs.
"""

import asyncio
import csv
import io
import logging
import uuid
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.active_markets import ActiveMarkets
from app.core.content_disposition import attachment_disposition
from app.core.file_signature import (
    SIGNATURE_BYTES_REQUIRED,
    FileSignatureMismatch,
)
from app.core.file_signature import (
    require as require_signature,
)
from app.core.i18n import t as i18n_t
from app.core.pdf_appearance import resolve_sections
from app.core.rate_limiter import approval_limiter
from app.core.register_context import (
    AcceptLanguageHeader,
    LocaleQuery,
    record_download,
)
from app.core.upload_guards import reject_if_xlsx_bomb
from app.core.upload_limits import read_upload_limited
from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    verify_project_access,
)
from app.modules.contacts.models import Contact
from app.modules.finance.ageing import BUCKETS as AGEING_BUCKETS
from app.modules.finance.commitment_rules import check_release_overdue
from app.modules.finance.connector_schemas import (
    ConnectorConfigCreate,
    ConnectorConfigListResponse,
    ConnectorConfigResponse,
    ConnectorConfigUpdate,
    ConnectorTypeInfo,
    SyncLogListResponse,
    SyncLogResponse,
    SyncTriggerRequest,
    ValidateResponse,
)
from app.modules.finance.connector_service import ConnectorService
from app.modules.finance.connectors.registry import connector_registry
from app.modules.finance.einvoice_settings_schemas import (
    EInvoiceSettingsRead,
    EInvoiceSettingsUpdate,
)
from app.modules.finance.einvoice_tr_schemas import TrEInvoiceFields
from app.modules.finance.invoice_taxes import einvoice_block
from app.modules.finance.models import EVMSnapshot, Invoice, InvoiceLineItem, Payment, ProjectBudget
from app.modules.finance.retention_ledger import RetentionRollup
from app.modules.finance.schemas import (
    INVOICE_CATEGORY_PATTERN,
    AccountStatementLineResponse,
    AccountStatementResponse,
    AgeingInvoiceLine,
    AgeingResponse,
    AgeingRollupResponse,
    BalanceSheetResponse,
    BudgetCreate,
    BudgetListResponse,
    BudgetResponse,
    BudgetUpdate,
    CashFlowResponse,
    ClaimInvoiceRequest,
    CommitmentListResponse,
    CommitmentResponse,
    EVMListResponse,
    EVMSnapshotCreate,
    EVMSnapshotResponse,
    IncomeStatementResponse,
    InvoiceApproveInput,
    InvoiceCreate,
    InvoiceListResponse,
    InvoicePostingCheckRequest,
    InvoicePostingCheckResponse,
    InvoiceResponse,
    InvoiceUpdate,
    JournalEntryCreate,
    JournalEntryResponse,
    LedgerAccountCreate,
    LedgerAccountListResponse,
    LedgerAccountResponse,
    LedgerAccountUpdate,
    LedgerEntryResponse,
    LedgerTransactionResponse,
    OpenItemsImportResponse,
    PayeeReturnInfo,
    PayeeTotalResponse,
    PayeeTotalsResponse,
    PaymentCreate,
    PaymentListResponse,
    PaymentResponse,
    RecordClaimPaymentRequest,
    RetentionLedgerResponse,
    RetentionRollupResponse,
    SalesTaxesResponse,
    StatementLineResponse,
    TrialBalanceResponse,
    TrialBalanceRow,
)
from app.modules.finance.service import FinanceService
from app.modules.finance.variance import budget_variance

router = APIRouter(tags=["finance"])
logger = logging.getLogger(__name__)


def _get_service(session: SessionDep) -> FinanceService:
    return FinanceService(session)


def _line_item_dicts(line_items: Iterable[InvoiceLineItem] | None) -> list[dict[str, Any]]:
    """Flatten invoice lines for the ORM-free document renderers.

    Both document routes, the country PDF and the EN 16931 e-invoice, feed the
    same dict shape to renderers that deliberately take no ORM objects. Built
    inline at each route, a field added for one document is missing from the
    other, and the export silently falls back rather than failing.

    Args:
        line_items: the invoice's persisted lines, in order.

    Returns:
        One plain dict per line.
    """
    return [
        {
            "description": li.description,
            "unit": li.unit,
            "quantity": li.quantity,
            "unit_rate": li.unit_rate,
            "amount": li.amount,
            # EN 16931 per-line VAT (BT-152 rate, BT-151 category).
            "vat_rate": li.vat_rate,
            "vat_category": li.vat_category,
        }
        for li in (line_items or [])
    ]


# ── Counterparty enrichment ─────────────────────────────────────────────────


def _contact_display_name(c: Contact) -> str:
    """Return the human-readable contact label (company > "first last" > email).

    Delegates so that the name shown beside an invoice and the name written into
    its e-invoice as BT-44 are the same string. They were resolved separately
    before, and the copy here read ``c.email``, which is not a column on
    ``Contact`` and raised on any record with neither a company nor a person.
    """
    from app.modules.finance.einvoice_parties import contact_display_name

    return contact_display_name(c)


async def _fetch_counterparty_names(session: AsyncSession, contact_ids: Iterable[str | None]) -> dict[str, str]:
    """Resolve Invoice.contact_id → display name in one round trip."""
    ids = {cid for cid in contact_ids if cid}
    if not ids:
        return {}
    rows = (await session.execute(select(Contact).where(Contact.id.in_(ids)))).scalars().all()
    return {str(c.id): _contact_display_name(c) for c in rows}


async def _add_people_names(session: AsyncSession, names: dict[str, str], invoices: Iterable[Invoice]) -> None:
    """Add who submitted and who approved each invoice to ``names``, keyed ``user:<id>``."""
    from app.modules.users.models import User

    ids = {uid for inv in invoices for uid in (inv.submitted_by, inv.approved_by) if uid}
    if not ids:
        return
    rows = (await session.execute(select(User.id, User.full_name, User.email).where(User.id.in_(ids)))).all()
    names.update({f"user:{uid}": full_name or email for uid, full_name, email in rows})


def _invoice_to_response(invoice: Invoice, names: dict[str, str]) -> InvoiceResponse:
    resp = InvoiceResponse.model_validate(invoice)
    if invoice.contact_id:
        resp.counterparty_name = names.get(invoice.contact_id)
    if invoice.submitted_by:
        resp.submitted_by_name = names.get(f"user:{invoice.submitted_by}")
    if invoice.approved_by:
        resp.approved_by_name = names.get(f"user:{invoice.approved_by}")
    resp.release_overdue = bool(
        check_release_overdue(
            {
                "invoice_number": invoice.invoice_number,
                "invoice_direction": invoice.invoice_direction,
                "status": invoice.status,
                "scheduled_payment_date": invoice.scheduled_payment_date,
                "released_at": invoice.released_at,
                "today": date.today().isoformat(),
            }
        )
    )
    return resp


# ── IDOR protection helpers ─────────────────────────────────────────────────


async def _require_project_access(
    session: AsyncSession,
    project_id: uuid.UUID | None,
    user_id: str | None,
) -> None:
    """Verify the current user owns (or is admin on) the referenced project.

    Central choke-point for project-scoped finance endpoints - must be called
    before reading or writing invoices/budgets/payments/EVM snapshots that
    belong to a specific project. Mirrors the pattern used by
    ``erp_chat.tools._require_project_access`` and the shared
    :func:`app.dependencies.verify_project_access`.

    R7 hardening (2026-05-24): cross-tenant fetches now answer **404**
    rather than 403. A 403 leaks the existence of project UUIDs the
    caller is not allowed to see - the global R7 standard (and the
    shared ``verify_project_access`` helper) returns 404 on both
    "missing" and "access denied". Bringing finance in line closes the
    enumeration sidechannel for project IDs.

    A ``None`` ``project_id`` is treated as a no-op (dashboard/list
    fall-throughs that legitimately aggregate across the user's own
    projects scope it themselves in the service layer).
    """
    if project_id is None:
        return
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )

    try:
        from app.modules.projects.repository import ProjectRepository
        from app.modules.users.repository import UserRepository

        proj_repo = ProjectRepository(session)
        project = await proj_repo.get_by_id(project_id)
        if project is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project not found",
            )

        # Admin bypass
        try:
            user_repo = UserRepository(session)
            user = await user_repo.get_by_id(user_id)
            if user is not None and getattr(user, "role", "") == "admin":
                return
        except Exception:  # noqa: BLE001 - best-effort admin check
            pass

        if str(getattr(project, "owner_id", "")) != str(user_id):
            # Not the owner: allow project team members (a TeamMembership row),
            # mirroring the projects-module access guard. Otherwise 404 (R7:
            # never confirm a project UUID exists to a caller without access).
            # project_id is non-None here (guarded at the top of the function).
            from app.modules.teams.access import is_project_member

            try:
                uid = uuid.UUID(str(user_id))
            except (ValueError, TypeError):
                uid = None
            if uid is None or not await is_project_member(session, project_id, uid):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Project not found",
                )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("Finance project access check failed for %s: %s", project_id, exc)
        # Generic auth failure stays as 404 too - anything else would
        # again let the caller distinguish "exists but I lack access"
        # from "doesn't exist".
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )


async def _require_gl_consolidated_scope(
    session: AsyncSession,
    project_id: uuid.UUID | None,
    user_id: str | None,
) -> None:
    """Guard the consolidated (cross-project) GL statement endpoints.

    The GAAP statement derivations (trial balance, income statement,
    balance sheet, cash flow) accept ``project_id=None`` to aggregate the
    whole workspace ledger. Because ledger entries are not owner-scoped,
    that consolidated view spans every project on the instance, so a plain
    ``finance.gl.read`` holder must NOT be able to read it across other
    people's projects. When a project is supplied we fall back to the
    normal per-project access check; when it is omitted we require the
    caller to be an admin (the only role legitimately entitled to the
    instance-wide books). Non-admins must pass an explicit ``project_id``.
    """
    if project_id is not None:
        await _require_project_access(session, project_id, user_id)
        return
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    try:
        from app.modules.users.repository import UserRepository

        user = await UserRepository(session).get_by_id(user_id)
    except Exception:  # noqa: BLE001 - best-effort role lookup
        user = None
    if user is not None and getattr(user, "role", "") == "admin":
        return
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="A project_id is required for consolidated financial statements.",
    )


async def _require_invoice_access(
    session: AsyncSession,
    invoice_id: uuid.UUID,
    user_id: str | None,
) -> Invoice:
    """Load an invoice and verify the caller has access to its parent project."""
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Invoice {invoice_id} not found",
        )
    await _require_project_access(session, invoice.project_id, user_id)
    return invoice


async def _require_budget_access(
    session: AsyncSession,
    budget_id: uuid.UUID,
    user_id: str | None,
) -> ProjectBudget:
    """Load a budget and verify the caller has access to its parent project."""
    budget = await session.get(ProjectBudget, budget_id)
    if budget is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Budget {budget_id} not found",
        )
    await _require_project_access(session, budget.project_id, user_id)
    return budget


async def _require_payment_access(
    session: AsyncSession,
    payment_id: uuid.UUID,
    user_id: str | None,
) -> Payment:
    """Load a payment and verify caller has access via its parent invoice."""
    payment = await session.get(Payment, payment_id)
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Payment {payment_id} not found",
        )
    await _require_invoice_access(session, payment.invoice_id, user_id)
    return payment


async def _require_evm_access(
    session: AsyncSession,
    snapshot_id: uuid.UUID,
    user_id: str | None,
) -> EVMSnapshot:
    """Load an EVM snapshot and verify caller has access to its project."""
    snapshot = await session.get(EVMSnapshot, snapshot_id)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"EVM snapshot {snapshot_id} not found",
        )
    await _require_project_access(session, snapshot.project_id, user_id)
    return snapshot


# ── Invoices (list / create) ───────────────────────────────────────────────


@router.get(
    "/",
    response_model=InvoiceListResponse,
    summary="List invoices",
    description="Retrieve a paginated list of invoices with optional filters by project, "
    "direction (payable/receivable), status and legal entity.",
)
async def list_invoices(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    project_id: uuid.UUID | None = Query(default=None),
    direction: str | None = Query(default=None),
    status: str | None = Query(default=None),
    category: str | None = Query(default=None, pattern=INVOICE_CATEGORY_PATTERN),
    legal_entity_id: uuid.UUID | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceListResponse:
    """List invoices with optional filters."""
    await _require_project_access(session, project_id, user_id)
    # When no project is named, scope the listing to the caller's accessible
    # projects so a VIEWER does not receive every tenant's invoices. Admins get
    # None (no filter -> full portfolio view).
    scope = None if project_id is not None else await accessible_project_ids(session, user_id)
    items, total = await service.list_invoices(
        project_id=project_id,
        project_ids=scope,
        direction=direction,
        invoice_status=status,
        category=category,
        legal_entity_id=legal_entity_id,
        offset=offset,
        limit=limit,
    )
    names = await _fetch_counterparty_names(session, (i.contact_id for i in items))
    await _add_people_names(session, names, items)
    return InvoiceListResponse(
        items=[_invoice_to_response(i, names) for i in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get(
    "/commitments/",
    response_model=CommitmentListResponse,
    summary="Purchase orders and subcontract agreements an invoice may bill",
)
async def list_invoice_commitments(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    contact_id: str | None = Query(default=None, max_length=36),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> CommitmentListResponse:
    """The project's orders and agreements with this supplier, with what is still open on each, net of VAT.

    Agreements are listed only where the subcontractors module is installed.
    """
    await _require_project_access(session, project_id, user_id)
    found = await service.commitments_for(project_id, contact_id)
    items = [CommitmentResponse.model_validate(c.as_dict()) for c in found]
    return CommitmentListResponse(items=items, total=len(items), offset=0, limit=len(items))


@router.get("/sales-taxes/", response_model=SalesTaxesResponse, summary="Sales taxes an outgoing invoice may charge")
async def suggested_sales_taxes(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    on: date | None = Query(default=None, description="Invoice date; today when absent"),
    locale: LocaleQuery = None,
    accept_language: AcceptLanguageHeader = None,
    _perm: None = Depends(RequirePermission("finance.read")),
) -> SalesTaxesResponse:
    """The named taxes of the project's market on a date; empty where the market prints one VAT rate."""
    from app.modules.finance.pdf_translations import resolve_pdf_locale
    from app.modules.i18n_foundation.project_taxes import market_tax_components
    from app.modules.projects.models import Project

    await _require_project_access(session, project_id, user_id)
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found.")
    found = await market_tax_components(
        session,
        project.country_code,
        project.subdivision_code,
        on=on or date.today(),
        locale=resolve_pdf_locale(locale, accept_language),
    )
    return SalesTaxesResponse(taxes=found if len(found) > 1 else [])


@router.get(
    "/purchase-orders/{po_id}/line-billing/",
    summary="An order's lines with billed-to-date and balance",
)
async def purchase_order_line_billing(
    po_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> dict[str, Any]:
    """Per order line: scheduled value, invoiced and paid to date, percent complete and balance (net)."""
    found = await service.po_line_billing(po_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Purchase order not found.")
    project_id, rows = found
    await _require_project_access(session, project_id, user_id)
    return {"po_id": str(po_id), "lines": rows}


@router.post(
    "/invoices/posting-check/",
    response_model=InvoicePostingCheckResponse,
    summary="Check an invoice against its commitment before approval (read-only)",
)
async def check_invoice_posting(
    data: InvoicePostingCheckRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> InvoicePostingCheckResponse:
    """Run the ``invoice_posting`` rules for an invoice as typed; nothing is saved.

    Says what is still open on the linked order or subcontract and whether
    approving would be refused, and why, in the caller's language.
    """
    await _require_project_access(session, data.project_id, user_id)
    exclude = None
    metadata: dict[str, Any] = {}
    if data.invoice_id is not None:
        await _require_invoice_access(session, data.invoice_id, user_id)
        saved = await service.get_invoice(data.invoice_id)
        if saved.project_id != data.project_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The invoice is not on this project.")
        exclude = saved.id
        metadata = dict(saved.metadata_ or {})
    state = {**data.model_dump(exclude={"invoice_id"}), "metadata": metadata}
    if not data.lines and data.invoice_id is not None:
        # A list row asks without its lines; weigh the saved ones, as approval will.
        state["line_items"] = [{"po_line_id": li.po_line_id, "amount": li.amount} for li in saved.line_items or []]
    result = await service.posting_check(state, exclude_invoice_id=exclude)
    return InvoicePostingCheckResponse.model_validate(result)


@router.post(
    "/",
    response_model=InvoiceResponse,
    status_code=201,
    summary="Create invoice",
    description="Create a new invoice with optional line items. Set invoice_direction "
    "to 'payable' (vendor invoices) or 'receivable' (client invoices).",
)
async def create_invoice(
    data: InvoiceCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.create")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceResponse:
    """Create a new invoice."""
    await _require_project_access(session, data.project_id, user_id)
    invoice = await service.create_invoice(data, user_id=user_id)
    names = await _fetch_counterparty_names(session, [invoice.contact_id])
    await _add_people_names(session, names, [invoice])
    return _invoice_to_response(invoice, names)


# ── /invoices alias collection (BUG-API12) ─────────────────────────────────
#
# Frontend and external clients expect ``/api/v1/finance/invoices`` (without
# trailing slash) and ``/api/v1/finance/invoices/`` to behave like the root
# ``/``. Without an explicit alias FastAPI matches the ``/{invoice_id}``
# parametric route below and returns 422 on the literal string "invoices"
# (UUID parse error). Declared BEFORE ``/{invoice_id}`` so the static path
# wins.


@router.get(
    "/invoices/",
    response_model=InvoiceListResponse,
    summary="List invoices (alias of GET /)",
    description="Alias of ``GET /api/v1/finance/`` - returns the same paginated "
    "list. Provided so that clients hitting ``/api/v1/finance/invoices`` get a "
    "sensible 200 instead of a UUID-parse 422.",
)
async def list_invoices_alias(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    project_id: uuid.UUID | None = Query(default=None),
    direction: str | None = Query(default=None),
    status: str | None = Query(default=None),
    legal_entity_id: uuid.UUID | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceListResponse:
    """List invoices (alias of ``GET /``).

    Replicates the behaviour of ``list_invoices`` inline (rather than calling
    it through Python) so that FastAPI dependency wiring resolves cleanly.
    """
    await _require_project_access(session, project_id, user_id)
    # Mirror list_invoices: scope an unfiltered listing to the caller's
    # accessible projects (admins -> None -> full portfolio).
    scope = None if project_id is not None else await accessible_project_ids(session, user_id)
    items, total = await service.list_invoices(
        project_id=project_id,
        project_ids=scope,
        direction=direction,
        invoice_status=status,
        legal_entity_id=legal_entity_id,
        offset=offset,
        limit=limit,
    )
    names = await _fetch_counterparty_names(session, (i.contact_id for i in items))
    await _add_people_names(session, names, items)
    return InvoiceListResponse(
        items=[_invoice_to_response(i, names) for i in items],
        total=total,
        offset=offset,
        limit=limit,
    )


# ── Export invoices as Excel ────────────────────────────────────────────────


def _render_invoices_xlsx(rows: list[tuple[Any, ...]]) -> io.BytesIO:
    """Build the invoices workbook from plain row tuples (pure CPU, no DB)."""
    from decimal import InvalidOperation

    from openpyxl import Workbook
    from openpyxl.styles import Font

    from app.core.xlsx_branding import apply_company_header
    from app.core.xlsx_text import store_strings_as_text

    wb = Workbook()
    ws = wb.active
    ws.title = "Invoices"

    headers = [
        "Invoice #",
        "Direction",
        "Date",
        "Due Date",
        "Vendor/Client",
        "Subtotal",
        "Tax",
        "Total",
        "Status",
        "Category",
    ]
    for i, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=i, value=h)
        cell.font = Font(bold=True)

    def _safe_decimal(raw: Any) -> Decimal:
        """Coerce DB string to Decimal preserving precision; NaN/Inf → 0.

        openpyxl accepts Decimal natively and stores as number without the
        float-precision loss ``float()`` would introduce on large currency
        values (BUG-069/070).
        """
        if raw is None or raw == "":
            return Decimal("0")
        try:
            d = Decimal(str(raw).strip())
        except (InvalidOperation, ValueError, TypeError):
            return Decimal("0")
        return d if d.is_finite() else Decimal("0")

    for row_idx, (
        number,
        direction,
        inv_date,
        due,
        contact,
        subtotal,
        tax,
        total,
        inv_status,
        inv_category,
    ) in enumerate(rows, 2):
        ws.cell(row=row_idx, column=1, value=number)
        ws.cell(row=row_idx, column=2, value=direction)
        ws.cell(row=row_idx, column=3, value=inv_date)
        ws.cell(row=row_idx, column=4, value=due)
        ws.cell(row=row_idx, column=5, value=contact)
        ws.cell(row=row_idx, column=6, value=_safe_decimal(subtotal))
        ws.cell(row=row_idx, column=7, value=_safe_decimal(tax))
        ws.cell(row=row_idx, column=8, value=_safe_decimal(total))
        ws.cell(row=row_idx, column=9, value=inv_status)
        ws.cell(row=row_idx, column=10, value=inv_category)

    # Company letterhead above the table; a no-op without a company profile.
    store_strings_as_text(ws)
    apply_company_header(ws, title=ws.title)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


@router.get(
    "/invoices/export/",
    summary="Export invoices as Excel",
    description="Download invoices for a project as an Excel (.xlsx) file. "
    "Optionally filter by direction (payable/receivable).",
    response_description="Excel file stream (application/vnd.openxmlformats-officedocument.spreadsheetml.sheet)",
)
async def export_invoices(
    session: SessionDep,
    _user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    direction: str | None = Query(default=None),
    category: str | None = Query(default=None, pattern=INVOICE_CATEGORY_PATTERN),
    _perm: None = Depends(RequirePermission("finance.read")),
) -> StreamingResponse:
    """Export invoices for a project as Excel file."""
    await _require_project_access(session, project_id, _user_id)

    stmt = select(Invoice).where(Invoice.project_id == project_id)
    if direction:
        stmt = stmt.where(Invoice.invoice_direction == direction)
    if category:
        stmt = stmt.where(Invoice.category == category)
    stmt = stmt.limit(50000)

    result = await session.execute(stmt)
    items = result.scalars().all()
    rows = [
        (
            inv.invoice_number,
            inv.invoice_direction,
            inv.invoice_date,
            inv.due_date,
            inv.contact_id or "",
            inv.amount_subtotal,
            inv.tax_amount,
            inv.amount_total,
            inv.status,
            inv.category or "",
        )
        for inv in items
    ]

    # Writing the workbook walks every invoice and is pure CPU, so it runs in a
    # worker thread instead of holding up every other request on the event loop.
    output = await asyncio.to_thread(_render_invoices_xlsx, rows)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="invoices_export.xlsx"'},
    )


# ── Brazilian-styled invoice PDF (Tier-1 - pre-NF-e bridge) ─────────────────
#
# Path lives under ``/invoices/{invoice_id}/br-pdf/`` so FastAPI's static
# prefix ``/invoices/`` wins over the bare ``/{invoice_id}`` parametric
# route. See ``br_invoice_pdf.py`` for the rendering logic and the
# disclaimer text explaining why this PDF is NOT a fiscal document
# (NF-e / NFS-e SEFAZ integration is Tier-2 - see
# ``__brazil_tier2_followups.md``).


@router.get(
    "/invoices/{invoice_id}/br-pdf/",
    summary="Export invoice as Brazil-styled PDF (RPS layout)",
    description=(
        "Render the invoice as a one-page PDF in the Brazilian RPS "
        "(Recibo Provisório de Serviços) layout, with CNPJ / IE / Razão "
        "Social / código de serviço / retenções fields. NOT a fiscal "
        "document - for full NF-e / NFS-e SEFAZ output see Tier-2 roadmap."
    ),
    response_description="application/pdf stream",
)
async def export_invoice_br_pdf(
    invoice_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> StreamingResponse:
    """Render a Brazilian-styled invoice PDF and stream it back."""
    from app.modules.finance.br_invoice_pdf import render_br_invoice_pdf

    invoice = await _require_invoice_access(session, invoice_id, user_id)
    fresh = await service.get_invoice(invoice_id)

    # Project context (best-effort - never block the PDF on project lookup)
    project_dict: dict[str, Any] = {}
    try:
        from app.modules.projects.repository import ProjectRepository

        proj = await ProjectRepository(session).get_by_id(fresh.project_id)
        if proj is not None:
            project_dict = {
                "name": getattr(proj, "name", "") or "",
                "code": getattr(proj, "code", "") or "",
            }
    except Exception:  # noqa: BLE001 - header is decorative
        logger.debug("BR invoice PDF: project lookup failed", exc_info=True)

    invoice_dict: dict[str, Any] = {
        "invoice_number": fresh.invoice_number,
        "invoice_direction": fresh.invoice_direction,
        "invoice_date": fresh.invoice_date,
        "due_date": fresh.due_date,
        "amount_subtotal": fresh.amount_subtotal,
        "tax_amount": fresh.tax_amount,
        "retention_amount": fresh.retention_amount,
        "amount_total": fresh.amount_total,
        "notes": fresh.notes,
        "metadata": dict(fresh.metadata_ or {}),
    }
    line_items: list[dict[str, Any]] = _line_item_dicts(fresh.line_items)

    # Building the PDF is pure CPU over the plain dicts above, so it runs in a
    # worker thread instead of holding up every other request on the event loop.
    pdf_bytes = await asyncio.to_thread(
        render_br_invoice_pdf,
        invoice=invoice_dict,
        line_items=line_items,
        project=project_dict or None,
    )

    # Normalise invoice_number before embedding it in the download filename.
    # invoice_number is a user-controlled DB value - it can contain characters
    # that would break the RFC 6266 quoted-string or inject additional headers
    # (CRLF injection). Strip CR/LF, swap double-quotes and forward-slashes
    # (as historically), and cap length. Non-ASCII stays: the header is built
    # by attachment_disposition, which emits the RFC 6266 ASCII fallback plus
    # UTF-8 ``filename*`` pair so accented invoice numbers survive intact.
    _raw_num = invoice.invoice_number or "invoice"
    _safe_num = (_raw_num.replace("\r", "").replace("\n", "").replace('"', "'").replace("/", "-").strip())[
        :80
    ] or "invoice"
    filename = f"RPS_{_safe_num}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": attachment_disposition(filename),
            # A literal, because there is nothing to resolve: an RPS is a
            # Brazilian fiscal document and br_invoice_pdf writes it in
            # Portuguese unconditionally, with no locale input anywhere.
            # Without this the Accept-Language middleware labels those
            # Portuguese bytes with whatever the reader happened to ask for,
            # so a German reader receives a document declared German. Note
            # this is deliberately a region tag: the document is Brazilian
            # rather than European Portuguese, and no resolver is involved
            # here to truncate it to a primary subtag.
            "Content-Language": "pt-BR",
        },
    )


# ── Printable invoice and payment record (#514) ─────────────────────────────
#
# The record forms of app.modules.finance.pdf_export, in the reader's language
# (``?locale=``, then Accept-Language, then English) with the sections the
# workspace chose for each document type. Access is the detail route's:
# ``finance.read`` and access to the invoice's project.


@router.get("/invoices/{invoice_id}/export/pdf/", summary="Export invoice as a printable PDF")
async def export_invoice_pdf(
    invoice_id: uuid.UUID,
    session: SessionDep,
    payload: CurrentUserPayload,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    locale: LocaleQuery = None,
    accept_language: AcceptLanguageHeader = None,
    variant: str | None = Query(None, max_length=40, description="Named layout variant; the default one when absent"),
    layout_version: uuid.UUID | None = Query(None, description="Print with this published layout version (reprint)"),
    _perm: None = Depends(RequirePermission("finance.read")),
) -> StreamingResponse:
    """Download one invoice as a printable PDF form with its lines, totals and payments."""
    from app.modules.doc_templates.layout_service import issue_for_user
    from app.modules.finance.layouts import INVOICE, invoice_layout_context, invoice_standard, load_invoice
    from app.modules.finance.pdf_translations import invoice_pdf_filename, resolve_pdf_locale

    await _require_invoice_access(session, invoice_id, user_id)
    invoice = await load_invoice(session, invoice_id)
    doc_locale = resolve_pdf_locale(locale, accept_language)
    ctx = await invoice_layout_context(session, invoice, doc_locale)
    document = await issue_for_user(
        session,
        INVOICE,
        ctx,
        standard=invoice_standard(resolve_sections("invoice")),
        record_id=str(invoice.id),
        project_id=invoice.project_id,
        user_id=str(user_id),
        payload=payload,
        variant=variant,
        version_id=layout_version,
        # A supplier's invoice is received, not issued: the packs' rules for invoices the firm sends do not apply.
        legal=invoice.invoice_direction != "payable",
    )
    await session.commit()
    return await record_download(document, invoice_pdf_filename(invoice.invoice_number), doc_locale)


@router.get("/payments/{payment_id}/export/pdf/", summary="Export payment as a printable PDF")
async def export_payment_pdf(
    payment_id: uuid.UUID,
    session: SessionDep,
    payload: CurrentUserPayload,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    locale: LocaleQuery = None,
    accept_language: AcceptLanguageHeader = None,
    variant: str | None = Query(None, max_length=40, description="Named layout variant; the default one when absent"),
    layout_version: uuid.UUID | None = Query(None, description="Print with this published layout version (reprint)"),
    _perm: None = Depends(RequirePermission("finance.read")),
) -> StreamingResponse:
    """Download the record of one payment, with the invoice it settles, as a PDF form."""
    from app.modules.doc_templates.layout_service import issue_for_user
    from app.modules.finance.layouts import PAYMENT, payment_layout_context, payment_standard
    from app.modules.finance.pdf_translations import payment_pdf_filename, resolve_pdf_locale

    payment = await session.get(Payment, payment_id)
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Payment {payment_id} not found")
    invoice = await _require_invoice_access(session, payment.invoice_id, user_id)
    doc_locale = resolve_pdf_locale(locale, accept_language)
    ctx = await payment_layout_context(session, payment, invoice, doc_locale)
    document = await issue_for_user(
        session,
        PAYMENT,
        ctx,
        standard=payment_standard(resolve_sections("payment")),
        record_id=str(payment.id),
        project_id=invoice.project_id,
        user_id=str(user_id),
        payload=payload,
        variant=variant,
        version_id=layout_version,
    )
    await session.commit()
    filename = payment_pdf_filename(invoice.invoice_number, payment.payment_date)
    return await record_download(document, filename, doc_locale)


@router.get(
    "/einvoice-profiles",
    summary="List the EN 16931 country profiles this build can issue",
    description=(
        "The profile registry, so a picker never carries its own copy of the "
        "list. Adding a country is one registry entry in the einvoice module, "
        "and every caller of this endpoint follows it without a change."
    ),
)
async def list_einvoice_profiles(
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.read")),
) -> dict[str, Any]:
    """Return the supported e-invoice profiles with their syntax and region."""
    from app.modules.einvoice import PROFILES, default_profile_for_country
    from app.modules.finance.einvoice_settings_service import einvoice_defaults

    seller = (await einvoice_defaults(session)).get("seller") or {}
    return {
        # The profile to offer first, for a seller whose country has a national
        # format outside EN 16931 (a Turkish seller is offered UBL-TR). ``None``
        # everywhere else, where the picker keeps its own default.
        "default": default_profile_for_country(seller.get("country_code")),
        "profiles": [
            {
                "key": key,
                # Standard names (XRechnung 3.0, ZUGFeRD 2.4) are proper nouns
                # and stay untranslated, so the label ships from the registry.
                "label": profile.label,
                "syntax": profile.syntax,
                "region": profile.region,
            }
            for key, profile in PROFILES.items()
        ],
    }


#: ``default``, or one legal entity's own seller details.
_EINVOICE_SCOPE_PATTERN = r"^(default|entity:[0-9a-fA-F-]{36})$"


@router.get(
    "/einvoice-settings",
    response_model=EInvoiceSettingsRead,
    summary="Read the standing e-invoice configuration",
    description=(
        "Seller identity, the tax registration behind it and the account a buyer "
        "pays into. These are the same on every invoice this instance issues, so "
        "they are held once here and merged beneath whatever an individual "
        "invoice says for itself."
    ),
)
async def read_einvoice_settings(
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.read")),
    scope: str = Query("default", pattern=_EINVOICE_SCOPE_PATTERN),
) -> EInvoiceSettingsRead:
    """Return the configuration, and which of its required fields are still blank.

    ``scope`` is ``default`` or ``entity:<id>``, one legal entity's own seller details.
    """
    from app.modules.finance.einvoice_settings_service import get_settings

    return EInvoiceSettingsRead.from_row(await get_settings(session, scope))


@router.put(
    "/einvoice-settings",
    response_model=EInvoiceSettingsRead,
    summary="Write the standing e-invoice configuration",
    description=(
        "Replaces the whole configuration, so a field left blank is a field the "
        "user means to clear. The IBAN is checked against its own check digits "
        "here, which is the last point at which a mistyped account can be "
        "caught: a document carrying one is perfectly valid and simply cannot be "
        "paid."
    ),
)
async def write_einvoice_settings(
    payload: EInvoiceSettingsUpdate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("finance.einvoice_settings")),
    scope: str = Query("default", pattern=_EINVOICE_SCOPE_PATTERN),
) -> EInvoiceSettingsRead:
    """Store the seller identity and payment details for every future e-invoice."""
    from app.modules.finance.einvoice_settings_service import update_settings

    row = await update_settings(session, payload, user_id=user_id, scope=scope)
    await session.commit()
    return EInvoiceSettingsRead.from_row(row)


def _violation_dicts(found: Iterable[Any]) -> list[dict[str, Any]]:
    return [
        {
            "rule_id": v.rule_id,
            "severity": v.severity,
            "message": v.message,
            "term": v.term,
            "params": v.params,
        }
        for v in found
    ]


async def _export_tr_einvoice(
    session: AsyncSession,
    invoice: Invoice,
    defaults: dict[str, Any],
    *,
    dry_run: bool,
    embed: bool,
) -> StreamingResponse | dict[str, Any]:
    """The UBL-TR (e-Fatura / e-Arşiv Fatura) branch of the e-invoice export.

    A dry run answers the same shape as the EN 16931 one, with three keys
    added: ``document`` (what would be written), ``tax_source`` (where the
    taxes were read from and in what state) and ``fields`` (the Turkish
    e-invoice fields as stored). Without ``dry_run`` the unsigned XML is
    streamed, and refused with 422 while any fatal finding stands. The file
    carries the count and ids of its remaining warnings in two response
    headers; their text is what the dry run returns.
    """
    from app.modules.einvoice import FATAL, map_tr_einvoice, render_tr_einvoice
    from app.modules.einvoice.cii import EInvoiceError
    from app.modules.finance.einvoice_tr import assemble_tr_export

    if embed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="ubl_tr is an XML document for an integrator to sign; it has no hybrid PDF (embed=true)",
        )
    inputs = await assemble_tr_export(session, invoice, defaults=defaults)

    if dry_run:
        mapping, found = await asyncio.to_thread(lambda: map_tr_einvoice(**inputs.mapper_kwargs))
        problems = [v.message for v in found if v.severity == FATAL]
        document = mapping.invoice
        return {
            "format": "ubl_tr",
            "valid": not problems,
            "problems": problems,
            "violations": _violation_dicts(found),
            "document": None
            if document is None
            else {
                "uuid": document.uuid,
                "document_id": document.document_id,
                "profile_id": document.profile_id,
                "invoice_type": document.invoice_type,
                "currency": document.currency,
                "line_extension": str(document.totals.line_extension),
                "tax_inclusive": str(document.totals.tax_inclusive),
                "payable": str(document.totals.payable),
                "inferred": mapping.inferred,
                "signed": False,
            },
            "tax_source": inputs.tax_source,
            "fields": inputs.fields,
        }

    try:
        filename, media_type, body, found = await asyncio.to_thread(lambda: render_tr_einvoice(**inputs.mapper_kwargs))
    except EInvoiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"invoice cannot be written as an e-Fatura yet: {exc}. "
                "Call with ?format=ubl_tr&dry_run=true for the full report, each finding with where to fix it."
            ),
        ) from exc
    return StreamingResponse(
        io.BytesIO(body),
        media_type=media_type,
        headers={
            "Content-Disposition": attachment_disposition(filename),
            # The document is Turkish whatever language the reader asked for.
            "Content-Language": "tr",
            "X-EInvoice-Signed": "false",
            "X-EInvoice-Findings": str(len(found)),
            # Rule ids are ASCII, so they travel in a header; the sentences do not.
            "X-EInvoice-Finding-Ids": ",".join(sorted({v.rule_id for v in found})),
        },
    )


@router.get(
    "/invoices/{invoice_id}/einvoice/tr",
    summary="Read the Turkish e-invoice fields of an invoice",
    description=(
        "The e-Fatura / e-Arşiv Fatura fields stored on the invoice under "
        "metadata.einvoice.tr (scenario, invoice type, document number, exchange "
        "rate, exemption, the invoice a return answers), with defaults for the "
        "ones not set, the UUID (ETTN) the export will write, and where the "
        "taxes of the invoice are read from."
    ),
)
async def read_invoice_tr_einvoice_fields(
    invoice_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> dict[str, Any]:
    """Return the stored Turkish e-invoice fields of one invoice."""
    from app.modules.einvoice import tr_invoice_uuid
    from app.modules.finance.einvoice_tr import invoice_source, read_tr_fields

    await _require_invoice_access(session, invoice_id, user_id)
    invoice = await service.get_invoice(invoice_id)
    fields, unreadable = read_tr_fields(invoice.metadata_)
    source_kind, source_id = invoice_source(invoice)
    return {
        "invoice_id": str(invoice.id),
        "uuid": tr_invoice_uuid(invoice.id),
        "fields": fields,
        "unreadable": unreadable,
        "tax_source": {"source_kind": source_kind, "source_id": str(source_id), "project_id": str(invoice.project_id)},
        "line_ids": [str(item.id) for item in invoice.line_items or []],
    }


@router.put(
    "/invoices/{invoice_id}/einvoice/tr",
    summary="Write the Turkish e-invoice fields of an invoice",
    description=(
        "Replaces the whole metadata.einvoice.tr block, so a field left out is a "
        "field cleared. A field the format does not have is refused with 422 "
        "rather than stored and ignored. Nothing else on the invoice changes, so "
        "this is allowed on an issued invoice too: the document number is only "
        "known once the integrator has assigned it."
    ),
)
async def write_invoice_tr_einvoice_fields(
    invoice_id: uuid.UUID,
    payload: TrEInvoiceFields,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("finance.update")),
) -> dict[str, Any]:
    """Store the Turkish e-invoice fields of one invoice."""
    from app.modules.einvoice import tr_invoice_uuid
    from app.modules.finance.einvoice_tr_schemas import TR_BLOCK_KEY

    invoice = await _require_invoice_access(session, invoice_id, user_id)
    metadata = dict(invoice.metadata_ or {})
    einvoice = dict(metadata.get("einvoice") or {})
    einvoice[TR_BLOCK_KEY] = payload.model_dump()
    metadata["einvoice"] = einvoice
    # A new dict, so the JSON column sees a change.
    invoice.metadata_ = metadata
    await session.flush()
    await session.commit()
    return {"invoice_id": str(invoice.id), "uuid": tr_invoice_uuid(invoice.id), "fields": einvoice[TR_BLOCK_KEY]}


@router.get(
    "/invoices/{invoice_id}/einvoice",
    summary="Export invoice as an EN 16931 e-invoice (international: CII and UBL/Peppol)",
    description=(
        "Render the invoice as an EN 16931 electronic invoice. EN 16931 is the "
        "international semantic standard, so the same invoice can be issued in "
        "any supported country flavour and either syntax: CII for ZUGFeRD 2.4, "
        "Factur-X 1.08 and XRechnung 3.0 (DACH/EU), or UBL for Peppol BIS "
        "Billing 3.0 and plain EN 16931 UBL (worldwide - EU, UK, Australia, New "
        "Zealand, Singapore and more). Choose with "
        "?format=peppol|ubl|xrechnung|zugferd|facturx|en16931. Seller and buyer "
        "master data, the Buyer reference (Leitweg-ID for XRechnung, PO for "
        "Peppol) and an explicit VAT rate are read from the invoice metadata "
        "under the 'einvoice' key. Pass ?dry_run=true to get the list of missing "
        "EN 16931 fields as JSON instead of the file, so the UI can prompt for them."
    ),
    response_description="application/xml e-invoice stream, or a JSON problem list when dry_run=true",
    response_model=None,
)
async def export_invoice_einvoice(
    invoice_id: uuid.UUID,
    session: SessionDep,
    fmt: str = Query(default="xrechnung", alias="format"),
    dry_run: bool = Query(default=False),
    embed: bool = Query(default=False),
    locale: str | None = Query(
        default=None,
        max_length=10,
        description="Language of the readable page in the hybrid PDF (e.g. 'de'). "
        "Overrides Accept-Language. The XML is locale-independent.",
    ),
    accept_language: str | None = Header(default=None, alias="accept-language"),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> StreamingResponse | dict[str, Any]:
    """Stream an EN 16931 e-invoice (CII/UBL XML, or a hybrid PDF) from the invoice."""
    from app.modules.einvoice import (
        FATAL,
        SUPPORTED_PROFILES,
        is_en16931_profile,
        render_einvoice,
        render_einvoice_pdf,
        violations_for,
    )
    from app.modules.einvoice.cii import EInvoiceError
    from app.modules.einvoice.pdf_translations import resolve_pdf_locale

    profile = (fmt or "xrechnung").strip().lower()
    if profile not in SUPPORTED_PROFILES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"unknown e-invoice format {fmt!r}; use one of {', '.join(SUPPORTED_PROFILES)}",
        )

    await _require_invoice_access(session, invoice_id, user_id)
    fresh = await service.get_invoice(invoice_id)
    refusal = einvoice_block(fresh)
    if refusal and not dry_run:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=refusal)
    if refusal:
        return {
            "format": profile,
            "valid": False,
            "problems": [refusal],
            "violations": [
                {
                    "rule_id": "invoice.single_tax_for_einvoice",
                    "severity": FATAL,
                    "message": refusal,
                    "term": "TaxTotal",
                }
            ],
        }

    invoice_dict: dict[str, Any] = {
        "invoice_number": fresh.invoice_number,
        "invoice_direction": fresh.invoice_direction,
        "invoice_date": fresh.invoice_date,
        "due_date": fresh.due_date,
        "currency_code": fresh.currency_code,
        "amount_subtotal": fresh.amount_subtotal,
        "tax_amount": fresh.tax_amount,
        "retention_amount": fresh.retention_amount,
        "amount_total": fresh.amount_total,
        "notes": fresh.notes,
        "metadata": dict(fresh.metadata_ or {}),
    }
    line_items: list[dict[str, Any]] = _line_item_dicts(fresh.line_items)
    # Resolved once and handed to whichever of the two paths runs below, so the
    # check and the file are judging the same document. Carries the buyer read
    # off the linked contact, so the address EN 16931 demands does not have to be
    # retyped onto every invoice sent to a customer we already know.
    from app.modules.finance.einvoice_parties import einvoice_defaults_for_invoice

    defaults = await einvoice_defaults_for_invoice(
        session,
        contact_id=fresh.contact_id,
        project_id=fresh.project_id,
        invoice_direction=fresh.invoice_direction,
    )

    if profile == "ubl_pe":
        # SUNAT UBL 2.1 for Peru: the platform's invoice model, written in the SUNAT layout.
        from app.modules.einvoice import pe_violations_for, render_pe_einvoice

        if embed:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="ubl_pe is an XML document for an OSE to sign; it has no hybrid PDF (embed=true)",
            )
        if dry_run:
            found = pe_violations_for(invoice=invoice_dict, line_items=line_items, defaults=defaults)
            problems = [v.message for v in found if v.severity == FATAL]
            return {
                "format": profile,
                "valid": not problems,
                "problems": problems,
                "violations": [
                    {"rule_id": v.rule_id, "severity": v.severity, "message": v.message, "term": v.term} for v in found
                ],
            }
        try:
            filename, media_type, body = await asyncio.to_thread(
                render_pe_einvoice, invoice=invoice_dict, line_items=line_items, defaults=defaults
            )
        except EInvoiceError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"invoice is not complete for {profile}: {exc}. Call with ?dry_run=true for the full list.",
            ) from exc
        return StreamingResponse(
            io.BytesIO(body),
            media_type=media_type,
            headers={"Content-Disposition": attachment_disposition(filename)},
        )

    if not is_en16931_profile(profile):
        # UBL-TR: its own model, its own rules, and taxes read from the shared
        # payment tax calculation. Branched before anything EN 16931 runs.
        return await _export_tr_einvoice(session, fresh, defaults, dry_run=dry_run, embed=embed)

    if dry_run:
        found = violations_for(
            invoice=invoice_dict,
            line_items=line_items,
            profile=profile,
            defaults=defaults,
        )
        # ``problems`` stays the fatal messages, which is what blocks a render.
        # ``violations`` carries the advisories too, each with the rule id a
        # receiver would quote back, so a screen can show "this exports, and it
        # still ought to name a bank account" instead of one undifferentiated list.
        problems = [v.message for v in found if v.severity == FATAL]
        return {
            "format": profile,
            "valid": not problems,
            "problems": problems,
            "violations": [
                {
                    "rule_id": v.rule_id,
                    "severity": v.severity,
                    "message": v.message,
                    "term": v.term,
                    # The values the message interpolates, so a screen showing
                    # the finding in another language can name the same line
                    # and quote the same amount instead of falling back to the
                    # English sentence to keep them.
                    "params": v.params,
                }
                for v in found
            ],
        }

    pdf_locale: str | None = None
    # Rendering the XML (and the hybrid PDF around it) is pure CPU over the plain
    # dicts above, so it runs in a worker thread instead of on the event loop.
    try:
        if embed:
            # The readable page follows the reader's language, the same
            # resolution the daily-diary PDF uses; the embedded XML does not.
            pdf_locale = resolve_pdf_locale(locale, accept_language)
            filename, media_type, body = await asyncio.to_thread(
                render_einvoice_pdf,
                invoice=invoice_dict,
                line_items=line_items,
                profile=profile,
                defaults=defaults,
                locale=pdf_locale,
            )
        else:
            filename, media_type, body = await asyncio.to_thread(
                render_einvoice,
                invoice=invoice_dict,
                line_items=line_items,
                profile=profile,
                defaults=defaults,
            )
    except EInvoiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"invoice is not EN 16931 complete for {profile}: {exc}. "
                "Seller identity and the bank account are set once under the "
                "e-invoice settings; the buyer address is read from the linked "
                "contact and the buyer reference belongs to this invoice. Call "
                "with ?dry_run=true for the full list."
            ),
        ) from exc

    # ``filename`` is single-line-sanitised by the service (_safe_token) and
    # may carry non-ASCII; attachment_disposition derives the RFC 6266 pair.
    headers = {"Content-Disposition": attachment_disposition(filename)}
    if pdf_locale is not None:
        # The readable page declares what was rendered rather than what was
        # requested: the invoice catalogue holds fewer languages than the
        # interface, so an English page reaching a reader who asked for French
        # must say so instead of being labelled French by the Accept-Language
        # middleware. The bare XML branch sets nothing here and therefore still
        # carries that request-derived header - the CII holds no prose we could
        # speak for, and giving a machine document a language is a separate
        # decision from this one.
        headers["Content-Language"] = pdf_locale
    return StreamingResponse(
        io.BytesIO(body),
        media_type=media_type,
        headers=headers,
    )


# ── Payments (MUST be before /{invoice_id}) ─────────────────────────────────


@router.get(
    "/payments/",
    response_model=PaymentListResponse,
    summary="List payments",
    description="Retrieve a paginated list of payments, optionally filtered by invoice.",
)
async def list_payments(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    invoice_id: uuid.UUID | None = Query(default=None),
    project_id: uuid.UUID | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> PaymentListResponse:
    """List payments scoped to a single invoice or project.

    Either ``invoice_id`` or ``project_id`` MUST be supplied - an unscoped
    call would return payments across every tenant. Access to the referenced
    invoice/project is verified before any rows are read.
    """
    if invoice_id is not None:
        await _require_invoice_access(session, invoice_id, user_id)
    elif project_id is not None:
        await _require_project_access(session, project_id, user_id)
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either invoice_id or project_id is required to list payments.",
        )
    items, total = await service.list_payments(
        invoice_id=invoice_id,
        project_id=project_id,
        limit=limit,
        offset=offset,
    )

    # Enrich each payment with its parent invoice number (one round trip)
    # so the UI can show a readable reference rather than a raw UUID.
    invoice_ids = {p.invoice_id for p in items}
    numbers: dict[uuid.UUID, str] = {}
    if invoice_ids:
        rows = (
            await session.execute(select(Invoice.id, Invoice.invoice_number).where(Invoice.id.in_(invoice_ids)))
        ).all()
        numbers = {row[0]: row[1] for row in rows}

    responses: list[PaymentResponse] = []
    for p in items:
        resp = PaymentResponse.model_validate(p)
        resp.invoice_number = numbers.get(p.invoice_id)
        resp.status = "refunded" if p.is_refund else "completed"
        responses.append(resp)

    return PaymentListResponse(items=responses, total=total)


@router.post(
    "/payments/",
    response_model=PaymentResponse,
    status_code=201,
    summary="Create payment",
    description="Record a payment against an invoice. Updates the invoice's paid amount. "
    "MANAGER-only - recording a payment is a binding ledger entry, not a CRUD edit.",
)
async def create_payment(
    data: PaymentCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.record_payment")),
    service: FinanceService = Depends(_get_service),
) -> PaymentResponse:
    """Record a payment against an invoice.

    R7 (2026-05-24): pinned to ``finance.record_payment`` (MANAGER+).
    Recording a payment row is a financial commitment that affects the
    invoice's paid/outstanding state and downstream budget actuals - it
    cannot remain an EDITOR-level action.
    """
    await _require_invoice_access(session, data.invoice_id, user_id)
    payment = await service.create_payment(data, actor_id=str(user_id) if user_id else None)
    return PaymentResponse.model_validate(payment)


# ── Gap E: certified claim → receivable invoice (MUST be before /{id}) ───────


@router.post(
    "/invoices/from-claim/",
    response_model=InvoiceResponse,
    summary="Create receivable invoice from a certified claim",
    description="Auto-create (or return the existing) accounts-receivable invoice for a "
    "certified progress claim. Idempotent on claim_id: a second call returns the same "
    "invoice with 200 rather than writing a duplicate. The claim must be in 'certified' "
    "status (400 otherwise). MANAGER-only - it books revenue against the client.",
)
async def create_invoice_from_claim(
    data: ClaimInvoiceRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    response: Response,
    _perm: None = Depends(RequirePermission("finance.invoice_from_claim")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceResponse:
    """Create or return the receivable invoice for a certified claim.

    Returns 201 when a new invoice is created, 200 when an existing one is
    returned (idempotent retry). The 200/201 distinction is set on the
    response after the service resolves whether the invoice already existed.
    """
    # Authorise against the claim's project before anything is read back or
    # written: the invoice, its status hint and its event are all project data.
    project_id = await service.project_of_claim(data.claim_id)
    if project_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=i18n_t("finance.errors.claim_not_found"))
    await _require_project_access(session, project_id, user_id)
    pre_existing = await service.get_receivable_for_claim(data.claim_id)
    invoice = await service.create_receivable_from_claim(
        data.claim_id,
        actor_id=str(user_id) if user_id else None,
    )
    response.status_code = status.HTTP_200_OK if pre_existing is not None else status.HTTP_201_CREATED
    names = await _fetch_counterparty_names(session, [invoice.contact_id])
    await _add_people_names(session, names, [invoice])
    return _invoice_to_response(invoice, names)


@router.get(
    "/claims/{claim_id}/receivable-invoice/",
    response_model=InvoiceResponse,
    summary="Get the receivable invoice raised from a claim",
    description="Convenience lookup: return the accounts-receivable invoice that was "
    "auto-created from the given certified progress claim. 404 when none exists yet.",
)
async def get_receivable_for_claim(
    claim_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceResponse:
    """Look up the receivable invoice for a claim."""
    invoice = await service.get_receivable_for_claim(claim_id)
    if invoice is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No receivable invoice exists for this claim",
        )
    await _require_project_access(session, invoice.project_id, user_id)
    names = await _fetch_counterparty_names(session, [invoice.contact_id])
    await _add_people_names(session, names, [invoice])
    return _invoice_to_response(invoice, names)


@router.post(
    "/invoices/{invoice_id}/record-payment/",
    response_model=PaymentResponse,
    status_code=201,
    summary="Record a payment with retainage withholding",
    description="Record a payment against an invoice, holding back retainage. When "
    "withholding_amount is omitted it is derived from the invoice retention_amount; when "
    "amount is omitted the invoice net (total - retention) is paid. Idempotent on "
    "idempotency_key. A payment on a client invoice is income and posts nothing to the "
    "cost spine. MANAGER-only - a payment is a binding ledger entry.",
)
async def record_payment_with_withholding(
    invoice_id: uuid.UUID,
    data: RecordClaimPaymentRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.record_payment")),
    service: FinanceService = Depends(_get_service),
) -> PaymentResponse:
    """Record a withholding payment against an invoice."""
    await _require_invoice_access(session, invoice_id, user_id)
    payment = await service.record_payment_with_withholding(
        invoice_id,
        data,
        actor_id=str(user_id) if user_id else None,
    )
    return PaymentResponse.model_validate(payment)


# -- Retention / withholding ledger (MUST be before /{invoice_id}) ------------


def _retention_money(value: Decimal) -> str:
    """Serialise an always-present retention Decimal to a canonical string."""
    return format(value, "f")


def _retention_pct(value: Decimal | None) -> str | None:
    """Serialise a guarded ratio Decimal to a string, or None when absent."""
    return None if value is None else format(value, "f")


def _retention_rollup_to_response(
    rollup: RetentionRollup,
    names: dict[str, str],
) -> RetentionRollupResponse:
    """Map a pure RetentionRollup to its API response, adding the contact name."""
    return RetentionRollupResponse(
        currency_code=rollup.currency_code,
        direction=rollup.direction,
        contact_id=rollup.contact_id,
        counterparty_name=names.get(rollup.contact_id) if rollup.contact_id else None,
        scheduled=_retention_money(rollup.scheduled),
        held_to_date=_retention_money(rollup.held_to_date),
        released_to_date=_retention_money(rollup.released_to_date),
        outstanding=_retention_money(rollup.outstanding),
        payment_count=rollup.payment_count,
        released_pct=_retention_pct(rollup.released_pct),
        outstanding_pct=_retention_pct(rollup.outstanding_pct),
        held_vs_scheduled_pct=_retention_pct(rollup.held_vs_scheduled_pct),
        earliest_release_date=rollup.earliest_release_date,
        latest_release_date=rollup.latest_release_date,
    )


@router.get(
    "/retention-ledger/",
    response_model=RetentionLedgerResponse,
    summary="Retention / withholding ledger for a project",
    description=(
        "Unified retainage rollup for a project, computed from stored invoice "
        "retention and payment withholding. Returns per-counterparty lines and "
        "per-(currency, direction) totals: retention scheduled, held to date, "
        "released to date and still outstanding. 'Released' means the "
        "contractual release date has been reached as of ?as_of (default: "
        "today); the module records no separate cash return, so this is "
        "release-due, not cash returned. Nothing is blended across currencies "
        "or payable / receivable."
    ),
)
async def get_retention_ledger(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    as_of: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> RetentionLedgerResponse:
    """Return the project retention / withholding ledger rollup."""
    await verify_project_access(project_id, user_id, session)

    ledger = await service.get_retention_ledger(project_id, as_of=as_of)

    # Resolve counterparty display names for the per-contact lines in one round
    # trip (totals carry no contact_id, so they need no name).
    names = await _fetch_counterparty_names(session, [g.contact_id for g in ledger.groups])

    return RetentionLedgerResponse(
        project_id=project_id,
        as_of=ledger.as_of,
        groups=[_retention_rollup_to_response(g, names) for g in ledger.groups],
        totals=[_retention_rollup_to_response(t, names) for t in ledger.totals],
    )


async def _fetch_legal_entity_names(session: AsyncSession, entity_ids: Iterable[str | None]) -> dict[str, str]:
    """Resolve legal entity ids to "CODE - Name" in one round trip.

    The legal entities module is optional; without it the report still works
    and simply carries no entity names.
    """
    ids = {eid for eid in entity_ids if eid}
    if not ids:
        return {}
    try:
        from app.modules.legal_entities.models import LegalEntity
    except ImportError:
        return {}
    rows = (await session.execute(select(LegalEntity).where(LegalEntity.id.in_([uuid.UUID(i) for i in ids])))).scalars()
    return {str(e.id): f"{e.code} - {e.name}" for e in rows}


def _ageing_rollup_to_response(
    rollup: Any, names: dict[str, str], entities: dict[str, str], *, with_invoices: bool
) -> AgeingRollupResponse:
    return AgeingRollupResponse(
        legal_entity_id=rollup.legal_entity_id,
        legal_entity_name=entities.get(rollup.legal_entity_id or ""),
        currency_code=rollup.currency_code,
        direction=rollup.direction,
        contact_id=rollup.contact_id,
        counterparty_name=names.get(rollup.contact_id) if rollup.contact_id else None,
        buckets={key: str(value) for key, value in rollup.buckets.items()},
        total_due=str(rollup.total_due),
        credit=str(rollup.credit),
        retention_held=str(rollup.retention_held),
        retention_released=str(rollup.retention_released),
        invoice_count=rollup.invoice_count,
        oldest_days_past_due=rollup.oldest_days_past_due,
        invoices=[
            AgeingInvoiceLine(
                invoice_id=line.invoice_id,
                invoice_number=line.invoice_number,
                project_id=line.project_id,
                invoice_date=line.invoice_date,
                due_date=line.effective_due_date,
                days_past_due=line.days_past_due,
                bucket=line.bucket,
                total=str(line.total),
                paid=str(line.paid),
                due=str(line.due),
                credit=str(line.credit),
                retention_held=str(line.retention_held),
                retention_released=str(line.retention_released),
            )
            for line in rollup.invoices
        ]
        if with_invoices
        else [],
    )


@router.get(
    "/ageing/",
    response_model=AgeingResponse,
    summary="AR / AP ageing per legal entity",
    description=(
        "What is owed to and by each counterparty and how late, as of ?as_of "
        "(default: today), in the buckets current, 1-30, 31-60, 61-90 and over "
        "90 days past due. Holdback is owed but not due and is reported apart. "
        "Scoped to the projects the caller can read; narrow it with project_id, "
        "legal_entity_id and direction (payable = AP, receivable = AR). Nothing "
        "is blended across legal entity, currency or direction."
    ),
)
async def get_ageing(
    session: SessionDep,
    user_id: CurrentUserId,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    direction: str | None = Query(default=None, pattern=r"^(payable|receivable)$"),
    project_id: uuid.UUID | None = Query(default=None),
    legal_entity_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> AgeingResponse:
    """Return the AR / AP ageing of the caller's projects."""
    await _require_project_access(session, project_id, user_id)
    scope = None if project_id is not None else await accessible_project_ids(session, user_id)
    report = await service.get_ageing(
        as_of=as_of,
        direction=direction,
        project_id=project_id,
        project_ids=scope,
        legal_entity_id=legal_entity_id,
    )
    names = await _fetch_counterparty_names(session, [g.contact_id for g in report.groups])
    entities = await _fetch_legal_entity_names(session, [t.legal_entity_id for t in report.totals])
    return AgeingResponse(
        as_of=report.as_of,
        buckets=list(AGEING_BUCKETS),
        groups=[_ageing_rollup_to_response(g, names, entities, with_invoices=True) for g in report.groups],
        totals=[_ageing_rollup_to_response(t, names, entities, with_invoices=False) for t in report.totals],
        drafts_excluded=report.drafts_excluded,
    )


@router.get(
    "/statement-of-account/",
    response_model=AccountStatementResponse,
    summary="Statement of account with one counterparty",
    description=(
        "Every invoice and payment with the counterparty between date_from and date_to, in date order, "
        "with a running balance, the balance brought forward and carried, and the ageing of what is open "
        "at date_to. One currency and one direction (receivable = what they owe us, payable = what we owe "
        "them); optionally one legal entity. Scoped to the projects the caller can read. ?format=csv "
        "returns the lines as CSV."
    ),
)
async def get_account_statement(
    session: SessionDep,
    user_id: CurrentUserId,
    contact_id: str = Query(..., min_length=1, max_length=36),
    currency: str = Query(..., pattern=r"^[A-Za-z]{3}$"),
    direction: str = Query(default="receivable", pattern=r"^(payable|receivable)$"),
    date_from: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    legal_entity_id: uuid.UUID | None = Query(default=None),
    format: str = Query(default="json", pattern=r"^(json|csv)$"),  # noqa: A002 - public query parameter name
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> Any:
    """Return the statement of account, as JSON or CSV."""
    statement = await service.get_account_statement(
        contact_id=contact_id,
        direction=direction,
        currency_code=currency.upper(),
        date_from=date_from,
        date_to=date_to,
        project_ids=await accessible_project_ids(session, user_id),
        legal_entity_id=legal_entity_id,
    )
    names = await _fetch_counterparty_names(session, [contact_id])
    entity_ids = [str(legal_entity_id)] if legal_entity_id else []
    if statement.ageing is not None:
        entity_ids += [t.legal_entity_id for t in statement.ageing.totals if t.legal_entity_id]
    entities = await _fetch_legal_entity_names(session, entity_ids)
    response = AccountStatementResponse(
        contact_id=contact_id,
        counterparty_name=names.get(contact_id),
        direction=direction,
        currency_code=currency.upper(),
        legal_entity_id=str(legal_entity_id) if legal_entity_id else None,
        legal_entity_name=entities.get(str(legal_entity_id)) if legal_entity_id else None,
        date_from=statement.date_from,
        date_to=statement.date_to,
        opening_balance=str(statement.opening_balance),
        closing_balance=str(statement.closing_balance),
        total_charged=str(statement.total_charged),
        total_credited=str(statement.total_credited),
        lines=[
            AccountStatementLineResponse(
                entry_date=line.entry_date,
                kind=line.kind,
                reference=line.reference,
                invoice_id=line.invoice_id,
                project_id=line.project_id,
                charge=str(line.charge),
                credit=str(line.credit),
                balance=str(line.balance),
            )
            for line in statement.lines
        ],
        ageing=[
            _ageing_rollup_to_response(t, names, entities, with_invoices=False)
            for t in (statement.ageing.totals if statement.ageing else [])
        ],
    )
    if format == "json":
        return response
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["date", "type", "reference", "charge", "credit", "balance", "currency"])
    writer.writerow(
        [response.date_from or "", "opening_balance", "", "", "", response.opening_balance, response.currency_code]
    )
    for line in response.lines:
        writer.writerow(
            [line.entry_date, line.kind, line.reference, line.charge, line.credit, line.balance, response.currency_code]
        )
    writer.writerow([response.date_to, "closing_balance", "", "", "", response.closing_balance, response.currency_code])
    who = (response.counterparty_name or contact_id).replace("/", "-")
    return Response(
        content=out.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": attachment_disposition(f"Statement {who} {response.date_to}.csv")},
    )


def _months_after(day: str, months: int) -> str:
    """``day`` moved ``months`` calendar months on, clamped to the end of a shorter month."""
    import calendar
    from datetime import date as _date

    start = _date.fromisoformat(day)
    index = start.month - 1 + months
    year, month = start.year + index // 12, index % 12 + 1
    return _date(year, month, min(start.day, calendar.monthrange(year, month)[1])).isoformat()


def _address_text(party: dict[str, str]) -> str:
    return ", ".join(p for p in (party.get("line1"), party.get("postcode"), party.get("city")) if p)


@router.get(
    "/payee-totals/",
    response_model=PayeeTotalsResponse,
    summary="What a legal entity paid each supplier over a period",
    description=(
        "Payments made by one legal entity to each supplier between date_from and date_to, per currency, "
        "with the supplier's tax number and address, for an annual payee return such as Canada's T5018. "
        "When the entity's country has such a return, it is named with its threshold and due date and "
        "payees below the threshold are marked. Scoped to the projects the caller can read. ?format=csv "
        "returns the rows as CSV."
    ),
)
async def get_payee_totals(
    session: SessionDep,
    user_id: CurrentUserId,
    legal_entity_id: uuid.UUID = Query(...),
    date_from: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    format: str = Query(default="json", pattern=r"^(json|csv)$"),  # noqa: A002 - public query parameter name
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> Any:
    """Return the supplier payment totals, as JSON or CSV."""
    from app.modules.finance.einvoice_parties import buyer_party_from_contact
    from app.modules.finance.payee_totals import payee_return_for

    try:
        from app.modules.legal_entities.models import LegalEntity
    except ImportError:  # pragma: no cover - legal entities is optional for finance
        LegalEntity = None  # noqa: N806
    entity = await session.get(LegalEntity, legal_entity_id) if LegalEntity is not None else None
    if entity is None:
        raise HTTPException(status_code=404, detail="Legal entity not found")
    payee_return = payee_return_for(entity.country_code)
    try:
        rows = await service.get_payee_totals(
            legal_entity_id=legal_entity_id,
            date_from=date_from,
            date_to=date_to,
            project_ids=await accessible_project_ids(session, user_id),
            threshold=Decimal(payee_return["threshold"]) if payee_return else None,
            threshold_currency=payee_return["currency"] if payee_return else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    contact_ids = [r.contact_id for r in rows if r.contact_id]
    contacts = (
        {str(c.id): c for c in (await session.execute(select(Contact).where(Contact.id.in_(contact_ids)))).scalars()}
        if contact_ids
        else {}
    )
    items: list[PayeeTotalResponse] = []
    for row in rows:
        contact = contacts.get(row.contact_id or "")
        party = buyer_party_from_contact(contact) if contact is not None else {}
        items.append(
            PayeeTotalResponse(
                contact_id=row.contact_id,
                payee_name=party.get("name"),
                payee_tax_id=party.get("vat_id"),
                payee_address=_address_text(party) or None,
                payee_country_code=party.get("country_code"),
                currency_code=row.currency_code,
                total=str(row.total),
                paid=str(row.paid.quantize(Decimal("0.01"))),
                refunded=str(row.refunded.quantize(Decimal("0.01"))),
                payment_count=row.payment_count,
                invoice_count=len(row.invoice_ids),
                project_count=len(row.project_ids),
                below_threshold=row.below_threshold,
            )
        )
    reportable = [i for i in items if not i.below_threshold]
    response = PayeeTotalsResponse(
        legal_entity_id=str(entity.id),
        legal_entity_name=f"{entity.code} - {entity.name}",
        legal_entity_tax_id=entity.tax_id,
        country_code=entity.country_code,
        date_from=date_from,
        date_to=date_to,
        payee_return=(
            PayeeReturnInfo(
                form=payee_return["form"],
                name=payee_return["name"],
                threshold=payee_return["threshold"],
                currency=payee_return["currency"],
                reference=payee_return["reference"],
                due_on=_months_after(date_to, int(payee_return["due_months_after_period"])),
                note=payee_return["note"],
            )
            if payee_return
            else None
        ),
        items=items,
        reportable_count=len(reportable),
        missing_tax_id=sum(1 for i in reportable if not i.payee_tax_id),
    )
    if format == "json":
        return response
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(
        ["payee", "tax_id", "address", "country", "currency", "total", "paid", "refunded", "payments", "reportable"]
    )
    for item in items:
        writer.writerow(
            [
                item.payee_name or "",
                item.payee_tax_id or "",
                item.payee_address or "",
                item.payee_country_code or "",
                item.currency_code,
                item.total,
                item.paid,
                item.refunded,
                item.payment_count,
                "no" if item.below_threshold else "yes",
            ]
        )
    form = payee_return["form"] if payee_return else "Payees"
    return Response(
        content=out.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": attachment_disposition(f"{form} {entity.code} {date_from} {date_to}.csv")},
    )


# ── Open items carried over from another system (MUST be before /{invoice_id}) ──


@router.get(
    "/open-items/template/",
    summary="Template for an open items import",
    description="A CSV with the columns an open items import reads and two example rows.",
)
async def get_open_items_template(
    _user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("finance.read")),
) -> Response:
    """Return the open items template as CSV."""
    from app.modules.finance.open_items import template_csv

    return Response(
        content=template_csv().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": attachment_disposition("open_items_template.csv")},
    )


@router.post(
    "/open-items/import/",
    response_model=OpenItemsImportResponse,
    summary="Carry open receivables and payables over from another system",
    description=(
        "Upload a CSV or Excel list of the invoices still open on the cut-over day. Each row becomes a posted "
        "invoice on the project, matched to an existing contact by tax number or name, and what was already "
        "paid on it becomes one opening payment dated the cut-over day. dry_run=true (the default) checks the "
        "file and returns the rows with control totals without writing. The import is all or nothing: while "
        "any row has an error nothing is written. Rows an earlier import carried over are skipped."
    ),
)
async def import_open_items(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    cutover_date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    dry_run: bool = Query(default=True),
    file: UploadFile = File(..., description="Excel (.xlsx) or CSV (.csv) file"),
    _perm: None = Depends(RequirePermission("finance.create")),
    service: FinanceService = Depends(_get_service),
) -> OpenItemsImportResponse:
    """Check, and unless it is a preview import, a file of open items."""
    from datetime import date as _date

    from app.modules.finance.open_items import check_rows, read_table

    await _require_project_access(session, project_id, user_id)
    try:
        cutover = _date.fromisoformat(cutover_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="cutover_date is not a valid date.") from exc
    if cutover > _date.today():
        raise HTTPException(status_code=422, detail="The cut-over date cannot be in the future.")

    filename = (file.filename or "").lower()
    if not filename.endswith((".xlsx", ".csv")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Please upload an Excel (.xlsx) or CSV (.csv) file.",
        )
    content = await read_upload_limited(file, "list", what="File")
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")
    if filename.endswith(".xlsx"):
        try:
            require_signature(content[:SIGNATURE_BYTES_REQUIRED], frozenset({"zip"}), filename=file.filename)
        except FileSignatureMismatch as exc:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc
        reject_if_xlsx_bomb(content)
    try:
        missing, rows = read_table(content, filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Unexpected error reading an open items file: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The file could not be read. Check the format and try again.",
        ) from exc
    if missing:
        return OpenItemsImportResponse(
            project_id=str(project_id), cutover_date=cutover_date, dry_run=dry_run, missing_columns=missing
        )
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No data rows found in file. Check that the header row names the columns.",
        )
    if len(rows) > 5000:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The file has more than 5000 rows. Split it, for example by direction or currency.",
        )
    result = await service.import_open_items(
        project_id=project_id,
        checked=check_rows(rows, cutover_date=cutover_date),
        cutover_date=cutover_date,
        dry_run=dry_run,
        user_id=user_id,
    )
    return OpenItemsImportResponse(**result)


# ── Budgets (MUST be before /{invoice_id}) ──────────────────────────────────


@router.get(
    "/budgets/",
    response_model=BudgetListResponse,
    summary="List budgets",
    description="Retrieve project budget lines with optional filters by project and cost category.",
)
async def list_budgets(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    project_id: uuid.UUID | None = Query(default=None),
    category: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> BudgetListResponse:
    """List project budgets."""
    await _require_project_access(session, project_id, user_id)
    # Scope an unfiltered listing to the caller's accessible projects so a
    # VIEWER does not receive every tenant's budgets (admins -> None -> all).
    scope = None if project_id is not None else await accessible_project_ids(session, user_id)
    items, total = await service.list_budgets(project_id=project_id, project_ids=scope, category=category)
    labels = await service.budget_wbs_labels([b.wbs_id for b in items])
    out = []
    for b in items:
        row = BudgetResponse.model_validate(b)
        row.wbs_label = labels.get(b.wbs_id or "")
        out.append(row)
    return BudgetListResponse(items=out, total=total)


@router.post(
    "/budgets/",
    response_model=BudgetResponse,
    status_code=201,
    summary="Create budget line",
    description="Create a project budget line for a specific WBS element and cost category.",
)
async def create_budget(
    data: BudgetCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.create")),
    service: FinanceService = Depends(_get_service),
) -> BudgetResponse:
    """Create a project budget line."""
    await _require_project_access(session, data.project_id, user_id)
    budget = await service.create_budget(data)
    return BudgetResponse.model_validate(budget)


# ── Budget import (CSV / Excel) ─────────────────────────────────────────────

_BUDGET_COLUMN_ALIASES: dict[str, list[str]] = {
    "wbs_id": [
        "wbs_id",
        "wbs code",
        "wbs",
        "code",
        "wbs_code",
    ],
    "category": [
        "category",
        "cost category",
        "kategorie",
        "type",
    ],
    "original_budget": [
        "original_budget",
        "original budget",
        "original",
        "budget",
        "amount",
    ],
    "notes": [
        "notes",
        "note",
        "remarks",
        "bemerkung",
    ],
}

_ALLOWED_BUDGET_CATEGORIES = {
    "labor",
    "material",
    "equipment",
    "subcontractor",
    "overhead",
    "contingency",
    "other",
}


def _match_budget_column(header: str) -> str | None:
    """Match a header string to a canonical column name using the alias map."""
    normalised = header.strip().lower()
    for canonical, aliases in _BUDGET_COLUMN_ALIASES.items():
        if normalised in aliases:
            return canonical
    return None


def _safe_decimal_str(value: Any, default: str = "0") -> str:
    """Parse a value to a decimal string, returning default on failure."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value).strip()
    if not text:
        return default
    # Handle European-style numbers: "1.234,56" -> "1234.56"
    if "," in text and "." in text:
        last_comma = text.rfind(",")
        last_dot = text.rfind(".")
        if last_comma > last_dot:
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        float(text)  # validate
        return text
    except (ValueError, TypeError):
        return default


def _parse_budget_rows_from_csv(content_bytes: bytes) -> list[dict[str, Any]]:
    """Parse rows from a CSV file for budget import."""
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = content_bytes.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("Unable to decode CSV file -- unsupported encoding")

    sniffer = csv.Sniffer()
    try:
        dialect = sniffer.sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel  # type: ignore[assignment]

    reader = csv.reader(io.StringIO(text), dialect)
    raw_headers = next(reader, None)
    if not raw_headers:
        raise ValueError("CSV file is empty or has no header row")

    column_map: dict[int, str] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _match_budget_column(hdr)
        if canonical:
            column_map[idx] = canonical

    rows: list[dict[str, Any]] = []
    for raw_row in reader:
        row: dict[str, Any] = {}
        for idx, val in enumerate(raw_row):
            canonical = column_map.get(idx)
            if canonical:
                row[canonical] = val.strip() if isinstance(val, str) else val
        if row:
            rows.append(row)

    return rows


def _parse_budget_rows_from_excel(content_bytes: bytes) -> list[dict[str, Any]]:
    """Parse rows from an Excel (.xlsx) file for budget import.

    The header is row 1, or the table's header under a company letterhead
    when the file is one of our own exports (see ``app.core.sheet_header``).
    """
    from openpyxl import load_workbook

    from app.core.sheet_header import locate_header_row

    wb = load_workbook(io.BytesIO(content_bytes), read_only=True, data_only=True)
    ws = wb.active
    if ws is None:
        raise ValueError("Excel file has no worksheets")

    raw_headers, rows_iter = locate_header_row(ws.iter_rows(values_only=True), _match_budget_column)
    if not raw_headers:
        raise ValueError("Excel file is empty or has no header row")

    column_map: dict[int, str] = {}
    for idx, hdr in enumerate(raw_headers):
        if hdr is not None:
            canonical = _match_budget_column(str(hdr))
            if canonical:
                column_map[idx] = canonical

    rows: list[dict[str, Any]] = []
    for raw_row in rows_iter:
        row: dict[str, Any] = {}
        for idx, val in enumerate(raw_row):
            canonical = column_map.get(idx)
            if canonical and val is not None:
                row[canonical] = val
        if row:
            rows.append(row)

    wb.close()
    return rows


@router.post(
    "/budgets/import/file/",
    summary="Import budgets from file",
    description="Upload an Excel (.xlsx) or CSV (.csv) file to bulk-import budget lines. "
    "Column headers are auto-detected using flexible aliases (EN/DE). "
    "Returns a summary with imported, skipped, and error counts per row.",
)
async def import_budgets_file(
    _user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    file: UploadFile = File(..., description="Excel (.xlsx) or CSV (.csv) file"),
    _perm: None = Depends(RequirePermission("finance.create")),
    service: FinanceService = Depends(_get_service),
) -> dict[str, Any]:
    """Import project budgets from an Excel or CSV file upload.

    Expected columns:
    - **WBS Code** -- work breakdown structure code
    - **Category** -- budget category (labor, material, equipment, etc.)
    - **Original Budget** -- original budget amount
    - **Notes** -- optional notes

    Returns:
        Summary with counts of imported, skipped, and error details per row.
    """
    await _require_project_access(session, project_id, _user_id)

    # Validate file type
    filename = (file.filename or "").lower()
    if not filename.endswith((".xlsx", ".csv", ".xls")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Please upload an Excel (.xlsx) or CSV (.csv) file.",
        )

    # Read file content
    content = await read_upload_limited(file, "list", what="File")
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    # R7 (2026-05-24): magic-byte gate. The filename-extension check above
    # is necessary but trivially bypassable - an attacker who renames a
    # PE/ELF/script to ``payload.xlsx`` would pass the extension test and
    # land in the parser. ``require_signature`` rejects anything that
    # isn't a ZIP-container (xlsx/xls OLE) or plain-text/CSV (which has
    # no signature and surfaces as ``None``).
    #
    # CSV genuinely has no magic bytes so it returns ``None`` from
    # ``detect`` - only require the signature check for the spreadsheet
    # branches; plain CSV falls through to the parser as-is.
    fname_low = filename
    if fname_low.endswith((".xlsx", ".xls")):
        head = content[:SIGNATURE_BYTES_REQUIRED]
        try:
            require_signature(
                head,
                # xlsx → ZIP container; legacy .xls → OLE compound document.
                frozenset({"zip", "ole"}),
                filename=file.filename,
            )
        except FileSignatureMismatch as exc:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=str(exc),
            )

    # Zip-bomb guard: reject .xlsx whose uncompressed sheets exceed 50 MB.
    reject_if_xlsx_bomb(content)

    # Parse rows based on file type
    try:
        if filename.endswith(".xlsx") or filename.endswith(".xls"):
            rows = _parse_budget_rows_from_excel(content)
        else:
            rows = _parse_budget_rows_from_csv(content)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to parse file: {exc}",
        )
    except Exception as exc:
        logger.exception("Unexpected error parsing budget import file: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to parse file. Please check the format and try again.",
        )

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No data rows found in file. Check that the header row names the columns.",
        )

    # Convert rows to BudgetCreate objects and import
    imported_count = 0
    skipped = 0
    errors: list[dict[str, Any]] = []

    for row_idx, row in enumerate(rows, start=2):
        try:
            wbs_id = str(row.get("wbs_id", "")).strip() or None

            # Parse category
            category = str(row.get("category", "")).strip().lower() or None
            if category and category not in _ALLOWED_BUDGET_CATEGORIES:
                errors.append(
                    {
                        "row": row_idx,
                        "error": (
                            f"Invalid category: '{category}'. Allowed: {', '.join(sorted(_ALLOWED_BUDGET_CATEGORIES))}"
                        ),
                        "data": {k: str(v)[:100] for k, v in row.items()},
                    }
                )
                continue

            # Parse amount
            original_budget = _safe_decimal_str(row.get("original_budget"))

            # Validate amount is a valid number
            try:
                float(original_budget)
            except (ValueError, TypeError):
                errors.append(
                    {
                        "row": row_idx,
                        "error": f"Invalid budget amount: {row.get('original_budget')}",
                        "data": {k: str(v)[:100] for k, v in row.items()},
                    }
                )
                continue

            # Skip rows with no data
            if not wbs_id and not category and original_budget == "0":
                skipped += 1
                continue

            data = BudgetCreate(
                project_id=project_id,
                wbs_id=wbs_id,
                category=category,
                original_budget=original_budget,
                revised_budget=original_budget,  # default revised = original
            )
            await service.create_budget(data)
            imported_count += 1

        except Exception as exc:
            errors.append(
                {
                    "row": row_idx,
                    "error": str(exc),
                    "data": {k: str(v)[:100] for k, v in row.items()},
                }
            )
            logger.warning("Budget import error at row %d: %s", row_idx, exc)

    logger.info(
        "Budget file import complete: imported=%d, skipped=%d, errors=%d",
        imported_count,
        skipped,
        len(errors),
    )

    return {
        "imported": imported_count,
        "skipped": skipped,
        "errors": errors,
        "total_rows": len(rows),
    }


# ── Export budgets as Excel ──────────────────────────────────────────────────


@router.get(
    "/budgets/export/",
    summary="Export budgets as Excel",
    description="Download budgets for a project as an Excel (.xlsx) file with "
    "original, revised, committed, actual, forecast, and variance columns.",
    response_description="Excel file stream (application/vnd.openxmlformats-officedocument.spreadsheetml.sheet)",
)
async def export_budgets(
    session: SessionDep,
    _user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("finance.read")),
) -> StreamingResponse:
    """Export budgets for a project as Excel file."""
    await _require_project_access(session, project_id, _user_id)

    result = await session.execute(select(ProjectBudget).where(ProjectBudget.project_id == project_id).limit(50000))
    items = result.scalars().all()
    rows = [
        (
            b.wbs_id or "",
            b.category or "",
            b.original_budget,
            b.revised_budget,
            b.committed,
            b.actual,
            b.forecast_final,
        )
        for b in items
    ]

    # Writing the workbook walks every budget line and is pure CPU, so it runs in
    # a worker thread instead of holding up every other request on the event loop.
    output = await asyncio.to_thread(_render_budgets_xlsx, rows)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="budgets_export.xlsx"'},
    )


def _render_budgets_xlsx(rows: list[tuple[Any, ...]]) -> io.BytesIO:
    """Build the budgets workbook from plain row tuples (pure CPU, no DB)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from app.core.xlsx_branding import apply_company_header
    from app.core.xlsx_text import store_strings_as_text

    wb = Workbook()
    ws = wb.active
    ws.title = "Budgets"

    headers = [
        "WBS",
        "Category",
        "Original",
        "Revised",
        "Committed",
        "Actual",
        "Forecast",
        "Variance",
    ]
    for i, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=i, value=h)
        cell.font = Font(bold=True)

    for row_idx, (wbs, category, raw_orig, raw_rev, raw_comm, raw_act, raw_fc) in enumerate(rows, 2):
        ws.cell(row=row_idx, column=1, value=wbs)
        ws.cell(row=row_idx, column=2, value=category)
        # BUG-069: use Decimal (not float) so large construction-budget values
        # (e.g. 123456789.99) don't suffer IEEE-754 rounding when Excel reads
        # them back - openpyxl stores Decimal natively as a NUMERIC cell.
        from decimal import Decimal as _Dec
        from decimal import InvalidOperation as _IOp

        def _bd(raw: Any) -> _Dec:
            if raw is None or raw == "":
                return _Dec("0")
            try:
                d = _Dec(str(raw).strip())
            except (_IOp, ValueError, TypeError):
                return _Dec("0")
            return d if d.is_finite() else _Dec("0")

        original = _bd(raw_orig)
        revised = _bd(raw_rev)
        committed = _bd(raw_comm)
        actual = _bd(raw_act)
        forecast = _bd(raw_fc)
        # The same rule the table on screen uses. A workbook that disagreed
        # with the page it was exported from would be the more expensive of
        # the two, because it travels.
        variance = budget_variance(
            revised_budget=revised,
            forecast_final=forecast,
            committed=committed,
            actual=actual,
        )

        ws.cell(row=row_idx, column=3, value=original)
        ws.cell(row=row_idx, column=4, value=revised)
        ws.cell(row=row_idx, column=5, value=committed)
        ws.cell(row=row_idx, column=6, value=actual)
        ws.cell(row=row_idx, column=7, value=forecast)
        ws.cell(row=row_idx, column=8, value=variance)

    # Company letterhead above the table; a no-op without a company profile.
    store_strings_as_text(ws)
    apply_company_header(ws, title=ws.title)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


@router.patch(
    "/budgets/{budget_id}",
    response_model=BudgetResponse,
    summary="Update budget line",
    description="Partially update a budget line. Only provided fields are modified.",
)
async def update_budget(
    budget_id: uuid.UUID,
    data: BudgetUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.update")),
    service: FinanceService = Depends(_get_service),
) -> BudgetResponse:
    """Update a budget line."""
    await _require_budget_access(session, budget_id, user_id)
    budget = await service.update_budget(budget_id, data)
    return BudgetResponse.model_validate(budget)


# ── EVM (MUST be before /{invoice_id}) ──────────────────────────────────────


@router.get(
    "/evm/",
    response_model=EVMListResponse,
    summary="List EVM snapshots",
    description="List Earned Value Management snapshots for a project. "
    "Each snapshot captures PV, EV, AC, SPI, CPI, and EAC at a point in time.",
)
async def list_evm_snapshots(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    project_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> EVMListResponse:
    """List EVM snapshots for a project."""
    await _require_project_access(session, project_id, user_id)
    # Scope an unfiltered listing to the caller's accessible projects so a
    # VIEWER does not receive every tenant's snapshots (admins -> None -> all).
    scope = None if project_id is not None else await accessible_project_ids(session, user_id)
    items, total = await service.list_evm_snapshots(project_id=project_id, project_ids=scope)
    return EVMListResponse(
        items=[EVMSnapshotResponse.model_validate(s) for s in items],
        total=total,
    )


@router.post(
    "/evm/snapshot/",
    response_model=EVMSnapshotResponse,
    status_code=201,
    summary="Create EVM snapshot",
    description="Capture a new Earned Value Management snapshot for a project. "
    "Records planned value (PV), earned value (EV), actual cost (AC), and derived indices.",
)
async def create_evm_snapshot(
    data: EVMSnapshotCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.create")),
    service: FinanceService = Depends(_get_service),
) -> EVMSnapshotResponse:
    """Create an EVM snapshot."""
    await _require_project_access(session, data.project_id, user_id)
    snapshot = await service.create_evm_snapshot(data)
    return EVMSnapshotResponse.model_validate(snapshot)


# ── Finance Dashboard ─────────────────────────────────────────────────────────


@router.get(
    "/dashboard/",
    summary="Get finance dashboard",
    description="Aggregated finance KPIs: payable, receivable, overdue totals, "
    "budget utilisation, cash flow overview, and budget warning level "
    "(normal / caution at 80%+ / critical at 95%+). "
    "Optionally scope to a single project via project_id query parameter.",
)
async def finance_dashboard(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    project_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> dict:
    """Aggregated finance KPIs: payable, receivable, overdue, budget, cash flow.

    Optionally scope to a single project via ``project_id`` query parameter.
    Returns budget warning level ("normal", "caution" at 80%+, "critical" at 95%+).
    """
    await _require_project_access(session, project_id, user_id)
    # Without an explicit project, aggregate only the caller's accessible
    # projects so a VIEWER's portfolio KPIs never sum across every tenant
    # (admins -> None -> full instance rollup).
    scope = None if project_id is not None else await accessible_project_ids(session, user_id)
    return await service.get_dashboard(project_id=project_id, project_ids=scope)


# ── ERP / accounting connectors (TOP-30 #4) ─────────────────────────────────
# Fixed-path block: declared BEFORE the parametric /{invoice_id} route so the
# /connectors/... segments are never parsed as an invoice UUID. Within the
# block, the literal /connectors/types/ and /connectors/logs/{log_id}/ routes
# come before /connectors/{config_id}/ for the same reason.


def _get_connector_service(session: SessionDep) -> ConnectorService:
    return ConnectorService(session)


@router.get(
    "/connectors/types/",
    response_model=list[ConnectorTypeInfo],
    summary="List available connector types",
    description="Catalogue of registered ERP / accounting connector types and their config fields.",
)
async def list_connector_types(
    markets: ActiveMarkets,
    _perm: None = Depends(RequirePermission("finance.connector.read")),
) -> list[ConnectorTypeInfo]:
    """Return the connector-type catalogue for the UI form builder (pack types only where active)."""
    return [ConnectorTypeInfo(**entry) for entry in connector_registry.list_types(markets)]


@router.get(
    "/connectors/",
    response_model=ConnectorConfigListResponse,
    summary="List connectors",
    description="List configured connectors, optionally scoped to a project (also includes global connectors).",
)
async def list_connectors(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    project_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.connector.read")),
    service: ConnectorService = Depends(_get_connector_service),
) -> ConnectorConfigListResponse:
    """List connector configs for a project."""
    await _require_project_access(session, project_id, user_id)
    items = await service.list_configs(project_id=project_id)
    return ConnectorConfigListResponse(
        items=[ConnectorConfigResponse.from_model(c) for c in items],
        total=len(items),
    )


@router.post(
    "/connectors/",
    response_model=ConnectorConfigResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create connector",
    description="Create a connector config. Credentials are encrypted at rest and never returned. MANAGER-only.",
)
async def create_connector(
    data: ConnectorConfigCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.connector.manage")),
    service: ConnectorService = Depends(_get_connector_service),
) -> ConnectorConfigResponse:
    """Create a connector configuration."""
    await _require_project_access(session, data.project_id, user_id)
    config = await service.create_config(data, actor_id=str(user_id) if user_id else None)
    return ConnectorConfigResponse.from_model(config)


@router.get(
    "/connectors/logs/{log_id}/",
    response_model=SyncLogResponse,
    summary="Get a sync-log entry",
    description="Retrieve a single connector sync-log entry by id.",
)
async def get_connector_log(
    log_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("finance.connector.read")),
    service: ConnectorService = Depends(_get_connector_service),
) -> SyncLogResponse:
    """Get a single sync-log entry."""
    log = await service.get_log(log_id)
    if log is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sync log not found")
    await _require_project_access(session, log.project_id, user_id)
    return SyncLogResponse.from_model(log)


@router.get(
    "/connectors/{config_id}/",
    response_model=ConnectorConfigResponse,
    summary="Get connector",
    description="Retrieve a single connector config by id.",
)
async def get_connector(
    config_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("finance.connector.read")),
    service: ConnectorService = Depends(_get_connector_service),
) -> ConnectorConfigResponse:
    """Get a single connector config."""
    config = await service.get_config_or_404(config_id)
    await _require_project_access(session, config.project_id, user_id)
    return ConnectorConfigResponse.from_model(config)


@router.patch(
    "/connectors/{config_id}/",
    response_model=ConnectorConfigResponse,
    summary="Update connector",
    description="Update a connector config. An absent or null credentials field leaves the stored secret unchanged. MANAGER-only.",
)
async def update_connector(
    config_id: uuid.UUID,
    data: ConnectorConfigUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.connector.manage")),
    service: ConnectorService = Depends(_get_connector_service),
) -> ConnectorConfigResponse:
    """Update a connector configuration."""
    config = await service.get_config_or_404(config_id)
    await _require_project_access(session, config.project_id, user_id)
    config = await service.update_config(config_id, data)
    return ConnectorConfigResponse.from_model(config)


@router.delete(
    "/connectors/{config_id}/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete connector",
    description="Delete a connector config and its sync history. MANAGER-only.",
)
async def delete_connector(
    config_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.connector.manage")),
    service: ConnectorService = Depends(_get_connector_service),
) -> None:
    """Delete a connector configuration."""
    config = await service.get_config_or_404(config_id)
    await _require_project_access(session, config.project_id, user_id)
    await service.delete_config(config_id)


@router.post(
    "/connectors/{config_id}/validate/",
    response_model=ValidateResponse,
    summary="Validate connector config",
    description="Run the connector's config validation and return any problems. No side effects.",
)
async def validate_connector(
    config_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("finance.connector.read")),
    service: ConnectorService = Depends(_get_connector_service),
) -> ValidateResponse:
    """Validate a connector config without running a sync."""
    config = await service.get_config_or_404(config_id)
    await _require_project_access(session, config.project_id, user_id)
    problems = await service.validate_config(config_id)
    return ValidateResponse(ok=not problems, problems=problems)


@router.post(
    "/connectors/{config_id}/sync/",
    response_model=SyncLogResponse,
    summary="Run a connector sync",
    description="Run a push and/or pull. dry_run=true previews with no side effects. "
    "A live run (dry_run=false) mutates external files and may write ledger rows. MANAGER-only.",
)
async def sync_connector(
    config_id: uuid.UUID,
    body: SyncTriggerRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.connector.sync")),
    service: ConnectorService = Depends(_get_connector_service),
) -> SyncLogResponse:
    """Trigger a connector sync (manual)."""
    config = await service.get_config_or_404(config_id)
    await _require_project_access(session, config.project_id, user_id)
    # Rate-limit live syncs the same way as approve/pay; dry runs are cheap.
    if not body.dry_run:
        allowed, _ = approval_limiter.is_allowed(str(user_id))
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many sync requests in a short time. Please wait a moment.",
            )
    log = await service.run_sync(
        config_id,
        direction=body.direction,
        dry_run=body.dry_run,
        actor_id=str(user_id) if user_id else None,
        trigger="manual",
    )
    return SyncLogResponse.from_model(log)


@router.get(
    "/connectors/{config_id}/logs/",
    response_model=SyncLogListResponse,
    summary="List sync history",
    description="List sync-log entries for a connector, newest first.",
)
async def list_connector_logs(
    config_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    _perm: None = Depends(RequirePermission("finance.connector.read")),
    service: ConnectorService = Depends(_get_connector_service),
) -> SyncLogListResponse:
    """List a connector's sync history."""
    config = await service.get_config_or_404(config_id)
    await _require_project_access(session, config.project_id, user_id)
    items, total = await service.list_logs(config_id=config_id, limit=limit, offset=offset)
    return SyncLogListResponse(items=[SyncLogResponse.from_model(x) for x in items], total=total)


# ── Invoice by ID (parametric routes LAST) ──────────────────────────────────
#
# ``:uuid`` and not a bare ``{invoice_id}``: the GAAP and inbox sub-routers are
# included at the bottom of this file, after these routes, so a bare parameter
# took ``GET /finance/inbox`` and answered 422 ("inbox" is not a UUID) instead
# of the inbox list. The convertor only matches a UUID, so a static path under
# /finance falls through to the router that declares it.


@router.get(
    "/{invoice_id:uuid}",
    response_model=InvoiceResponse,
    summary="Get invoice",
    description="Retrieve a single invoice by its UUID, including line items and payment history.",
)
async def get_invoice(
    invoice_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("finance.read")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceResponse:
    """Get a single invoice by ID."""
    await _require_invoice_access(session, invoice_id, user_id)
    invoice = await service.get_invoice(invoice_id)
    names = await _fetch_counterparty_names(session, [invoice.contact_id])
    await _add_people_names(session, names, [invoice])
    return _invoice_to_response(invoice, names)


#: Statuses a PATCH may only set with the permission of the matching route.
_INVOICE_STATUS_PERMISSIONS = {"approved": "finance.approve", "paid": "finance.pay"}


@router.patch(
    "/{invoice_id:uuid}",
    response_model=InvoiceResponse,
    summary="Update invoice",
    description="Partially update an invoice. Only provided fields are modified.",
)
async def update_invoice(
    invoice_id: uuid.UUID,
    data: InvoiceUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.update")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceResponse:
    """Update an invoice.

    A patch that moves the invoice to ``approved`` or ``paid`` needs the same
    permission as the dedicated approve and pay routes.
    """
    await _require_invoice_access(session, invoice_id, user_id)
    target_perm = _INVOICE_STATUS_PERMISSIONS.get(data.status or "")
    if target_perm is not None and (await service.get_invoice(invoice_id)).status != data.status:
        await RequirePermission(target_perm)(payload)
    invoice = await service.update_invoice(invoice_id, data, actor_id=str(user_id) if user_id else None)
    names = await _fetch_counterparty_names(session, [invoice.contact_id])
    await _add_people_names(session, names, [invoice])
    return _invoice_to_response(invoice, names)


@router.post(
    "/{invoice_id}/approve/",
    response_model=InvoiceResponse,
    summary="Approve invoice",
    description="Transition an invoice to 'approved' status. "
    "Only invoices in 'draft' or 'pending' status can be approved. "
    "MANAGER-only - invoice approval is the financial-commitment gate.",
)
async def approve_invoice(
    invoice_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    data: InvoiceApproveInput | None = None,
    _perm: None = Depends(RequirePermission("finance.approve")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceResponse:
    """Approve an invoice.

    R7 (2026-05-24): pinned to ``finance.approve`` (MANAGER+).
    Previously this route used ``finance.update`` (EDITOR), which let
    any estimator commit a payable to the project.
    """
    allowed, _ = approval_limiter.is_allowed(str(user_id))
    if not allowed:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Rate limit exceeded. Try again later.")
    await _require_invoice_access(session, invoice_id, user_id)
    invoice = await service.approve_invoice(
        invoice_id,
        actor_id=str(user_id) if user_id else None,
        override_reason=data.override_reason if data else None,
    )
    names = await _fetch_counterparty_names(session, [invoice.contact_id])
    await _add_people_names(session, names, [invoice])
    return _invoice_to_response(invoice, names)


@router.post(
    "/{invoice_id}/pay/",
    response_model=InvoiceResponse,
    summary="Mark invoice as paid",
    description="Transition an invoice to 'paid' status. Records the payment date. "
    "MANAGER-only - marking an invoice paid is a binding ledger action. "
    "Idempotent: a second call against an already-paid invoice returns 400, "
    "not a duplicate ledger write.",
)
async def pay_invoice(
    invoice_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("finance.pay")),
    service: FinanceService = Depends(_get_service),
) -> InvoiceResponse:
    """Mark invoice as paid.

    R7 (2026-05-24): pinned to ``finance.pay`` (MANAGER+). The FSM
    allowlist (``_INVOICE_STATUS_TRANSITIONS``) ensures a second click
    against an already-paid invoice cannot re-trigger budget-actual
    recompute - it 400s on the disallowed ``paid -> paid`` transition
    (idempotency by allowlist).
    """
    allowed, _ = approval_limiter.is_allowed(str(user_id))
    if not allowed:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Rate limit exceeded. Try again later.")
    await _require_invoice_access(session, invoice_id, user_id)
    invoice = await service.pay_invoice(
        invoice_id,
        actor_id=str(user_id) if user_id else None,
    )
    names = await _fetch_counterparty_names(session, [invoice.contact_id])
    await _add_people_names(session, names, [invoice])
    return _invoice_to_response(invoice, names)


# ── GAAP general ledger + financial reporting (task #77) ────────────────────
#
# Mounted under ``/gaap`` so the static segment never collides with the
# parametric ``/{invoice_id}`` route above. Endpoints:
#   GET    /gaap/accounts                  - list chart of accounts
#   POST   /gaap/accounts                  - create an account (MANAGER)
#   POST   /gaap/accounts/seed-defaults    - seed the default chart (MANAGER)
#   PATCH  /gaap/accounts/{id}             - update an account (MANAGER)
#   POST   /gaap/journal-entries           - post a balanced journal (MANAGER)
#   GET    /gaap/trial-balance             - trial balance (debits == credits)
#   GET    /gaap/statements/income         - income statement (P&L)
#   GET    /gaap/statements/balance-sheet  - balance sheet (A = L + E)
#   GET    /gaap/statements/cash-flow      - direct-method cash flow

gaap_router = APIRouter(prefix="/gaap", tags=["finance-gaap"])


def _ledger_entry_to_response(row: Any) -> LedgerEntryResponse:
    return LedgerEntryResponse.model_validate(row)


@gaap_router.get(
    "/accounts",
    response_model=LedgerAccountListResponse,
    summary="List chart of accounts",
    description="List chart-of-accounts rows for a scope. With a project_id the shared "
    "workspace chart is unioned with the project's own accounts.",
)
async def list_ledger_accounts(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID | None = Query(default=None),
    account_type: str | None = Query(default=None),
    active_only: bool = Query(default=False),
    _perm: None = Depends(RequirePermission("finance.gl.read")),
    service: FinanceService = Depends(_get_service),
) -> LedgerAccountListResponse:
    """List chart-of-accounts rows."""
    # project_id=None with include_workspace=True returns the company-wide
    # workspace chart unioned with every project's accounts, so this is the
    # consolidated GL view: admin-gate the None scope exactly like the GL
    # statements (a project_id falls through to the normal per-project check).
    await _require_gl_consolidated_scope(session, project_id, user_id)
    items, total = await service.list_accounts(
        project_id=project_id,
        account_type=account_type,
        active_only=active_only,
    )
    return LedgerAccountListResponse(
        items=[LedgerAccountResponse.model_validate(a) for a in items],
        total=total,
    )


@gaap_router.post(
    "/accounts",
    response_model=LedgerAccountResponse,
    status_code=201,
    summary="Create a ledger account",
    description="Create a chart-of-accounts account. normal_balance is derived from "
    "account_type when omitted. MANAGER-only - the chart shapes every statement.",
)
async def create_ledger_account(
    data: LedgerAccountCreate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("finance.gl.manage_accounts")),
    service: FinanceService = Depends(_get_service),
) -> LedgerAccountResponse:
    """Create a chart-of-accounts account."""
    # A null project_id writes a workspace-level (company-wide) chart account,
    # so gate that path to admins like the consolidated GL; a project_id falls
    # through to the normal per-project owner check.
    await _require_gl_consolidated_scope(session, data.project_id, user_id)
    account = await service.create_account(data)
    return LedgerAccountResponse.model_validate(account)


@gaap_router.post(
    "/accounts/seed-defaults",
    response_model=LedgerAccountListResponse,
    summary="Seed the default construction chart of accounts",
    description="Idempotently seed the default chart into a scope (workspace when no project_id). MANAGER-only.",
)
async def seed_default_chart(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.gl.manage_accounts")),
    service: FinanceService = Depends(_get_service),
) -> LedgerAccountListResponse:
    """Seed the default chart of accounts."""
    # A null project_id seeds the workspace-level (company-wide) chart, so gate
    # that path to admins like the consolidated GL; a project_id falls through
    # to the normal per-project owner check.
    await _require_gl_consolidated_scope(session, project_id, user_id)
    accounts = await service.seed_default_chart(project_id=project_id)
    return LedgerAccountListResponse(
        items=[LedgerAccountResponse.model_validate(a) for a in accounts],
        total=len(accounts),
    )


@gaap_router.patch(
    "/accounts/{account_id}",
    response_model=LedgerAccountResponse,
    summary="Update a ledger account",
    description="Patch descriptive fields on a chart-of-accounts account. Code and type are immutable. MANAGER-only.",
)
async def update_ledger_account(
    account_id: uuid.UUID,
    data: LedgerAccountUpdate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("finance.gl.manage_accounts")),
    service: FinanceService = Depends(_get_service),
) -> LedgerAccountResponse:
    """Update a chart-of-accounts account."""
    account = await service.get_account(account_id)
    # A workspace-level (company-wide) account has project_id=None, where the
    # per-project owner check no-ops. Gate that path to admins like the create
    # and seed endpoints (and the consolidated GL); a project-scoped account
    # falls through to the normal per-project owner check.
    await _require_gl_consolidated_scope(session, account.project_id, user_id)
    updated = await service.update_account(account_id, data)
    return LedgerAccountResponse.model_validate(updated)


@gaap_router.post(
    "/journal-entries",
    response_model=JournalEntryResponse,
    status_code=201,
    summary="Post a balanced journal entry",
    description="Post a balanced double-entry journal of two or more lines. The service "
    "rejects an unbalanced entry, a blended-currency entry, and posting to an "
    "unknown account. MANAGER-only - a binding ledger write.",
)
async def post_journal_entry(
    data: JournalEntryCreate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("finance.gl.post_journal")),
    service: FinanceService = Depends(_get_service),
) -> JournalEntryResponse:
    """Post a balanced journal entry."""
    await _require_project_access(session, data.project_id, user_id)
    rows, total_debits, total_credits = await service.post_journal_entry(data)
    return JournalEntryResponse(
        transaction_ref=data.transaction_ref,
        lines=[_ledger_entry_to_response(r) for r in rows],
        total_debits=format(total_debits, "f"),
        total_credits=format(total_credits, "f"),
    )


@gaap_router.post(
    "/journal-entries/{transaction_ref}/reverse",
    response_model=LedgerTransactionResponse,
    status_code=201,
    summary="Reverse a posted journal transaction",
    description="Append a corrective reversal pair (accounts swapped, same magnitude) "
    "for a posted transaction. Idempotent: a transaction is reversible exactly "
    "once, so a repeat call returns the existing reversal rather than over-correcting "
    "the account. MANAGER-only - a binding ledger write.",
)
async def reverse_journal_entry(
    transaction_ref: str,
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(..., description="Project that owns the transaction being reversed."),
    description: str | None = Query(default=None, max_length=2000),
    _perm: None = Depends(RequirePermission("finance.gl.post_journal")),
    service: FinanceService = Depends(_get_service),
) -> LedgerTransactionResponse:
    """Reverse a posted ledger transaction by its reference."""
    await _require_project_access(session, project_id, user_id)
    rev_debit, rev_credit = await service.reverse_ledger_transaction(
        transaction_ref,
        project_id=project_id,
        description=description,
        created_by=user_id,
    )
    return LedgerTransactionResponse(
        debit=_ledger_entry_to_response(rev_debit),
        credit=_ledger_entry_to_response(rev_credit),
    )


@gaap_router.get(
    "/trial-balance",
    response_model=TrialBalanceResponse,
    summary="Trial balance",
    description="Per-account debit/credit totals and signed balance, with the grand "
    "debit == credit tie-out check, for a scope and period.",
)
async def get_trial_balance(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID | None = Query(default=None),
    currency_code: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.gl.read")),
    service: FinanceService = Depends(_get_service),
) -> TrialBalanceResponse:
    """Compute the trial balance."""
    await _require_gl_consolidated_scope(session, project_id, user_id)
    tb = await service.trial_balance(
        project_id=project_id,
        currency_code=currency_code,
        date_from=date_from,
        date_to=date_to,
    )
    return TrialBalanceResponse(
        currency=tb.currency,
        as_of=date_to,
        date_from=date_from,
        rows=[
            TrialBalanceRow(
                account_code=r.code,
                name=r.name,
                account_type=r.account_type.value,
                normal_balance=r.normal_balance.value,
                debit_total=format(r.debit_total, "f"),
                credit_total=format(r.credit_total, "f"),
                balance=format(r.signed_balance, "f"),
            )
            for r in tb.accounts
        ],
        total_debits=format(tb.total_debits, "f"),
        total_credits=format(tb.total_credits, "f"),
        is_balanced=tb.is_balanced,
        out_of_balance=format(tb.out_of_balance, "f"),
    )


def _statement_lines(lines: Any) -> list[StatementLineResponse]:
    return [
        StatementLineResponse(
            code=line.code,
            name=line.name,
            amount=format(line.amount, "f"),
            account_type=line.account_type,
            section=line.section,
        )
        for line in lines
    ]


@gaap_router.get(
    "/statements/income",
    response_model=IncomeStatementResponse,
    summary="Income statement (P&L)",
    description="Revenue minus expenses over a period, derived from the ledger.",
)
async def get_income_statement(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID | None = Query(default=None),
    currency_code: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.gl.read")),
    service: FinanceService = Depends(_get_service),
) -> IncomeStatementResponse:
    """Derive the income statement."""
    await _require_gl_consolidated_scope(session, project_id, user_id)
    inc = await service.income_statement(
        project_id=project_id,
        currency_code=currency_code,
        date_from=date_from,
        date_to=date_to,
    )
    return IncomeStatementResponse(
        currency=inc.currency,
        date_from=date_from,
        date_to=date_to,
        revenue_lines=_statement_lines(inc.revenue_lines),
        expense_lines=_statement_lines(inc.expense_lines),
        total_revenue=format(inc.total_revenue, "f"),
        total_expenses=format(inc.total_expenses, "f"),
        net_income=format(inc.net_income, "f"),
    )


@gaap_router.get(
    "/statements/balance-sheet",
    response_model=BalanceSheetResponse,
    summary="Balance sheet",
    description="Assets, liabilities and equity as of a date, with the assets = "
    "liabilities + equity tie-out check. Period net income is folded into "
    "equity as retained earnings so a live (pre-close) ledger still balances.",
)
async def get_balance_sheet(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID | None = Query(default=None),
    currency_code: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.gl.read")),
    service: FinanceService = Depends(_get_service),
) -> BalanceSheetResponse:
    """Derive the balance sheet."""
    await _require_gl_consolidated_scope(session, project_id, user_id)
    bs = await service.balance_sheet(
        project_id=project_id,
        currency_code=currency_code,
        as_of=as_of,
    )
    return BalanceSheetResponse(
        currency=bs.currency,
        as_of=as_of,
        asset_lines=_statement_lines(bs.asset_lines),
        liability_lines=_statement_lines(bs.liability_lines),
        equity_lines=_statement_lines(bs.equity_lines),
        total_assets=format(bs.total_assets, "f"),
        total_liabilities=format(bs.total_liabilities, "f"),
        total_equity=format(bs.total_equity, "f"),
        liabilities_plus_equity=format(bs.liabilities_plus_equity, "f"),
        is_balanced=bs.is_balanced,
        out_of_balance=format(bs.out_of_balance, "f"),
    )


@gaap_router.get(
    "/statements/cash-flow",
    response_model=CashFlowResponse,
    summary="Cash flow statement (direct method)",
    description="Direct-method cash flow derived from movements on cash accounts, "
    "classified into operating / investing / financing by their counter-account. "
    "See the design doc for the honest scope of this derivation.",
)
async def get_cash_flow(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID | None = Query(default=None),
    currency_code: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("finance.gl.read")),
    service: FinanceService = Depends(_get_service),
) -> CashFlowResponse:
    """Derive the direct-method cash flow statement."""
    await _require_gl_consolidated_scope(session, project_id, user_id)
    cf = await service.cash_flow(
        project_id=project_id,
        currency_code=currency_code,
        date_from=date_from,
        date_to=date_to,
    )
    return CashFlowResponse(
        currency=cf.currency,
        date_from=date_from,
        date_to=date_to,
        method="direct",
        operating=format(cf.operating, "f"),
        investing=format(cf.investing, "f"),
        financing=format(cf.financing, "f"),
        opening_cash=format(cf.opening_cash, "f"),
        net_change=format(cf.net_change, "f"),
        closing_cash=format(cf.closing_cash, "f"),
        ties_out=cf.ties_out,
    )


# Mount the GAAP sub-router onto the module router so the loader picks it up.
router.include_router(gaap_router)


# Mount the invoice-approval DMS sub-router. Imported at the bottom on purpose:
# invoice_capture_router imports `_require_project_access` from this module, so
# the import must happen after that helper (and `router`) are defined to avoid a
# circular import at module load.
from app.modules.finance.invoice_capture_router import capture_router  # noqa: E402

router.include_router(capture_router)

# Mount the payment run sub-router, at the bottom for the same reason: it
# imports the counterparty and legal entity name helpers from this module.
from app.modules.finance.payment_run_router import payment_run_router  # noqa: E402

router.include_router(payment_run_router)

from app.modules.finance.booking_router import booking_router  # noqa: E402

router.include_router(booking_router)
