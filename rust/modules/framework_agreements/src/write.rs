//! The price list of an agreement: its items, rate periods and adjustments. A request Python refuses
//! is left to Python, which words the refusal.

use std::collections::HashSet;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    ask,
    body::{day, decimal, flag, list, one_of, record, text},
    json::dumps,
    new_id,
    num::Num,
    projects,
    stored::alike,
    text::py_strip,
};
use serde_json::{Map, Value, json};
use time::Date;

const METHODS: [&str; 4] = ["none", "index_ratio", "formula", "fixed_table"];
const KINDS: [&str; 3] = ["multiplier", "add_per_unit", "add_lump"];
const SCOPES: [&str; 4] = ["all", "flagged", "items", "group"];
const SOURCES: [&str; 3] = ["gaeb", "excel", "manual"];
const REFUSED: Stop = Stop::Forward("Python words this refusal");
const NULL: Stop = Stop::Forward("a null that Python answers itself");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("framework.edit_rates"),
        reason: "the handler checks the project of the agreement",
    };
    let periods = "/api/v1/framework-agreements/{agreement_id}/periods";
    let period = "/api/v1/framework-agreements/{agreement_id}/periods/{period_id}";
    let adjustments = "/api/v1/framework-agreements/{agreement_id}/adjustments";
    let adjustment = "/api/v1/framework-agreements/{agreement_id}/adjustments/{adjustment_id}";
    let item = "/api/v1/framework-agreements/{agreement_id}/items/{item_id}";
    let import = "/api/v1/framework-agreements/{agreement_id}/items/import";
    module
        .write_body("import_items", Method::POST, import, of, State::On, import_items)
        .write_body("update_item", Method::PATCH, item, of, State::On, update_item)
        .write_body("add_period", Method::POST, periods, of, State::On, add_period)
        .write_body("update_period", Method::PUT, period, of, State::On, update_period)
        .reading(|ctx| ask::flag(ctx, "activate").map(drop))
        .write_body("add_adjustment", Method::POST, adjustments, of, State::On, add_adjustment)
        .write("delete_adjustment", Method::DELETE, adjustment, of, State::On, delete_adjustment)
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("framework agreements keep no history of this");
    Ok(change.done(reply, history, Events::Silent("nor do they publish an event")))
}

struct Agreement {
    id: String,
    end_date: Option<String>,
}

/// The agreement of the path, locked, if the user may open its project.
async fn agreement(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Agreement, Stop> {
    let id = ctx.id("agreement_id")?;
    let found: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT project_id, end_date FROM oe_contracts_contract WHERE id = $1 AND contract_type = 'framework' \
         FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, end_date) = found.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(Agreement { id: id.to_owned(), end_date })
}

// ── Reading the bodies ───────────────────────────────────────────────────────

/// A field that may be left out or be `null`.
fn may<T>(fields: &Map<String, Value>, name: &str, read: impl Fn(&Value) -> Option<T>) -> Option<Option<T>> {
    match fields.get(name) {
        None | Some(Value::Null) => Some(None),
        Some(value) => read(value).map(Some),
    }
}

/// A field with a default, which `null` is not.
fn or<T>(fields: &Map<String, Value>, name: &str, default: T, read: impl Fn(&Value) -> Option<T>) -> Option<T> {
    fields.get(name).map_or(Some(default), read)
}

fn words(value: &Value) -> Option<Vec<String>> {
    value.as_array()?.iter().map(|item| item.as_str().map(str::to_owned)).collect()
}

/// `Decimal18_4` with `ge=0`.
fn price(value: &Value) -> Option<Num> {
    decimal(18, 4)(value).filter(|number| !number.is_negative())
}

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

/// `RateItemIn`, its code stripped as it is stored.
fn rate_item(value: &Value) -> Option<Item> {
    let fields = value.as_object()?;
    Some(Item {
        code: py_strip(&fields.get("code").and_then(text(1, 80))?).to_owned(),
        description: or(fields, "description", String::new(), text(0, 5000))?,
        unit: or(fields, "unit", String::new(), text(0, 20))?,
        base_rate: fields.get("base_rate").and_then(price)?,
        classification: may(fields, "classification", text(0, 80))?,
        max_qty: may(fields, "max_qty", price)?,
        estimated_qty: may(fields, "estimated_qty", price)?,
        surcharge_flags: or(fields, "surcharge_flags", Vec::new(), |value| words(value).filter(|w| w.len() <= 20))?,
        escalation_group: may(fields, "escalation_group", text(0, 40))?,
        is_active: or(fields, "is_active", true, flag)?,
        source: or(fields, "source", "manual".to_owned(), one_of(&SOURCES))?,
    })
}

// ── Items ────────────────────────────────────────────────────────────────────

/// The items of the agreement that an order line cites, whatever became of the order.
const CITED: &str = "SELECT DISTINCT split_part(l.source_key, '@', 1) FROM oe_contracts_contract_line l \
     JOIN oe_contracts_contract c ON c.id = l.contract_id \
     WHERE c.contract_type = 'call_off' AND c.parent_contract_id = $1 AND l.origin = 'framework_item' \
     AND l.source_key IS NOT NULL";

async fn cited(agreement: &str, change: &mut Change) -> Result<HashSet<String>, Stop> {
    let keys: Vec<String> = sqlx::query_scalar(CITED).bind(agreement).fetch_all(change.db()).await?;
    Ok(keys.into_iter().collect())
}

struct Import {
    items: Vec<Item>,
    replace: bool,
}

impl Input for Import {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            items: fields.get("items", list(1, 5000, rate_item))?.required()?,
            replace: fields.get("replace", flag)?.or(false)?,
        })
    }
}

async fn import_items(ctx: Ctx, user: Principal, new: Import, mut change: Change) -> Result<Written, Stop> {
    let agreement = agreement(&ctx, &user, &mut change).await?;
    if new.items.len() > 1000 {
        return Err(Stop::Forward("a list too long to write here row by row"));
    }
    let mut codes = HashSet::new();
    if !new.items.iter().all(|item| codes.insert(item.code.as_str())) {
        return Err(REFUSED);
    }
    let held: Vec<(String, String)> =
        sqlx::query_as("SELECT id, code FROM oe_framework_rate_item WHERE agreement_id = $1 FOR UPDATE")
            .bind(&agreement.id)
            .fetch_all(change.db())
            .await?;
    let mut start = held.len();
    if new.replace {
        let cited = cited(&agreement.id, &mut change).await?;
        if held.iter().any(|(id, _)| cited.contains(&format!("framework_item:{id}"))) {
            sqlx::query(
                "UPDATE oe_framework_rate_item SET is_active = false, updated_at = clock_timestamp() \
                 WHERE agreement_id = $1 AND is_active",
            )
            .bind(&agreement.id)
            .execute(change.db())
            .await?;
        } else {
            sqlx::query("DELETE FROM oe_framework_rate_item WHERE agreement_id = $1")
                .bind(&agreement.id)
                .execute(change.db())
                .await?;
            start = 0;
        }
    } else if held.iter().any(|(_, code)| codes.contains(code.as_str())) {
        return Err(REFUSED);
    }
    for (at, item) in new.items.iter().enumerate() {
        let order = i32::try_from(start + at).map_err(|_| REFUSED)?;
        sqlx::query(
            "INSERT INTO oe_framework_rate_item (id, created_at, updated_at, agreement_id, code, description, unit, \
             base_rate, classification, max_qty, estimated_qty, surcharge_flags, escalation_group, is_active, \
             source, sort_order) SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, $8::text::numeric, \
             $9::text::numeric, $10::text::json, $11, $12, $13, $14 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&agreement.id)
        .bind(&item.code)
        .bind(&item.description)
        .bind(&item.unit)
        .bind(item.base_rate.to_string())
        .bind(&item.classification)
        .bind(item.max_qty.map(|number| number.to_string()))
        .bind(item.estimated_qty.map(|number| number.to_string()))
        .bind(dumps(&Value::from(item.surcharge_flags.clone())))
        .bind(&item.escalation_group)
        .bind(item.is_active)
        .bind(&item.source)
        .bind(order)
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&json!({"imported": new.items.len()}))?;
    done(change, reply)
}

struct ItemChange {
    description: Option<String>,
    unit: Option<String>,
    base_rate: Option<Num>,
    max_qty: Option<Option<Num>>,
    estimated_qty: Option<Option<Num>>,
    surcharge_flags: Option<Vec<String>>,
    escalation_group: Option<Option<String>>,
    is_active: Option<bool>,
}

/// A field whose column takes no `null`.
fn valued<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(NULL),
        sent => Ok(sent.flatten()),
    }
}

impl Input for ItemChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            description: valued(fields.get("description", text(0, 5000))?.sent())?,
            unit: valued(fields.get("unit", text(0, 20))?.sent())?,
            base_rate: valued(fields.get("base_rate", price)?.sent())?,
            max_qty: fields.get("max_qty", price)?.sent(),
            estimated_qty: fields.get("estimated_qty", price)?.sent(),
            surcharge_flags: valued(fields.get("surcharge_flags", words)?.sent())?,
            escalation_group: fields.get("escalation_group", text(0, 40))?.sent(),
            is_active: valued(fields.get("is_active", flag)?.sent())?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct HeldItem {
    code: String,
    description: String,
    unit: String,
    base_rate: String,
    max_qty: Option<String>,
    estimated_qty: Option<String>,
    surcharge_flags: String,
    escalation_group: Option<String>,
    is_active: bool,
}

/// Whether two figures, either of which may be missing, are one value.
fn equal(held: Option<&str>, new: Option<Num>) -> Result<bool, Stop> {
    let held = held.map_or(Ok(None), Num::read)?;
    Ok(match (held, new) {
        (Some(held), Some(new)) => held.compare(new)?.is_eq(),
        (None, None) => true,
        _ => false,
    })
}

async fn update_item(ctx: Ctx, user: Principal, new: ItemChange, mut change: Change) -> Result<Written, Stop> {
    let agreement = agreement(&ctx, &user, &mut change).await?;
    let id = ctx.id("item_id")?;
    let held: Option<HeldItem> = sqlx::query_as(
        "SELECT code, description, unit, base_rate::text AS base_rate, max_qty::text AS max_qty, \
         estimated_qty::text AS estimated_qty, surcharge_flags::text AS surcharge_flags, escalation_group, \
         is_active FROM oe_framework_rate_item WHERE id = $1 AND agreement_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(&agreement.id)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(REFUSED)?;
    let mut update = Update::new("oe_framework_rate_item");
    let mut new_period = None;
    if let Some(rate) = new.base_rate
        && !equal(Some(&held.base_rate), Some(rate))?
    {
        if cited(&agreement.id, &mut change).await?.contains(&format!("framework_item:{id}")) {
            // An ordered rate is not rewritten: the new one waits in a draft period.
            let end = agreement.end_date.as_deref().and_then(|end| end.get(..10)).and_then(oe_core::text::day);
            let period = new_id();
            let mut overrides = Map::new();
            overrides.insert(held.code.clone(), Value::from(rate.to_string()));
            sqlx::query(
                "INSERT INTO oe_framework_rate_period (id, created_at, updated_at, agreement_id, label, \
                 effective_from, effective_to, method, status, series_refs, rate_overrides) \
                 SELECT $1, t, t, $2, to_char(t AT TIME ZONE 'UTC', 'YYYY-MM') || ' draft', \
                 (t AT TIME ZONE 'UTC')::date, $3::text::date, 'none', 'draft', '[]'::json, $4::text::json \
                 FROM clock_timestamp() t",
            )
            .bind(&period)
            .bind(&agreement.id)
            .bind(end.map(|end| end.to_string()))
            .bind(dumps(&Value::Object(overrides)))
            .execute(change.db())
            .await?;
            new_period = Some(period);
        } else {
            update.put("base_rate", rate.to_string(), "::text::numeric");
        }
    }
    if let Some(description) = new.description {
        update.set("description", &held.description, description);
    }
    if let Some(unit) = new.unit {
        update.set("unit", &held.unit, unit);
    }
    for (column, held, sent) in
        [("max_qty", &held.max_qty, new.max_qty), ("estimated_qty", &held.estimated_qty, new.estimated_qty)]
    {
        let Some(sent) = sent else { continue };
        if !equal(held.as_deref(), sent)? {
            update.put(column, sent.map(|number| number.to_string()), "::text::numeric");
        }
    }
    if let Some(flags) = new.surcharge_flags {
        let flags = Value::from(flags);
        if serde_json::from_str::<Value>(&held.surcharge_flags).ok().as_ref() != Some(&flags) {
            update.put("surcharge_flags", dumps(&flags), "::text::json");
        }
    }
    if let Some(group) = new.escalation_group
        && group != held.escalation_group
    {
        update.put("escalation_group", group, "");
    }
    if let Some(active) = new.is_active {
        update.set("is_active", &held.is_active, active);
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&json!({"item_id": id, "new_period_id": new_period}))?;
    done(change, reply)
}

// ── Rate periods ─────────────────────────────────────────────────────────────

struct Period {
    label: String,
    from: Date,
    to: Option<Date>,
    method: String,
    template_code: Option<String>,
    base_period: Option<String>,
    fixed_price_until: Option<Date>,
    fixed_part: Option<Num>,
    fixed_factor: Option<Num>,
    series_refs: Vec<Value>,
    rate_overrides: Map<String, Value>,
}

/// `^\d{4}-\d{2}$` in ASCII; Python also takes other digits.
fn month(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let digit = |(at, byte): (usize, u8)| if at == 4 { byte == b'-' } else { byte.is_ascii_digit() };
    (text.len() == 7 && text.bytes().enumerate().all(digit)).then(|| text.to_owned())
}

/// `dict[str, Decimal18_4]`, each written as `str` writes it.
fn overrides(value: &Value) -> Option<Map<String, Value>> {
    value
        .as_object()?
        .iter()
        .map(|(key, value)| Some((key.clone(), Value::from(decimal(18, 4)(value)?.to_string()))))
        .collect()
}

fn refs(value: &Value) -> Option<Vec<Value>> {
    value.as_array().filter(|refs| refs.len() <= 20)?.iter().map(|item| record(item).map(Value::Object)).collect()
}

impl Input for Period {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let part = |value: &Value| {
            decimal(9, 6)(value)
                .filter(|n| !n.is_negative() && n.compare(Num::new(1, 0)).is_ok_and(std::cmp::Ordering::is_le))
        };
        let factor = |value: &Value| decimal(12, 6)(value).filter(|number| number.is_positive());
        Ok(Self {
            label: fields.get("label", text(0, 80))?.or(String::new())?,
            from: fields.get("effective_from", day)?.required()?,
            to: fields.get("effective_to", day)?.optional(),
            method: fields.get("method", one_of(&METHODS))?.or("none".to_owned())?,
            template_code: fields.get("template_code", text(0, 40))?.optional(),
            base_period: fields.get("base_period", month)?.optional(),
            fixed_price_until: fields.get("fixed_price_until", day)?.optional(),
            fixed_part: fields.get("fixed_part", part)?.optional(),
            fixed_factor: fields.get("fixed_factor", factor)?.optional(),
            series_refs: fields.get("series_refs", refs)?.or(Vec::new())?,
            rate_overrides: fields.get("rate_overrides", overrides)?.or(Map::new())?,
        })
    }
}

/// `RatePeriodOut` as the object in Python's memory gives it: the figures as they were sent.
fn period_shown(id: &str, period: &Period, label: &str, status: &str) -> Value {
    json!({
        "id": id,
        "label": label,
        "effective_from": period.from.to_string(),
        "effective_to": period.to.map(|day| day.to_string()),
        "method": period.method,
        "template_code": period.template_code,
        "base_period": period.base_period,
        "fixed_price_until": period.fixed_price_until.map(|day| day.to_string()),
        "fixed_part": period.fixed_part.map(|number| number.to_string()),
        "fixed_factor": period.fixed_factor.map(|number| number.to_string()),
        "series_refs": period.series_refs,
        "rate_overrides": period.rate_overrides,
        "status": status,
        "factor_today": null,
        "factor_error": null,
    })
}

async fn add_period(ctx: Ctx, user: Principal, new: Period, mut change: Change) -> Result<Written, Stop> {
    let agreement = agreement(&ctx, &user, &mut change).await?;
    let from = new.from.to_string();
    let label = if new.label.is_empty() { from[..7].to_owned() } else { new.label.clone() };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_framework_rate_period (id, created_at, updated_at, agreement_id, label, effective_from, \
         effective_to, method, template_code, base_period, fixed_price_until, fixed_part, fixed_factor, series_refs, \
         rate_overrides, status) SELECT $1, t, t, $2, $3, $4::text::date, $5::text::date, $6, $7, $8, \
         $9::text::date, $10::text::numeric, $11::text::numeric, $12::text::json, $13::text::json, 'active' \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&agreement.id)
    .bind(&label)
    .bind(&from)
    .bind(new.to.map(|day| day.to_string()))
    .bind(&new.method)
    .bind(&new.template_code)
    .bind(&new.base_period)
    .bind(new.fixed_price_until.map(|day| day.to_string()))
    .bind(new.fixed_part.map(|number| number.to_string()))
    .bind(new.fixed_factor.map(|number| number.to_string()))
    .bind(dumps(&Value::from(new.series_refs.clone())))
    .bind(dumps(&Value::Object(new.rate_overrides.clone())))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&period_shown(&id, &new, &label, "active"))?;
    done(change, reply.created())
}

async fn update_period(ctx: Ctx, user: Principal, new: Period, mut change: Change) -> Result<Written, Stop> {
    let activate = ask::flag(&ctx, "activate")?.unwrap_or(false);
    let agreement = agreement(&ctx, &user, &mut change).await?;
    let id = ctx.id("period_id")?;
    let held: Option<String> = sqlx::query_scalar(
        "SELECT status FROM oe_framework_rate_period WHERE id = $1 AND agreement_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(&agreement.id)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(REFUSED)?;
    let status = if activate { "active".to_owned() } else { held };
    // Nothing is written, and the time of change stays, when every value is the stored one.
    sqlx::query(
        "UPDATE oe_framework_rate_period SET label = $2, effective_from = $3::text::date, \
         effective_to = $4::text::date, method = $5, template_code = $6, base_period = $7, \
         fixed_price_until = $8::text::date, fixed_part = $9::text::numeric, fixed_factor = $10::text::numeric, \
         series_refs = $11::text::json, rate_overrides = $12::text::json, status = $13, \
         updated_at = clock_timestamp() WHERE id = $1 AND (label, effective_from, effective_to, method, \
         template_code, base_period, fixed_price_until, fixed_part, fixed_factor, series_refs::jsonb, \
         rate_overrides::jsonb, status) IS DISTINCT FROM ($2, $3::text::date, $4::text::date, $5, $6, $7, \
         $8::text::date, $9::text::numeric, $10::text::numeric, $11::text::jsonb, $12::text::jsonb, $13)",
    )
    .bind(id)
    .bind(&new.label)
    .bind(new.from.to_string())
    .bind(new.to.map(|day| day.to_string()))
    .bind(&new.method)
    .bind(&new.template_code)
    .bind(&new.base_period)
    .bind(new.fixed_price_until.map(|day| day.to_string()))
    .bind(new.fixed_part.map(|number| number.to_string()))
    .bind(new.fixed_factor.map(|number| number.to_string()))
    .bind(dumps(&Value::from(new.series_refs.clone())))
    .bind(dumps(&Value::Object(new.rate_overrides.clone())))
    .bind(&status)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&period_shown(id, &new, &new.label, &status))?;
    done(change, reply)
}

// ── Adjustments ──────────────────────────────────────────────────────────────

struct Adjustment {
    code: String,
    label: String,
    kind: String,
    value: Num,
    scope: String,
    scope_items: Vec<String>,
    scope_group: Option<String>,
    condition: String,
}

impl Input for Adjustment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(1, 40))?.required()?,
            label: fields.get("label", text(0, 255))?.or(String::new())?,
            kind: fields.get("kind", one_of(&KINDS))?.or("multiplier".to_owned())?,
            value: fields.get("value", decimal(12, 6))?.required()?,
            scope: fields.get("scope", one_of(&SCOPES))?.or("all".to_owned())?,
            scope_items: fields.get("scope_items", words)?.or(Vec::new())?,
            scope_group: fields.get("scope_group", text(0, 40))?.optional(),
            condition: fields.get("condition", text(0, 60))?.or(String::new())?,
        })
    }
}

async fn add_adjustment(ctx: Ctx, user: Principal, new: Adjustment, mut change: Change) -> Result<Written, Stop> {
    let agreement = agreement(&ctx, &user, &mut change).await?;
    let items = Value::from(new.scope_items);
    if !alike(&items) {
        return Err(Stop::Forward("a list Python writes its own way"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_framework_adjustment (id, created_at, updated_at, agreement_id, code, label, kind, value, \
         scope, scope_items, scope_group, condition) SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, \
         $8::text::json, $9, $10 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&agreement.id)
    .bind(&new.code)
    .bind(&new.label)
    .bind(&new.kind)
    .bind(new.value.to_string())
    .bind(&new.scope)
    .bind(dumps(&items))
    .bind(&new.scope_group)
    .bind(&new.condition)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "code": new.code,
        "label": new.label,
        "kind": new.kind,
        "value": new.value.to_string(),
        "scope": new.scope,
        "scope_items": items,
        "scope_group": new.scope_group,
        "condition": new.condition,
    }))?;
    done(change, reply.created())
}

async fn delete_adjustment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let agreement = agreement(&ctx, &user, &mut change).await?;
    let removed = sqlx::query("DELETE FROM oe_framework_adjustment WHERE id = $1 AND agreement_id = $2")
        .bind(ctx.id("adjustment_id")?)
        .bind(&agreement.id)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(REFUSED);
    }
    done(change, Reply::nothing())
}
