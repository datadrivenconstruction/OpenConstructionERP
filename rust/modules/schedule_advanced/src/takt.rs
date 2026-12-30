//! Takt schedules with their locations and trades, and the baselines of a programme.

use std::collections::HashMap;

use oe_core::{
    Ctx, Db, Money, Outcome, Principal, Reply, Stop, json,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgConnection;

use super::{OF_MASTER, opened};

const OF_BASELINE: &str = "SELECT m.project_id FROM oe_schedule_advanced_baseline b \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = b.master_schedule_id WHERE b.id = $1";
const OF_TAKT: &str = "SELECT m.project_id FROM oe_schedule_advanced_takt_schedule k \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = k.master_schedule_id WHERE k.id = $1";

macro_rules! baselines {
    ($rest:literal) => {
        concat!(
            "SELECT b.id, b.master_schedule_id, b.name, ",
            oe_core::moment!("b.captured_at"),
            " AS captured_at, b.captured_by, b.snapshot::text AS snapshot, b.notes, b.status, ",
            oe_core::moment!("b.created_at"),
            " AS created_at, ",
            oe_core::moment!("b.updated_at"),
            " AS updated_at FROM oe_schedule_advanced_baseline b ",
            $rest
        )
    };
}

#[derive(sqlx::FromRow)]
struct BaselineRow {
    id: Id,
    master_schedule_id: Id,
    name: String,
    captured_at: Option<String>,
    captured_by: Option<Id>,
    snapshot: String,
    notes: String,
    status: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Baseline {
    id: Id,
    master_schedule_id: Id,
    name: String,
    captured_at: Option<String>,
    captured_by: Option<Id>,
    snapshot: Value,
    notes: String,
    status: String,
    created_at: String,
    updated_at: String,
}

/// A snapshot is a list of records or one record, without fractions.
fn snapshot(text: &str) -> Result<Value, Stop> {
    if text.starts_with('{') {
        return json::record(text).map(Value::Object);
    }
    let items = json::list(text)?;
    if text.starts_with('[') && items.iter().all(Value::is_object) {
        Ok(Value::Array(items))
    } else {
        Err(Stop::Forward("a stored snapshot of another shape"))
    }
}

fn baseline(row: BaselineRow) -> Result<Baseline, Stop> {
    Ok(Baseline {
        snapshot: snapshot(&row.snapshot)?,
        id: row.id,
        master_schedule_id: row.master_schedule_id,
        name: row.name,
        captured_at: row.captured_at,
        captured_by: row.captured_by,
        notes: row.notes,
        status: row.status,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

pub async fn list_baselines(ctx: Ctx, user: Principal) -> Outcome {
    let master = oe_core::ask::required(oe_core::ask::id(&ctx, "master_schedule_id")?)?;
    opened(&ctx, &user, OF_MASTER, master).await?;
    let rows: Vec<BaselineRow> = sqlx::query_as(baselines!(
        "WHERE b.master_schedule_id = $1 ORDER BY b.captured_at DESC NULLS LAST, b.created_at DESC, b.id"
    ))
    .bind(master)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows.into_iter().map(baseline).collect::<Result<Vec<_>, _>>()?)
}

pub async fn get_baseline(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("bid")?;
    opened(&ctx, &user, OF_BASELINE, id).await?;
    let row: Option<BaselineRow> =
        sqlx::query_as(baselines!("WHERE b.id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&baseline(row.ok_or(Stop::Forward("no such baseline, which Python says"))?)?)
}

macro_rules! takts {
    ($rest:literal) => {
        concat!(
            "SELECT k.id, k.master_schedule_id, k.name, k.description, k.target_cycle_days, ",
            "k.takt_rhythm_tolerance_days, k.location_sequence_count, k.status, k.created_by, ",
            oe_core::moment!("k.created_at"),
            " AS created_at, ",
            oe_core::moment!("k.updated_at"),
            " AS updated_at FROM oe_schedule_advanced_takt_schedule k ",
            $rest
        )
    };
}

#[derive(sqlx::FromRow)]
struct TaktRow {
    id: Id,
    master_schedule_id: Id,
    name: String,
    description: String,
    target_cycle_days: i32,
    takt_rhythm_tolerance_days: i32,
    location_sequence_count: i32,
    status: String,
    created_by: Option<Id>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Takt {
    id: Id,
    master_schedule_id: Id,
    name: String,
    description: String,
    target_cycle_days: i32,
    takt_rhythm_tolerance_days: i32,
    location_sequence_count: i32,
    status: String,
    created_by: Option<Id>,
    locations: Vec<Location>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Location {
    id: Id,
    takt_schedule_id: Id,
    sequence_order: i32,
    name: String,
    description: String,
    work_area_sqm: Option<Money>,
    created_at: String,
    updated_at: String,
}

macro_rules! locations {
    ($rest:literal) => {
        concat!(
            "SELECT l.id, l.takt_schedule_id, l.sequence_order, l.name, l.description, l.work_area_sqm, ",
            oe_core::moment!("l.created_at"),
            " AS created_at, ",
            oe_core::moment!("l.updated_at"),
            " AS updated_at FROM oe_schedule_advanced_takt_location l ",
            $rest
        )
    };
}

const LOCATIONS: &str = locations!("WHERE l.takt_schedule_id = ANY($1) ORDER BY l.sequence_order, l.id");

/// The schedules with the locations of each.
async fn with_locations(pool: &Db, rows: Vec<TaktRow>) -> Result<Vec<Takt>, Stop> {
    let ids: Vec<&str> = rows.iter().map(|k| k.id.0.as_str()).collect();
    let found: Vec<Location> = sqlx::query_as(LOCATIONS).bind(ids).fetch_all(pool).await.map_err(failed)?;
    Ok(assembled(rows, found))
}

fn assembled(rows: Vec<TaktRow>, found: Vec<Location>) -> Vec<Takt> {
    let mut by_takt: HashMap<String, Vec<Location>> = HashMap::new();
    for location in found {
        by_takt.entry(location.takt_schedule_id.0.clone()).or_default().push(location);
    }
    rows.into_iter()
        .map(|k| Takt {
            locations: by_takt.remove(&k.id.0).unwrap_or_default(),
            id: k.id,
            master_schedule_id: k.master_schedule_id,
            name: k.name,
            description: k.description,
            target_cycle_days: k.target_cycle_days,
            takt_rhythm_tolerance_days: k.takt_rhythm_tolerance_days,
            location_sequence_count: k.location_sequence_count,
            status: k.status,
            created_by: k.created_by,
            created_at: k.created_at,
            updated_at: k.updated_at,
        })
        .collect()
}

pub async fn list_takt_schedules(ctx: Ctx, user: Principal) -> Outcome {
    let master = ctx.id("master_id")?;
    opened(&ctx, &user, OF_MASTER, master).await?;
    let rows: Vec<TaktRow> = sqlx::query_as(takts!("WHERE k.master_schedule_id = $1 ORDER BY k.created_at DESC, k.id"))
        .bind(master)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&with_locations(&ctx.pool, rows).await?)
}

pub async fn get_takt_schedule(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("takt_id")?;
    opened(&ctx, &user, OF_TAKT, id).await?;
    let rows: Vec<TaktRow> =
        sqlx::query_as(takts!("WHERE k.id = $1")).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let found = with_locations(&ctx.pool, rows).await?.pop();
    Reply::json(&found.ok_or(Stop::Forward("no such takt schedule, which Python says"))?)
}

#[derive(sqlx::FromRow)]
struct TradeRow {
    id: Id,
    takt_schedule_id: Id,
    name: String,
    activity_code: String,
    sequence_order: i32,
    planned_cycle_duration_days: i32,
    crew_size: i32,
    crew_skill_codes: String,
    buffer_days_before: i32,
    sequence_predecessor_activity_id: Option<Id>,
    status: String,
    actual_cycle_duration_days: Option<Money>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Trade {
    id: Id,
    takt_schedule_id: Id,
    name: String,
    activity_code: String,
    sequence_order: i32,
    planned_cycle_duration_days: i32,
    crew_size: i32,
    crew_skill_codes: Vec<String>,
    buffer_days_before: i32,
    sequence_predecessor_activity_id: Option<Id>,
    status: String,
    actual_cycle_duration_days: Option<Money>,
    created_at: String,
    updated_at: String,
}

macro_rules! trades {
    ($rest:literal) => {
        concat!(
            "SELECT a.id, a.takt_schedule_id, a.name, a.activity_code, a.sequence_order, a.planned_cycle_duration_days, ",
            "a.crew_size, a.crew_skill_codes::text AS crew_skill_codes, a.buffer_days_before, ",
            "a.sequence_predecessor_activity_id, a.status, a.actual_cycle_duration_days, ",
            oe_core::moment!("a.created_at"),
            " AS created_at, ",
            oe_core::moment!("a.updated_at"),
            " AS updated_at FROM oe_schedule_advanced_takt_activity a ",
            $rest
        )
    };
}

pub async fn list_takt_activities(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("takt_id")?;
    opened(&ctx, &user, OF_TAKT, id).await?;
    let rows: Vec<TradeRow> =
        sqlx::query_as(trades!("WHERE a.takt_schedule_id = $1 ORDER BY a.sequence_order, a.created_at, a.id"))
            .bind(id)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&rows.into_iter().map(trade).collect::<Result<Vec<_>, _>>()?)
}

fn trade(row: TradeRow) -> Result<Trade, Stop> {
    Ok(Trade {
        // A stored `null` is Python's to refuse or to word.
        crew_skill_codes: if row.crew_skill_codes == "null" {
            return Err(Stop::Forward("a stored null for a list"));
        } else {
            json::texts(&row.crew_skill_codes)?
        },
        id: row.id,
        takt_schedule_id: row.takt_schedule_id,
        name: row.name,
        activity_code: row.activity_code,
        sequence_order: row.sequence_order,
        planned_cycle_duration_days: row.planned_cycle_duration_days,
        crew_size: row.crew_size,
        buffer_days_before: row.buffer_days_before,
        sequence_predecessor_activity_id: row.sequence_predecessor_activity_id,
        status: row.status,
        actual_cycle_duration_days: row.actual_cycle_duration_days,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

// The same records as a change sees them.

pub(crate) async fn baseline_of(db: &mut PgConnection, id: &str) -> Result<Baseline, Stop> {
    let row: BaselineRow =
        sqlx::query_as(baselines!("WHERE b.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    baseline(row)
}

pub(crate) async fn schedule_of(db: &mut PgConnection, id: &str) -> Result<Takt, Stop> {
    let rows: Vec<TaktRow> =
        sqlx::query_as(takts!("WHERE k.id = $1")).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let found = sqlx::query_as(LOCATIONS).bind(vec![id]).fetch_all(db).await.map_err(failed)?;
    assembled(rows, found).pop().ok_or(Stop::Forward("no such takt schedule, which Python says"))
}

pub(crate) async fn trade_of(db: &mut PgConnection, id: &str) -> Result<Trade, Stop> {
    let row: TradeRow = sqlx::query_as(trades!("WHERE a.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    trade(row)
}

pub(crate) async fn location_of(db: &mut PgConnection, id: &str) -> Result<Location, Stop> {
    sqlx::query_as(locations!("WHERE l.id = $1")).bind(id).fetch_one(db).await.map_err(failed)
}
