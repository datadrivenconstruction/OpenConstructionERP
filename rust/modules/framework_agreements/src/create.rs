//! A new agreement with its first rate period and price list.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{self, amount, decimal as places, flag, id, list, one_of, text},
    json::dumps,
    new_id,
    num::Num,
    projects, stored,
    text::py_strip,
};
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{CONTRACT, contract, detail};

const METHODS: [&str; 4] = ["none", "index_ratio", "formula", "fixed_table"];

struct Item {
    code: String,
    description: String,
    unit: String,
    base_rate: Num,
    classification: Option<String>,
    max_qty: Option<Num>,
    estimated_qty: Option<Num>,
    surcharge_flags: Vec<String>,
    escalation_group: Option<String>,
    is_active: bool,
    source: String,
}

pub struct Agreement {
    project: String,
    title: String,
    code: Option<String>,
    client: Option<String>,
    start: String,
    end: String,
    currency: String,
    cap: Option<Num>,
    terms: Value,
    method: String,
    items: Vec<Item>,
}

/// A figure from zero up, rounded as the schema rounds it.
fn positive(digits: u32, to: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let fits = |number: &Num| !number.is_negative();
        amount(value).filter(fits)?;
        places(digits, to)(value).filter(fits)
    }
}

fn day(value: &Value) -> Option<String> {
    body::day(value)?;
    value.as_str().filter(|day| day.len() == 10).map(str::to_owned)
}

fn item(value: &Value) -> Option<Item> {
    let fields = Fields::of(value)?;
    let quantity = |name: &str| fields.get(name, positive(18, 4)).ok().map(|field| field.optional());
    let word = |name: &str, most| fields.get(name, text(0, most)).ok();
    Some(Item {
        code: fields.get("code", text(1, 80)).ok()?.required().ok()?,
        description: word("description", 5000)?.or(String::new()).ok()?,
        unit: word("unit", 20)?.or(String::new()).ok()?,
        base_rate: fields.get("base_rate", positive(18, 4)).ok()?.required().ok()?,
        classification: word("classification", 80)?.optional(),
        max_qty: quantity("max_qty")?,
        estimated_qty: quantity("estimated_qty")?,
        surcharge_flags: fields.get("surcharge_flags", list(0, 20, text(0, usize::MAX))).ok()?.or(Vec::new()).ok()?,
        escalation_group: word("escalation_group", 40)?.optional(),
        is_active: fields.get("is_active", flag).ok()?.or(true).ok()?,
        source: fields.get("source", one_of(&["gaeb", "excel", "manual"])).ok()?.or("manual".to_owned()).ok()?,
    })
}

impl Input for Agreement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let project = fields.get("project_id", id)?.required()?;
        let title = fields.get("title", text(1, 500))?.required()?;
        let code = fields.get("code", text(0, 80))?.optional().filter(|code| !code.is_empty());
        let client = fields.get("client_id", id)?.optional();
        let client_name = fields.get("client_name", text(0, 255))?.or(String::new())?;
        let start = fields.get("start_date", day)?.required()?;
        let end = fields.get("end_date", day)?.required()?;
        let currency = fields.get("currency", text(0, 3))?.or(String::new())?;
        let cap = fields.get("cap_value", positive(18, 2))?.optional();
        let least = fields.get("min_value", positive(18, 2))?.optional();
        let estimated = fields.get("estimated_value", positive(18, 2))?.optional();
        let basis = one_of(&["committed", "certified", "invoiced"]);
        let basis = fields.get("cap_basis", basis)?.or("committed".to_owned())?;
        let share = |value: &Value| {
            let fits = |number: &Num| number.is_positive() && number.compare(Num::HUNDRED).is_ok_and(|by| by.is_le());
            amount(value).filter(fits)?;
            places(5, 2)(value).filter(fits)
        };
        let threshold = fields.get("threshold_pct", share)?.or(Num::new(80, 0))?;
        let rounding = one_of(&["per_rate", "per_total"]);
        let rounding = fields.get("rounding", rounding)?.or("per_rate".to_owned())?;
        let policy = fields.get("override_policy", one_of(&["block", "warn"]))?.or("block".to_owned())?;
        let pattern = fields.get("numbering_pattern", text(0, 80))?.or("{agreement}-{yyyy}-{seq4}".to_owned())?;
        let kind = fields.get("client_kind", one_of(&["classic", "sector"]))?.or("classic".to_owned())?;
        let method = fields.get("escalation_method", one_of(&METHODS))?.or("none".to_owned())?;
        let pack_values = fields.get("pack_values", body::record)?.or(serde_json::Map::new())?;
        let pack_values = Value::Object(pack_values);
        if !stored::alike(&pack_values) {
            return Err(Stop::Forward("a number Python writes its own way"));
        }
        let items = fields.get("items", list(0, 5000, item))?.or(Vec::new())?;
        let shown = |value: Option<Num>| value.map(|number| number.to_string());
        let terms = json!({
            "client_name": client_name,
            "cap_value": shown(cap),
            "min_value": shown(least),
            "estimated_value": shown(estimated),
            "cap_basis": basis,
            "threshold_pct": threshold.to_string(),
            "rounding": rounding,
            "override_policy": policy,
            "numbering_pattern": pattern,
            "client_kind": kind,
            "pack_values": pack_values,
        });
        Ok(Self { project, title, code, client, start, end, currency, cap, terms, method, items })
    }
}

async fn taken(db: &mut PgConnection, code: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_contracts_contract WHERE code = $1)")
        .bind(code)
        .fetch_one(db)
        .await?)
}

async fn next_code(db: &mut PgConnection) -> Result<String, Stop> {
    let count: i64 =
        sqlx::query_scalar("SELECT count(id) FROM oe_contracts_contract WHERE contract_type = 'framework'")
            .fetch_one(&mut *db)
            .await?;
    let mut next = count + 1;
    loop {
        let code = format!("FA-{next:03}");
        if !taken(db, &code).await? {
            return Ok(code);
        }
        next += 1;
    }
}

/// The codes that come twice, each once and in the order of their second appearance.
fn duplicates(items: &[Item]) -> Vec<&str> {
    let mut seen = Vec::new();
    let mut dupes = Vec::new();
    for item in items {
        let code = py_strip(&item.code);
        if !seen.contains(&code) {
            seen.push(code);
        } else if !dupes.contains(&code) {
            dupes.push(code);
        }
    }
    dupes
}

const AGREEMENT: &str = "INSERT INTO oe_contracts_contract (id, created_at, updated_at, code, title, contract_type, \
     counterparty_type, counterparty_id, project_id, start_date, end_date, total_value, currency, retention_percent, \
     retention_release_event, status, terms, created_by, metadata) \
     SELECT $1, now, now, $2, $3, 'framework', 'client', $4, $5, $6, $7, $8::text::numeric, $9, 0, \
     'substantial_completion', 'draft', $10::text::json, $11, '{}'::json FROM clock_timestamp() now";

const PERIOD: &str = "INSERT INTO oe_framework_rate_period (id, created_at, updated_at, agreement_id, label, \
     effective_from, effective_to, method, base_period) \
     SELECT $1, now, now, $2, $3, $4::text::date, $5::text::date, $6, $7 FROM clock_timestamp() now";

const ITEM: &str = "INSERT INTO oe_framework_rate_item (id, created_at, updated_at, agreement_id, code, description, \
     unit, base_rate, classification, max_qty, estimated_qty, surcharge_flags, escalation_group, is_active, source, \
     sort_order) \
     SELECT $1, now, now, $2, $3, $4, $5, $6::text::numeric, $7, $8::text::numeric, $9::text::numeric, \
     $10::text::json, $11, $12, $13, $14 FROM clock_timestamp() now";

pub async fn agreement(ctx: Ctx, user: Principal, new: Agreement, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    if new.end < new.start {
        let detail = "end_date before start_date";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let currency = if new.currency.is_empty() {
        let held: Option<Option<String>> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
            .bind(&new.project)
            .fetch_optional(change.db())
            .await?;
        held.flatten().unwrap_or_default()
    } else {
        new.currency
    };
    if !currency.is_ascii() {
        return Err(Stop::Forward("a currency Python puts into capitals its own way"));
    }
    let currency: String = currency.to_ascii_uppercase().chars().take(3).collect();
    let code = match new.code {
        Some(code) => code,
        None => next_code(change.db()).await?,
    };
    if taken(change.db(), &code).await? {
        let detail = format!("Contract code {code} already exists");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let dupes = duplicates(&new.items);
    if !dupes.is_empty() {
        let detail = json!({"error": "FWK_DUPLICATE_ITEM", "codes": dupes});
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let ident = new_id();
    sqlx::query(AGREEMENT)
        .bind(&ident)
        .bind(&code)
        .bind(&new.title)
        .bind(&new.client)
        .bind(&new.project)
        .bind(&new.start)
        .bind(&new.end)
        .bind(new.cap.unwrap_or(Num::ZERO).to_string())
        .bind(&currency)
        .bind(dumps(&new.terms))
        .bind(&user.id)
        .execute(change.db())
        .await?;
    let month = &new.start[..7];
    sqlx::query(PERIOD)
        .bind(new_id())
        .bind(&ident)
        .bind(month)
        .bind(&new.start)
        .bind(&new.end)
        .bind(&new.method)
        .bind((new.method != "none").then_some(month))
        .execute(change.db())
        .await?;
    for (at, item) in (0_i32..).zip(&new.items) {
        sqlx::query(ITEM)
            .bind(new_id())
            .bind(&ident)
            .bind(py_strip(&item.code))
            .bind(&item.description)
            .bind(&item.unit)
            .bind(item.base_rate.to_string())
            .bind(&item.classification)
            .bind(item.max_qty.map(|number| number.to_string()))
            .bind(item.estimated_qty.map(|number| number.to_string()))
            .bind(dumps(&json!(item.surcharge_flags)))
            .bind(&item.escalation_group)
            .bind(item.is_active)
            .bind(&item.source)
            .bind(at)
            .execute(change.db())
            .await?;
    }
    let sql = sqlx::AssertSqlSafe(format!("{CONTRACT}WHERE id = $1"));
    let mut row = contract(&sqlx::query(sql).bind(&ident).fetch_one(change.db()).await?)?;
    row.terms = new.terms;
    let reply = Reply::json(&detail::answer(&ctx, change.db(), &row).await?)?.created();
    Ok(change.done(reply, History::Silent("Python keeps no history of this"), Events::Silent("and publishes no event")))
}
