//! What a machine used up and what broke: fuel, parts and damage.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    money::Money,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use sqlx::QueryBuilder;

use crate::{Page, filtered, page};

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Fuel {
    id: Id,
    equipment_id: Id,
    logged_at: String,
    fuel_liters: Money,
    hour_meter_at_fill: Option<Money>,
    odometer_km_at_fill: Option<Money>,
    cost: Money,
    currency: String,
    supplier: Option<String>,
    fuel_type: Option<String>,
}

const FUEL_COUNT: &str = "SELECT count(*) FROM oe_equipment_fuel_log WHERE equipment_id = $1";
const FUEL: &str = "\
    SELECT id, equipment_id, logged_at, fuel_liters, hour_meter_at_fill, odometer_km_at_fill, cost, currency, \
           supplier, fuel_type \
      FROM oe_equipment_fuel_log WHERE equipment_id = $1 ORDER BY logged_at DESC LIMIT $2 OFFSET $3";

pub(crate) const ONE_FUEL: &str = "\
    SELECT id, equipment_id, logged_at, fuel_liters, hour_meter_at_fill, odometer_km_at_fill, cost, currency, \
           supplier, fuel_type \
      FROM oe_equipment_fuel_log WHERE id = $1";

pub async fn fuel(ctx: Ctx, _: Principal) -> Outcome {
    let machine = ask::required(ask::id(&ctx, "equipment_id")?)?;
    let page = page(&ctx)?;
    let total = sqlx::query_scalar(FUEL_COUNT).bind(machine).fetch_one(&ctx.pool).await?;
    let rows = sqlx::query_as(FUEL).bind(machine).bind(page.limit).bind(page.offset);
    let items: Vec<Fuel> = rows.fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

#[derive(Serialize, sqlx::FromRow)]
struct Efficiency {
    liters: Money,
    cost: Money,
}

/// Python adds a zero without its decimals, so nothing but zeros gives `0`.
const EFFICIENCY: &str = "\
    SELECT COALESCE(sum(fuel_liters) FILTER (WHERE fuel_liters <> 0), 0) AS liters, \
           COALESCE(sum(cost) FILTER (WHERE cost <> 0), 0) AS cost \
      FROM oe_equipment_fuel_log WHERE equipment_id = $1 AND logged_at >= $2 AND logged_at <= $3";

/// A text shaped like a day. Python compares it as text and does not ask whether the day exists.
fn day<'a>(ctx: &'a Ctx, name: &str) -> Result<&'a str, Stop> {
    let shaped = |text: &&str| {
        text.len() == 10
            && text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() })
    };
    ctx.query(name).filter(shaped).ok_or(Stop::Forward("a day Python may refuse"))
}

pub async fn efficiency(ctx: Ctx, _: Principal) -> Outcome {
    let machine = ask::required(ask::id(&ctx, "equipment_id")?)?;
    let (from, to) = (day(&ctx, "period_start")?, day(&ctx, "period_end")?);
    let sums: Efficiency =
        sqlx::query_as(EFFICIENCY).bind(machine).bind(from).bind(to).fetch_one(&ctx.pool).await.map_err(failed)?;
    Reply::json(&sums)
}

#[derive(Serialize, sqlx::FromRow)]
struct Part {
    id: Id,
    equipment_id: Id,
    work_order_id: Option<Id>,
    part_number: String,
    description: String,
    quantity: Money,
    unit_cost: Money,
    currency: String,
    logged_at: Option<String>,
}

const PARTS: &str = "\
    SELECT id, equipment_id, work_order_id, part_number, description, quantity, unit_cost, currency, logged_at \
      FROM oe_equipment_parts_log WHERE equipment_id = $1 ORDER BY created_at DESC LIMIT $2 OFFSET $3";

pub async fn parts(ctx: Ctx, _: Principal) -> Outcome {
    let machine = ask::required(ask::id(&ctx, "equipment_id")?)?;
    let page = page(&ctx)?;
    let rows = sqlx::query_as(PARTS).bind(machine).bind(page.limit).bind(page.offset);
    let rows: Vec<Part> = rows.fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Damage {
    id: Id,
    equipment_id: Id,
    reported_at: String,
    reported_by: Option<String>,
    severity: String,
    description: String,
    photos: Stored<Vec<String>>,
    repair_cost_estimate: Option<Money>,
    currency: String,
    status: String,
    work_order_id: Option<Id>,
}

const DAMAGE: &str = "\
    SELECT id, equipment_id, reported_at, reported_by, severity, description, photos::text AS photos, \
           repair_cost_estimate, currency, status, work_order_id \
      FROM oe_equipment_damage_report WHERE true";

pub(crate) const ONE_DAMAGE: &str = "\
    SELECT id, equipment_id, reported_at, reported_by, severity, description, photos::text AS photos, \
           repair_cost_estimate, currency, status, work_order_id \
      FROM oe_equipment_damage_report WHERE id = $1";

pub async fn damage(ctx: Ctx, _: Principal) -> Outcome {
    let (machine, status) = (ask::id(&ctx, "equipment_id")?, ctx.query("status"));
    let page = page(&ctx)?;
    let mut query = filtered(QueryBuilder::new(DAMAGE), machine, status, "reported_at", &page);
    let rows: Vec<Damage> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
