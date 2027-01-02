//! A reading sent by a machine or typed in: it is kept, and the newest one moves the counters of the
//! machine and may open the services that have come within reach.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Written,
    body::{Moment, decimal, moment as sent_moment, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::{failed, plain},
};
use serde_json::{Map, Value, json};

use crate::{
    Reading,
    work::{Asked, announce, event, open_orders},
    write::missing,
};

pub(crate) fn routes(module: Module) -> Module {
    module.write_body(
        "record_telemetry",
        Method::POST,
        "/api/v1/equipment/equipment/{equipment_id}/telemetry",
        Access::NoProject { permission: Some("equipment.record_telemetry"), reason: "a machine belongs to no project" },
        State::On,
        record,
    )
}

fn amount(value: &Value) -> Option<Num> {
    decimal(18, 4)(value)
}

/// A float within its bounds that both sides write alike.
fn degree(limit: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|at| (-limit..=limit).contains(at) && plain(*at))
}

pub struct NewReading {
    at: Moment,
    amounts: [Option<Num>; 5],
    lat: Option<f64>,
    lng: Option<f64>,
    engine: Option<String>,
    faults: Vec<String>,
    source: String,
    raw: Map<String, Value>,
}

/// In the order of the columns.
const AMOUNTS: [&str; 5] = ["fuel_level", "hour_meter", "odometer_km", "idle_hours", "fuel_used_l"];

fn codes(value: &Value) -> Option<Vec<String>> {
    let read = stripped(0, usize::MAX);
    value.as_array()?.iter().map(read).collect()
}

impl Input for NewReading {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut amounts: [Option<Num>; 5] = [None; 5];
        for (place, name) in amounts.iter_mut().zip(AMOUNTS) {
            *place = fields.get(name, amount)?.optional();
        }
        Ok(Self {
            at: fields.get("recorded_at", sent_moment)?.required()?,
            amounts,
            lat: fields.get("lat", degree(90.0))?.optional(),
            lng: fields.get("lng", degree(180.0))?.optional(),
            engine: fields.get("engine_status", stripped(0, 30))?.optional(),
            faults: fields.get("fault_codes", codes)?.or(Vec::new())?,
            source: fields.get("source", stripped(0, 20))?.or("manual".to_owned())?,
            raw: fields.get("raw_payload", |value| value.as_object().cloned())?.or(Map::new())?,
        })
    }
}

const KEPT: &str = concat!(
    "SELECT id, equipment_id, ",
    oe_core::moment!("recorded_at"),
    " AS recorded, fuel_level, hour_meter, odometer_km, lat, lng, engine_status, idle_hours, fuel_used_l, ",
    "fault_codes::text AS fault_codes, source, raw_payload::text AS raw_payload ",
    "FROM oe_equipment_telemetry WHERE id = $1"
);

async fn record(ctx: Ctx, _: Principal, new: NewReading, mut change: Change) -> Result<Written, Stop> {
    let machine = ctx.id("equipment_id")?.to_owned();
    // Nothing when there is no machine, otherwise whether the reading is the newest one.
    let newer: Option<bool> = sqlx::query_scalar(
        "SELECT COALESCE($2::text::timestamptz > last_telemetry_at, true) FROM oe_equipment_equipment \
         WHERE id = $1 FOR UPDATE",
    )
    .bind(&machine)
    .bind(new.at.stored())
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let newer = newer.ok_or_else(|| missing("Equipment not found"))?;
    let id = new_id();
    let amounts = new.amounts.map(|amount| amount.map(|amount| amount.to_string()));
    let faults = Value::Array(new.faults.into_iter().map(Value::String).collect());
    let mut insert = sqlx::query(
        "INSERT INTO oe_equipment_telemetry (id, created_at, updated_at, equipment_id, recorded_at, fuel_level, \
         hour_meter, odometer_km, idle_hours, fuel_used_l, lat, lng, engine_status, fault_codes, source, \
         raw_payload) SELECT $1, t, t, $2, $3::text::timestamptz, $4::text::numeric, $5::text::numeric, \
         $6::text::numeric, $7::text::numeric, $8::text::numeric, $9, $10, $11, $12::text::json, $13, \
         $14::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&machine)
    .bind(new.at.stored());
    for amount in &amounts {
        insert = insert.bind(amount);
    }
    insert
        .bind(new.lat)
        .bind(new.lng)
        .bind(&new.engine)
        .bind(dumps(&faults))
        .bind(&new.source)
        .bind(dumps(&Value::Object(new.raw)))
        .execute(change.db())
        .await
        .map_err(failed)?;
    let mut events = Vec::new();
    if newer {
        let [_, hours, distance, ..] = &amounts;
        sqlx::query(
            "UPDATE oe_equipment_equipment SET last_telemetry_at = $2::text::timestamptz, \
             hour_meter = COALESCE($3::text::numeric, hour_meter), \
             odometer_km = COALESCE($4::text::numeric, odometer_km), location_lat = COALESCE($5, location_lat), \
             location_lng = COALESCE($6, location_lng), updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&machine)
        .bind(new.at.stored())
        .bind(hours)
        .bind(distance)
        .bind(new.lat)
        .bind(new.lng)
        .execute(change.db())
        .await
        .map_err(failed)?;
        events.push(event(
            "equipment.telemetry.recorded",
            &machine,
            json!({
                "equipment_id": machine,
                "recorded_at": new.at.iso(),
                "hour_meter": hours,
                "odometer_km": distance,
                "engine_status": new.engine,
            }),
        ));
        events.extend(open_orders(change.db(), &Asked::within(50, &machine)?).await?.1);
    }
    let kept: Reading = sqlx::query_as(KEPT).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&kept)?.created();
    announce(change, reply, events)
}
