//! The rows the hand written routes answer with, each with the columns it reads.

use oe_core::{
    Money,
    stored::{Id, Record, Stored},
};
use serde::Serialize;
use serde_json::Value;

/// A struct for a row and the list of its columns, in the order of the answer.
macro_rules! row {
    ($(#[$meta:meta])* $name:ident, $columns:ident: $($(#[$field_meta:meta])* $field:ident: $type:ty = $sql:expr,)+) => {
        $(#[$meta])*
        #[derive(Debug, Serialize, sqlx::FromRow)]
        pub struct $name {
            $($(#[$field_meta])* pub $field: $type,)+
        }

        macro_rules! $columns {
            () => {
                concat!($($sql, " AS \"", stringify!($field), "\", "),+, "1 AS done ")
            };
        }
        pub(crate) use $columns;
    };
}

macro_rules! day {
    ($column:literal) => {
        concat!("to_char(", $column, ", 'YYYY-MM-DD')")
    };
}
pub(crate) use day;

row!(Certificate, certificate:
    id: Id = "t.id",
    subcontractor_id: Id = "t.subcontractor_id",
    cert_type: String = "t.cert_type",
    issued_by: Option<String> = "t.issued_by",
    issue_date: Option<String> = crate::records::day!("t.issue_date"),
    valid_until: Option<String> = crate::records::day!("t.valid_until"),
    document_url: Option<String> = "t.document_url",
    status: String = "t.status",
    revoked: bool = "t.revoked",
    notes: Option<String> = "t.notes",
    is_mandatory: bool = "t.is_mandatory",
    policy_number: Option<String> = "t.policy_number",
    coverage_amount: Option<Money> = "t.coverage_amount",
    coverage_currency: Option<String> = "t.coverage_currency",
    metadata: Stored<Record> = "COALESCE(NULLIF(t.metadata::text, 'null'), '{}')",
    created_at: String = oe_core::moment!("t.created_at"),
    updated_at: String = oe_core::moment!("t.updated_at"),
    #[sqlx(skip)]
    review_status: String = "''",
    #[sqlx(skip)]
    verified_at: Value = "''",
    #[sqlx(skip)]
    verified_by: Value = "''",
);

row!(Rating, rating:
    id: Id = "t.id",
    subcontractor_id: Id = "t.subcontractor_id",
    period: String = "t.period",
    quality_score: Money = "t.quality_score",
    hse_score: Money = "t.hse_score",
    schedule_score: Money = "t.schedule_score",
    cost_score: Money = "t.cost_score",
    overall_score: Money = "t.overall_score",
    basis: Stored<Record> = "COALESCE(NULLIF(t.basis::text, 'null'), '{}')",
    created_at: String = oe_core::moment!("t.created_at"),
    updated_at: String = oe_core::moment!("t.updated_at"),
);

/// The last two are not answered: they decide `hakedis_available`.
#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct Agreement {
    pub id: Id,
    pub subcontractor_id: Id,
    pub project_id: Id,
    pub title: String,
    pub total_value: Money,
    pub currency: String,
    pub start_date: Option<String>,
    pub end_date: Option<String>,
    pub retention_percent: Money,
    pub retention_release_event: Option<String>,
    pub requires_lien_waiver: bool,
    pub prime_contract_id: Option<Id>,
    pub contract_id: Option<Id>,
    pub budget_line_id: Option<Id>,
    pub status: String,
    pub notes: Option<String>,
    pub created_by: Option<String>,
    pub metadata: Stored<Record>,
    #[sqlx(skip)]
    pub hakedis_available: bool,
    pub created_at: String,
    pub updated_at: String,
    #[serde(skip)]
    pub country: Option<String>,
    #[serde(skip)]
    pub contract_hakedis: Option<String>,
}

row!(WorkPackage, work_package:
    id: Id = "t.id",
    agreement_id: Id = "t.agreement_id",
    name: String = "t.name",
    scope: Option<String> = "t.scope",
    planned_value: Money = "t.planned_value",
    completion_percent: Money = "t.completion_percent",
    status: String = "t.status",
    contract_line_id: Option<Id> = "t.contract_line_id",
    created_at: String = oe_core::moment!("t.created_at"),
    updated_at: String = oe_core::moment!("t.updated_at"),
);

row!(PaymentApplication, payment_application:
    id: Id = "t.id",
    agreement_id: Id = "t.agreement_id",
    application_number: String = "t.application_number",
    period_start: Option<String> = crate::records::day!("t.period_start"),
    period_end: Option<String> = crate::records::day!("t.period_end"),
    gross_amount: Money = "t.gross_amount",
    retention_amount: Money = "t.retention_amount",
    net_amount: Money = "t.net_amount",
    currency: String = "t.currency",
    status: String = "t.status",
    submitted_at: Option<String> = oe_core::moment!("t.submitted_at"),
    foreman_approved_at: Option<String> = oe_core::moment!("t.foreman_approved_at"),
    foreman_approved_by: Option<String> = "t.foreman_approved_by",
    finance_approved_at: Option<String> = oe_core::moment!("t.finance_approved_at"),
    finance_approved_by: Option<String> = "t.finance_approved_by",
    approved_gross_amount: Option<Money> = "t.approved_gross_amount",
    approved_retention_amount: Option<Money> = "t.approved_retention_amount",
    approved_net_amount: Option<Money> = "t.approved_net_amount",
    paid_at: Option<String> = oe_core::moment!("t.paid_at"),
    rejection_reason: Option<String> = "t.rejection_reason",
    progress_claim_id: Option<Id> = "t.progress_claim_id",
    created_by: Option<String> = "t.created_by",
    metadata: Stored<Record> = "COALESCE(NULLIF(t.metadata::text, 'null'), '{}')",
    created_at: String = oe_core::moment!("t.created_at"),
    updated_at: String = oe_core::moment!("t.updated_at"),
);

row!(Line, line:
    id: Id = "t.id",
    payment_application_id: Id = "t.payment_application_id",
    work_package_id: Id = "t.work_package_id",
    claimed_amount: Money = "t.claimed_amount",
    certified_amount: Money = "t.certified_amount",
    approved_amount: Money = "t.approved_amount",
    claimed_qty: Money = "t.claimed_qty",
    assessed_qty: Money = "t.assessed_qty",
    certified_qty: Money = "t.certified_qty",
    contract_line_id: Option<Id> = "t.contract_line_id",
    #[sqlx(skip)]
    findings: Vec<Value> = "''",
);

row!(Retention, retention:
    id: Id = "t.id",
    agreement_id: Id = "t.agreement_id",
    payment_application_id: Option<Id> = "t.payment_application_id",
    accrued_amount: Money = "t.accrued_amount",
    released_amount: Money = "t.released_amount",
    released_at: Option<String> = oe_core::moment!("t.released_at"),
    release_reason: Option<String> = "t.release_reason",
    notes: Option<String> = "t.notes",
    created_at: String = oe_core::moment!("t.created_at"),
    updated_at: String = oe_core::moment!("t.updated_at"),
    #[sqlx(skip)]
    warnings: Vec<String> = "''",
);

row!(LienWaiver, lien_waiver:
    id: Id = "t.id",
    subcontractor_id: Id = "t.subcontractor_id",
    payment_application_id: Option<Id> = "t.payment_application_id",
    invoice_id: Option<Id> = "t.invoice_id",
    waiver_type: String = "t.waiver_type",
    document_url: String = "t.document_url",
    mime_type: Option<String> = "t.mime_type",
    file_size: Option<i32> = "t.file_size",
    signed_date: Option<String> = crate::records::day!("t.signed_date"),
    through_date: Option<String> = crate::records::day!("t.through_date"),
    amount: Money = "t.amount",
    currency: String = "t.currency",
    notes: Option<String> = "t.notes",
    uploaded_by: Option<String> = "t.uploaded_by",
    metadata: Stored<Record> = "COALESCE(NULLIF(t.metadata::text, 'null'), '{}')",
    created_at: String = oe_core::moment!("t.created_at"),
    updated_at: String = oe_core::moment!("t.updated_at"),
);

row!(Document, document:
    id: Id = "t.id",
    agreement_id: Id = "t.agreement_id",
    doc_role: String = "t.doc_role",
    title: String = "t.title",
    filename: String = "t.filename",
    mime_type: Option<String> = "t.mime_type",
    file_size: Option<i32> = "t.file_size",
    signed_date: Option<String> = crate::records::day!("t.signed_date"),
    valid_until: Option<String> = crate::records::day!("t.valid_until"),
    notes: Option<String> = "t.notes",
    uploaded_by: Option<String> = "t.uploaded_by",
    created_at: String = oe_core::moment!("t.created_at"),
);

row!(Change, change:
    id: Id = "t.id",
    agreement_id: Id = "t.agreement_id",
    project_id: Id = "t.project_id",
    code: String = "t.code",
    title: String = "t.title",
    description: String = "t.description",
    amount: Money = "t.amount",
    currency: String = "t.currency",
    status: String = "t.status",
    back_to_back: bool = "t.back_to_back",
    owner_change_type: Option<String> = "t.owner_change_type",
    owner_change_id: Option<Id> = "t.owner_change_id",
    submitted_at: Option<String> = oe_core::moment!("t.submitted_at"),
    decided_at: Option<String> = oe_core::moment!("t.decided_at"),
    decided_by: Option<String> = "t.decided_by",
    decision_note: String = "t.decision_note",
    applied_amount: Option<Money> = "t.applied_amount",
    owner_amount: Option<Money> = "t.owner_amount",
    markup_pct: Money = "t.markup_pct",
    time_impact_days: i32 = "t.time_impact_days",
    owner_time_days: Option<i32> = "t.owner_time_days",
    created_at: String = oe_core::moment!("t.created_at"),
    updated_at: String = oe_core::moment!("t.updated_at"),
);

#[derive(Debug, Serialize)]
pub struct Page<T> {
    pub items: Vec<T>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}
