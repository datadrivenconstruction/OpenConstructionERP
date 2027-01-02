//! The figures of one machine and of the whole fleet for the month so far.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, moment, num::Num, stored::failed, text::day};
use serde_json::json;
use time::{Date, Duration, OffsetDateTime};

use crate::write::missing;

pub(crate) fn routes(module: Module) -> Module {
    let read = || Access::NoProject { permission: Some(crate::READ), reason: "a machine belongs to no project" };
    let one = "/api/v1/equipment/equipment/{equipment_id}/dashboard";
    let fleet = "/api/v1/equipment/dashboard/fleet";
    module.get("equipment_dashboard", one, read(), State::On, machine).get(
        "fleet_dashboard",
        fleet,
        read(),
        State::On,
        all,
    )
}

const BUSY: &str = "SELECT equipment_id, start_date, end_date FROM oe_equipment_rental \
                    WHERE $1::text IS NULL OR equipment_id = $1";
const OPEN: &str = "SELECT count(*) FROM oe_equipment_work_order \
                    WHERE status IN ('scheduled', 'in_progress') AND ($1::text IS NULL OR equipment_id = $1)";
const FUEL: &str = "SELECT coalesce(sum(cost), 0)::text FROM oe_equipment_fuel_log \
                    WHERE logged_at >= $1 AND logged_at <= $2 AND ($3::text IS NULL OR equipment_id = $3)";
const EXPIRING: &str = "SELECT count(*) FROM oe_equipment_inspection \
                        WHERE valid_until >= $1 AND valid_until <= $2 AND ($3::text IS NULL OR equipment_id = $3)";

/// The month so far and the day a month from now.
struct Month {
    first: Date,
    today: Date,
    soon: Date,
}

impl Month {
    fn now() -> Self {
        let today = OffsetDateTime::now_utc().date();
        let first = today.replace_day(1).unwrap_or(today);
        Self { first, today, soon: today.saturating_add(Duration::days(30)) }
    }
}

type Rented = (String, Option<String>, Option<String>);

/// Days of the month so far covered by any of the rentals.
fn busy(rentals: &[&Rented], month: &Month) -> i64 {
    let mut spans: Vec<(Date, Date)> = rentals
        .iter()
        .filter_map(|(_, from, to)| {
            let from = from.as_deref().and_then(day)?;
            let to = to.as_deref().filter(|to| !to.is_empty()).and_then(day).unwrap_or(month.today);
            let (from, to) = (from.max(month.first), to.min(month.today));
            (to >= from).then_some((from, to))
        })
        .collect();
    spans.sort_unstable();
    let length = |(from, to): (Date, Date)| (to - from).whole_days() + 1;
    let mut spans = spans.into_iter();
    let Some(mut current) = spans.next() else { return 0 };
    let mut days = 0;
    for (from, to) in spans {
        if current.1.next_day().is_none_or(|next| from <= next) {
            current.1 = current.1.max(to);
        } else {
            days += length(current);
            current = (from, to);
        }
    }
    days + length(current)
}

fn share(rentals: &[&Rented], month: &Month) -> f64 {
    let total = (month.today - month.first).whole_days() + 1;
    (100.0 * busy(rentals, month) as f64 / total.max(1) as f64).min(100.0)
}

fn rounded(percent: f64) -> Result<f64, oe_core::Stop> {
    Num::of_float(percent)?.round_even(2)?.float()
}

/// A sum of nothing is a plain zero, as `Decimal(str(raw or "0"))` makes it.
fn money(sum: String) -> Result<String, oe_core::Stop> {
    Ok(if Num::read(&sum)?.is_some_and(Num::is_zero) { "0".to_owned() } else { sum })
}

async fn machine(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("equipment_id")?;
    let row: Option<(String, String, String, Option<String>)> = sqlx::query_as(concat!(
        "SELECT code, name, status, ",
        moment!("last_telemetry_at"),
        " FROM oe_equipment_equipment WHERE id = $1"
    ))
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let (code, name, status, last) = row.ok_or_else(|| missing("Equipment not found"))?;
    let month = Month::now();
    let (first, today) = (month.first.to_string(), month.today.to_string());
    let fuel: String =
        sqlx::query_scalar(FUEL).bind(&first).bind(&today).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    let open: i64 = sqlx::query_scalar(OPEN).bind(id).fetch_one(&ctx.pool).await?;
    let expiring: i64 =
        sqlx::query_scalar(EXPIRING).bind(&today).bind(month.soon.to_string()).bind(id).fetch_one(&ctx.pool).await?;
    let expired: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_equipment_inspection WHERE equipment_id = $1 \
         GROUP BY inspection_type HAVING max(valid_until COLLATE \"C\") < $2)",
    )
    .bind(id)
    .bind(&today)
    .fetch_one(&ctx.pool)
    .await?;
    let rentals: Vec<Rented> = sqlx::query_as(BUSY).bind(id).fetch_all(&ctx.pool).await?;
    Reply::json(&json!({
        "equipment_id": id,
        "code": code,
        "name": name,
        "utilization_pct": rounded(share(&rentals.iter().collect::<Vec<_>>(), &month))?,
        "fuel_cost_mtd": money(fuel)?,
        "open_work_orders": open,
        "expiring_inspections": expiring,
        "blocked": status != "active" || expired,
        "status": status,
        "last_telemetry_at": last,
    }))
}

async fn all(ctx: Ctx, _: Principal) -> Outcome {
    let units: Vec<(String, String, String)> =
        sqlx::query_as("SELECT id, status, type_code FROM oe_equipment_equipment ORDER BY id LIMIT 10001")
            .fetch_all(&ctx.pool)
            .await?;
    if units.len() > 10_000 {
        return Err(oe_core::Stop::Forward("a fleet Python reads only in part"));
    }
    let month = Month::now();
    let (first, today) = (month.first.to_string(), month.today.to_string());
    let mut by_status = serde_json::Map::new();
    let mut by_type = serde_json::Map::new();
    for (_, status, kind) in &units {
        for (counts, key) in [(&mut by_status, status), (&mut by_type, kind)] {
            let count = counts.get(key).and_then(serde_json::Value::as_u64).unwrap_or_default();
            counts.insert(key.clone(), json!(count + 1));
        }
    }
    let fuel: String = sqlx::query_scalar(FUEL)
        .bind(&first)
        .bind(&today)
        .bind(None::<String>)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let open: i64 = sqlx::query_scalar(OPEN).bind(None::<String>).fetch_one(&ctx.pool).await?;
    let expiring: i64 = sqlx::query_scalar(EXPIRING)
        .bind(&today)
        .bind(month.soon.to_string())
        .bind(None::<String>)
        .fetch_one(&ctx.pool)
        .await?;
    let blocked: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_equipment_equipment WHERE status != 'active' \
         OR id IN (SELECT equipment_id FROM oe_equipment_inspection WHERE valid_until < $1)",
    )
    .bind(&today)
    .fetch_one(&ctx.pool)
    .await?;
    let rented: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_equipment_rental WHERE status = 'active'")
        .fetch_one(&ctx.pool)
        .await?;
    let rentals: Vec<Rented> = sqlx::query_as(BUSY).bind(None::<String>).fetch_all(&ctx.pool).await?;
    let mut by_unit: std::collections::HashMap<&str, Vec<&Rented>> = std::collections::HashMap::new();
    for rental in &rentals {
        by_unit.entry(rental.0.as_str()).or_default().push(rental);
    }
    let sum: f64 =
        units.iter().map(|(id, ..)| share(by_unit.get(id.as_str()).map_or(&[][..], Vec::as_slice), &month)).sum();
    let average = if units.is_empty() { 0.0 } else { rounded(sum / units.len() as f64)? };
    Reply::json(&json!({
        "total_units": units.len(),
        "counts_by_status": by_status,
        "counts_by_type": by_type,
        "utilization_pct": average,
        "fuel_cost_mtd": money(fuel)?,
        "open_work_orders": open,
        "expiring_inspections": expiring,
        "blocked_units": blocked,
        "active_rentals": rented,
    }))
}
