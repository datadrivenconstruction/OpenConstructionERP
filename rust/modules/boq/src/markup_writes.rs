//! A markup line is added, changed or removed. Lines on the final price and lines that follow a cost
//! index are judged by calculations of Python, which answers for them.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields as Sent, History, Input, Principal, Refusal, Reply, Stop, Update, Written,
    body::{amount, flag, id, one_of, record, stripped, whole},
    json::{dumps, truthy},
    new_id,
    num::{Num, float_of},
};
use serde_json::{Map, Value, json};

use crate::{access, bill_writes::event, markups, stored::object};

const UNRECORDED: &str = "Python writes no row of the platform history for this change";
const TYPES: [&str; 4] = ["percentage", "fixed", "banded", "escalation"];
const CATEGORIES: [&str; 8] =
    ["overhead", "profit", "tax", "contingency", "insurance", "bond", "tender_adjustment", "other"];
const BASES: [&str; 4] = ["direct_cost", "subtotal", "cumulative", "final_price"];
const CARD: &str = "rate_card";
const CARD_KEYS: [&str; 3] = ["bands", "rounding_step", "minimum_amount"];

/// `float` with `ge=-100` and `le=100`, sent as a number.
fn share(value: &Value) -> Option<f64> {
    value.as_f64().filter(|share| (-100.0..=100.0).contains(share) && !(*share == 0.0 && share.is_sign_negative()))
}

/// `FiniteDecimal` with `ge=0`, short enough that both sides write it alike.
fn sum(value: &Value) -> Option<Num> {
    amount(value).filter(|sum| !sum.is_negative() && sum.places() <= 6)
}

fn place(value: &Value) -> Option<i64> {
    whole(0, i64::from(i32::MAX - 1))(value)
}

/// `str(value)` of the float.
fn written(share: f64) -> String {
    dumps(&json!(share))
}

fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

fn missing() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, "Markup not found").into()
}

fn refused(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into()
}

/// `_validate_markup_shape`. Where it refuses, or the calculation is not here, Python answers.
fn shape(kind: &str, metadata: &Map<String, Value>) -> Result<(), Stop> {
    let stated = |key: &str| metadata.get(key).is_some_and(|value| !value.is_null() && value.as_str() != Some(""));
    if ["rounding_step", "minimum_amount", "base_deduction"].iter().any(|key| stated(key)) {
        return Err(Stop::Forward("an amount of a final price"));
    }
    match kind {
        "escalation" => Err(Stop::Forward("a markup line that follows a cost index")),
        "banded" if markups::bands(metadata)?.is_empty() => Err(Stop::Forward("a banded line without bands")),
        _ => Ok(()),
    }
}

/// `_validate_markup_scope`
async fn scope(
    change: &mut Change,
    bill: &str,
    position: Option<&str>,
    overrides: Option<&str>,
    own: Option<&str>,
) -> Result<(), Stop> {
    if overrides.is_some() && position.is_none() {
        return Err(refused("A markup can only override another line inside a scope; set scope_position_id as well."));
    }
    if let Some(position) = position {
        let of: Option<String> = sqlx::query_scalar("SELECT boq_id FROM oe_boq_position WHERE id = $1")
            .bind(position)
            .fetch_optional(change.db())
            .await?;
        if of.as_deref() != Some(bill) {
            return Err(refused("scope_position_id must name a position on this BOQ."));
        }
    }
    if let Some(overrides) = overrides {
        if own == Some(overrides) {
            return Err(refused("A markup cannot override itself."));
        }
        let target: Option<(String, Option<String>, String)> =
            sqlx::query_as("SELECT boq_id, scope_position_id, apply_to FROM oe_boq_markup WHERE id = $1")
                .bind(overrides)
                .fetch_optional(change.db())
                .await?;
        let Some((_, scoped, base)) = target.filter(|target| target.0 == bill) else {
            return Err(refused("overrides_id must name a markup on this BOQ."));
        };
        if scoped.is_some() {
            return Err(refused("Only a bill-wide markup can be overridden; that line is itself scoped."));
        }
        if base.to_lowercase() == "final_price" {
            return Err(Stop::Forward("Python translates this refusal"));
        }
    }
    Ok(())
}

async fn open(change: &mut Change, bill: &str) -> Result<(), Stop> {
    let locked: Option<bool> = sqlx::query_scalar("SELECT is_locked FROM oe_boq_boq WHERE id = $1 FOR UPDATE")
        .bind(bill)
        .fetch_optional(change.db())
        .await?;
    if locked != Some(false) {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    Ok(())
}

async fn answer(change: &mut Change, markup: &str) -> Result<Reply, Stop> {
    let row = markups::one(change.db(), markup).await?;
    Reply::json(&row.shown()?)
}

pub(crate) struct NewMarkup {
    name: String,
    kind: String,
    category: String,
    percentage: f64,
    fixed: Num,
    base: String,
    order: i64,
    active: bool,
    scope: Option<String>,
    overrides: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewMarkup {
    fn read(_: &Ctx, fields: &Sent) -> Result<Self, Stop> {
        let kind = fields.get("markup_type", one_of(&TYPES))?.sent();
        let category = fields.get("category", one_of(&CATEGORIES))?.sent();
        let base = fields.get("apply_to", one_of(&BASES))?.sent();
        let new = Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: filled(kind)?.unwrap_or_else(|| "percentage".to_owned()),
            category: filled(category)?.unwrap_or_else(|| "overhead".to_owned()),
            percentage: fields.get("percentage", share)?.or(0.0)?,
            fixed: fields.get("fixed_amount", sum)?.or(Num::ZERO)?,
            base: filled(base)?.unwrap_or_else(|| "direct_cost".to_owned()),
            order: fields.get("sort_order", place)?.or(0)?,
            active: fields.get("is_active", flag)?.or(true)?,
            scope: fields.get("scope_position_id", id)?.optional(),
            overrides: fields.get("overrides_id", id)?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        };
        if new.percentage < 0.0 && new.category != "tender_adjustment" {
            return Err(Stop::Forward("Python translates this refusal"));
        }
        Ok(new)
    }
}

pub(crate) async fn add(ctx: Ctx, user: Principal, mut new: NewMarkup, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    open(&mut change, bill).await?;
    scope(&mut change, bill, new.scope.as_deref(), new.overrides.as_deref(), None).await?;
    shape(&new.kind, &new.metadata)?;
    if new.base == "final_price" {
        return Err(Stop::Forward("a markup line on the final price"));
    }
    new.metadata.shift_remove(CARD);
    let markup = new_id();
    sqlx::query(
        "INSERT INTO oe_boq_markup (id, created_at, updated_at, boq_id, name, markup_type, category, percentage, \
         fixed_amount, apply_to, sort_order, is_active, scope_position_id, overrides_id, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, \
         CASE WHEN $9 > 0 THEN $9 ELSE \
         (SELECT COALESCE(max(sort_order), -1) + 1 FROM oe_boq_markup WHERE boq_id = $2) END, \
         $10, $11, $12, $13::text::json FROM clock_timestamp() t",
    )
    .bind(&markup)
    .bind(bill)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.category)
    .bind(written(new.percentage))
    .bind(new.fixed.to_string())
    .bind(&new.base)
    .bind(i32::try_from(new.order).map_err(|_| Stop::Forward("a large place"))?)
    .bind(new.active)
    .bind(&new.scope)
    .bind(&new.overrides)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    let reply = answer(&mut change, &markup).await?.created();
    let created = event("boq.markup.created", bill, json!({"markup_id": markup, "boq_id": bill, "name": new.name}));
    Ok(change.done(reply, History::Silent(UNRECORDED), Events::Send(vec![created])))
}

pub(crate) struct Changes {
    name: Option<String>,
    kind: Option<String>,
    category: Option<String>,
    percentage: Option<f64>,
    fixed: Option<Num>,
    base: Option<String>,
    order: Option<i64>,
    active: Option<bool>,
    scope: Option<Option<String>>,
    overrides: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Sent) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?.sent())?,
            kind: filled(fields.get("markup_type", one_of(&TYPES))?.sent())?,
            category: filled(fields.get("category", one_of(&CATEGORIES))?.sent())?,
            percentage: filled(fields.get("percentage", share)?.sent())?,
            fixed: filled(fields.get("fixed_amount", sum)?.sent())?,
            base: filled(fields.get("apply_to", one_of(&BASES))?.sent())?,
            order: filled(fields.get("sort_order", place)?.sent())?,
            active: filled(fields.get("is_active", flag)?.sent())?,
            scope: fields.get("scope_position_id", id)?.sent(),
            overrides: fields.get("overrides_id", id)?.sent(),
            metadata: filled(fields.get("metadata", record)?.sent())?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct Kept {
    boq_id: String,
    markup_type: String,
    category: String,
    percentage: String,
    apply_to: String,
    scope_position_id: Option<String>,
    overrides_id: Option<String>,
    metadata: Option<String>,
}

/// The line in the path, locked, if it is a line of the bill in the path.
async fn kept(change: &mut Change, markup: &str, bill: &str) -> Result<Kept, Stop> {
    let row: Option<Kept> = sqlx::query_as(
        "SELECT boq_id, markup_type, category, percentage, apply_to, scope_position_id, overrides_id, \
         metadata::text AS metadata FROM oe_boq_markup WHERE id = $1 FOR UPDATE",
    )
    .bind(markup)
    .fetch_optional(change.db())
    .await?;
    row.filter(|row| row.boq_id == bill).ok_or_else(missing)
}

pub(crate) async fn update(ctx: Ctx, user: Principal, new: Changes, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let markup = ctx.id("markup_id")?;
    let old = kept(&mut change, markup, bill).await?;
    open(&mut change, bill).await?;
    if new.scope.is_some() || new.overrides.is_some() {
        let position = new.scope.clone().unwrap_or_else(|| old.scope_position_id.clone());
        let overrides = new.overrides.clone().unwrap_or_else(|| old.overrides_id.clone());
        scope(&mut change, bill, position.as_deref(), overrides.as_deref(), Some(markup)).await?;
    }

    let existing = object(old.metadata.as_deref())?;
    let mut merged = existing.clone();
    if let Some(mut sent) = new.metadata.clone() {
        // Python takes the card off a line whose tiers or amounts no longer match it.
        if existing.get(CARD).is_some_and(truthy) && CARD_KEYS.iter().any(|key| sent.contains_key(*key)) {
            return Err(Stop::Forward("a line that names a rate card"));
        }
        sent.shift_remove(CARD);
        merged.extend(sent);
    }
    if new.kind.is_some() || new.metadata.is_some() {
        shape(new.kind.as_deref().unwrap_or(&old.markup_type), &merged)?;
    }
    if new.percentage.is_some() || new.category.is_some() {
        let category = new.category.as_deref().unwrap_or(&old.category);
        let percentage = match new.percentage {
            Some(percentage) => percentage,
            None => float_of(&old.percentage)?.ok_or(Stop::Forward("a percentage that is no number"))?,
        };
        if percentage < 0.0 && category != "tender_adjustment" {
            return Err(Stop::Forward("Python translates this refusal"));
        }
    }
    let judged = new.base.is_some()
        || new.kind.is_some()
        || new.category.is_some()
        || new.percentage.is_some()
        || new.metadata.is_some()
        || new.active.is_some()
        || new.scope.is_some();
    if judged && new.base.as_deref().unwrap_or(&old.apply_to).to_lowercase() == "final_price" {
        return Err(Stop::Forward("a markup line on the final price"));
    }

    let mut update = Update::new("oe_boq_markup");
    let mut fields: Vec<&str> = Vec::new();
    macro_rules! put {
        ($field:literal, $column:literal, $value:expr, $cast:literal) => {
            if let Some(value) = $value {
                update.put($column, value, $cast);
                fields.push($field);
            }
        };
    }
    put!("name", "name", new.name, "");
    put!("markup_type", "markup_type", new.kind, "");
    put!("category", "category", new.category, "");
    put!("percentage", "percentage", new.percentage.map(written), "");
    put!("fixed_amount", "fixed_amount", new.fixed.map(|sum| sum.to_string()), "");
    put!("apply_to", "apply_to", new.base, "");
    let order = new.order.map(i32::try_from).transpose().map_err(|_| Stop::Forward("a large place"))?;
    put!("sort_order", "sort_order", order, "");
    put!("is_active", "is_active", new.active, "");
    put!("scope_position_id", "scope_position_id", new.scope, "");
    put!("overrides_id", "overrides_id", new.overrides, "");
    put!("metadata_", "metadata", new.metadata.map(|_| dumps(&Value::Object(merged))), "::text::json");
    update.run(markup, change.db()).await?;
    let reply = answer(&mut change, markup).await?;
    let events = if fields.is_empty() {
        Vec::new()
    } else {
        vec![event("boq.markup.updated", bill, json!({"markup_id": markup, "boq_id": bill, "fields": fields}))]
    };
    Ok(change.done(reply, History::Silent(UNRECORDED), Events::Send(events)))
}

pub(crate) async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let markup = ctx.id("markup_id")?;
    kept(&mut change, markup, bill).await?;
    open(&mut change, bill).await?;
    sqlx::query("DELETE FROM oe_boq_markup WHERE id = $1").bind(markup).execute(change.db()).await?;
    let deleted = event("boq.markup.deleted", bill, json!({"markup_id": markup, "boq_id": bill}));
    Ok(change.done(Reply::nothing(), History::Silent(UNRECORDED), Events::Send(vec![deleted])))
}
