//! Changing a line and a payment application, and raising an application by hand. No history, no
//! event. Refusals are Python's to word.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{amount, id, one_of, record, stripped, whole},
    json, moment, new_id,
    num::Num,
    stored::{Record, failed},
};
use rust_decimal::Decimal;
use serde_json::Value;

use crate::{LineRow, cash, checked, q2};

const REFUSED: Stop = Stop::Forward("Python words this refusal");
const STATUSES: [&str; 4] = ["draft", "submitted", "certified", "paid"];
/// `SPINE_FIELDS`, the figures the cost spine fills in.
const SPINE: [&str; 6] =
    ["budget_cost", "committed_cost", "cost_to_date", "value_to_date", "forecast_cost", "forecast_value"];
/// The money columns of a line, in the order the reader keeps them.
const FIGURES: [&str; 7] = [
    "cost_to_date",
    "value_to_date",
    "accruals",
    "forecast_cost",
    "forecast_value",
    "budget_cost",
    "committed_cost",
];

pub(crate) fn routes(module: Module) -> Module {
    let write = Some("cvr.write");
    let by_record = Access::NoProject { permission: write, reason: "the handler checks the project of the record" };
    let in_body = Access::ProjectInBody { permission: write, rule: Rule::Shared };
    module
        .write_body("update_line", Method::PATCH, "/api/v1/cvr/lines/{line_id}", by_record, State::On, update_line)
        .write_body(
            "create_payment_application",
            Method::POST,
            "/api/v1/cvr/payment-applications/",
            in_body,
            State::On,
            create_application,
        )
        .write_body(
            "update_payment_application",
            Method::PATCH,
            "/api/v1/cvr/payment-applications/{app_id}",
            by_record,
            State::On,
            update_application,
        )
}

fn quiet(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("cost-value reconciliation keeps no history"),
        Events::Silent("and publishes no event for this change"),
    )
}

/// A sum of at least zero, rounded to cents as the service does it.
fn money(value: &Value) -> Option<String> {
    let number = amount(value).filter(|number| !number.is_negative())?;
    number.compare(Num::new(10u128.pow(14), 0)).ok().filter(|order| order.is_lt())?;
    Decimal::from_str_exact(&number.to_string()).ok().map(q2)
}

/// A currency code in the capitals the service stores.
fn currency(value: &Value) -> Option<String> {
    let code = stripped(0, 3)(value)?;
    code.is_ascii().then(|| code.to_ascii_uppercase())
}

/// `dict[str, Any]` of a schema with `str_strip_whitespace`, which strips the keys too.
fn stripped_record(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

/// `YYYY-MM` in ASCII digits.
fn period(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let (year, month) = text.split_once('-')?;
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    let shape = year.len() == 4 && month.len() == 2 && digits(year) && digits(month);
    (shape && ("01"..="12").contains(&month)).then(|| text.to_owned())
}

/// A change of a column that cannot be empty. Python lets a `null` through to the database.
fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        Some(None) => Err(Stop::Forward("a null the column does not take")),
        sent => Ok(sent.flatten()),
    }
}

fn dumped(fields: &Record) -> String {
    json::dumps(&Value::Object(fields.clone()))
}

// Lines.

pub struct LineChange {
    cost_code: Option<String>,
    wbs_id: Option<Option<String>>,
    description: Option<String>,
    /// In the order of `FIGURES`.
    figures: [Option<String>; 7],
    sort_order: Option<i32>,
    currency: Option<String>,
    metadata: Option<Record>,
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let figure = |name: &str| -> Result<Option<String>, Stop> { filled(fields.get(name, money)?) };
        let order = filled(fields.get("sort_order", whole(0, i64::from(i32::MAX)))?)?;
        Ok(Self {
            cost_code: filled(fields.get("cost_code", stripped(0, 100))?)?,
            wbs_id: fields.get("wbs_id", id)?.sent(),
            description: filled(fields.get("description", stripped(0, 500))?)?,
            figures: [
                figure(FIGURES[0])?,
                figure(FIGURES[1])?,
                figure(FIGURES[2])?,
                figure(FIGURES[3])?,
                figure(FIGURES[4])?,
                figure(FIGURES[5])?,
                figure(FIGURES[6])?,
            ],
            sort_order: order.map(i32::try_from).transpose().map_err(|_| Stop::Forward("an order out of reach"))?,
            currency: fields.get("currency", stripped(0, 3))?.optional(),
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

/// `overrides` of a line the cost spine filled in: what a person has changed by hand since.
fn overridden(meta: &mut Record, edited: &[&str]) -> Result<bool, Stop> {
    const ODD: Stop = Stop::Forward("overrides of another form");
    if meta.get("source").and_then(Value::as_str) != Some("cost_spine") || edited.is_empty() {
        return Ok(false);
    }
    let mut names: Vec<String> = match meta.get("overrides") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(items)) => {
            items.iter().map(|item| item.as_str().map(str::to_owned).ok_or(ODD)).collect::<Result<_, _>>()?
        }
        Some(_) => return Err(ODD),
    };
    names.extend(edited.iter().map(|name| (*name).to_owned()));
    names.sort_unstable();
    names.dedup();
    meta.insert("overrides".to_owned(), Value::from(names));
    Ok(true)
}

async fn update_line(ctx: Ctx, user: Principal, sent: LineChange, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?;
    let row: Option<LineRow> = sqlx::query_as(line_sql!("WHERE id = $1 FOR UPDATE OF l"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let mut row = row.ok_or(REFUSED)?;
    let report: Option<(String, String, String)> =
        sqlx::query_as("SELECT project_id, status, currency FROM oe_cvr_report WHERE id = $1 FOR SHARE")
            .bind(&row.report_id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, status, code) = report.ok_or(REFUSED)?;
    checked(&ctx, &user, &project).await?;
    if status == "final" {
        return Err(REFUSED);
    }
    if let Some(line) = sent.currency.as_deref().filter(|line| !line.is_empty()) {
        if !line.is_ascii() || !code.is_ascii() || (!code.trim().is_empty() && !line.eq_ignore_ascii_case(code.trim())) {
            return Err(REFUSED);
        }
    }

    let mut changes = Update::new("oe_cvr_line");
    if let Some(value) = sent.cost_code {
        changes.put("cost_code", value.clone(), "");
        row.cost_code = value;
    }
    if let Some(value) = sent.wbs_id {
        changes.put("wbs_id", value.clone(), "");
        row.wbs_id = value.map(oe_core::stored::Id);
    }
    if let Some(value) = sent.description {
        changes.put("description", value.clone(), "");
        row.description = value;
    }
    let held = [
        &mut row.cost_to_date,
        &mut row.value_to_date,
        &mut row.accruals,
        &mut row.forecast_cost,
        &mut row.forecast_value,
        &mut row.budget_cost,
        &mut row.committed_cost,
    ];
    let mut edited = Vec::new();
    for ((column, new), old) in FIGURES.into_iter().zip(sent.figures).zip(held) {
        let Some(value) = new else { continue };
        changes.put(column, value.clone(), "::text::numeric");
        *old = value;
        if SPINE.contains(&column) {
            edited.push(column);
        }
    }
    if let Some(value) = sent.sort_order {
        changes.put("sort_order", value, "");
        row.sort_order = value;
    }
    let mut meta = json::record(&row.metadata)?;
    let patched = sent.metadata.is_some();
    meta.extend(sent.metadata.unwrap_or_default());
    if overridden(&mut meta, &edited)? || patched {
        let text = dumped(&meta);
        changes.put("metadata", text.clone(), "::text::json");
        row.metadata = text;
    }
    if let Some(at) = changes.run(id, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row.out()?)?;
    Ok(quiet(change, reply))
}

// Payment applications.

/// `net_of_retention`: what is left of the gross sum, never below zero.
fn net(gross: &str, retention: &str) -> Result<String, Stop> {
    let (gross, retention) = (crate::amount(gross)?, crate::amount(retention)?);
    let left = gross.checked_sub(retention).ok_or(Stop::Forward("a sum out of range"))?;
    Ok(q2(left.max(Decimal::ZERO)))
}

pub struct NewApplication {
    project: String,
    period: String,
    number: Option<String>,
    gross: String,
    retention: String,
    currency: String,
    status: String,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewApplication {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("progress_claim_id", id)?.optional().is_some() {
            return Err(Stop::Forward("an application filled in from a progress claim"));
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            period: fields.get("period", period)?.required()?,
            number: fields.get("application_number", stripped(0, 50))?.optional(),
            gross: fields.get("gross_value", money)?.or("0.00".into())?,
            retention: fields.get("retention", money)?.or("0.00".into())?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            status: fields.get("status", one_of(&STATUSES))?.or("draft".into())?,
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

async fn create_application(
    _: Ctx,
    user: Principal,
    new: NewApplication,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = new_id();
    let left = net(&new.gross, &new.retention)?;
    sqlx::query(
        "INSERT INTO oe_cvr_payment_application (id, created_at, updated_at, project_id, period, application_number, \
         gross_value, retention, net_value, currency, status, notes, created_by, metadata) \
         VALUES ($1, now(), now(), $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, $8, $9, $10, \
         $11, $12::text::json)",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.period)
    .bind(&new.number)
    .bind(&new.gross)
    .bind(&new.retention)
    .bind(&left)
    .bind(&new.currency)
    .bind(&new.status)
    .bind(&new.notes)
    .bind(&user.id)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row = cash::held_application(change.db(), &id).await?.ok_or(Stop::Forward("a row that is gone"))?;
    // Python answers the figures it has rounded, not the four places the column gives back.
    row.gross_value = new.gross;
    row.retention = new.retention;
    row.net_value = left;
    let reply = Reply::json(&row.out()?)?.created();
    Ok(quiet(change, reply))
}

pub struct ApplicationChange {
    number: Option<Option<String>>,
    gross: Option<String>,
    retention: Option<String>,
    currency: Option<String>,
    status: Option<String>,
    notes: Option<Option<String>>,
    claim: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for ApplicationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            number: fields.get("application_number", stripped(0, 50))?.sent(),
            gross: filled(fields.get("gross_value", money)?)?,
            retention: filled(fields.get("retention", money)?)?,
            currency: filled(fields.get("currency", currency)?)?,
            status: filled(fields.get("status", one_of(&STATUSES))?)?,
            notes: fields.get("notes", stripped(0, 5000))?.sent(),
            claim: fields.get("progress_claim_id", id)?.sent(),
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

const CLAIM_HERE: &str = "\
    SELECT 1 FROM oe_contracts_progress_claim c JOIN oe_contracts_contract k ON k.id = c.contract_id \
     WHERE c.id = $1 AND k.project_id = $2";

async fn update_application(
    ctx: Ctx,
    user: Principal,
    sent: ApplicationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("app_id")?;
    let mut row = cash::held_application(change.db(), id).await?.ok_or(REFUSED)?;
    checked(&ctx, &user, &row.project_id).await?;
    if let Some(Some(claim)) = &sent.claim {
        if row.progress_claim_id.as_ref().map(|held| &held.0) != Some(claim) {
            let here: Option<i32> = sqlx::query_scalar(CLAIM_HERE)
                .bind(claim)
                .bind(&row.project_id)
                .fetch_optional(change.db())
                .await
                .map_err(failed)?;
            here.ok_or(REFUSED)?;
        }
    }

    let mut changes = Update::new("oe_cvr_payment_application");
    if let Some(value) = sent.number {
        changes.put("application_number", value.clone(), "");
        row.application_number = value;
    }
    let recount = sent.gross.is_some() || sent.retention.is_some();
    if let Some(value) = sent.gross {
        changes.put("gross_value", value.clone(), "::text::numeric");
        row.gross_value = value;
    }
    if let Some(value) = sent.retention {
        changes.put("retention", value.clone(), "::text::numeric");
        row.retention = value;
    }
    if recount {
        row.net_value = net(&row.gross_value, &row.retention)?;
        changes.put("net_value", row.net_value.clone(), "::text::numeric");
    }
    if let Some(value) = sent.currency {
        changes.put("currency", value.clone(), "");
        row.currency = value;
    }
    if let Some(value) = sent.status {
        changes.put("status", value.clone(), "");
        row.status = value;
    }
    if let Some(value) = sent.notes {
        changes.put("notes", value.clone(), "");
        row.notes = value;
    }
    if let Some(value) = sent.claim {
        changes.put("progress_claim_id", value.clone(), "");
        row.progress_claim_id = value.map(oe_core::stored::Id);
    }
    if let Some(patch) = sent.metadata {
        let mut meta = json::record(&row.metadata)?;
        meta.extend(patch);
        let text = dumped(&meta);
        changes.put("metadata", text.clone(), "::text::json");
        row.metadata = text;
    }
    if let Some(at) = changes.run(id, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row.out()?)?;
    Ok(quiet(change, reply))
}
