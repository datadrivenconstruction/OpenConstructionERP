//! Fills, parts and damage as they happen, the services that are due, what a machine has cost and
//! the revocation of a device.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop,
    Written, ask,
    body::{decimal, id, one_of, stripped},
    json::dumps,
    moment, new_id,
    num::Num,
    projects,
    stored::failed,
    text::{self, py_strip},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;
use time::{Date, OffsetDateTime};

use crate::{
    logs::{Damage, ONE_DAMAGE},
    write::{done, iso, missing},
};

const NO_MACHINE: &str = "Equipment not found";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject { permission: Some(permission), reason: "a machine belongs to no project" };
    let read = of(crate::READ);
    let summary = Access::NoProject { permission: Some(crate::READ), reason: "the handler checks a named project" };
    let update = of("equipment.update");
    let due = "/api/v1/equipment/maintenance-schedules/due-within";
    let orders = "/api/v1/equipment/maintenance-schedules/due-within/work-orders";
    let cost = "/api/v1/equipment/equipment/{equipment_id}/cost-summary";
    let damage = of("equipment.record_damage");
    let revoke = "/api/v1/equipment/telematics/devices/{device_id}/revoke";
    module
        .get("due_schedules", due, read, State::On, due_list)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get("cost_summary", cost, summary, State::On, cost_summary)
        .reading(|ctx| ask::id(ctx, "project_id").map(drop))
        .write("generate_due_work_orders", Method::POST, orders, update, State::On, due_orders)
        .write_body("create_fuel_log", Method::POST, "/api/v1/equipment/fuel-logs/", update, State::On, add_fuel)
        .write_body("create_parts_log", Method::POST, "/api/v1/equipment/parts-logs/", update, State::On, add_part)
        .write_body(
            "create_damage_report",
            Method::POST,
            "/api/v1/equipment/damage-reports/",
            damage,
            State::On,
            add_damage,
        )
        .write("revoke_device", Method::POST, revoke, update, State::On, revoke_device)
}

pub(crate) fn announce(change: Change, reply: Reply, events: Vec<Event>) -> Result<Written, Stop> {
    Ok(change.done(reply, History::Silent("the fleet keeps no history"), Events::Send(events)))
}

pub(crate) fn event(name: &'static str, machine: &str, data: Value) -> Event {
    Event { name, source_module: "equipment", object: format!("equipment:{machine}"), data }
}

async fn there(db: &mut PgConnection, machine: &str) -> Result<(), Stop> {
    let found: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_equipment_equipment WHERE id = $1)")
        .bind(machine)
        .fetch_one(db)
        .await?;
    if found { Ok(()) } else { Err(missing(NO_MACHINE)) }
}

fn today() -> Date {
    OffsetDateTime::now_utc().date()
}

/// The project of the rental that runs on the day.
async fn rented_to(db: &mut PgConnection, machine: &str, day: &str) -> Result<Option<String>, Stop> {
    let rentals: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT project_id, start_date, end_date FROM oe_equipment_rental \
          WHERE equipment_id = $1 AND status = 'active' ORDER BY start_date DESC LIMIT 10",
    )
    .bind(machine)
    .fetch_all(db)
    .await?;
    Ok(rentals
        .into_iter()
        .find(|(_, start, end)| {
            start.as_deref().is_none_or(|start| start.is_empty() || start <= day)
                && end.as_deref().is_none_or(|end| end.is_empty() || end >= day)
        })
        .map(|(project, _, _)| project))
}

// ── Fuel ─────────────────────────────────────────────────────────────────────

fn money(value: &Value) -> Option<Num> {
    decimal(18, 4)(value)
}

pub struct NewFuel {
    equipment: String,
    logged_at: String,
    liters: Num,
    hour_meter: Option<Num>,
    odometer: Option<Num>,
    cost: Num,
    currency: String,
    supplier: Option<String>,
    fuel_type: Option<String>,
}

impl Input for NewFuel {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            equipment: fields.get("equipment_id", id)?.required()?,
            logged_at: fields.get("logged_at", iso)?.required()?,
            liters: fields.get("fuel_liters", money)?.or(Num::ZERO)?,
            hour_meter: fields.get("hour_meter_at_fill", money)?.optional(),
            odometer: fields.get("odometer_km_at_fill", money)?.optional(),
            cost: fields.get("cost", money)?.or(Num::ZERO)?,
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?,
            supplier: fields.get("supplier", stripped(0, 255))?.optional(),
            fuel_type: fields.get("fuel_type", stripped(0, 40))?.optional(),
        })
    }
}

async fn add_fuel(_: Ctx, _: Principal, new: NewFuel, mut change: Change) -> Result<Written, Stop> {
    there(change.db(), &new.equipment).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_equipment_fuel_log (id, created_at, updated_at, equipment_id, logged_at, fuel_liters, \
         hour_meter_at_fill, odometer_km_at_fill, cost, currency, supplier, fuel_type) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5::text::numeric, $6::text::numeric, $7::text::numeric, $8, $9, \
         $10 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.equipment)
    .bind(&new.logged_at)
    .bind(new.liters.to_string())
    .bind(new.hour_meter.map(|n| n.to_string()))
    .bind(new.odometer.map(|n| n.to_string()))
    .bind(new.cost.to_string())
    .bind(&new.currency)
    .bind(&new.supplier)
    .bind(&new.fuel_type)
    .execute(change.db())
    .await?;
    let project = rented_to(change.db(), &new.equipment, &new.logged_at).await?;
    let told = event(
        "equipment.fuel_logged",
        &new.equipment,
        json!({
            "equipment_id": new.equipment,
            "fuel_log_id": id,
            "logged_at": new.logged_at,
            "fuel_liters": new.liters.to_string(),
            "cost": new.cost.to_string(),
            "currency": new.currency,
            "project_id": project,
            "supplier": new.supplier,
            "fuel_type": new.fuel_type,
        }),
    );
    let reply = Reply::json(&json!({
        "id": id,
        "equipment_id": new.equipment,
        "logged_at": new.logged_at,
        "fuel_liters": new.liters,
        "hour_meter_at_fill": new.hour_meter,
        "odometer_km_at_fill": new.odometer,
        "cost": new.cost,
        "currency": new.currency,
        "supplier": new.supplier,
        "fuel_type": new.fuel_type,
    }))?;
    announce(change, reply.created(), vec![told])
}

// ── Parts ────────────────────────────────────────────────────────────────────

pub struct NewPart {
    equipment: String,
    order: Option<String>,
    number: String,
    description: String,
    quantity: Num,
    unit_cost: Num,
    currency: String,
    logged_at: Option<String>,
}

impl Input for NewPart {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            equipment: fields.get("equipment_id", id)?.required()?,
            order: fields.get("work_order_id", id)?.optional(),
            number: fields.get("part_number", stripped(1, 100))?.required()?,
            description: fields.get("description", stripped(0, 500))?.or(String::new())?,
            quantity: fields.get("quantity", money)?.or(Num::read("1")?.unwrap_or(Num::ZERO))?,
            unit_cost: fields.get("unit_cost", money)?.or(Num::ZERO)?,
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?,
            logged_at: fields.get("logged_at", iso)?.optional(),
        })
    }
}

async fn add_part(_: Ctx, _: Principal, new: NewPart, mut change: Change) -> Result<Written, Stop> {
    there(change.db(), &new.equipment).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_equipment_parts_log (id, created_at, updated_at, equipment_id, work_order_id, part_number, \
         description, quantity, unit_cost, currency, logged_at) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7::text::numeric, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.equipment)
    .bind(&new.order)
    .bind(&new.number)
    .bind(&new.description)
    .bind(new.quantity.to_string())
    .bind(new.unit_cost.to_string())
    .bind(&new.currency)
    .bind(&new.logged_at)
    .execute(change.db())
    .await?;
    let day = new.logged_at.clone().unwrap_or_else(|| today().to_string());
    let project = rented_to(change.db(), &new.equipment, &day).await?;
    let total = new.quantity.times(new.unit_cost)?.round_even(4)?;
    let told = event(
        "equipment.parts_logged",
        &new.equipment,
        json!({
            "equipment_id": new.equipment,
            "parts_log_id": id,
            "logged_at": day,
            "part_number": new.number,
            "quantity": new.quantity.to_string(),
            "unit_cost": new.unit_cost.to_string(),
            "line_total": total.to_string(),
            "currency": new.currency,
            "project_id": project,
            "work_order_id": new.order,
        }),
    );
    let reply = Reply::json(&json!({
        "id": id,
        "equipment_id": new.equipment,
        "work_order_id": new.order,
        "part_number": new.number,
        "description": new.description,
        "quantity": new.quantity,
        "unit_cost": new.unit_cost,
        "currency": new.currency,
        "logged_at": new.logged_at,
    }))?;
    announce(change, reply.created(), vec![told])
}

// ── Damage ───────────────────────────────────────────────────────────────────

pub struct NewDamage {
    equipment: String,
    reported_at: String,
    reported_by: Option<String>,
    severity: String,
    description: String,
    photos: Vec<String>,
    estimate: Option<Num>,
    currency: String,
}

fn photos(value: &Value) -> Option<Vec<String>> {
    value.as_array()?.iter().map(|photo| photo.as_str().map(|text| py_strip(text).to_owned())).collect()
}

impl Input for NewDamage {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            equipment: fields.get("equipment_id", id)?.required()?,
            reported_at: fields.get("reported_at", iso)?.required()?,
            reported_by: fields.get("reported_by", stripped(0, 36))?.optional(),
            severity: fields.get("severity", one_of(&["minor", "major", "critical"]))?.or("minor".to_owned())?,
            description: fields.get("description", stripped(0, 10_000))?.or(String::new())?,
            photos: fields.get("photos", photos)?.or(Vec::new())?,
            estimate: fields.get("repair_cost_estimate", money)?.optional(),
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?,
        })
    }
}

async fn add_damage(_: Ctx, _: Principal, new: NewDamage, mut change: Change) -> Result<Written, Stop> {
    there(change.db(), &new.equipment).await?;
    let (id, order) = (new_id(), new_id());
    let photos = dumps(&json!(new.photos));
    sqlx::query(
        "INSERT INTO oe_equipment_damage_report (id, created_at, updated_at, equipment_id, reported_at, reported_by, \
         severity, description, photos, repair_cost_estimate, currency, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, $8::text::numeric, $9, 'reported' \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.equipment)
    .bind(&new.reported_at)
    .bind(&new.reported_by)
    .bind(&new.severity)
    .bind(&new.description)
    .bind(photos)
    .bind(new.estimate.map(|n| n.to_string()))
    .bind(&new.currency)
    .execute(change.db())
    .await?;
    let cost = new.estimate.filter(|n| !n.is_zero()).unwrap_or(Num::ZERO);
    let start: String = new.description.chars().take(400).collect();
    sqlx::query(
        "INSERT INTO oe_equipment_work_order (id, created_at, updated_at, equipment_id, scheduled_for, status, \
         work_summary, cost, currency, metadata) \
         SELECT $1, t, t, $2, $3, 'scheduled', $4, $5::text::numeric, $6, $7::text::json FROM clock_timestamp() t",
    )
    .bind(&order)
    .bind(&new.equipment)
    .bind(&new.reported_at)
    .bind(format!("[Damage / {}] {start}", new.severity))
    .bind(cost.to_string())
    .bind(&new.currency)
    .bind(dumps(&json!({"damage_report_id": id, "severity": new.severity})))
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_equipment_damage_report SET work_order_id = $2, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&id)
    .bind(&order)
    .execute(change.db())
    .await?;
    let report: Damage = sqlx::query_as(ONE_DAMAGE).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let told = event(
        "equipment.damage_reported",
        &new.equipment,
        json!({
            "equipment_id": new.equipment,
            "damage_report_id": id,
            "work_order_id": order,
            "severity": new.severity,
            "reported_by": new.reported_by,
        }),
    );
    let reply = Reply::json(&report)?;
    announce(change, reply.created(), vec![told])
}

// ── Services that are due ────────────────────────────────────────────────────

pub(crate) struct Asked<'a> {
    hours: Num,
    machine: Option<&'a str>,
}

impl<'a> Asked<'a> {
    /// The services of one machine within this many hours.
    pub(crate) fn within(hours: u32, machine: &'a str) -> Result<Self, Stop> {
        let hours = Num::read(&hours.to_string())?.ok_or(Stop::Forward("a number of hours"))?;
        Ok(Self { hours, machine: Some(machine) })
    }

    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        const OTHER: Stop = Stop::Forward("a number of hours Python may read otherwise");
        let text = ctx.query("hours").unwrap_or("50.0");
        let plain = !text.is_empty()
            && text.len() <= 9
            && text.bytes().all(|b| b.is_ascii_digit() || b == b'.')
            && text.parse::<f64>().is_ok();
        if !plain {
            return Err(OTHER);
        }
        Ok(Self { hours: Num::read(text)?.ok_or(OTHER)?, machine: ask::id(ctx, "equipment_id")? })
    }
}

/// Active schedules whose meter is within reach, and those set by a date, without an open order.
const SCHEDULES: &str = "\
    SELECT s.id, s.equipment_id, s.trigger_type, s.description, s.next_due_date, \
           COALESCE(CASE s.trigger_type \
               WHEN 'hours' THEN s.next_due_meter - COALESCE(e.hour_meter, 0) <= $2::text::numeric \
               WHEN 'km' THEN s.next_due_meter - COALESCE(e.odometer_km, 0) <= $2::text::numeric \
           END, false) AS reached \
      FROM oe_equipment_maintenance_schedule s JOIN oe_equipment_equipment e ON e.id = s.equipment_id \
     WHERE s.active AND ($1::text IS NULL OR s.equipment_id = $1) \
       AND NOT EXISTS (SELECT 1 FROM oe_equipment_work_order o WHERE o.equipment_id = s.equipment_id \
                        AND o.schedule_id = s.id AND o.status IN ('scheduled', 'in_progress')) \
     ORDER BY s.ctid";

#[derive(sqlx::FromRow)]
struct Planned {
    id: String,
    equipment_id: String,
    trigger_type: String,
    description: Option<String>,
    next_due_date: Option<String>,
    reached: bool,
}

#[derive(Serialize)]
struct Due {
    schedule_id: String,
    equipment_id: String,
    trigger_type: String,
    scheduled_for: String,
    description: Option<String>,
}

async fn due(db: &mut PgConnection, asked: &Asked<'_>) -> Result<Vec<Due>, Stop> {
    let rows: Vec<Planned> =
        sqlx::query_as(SCHEDULES).bind(asked.machine).bind(asked.hours.to_string()).fetch_all(db).await?;
    let now = today();
    #[allow(clippy::cast_possible_truncation, reason = "at most nine digits of hours")]
    let window = ((asked.hours.float()? / 24.0) as i64).max(1);
    let mut due = Vec::new();
    for row in rows {
        let mut day = now.to_string();
        let reached = match (row.trigger_type.as_str(), row.next_due_date.as_deref()) {
            ("hours" | "km", _) => row.reached,
            ("date", Some(next)) => match text::day(next) {
                Some(date) if (date - now).whole_days() <= window => {
                    next.clone_into(&mut day);
                    true
                }
                Some(_) => false,
                // Python reads days in more forms than this one.
                None if next.bytes().take(4).filter(u8::is_ascii_digit).count() == 4 => {
                    return Err(Stop::Forward("a day written another way"));
                }
                None => false,
            },
            _ => false,
        };
        if reached {
            due.push(Due {
                schedule_id: row.id,
                equipment_id: row.equipment_id,
                trigger_type: row.trigger_type,
                scheduled_for: day,
                description: row.description,
            });
        }
    }
    Ok(due)
}

async fn due_list(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    let mut db = ctx.pool.acquire().await?;
    let items = due(&mut db, &asked).await?;
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total}))
}

/// Opens an order for every service within reach, and says what is to be told of each.
pub(crate) async fn open_orders(db: &mut PgConnection, asked: &Asked<'_>) -> Result<(Vec<Value>, Vec<Event>), Stop> {
    let found = due(&mut *db, asked).await?;
    let mut orders = Vec::new();
    let mut events = Vec::new();
    for item in found {
        let id = new_id();
        let summary = item.description.clone().unwrap_or_default();
        let now: String = sqlx::query_scalar(concat!(
            "INSERT INTO oe_equipment_work_order AS o (id, created_at, updated_at, equipment_id, schedule_id, ",
            "scheduled_for, status, work_summary, cost, currency, metadata) ",
            "SELECT $1, t, t, $2, $3, $4, 'scheduled', $5, 0, '', '{}'::json FROM clock_timestamp() t RETURNING ",
            moment!("o.created_at")
        ))
        .bind(&id)
        .bind(&item.equipment_id)
        .bind(&item.schedule_id)
        .bind(&item.scheduled_for)
        .bind(&summary)
        .fetch_one(&mut *db)
        .await?;
        events.push(event(
            "equipment.maintenance_due",
            &item.equipment_id,
            json!({
                "equipment_id": item.equipment_id,
                "schedule_id": item.schedule_id,
                "work_order_id": id,
                "trigger_type": item.trigger_type,
                "scheduled_for": item.scheduled_for,
            }),
        ));
        orders.push(json!({
            "id": id,
            "equipment_id": item.equipment_id,
            "schedule_id": item.schedule_id,
            "scheduled_for": item.scheduled_for,
            "completed_at": null,
            "status": "scheduled",
            "technician_id": null,
            "work_summary": summary,
            "cost": Num::ZERO,
            "currency": "",
            "metadata": {},
            "created_at": now,
            "updated_at": now,
        }));
    }
    Ok((orders, events))
}

async fn due_orders(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let asked = Asked::read(&ctx)?;
    let (orders, events) = open_orders(change.db(), &asked).await?;
    let reply = Reply::json(&orders)?;
    announce(change, reply, events)
}

// ── What a machine has cost ──────────────────────────────────────────────────

const SPENT: &str = "\
    SELECT COALESCE((SELECT sum(cost) FROM oe_equipment_fuel_log WHERE equipment_id = $1), 0)::text, \
           COALESCE((SELECT sum(fuel_liters) FROM oe_equipment_fuel_log WHERE equipment_id = $1), 0)::text, \
           COALESCE((SELECT sum(cost) FROM oe_equipment_work_order WHERE equipment_id = $1), 0)::text, \
           (SELECT count(*) FROM oe_equipment_work_order WHERE equipment_id = $1), \
           COALESCE((SELECT sum((CASE WHEN quantity = 0 THEN 1 ELSE quantity END) * unit_cost) \
                       FROM oe_equipment_parts_log WHERE equipment_id = $1), 0)::text";

/// Hours of the machine on field time sheets. A line has no project of its own; its sheet does.
const HOURS: &str = "SELECT COALESCE(sum(l.hours), 0)::text FROM oe_field_time_line l \
    WHERE l.equipment_id = $1 AND ($2::text IS NULL OR EXISTS \
    (SELECT 1 FROM oe_field_time_timesheet s WHERE s.id = l.timesheet_id AND s.project_id = $2))";

async fn cost_summary(ctx: Ctx, user: Principal) -> Outcome {
    let machine = ctx.id("equipment_id")?;
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let mut db = ctx.pool.acquire().await?;
    there(&mut db, machine).await?;
    let rentals: Vec<(Option<String>, Option<String>, String)> = sqlx::query_as(
        "SELECT start_date, end_date, COALESCE(internal_rate_per_day, 0)::text FROM oe_equipment_rental \
          WHERE equipment_id = $1 AND ($2::text IS NULL OR project_id = $2) ORDER BY start_date DESC LIMIT 10000",
    )
    .bind(machine)
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    const OTHER: Stop = Stop::Forward("a number or a day Python reads otherwise");
    let number = |text: &str| Num::read(text)?.ok_or(OTHER);
    let read_day = |text: Option<String>| match text.as_deref() {
        None | Some("") => Ok(today()),
        Some(text) => text::day(text).ok_or(OTHER),
    };
    let (mut rental_cost, mut rental_days) = (Num::ZERO, 0_i64);
    for (start, end, rate) in rentals {
        let days = (read_day(end)? - read_day(start)?).whole_days().max(0);
        rental_days += days;
        rental_cost = rental_cost.plus(number(&rate)?.times(number(&days.to_string())?)?)?;
    }
    let (fuel, liters, maintenance, order_count, parts): (String, String, String, i64, String) =
        sqlx::query_as(SPENT).bind(machine).fetch_one(&mut *db).await?;
    let (fuel, liters, maintenance, parts) = (number(&fuel)?, number(&liters)?, number(&maintenance)?, number(&parts)?);
    let total = rental_cost.plus(fuel)?.plus(maintenance)?.plus(parts)?;
    let shown = |value: Num| Ok::<_, Stop>(value.round_even(2)?.to_string());
    let hours: String = sqlx::query_scalar(HOURS).bind(machine).bind(project).fetch_one(&mut *db).await?;
    let hours = number(&hours)?;
    let per_hour = if hours.is_positive() { Some(shown(total.over(hours)?.round_even(2)?)?) } else { None };
    Reply::json(&json!({
        "equipment_id": machine,
        "project_id": project,
        "rental_cost": shown(rental_cost)?,
        "rental_days": rental_days,
        "fuel_cost": shown(fuel)?,
        "fuel_litres": shown(liters)?,
        "maintenance_cost": shown(maintenance)?,
        "maintenance_orders": order_count,
        "parts_cost": shown(parts)?,
        "total_cost": shown(total)?,
        "plant_hours": shown(hours)?,
        "cost_per_hour": per_hour,
    }))
}

// ── Devices ──────────────────────────────────────────────────────────────────

async fn revoke_device(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let device = ctx.id("device_id")?;
    let active: Option<bool> =
        sqlx::query_scalar("SELECT active FROM oe_equipment_telematics_device WHERE id = $1 FOR UPDATE")
            .bind(device)
            .fetch_optional(change.db())
            .await?;
    let active = active.ok_or_else(|| missing("device_not_found"))?;
    if active {
        sqlx::query(
            "UPDATE oe_equipment_telematics_device SET active = false, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(device)
        .execute(change.db())
        .await?;
    }
    done(change, Reply::nothing())
}
