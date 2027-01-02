//! What Python answers, field by field in its order, and the columns that fill it.

use oe_core::{
    Money, moment,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

/// Columns, the table and the condition. Timestamps are renamed, so that the order goes by the column.
macro_rules! rows {
    ($columns:expr, $table:literal, $rest:literal) => {
        concat!(
            "SELECT ",
            $columns,
            ", ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM ",
            $table,
            " t WHERE ",
            $rest
        )
    };
}
pub(crate) use rows;

macro_rules! contract_columns {
    () => {
        "t.id, t.code, t.title, t.contract_type, t.counterparty_type, t.counterparty_id, t.project_id, \
         t.parent_contract_id, t.start_date, t.end_date, t.total_value, t.original_contract_value, t.currency, \
         t.retention_percent, t.retention_release_event, t.pay_when_paid, t.status, t.signed_at, \
         t.terms::text AS terms, t.template_code, t.template_version, t.cost_line_id, \
         t.tax_components::text AS tax_components, t.created_by, t.metadata::text AS metadata"
    };
}
pub(crate) use contract_columns;

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Contract {
    id: Id,
    code: String,
    title: String,
    contract_type: String,
    counterparty_type: String,
    counterparty_id: Option<Id>,
    project_id: Id,
    parent_contract_id: Option<Id>,
    start_date: Option<String>,
    end_date: Option<String>,
    total_value: Money,
    original_contract_value: Option<Money>,
    currency: String,
    retention_percent: Money,
    pub retention_release_event: String,
    pay_when_paid: bool,
    status: String,
    signed_at: Option<String>,
    terms: Stored<Record>,
    template_code: Option<String>,
    template_version: Option<i32>,
    cost_line_id: Option<Id>,
    tax_components: Option<Stored<Vec<Record>>>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Line {
    id: Id,
    contract_id: Id,
    parent_line_id: Option<Id>,
    code: String,
    description: String,
    scope_section: Option<String>,
    line_type: String,
    unit: Option<String>,
    pub quantity: Money,
    pub unit_rate: Money,
    pub total_value: Money,
    order_index: i32,
    cost_line_id: Option<Id>,
    pub metadata: Stored<Record>,
    billed: bool,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

/// Whether a claim bills the line is asked in the same query.
macro_rules! line_columns {
    () => {
        "t.id, t.contract_id, t.parent_line_id, t.code, t.description, t.scope_section, t.line_type, t.unit, \
         t.quantity, t.unit_rate, t.total_value, t.order_index, t.cost_line_id, t.metadata::text AS metadata, \
         EXISTS (SELECT 1 FROM oe_contracts_progress_claim_line l JOIN oe_contracts_progress_claim c \
           ON c.id = l.progress_claim_id WHERE l.contract_line_id = t.id) AS billed"
    };
}

pub(crate) const LINES: &str =
    rows!(line_columns!(), "oe_contracts_contract_line", "t.contract_id = $1 ORDER BY t.order_index, t.code");
pub(crate) const ONE_LINE: &str = rows!(line_columns!(), "oe_contracts_contract_line", "t.id = $1");

macro_rules! claim_columns {
    () => {
        "t.id, t.contract_id, t.claim_number, t.period_start, t.period_end, t.claim_date, t.gross_amount, \
         t.retention_amount, t.prior_claims_total, t.net_due, t.status, t.submitted_at, t.approved_at, t.paid_at, \
         t.currency, t.milestone_id, to_char(t.period_from, 'YYYY-MM-DD') AS period_from, \
         to_char(t.period_to, 'YYYY-MM-DD') AS period_to, \
         to_char(t.application_date, 'YYYY-MM-DD') AS application_date, t.completed_stored_to_date, \
         t.retention_held_to_date, t.submitted_gross_amount, t.submitted_retention_amount, t.submitted_net_due, \
         t.metadata::text AS metadata"
    };
}
pub(crate) use claim_columns;

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Claim {
    id: Id,
    pub contract_id: Id,
    pub claim_number: String,
    pub period_start: Option<String>,
    pub period_end: Option<String>,
    claim_date: Option<String>,
    pub gross_amount: Money,
    pub retention_amount: Money,
    pub prior_claims_total: Money,
    pub net_due: Money,
    pub status: String,
    submitted_at: Option<String>,
    approved_at: Option<String>,
    paid_at: Option<String>,
    pub currency: String,
    pub milestone_id: Option<Id>,
    period_from: Option<String>,
    period_to: Option<String>,
    application_date: Option<String>,
    completed_stored_to_date: Option<Money>,
    retention_held_to_date: Option<Money>,
    submitted_gross_amount: Option<Money>,
    submitted_retention_amount: Option<Money>,
    submitted_net_due: Option<Money>,
    pub metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct ClaimLine {
    id: Id,
    progress_claim_id: Id,
    contract_line_id: Id,
    period_completed_qty: Money,
    period_completed_value: Money,
    period_completed_pct: Money,
    cumulative_completed_value: Money,
    prior_completed_value: Option<Money>,
    materials_stored_value: Money,
    retention_to_date: Option<Money>,
    retention_stored_to_date: Option<Money>,
    retention_rate: Option<Money>,
    pub assessed_qty: Money,
    pub certified_qty: Money,
    pub assessed_recorded: bool,
    pub certified_recorded: bool,
    submitted_qty: Option<Money>,
    submitted_value: Option<Money>,
    submitted_pct: Option<Money>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
    /// A line with a finding is left to Python.
    #[sqlx(skip)]
    findings: [(); 0],
}

impl ClaimLine {
    /// Whether one of the two `valuation.*` checks on a claim line would say something: assessed above
    /// submitted, or certified above assessed, each only where the figure was recorded.
    pub fn has_finding(&self) -> bool {
        let submitted = self.submitted_qty.unwrap_or(self.period_completed_qty);
        self.assessed_recorded
            && (self.assessed_qty > submitted || self.certified_recorded && self.certified_qty > self.assessed_qty)
    }
}

macro_rules! claim_line_columns {
    () => {
        "t.id, t.progress_claim_id, t.contract_line_id, t.period_completed_qty, t.period_completed_value, \
         t.period_completed_pct, t.cumulative_completed_value, t.prior_completed_value, t.materials_stored_value, \
         t.retention_to_date, t.retention_stored_to_date, t.retention_rate, t.assessed_qty, t.certified_qty, \
         (t.assessed_recorded_at IS NOT NULL OR t.assessed_qty <> 0) AS assessed_recorded, \
         (t.certified_recorded_at IS NOT NULL OR t.certified_qty <> 0) AS certified_recorded, \
         t.submitted_qty, t.submitted_value, t.submitted_pct"
    };
}

pub(crate) const CLAIM_LINES: &str =
    rows!(claim_line_columns!(), "oe_contracts_progress_claim_line", "t.progress_claim_id = $1");
pub(crate) const CLAIM_LINE: &str = rows!(claim_line_columns!(), "oe_contracts_progress_claim_line", "t.id = $1");

/// A party, and the three directories its `party_type` may point into.
macro_rules! parties {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.contract_id, t.party_role, t.party_type, t.party_id, t.display_name, ",
            "c.company_name, c.first_name, c.last_name, c.legal_name, s.trade_name, ",
            "s.legal_name AS registered_name, u.full_name, u.email, t.is_primary, ",
            "t.contact_details::text AS contact_details, t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_contracts_party t ",
            "LEFT JOIN oe_contacts_contact c ON t.party_type = 'contact' AND c.id = t.party_id ",
            "LEFT JOIN oe_subcontractors_subcontractor s ON t.party_type = 'subcontractor' AND s.id = t.party_id ",
            "LEFT JOIN oe_users_user u ON t.party_type = 'user' AND u.id = t.party_id WHERE ",
            $rest
        )
    };
}
pub(crate) use parties;

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Party {
    id: Id,
    pub contract_id: Id,
    pub party_role: String,
    party_type: String,
    party_id: Option<Id>,
    pub display_name: String,
    #[serde(skip)]
    #[sqlx(flatten)]
    pub directory: Directory,
    #[sqlx(skip)]
    pub resolved_name: Option<String>,
    is_primary: bool,
    pub contact_details: Stored<Record>,
    pub metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

/// The names a contact, a subcontractor or a user can give.
#[derive(Default, sqlx::FromRow)]
pub(crate) struct Directory {
    pub company_name: Option<String>,
    pub first_name: Option<String>,
    pub last_name: Option<String>,
    pub legal_name: Option<String>,
    pub trade_name: Option<String>,
    pub registered_name: Option<String>,
    pub full_name: Option<String>,
    pub email: Option<String>,
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Milestone {
    id: Id,
    pub contract_id: Id,
    pub code: String,
    pub name: String,
    pub planned_date: Option<String>,
    pub value: Option<Money>,
    pub percent_of_contract: Option<Money>,
    pub trigger: String,
    pub status: String,
    pub kind: String,
    pub activity_id: Option<Id>,
    schedule_id: Option<Id>,
    pub lag_days: i32,
    pub payment_terms_days: Option<i32>,
    forecast_reached_date: Option<String>,
    forecast_due_date: Option<String>,
    pub reached_at: Option<String>,
    pub client_visible: bool,
    pub metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

impl Milestone {
    pub fn id(&self) -> &str {
        &self.id.0
    }
}

macro_rules! milestone_columns {
    () => {
        "t.id, t.contract_id, t.code, t.name, t.planned_date, t.value, t.percent_of_contract, t.trigger, \
         t.status, t.kind, t.activity_id, t.schedule_id, t.lag_days, t.payment_terms_days, t.forecast_reached_date, \
         t.forecast_due_date, t.reached_at, t.client_visible, t.metadata::text AS metadata"
    };
}
pub(crate) use milestone_columns;

/// A record that hangs on one contract: its struct, and the query for one of them.
macro_rules! child {
    ($name:ident, $one:ident, $table:literal, $columns:literal, { $($field:ident: $type:ty,)* }) => {
        #[derive(Serialize, sqlx::FromRow)]
        pub(crate) struct $name {
            id: Id,
            pub contract_id: Id,
            $(pub $field: $type,)*
            #[sqlx(rename = "created")]
            created_at: String,
            #[sqlx(rename = "updated")]
            updated_at: String,
        }
        pub(crate) const $one: &str = rows!($columns, $table, "t.id = $1");
    };
}

child!(Document, DOCUMENT, "oe_contracts_document",
    "t.id, t.contract_id, t.document_id, t.doc_role, t.title, t.version, t.metadata::text AS metadata", {
    document_id: Option<Id>,
    doc_role: String,
    title: String,
    version: String,
    metadata: Stored<Record>,
});

child!(Extension, EXTENSION, "oe_contracts_eot_claim",
    "t.id, t.contract_id, t.eot_number, t.cause_category, t.description, t.days_claimed, t.days_granted, \
     t.claim_date, t.decision_date, t.status, t.revised_completion_date, t.linked_delay_event_id, \
     t.metadata::text AS metadata", {
    eot_number: String,
    cause_category: String,
    description: String,
    days_claimed: i32,
    days_granted: i32,
    claim_date: Option<String>,
    decision_date: Option<String>,
    status: String,
    revised_completion_date: Option<String>,
    linked_delay_event_id: Option<Id>,
    metadata: Stored<Record>,
});

child!(FinalAccount, FINAL_ACCOUNT, "oe_contracts_final_account",
    "t.id, t.contract_id, t.final_contract_value, t.total_paid, t.retention_held, t.retention_released, \
     t.final_balance, t.sign_off_date, t.sign_off_by, t.status, t.notes", {
    final_contract_value: Money,
    total_paid: Money,
    retention_held: Money,
    retention_released: Money,
    final_balance: Money,
    sign_off_date: Option<String>,
    sign_off_by: Option<String>,
    status: String,
    notes: Option<String>,
});

child!(Release, RELEASE, "oe_contracts_retention_release",
    "t.id, t.contract_id, t.event, t.status, t.amount, t.withheld_for_open_items, \
     to_char(t.released_on, 'YYYY-MM-DD') AS released_on, t.progress_claim_id, \
     t.document_ids::text AS document_ids, t.created_by, t.metadata::text AS metadata", {
    event: String,
    status: String,
    amount: Money,
    withheld_for_open_items: Money,
    released_on: Option<String>,
    progress_claim_id: Option<Id>,
    document_ids: Stored<Vec<String>>,
    created_by: Option<String>,
    metadata: Stored<Record>,
});

pub(crate) const RELEASES_OF: &str = rows!(
    "t.id, t.contract_id, t.event, t.status, t.amount, t.withheld_for_open_items, \
     to_char(t.released_on, 'YYYY-MM-DD') AS released_on, t.progress_claim_id, \
     t.document_ids::text AS document_ids, t.created_by, t.metadata::text AS metadata",
    "oe_contracts_retention_release",
    "t.contract_id = $1 ORDER BY t.created_at, t.id"
);

child!(Schedule, SCHEDULE, "oe_contracts_retention_schedule",
    "t.id, t.contract_id, t.accrual_rule::text AS accrual_rule, t.release_rule::text AS release_rule, t.notes", {
    accrual_rule: Stored<Record>,
    release_rule: Stored<Record>,
    notes: Option<String>,
});

child!(Fee, FEE, "oe_contracts_fee_structure",
    "t.id, t.contract_id, t.fee_type, t.fee_percent, t.fee_fixed_amount, t.sliding_scale::text AS sliding_scale, \
     t.max_fee", {
    fee_type: String,
    fee_percent: Money,
    fee_fixed_amount: Option<Money>,
    sliding_scale: Stored<Vec<Record>>,
    max_fee: Option<Money>,
});

child!(Gainshare, GAINSHARE, "oe_contracts_gainshare_configuration",
    "t.id, t.contract_id, t.target_cost, t.gmp_cap, t.savings_split_owner_pct, t.savings_split_contractor_pct, \
     t.overrun_responsibility", {
    target_cost: Money,
    gmp_cap: Money,
    savings_split_owner_pct: Money,
    savings_split_contractor_pct: Money,
    overrun_responsibility: String,
});

child!(Damages, DAMAGES, "oe_contracts_ld_clause",
    "t.id, t.contract_id, t.per_day_amount, t.currency, t.max_amount, t.milestone_id, t.enforcement_status", {
    per_day_amount: Money,
    currency: String,
    max_amount: Option<Money>,
    milestone_id: Option<Id>,
    enforcement_status: String,
});

child!(Security, SECURITY, "oe_contracts_security",
    "t.id, t.contract_id, t.security_type, t.reference, t.provider_name, t.amount, t.currency, \
     t.percent_of_contract, t.valid_from, t.valid_to, t.status, t.document_id, t.notes, t.guarantee_id, \
     t.metadata::text AS metadata", {
    security_type: String,
    reference: Option<String>,
    provider_name: String,
    amount: Money,
    currency: String,
    percent_of_contract: Option<Money>,
    valid_from: Option<String>,
    valid_to: Option<String>,
    status: String,
    document_id: Option<Id>,
    notes: Option<String>,
    guarantee_id: Option<Id>,
    metadata: Stored<Record>,
});

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct TypeConfiguration {
    id: Id,
    contract_type: String,
    display_name: String,
    allowed_fields: Stored<Vec<String>>,
    default_fee_structure: Stored<Record>,
    schema_version: String,
}

pub(crate) const TYPES: &str = "\
    SELECT id, contract_type, display_name, allowed_fields::text AS allowed_fields, \
           default_fee_structure::text AS default_fee_structure, schema_version \
      FROM oe_contracts_type_configuration ORDER BY contract_type";
