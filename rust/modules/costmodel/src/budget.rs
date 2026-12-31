//! Writing one budget line by hand, and its alert threshold.

use std::{collections::HashMap, sync::LazyLock};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written, ask,
    body::{id, record, stripped},
    json::{self, dumps},
    moment, new_id,
    num::Num,
    projects,
    stored::{Record, Stored, failed},
    text,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, Postgres, QueryBuilder};

use crate::write::{finite, some};

const AMOUNTS: [&str; 4] = ["planned_amount", "committed_amount", "actual_amount", "forecast_amount"];
const MISSING: &str = "Budget line not found";

/// `_ALIASES` of `app/core/cost_types.py`, the spellings of the languages included.
static ALIASES: LazyLock<HashMap<String, &'static str>> = LazyLock::new(|| {
    const TYPES: [(&str, &str); 5] = [
        ("labor", "labor labour work worker workers crew operator operators"),
        ("material", "material materials mat"),
        ("equipment", "equipment machinery machine machines mechanism mechanisms plant tool tools"),
        ("subcontractor", "subcontractor subcontractors subcontract sub"),
        ("other", "other electricity misc miscellaneous"),
    ];
    let mut aliases: HashMap<String, &'static str> =
        TYPES.iter().flat_map(|(kind, words)| words.split(' ').map(|word| (word.to_owned(), *kind))).collect();
    let file = include_str!("../../../../backend/app/core/country_data/cost_type_synonyms.json");
    let languages: Value = serde_json::from_str(file).unwrap_or_default();
    for (language, rows) in languages.as_object().into_iter().flatten() {
        if language.starts_with('_') {
            continue;
        }
        for (kind, spellings) in rows.as_object().into_iter().flatten() {
            let Some((kind, _)) = TYPES.iter().find(|(known, _)| *known == kind.as_str()) else { continue };
            for spelling in spellings.as_array().into_iter().flatten().filter_map(Value::as_str) {
                aliases.insert(text::py_strip(spelling).to_lowercase(), *kind);
            }
        }
    }
    aliases
});

fn canonical(raw: &str) -> String {
    let key = text::py_strip(raw).to_lowercase().replace(['-', ' '], "_");
    ALIASES.get(&key).map_or_else(|| raw.to_owned(), |kind| (*kind).to_owned())
}

/// `float(stored)` as the answer prints it after `Decimal` has read it back.
fn as_float(stored: &str) -> Result<String, Stop> {
    let odd = || Stop::Forward("an amount Python reads its own way");
    let value: f64 = text::py_strip(stored).parse().map_err(|_| odd())?;
    if !value.is_finite() {
        return Err(odd());
    }
    let mut shown = value.to_string();
    if !shown.contains('.') && value.abs() < 1e16 {
        shown.push_str(".0");
    }
    Ok(shown)
}

#[derive(Serialize, FromRow)]
struct BudgetLine {
    id: String,
    project_id: String,
    boq_position_id: Option<String>,
    activity_id: Option<String>,
    category: String,
    description: String,
    planned_amount: String,
    committed_amount: String,
    #[sqlx(skip)]
    committed_from_documents: bool,
    actual_amount: String,
    forecast_amount: String,
    earned_amount: Option<String>,
    period_start: Option<String>,
    period_end: Option<String>,
    currency: String,
    overrun_alert_threshold_pct: String,
    overrun_alerted_at: Option<String>,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const LINE: &str = concat!(
    "SELECT l.id::text AS id, l.project_id::text AS project_id, l.boq_position_id::text AS boq_position_id, ",
    "l.activity_id::text AS activity_id, l.category, l.description, l.planned_amount, l.committed_amount, ",
    "l.actual_amount, l.forecast_amount, l.earned_amount::text AS earned_amount, l.period_start, l.period_end, ",
    "l.currency, COALESCE(NULLIF(l.overrun_alert_threshold_pct, ''), '0') AS overrun_alert_threshold_pct, ",
    moment!("l.overrun_alerted_at"),
    " AS overrun_alerted_at, l.metadata::text AS metadata_, ",
    moment!("l.created_at"),
    " AS created_at, ",
    moment!("l.updated_at"),
    " AS updated_at FROM oe_costmodel_budget_line l WHERE l.id = $1"
);

async fn stored(change: &mut Change, id: &str) -> Result<BudgetLine, Stop> {
    let mut line: BudgetLine = sqlx::query_as(LINE).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    for amount in
        [&mut line.planned_amount, &mut line.committed_amount, &mut line.actual_amount, &mut line.forecast_amount]
    {
        *amount = as_float(amount)?;
    }
    Ok(line)
}

fn told(change: Change, reply: Reply, name: &'static str, id: &str, data: Value) -> Written {
    let event = Event { name, source_module: "oe_costmodel", object: format!("budget_line:{id}"), data };
    let history = History::Silent("Python logs no activity for the cost model");
    change.done(reply, history, Events::Send(vec![event]))
}

pub(crate) struct NewLine {
    position: Option<String>,
    activity: Option<String>,
    category: String,
    description: String,
    amounts: [Num; 4],
    period_start: Option<String>,
    period_end: Option<String>,
    currency: String,
    metadata: Record,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The path sets the project, but Python still reads the one in the body.
        let _ = fields.get("project_id", id)?.optional();
        let mut amounts = [Num::new(0, 0); 4];
        for (name, slot) in AMOUNTS.iter().zip(&mut amounts) {
            *slot = fields.get(name, finite)?.or(Num::new(0, 0))?;
        }
        Ok(Self {
            position: fields.get("boq_position_id", id)?.optional(),
            activity: fields.get("activity_id", id)?.optional(),
            category: fields.get("category", stripped(1, 100))?.required()?,
            description: fields.get("description", stripped(0, 500))?.or(String::new())?,
            amounts,
            period_start: fields.get("period_start", stripped(0, 20))?.optional(),
            period_end: fields.get("period_end", stripped(0, 20))?.optional(),
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub(crate) async fn create(ctx: Ctx, _: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let line = new_id();
    let [planned, committed, actual, forecast] = new.amounts.map(|amount| amount.to_string());
    sqlx::query(
        "INSERT INTO oe_costmodel_budget_line (id, created_at, updated_at, project_id, boq_position_id, activity_id, \
         category, description, planned_amount, committed_amount, actual_amount, forecast_amount, period_start, \
         period_end, currency, overrun_alert_threshold_pct, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, '0', $14::text::json \
         FROM clock_timestamp() now",
    )
    .bind(&line)
    .bind(&project)
    .bind(&new.position)
    .bind(&new.activity)
    .bind(canonical(&new.category))
    .bind(&new.description)
    .bind(planned)
    .bind(committed)
    .bind(actual)
    .bind(forecast)
    .bind(&new.period_start)
    .bind(&new.period_end)
    .bind(&new.currency)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&stored(&mut change, &line).await?)?.ordered_as(&new.metadata)?.created();
    let data = json!({ "line_id": line, "project_id": project, "category": new.category });
    Ok(told(change, reply, "costmodel.budget_line.created", &line, data))
}

pub(crate) struct LineChanges {
    position: Option<Option<String>>,
    activity: Option<Option<String>>,
    category: Option<String>,
    description: Option<String>,
    amounts: [Option<Num>; 4],
    period_start: Option<Option<String>>,
    period_end: Option<Option<String>>,
    currency: Option<String>,
    threshold: Option<String>,
    metadata: Option<Record>,
}

/// A field that may be left out, but not sent as null to a column that takes none.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    sent.map(some).transpose()
}

impl Input for LineChanges {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut amounts = [None; 4];
        for (name, slot) in AMOUNTS.iter().zip(&mut amounts) {
            *slot = kept(fields.get(name, finite)?.sent())?;
        }
        Ok(Self {
            position: fields.get("boq_position_id", id)?.sent(),
            activity: fields.get("activity_id", id)?.sent(),
            category: kept(fields.get("category", stripped(1, 100))?.sent())?,
            description: kept(fields.get("description", stripped(0, 500))?.sent())?,
            amounts,
            period_start: fields.get("period_start", stripped(0, usize::MAX))?.sent(),
            period_end: fields.get("period_end", stripped(0, usize::MAX))?.sent(),
            currency: kept(fields.get("currency", stripped(0, 10))?.sent())?,
            threshold: kept(fields.get("overrun_alert_threshold_pct", stripped(0, 10))?.sent())?,
            metadata: kept(fields.get("metadata", record)?.sent())?,
        })
    }
}

struct Old {
    project: String,
    cost_line: Option<String>,
    metadata: String,
}

/// The line of the path, locked, once its project lets the user pass.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change, id: &str) -> Result<Old, Stop> {
    let found: Option<(String, Option<String>, String)> = sqlx::query_as(
        "SELECT project_id::text, cost_line_id::text, COALESCE(metadata::text, 'null') \
         FROM oe_costmodel_budget_line WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, cost_line, metadata) =
        found.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, MISSING)))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(Old { project, cost_line, metadata })
}

fn column(sql: &mut QueryBuilder<Postgres>, names: &mut Vec<&'static str>, name: &'static str, value: Option<String>) {
    sql.push(", ").push(name).push(" = ").push_bind(value);
    names.push(name);
}

pub(crate) async fn update(ctx: Ctx, user: Principal, new: LineChanges, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?.to_owned();
    let old = locked(&ctx, &user, &mut change, &id).await?;
    // Committed of a line on a cost line may come from orders and contracts, which Python weighs.
    if new.amounts[1].is_some() && old.cost_line.is_some() {
        return Err(Stop::Forward("committed that documents may state"));
    }
    let mut sql = QueryBuilder::new("UPDATE oe_costmodel_budget_line SET updated_at = clock_timestamp()");
    let mut names = Vec::new();
    for (name, value) in [("boq_position_id", new.position), ("activity_id", new.activity)] {
        if let Some(value) = value {
            column(&mut sql, &mut names, name, value);
        }
    }
    if let Some(category) = &new.category {
        column(&mut sql, &mut names, "category", Some(canonical(category)));
    }
    if new.description.is_some() {
        column(&mut sql, &mut names, "description", new.description);
    }
    for (name, amount) in AMOUNTS.into_iter().zip(new.amounts) {
        if let Some(amount) = amount {
            column(&mut sql, &mut names, name, Some(amount.to_string()));
        }
    }
    for (name, value) in [("period_start", new.period_start), ("period_end", new.period_end)] {
        if let Some(value) = value {
            column(&mut sql, &mut names, name, value);
        }
    }
    if new.currency.is_some() {
        column(&mut sql, &mut names, "currency", new.currency);
    }
    if new.threshold.is_some() {
        column(&mut sql, &mut names, "overrun_alert_threshold_pct", new.threshold);
    }
    if let Some(sent) = new.metadata {
        sql.push(", metadata = ").push_bind(json::merged(&old.metadata, sent)?).push("::text::json");
        names.push("metadata_");
    }
    if names.is_empty() {
        let reply = Reply::json(&stored(&mut change, &id).await?)?;
        let history = History::Silent("nothing was sent");
        return Ok(change.done(reply, history, Events::Silent("and nothing is published")));
    }
    sql.push(" WHERE id = ").push_bind(id.clone());
    sql.build().execute(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&stored(&mut change, &id).await?)?;
    let data = json!({ "line_id": id, "project_id": old.project, "fields": names });
    Ok(told(change, reply, "costmodel.budget_line.updated", &id, data))
}

pub(crate) async fn set_threshold(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    // Python refuses a bad number before it looks for the line.
    let sent = ask::text(&ctx, "threshold", 1, 32)?;
    let plain = |sent: &&str| sent.bytes().all(|b| b.is_ascii_digit() || b == b'.' || b == b'-');
    let threshold = sent.filter(plain).and_then(|sent| sent.parse::<f64>().ok());
    let threshold = threshold.filter(|value| (0.0..=100.0).contains(value));
    let threshold = threshold.ok_or(Stop::Forward("a threshold Python judges"))?;
    let id = ctx.id("line_id")?.to_owned();
    let old = locked(&ctx, &user, &mut change, &id).await?;
    // `format(Decimal(str(threshold)).normalize(), "f")`
    sqlx::query(
        "UPDATE oe_costmodel_budget_line SET overrun_alert_threshold_pct = $2, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(&id)
    .bind(threshold.to_string())
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&stored(&mut change, &id).await?)?;
    let data = json!({ "line_id": id, "project_id": old.project, "fields": ["overrun_alert_threshold_pct"] });
    Ok(told(change, reply, "costmodel.budget_line.updated", &id, data))
}
