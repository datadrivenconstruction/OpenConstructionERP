//! What a payment that settles an invoice does: `FinanceService.pay_invoice` with the budget sync and
//! `CostSpineService.post_actual_to_budget_line`. Whatever only Python can judge forwards the request.

use std::collections::HashMap;

use oe_core::{Activity, Event, History, Stop, new_id, num::Num, registry::Currencies};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use sqlx::PgConnection;

use crate::{
    budget_sync,
    committed::{dec, id_of, json_of},
};

/// What the caller adds to its history and events once an invoice is paid.
pub(crate) struct Paid {
    pub(crate) history: History,
    pub(crate) events: Vec<Event>,
}

const SYNONYMS: &str = include_str!("../../../../backend/app/core/country_data/cost_type_synonyms.json");
const COST_TYPES: [&str; 5] = ["labor", "material", "equipment", "subcontractor", "other"];
const POSTED: &str = "costmodel.budget_line.actual_posted";
const MARKER: &str = "actual_posting_auto";
/// `datetime.now(UTC).isoformat()`.
const STAMP: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
    'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', '') || '+00:00'";

/// `_ALIASES`: the neutral spellings and those of `cost_type_synonyms.json`.
fn aliases() -> Result<HashMap<String, &'static str>, Stop> {
    let neutral: [(&str, &[&str]); 5] = [
        ("labor", &["labor", "labour", "work", "worker", "workers", "crew", "operator", "operators"]),
        ("material", &["material", "materials", "mat"]),
        (
            "equipment",
            &["equipment", "machinery", "machine", "machines", "mechanism", "mechanisms", "plant", "tool", "tools"],
        ),
        ("subcontractor", &["subcontractor", "subcontractors", "subcontract", "sub"]),
        ("other", &["other", "electricity", "misc", "miscellaneous"]),
    ];
    let mut found: HashMap<String, &'static str> = HashMap::new();
    for (cost_type, spellings) in neutral {
        found.extend(spellings.iter().map(|spelling| ((*spelling).to_owned(), cost_type)));
    }
    let data: Map<String, Value> =
        serde_json::from_str(SYNONYMS).map_err(|_| Stop::Forward("a synonym file Python reads"))?;
    for (language, rows) in &data {
        let Some(rows) = rows.as_object().filter(|_| !language.starts_with('_')) else { continue };
        for (cost_type, spellings) in rows {
            let Some(cost_type) = COST_TYPES.iter().find(|known| *known == cost_type) else { continue };
            let spellings = spellings.as_array().into_iter().flatten().filter_map(Value::as_str);
            found.extend(spellings.map(|spelling| (spelling.trim().to_lowercase(), *cost_type)));
        }
    }
    Ok(found)
}

/// The category a posting lands on, `None` for one the spine refuses.
fn category(aliases: &HashMap<String, &'static str>, raw: &str) -> Option<String> {
    let trimmed = raw.trim().to_lowercase();
    let found = aliases.get(&trimmed.replace(['-', ' '], "_")).map(|found| (*found).to_owned()).unwrap_or(trimmed);
    let known =
        found.is_empty() || COST_TYPES.contains(&found.as_str()) || found == "overhead" || found == "contingency";
    known.then_some(found)
}

/// The project's currency as stored and its rates, `_project_fx_map`.
struct Base {
    stored: String,
    code: String,
    rates: HashMap<String, String>,
    places: u32,
}

async fn base(db: &mut PgConnection, currencies: &Currencies, project: &str) -> Result<Base, Stop> {
    let found: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(db)
            .await?;
    let (stored, raw) = found.unwrap_or_default();
    let stored = stored.unwrap_or_default();
    let code = stored.trim().to_uppercase();
    let mut rates = HashMap::new();
    if let Value::Array(entries) = json_of(raw.as_deref())? {
        for entry in entries.iter().filter_map(Value::as_object) {
            let text = |key: &str| match entry.get(key) {
                None | Some(Value::Null) => Ok(String::new()),
                Some(Value::String(text)) => Ok(text.trim().to_owned()),
                Some(_) => Err(Stop::Forward("a rate that is no text")),
            };
            let (currency, rate) = (text("code")?.to_uppercase(), text("rate")?);
            if !currency.is_empty() && !rate.is_empty() {
                rates.insert(currency, rate);
            }
        }
    }
    let places = currencies.minor_units(&code);
    Ok(Base { stored, code, rates, places })
}

impl Base {
    /// `_convert_to_base` of one amount: a currency with no rate keeps its own figure.
    fn convert(&self, amount: Num, currency: &str) -> Result<Num, Stop> {
        let code = currency.trim().to_uppercase();
        let mut value = amount;
        if !code.is_empty() && code != self.code {
            if let Some(rate) = self.rates.get(&code) {
                let rate = Num::read(rate)?.ok_or(Stop::Forward("a rate Python reads"))?;
                if rate.is_positive() {
                    value = value.times(rate)?;
                }
            }
        }
        value.round(self.places)
    }
}

struct Posting<'a> {
    project: &'a str,
    cost_line: Option<&'a str>,
    category: &'a str,
    amount: Num,
    currency: &'a str,
    source: String,
}

/// `post_actual_to_budget_line` for a paid invoice. A posting Python refuses, or already holds, is `None`.
async fn post(
    db: &mut PgConnection,
    aliases: &HashMap<String, &'static str>,
    base: &Base,
    sent: Posting<'_>,
) -> Result<Option<Event>, Stop> {
    if base.stored.is_empty() {
        return Ok(None);
    }
    let mut account: Option<String> = None;
    if let Some(cost_line) = sent.cost_line {
        let found: Option<(String, Option<String>)> =
            sqlx::query_as("SELECT project_id, control_account_id FROM oe_costmodel_cost_line WHERE id = $1")
                .bind(cost_line)
                .fetch_optional(&mut *db)
                .await?;
        match found {
            Some((project, control)) if project == sent.project => account = control,
            _ => return Ok(None),
        }
    }
    let Some(kind) = category(aliases, sent.category) else { return Ok(None) };
    let found: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_costmodel_budget_line WHERE project_id = $1 AND category = $2 \
         AND cost_line_id IS NOT DISTINCT FROM $3 ORDER BY created_at LIMIT 1",
    )
    .bind(sent.project)
    .bind(&kind)
    .bind(sent.cost_line)
    .fetch_optional(&mut *db)
    .await?;
    let amount = sent.amount.round_even(2)?;
    let posted_at: String = sqlx::query_scalar(STAMP).fetch_one(&mut *db).await?;
    let digest = Sha256::digest(format!("invoice_paid:{}", sent.source).as_bytes());
    let key: String = digest.iter().take(8).map(|byte| format!("{byte:02x}")).collect();
    let entry = json!({
        "source_kind": "invoice_paid",
        "source_ref": sent.source,
        "idempotency_key": key,
        "amount": amount.to_string(),
        "currency": sent.currency,
        "posted_at": posted_at,
    });
    let (line, line_cost, line_category) = match found {
        None => {
            let line = new_id();
            sqlx::query(
                "INSERT INTO oe_costmodel_budget_line (id, project_id, cost_line_id, control_account_id, category, \
                 description, planned_amount, committed_amount, actual_amount, forecast_amount, currency, \
                 overrun_alert_threshold_pct, metadata) VALUES ($1, $2, $3, $4, $5, 'Actual cost (auto)', '0', '0', \
                 $6, '0', $7, '0', $8::text::json)",
            )
            .bind(&line)
            .bind(sent.project)
            .bind(sent.cost_line)
            .bind(account.as_deref())
            .bind(&kind)
            .bind(amount.to_string())
            .bind(&base.stored)
            .bind(json!({ "kind": MARKER, "postings": [entry] }).to_string())
            .execute(&mut *db)
            .await?;
            (line, sent.cost_line.map(str::to_owned), kind)
        }
        Some(line) => {
            // The lock keeps two postings to one line from losing each other's amount.
            let (cost_line, kind, actual, metadata): (Option<String>, String, Option<String>, Option<String>) =
                sqlx::query_as(
                    "SELECT cost_line_id, category, actual_amount, metadata::text FROM oe_costmodel_budget_line \
                     WHERE id = $1 FOR UPDATE",
                )
                .bind(&line)
                .fetch_one(&mut *db)
                .await?;
            let mut metadata = match json_of(metadata.as_deref())? {
                Value::Object(map) => map,
                _ => Map::new(),
            };
            let mut postings = metadata.get("postings").and_then(Value::as_array).cloned().unwrap_or_default();
            let held = |posting: &Value| {
                posting["source_kind"] == "invoice_paid" && posting["source_ref"] == sent.source.as_str()
            };
            if postings.iter().any(held) {
                return Ok(None);
            }
            let total = dec(actual.as_deref())?.plus(amount)?.round_even(2)?;
            postings.push(entry);
            metadata.insert("postings".to_owned(), Value::Array(postings));
            if metadata.get("kind").is_none_or(Value::is_null) {
                metadata.insert("kind".to_owned(), MARKER.into());
            }
            sqlx::query(
                "UPDATE oe_costmodel_budget_line SET actual_amount = $2, metadata = $3::text::json, \
                 updated_at = clock_timestamp() WHERE id = $1",
            )
            .bind(&line)
            .bind(total.to_string())
            .bind(Value::Object(metadata).to_string())
            .execute(&mut *db)
            .await?;
            (line, cost_line, kind)
        }
    };
    Ok(Some(Event {
        name: POSTED,
        source_module: "",
        object: format!("budget_line:{line}"),
        data: json!({
            "project_id": sent.project,
            "budget_line_id": line,
            "cost_line_id": line_cost,
            "category": line_category,
            "source_kind": "invoice_paid",
            "source_ref": sent.source,
            "amount": amount.to_string(),
        }),
    }))
}

/// `_post_paid_invoices_to_spine`: every paid supplier invoice of the project, each line once.
async fn post_paid(db: &mut PgConnection, currencies: &Currencies, project: &str) -> Result<Vec<Event>, Stop> {
    let aliases = aliases()?;
    let base = base(db, currencies, project).await?;
    type Invoice = (String, Option<String>, Option<String>, Option<String>);
    let invoices: Vec<Invoice> = sqlx::query_as(
        "SELECT id, currency_code, amount_subtotal::text, metadata::text FROM oe_finance_invoice \
         WHERE project_id = $1 AND status = 'paid' AND invoice_direction = 'payable'",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let mut events = Vec::new();
    for (invoice, currency, net, metadata) in invoices {
        // An inbox invoice put its actual on the spine when it was posted.
        if json_of(metadata.as_deref())?["source"] == "invoice_capture" {
            continue;
        }
        let currency = currency.unwrap_or_default();
        type Item = (String, Option<String>, Option<String>, Option<String>, Option<String>);
        let items: Vec<Item> = sqlx::query_as(
            "SELECT id, cost_line_id::text, cost_type, cost_category, amount::text \
             FROM oe_finance_invoice_item WHERE invoice_id = $1",
        )
        .bind(&invoice)
        .fetch_all(&mut *db)
        .await?;
        let headerless = items.is_empty().then(|| ("full".to_owned(), None, None, None, net));
        for (item, cost_line, cost_type, kept, amount) in items.into_iter().chain(headerless) {
            let cost_line = id_of(cost_line.as_deref())?;
            let kind = cost_type.filter(|kind| !kind.is_empty()).or(kept).unwrap_or_default();
            let sent = Posting {
                project,
                cost_line: cost_line.as_deref(),
                category: &kind,
                amount: base.convert(dec(amount.as_deref())?, &currency)?,
                currency: &currency,
                source: format!("{invoice}:{item}"),
            };
            events.extend(post(db, &aliases, &base, sent).await?);
        }
    }
    Ok(events)
}

/// Whether something of the release rules could hold the payable back.
async fn held_back(db: &mut PgConnection, order: Option<&str>, metadata: &Value) -> Result<bool, Stop> {
    let truthy = |value: &Value| match value {
        Value::Null | Value::Bool(false) => false,
        Value::String(text) => !text.is_empty(),
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
        Value::Bool(true) => true,
    };
    if order.is_some_and(|order| !order.is_empty()) || truthy(&metadata["po_id"]) {
        return Ok(true);
    }
    let application = &metadata["payment_application_id"];
    if metadata["source"] != "subcontract_payment_application" || !truthy(application) {
        return Ok(false);
    }
    let Some(application) = id_of(application.as_str())? else {
        return Ok(true);
    };
    let waiver: Option<bool> = sqlx::query_scalar(
        "SELECT a.requires_lien_waiver FROM oe_subcontractors_payment_application p \
         JOIN oe_subcontractors_agreement a ON a.id = p.agreement_id WHERE p.id = $1",
    )
    .bind(application)
    .fetch_optional(db)
    .await?;
    Ok(waiver == Some(true))
}

/// `pay_invoice`: the invoice becomes paid, the budget rows follow, its cost lands on the spine.
pub(crate) async fn pay_invoice(
    db: &mut PgConnection,
    currencies: &Currencies,
    invoice: &str,
    reason: &str,
) -> Result<Paid, Stop> {
    type Found =
        (String, String, Option<String>, String, Option<String>, Option<String>, Option<String>, Option<String>);
    let found: Option<Found> = sqlx::query_as(
        "SELECT project_id, status, invoice_number, invoice_direction, purchase_order_id::text, metadata::text, \
         amount_total::text, currency_code FROM oe_finance_invoice WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(invoice)
    .fetch_optional(&mut *db)
    .await?;
    let (project, status, number, direction, order, metadata, total, currency) =
        found.ok_or(Stop::Forward("Python words that there is no such invoice"))?;
    if !matches!(status.as_str(), "approved" | "sent") {
        return Err(Stop::Forward("Python words that the invoice must be approved first"));
    }
    if direction == "payable" && held_back(db, order.as_deref(), &json_of(metadata.as_deref())?).await? {
        return Err(Stop::Forward("the release rules check an order or a lien waiver"));
    }
    sqlx::query("UPDATE oe_finance_invoice SET status = 'paid', updated_at = clock_timestamp() WHERE id = $1")
        .bind(invoice)
        .execute(&mut *db)
        .await?;
    budget_sync::sync(db, &project).await?;
    let mut events = post_paid(db, currencies, &project).await?;
    events.push(Event {
        name: "invoice.paid",
        source_module: "finance",
        object: format!("invoice:{invoice}"),
        data: json!({
            "project_id": project,
            "invoice_id": invoice,
            "amount_total": total,
            "currency_code": currency.unwrap_or_default(),
        }),
    });
    let mut kept = Map::new();
    kept.insert("invoice_number".to_owned(), json!(number));
    let row = Activity {
        entity_type: "invoice",
        entity_id: invoice.to_owned(),
        action: "status_changed",
        module: None,
        metadata: kept,
    };
    let history = History::Moved { row, from: status, to: "paid".to_owned() }.because(reason);
    Ok(Paid { history, events })
}
