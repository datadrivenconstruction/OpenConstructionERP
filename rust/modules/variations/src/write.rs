//! Writes of a variation: removing its records, starting and voiding an order, changing a site
//! measurement, and the cost, schedule and daywork lines. Python keeps no history of these.
//!
//! Every refusal is left to Python, which words it in the user's language.

use oe_core::{
    Change, Ctx, Event, Events, Field, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{amount, flag, id, list, stripped, text, whole},
    json, moment, new_id,
    num::{Num, Plain},
    projects,
    stored::{self, Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{Measurement, ORDER, Order};

pub(crate) const MISSING: Stop = Stop::Forward("Python translates this refusal");

const CATEGORIES: [&str; 6] = ["labor", "material", "equipment", "subcontractor", "overhead", "profit"];
const SOURCES: [&str; 3] = ["manual", "from_bom", "from_estimate"];
const LINE_TYPES: [&str; 3] = ["labor", "material", "equipment"];

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python logs no activity for these"), Events::Silent("and publishes no event"))
}

// What the fields of a body may hold. Each returns nothing when Python may refuse or read otherwise.

pub(crate) fn choice(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 64)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// `FiniteDecimal`: below 1e22 in size, every digit kept.
pub(crate) fn finite(value: &Value) -> Option<Num> {
    let limit = Num::new(10_u128.pow(22), 0);
    amount(value).filter(|number| number.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
}

fn days(value: &Value) -> Option<i32> {
    whole(-3650, 3650)(value).and_then(|days| i32::try_from(days).ok())
}

/// A field of a change whose column takes no `null`: Python fails on one in its own way.
pub(crate) fn sent<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        other => Ok(other.flatten()),
    }
}

pub(crate) fn put<'t, T>(update: &mut Update, column: &'static str, value: Option<T>)
where
    T: sqlx::Encode<'t, sqlx::Postgres> + sqlx::Type<sqlx::Postgres>,
{
    if let Some(value) = value {
        update.put(column, value, "");
    }
}

pub(crate) fn put_number(update: &mut Update, column: &'static str, value: Option<Num>) {
    if let Some(value) = value {
        update.put(column, value.to_string(), "::text::numeric");
    }
}

fn read_number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// Quantity times rate, rounded half up to cents.
fn line_total(quantity: Num, rate: Num) -> Result<Num, Stop> {
    quantity.times(rate)?.round(2)
}

/// The record a query finds by the id in the path, if the user may open its project. The query locks
/// it and selects the project and the column that decides whether it may still be changed.
pub(crate) async fn locked(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    param: &'static str,
) -> Result<(String, Option<String>), Stop> {
    let id = ctx.id(param)?.to_owned();
    let row: Option<(Id, Option<String>)> =
        sqlx::query_as(sql).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let (project, state) = row.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok((id, state))
}

// Removing.

/// Delete the record in the path unless its state is one of those that close it.
async fn delete(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    select: &'static str,
    remove: &'static str,
    param: &'static str,
    closed: &[&str],
) -> Result<Written, Stop> {
    let (id, state) = locked(&ctx, &user, &mut change, select, param).await?;
    if state.is_some_and(|state| closed.contains(&state.as_str())) {
        return Err(MISSING);
    }
    sqlx::query(remove).bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

/// The handlers that only remove a record. What hangs on it is the database's to remove or to unlink.
macro_rules! removes {
    ($name:ident, $table:literal, $state:literal, $param:literal, $closed:expr) => {
        pub(crate) async fn $name(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
            let select = concat!("SELECT project_id, ", $state, " FROM ", $table, " WHERE id = $1 FOR UPDATE");
            let remove = concat!("DELETE FROM ", $table, " WHERE id = $1");
            delete(ctx, user, change, select, remove, $param, &$closed).await
        }
    };
}

removes!(delete_notice, "oe_variations_notice", "NULL::text", "notice_id", []);
removes!(
    delete_variation_request,
    "oe_variations_request",
    "status::text",
    "vr_id",
    ["approved", "rejected", "converted_to_vo"]
);
removes!(delete_variation_order, "oe_variations_order", "status::text", "vo_id", ["completed", "voided"]);
removes!(delete_daywork_sheet, "oe_variations_daywork_sheet", "status::text", "sheet_id", ["signed", "billed"]);
removes!(delete_disruption_claim, "oe_variations_disruption_claim", "status::text", "claim_id", ["agreed"]);
removes!(delete_eot_claim, "oe_variations_eot_claim", "status::text", "claim_id", ["granted"]);
removes!(delete_final_account, "oe_variations_final_account", "NULL::text", "fa_id", []);

// Site measurements.

/// A measurement the owner has agreed, marked by any text in the column, is closed.
const MEASUREMENT_STATE: &str = "SELECT project_id, NULLIF(agreed_with_owner_at, '')::text \
     FROM oe_variations_site_measurement WHERE id = $1 FOR UPDATE";

pub(crate) async fn delete_site_measurement(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, agreed) = locked(&ctx, &user, &mut change, MEASUREMENT_STATE, "sm_id").await?;
    if agreed.is_some() {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_variations_site_measurement WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub(crate) struct MeasurementChange {
    recorded_at: Option<Option<String>>,
    location: Option<String>,
    item: Option<String>,
    unit: Option<String>,
    quantity: Option<Num>,
    agreed_at: Option<Option<String>>,
    signature: Option<String>,
    photos: Option<Vec<String>>,
    notes: Option<String>,
    contract_line: Option<Option<String>>,
    order: Option<Option<String>>,
}

impl Input for MeasurementChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            recorded_at: fields.get("recorded_at", stripped(0, 40))?.sent(),
            location: sent(fields.get("location", stripped(0, 500))?)?,
            item: sent(fields.get("item_description", stripped(0, 5000))?)?,
            unit: sent(fields.get("unit", stripped(0, 20))?)?,
            quantity: sent(fields.get("measured_quantity", finite)?)?,
            agreed_at: fields.get("agreed_with_owner_at", stripped(0, 40))?.sent(),
            signature: sent(fields.get("owner_signature_ref", stripped(0, 255))?)?,
            photos: sent(fields.get("photos", list(0, usize::MAX, stripped(0, usize::MAX)))?)?,
            notes: sent(fields.get("notes", stripped(0, 10_000))?)?,
            contract_line: fields.get("contract_line_id", id)?.sent(),
            order: fields.get("variation_order_id", id)?.sent(),
        })
    }
}

pub(crate) async fn update_site_measurement(
    ctx: Ctx,
    user: Principal,
    new: MeasurementChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, agreed) = locked(&ctx, &user, &mut change, MEASUREMENT_STATE, "sm_id").await?;
    if agreed.is_some() {
        return Err(MISSING);
    }
    let mut update = Update::new("oe_variations_site_measurement");
    put(&mut update, "recorded_at", new.recorded_at);
    put(&mut update, "location", new.location);
    put(&mut update, "item_description", new.item);
    put(&mut update, "unit", new.unit);
    put_number(&mut update, "measured_quantity", new.quantity);
    put(&mut update, "agreed_with_owner_at", new.agreed_at);
    put(&mut update, "owner_signature_ref", new.signature);
    if let Some(photos) = new.photos {
        let photos = Value::Array(photos.into_iter().map(Value::String).collect());
        update.put("photos", json::dumps(&photos), "::text::json");
    }
    put(&mut update, "notes", new.notes);
    put(&mut update, "contract_line_id", new.contract_line);
    put(&mut update, "variation_order_id", new.order);
    update.run(&id, change.db()).await?;
    let row: Measurement = sqlx::query_as(crate::MEASUREMENT).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// Starting and voiding an order. Completing one asks the commitment matrix, which registers itself
// with the running Python server.

pub(crate) const ORDER_STATE: &str =
    "SELECT project_id, status::text FROM oe_variations_order WHERE id = $1 FOR UPDATE";
/// `datetime.now(UTC).isoformat()`.
/// The moment as the text columns hold it: with `+00:00`, not the `Z` of an answer.
pub(crate) async fn now_iso(change: &mut Change) -> Result<String, Stop> {
    Ok(sqlx::query_scalar(NOW).fetch_one(change.db()).await?)
}
const NOW: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
    'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')";

pub(crate) async fn moved(
    mut change: Change,
    id: &str,
    update: Update,
    name: &'static str,
    to: &'static str,
) -> Result<Written, Stop> {
    update.run(id, change.db()).await?;
    let order: Order = sqlx::query_as(ORDER).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let data = json!({ "project_id": order.project_id.0, "vo_id": id, "code": order.code, "to_status": to });
    let reply = Reply::json(&order)?;
    let event = Event { name, source_module: "variations", object: format!("variation_order:{id}"), data };
    Ok(change.done(reply, History::Silent("Python logs no activity for this"), Events::Send(vec![event])))
}

pub(crate) async fn start_variation_order(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, state) = locked(&ctx, &user, &mut change, ORDER_STATE, "vo_id").await?;
    if state.as_deref() != Some("issued") {
        return Err(MISSING);
    }
    let now: String = sqlx::query_scalar(NOW).fetch_one(change.db()).await.map_err(failed)?;
    let mut update = Update::new("oe_variations_order");
    update.put("status", "in_progress", "");
    update.put("implementation_started_at", now, "");
    moved(change, &id, update, "variations.vo.started", "in_progress").await
}

pub(crate) struct Voiding {
    reason: String,
}

impl Input for Voiding {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python counts the text as sent for the schema, and again once it is stripped.
        let reason = |value: &Value| text(3, 2000)(value).and_then(|_| stripped(3, 2000)(value));
        Ok(Self { reason: fields.get("reason", reason)?.required()? })
    }
}

pub(crate) async fn void_variation_order(
    ctx: Ctx,
    user: Principal,
    new: Voiding,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, state) = locked(&ctx, &user, &mut change, ORDER_STATE, "vo_id").await?;
    if !matches!(state.as_deref(), Some("issued" | "in_progress")) {
        return Err(MISSING);
    }
    let now: String = sqlx::query_scalar(NOW).fetch_one(change.db()).await.map_err(failed)?;
    let kept: Option<String> = sqlx::query_scalar("SELECT metadata::text FROM oe_variations_order WHERE id = $1")
        .bind(&id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let mut record = match kept.as_deref().map(serde_json::from_str::<Value>) {
        None | Some(Ok(Value::Null)) => Map::new(),
        Some(Ok(Value::Object(map))) if map.values().all(stored::alike) => map,
        _ => return Err(Stop::Forward("a stored record of another shape")),
    };
    record.insert("void_reason".to_owned(), new.reason.into());
    record.insert("voided_by".to_owned(), user.id.clone().into());
    record.insert("voided_at".to_owned(), now.into());
    let mut update = Update::new("oe_variations_order");
    update.put("status", "voided", "");
    update.put("metadata", json::dumps(&Value::Object(record)), "::text::json");
    moved(change, &id, update, "variations.vo.voided", "voided").await
}

// Cost impact lines.

#[derive(Serialize, FromRow)]
struct CostImpact {
    id: Id,
    variation_order_id: Id,
    category: String,
    description: String,
    quantity: String,
    unit: String,
    unit_rate: String,
    total: String,
    currency: String,
    source: String,
    created_at: String,
    updated_at: String,
}

const COST_IMPACT: &str = concat!(
    "SELECT id, variation_order_id, category, description, quantity::text AS quantity, unit, \
     unit_rate::text AS unit_rate, total::text AS total, currency, source, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_variations_cost_impact WHERE id = $1"
);

const COST_STATE: &str = "SELECT o.project_id, NULL::text FROM oe_variations_cost_impact l \
     JOIN oe_variations_order o ON o.id = l.variation_order_id WHERE l.id = $1 FOR UPDATE OF l";

/// The currency of the order a new line belongs to, if the user may open its project.
async fn order_of(ctx: &Ctx, user: &Principal, change: &mut Change, order: &str) -> Result<String, Stop> {
    let row: Option<(Id, String)> =
        sqlx::query_as("SELECT project_id, currency FROM oe_variations_order WHERE id = $1")
            .bind(order)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, currency) = row.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok(currency)
}

pub(crate) struct NewCost {
    order: String,
    category: String,
    description: String,
    quantity: Num,
    unit: String,
    rate: Num,
    currency: String,
    source: String,
}

impl Input for NewCost {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            order: fields.get("variation_order_id", id)?.required()?,
            category: fields.get("category", choice(&CATEGORIES))?.or("material".into())?,
            description: fields.get("description", stripped(0, 2000))?.or(String::new())?,
            quantity: fields.get("quantity", finite)?.or(Num::ZERO)?,
            unit: fields.get("unit", stripped(0, 20))?.or(String::new())?,
            rate: fields.get("unit_rate", finite)?.or(Num::ZERO)?,
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            source: fields.get("source", choice(&SOURCES))?.or("manual".into())?,
        })
    }
}

pub(crate) async fn create_cost_impact(
    ctx: Ctx,
    user: Principal,
    new: NewCost,
    mut change: Change,
) -> Result<Written, Stop> {
    let of_order = order_of(&ctx, &user, &mut change, &new.order).await?;
    let row = add_cost(&mut change, &new, &new.order, &of_order).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

async fn add_cost(change: &mut Change, new: &NewCost, order: &str, of_order: &str) -> Result<CostImpact, Stop> {
    let currency = if new.currency.is_empty() { of_order } else { new.currency.as_str() };
    let total = line_total(new.quantity, new.rate)?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_variations_cost_impact (id, created_at, updated_at, variation_order_id, category, \
         description, quantity, unit, unit_rate, total, currency, source) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7::text::numeric, $8::text::numeric, $9, $10 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(order)
    .bind(&new.category)
    .bind(&new.description)
    .bind(new.quantity.to_string())
    .bind(&new.unit)
    .bind(new.rate.to_string())
    .bind(total.to_string())
    .bind(currency)
    .bind(&new.source)
    .execute(change.db())
    .await?;
    let mut row: CostImpact = sqlx::query_as(COST_IMPACT).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    // The answer shows the numbers as sent, before the columns round them.
    row.quantity = Plain(new.quantity).to_string();
    row.unit_rate = Plain(new.rate).to_string();
    row.total = Plain(total).to_string();
    Ok(row)
}

/// `BULK_LINES_MAX`; Python words the refusal of a longer list.
const BULK_MAX: usize = 500;

pub(crate) async fn bulk_cost_impacts(
    ctx: Ctx,
    user: Principal,
    lines: Vec<NewCost>,
    mut change: Change,
) -> Result<Written, Stop> {
    let order = ctx.id("vo_id")?.to_owned();
    let of_order = order_of(&ctx, &user, &mut change, &order).await?;
    if lines.len() > BULK_MAX {
        return Err(MISSING);
    }
    let mut rows = Vec::with_capacity(lines.len());
    // The order in the path wins over the one a line names.
    for line in &lines {
        rows.push(add_cost(&mut change, line, &order, &of_order).await?);
    }
    let reply = Reply::json(&rows)?.created();
    Ok(done(change, reply))
}

pub(crate) struct CostChange {
    category: Option<String>,
    description: Option<String>,
    quantity: Option<Num>,
    unit: Option<String>,
    rate: Option<Num>,
    currency: Option<String>,
    source: Option<String>,
}

impl Input for CostChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            category: sent(fields.get("category", choice(&CATEGORIES))?)?,
            description: sent(fields.get("description", stripped(0, 2000))?)?,
            quantity: sent(fields.get("quantity", finite)?)?,
            unit: sent(fields.get("unit", stripped(0, 20))?)?,
            rate: sent(fields.get("unit_rate", finite)?)?,
            currency: sent(fields.get("currency", stripped(0, 10))?)?,
            source: sent(fields.get("source", choice(&SOURCES))?)?,
        })
    }
}

pub(crate) async fn update_cost_impact(
    ctx: Ctx,
    user: Principal,
    new: CostChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, _) = locked(&ctx, &user, &mut change, COST_STATE, "line_id").await?;
    let row: CostImpact = sqlx::query_as(COST_IMPACT).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let quantity = new.quantity.map_or_else(|| read_number(&row.quantity), Ok)?;
    let rate = new.rate.map_or_else(|| read_number(&row.unit_rate), Ok)?;
    let mut update = Update::new("oe_variations_cost_impact");
    put(&mut update, "category", new.category);
    put(&mut update, "description", new.description);
    put_number(&mut update, "quantity", new.quantity);
    put(&mut update, "unit", new.unit);
    put_number(&mut update, "unit_rate", new.rate);
    put(&mut update, "currency", new.currency);
    put(&mut update, "source", new.source);
    // Python writes the total even when nothing was sent.
    put_number(&mut update, "total", Some(line_total(quantity, rate)?));
    update.run(&id, change.db()).await?;
    let row: CostImpact = sqlx::query_as(COST_IMPACT).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_cost_impact(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let remove = "DELETE FROM oe_variations_cost_impact WHERE id = $1";
    delete(ctx, user, change, COST_STATE, remove, "line_id", &[]).await
}

// Schedule impact lines.

#[derive(Serialize, FromRow)]
struct ScheduleImpact {
    id: Id,
    variation_order_id: Id,
    affected_activity_ref: String,
    original_finish_date: Option<String>,
    revised_finish_date: Option<String>,
    days_added: i32,
    is_critical_path: bool,
    justification: String,
    created_at: String,
    updated_at: String,
}

const SCHEDULE_IMPACT: &str = concat!(
    "SELECT id, variation_order_id, affected_activity_ref, original_finish_date, revised_finish_date, \
     days_added, is_critical_path, justification, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_variations_schedule_impact WHERE id = $1"
);

const SCHEDULE_STATE: &str = "SELECT o.project_id, NULL::text FROM oe_variations_schedule_impact l \
     JOIN oe_variations_order o ON o.id = l.variation_order_id WHERE l.id = $1 FOR UPDATE OF l";

async fn schedule_impact(change: &mut Change, id: &str) -> Result<ScheduleImpact, Stop> {
    sqlx::query_as(SCHEDULE_IMPACT).bind(id).fetch_one(change.db()).await.map_err(failed)
}

pub(crate) struct NewSchedule {
    order: String,
    activity: String,
    original: Option<String>,
    revised: Option<String>,
    days: i32,
    critical: bool,
    justification: String,
}

impl Input for NewSchedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            order: fields.get("variation_order_id", id)?.required()?,
            activity: fields.get("affected_activity_ref", stripped(0, 255))?.or(String::new())?,
            original: fields.get("original_finish_date", stripped(0, 20))?.optional(),
            revised: fields.get("revised_finish_date", stripped(0, 20))?.optional(),
            days: fields.get("days_added", days)?.or(0)?,
            critical: fields.get("is_critical_path", flag)?.or(false)?,
            justification: fields.get("justification", stripped(0, 5000))?.or(String::new())?,
        })
    }
}

pub(crate) async fn create_schedule_impact(
    ctx: Ctx,
    user: Principal,
    new: NewSchedule,
    mut change: Change,
) -> Result<Written, Stop> {
    order_of(&ctx, &user, &mut change, &new.order).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_variations_schedule_impact (id, created_at, updated_at, variation_order_id, \
         affected_activity_ref, original_finish_date, revised_finish_date, days_added, is_critical_path, \
         justification) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.order)
    .bind(&new.activity)
    .bind(&new.original)
    .bind(&new.revised)
    .bind(new.days)
    .bind(new.critical)
    .bind(&new.justification)
    .execute(change.db())
    .await?;
    let row = schedule_impact(&mut change, &id).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

pub(crate) struct ScheduleChange {
    activity: Option<String>,
    original: Option<Option<String>>,
    revised: Option<Option<String>>,
    days: Option<i32>,
    critical: Option<bool>,
    justification: Option<String>,
}

impl Input for ScheduleChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            activity: sent(fields.get("affected_activity_ref", stripped(0, 255))?)?,
            original: fields.get("original_finish_date", stripped(0, 20))?.sent(),
            revised: fields.get("revised_finish_date", stripped(0, 20))?.sent(),
            days: sent(fields.get("days_added", days)?)?,
            critical: sent(fields.get("is_critical_path", flag)?)?,
            justification: sent(fields.get("justification", stripped(0, 5000))?)?,
        })
    }
}

pub(crate) async fn update_schedule_impact(
    ctx: Ctx,
    user: Principal,
    new: ScheduleChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, _) = locked(&ctx, &user, &mut change, SCHEDULE_STATE, "line_id").await?;
    let mut update = Update::new("oe_variations_schedule_impact");
    put(&mut update, "affected_activity_ref", new.activity);
    put(&mut update, "original_finish_date", new.original);
    put(&mut update, "revised_finish_date", new.revised);
    put(&mut update, "days_added", new.days);
    put(&mut update, "is_critical_path", new.critical);
    put(&mut update, "justification", new.justification);
    update.run(&id, change.db()).await?;
    let row = schedule_impact(&mut change, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_schedule_impact(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let remove = "DELETE FROM oe_variations_schedule_impact WHERE id = $1";
    delete(ctx, user, change, SCHEDULE_STATE, remove, "line_id", &[]).await
}

// Daywork lines. The sheet is locked before its lines are summed, so that two changes at once
// cannot leave a total that misses one of them.

#[derive(Serialize, FromRow)]
struct DayworkLine {
    id: Id,
    sheet_id: Id,
    line_type: String,
    description: String,
    quantity: String,
    unit: String,
    unit_rate: String,
    total: String,
    worker_name: Option<String>,
    equipment_code: Option<String>,
    created_at: String,
    updated_at: String,
}

const DAYWORK_LINE: &str = concat!(
    "SELECT id, sheet_id, line_type, description, quantity::text AS quantity, unit, \
     unit_rate::text AS unit_rate, total::text AS total, worker_name, equipment_code, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_variations_daywork_line WHERE id = $1"
);

#[derive(FromRow)]
struct Sheet {
    id: Id,
    project_id: Id,
    status: String,
    markup_percent: String,
}

const SHEET: &str = "SELECT id, project_id, status, markup_percent::text AS markup_percent \
     FROM oe_variations_daywork_sheet WHERE id = $1 FOR UPDATE";
const SHEET_OF_LINE: &str = "SELECT id, project_id, status, markup_percent::text AS markup_percent \
     FROM oe_variations_daywork_sheet WHERE id = (SELECT sheet_id FROM oe_variations_daywork_line WHERE id = $1) \
     FOR UPDATE";

/// The sheet the query finds, locked, if the user may open its project and it still takes changes.
async fn open_sheet(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    key: &str,
) -> Result<Sheet, Stop> {
    let sheet: Option<Sheet> = sqlx::query_as(sql).bind(key).fetch_optional(change.db()).await.map_err(failed)?;
    let sheet = sheet.ok_or(MISSING)?;
    projects::check(&ctx.pool, &sheet.project_id.0, user, Rule::Shared).await?;
    if sheet.status == "signed" || sheet.status == "billed" {
        return Err(MISSING);
    }
    Ok(sheet)
}

/// Sum the lines and add the markup, rounded half even as `Decimal.quantize` does by default.
async fn total_sheet(change: &mut Change, sheet: &Sheet) -> Result<(), Stop> {
    let sum: String =
        sqlx::query_scalar("SELECT COALESCE(SUM(total), 0)::text FROM oe_variations_daywork_line WHERE sheet_id = $1")
            .bind(&sheet.id.0)
            .fetch_one(change.db())
            .await?;
    let subtotal = read_number(&sum)?;
    let factor = Num::ONE.plus(read_number(&sheet.markup_percent)?.over(Num::HUNDRED)?)?;
    let mut update = Update::new("oe_variations_daywork_sheet");
    put_number(&mut update, "subtotal_amount", Some(subtotal));
    put_number(&mut update, "total_amount", Some(subtotal.times(factor)?.round_even(2)?));
    update.run(&sheet.id.0, change.db()).await?;
    Ok(())
}

async fn daywork_line(change: &mut Change, id: &str) -> Result<DayworkLine, Stop> {
    let row: Option<DayworkLine> =
        sqlx::query_as(DAYWORK_LINE).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(MISSING)
}

pub(crate) struct NewLine {
    sheet: String,
    kind: String,
    description: String,
    quantity: Num,
    unit: String,
    rate: Num,
    worker: Option<String>,
    equipment: Option<String>,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            sheet: fields.get("sheet_id", id)?.required()?,
            kind: fields.get("line_type", choice(&LINE_TYPES))?.or("labor".into())?,
            description: fields.get("description", stripped(0, 2000))?.or(String::new())?,
            quantity: fields.get("quantity", finite)?.or(Num::ZERO)?,
            unit: fields.get("unit", stripped(0, 20))?.or(String::new())?,
            rate: fields.get("unit_rate", finite)?.or(Num::ZERO)?,
            worker: fields.get("worker_name", stripped(0, 255))?.optional(),
            equipment: fields.get("equipment_code", stripped(0, 100))?.optional(),
        })
    }
}

pub(crate) async fn create_daywork_line(
    ctx: Ctx,
    user: Principal,
    new: NewLine,
    mut change: Change,
) -> Result<Written, Stop> {
    let sheet = open_sheet(&ctx, &user, &mut change, SHEET, &new.sheet).await?;
    let id = add_line(&mut change, &new, &new.sheet).await?;
    total_sheet(&mut change, &sheet).await?;
    let row = daywork_line(&mut change, &id).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

async fn add_line(change: &mut Change, new: &NewLine, sheet: &str) -> Result<String, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_variations_daywork_line (id, created_at, updated_at, sheet_id, line_type, description, \
         quantity, unit, unit_rate, total, worker_name, equipment_code) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7::text::numeric, $8::text::numeric, $9, $10 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(sheet)
    .bind(&new.kind)
    .bind(&new.description)
    .bind(new.quantity.to_string())
    .bind(&new.unit)
    .bind(new.rate.to_string())
    .bind(line_total(new.quantity, new.rate)?.to_string())
    .bind(&new.worker)
    .bind(&new.equipment)
    .execute(change.db())
    .await?;
    Ok(id)
}

pub(crate) async fn bulk_daywork_lines(
    ctx: Ctx,
    user: Principal,
    lines: Vec<NewLine>,
    mut change: Change,
) -> Result<Written, Stop> {
    let key = ctx.id("sheet_id")?.to_owned();
    if lines.len() > BULK_MAX {
        return Err(MISSING);
    }
    let sheet = open_sheet(&ctx, &user, &mut change, SHEET, &key).await?;
    let mut rows = Vec::with_capacity(lines.len());
    for line in &lines {
        let id = add_line(&mut change, line, &key).await?;
        rows.push(daywork_line(&mut change, &id).await?);
    }
    if !rows.is_empty() {
        total_sheet(&mut change, &sheet).await?;
    }
    let reply = Reply::json(&rows)?.created();
    Ok(done(change, reply))
}

pub(crate) struct LineChange {
    kind: Option<String>,
    description: Option<String>,
    quantity: Option<Num>,
    unit: Option<String>,
    rate: Option<Num>,
    worker: Option<Option<String>>,
    equipment: Option<Option<String>>,
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: sent(fields.get("line_type", choice(&LINE_TYPES))?)?,
            description: sent(fields.get("description", stripped(0, 2000))?)?,
            quantity: sent(fields.get("quantity", finite)?)?,
            unit: sent(fields.get("unit", stripped(0, 20))?)?,
            rate: sent(fields.get("unit_rate", finite)?)?,
            worker: fields.get("worker_name", stripped(0, 255))?.sent(),
            equipment: fields.get("equipment_code", stripped(0, 100))?.sent(),
        })
    }
}

pub(crate) async fn update_daywork_line(
    ctx: Ctx,
    user: Principal,
    new: LineChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?.to_owned();
    let sheet = open_sheet(&ctx, &user, &mut change, SHEET_OF_LINE, &id).await?;
    let row = daywork_line(&mut change, &id).await?;
    let quantity = new.quantity.map_or_else(|| read_number(&row.quantity), Ok)?;
    let rate = new.rate.map_or_else(|| read_number(&row.unit_rate), Ok)?;
    let mut update = Update::new("oe_variations_daywork_line");
    put(&mut update, "line_type", new.kind);
    put(&mut update, "description", new.description);
    put_number(&mut update, "quantity", new.quantity);
    put(&mut update, "unit", new.unit);
    put_number(&mut update, "unit_rate", new.rate);
    put(&mut update, "worker_name", new.worker);
    put(&mut update, "equipment_code", new.equipment);
    put_number(&mut update, "total", Some(line_total(quantity, rate)?));
    update.run(&id, change.db()).await?;
    total_sheet(&mut change, &sheet).await?;
    let row = daywork_line(&mut change, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_daywork_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?.to_owned();
    let sheet = open_sheet(&ctx, &user, &mut change, SHEET_OF_LINE, &id).await?;
    let gone =
        sqlx::query("DELETE FROM oe_variations_daywork_line WHERE id = $1").bind(&id).execute(change.db()).await?;
    // Removed by somebody else while this waited for the sheet.
    if gone.rows_affected() == 0 {
        return Err(MISSING);
    }
    total_sheet(&mut change, &sheet).await?;
    Ok(done(change, Reply::nothing()))
}
