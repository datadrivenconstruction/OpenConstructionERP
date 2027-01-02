//! The figures of one machine and of the whole fleet for the month so far, and engine use over days.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, num::Num, projects, stored::failed,
    text::day,
};
use serde_json::{Map, Value, json};
use time::{Date, Duration, OffsetDateTime};

use crate::write::missing;

pub(crate) fn routes(module: Module) -> Module {
    let read = || Access::NoProject { permission: Some(crate::READ), reason: "a machine belongs to no project" };
    let one = "/api/v1/equipment/equipment/{equipment_id}/dashboard";
    let fleet = "/api/v1/equipment/dashboard/fleet";
    let used = "/api/v1/equipment/telematics/utilisation/";
    let named = Access::NoProject { permission: Some(crate::READ), reason: "the handler checks a named project" };
    module
        .get("equipment_dashboard", one, read(), State::On, machine)
        .get("fleet_dashboard", fleet, read(), State::On, all)
        .get("utilisation", used, named, State::On, utilisation)
        .reading(|ctx| Window::read(ctx).map(drop))
}

pub(crate) const BUSY: &str = "SELECT equipment_id, start_date, end_date FROM oe_equipment_rental \
                    WHERE $1::text IS NULL OR equipment_id = $1";
pub(crate) const OPEN: &str = "SELECT count(*) FROM oe_equipment_work_order \
                    WHERE status IN ('scheduled', 'in_progress') AND ($1::text IS NULL OR equipment_id = $1)";
const FUEL: &str = "SELECT coalesce(sum(cost), 0)::text FROM oe_equipment_fuel_log \
                    WHERE logged_at >= $1 AND logged_at <= $2 AND ($3::text IS NULL OR equipment_id = $3)";
const EXPIRING: &str = "SELECT count(*) FROM oe_equipment_inspection \
                        WHERE valid_until >= $1 AND valid_until <= $2 AND ($3::text IS NULL OR equipment_id = $3)";

/// The month so far and the day a month from now.
pub(crate) struct Month {
    first: Date,
    today: Date,
    soon: Date,
}

impl Month {
    pub(crate) fn now() -> Self {
        let today = OffsetDateTime::now_utc().date();
        let first = today.replace_day(1).unwrap_or(today);
        Self { first, today, soon: today.saturating_add(Duration::days(30)) }
    }
}

pub(crate) type Rented = (String, Option<String>, Option<String>);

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

pub(crate) fn share(rentals: &[&Rented], month: &Month) -> f64 {
    let total = (month.today - month.first).whole_days() + 1;
    (100.0 * busy(rentals, month) as f64 / total.max(1) as f64).min(100.0)
}

pub(crate) fn rounded(percent: f64) -> Result<f64, oe_core::Stop> {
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
        "status": status,
        "utilization_pct": rounded(share(&rentals.iter().collect::<Vec<_>>(), &month))?,
        "fuel_cost_mtd": money(fuel)?,
        "open_work_orders": open,
        "expiring_inspections": expiring,
        "blocked": status != "active" || expired,
        "last_telemetry_at": last,
    }))
}

async fn all(ctx: Ctx, _: Principal) -> Outcome {
    let units: Vec<(String, String, String)> =
        sqlx::query_as("SELECT id, status, type_code FROM oe_equipment_equipment ORDER BY code, id LIMIT 10001")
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

struct Window<'a> {
    project: Option<&'a str>,
    from: Date,
    to: Date,
}

impl<'a> Window<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let asked = |name| match ctx.query(name) {
            None => Ok(None),
            Some(text) => day(text).map(Some).ok_or(Stop::Forward("a day Python may read otherwise")),
        };
        let to = asked("date_to")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
        let from = asked("date_from")?.unwrap_or_else(|| to.saturating_sub(Duration::days(13)));
        Ok(Self { project: ask::id(ctx, "project_id")?, from, to })
    }
}

const FIGURES: [&str; 6] = ["worked_hours", "idle_hours", "off_hours", "fuel_l", "co2_kg", "hire_cost"];

#[derive(sqlx::FromRow)]
struct UsedDay {
    equipment_id: String,
    project_id: Option<String>,
    worked_hours: String,
    idle_hours: String,
    off_hours: String,
    fuel_l: Option<String>,
    co2_kg: Option<String>,
    hire_cost: Option<String>,
    counter_reset: bool,
}

struct Use {
    equipment_id: String,
    /// In the order of [`FIGURES`].
    figures: [Num; 6],
    days: u64,
    resets: u64,
    projects: std::collections::BTreeSet<String>,
}

fn percent(part: Num, whole: Num) -> Result<String, Stop> {
    if !whole.is_positive() {
        return Ok("0.0".to_owned());
    }
    Ok(part.over(whole)?.times(Num::new(100, 0))?.round_even(1)?.to_string())
}

fn written(row: &mut Map<String, Value>, figures: &[Num; 6]) {
    for (name, figure) in FIGURES.into_iter().zip(figures) {
        row.insert(name.into(), json!(figure.to_string()));
    }
}

/// The two shares of the figures of a row.
fn shares(row: &mut Map<String, Value>, figures: &[Num; 6]) -> Result<(), Stop> {
    let [worked, idle, off, ..] = *figures;
    let engine = worked.plus(idle)?;
    row.insert("utilisation_pct".into(), json!(percent(worked, engine.plus(off)?)?));
    row.insert("idle_pct".into(), json!(percent(idle, engine)?));
    Ok(())
}

async fn utilisation(ctx: Ctx, user: Principal) -> Outcome {
    let window = Window::read(&ctx)?;
    if let Some(project) = window.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let (from, to) = (window.from.to_string(), window.to.to_string());
    let days: Vec<UsedDay> = sqlx::query_as(
        "SELECT equipment_id, project_id, worked_hours::text, idle_hours::text, off_hours::text, fuel_l::text, \
         co2_kg::text, hire_cost::text, counter_reset FROM oe_equipment_utilisation_day \
         WHERE day >= $1::text::date AND day <= $2::text::date AND ($3::text IS NULL OR project_id = $3) \
         ORDER BY day, equipment_id",
    )
    .bind(&from)
    .bind(&to)
    .bind(window.project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut machines: Vec<Use> = Vec::new();
    for row in days {
        let at = machines.iter().position(|m| m.equipment_id == row.equipment_id).unwrap_or_else(|| {
            machines.push(Use {
                equipment_id: row.equipment_id.clone(),
                figures: [Num::ZERO; 6],
                days: 0,
                resets: 0,
                projects: std::collections::BTreeSet::new(),
            });
            machines.len() - 1
        });
        let machine = &mut machines[at];
        let sent = [
            Some(&row.worked_hours),
            Some(&row.idle_hours),
            Some(&row.off_hours),
            row.fuel_l.as_ref(),
            row.co2_kg.as_ref(),
            row.hire_cost.as_ref(),
        ];
        for (figure, text) in machine.figures.iter_mut().zip(sent) {
            if let Some(text) = text {
                *figure = figure.plus(Num::read(text)?.ok_or(Stop::Forward("a stored number of another shape"))?)?;
            }
        }
        machine.days += 1;
        machine.resets += u64::from(row.counter_reset);
        machine.projects.extend(row.project_id);
    }
    let named: Vec<(String, String, String)> =
        sqlx::query_as("SELECT id, code, name FROM oe_equipment_equipment WHERE id = ANY($1)")
            .bind(machines.iter().map(|m| m.equipment_id.clone()).collect::<Vec<_>>())
            .fetch_all(&ctx.pool)
            .await?;
    let mut totals = [Num::ZERO; 6];
    let mut rows = Vec::with_capacity(machines.len());
    for machine in &machines {
        let (code, name) = named
            .iter()
            .find(|(id, ..)| *id == machine.equipment_id)
            .map_or(("", ""), |(_, code, name)| (code.as_str(), name.as_str()));
        let mut row = Map::new();
        row.insert("equipment_id".into(), json!(machine.equipment_id));
        written(&mut row, &machine.figures);
        row.insert("days".into(), json!(machine.days));
        row.insert("counter_reset_days".into(), json!(machine.resets));
        row.insert("project_ids".into(), json!(machine.projects));
        row.insert("code".into(), json!(code));
        row.insert("name".into(), json!(name));
        shares(&mut row, &machine.figures)?;
        for (total, figure) in totals.iter_mut().zip(machine.figures) {
            *total = total.plus(figure)?;
        }
        rows.push((code.to_owned(), row));
    }
    rows.sort_by(|a, b| a.0.cmp(&b.0));
    let mut summary = Map::new();
    written(&mut summary, &totals);
    shares(&mut summary, &totals)?;
    summary.insert("machines".into(), json!(rows.len()));
    let rows: Vec<Map<String, Value>> = rows.into_iter().map(|(_, row)| row).collect();
    Reply::json(&json!({"date_from": from, "date_to": to, "machines": rows, "totals": summary}))
}
