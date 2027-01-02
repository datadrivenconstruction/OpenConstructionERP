//! The invoice inbox: the list and one document with its live checks and booking proposal, entry by
//! hand, edits and the steps before approval. Files, the order match, split allocations, approval and
//! posting stay with Python.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply,
    Rule, State, Stop, Written, ask, body, json, moment, new_id,
    num::{Num, Plain},
    projects,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{AssertSqlSafe, FromRow, PgConnection};

const MISSING: Stop = Stop::Forward("Python words this refusal");
const REFUSED: Stop = Stop::Forward("Python words the findings");
const ASSUMED: [&str; 3] = ["supplier", "project", "company"];
const CATEGORIES: [&str; 4] = ["material", "equipment", "subcontractor", "other"];
const ONE: &str = "/api/v1/finance/inbox/{capture_id}";

pub(crate) fn routes(module: Module) -> Module {
    let open = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the record belongs to",
    };
    let read = "finance.capture.read";
    let create = "finance.capture.create";
    module
        .get("list_captures", "/api/v1/finance/inbox", open(read), State::On, list)
        .get("get_capture", ONE, open(read), State::On, one)
        .write_body(
            "manual_capture",
            Method::POST,
            "/api/v1/finance/inbox/manual",
            Access::ProjectInBody { permission: Some(create), rule: Rule::Shared },
            State::On,
            manual,
        )
        .write_body("update_capture", Method::PATCH, ONE, open(create), State::On, update)
        .write_body(
            "code_capture",
            Method::POST,
            "/api/v1/finance/inbox/{capture_id}/code",
            open(create),
            State::On,
            code,
        )
        .write_body(
            "reject_capture",
            Method::POST,
            "/api/v1/finance/inbox/{capture_id}/reject",
            open("finance.approve"),
            State::On,
            reject,
        )
        .write_body(
            "query_capture",
            Method::POST,
            "/api/v1/finance/inbox/{capture_id}/query",
            open(create),
            State::On,
            send_back,
        )
        .get("verify_archive", "/api/v1/finance/inbox/{capture_id}/verify", open(read), State::On, verify)
        .write(
            "propose_booking",
            Method::POST,
            "/api/v1/finance/inbox/{capture_id}/propose-booking",
            open(read),
            State::On,
            suggest,
        )
        .write(
            "reopen_capture",
            Method::POST,
            "/api/v1/finance/inbox/{capture_id}/reopen",
            open(create),
            State::On,
            reopen,
        )
}

/// `CaptureResponse`. The skipped fields are worked out after the read.
#[derive(Serialize, FromRow)]
struct Capture {
    id: Id,
    project_id: Id,
    doc_kind: String,
    direction: String,
    status: String,
    original_filename: String,
    storage_key: Option<String>,
    mime_type: Option<String>,
    file_size: i32,
    content_sha256: Option<String>,
    #[sqlx(skip)]
    has_document: bool,
    #[sqlx(skip)]
    source: Value,
    #[sqlx(skip)]
    source_sender: Value,
    supplier_name: String,
    supplier_tax_id: Option<String>,
    supplier_contact_id: Option<String>,
    category: Option<String>,
    invoice_number: String,
    invoice_date: String,
    due_date: Option<String>,
    currency_code: String,
    #[sqlx(skip)]
    currency_source: Value,
    #[sqlx(skip)]
    split_invoices: Vec<Value>,
    #[sqlx(skip)]
    currency_assumed: bool,
    amount_net: String,
    amount_tax: String,
    amount_gross: String,
    #[sqlx(skip)]
    line_items: Vec<Value>,
    #[serde(skip)]
    items_text: String,
    po_reference: Option<String>,
    purchase_order_id: Option<Id>,
    extraction_engine: String,
    #[sqlx(skip)]
    field_confidence: Value,
    #[serde(skip)]
    confidence_text: String,
    booking_expense_account: Option<String>,
    booking_tax_account: Option<String>,
    booking_payable_account: Option<String>,
    booking_cost_code: Option<String>,
    booking_project_id: Option<Id>,
    approver_id: Option<Id>,
    approved_at: Option<String>,
    rejected_reason: Option<String>,
    queried_note: Option<String>,
    posted_at: Option<String>,
    posted_transaction_ref: Option<String>,
    posted_invoice_id: Option<Id>,
    archive_hash: Option<String>,
    archive_sealed_at: Option<String>,
    retention_until: Option<String>,
    created_by: Option<Id>,
    #[sqlx(skip)]
    metadata: Value,
    #[serde(skip)]
    metadata_text: String,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    validation: Vec<Problem>,
    #[sqlx(skip)]
    booking_proposal: Option<Proposal>,
}

macro_rules! captures {
    ($($tail:expr),+) => {
        concat!(
            "SELECT c.id, c.project_id, c.doc_kind, c.direction, c.status, c.original_filename, c.storage_key, ",
            "c.mime_type, c.file_size, c.content_sha256, c.supplier_name, c.supplier_tax_id, c.supplier_contact_id, ",
            "c.category, c.invoice_number, c.invoice_date, c.due_date, c.currency_code, ",
            "c.amount_net::text AS amount_net, c.amount_tax::text AS amount_tax, ",
            "c.amount_gross::text AS amount_gross, COALESCE(NULLIF(c.line_items::text, 'null'), '[]') AS items_text, ",
            "c.po_reference, c.purchase_order_id, c.extraction_engine, ",
            "COALESCE(NULLIF(c.field_confidence::text, 'null'), '{}') AS confidence_text, ",
            "c.booking_expense_account, c.booking_tax_account, c.booking_payable_account, c.booking_cost_code, ",
            "c.booking_project_id, c.approver_id, c.approved_at, c.rejected_reason, c.queried_note, c.posted_at, ",
            "c.posted_transaction_ref, c.posted_invoice_id, c.archive_hash, c.archive_sealed_at, ",
            "c.retention_until, c.created_by, COALESCE(NULLIF(c.metadata::text, 'null'), '{}') AS metadata_text, ",
            moment!("c.created_at"),
            " AS created_at, ",
            moment!("c.updated_at"),
            " AS updated_at FROM oe_finance_captured_invoice c ",
            $($tail),+
        )
    };
}

const BY_ID: &str = captures!("WHERE c.id = $1");
const LOCKED: &str = captures!("WHERE c.id = $1 FOR UPDATE");
const LISTED: &str = captures!(
    "WHERE c.project_id = $1 AND ($2::text IS NULL OR c.status = $2) ",
    "ORDER BY c.created_at DESC LIMIT $3 OFFSET $4"
);

fn parsed(text: &str) -> Result<Value, Stop> {
    serde_json::from_str(text).map_err(|_| Stop::Forward("a JSON column Python reads another way"))
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null | Value::Bool(false) => false,
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
        _ => true,
    }
}

impl Capture {
    /// `_to_response` without the checks and the proposal.
    fn fill(&mut self) -> Result<(), Stop> {
        let meta = parsed(&self.metadata_text)?;
        let Value::Object(map) = &meta else { return Err(Stop::Forward("metadata that is not an object")) };
        if map.get("split_invoices").is_some_and(truthy) {
            return Err(Stop::Forward("a split over projects"));
        }
        self.has_document = self.storage_key.as_deref().is_some_and(|key| !key.is_empty());
        self.source = map.get("source").filter(|v| truthy(v)).cloned().unwrap_or_else(|| json!("upload"));
        self.source_sender = map.get("sender").filter(|v| truthy(v)).cloned().unwrap_or(Value::Null);
        self.currency_source = meta["currency"]["source"].clone();
        self.currency_assumed = self.currency_source.as_str().is_some_and(|source| ASSUMED.contains(&source));
        let Value::Array(items) = parsed(&self.items_text)? else {
            return Err(Stop::Forward("line items that are not a list"));
        };
        self.line_items = items;
        self.field_confidence = parsed(&self.confidence_text)?;
        self.metadata = meta;
        Ok(())
    }

    fn open(&self) -> bool {
        matches!(self.status.as_str(), "captured" | "coded" | "queried")
    }
}

/// A stored or typed amount, as `to_decimal` reads it.
fn decimal(text: &str) -> Result<Num, Stop> {
    let text = text.trim().replace(',', "");
    if text.is_empty() {
        return Ok(Num::default());
    }
    Num::read(&text)?.ok_or(Stop::Forward("an amount Python reads another way"))
}

fn item_amount(item: &Value, name: &str) -> Result<Num, Stop> {
    match &item[name] {
        Value::Null => Ok(Num::default()),
        Value::String(text) => decimal(text),
        _ => Err(Stop::Forward("a line amount that is not a text")),
    }
}

fn plain(number: Num) -> String {
    Plain(number).to_string()
}

#[derive(Serialize)]
struct Problem {
    severity: &'static str,
    code: &'static str,
    message: String,
    field: Option<String>,
    params: Value,
}

fn problem(error: bool, code: &'static str, message: impl Into<String>, field: &str) -> Problem {
    Problem {
        severity: if error { "error" } else { "warning" },
        code,
        message: message.into(),
        field: Some(field.into()),
        params: json!({}),
    }
}

/// The accounts the checks look at, those of the row or those about to be booked.
struct Booking<'a> {
    expense: Option<&'a str>,
    payable: Option<&'a str>,
    tax: Option<&'a str>,
    cost_code: Option<&'a str>,
    project: &'a str,
}

fn given(text: Option<&str>) -> bool {
    text.is_some_and(|text| !text.is_empty())
}

fn fold(text: &str) -> Result<String, Stop> {
    if text.chars().any(|c| c > '\u{24f}' && c != 'ẞ') {
        return Err(Stop::Forward("a name Python folds its own way"));
    }
    let joined = text.split_whitespace().collect::<Vec<_>>().join(" ");
    Ok(joined.to_lowercase().replace('ß', "ss"))
}

async fn duplicate(db: &mut PgConnection, row: &Capture) -> Result<bool, Stop> {
    if row.invoice_number.trim().is_empty() {
        return Ok(false);
    }
    let others: Vec<String> = sqlx::query_scalar(
        "SELECT supplier_name FROM oe_finance_captured_invoice \
         WHERE project_id = $1 AND id <> $2 AND invoice_number = $3 AND status <> 'rejected'",
    )
    .bind(&row.project_id.0)
    .bind(&row.id.0)
    .bind(&row.invoice_number)
    .fetch_all(db)
    .await?;
    if others.is_empty() {
        return Ok(false);
    }
    let supplier = fold(&row.supplier_name)?;
    for other in others {
        let other = fold(&other)?;
        if supplier.is_empty() || other.is_empty() || supplier == other {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `_validate` for a document with no linked order and no allocation over projects.
async fn check(
    db: &mut PgConnection,
    row: &Capture,
    booking: &Booking<'_>,
    gating: bool,
) -> Result<Vec<Problem>, Stop> {
    if row.purchase_order_id.is_some() {
        return Err(Stop::Forward("the order match is procurement's"));
    }
    if row.metadata.as_object().is_some_and(|map| {
        map.keys().any(|key| !matches!(key.as_str(), "currency" | "source" | "sender" | "po_match_ack"))
    }) {
        return Err(Stop::Forward("metadata an e-invoice left"));
    }
    let split = row.line_items.iter().any(|item| {
        ["project_id", "cost_type", "ledger_account_code", "cost_code"].iter().any(|key| truthy(&item[*key]))
    });
    if row
        .line_items
        .iter()
        .any(|item| ["project_id", "cost_type", "ledger_account_code"].iter().any(|key| truthy(&item[*key])))
    {
        return Err(Stop::Forward("lines allocated over projects or accounts"));
    }
    let (net, tax, gross) = (decimal(&row.amount_net)?, decimal(&row.amount_tax)?, decimal(&row.amount_gross)?);
    let mut found = Vec::new();
    for (name, amount) in [("amount_net", net), ("amount_tax", tax), ("amount_gross", gross)] {
        if amount.is_negative() && !amount.is_zero() {
            found.push(problem(true, "amount_negative", format!("{name} cannot be negative."), name));
        }
    }
    if !gross.is_positive() || gross.is_zero() {
        let message = "The gross (total) amount must be greater than zero.";
        found.push(problem(true, "gross_required", message, "amount_gross"));
    }
    let sum = net.plus(tax)?;
    if sum.minus(gross)?.abs().compare(decimal("0.02")?)?.is_gt() {
        let message = format!("Net + tax ({}) does not equal gross ({}).", plain(sum), plain(gross));
        found.push(problem(true, "amount_mismatch", message, "amount_gross"));
    }
    if row.invoice_number.trim().is_empty() {
        found.push(problem(gating, "no_invoice_number", "The invoice number is missing.", "invoice_number"));
    }
    if row.supplier_name.trim().is_empty() {
        found.push(problem(false, "no_supplier", "The supplier name is missing.", "supplier_name"));
    }
    if duplicate(&mut *db, row).await? {
        let message = format!(
            "An invoice with number '{}' from this supplier already exists in the project.",
            row.invoice_number
        );
        found.push(problem(true, "duplicate_invoice", message, "invoice_number"));
    }
    if gating {
        if !given(booking.expense) {
            found.push(problem(true, "no_expense_account", "Choose an expense / cost account.", "expense_account"));
        }
        if !given(booking.payable) {
            let message = "Choose the accounts-payable account.";
            found.push(problem(true, "no_payable_account", message, "payable_account"));
        }
        if tax.is_positive() && !tax.is_zero() && !given(booking.tax) {
            let message = "This invoice has tax but no tax account is set; the tax will fold into the expense.";
            found.push(problem(false, "no_tax_account", message, "tax_account"));
        }
    }
    if let Some(reference) = row.po_reference.as_deref().filter(|text| !text.trim().is_empty()) {
        let message = format!(
            "The invoice names order '{reference}', but no such order exists on this project. \
             Link the order by hand or correct the reference."
        );
        found.push(problem(false, "po_reference_unresolved", message, "purchase_order_id"));
    }
    for (at, item) in row.line_items.iter().enumerate() {
        let amount = item_amount(item, "amount")?;
        if amount.is_negative() && !amount.is_zero() {
            let number = at + 1;
            let message = format!("Line {number} is a negative amount ({}): a discount or credit.", plain(amount));
            found.push(problem(false, "negative_line", message, &format!("line_items[{number}]")));
        }
    }
    let currency = row.currency_code.trim().to_uppercase();
    if currency.is_empty() {
        found.push(problem(gating, "currency_missing", "Choose the currency of this invoice.", "currency_code"));
    } else if let Some(source) = row.currency_source.as_str().filter(|source| ASSUMED.contains(source)) {
        let message =
            format!("The document states no clear currency. {currency} was taken from the {source}; confirm it.");
        let mut warning = problem(false, "currency_assumed", message, "currency_code");
        warning.params = json!({ "currency": currency, "source": source });
        found.push(warning);
    }
    let cost_code = booking.cost_code.map_or("", str::trim);
    if !cost_code.is_empty() {
        let known: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_costmodel_cost_line WHERE project_id = $1 AND code = $2)",
        )
        .bind(booking.project)
        .bind(cost_code)
        .fetch_one(&mut *db)
        .await?;
        if !known {
            let message = format!(
                "Cost code {cost_code} is not a cost line of this project; the cost will not reach cost control."
            );
            found.push(problem(false, "cost_code_unknown", message, "cost_code"));
        }
    }
    if split && !matches!(row.status.as_str(), "approved" | "posted") {
        let mut total = Num::default();
        for item in &row.line_items {
            total = total.plus(item_amount(item, "amount")?)?;
        }
        if total.compare(net)?.is_ne() {
            let difference = net.minus(total)?;
            let message = format!(
                "The lines add up to {}, the invoice is {} net; {} is not allocated.",
                plain(total),
                plain(net),
                plain(difference)
            );
            let mut error = problem(true, "split_sum", message, "line_items");
            error.params = json!({ "total": plain(total), "net": plain(net), "difference": plain(difference) });
            found.push(error);
        }
    }
    Ok(found)
}

#[derive(Serialize, Default)]
struct Proposal {
    expense_account: Option<String>,
    tax_account: Option<String>,
    payable_account: Option<String>,
    cost_code: Option<String>,
    confidence: f64,
    rationale: Vec<String>,
    rationale_keys: Vec<Value>,
}

impl Proposal {
    fn note(&mut self, key: &str, text: String, params: Value) {
        self.rationale.push(text);
        self.rationale_keys.push(json!({ "key": key, "params": params }));
    }
}

#[derive(FromRow)]
struct Account {
    account_code: String,
    name: String,
    account_type: String,
}

fn first<'a>(accounts: &'a [Account], kind: Option<&str>, names: &[&str], codes: &[&str]) -> Option<&'a Account> {
    let of = |account: &&Account| kind.is_none_or(|kind| account.account_type == kind);
    codes
        .iter()
        .find_map(|code| accounts.iter().find(|account| account.account_code.starts_with(code)))
        .or_else(|| {
            names.iter().find_map(|name| accounts.iter().filter(of).find(|a| a.name.to_lowercase().contains(name)))
        })
        .or_else(|| kind.and_then(|_| accounts.iter().find(of)))
}

/// `logic.propose_booking` over the active chart of the project.
async fn propose(db: &mut PgConnection, row: &Capture) -> Result<Proposal, Stop> {
    let accounts: Vec<Account> = sqlx::query_as(
        "SELECT account_code, name, account_type FROM oe_finance_ledger_account \
         WHERE (project_id = $1 OR project_id IS NULL) AND is_active ORDER BY account_code",
    )
    .bind(&row.project_id.0)
    .fetch_all(db)
    .await?;
    let mut proposal = Proposal { cost_code: row.booking_cost_code.clone(), ..Proposal::default() };
    if accounts.is_empty() {
        let text = "No chart of accounts is seeded yet - seed the default chart to enable booking.";
        proposal.note("finance.inbox.why_no_chart", text.into(), json!({}));
        return Ok(proposal);
    }
    let mut words = Vec::with_capacity(row.line_items.len());
    for item in &row.line_items {
        words.push(match item.get("description") {
            None => "",
            Some(Value::String(text)) => text,
            Some(_) => return Err(Stop::Forward("a description that is not a text")),
        });
    }
    let haystack = format!("{} {}", row.supplier_name, words.join(" ")).to_lowercase();
    let has = |needles: &[&str]| needles.iter().any(|needle| haystack.contains(needle));
    let mut expense = None;
    let mut defaulted = false;
    if has(&["subcontract", "sub-contract", "nachunternehmer", "sub "]) {
        expense = first(&accounts, None, &["subcontractor"], &["5030"]);
        if expense.is_some() {
            let text = "Matched 'subcontractor' in the supplier / description.";
            proposal.note("finance.inbox.why_subcontractor", text.into(), json!({}));
        }
    } else if has(&["material", "supply", "supplies", "concrete", "steel", "timber"]) {
        expense = first(&accounts, None, &["direct materials", "materials"], &["5020"]);
        if expense.is_some() {
            let text = "Matched a materials keyword in the supplier / description.";
            proposal.note("finance.inbox.why_materials", text.into(), json!({}));
        }
    }
    if expense.is_none() {
        expense = first(&accounts, Some("expense"), &["cost of construction", "cogs", "cost of"], &["5000"]);
        if let Some(account) = expense {
            defaulted = true;
            let label = format!("{} {}", account.account_code, account.name);
            let text = format!("Defaulted the cost to expense account {label}.");
            proposal.note("finance.inbox.why_default_expense", text, json!({ "account": label }));
        }
    }
    let payable = first(&accounts, Some("liability"), &["accounts payable", "payable", "creditor"], &["2000"]);
    if let Some(account) = payable {
        let label = format!("{} {}", account.account_code, account.name);
        let text = format!("Credit to {label}.");
        proposal.note("finance.inbox.why_credit", text, json!({ "account": label }));
    }
    let has_tax = decimal(&row.amount_tax).map(|tax| tax.is_positive() && !tax.is_zero())?;
    let mut tax = None;
    if has_tax {
        let names = ["input vat", "vat recoverable", "input tax", "taxes payable", "vat", "tax"];
        tax = first(&accounts, None, &names, &["2300"]);
        if let Some(account) = tax {
            let label = format!("{} {}", account.account_code, account.name);
            let text = format!("Recoverable tax to {label}.");
            proposal.note("finance.inbox.why_tax", text, json!({ "account": label }));
        }
    }
    proposal.expense_account = expense.map(|a| a.account_code.clone());
    proposal.payable_account = payable.map(|a| a.account_code.clone());
    proposal.tax_account = tax.map(|a| a.account_code.clone());
    // In hundredths, so no float adds up.
    let mut score: u32 = match expense {
        Some(_) if defaulted => 35,
        Some(_) => 50,
        None => 0,
    };
    if payable.is_some() {
        score += 30;
    }
    if !has_tax || tax.is_some() {
        score += 20;
    }
    proposal.confidence = f64::from(score.min(95)) / 100.0;
    Ok(proposal)
}

/// `_detailed_response`: the row with its checks and, while it may still be booked, a proposal.
async fn detailed(db: &mut PgConnection, mut row: Capture) -> Result<Capture, Stop> {
    let booking = Booking {
        expense: row.booking_expense_account.as_deref(),
        payable: row.booking_payable_account.as_deref(),
        tax: row.booking_tax_account.as_deref(),
        cost_code: row.booking_cost_code.as_deref(),
        project: &row.booking_project_id.as_ref().unwrap_or(&row.project_id).0,
    };
    let found = check(&mut *db, &row, &booking, false).await?;
    if row.open() {
        row.booking_proposal = Some(propose(db, &row).await?);
    }
    row.validation = found;
    Ok(row)
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let status = ctx.query("status").filter(|status| !status.is_empty());
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(200);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_finance_captured_invoice WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)",
    )
    .bind(project)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items: Vec<Capture> = sqlx::query_as(LISTED)
        .bind(project)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    items.iter_mut().try_for_each(Capture::fill)?;
    Reply::json(&json!({ "items": items, "total": total }))
}

/// The row, once the user may open its project.
async fn reach(ctx: &Ctx, user: &Principal, db: &mut PgConnection, query: &'static str) -> Result<Capture, Stop> {
    let id = ctx.id("capture_id")?;
    let row: Option<Capture> = sqlx::query_as(query).bind(id).fetch_optional(db).await?;
    let mut row = row.ok_or(MISSING)?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    row.fill()?;
    Ok(row)
}

/// The same for a read, which holds no connection while the project is checked: both come from one pool.
async fn found(ctx: &Ctx, user: &Principal) -> Result<Capture, Stop> {
    let id = ctx.id("capture_id")?;
    let row: Option<Capture> = sqlx::query_as(BY_ID).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut row = row.ok_or(MISSING)?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    row.fill()?;
    Ok(row)
}

async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let row = found(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    Reply::json(&detailed(&mut db, row).await?)
}

/// A suggestion only: nothing is written.
async fn suggest(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = reach(&ctx, &user, change.db(), BY_ID).await?;
    let reply = Reply::json(&propose(change.db(), &row).await?)?;
    Ok(change.done(reply, History::Silent("a suggestion changes nothing"), Events::Silent(QUIET)))
}

/// `verify_archive` for a row that was never sealed and keeps no file. The rest is Python's.
async fn verify(ctx: Ctx, user: Principal) -> Outcome {
    let row = found(&ctx, &user).await?;
    if row.archive_hash.is_some() || row.has_document {
        return Err(Stop::Forward("the seal and the file are Python's to check"));
    }
    Reply::json(&json!({
        "id": row.id,
        "sealed": false,
        "document_present": false,
        "document_intact": null,
        "booking_intact": false,
        "overall_intact": false,
        "content_sha256": row.content_sha256,
        "recomputed_document_sha256": null,
        "archive_hash": null,
        "recomputed_archive_hash": null,
        "retention_until": row.retention_until,
        "message": "This record is not posted yet, so it has not been sealed.",
    }))
}

/// `_snapshot`
fn snapshot(row: &Capture) -> Result<Value, Stop> {
    Ok(json!({
        "status": row.status,
        "supplier_name": row.supplier_name,
        "invoice_number": row.invoice_number,
        "amount_net": plain(decimal(&row.amount_net)?),
        "amount_tax": plain(decimal(&row.amount_tax)?),
        "amount_gross": plain(decimal(&row.amount_gross)?),
        "currency_code": row.currency_code,
        "expense_account": row.booking_expense_account,
        "payable_account": row.booking_payable_account,
    }))
}

fn logged(row: &Capture, action: &'static str, metadata: Map<String, Value>) -> Entry {
    let mut entry = Entry::of(Activity {
        entity_type: "finance_captured_invoice",
        entity_id: row.id.0.clone(),
        action,
        module: Some("finance"),
        metadata,
    });
    entry.parent = Some(("project", row.project_id.0.clone()));
    entry
}

async fn answer(change: &mut Change, row: Capture) -> Outcome {
    let row = detailed(change.db(), row).await?;
    Reply::json(&row)
}

fn history(entry: Entry) -> History {
    History::Full(Box::new(entry))
}

const QUIET: &str = "the inbox publishes no event here";

/// One line of the draft as it was sent.
struct Line {
    sent: Map<String, Value>,
    allocated: bool,
}

const LINE: [&str; 8] =
    ["description", "quantity", "unit_rate", "amount", "cost_code", "project_id", "cost_type", "ledger_account_code"];

fn line(value: &Value) -> Option<Line> {
    let object = value.as_object()?;
    let mut sent = Map::new();
    let mut allocated = false;
    for (at, name) in LINE.iter().enumerate() {
        let Some(value) = object.get(*name) else { continue };
        if value.is_null() && at >= 4 {
            continue;
        }
        let text = value.as_str()?.trim();
        match at {
            0 if text.chars().count() <= 500 => {}
            1..=3 if text.chars().count() <= 50 && Num::read(text).ok()?.is_some() => {}
            4 if text.chars().count() <= 100 => {}
            // Where a line goes is Python's to judge.
            5..=7 => allocated = true,
            _ => return None,
        }
        sent.insert((*name).to_owned(), json!(text));
    }
    Some(Line { sent, allocated })
}

impl Line {
    /// `model_dump()` of a new row: every field, the unsent ones with their defaults.
    fn whole(mut self) -> Value {
        let defaults = [json!(""), json!("1"), json!("0"), json!("0")];
        let all: Map<String, Value> = LINE
            .iter()
            .enumerate()
            .map(|(at, name)| {
                let default = || defaults.get(at).cloned().unwrap_or(Value::Null);
                ((*name).to_owned(), self.sent.remove(*name).unwrap_or_else(default))
            })
            .collect();
        Value::Object(all)
    }
}

fn dated(text: &str) -> bool {
    let bytes = text.as_bytes();
    text.is_empty()
        || (bytes.len() == 10
            && bytes.iter().enumerate().all(|(at, b)| if at == 4 || at == 7 { *b == b'-' } else { b.is_ascii_digit() }))
}

fn day(value: &Value) -> Option<String> {
    body::stripped(0, 20)(value).filter(|text| dated(text))
}

/// A non-negative amount, kept as typed.
fn owed(value: &Value) -> Option<String> {
    let text = body::stripped(0, 50)(value)?;
    let number = Num::read(&text).ok()??;
    (!number.is_negative()).then_some(text)
}

struct Manual {
    project_id: String,
    doc_kind: String,
    supplier_name: String,
    supplier_tax_id: Option<String>,
    supplier_contact_id: Option<String>,
    category: Option<String>,
    invoice_number: String,
    invoice_date: String,
    due_date: Option<String>,
    currency_code: String,
    amounts: [String; 3],
    po_reference: Option<String>,
    line_items: Vec<Line>,
}

impl Input for Manual {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |name: &str, most| fields.get(name, body::stripped(0, most))?.or(String::new());
        let amount = |name: &str| fields.get(name, owed)?.or("0".to_owned());
        Ok(Self {
            project_id: fields.get("project_id", body::id)?.required()?,
            doc_kind: fields.get("doc_kind", body::one_of(&["invoice", "delivery_note"]))?.or("invoice".to_owned())?,
            supplier_name: text("supplier_name", 255)?,
            supplier_tax_id: fields.get("supplier_tax_id", body::stripped(0, 60))?.optional(),
            supplier_contact_id: fields.get("supplier_contact_id", body::stripped(0, 36))?.optional(),
            category: fields.get("category", body::one_of(&CATEGORIES))?.optional(),
            invoice_number: text("invoice_number", 100)?,
            invoice_date: fields.get("invoice_date", day)?.or(String::new())?,
            due_date: fields.get("due_date", day)?.optional(),
            currency_code: text("currency_code", 10)?,
            amounts: [amount("amount_net")?, amount("amount_tax")?, amount("amount_gross")?],
            po_reference: fields.get("po_reference", body::stripped(0, 100))?.optional(),
            line_items: fields.get("line_items", body::list(0, 10_000, line))?.or(Vec::new())?,
        })
    }
}

/// Whether `_resolve_po_reference` would find an order to link.
async fn ordered(db: &mut PgConnection, project: &str, reference: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_procurement_po WHERE project_id = $1 AND lower(po_number) = lower($2))",
    )
    .bind(project)
    .bind(reference)
    .fetch_one(db)
    .await?)
}

async fn manual(ctx: Ctx, user: Principal, new: Manual, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project_id, &user, Rule::Shared).await?;
    if new.supplier_contact_id.as_deref().is_some_and(|id| !id.is_empty()) {
        return Err(Stop::Forward("the contact book says who may pick a supplier"));
    }
    if new.line_items.iter().any(|item| item.allocated) {
        return Err(Stop::Forward("lines allocated over projects or accounts"));
    }
    let currency = new.currency_code.to_uppercase();
    if currency.is_empty() {
        return Err(Stop::Forward("Python picks the assumed currency"));
    }
    let reference = new.po_reference.as_deref().map(str::trim).filter(|text| !text.is_empty());
    if let Some(reference) = reference
        && ordered(change.db(), &new.project_id, reference).await?
    {
        return Err(Stop::Forward("the order is linked by Python"));
    }
    let id = new_id();
    let [net, tax, gross] = &new.amounts;
    let (net, tax, gross) = (plain(decimal(net)?), plain(decimal(tax)?), plain(decimal(gross)?));
    let items: Vec<Value> = new.line_items.into_iter().map(Line::whole).collect();
    let metadata = json!({ "currency": { "source": "user" } });
    sqlx::query(
        "INSERT INTO oe_finance_captured_invoice (id, project_id, doc_kind, direction, status, original_filename, \
         file_size, supplier_name, supplier_tax_id, supplier_contact_id, category, invoice_number, invoice_date, \
         due_date, currency_code, amount_net, amount_tax, amount_gross, line_items, po_reference, extraction_engine, \
         field_confidence, created_by, metadata, created_at, updated_at) \
         VALUES ($1, $2, $3, 'payable', 'captured', '', 0, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::numeric, \
         $13::text::numeric, $14::text::numeric, $15::text::json, $16, 'manual', '{}'::json, $17, '{}'::json, \
         clock_timestamp(), clock_timestamp())",
    )
    .bind(&id)
    .bind(&new.project_id)
    .bind(&new.doc_kind)
    .bind(&new.supplier_name)
    .bind(new.supplier_tax_id.as_deref())
    .bind(new.supplier_contact_id.as_deref())
    .bind(new.category.as_deref())
    .bind(&new.invoice_number)
    .bind(&new.invoice_date)
    .bind(new.due_date.as_deref())
    .bind(&new.currency_code)
    .bind(&net)
    .bind(&tax)
    .bind(&gross)
    .bind(json::dumps(&Value::Array(items.clone())))
    .bind(reference)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    // Python inserts what was typed, then names the currency's source in a second statement.
    sqlx::query(
        "UPDATE oe_finance_captured_invoice SET currency_code = $2, metadata = $3::text::json, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&id)
    .bind(&currency)
    .bind(json::dumps(&metadata))
    .execute(change.db())
    .await?;
    let mut row: Capture = sqlx::query_as(BY_ID).bind(&id).fetch_one(change.db()).await?;
    row.fill()?;
    // Python answers the row it holds, so the amounts keep the places they were typed with.
    (row.amount_net, row.amount_tax, row.amount_gross) = (net, tax, gross);
    // And the lines in the order they were sent, which the column does not keep.
    row.line_items = items;
    let mut metadata = Map::new();
    metadata.insert("engine".into(), json!("manual"));
    let mut entry = logged(&row, "captured", metadata);
    entry.to = Some("captured".into());
    let reply = answer(&mut change, row).await?.created();
    Ok(change.done(reply, history(entry), Events::Silent(QUIET)))
}

/// `None` is a field that was not sent; `Some(None)` was sent as null.
struct Draft {
    texts: [Option<Option<String>>; 5],
    category: Option<Option<String>>,
    supplier_contact_id: Option<Option<String>>,
    currency_code: Option<Option<String>>,
    confirmed: bool,
    amounts: [Option<Option<String>>; 3],
    po_reference: Option<Option<String>>,
    line_items: Option<Option<Vec<Line>>>,
}

fn currency(value: &Value) -> Option<String> {
    let text = body::stripped(0, 10)(value)?;
    (text.is_empty() || (text.len() == 3 && text.bytes().all(|b| b.is_ascii_alphabetic()))).then_some(text)
}

impl Input for Draft {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |name: &str, most| Ok::<_, Stop>(fields.get(name, body::stripped(0, most))?.sent());
        let amount = |name: &str| Ok::<_, Stop>(fields.get(name, owed)?.sent());
        Ok(Self {
            texts: [
                text("supplier_name", 255)?,
                text("supplier_tax_id", 60)?,
                text("invoice_number", 100)?,
                fields.get("invoice_date", day)?.sent(),
                fields.get("due_date", day)?.sent(),
            ],
            category: fields.get("category", body::one_of(&CATEGORIES))?.sent(),
            supplier_contact_id: text("supplier_contact_id", 36)?,
            currency_code: fields.get("currency_code", currency)?.sent(),
            confirmed: fields.get("currency_confirmed", body::flag)?.optional().unwrap_or(false),
            amounts: [amount("amount_net")?, amount("amount_tax")?, amount("amount_gross")?],
            po_reference: text("po_reference", 100)?,
            line_items: fields.get("line_items", body::list(0, 10_000, line))?.sent(),
        })
    }
}

async fn update(ctx: Ctx, user: Principal, draft: Draft, mut change: Change) -> Result<Written, Stop> {
    let mut row = reach(&ctx, &user, change.db(), LOCKED).await?;
    if matches!(row.status.as_str(), "approved" | "posted") {
        return Err(Stop::Forward("Python words the read-only row"));
    }
    let before = snapshot(&row)?;
    let mut changed = false;
    let Draft { texts, category, supplier_contact_id, currency_code, confirmed, amounts, po_reference, line_items } =
        draft;
    let [name, tax_id, number, date, due] = texts.map(Option::flatten);
    let mut set = |target: &mut String, value: Option<String>| {
        if let Some(value) = value {
            changed |= *target != value;
            *target = value;
        }
    };
    set(&mut row.supplier_name, name);
    set(&mut row.invoice_number, number);
    set(&mut row.invoice_date, date);
    for (target, value) in [(&mut row.supplier_tax_id, tax_id), (&mut row.due_date, due)] {
        if value.is_some() {
            changed |= *target != value;
            *target = value;
        }
    }
    if let Some(category) = category {
        changed |= row.category != category;
        row.category = category;
    }
    let mut picked = false;
    if let Some(contact) = supplier_contact_id {
        match contact.filter(|id| !id.is_empty()) {
            None => {
                changed |= row.supplier_contact_id.is_some();
                row.supplier_contact_id = None;
            }
            Some(contact) if row.supplier_contact_id.as_deref() == Some(contact.as_str()) => picked = true,
            Some(_) => return Err(Stop::Forward("the contact book says who may pick a supplier")),
        }
    }
    let current = row.currency_code.trim().to_uppercase();
    let code = currency_code.flatten().map_or_else(|| current.clone(), |code| code.trim().to_uppercase());
    if code != current || (!code.is_empty() && confirmed) {
        let mut metadata = row.metadata.clone();
        let map = metadata.as_object_mut().ok_or(Stop::Forward("metadata that is not an object"))?;
        map.shift_remove("currency");
        if !code.is_empty() {
            map.insert("currency".into(), json!({ "source": "user" }));
        }
        changed |= row.currency_code != code || row.metadata != metadata;
        row.currency_code = code;
        row.metadata = metadata;
        row.currency_source = row.metadata["currency"]["source"].clone();
        row.currency_assumed = false;
    } else if picked
        && (row.currency_code.trim().is_empty()
            || row.currency_source.as_str().is_some_and(|source| ASSUMED.contains(&source)))
    {
        return Err(Stop::Forward("Python picks the assumed currency again"));
    }
    let targets = [&mut row.amount_net, &mut row.amount_tax, &mut row.amount_gross];
    for (target, value) in targets.into_iter().zip(amounts) {
        if let Some(value) = value.flatten() {
            let number = decimal(&value)?;
            changed |= decimal(target)?.compare(number)?.is_ne();
            *target = plain(number);
        }
    }
    if let Some(Some(lines)) = line_items {
        if lines.iter().any(|item| item.allocated) {
            return Err(Stop::Forward("lines allocated over projects or accounts"));
        }
        let lines: Vec<Value> = lines.into_iter().map(|item| Value::Object(item.sent)).collect();
        changed |= row.line_items != lines;
        row.line_items = lines;
    }
    if let Some(reference) = po_reference.flatten() {
        let reference = Some(reference.trim().to_owned()).filter(|text| !text.is_empty());
        changed |= row.po_reference != reference;
        row.po_reference = reference;
        if let (None, Some(reference)) = (&row.purchase_order_id, &row.po_reference)
            && ordered(change.db(), &row.project_id.0, reference).await?
        {
            return Err(Stop::Forward("the order is linked by Python"));
        }
    }
    if changed {
        row.updated_at = sqlx::query_scalar(AssertSqlSafe(format!(
            "UPDATE oe_finance_captured_invoice c SET supplier_name = $2, supplier_tax_id = $3, invoice_number = $4, \
             invoice_date = $5, due_date = $6, category = $7, supplier_contact_id = $8, currency_code = $9, \
             amount_net = $10::text::numeric, amount_tax = $11::text::numeric, amount_gross = $12::text::numeric, \
             line_items = $13::text::json, po_reference = $14, metadata = $15::text::json, \
             updated_at = clock_timestamp() WHERE c.id = $1 RETURNING {}",
            moment!("c.updated_at")
        )))
        .bind(&row.id.0)
        .bind(&row.supplier_name)
        .bind(row.supplier_tax_id.as_deref())
        .bind(&row.invoice_number)
        .bind(&row.invoice_date)
        .bind(row.due_date.as_deref())
        .bind(row.category.as_deref())
        .bind(row.supplier_contact_id.as_deref())
        .bind(&row.currency_code)
        .bind(&row.amount_net)
        .bind(&row.amount_tax)
        .bind(&row.amount_gross)
        .bind(json::dumps(&Value::Array(row.line_items.clone())))
        .bind(row.po_reference.as_deref())
        .bind(json::dumps(&row.metadata))
        .fetch_one(change.db())
        .await?;
    }
    let mut entry = logged(&row, "updated", Map::new());
    entry.before = Some(before);
    entry.after = Some(snapshot(&row)?);
    let reply = answer(&mut change, row).await?;
    Ok(change.done(reply, history(entry), Events::Silent(QUIET)))
}

/// `_require_transition`
fn step(from: &str, to: &str) -> Result<(), Stop> {
    let allowed: &[&str] = match from {
        "captured" => &["coded", "queried", "rejected"],
        "coded" => &["approved", "captured", "queried", "rejected"],
        "approved" => &["posted", "coded", "rejected"],
        "queried" => &["captured", "coded", "rejected"],
        "rejected" => &["captured"],
        _ => &[],
    };
    if allowed.contains(&to) {
        return Ok(());
    }
    Err(Refusal::new(http::StatusCode::CONFLICT, json!(format!("Cannot move a '{from}' invoice to '{to}'."))).into())
}

struct Booked {
    expense: String,
    payable: String,
    tax: Option<String>,
    cost_code: Option<String>,
    project: Option<String>,
}

impl Input for Booked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            expense: fields.get("expense_account", body::stripped(1, 100))?.required()?,
            payable: fields.get("payable_account", body::stripped(1, 100))?.required()?,
            tax: fields.get("tax_account", body::stripped(0, 100))?.optional(),
            cost_code: fields.get("cost_code", body::stripped(0, 100))?.optional(),
            project: fields.get("booking_project_id", body::id)?.optional(),
        })
    }
}

async fn code(ctx: Ctx, user: Principal, booked: Booked, mut change: Change) -> Result<Written, Stop> {
    let mut row = reach(&ctx, &user, change.db(), LOCKED).await?;
    if booked.project.as_deref().is_some_and(|project| project != row.project_id.0) {
        return Err(Stop::Forward("a booking into another project"));
    }
    step(&row.status, "coded")?;
    if row.status == "approved" {
        return Err(Stop::Forward("the payable of an approved row is withdrawn"));
    }
    let booking = Booking {
        expense: Some(&booked.expense),
        payable: Some(&booked.payable),
        tax: booked.tax.as_deref(),
        cost_code: booked.cost_code.as_deref(),
        project: &row.project_id.0,
    };
    if check(change.db(), &row, &booking, true).await?.iter().any(|found| found.severity == "error") {
        return Err(REFUSED);
    }
    let from = std::mem::replace(&mut row.status, "coded".into());
    row.booking_expense_account = Some(booked.expense.clone());
    row.booking_payable_account = Some(booked.payable.clone());
    row.booking_tax_account = booked.tax;
    row.booking_cost_code = booked.cost_code;
    row.booking_project_id = Some(row.project_id.clone());
    row.updated_at = sqlx::query_scalar(AssertSqlSafe(format!(
        "UPDATE oe_finance_captured_invoice c SET status = 'coded', booking_expense_account = $2, \
         booking_payable_account = $3, booking_tax_account = $4, booking_cost_code = $5, booking_project_id = $6, \
         updated_at = clock_timestamp() WHERE c.id = $1 RETURNING {}",
        moment!("c.updated_at")
    )))
    .bind(&row.id.0)
    .bind(&booked.expense)
    .bind(&booked.payable)
    .bind(row.booking_tax_account.as_deref())
    .bind(row.booking_cost_code.as_deref())
    .bind(&row.project_id.0)
    .fetch_one(change.db())
    .await?;
    let mut metadata = Map::new();
    metadata.insert("expense".into(), json!(booked.expense));
    metadata.insert("payable".into(), json!(booked.payable));
    let mut entry = logged(&row, "coded", metadata);
    entry.from = Some(from);
    entry.to = Some("coded".into());
    let reply = answer(&mut change, row).await?;
    Ok(change.done(reply, history(entry), Events::Silent(QUIET)))
}

/// A change of state that keeps at most one text.
async fn moved(
    ctx: &Ctx,
    user: &Principal,
    mut change: Change,
    to: &'static str,
    action: &'static str,
    note: Option<String>,
) -> Result<Written, Stop> {
    let mut row = reach(ctx, user, change.db(), LOCKED).await?;
    step(&row.status, to)?;
    if row.status == "approved" {
        return Err(Stop::Forward("the payable of an approved row is withdrawn"));
    }
    let from = std::mem::replace(&mut row.status, to.into());
    match to {
        "rejected" => row.rejected_reason.clone_from(&note),
        "queried" => row.queried_note.clone_from(&note),
        _ => {}
    }
    row.updated_at = sqlx::query_scalar(AssertSqlSafe(format!(
        "UPDATE oe_finance_captured_invoice c SET status = $2, rejected_reason = $3, queried_note = $4, \
         updated_at = clock_timestamp() WHERE c.id = $1 RETURNING {}",
        moment!("c.updated_at")
    )))
    .bind(&row.id.0)
    .bind(to)
    .bind(row.rejected_reason.as_deref())
    .bind(row.queried_note.as_deref())
    .fetch_one(change.db())
    .await?;
    let mut entry = logged(&row, action, Map::new());
    entry.from = Some(from);
    entry.to = Some(to.into());
    entry.reason = note;
    let reply = answer(&mut change, row).await?;
    Ok(change.done(reply, history(entry), Events::Silent(QUIET)))
}

struct Reason(String);

impl Input for Reason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("reason", body::stripped(1, 2000))?.required()?))
    }
}

struct Note(String);

impl Input for Note {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("note", body::stripped(1, 2000))?.required()?))
    }
}

async fn reject(ctx: Ctx, user: Principal, reason: Reason, change: Change) -> Result<Written, Stop> {
    moved(&ctx, &user, change, "rejected", "rejected", Some(reason.0)).await
}

async fn send_back(ctx: Ctx, user: Principal, note: Note, change: Change) -> Result<Written, Stop> {
    moved(&ctx, &user, change, "queried", "queried", Some(note.0)).await
}

async fn reopen(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    moved(&ctx, &user, change, "captured", "reopened", None).await
}
