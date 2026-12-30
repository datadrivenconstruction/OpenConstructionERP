//! Delay analyses with their events, fragnets and windows, and the weekly plan reliability of one
//! schedule.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};

const ANALYSES: &str = concat!(
    "SELECT id, project_id, schedule_id, method, name, status, total_entitlement_days, window_count, issued_at ",
    "FROM oe_schedule_advanced_delay_analysis WHERE project_id = $1 ORDER BY created_at DESC"
);

#[derive(Serialize, FromRow)]
struct Listed {
    id: Id,
    project_id: Id,
    schedule_id: Option<Id>,
    method: String,
    name: String,
    status: String,
    total_entitlement_days: i32,
    window_count: i32,
    issued_at: Option<String>,
}

#[derive(Serialize, FromRow)]
pub(crate) struct Analysis {
    id: Id,
    project_id: Id,
    schedule_id: Option<Id>,
    method: String,
    name: String,
    description: String,
    as_planned_baseline_id: Option<Id>,
    as_built_snapshot_id: Option<Id>,
    oos_mode: String,
    data_date: Option<String>,
    apportionment_method: String,
    status: String,
    window_count: i32,
    total_entitlement_days: i32,
    concurrent_days: i32,
    result_json: Stored<Record>,
    issued_at: Option<String>,
    issued_by: Option<String>,
    signature_sha256: Option<String>,
    eot_claim_id: Option<Id>,
    #[sqlx(skip)]
    events: Vec<Event>,
    #[sqlx(skip)]
    windows: Vec<Window>,
}

const ANALYSIS: &str = concat!(
    "SELECT id, project_id, schedule_id, method, name, description, as_planned_baseline_id, ",
    "as_built_snapshot_id, oos_mode, data_date, apportionment_method, status, window_count, ",
    "total_entitlement_days, concurrent_days, result_json::text AS result_json, issued_at, issued_by, ",
    "signature_sha256, eot_claim_id FROM oe_schedule_advanced_delay_analysis WHERE id = $1"
);

#[derive(Serialize, FromRow)]
pub(crate) struct Event {
    id: Id,
    analysis_id: Id,
    code: String,
    title: String,
    description: String,
    root_cause: String,
    responsibility: String,
    risk_event_category: String,
    is_concurrent: bool,
    concurrency_group: String,
    is_pacing: bool,
    source_ref_type: Option<String>,
    source_ref_id: Option<Id>,
    insert_at_activity_ref: String,
    event_start: Option<String>,
    event_end: Option<String>,
    start_workday: Option<i32>,
    end_workday: Option<i32>,
    #[sqlx(skip)]
    pub(crate) fragnets: Vec<Fragnet>,
}

macro_rules! events {
    ($rest:literal) => {
        concat!(
            "SELECT id, analysis_id, code, title, description, root_cause, responsibility, risk_event_category, ",
            "is_concurrent, concurrency_group, is_pacing, source_ref_type, source_ref_id, insert_at_activity_ref, ",
            "event_start, event_end, start_workday, end_workday FROM oe_schedule_advanced_delay_event ",
            "event_start, event_end, start_workday, end_workday FROM oe_schedule_advanced_delay_event ",
            $rest
        )
    };
}

const EVENTS: &str = events!("WHERE analysis_id = $1 ORDER BY created_at");

#[derive(Serialize, FromRow)]
pub(crate) struct Fragnet {
    id: Id,
    delay_event_id: Id,
    insert_mode: String,
    insert_at_activity_ref: String,
    added_duration_days: i32,
    fragnet_activities: Stored<Vec<Value>>,
    rewires: Stored<Vec<Value>>,
    applies_in_window: Option<i32>,
}

macro_rules! fragnets {
    ($rest:literal) => {
        concat!(
            "SELECT f.id, f.delay_event_id, f.insert_mode, f.insert_at_activity_ref, f.added_duration_days, ",
            "f.fragnet_activities::text AS fragnet_activities, f.rewires::text AS rewires, f.applies_in_window ",
            "FROM oe_schedule_advanced_fragnet f JOIN oe_schedule_advanced_delay_event e ON e.id = f.delay_event_id ",
            $rest
        )
    };
}

const FRAGNETS: &str = fragnets!("WHERE e.analysis_id = $1 ORDER BY f.created_at");

#[derive(Serialize, FromRow)]
struct Window {
    id: Id,
    sequence_order: i32,
    window_start: Option<String>,
    window_end: Option<String>,
    finish_at_open: i32,
    finish_at_close: i32,
    gross_slip_days: i32,
    employer_days: i32,
    contractor_days: i32,
    neutral_days: i32,
    concurrent_days: i32,
    net_entitlement_days: i32,
    narrative: String,
}

const WINDOWS: &str = concat!(
    "SELECT id, sequence_order, window_start, window_end, finish_at_open, finish_at_close, gross_slip_days, ",
    "employer_days, contractor_days, neutral_days, concurrent_days, net_entitlement_days, narrative ",
    "FROM oe_schedule_advanced_delay_window WHERE analysis_id = $1 ORDER BY sequence_order"
);

pub(crate) async fn analyses(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Listed> = sqlx::query_as(ANALYSES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

pub(crate) async fn analysis(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("analysis_id")?;
    let found: Option<Analysis> = sqlx::query_as(ANALYSIS).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut found = found.ok_or(Stop::Forward("no such analysis, which Python says"))?;
    projects::check(&ctx.pool, &found.project_id.0, &user, Rule::Shared).await?;
    found.events = sqlx::query_as(EVENTS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let fragnets: Vec<Fragnet> = sqlx::query_as(FRAGNETS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    attach(&mut found, fragnets);
    found.windows = sqlx::query_as(WINDOWS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&found)
}

fn attach(found: &mut Analysis, fragnets: Vec<Fragnet>) {
    for fragnet in fragnets {
        if let Some(event) = found.events.iter_mut().find(|event| event.id.0 == fragnet.delay_event_id.0) {
            event.fragnets.push(fragnet);
        }
    }
}

// The same records as a change sees them.

pub(crate) async fn full(db: &mut PgConnection, id: &str) -> Result<Analysis, Stop> {
    let mut found: Analysis = sqlx::query_as(ANALYSIS).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    found.events = sqlx::query_as(EVENTS).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let fragnets: Vec<Fragnet> = sqlx::query_as(FRAGNETS).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    attach(&mut found, fragnets);
    found.windows = sqlx::query_as(WINDOWS).bind(id).fetch_all(db).await.map_err(failed)?;
    Ok(found)
}

/// One event with its fragnets.
pub(crate) async fn event_of(db: &mut PgConnection, id: &str) -> Result<Event, Stop> {
    let mut found: Event =
        sqlx::query_as(events!("WHERE id = $1")).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    found.fragnets = sqlx::query_as(fragnets!("WHERE f.delay_event_id = $1 ORDER BY f.created_at"))
        .bind(id)
        .fetch_all(db)
        .await
        .map_err(failed)?;
    Ok(found)
}

pub(crate) async fn fragnet_of(db: &mut PgConnection, id: &str) -> Result<Fragnet, Stop> {
    sqlx::query_as(fragnets!("WHERE f.id = $1")).bind(id).fetch_one(db).await.map_err(failed)
}

#[derive(Serialize)]
struct Week<'a> {
    schedule_id: &'a str,
    week_start: String,
    num_commitments: usize,
    avg_planned_pct: Num,
    avg_actual_pct: Num,
    ppc: Num,
}

pub(crate) async fn week(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("schedule_id")?;
    let day = ask::required(ask::day(&ctx, "week")?)?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_schedule_schedule WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or(Stop::Forward("no such schedule, which Python says"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let rows: Vec<(Option<String>, Option<String>, Option<String>)> = sqlx::query_as(concat!(
        "SELECT planned_complete_pct::text, actual_complete_pct::text, ppc::text ",
        "FROM oe_schedule_advanced_weekly_commitment WHERE schedule_id = $1 AND week_start = $2"
    ))
    .bind(id)
    .bind(day)
    .fetch_all(&ctx.pool)
    .await?;
    let mut sums = [Num::ZERO; 3];
    for (planned, actual, ppc) in &rows {
        for (sum, stored) in sums.iter_mut().zip([planned, actual, ppc]) {
            if let Some(text) = stored {
                let value = Num::read(text)?.ok_or(Stop::Forward("a number that is not finite"))?;
                *sum = sum.plus(value)?;
            }
        }
    }
    if !rows.is_empty() {
        let count = Num::new(rows.len() as u128, 0);
        for sum in &mut sums {
            *sum = sum.over(count)?.round_even(4)?;
        }
    }
    let [avg_planned_pct, avg_actual_pct, ppc] = sums;
    Reply::json(&Week {
        schedule_id: id,
        week_start: day.to_string(),
        num_commitments: rows.len(),
        avg_planned_pct,
        avg_actual_pct,
        ppc,
    })
}
