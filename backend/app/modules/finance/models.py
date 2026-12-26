# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Finance ORM models.

Tables:
    oe_finance_invoice       - payable/receivable invoices
    oe_finance_invoice_item  - invoice line items
    oe_finance_payment       - payments against invoices
    oe_finance_budget        - project budgets by WBS/category
    oe_finance_evm_snapshot  - Earned Value Management snapshots
    oe_finance_payment_run   - batches of payable invoices (payment_run_models)
"""

import uuid
from decimal import Decimal

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db_types import MoneyType
from app.database import GUID, Base


class Invoice(Base):
    """A payable or receivable invoice linked to a project."""

    __tablename__ = "oe_finance_invoice"
    __table_args__ = (
        Index("ix_invoice_project_direction", "project_id", "invoice_direction"),
        Index("ix_invoice_project_status", "project_id", "status"),
        # Gap E: fast idempotent "did this claim already spawn an invoice?" lookup.
        Index("ix_invoice_source_claim", "source_claim_id"),
        # "What has been invoiced against this order?" - the PO view and the
        # invoice-to-order match both ask it per order.
        Index("ix_invoice_purchase_order", "purchase_order_id"),
        Index("ix_invoice_subcontract_agreement", "subcontract_agreement_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    invoice_direction: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    # Gap E (Wave 6): when a receivable invoice is auto-created from a certified
    # progress claim, this column records the originating claim so the creation
    # is idempotent (a second ``contracts.claim.certified`` for the same claim
    # finds the existing row instead of writing a duplicate) and the UI can link
    # the invoice straight back to its claim. Plain GUID (no cross-module FK):
    # the claim lives in another module and may be deleted while the AR invoice
    # and its payment history survive. NULL on every non-claim invoice.
    source_claim_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    # The procurement purchase order a supplier invoice bills against. Optional:
    # plenty of payables have no order behind them. Plain GUID with no
    # cross-module FK, the same as ``source_claim_id``: procurement is an
    # optional module, and an order may be removed while the invoice and its
    # payments survive. Invoices raised by ``POST /procurement/{id}/create-invoice/``
    # before this column existed carry the link only as ``metadata_["po_id"]``;
    # every reader matches on this column OR that stamp (see
    # ``invoice_po_link``), because a running install gains the column on boot
    # without a backfill.
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    # The subcontract agreement a subcontractor's invoice bills against, the
    # other kind of commitment beside an order. Plain GUID, no cross-module FK,
    # for the same reasons as ``purchase_order_id``. An invoice names one
    # commitment or none. Payables raised from a payment application carry the
    # link as ``metadata_["agreement_id"]`` too (see ``finance.commitment``).
    subcontract_agreement_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    invoice_number: Mapped[str] = mapped_column(String(50), nullable=False)
    invoice_date: Mapped[str] = mapped_column(String(40), nullable=False)
    due_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # When we plan to pay, as opposed to ``due_date``, the date the terms make
    # it payable. Payment runs and the cash-flow forecast read this first.
    scheduled_payment_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Who sent the invoice for approval (usually the engineer who coded it) and
    # who approved it, with when. ISO-8601 timestamps, like the change orders.
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    submitted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    approved_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Set once, when a booking export first carries the approved invoice to accounting.
    released_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    released_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    released_export_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    # Phase 2e: money columns back to NUMERIC on PG while staying VARCHAR
    # on SQLite for dev-DB compatibility. Python always sees ``Decimal``.
    amount_subtotal: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    tax_amount: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    # Two or more named sales taxes, each with its amount; empty when the tax is the VAT of the lines.
    tax_components: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    retention_amount: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    amount_total: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    tax_config_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="draft", index=True)
    payment_terms_days: Mapped[str | None] = mapped_column(String(10), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What the invoice bills for: material | equipment | subcontractor | other.
    # NULL until someone classifies it.
    category: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    # Scanned copies of the supplier's document: ids of documents-module rows
    # (a JSON array, no foreign key, like the other cross-module attachments).
    document_ids: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON,
        nullable=False,
        default=list,
        server_default="[]",
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    # Relationships
    line_items: Mapped[list["InvoiceLineItem"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<Invoice {self.invoice_number} ({self.status})>"


class InvoiceLineItem(Base):
    """A single line item within an invoice."""

    __tablename__ = "oe_finance_invoice_item"
    __table_args__ = (Index("ix_finance_invoice_item_po_line", "po_line_id"),)

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_finance_invoice.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    # Quantity / rate / amount: wider scale so quantities like 1.234567
    # don't round-trip as "1.23". The PG type becomes NUMERIC(18, 6).
    quantity: Mapped[Decimal] = mapped_column(MoneyType(scale=6), nullable=False, default=Decimal("1"))
    unit: Mapped[str | None] = mapped_column(String(20), nullable=True)
    unit_rate: Mapped[Decimal] = mapped_column(MoneyType(scale=6), nullable=False, default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    wbs_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    cost_category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # EN 16931 per-line VAT (BT-152 rate, BT-151 category). An invoice may mix
    # rates, for example standard-rated works beside a reverse-charged
    # subcontract, and only the line knows which applies to it. NULL means the
    # line predates this and the exporter falls back to the invoice-level rate.
    vat_rate: Mapped[Decimal | None] = mapped_column(MoneyType(scale=4), nullable=True)
    vat_category: Mapped[str | None] = mapped_column(String(4), nullable=True)
    # Gap B (Wave 6): optional link to a costmodel.CostLine so an invoice line
    # can post its paid actual straight onto the right cost-spine row. Plain
    # GUID (no cross-module FK) - the cost line may be deleted while the
    # invoice and its posting history survive. NULL on legacy / unlinked lines.
    cost_line_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    # Plain GUID - the contract schedule line (oe_contracts_contract_line) this
    # invoice line bills. The line inherits that schedule line's cost line, and
    # its split when it has one, so a supplier's bill lands where the contract
    # was costed without anyone re-coding it.
    contract_line_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    # The purchase order line this supplier invoice line bills.
    po_line_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    # The chart account this line is booked to; NULL means nobody has chosen one yet.
    ledger_account_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # One of app.core.cost_types.COST_TYPES.
    cost_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Relationship
    invoice: Mapped["Invoice"] = relationship(back_populates="line_items")

    def __repr__(self) -> str:
        return f"<InvoiceLineItem {self.description[:40]}>"


class Payment(Base):
    """A payment recorded against an invoice."""

    __tablename__ = "oe_finance_payment"
    __table_args__ = (
        Index("ix_finance_payment_idempotency", "idempotency_key", unique=True),
        # Gap E: trace every payment back to the certified claim it settles.
        Index("ix_finance_payment_source_claim", "source_claim_id"),
    )

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_finance_invoice.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    payment_date: Mapped[str] = mapped_column(String(40), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    exchange_rate_snapshot: Mapped[Decimal] = mapped_column(MoneyType(scale=6), nullable=False, default=Decimal("1"))
    reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # R7: idempotency key - caller supplies a unique token per payment
    # attempt; second POST with same key returns the existing row.
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # R7: is_refund flag - stored separately from amount sign so the positive
    # amount validator on PaymentCreate can remain in place.
    is_refund: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False, server_default="0")
    # ── Gap E (Wave 6): retainage withholding ──────────────────────────────
    # ``amount`` is the cash actually paid out. ``withholding_amount`` is the
    # retainage held back from the certified-claim gross at payment time
    # (gross = amount + withholding_amount). Stored as Decimal-as-string money
    # so the payment row carries the full breakdown the certificate requires
    # without recomputing it from the claim every time.
    withholding_amount: Mapped[Decimal] = mapped_column(
        MoneyType(),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    # The certified progress claim this payment settles, when it originated
    # from one. Plain GUID (no cross-module FK) - same rationale as
    # ``Invoice.source_claim_id``. NULL for ordinary non-claim payments.
    source_claim_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    # ISO date on which the withheld retainage becomes releasable (typically
    # the contract's retention-release event date, e.g. practical completion).
    # NULL when no retention was withheld or no release date is known yet.
    withholding_release_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    # Relationship
    invoice: Mapped["Invoice"] = relationship(back_populates="payments")

    def __repr__(self) -> str:
        return f"<Payment {self.amount} (held {self.withholding_amount}) on {self.payment_date}>"


class ProjectBudget(Base):
    """Budget line for a project, optionally scoped by WBS and cost category."""

    __tablename__ = "oe_finance_budget"
    __table_args__ = (UniqueConstraint("project_id", "wbs_id", "category", name="uq_finance_budget_proj_wbs_cat"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        nullable=False,
        index=True,
    )
    wbs_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    currency_code: Mapped[str] = mapped_column(
        # v3 universality #217 - no DB default; service code MUST supply
        # currency from the project context so per-project rollups don't
        # silently bias toward EUR. server_default preserved for backfill
        # safety on rows inserted via raw SQL paths during migration.
        String(3),
        nullable=False,
        default="",
        server_default="",
    )
    # Phase 2d pilot: money columns now return Decimal in Python.
    # On PostgreSQL this emits NUMERIC(18, 2); on the existing SQLite
    # dev DBs the physical column stays VARCHAR(50), so no destructive
    # migration is required - MoneyType normalises both ends.
    original_budget: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    revised_budget: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    committed: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    actual: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    forecast_final: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<ProjectBudget project={self.project_id} cat={self.category}>"


#: ``EVMSnapshot.metadata_["source"]`` on the rows the schedule progress
#: subscriber (``app.core.event_handlers``) writes and replaces. Any other row
#: was recorded by a person and is the figure for its date.
EVM_SNAPSHOT_SOURCE_SCHEDULE_PROGRESS = "schedule_progress"


class EVMSnapshot(Base):
    """Earned Value Management snapshot for a project at a point in time."""

    __tablename__ = "oe_finance_evm_snapshot"

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        nullable=False,
        index=True,
    )
    snapshot_date: Mapped[str] = mapped_column(String(40), nullable=False)
    bac: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    pv: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    ev: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    ac: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    sv: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    cv: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    spi: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    cpi: Mapped[str] = mapped_column(String(50), nullable=False, default="0")
    # Forecast metrics (EVM standard):
    #   eac  = AC + (BAC - EV) / CPI  - estimate at completion
    #   vac  = BAC - EAC              - variance at completion
    #   etc  = EAC - AC               - estimate to complete
    #   tcpi = (BAC - EV) / (BAC - AC) - to-complete performance index
    eac: Mapped[str] = mapped_column(String(50), nullable=False, default="0", server_default="0")
    vac: Mapped[str] = mapped_column(String(50), nullable=False, default="0", server_default="0")
    etc: Mapped[str] = mapped_column(String(50), nullable=False, default="0", server_default="0")
    tcpi: Mapped[str] = mapped_column(String(50), nullable=False, default="0", server_default="0")
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<EVMSnapshot project={self.project_id} date={self.snapshot_date}>"


class LedgerEntry(Base):
    """Append-only double-entry ledger row.

    R7 invariants:
    * Rows are NEVER updated or deleted - corrections come as new rows with
      ``is_reversal=True`` referencing ``reversal_of_id``.
    * Every transaction consists of exactly two rows:
        - debit row:  debit_amount > 0, credit_amount == 0
        - credit row: credit_amount > 0, debit_amount == 0
    * Service enforces debit_amount == credit_amount before writing.
    """

    __tablename__ = "oe_finance_ledger"
    __table_args__ = (
        Index("ix_ledger_project_ref", "project_id", "transaction_ref"),
        Index("ix_ledger_posted_at", "posted_at"),
        # Idempotency backstop (mirrors oe_finance_payment's unique index):
        # a replayed journal/transaction post derives the SAME idempotency_key
        # for all its legs, so a partial UNIQUE on (idempotency_key,
        # account_code) rejects a duplicate write at the DB level. The
        # service does the primary existence-check and returns the existing
        # rows; this index is the race backstop. Partial (WHERE NOT NULL) so
        # legacy rows that predate the key - and any row written without one -
        # stay NULL and never collide. account_code is part of the key so the
        # two (or more) distinct-account legs of one entry coexist while a
        # full replay still collides.
        Index(
            "uq_finance_ledger_idempotency",
            "idempotency_key",
            "account_code",
            unique=True,
            sqlite_where=text("idempotency_key IS NOT NULL"),
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    transaction_ref: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    account_code: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    debit_amount: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    credit_amount: Mapped[Decimal] = mapped_column(MoneyType(), nullable=False, default=Decimal("0"))
    currency_code: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    posted_at: Mapped[str] = mapped_column(String(40), nullable=False)
    source_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    source_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Reversal link - non-null when this row reverses a prior entry
    is_reversal: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False, server_default="0")
    reversal_of_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("oe_finance_ledger.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Idempotency token shared by every leg of one posting (journal entry or
    # double-entry transaction). NULL on legacy rows and on any write that
    # opts out. The service derives it from transaction_ref + source when the
    # caller does not pass one, existence-checks it before inserting, and a
    # partial UNIQUE index (see __table_args__) is the DB-level race backstop.
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    def __repr__(self) -> str:
        return f"<LedgerEntry ref={self.transaction_ref} dr={self.debit_amount} cr={self.credit_amount}>"


class LedgerAccount(Base):
    """A chart-of-accounts account (GAAP general ledger).

    Task #77: the master record every :class:`LedgerEntry.account_code` must map
    to. Accounts are tenant/project-scoped consistent with the rest of finance:
    ``project_id`` is nullable so an account can be shared across a workspace
    (``project_id IS NULL``) or pinned to one project. ``account_code`` is unique
    within a scope so a project never carries two "1000" accounts.

    Sign conventions live in :mod:`app.modules.finance.gaap`:
    ``account_type`` is one of asset / liability / equity / revenue / expense
    and ``normal_balance`` is debit | credit (assets/expenses debit-normal,
    liabilities/equity/revenue credit-normal). ``parent_id`` gives the hierarchy
    (a sub-account points at its roll-up parent).
    """

    __tablename__ = "oe_finance_ledger_account"
    __table_args__ = (
        # One account code per scope. The project_id participates so a workspace
        # account (NULL project) and a project-pinned account can share a code.
        UniqueConstraint("project_id", "account_code", name="uq_ledger_account_scope_code"),
        Index("ix_ledger_account_project_type", "project_id", "account_type"),
    )

    # NULL = workspace/tenant-scoped account shared by every project; a value
    # pins the account to one project. Mirrors the nullable-scope pattern used
    # by saved views.
    project_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    account_code: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    account_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    normal_balance: Mapped[str] = mapped_column(String(10), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("oe_finance_ledger_account.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Statement-line grouping hint (e.g. "current_asset", "cogs", "revenue").
    statement_section: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Whether movements on this account are cash (for the direct cash-flow
    # statement). True only for cash / bank accounts.
    is_cash: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True, server_default="1")
    currency_code: Mapped[str] = mapped_column(String(10), nullable=False, default="", server_default="")
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default="{}",
    )

    def __repr__(self) -> str:
        return f"<LedgerAccount {self.account_code} {self.name} ({self.account_type})>"


# ── Connector models ───────────────────────────────────────────────────────
# Re-exported from connector_models so the startup model-discovery (which
# scans each module's ``models.py``) registers the connector tables for
# ``Base.metadata.create_all``. Defined in a separate module to keep the
# connector surface self-contained. See TOP-30 #4.
from app.modules.finance.booking_models import (  # noqa: E402,F401
    BookingExportBatch,
    BookingExportItem,
)
from app.modules.finance.connector_models import (  # noqa: E402,F401
    AccountingConnectorConfig,
    SyncLog,
)

# ── Standing e-invoice configuration ─────────────────────────────────────────
# Same rationale again: re-exported so the module's models.py scan registers
# oe_finance_einvoice_settings.
from app.modules.finance.einvoice_settings_models import EInvoiceSettings  # noqa: E402,F401

# ── Invoice-approval DMS model ───────────────────────────────────────────────
# Same rationale: re-exported so ``Base.metadata.create_all`` registers the
# oe_finance_captured_invoice table via the module's models.py scan.
from app.modules.finance.invoice_capture_models import CapturedInvoice  # noqa: E402,F401
from app.modules.finance.invoice_mailbox_models import InvoiceMailbox  # noqa: E402,F401

# ── Payment runs ─────────────────────────────────────────────────────────────
# Same rationale: re-exported so the module's models.py scan registers
# oe_finance_payment_run and oe_finance_payment_run_item.
from app.modules.finance.payment_run_models import PaymentRun, PaymentRunItem  # noqa: E402,F401
