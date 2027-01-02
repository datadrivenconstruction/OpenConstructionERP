//! Field time: the timesheets of a site, the time clock with its fences and consent, and the
//! payroll exports, and the changes to fences, settings, consent, export layouts and timesheets.
//!
//! Hours are read as the text of their `NUMERIC` column or calculated as Python's `Decimal`.
//! Coordinates are floats in the answer of Python too.

mod check;
mod clock;
mod lifecycle;
mod offline;
mod preview;
mod productivity;
mod reports;
mod runs;
mod suggest;
mod write;
mod write_more;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, moment,
    num::Num,
    projects,
    stored::{Fraction, Id, Record, Stored, failed},
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};

#[must_use]
pub fn module() -> Module {
    let permission = Some("field_time.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the record belongs to" };
    let export = Access::Permission("field_time.export_payroll");
    let in_body = |permission| Access::ProjectInBody { permission: Some(permission), rule: Rule::Shared };
    let supervising = "field_time.clock_admin";
    let of_fence =
        Access::NoProject { permission: Some(supervising), reason: "the handler checks the project of the fence" };
    let purging = Access::Project { permission: Some(supervising), rule: Rule::Shared };
    let reads = Module::new("field_time")
        .shipped(
            "list_working_time_regimes",
            "/api/v1/field-time/timesheets/working-time-regimes/",
            Access::Permission("field_time.read"),
        )
        .get("list_timesheets", "/api/v1/field-time/timesheets/", of_project, State::On, timesheets)
        .get("get_summary", "/api/v1/field-time/timesheets/summary/", of_project, State::On, summary)
        .get("clock_labour_cost", "/api/v1/field-time/clock/labour-cost/", of_project, State::On, labour_cost)
        .reading(|ctx| ask::day(ctx, "date_from").and(ask::day(ctx, "date_to")).map(drop))
        .get("clock_status", "/api/v1/field-time/clock/status/", of_project, State::On, clock_status)
        .get(
            "clock_validation",
            "/api/v1/field-time/clock/validation/",
            of_project,
            State::On,
            reports::clock_validation,
        )
        .reading(|ctx| ask::day(ctx, "date").and_then(ask::required).map(drop))
        .get(
            "get_working_time_record",
            "/api/v1/field-time/timesheets/working-time/",
            of_project,
            State::On,
            reports::working_time,
        )
        .reading(reports::period)
        .get("get_timesheet", "/api/v1/field-time/timesheets/{timesheet_id}/", by_id, State::On, timesheet)
        .get("list_geofences", "/api/v1/field-time/geofences/", of_project, State::On, geofences)
        .get("get_clock_settings", "/api/v1/field-time/clock/settings/", of_project, State::On, clock_settings)
        .get("get_clock_consent", "/api/v1/field-time/clock/consent/", of_project, State::On, clock_consent)
        .get("list_clock_events", "/api/v1/field-time/clock/events/", of_project, State::On, clock_events)
        .get("list_profiles", "/api/v1/field-time/payroll-export/profiles/", export, State::On, profiles)
        .get(
            "preview",
            "/api/v1/field-time/payroll-export/preview/",
            Access::NoProject {
                permission: Some("field_time.export_payroll"),
                reason: "the handler checks every project of the query",
            },
            State::On,
            preview::preview,
        )
        .reading(preview::query)
        .get("list_runs", "/api/v1/field-time/payroll-export/runs/", export, State::On, runs)
        .write_body(
            "create_profile",
            Method::POST,
            "/api/v1/field-time/payroll-export/profiles/",
            export,
            State::On,
            write::create_profile,
        )
        .write_body(
            "update_profile",
            Method::PUT,
            "/api/v1/field-time/payroll-export/profiles/{profile_id}",
            Access::NoProject {
                permission: Some("field_time.export_payroll"),
                reason: "an export layout belongs to no project",
            },
            State::On,
            write::update_profile,
        )
        .write(
            "delete_profile",
            Method::DELETE,
            "/api/v1/field-time/payroll-export/profiles/{profile_id}",
            Access::NoProject {
                permission: Some("field_time.export_payroll"),
                reason: "an export layout belongs to no project",
            },
            State::On,
            write::delete_profile,
        )
        .write_body(
            "put_clock_settings",
            Method::PUT,
            "/api/v1/field-time/clock/settings/",
            in_body(supervising),
            State::On,
            write::put_clock_settings,
        )
        .write_body(
            "create_geofence",
            Method::POST,
            "/api/v1/field-time/geofences/",
            in_body(supervising),
            State::On,
            write::create_geofence,
        )
        .write_body(
            "update_geofence",
            Method::PATCH,
            "/api/v1/field-time/geofences/{geofence_id}/",
            of_fence,
            State::On,
            write::update_geofence,
        )
        .write(
            "delete_geofence",
            Method::DELETE,
            "/api/v1/field-time/geofences/{geofence_id}/",
            of_fence,
            State::On,
            write::delete_geofence,
        )
        .write(
            "purge_clock_positions",
            Method::POST,
            "/api/v1/field-time/clock/retention/purge/",
            purging,
            State::On,
            write::purge_clock_positions,
        )
        .reading(write::purge_query)
        .write_body(
            "set_clock_consent",
            Method::POST,
            "/api/v1/field-time/clock/consent/",
            in_body("field_time.clock"),
            State::On,
            write::set_clock_consent,
        );
    runs::routes(writes(more_reads(reads)))
}

fn more_reads(module: Module) -> Module {
    let permission = Some("field_time.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the record belongs to" };
    module
        .download(
            "export_working_time_record_csv",
            "/api/v1/field-time/timesheets/working-time.csv",
            of_project,
            State::On,
            reports::working_time_csv,
        )
        .reading(reports::period)
        .get(
            "get_validation",
            "/api/v1/field-time/timesheets/{timesheet_id}/validation/",
            by_id,
            State::On,
            check::report,
        )
        .get("get_productivity", "/api/v1/field-time/productivity/", of_project, State::On, productivity::report)
        .reading(reports::period)
        .write_body(
            "suggest_cost_codes",
            Method::POST,
            "/api/v1/field-time/timesheets/suggest-cost-codes/",
            of_project,
            State::On,
            suggest::cost_codes,
        )
}

fn writes(module: Module) -> Module {
    let reason = "the handler checks the project the record belongs to";
    let update = Access::NoProject { permission: Some("field_time.update"), reason };
    let delete = Access::NoProject { permission: Some("field_time.delete"), reason };
    let approve = Access::NoProject { permission: Some("field_time.approve"), reason };
    let in_body = |permission| Access::ProjectInBody { permission: Some(permission), rule: Rule::Shared };
    let create = in_body("field_time.create");
    let sheet = "/api/v1/field-time/timesheets/{timesheet_id}/";
    let lines = "/api/v1/field-time/timesheets/{timesheet_id}/lines/";
    let line = "/api/v1/field-time/timesheets/{timesheet_id}/lines/{line_id}/";
    module
        .write_body(
            "create_timesheet",
            Method::POST,
            "/api/v1/field-time/timesheets/",
            create,
            State::On,
            write_more::create,
        )
        .write_body("update_timesheet", Method::PATCH, sheet, update, State::On, write_more::update)
        .write("delete_timesheet", Method::DELETE, sheet, delete, State::On, write_more::remove)
        .write_body("add_line", Method::POST, lines, update, State::On, write_more::add_line)
        .write_body("update_line", Method::PATCH, line, update, State::On, write_more::update_line)
        .write("delete_line", Method::DELETE, line, update, State::On, write_more::remove_line)
        .write(
            "submit_timesheet",
            Method::POST,
            "/api/v1/field-time/timesheets/{timesheet_id}/submit/",
            update,
            State::On,
            lifecycle::submit_timesheet,
        )
        .write(
            "approve_timesheet",
            Method::POST,
            "/api/v1/field-time/timesheets/{timesheet_id}/approve/",
            approve,
            State::On,
            lifecycle::approve_timesheet,
        )
        .write_body(
            "reverse_timesheet",
            Method::POST,
            "/api/v1/field-time/timesheets/{timesheet_id}/reverse/",
            approve,
            State::On,
            lifecycle::reverse_timesheet,
        )
        .write_body(
            "record_offline_entry",
            Method::POST,
            "/api/v1/field-time/timesheets/offline/",
            create,
            State::On,
            offline::record_offline_entry,
        )
        .write_body(
            "withdraw_offline_entry",
            Method::POST,
            "/api/v1/field-time/timesheets/offline/withdraw/",
            in_body("field_time.delete"),
            State::On,
            offline::withdraw_offline_entry,
        )
        .write_body(
            "build_timesheet_from_clock",
            Method::POST,
            "/api/v1/field-time/clock/build-timesheet/",
            create,
            State::On,
            clock::build_timesheet_from_clock,
        )
        .write_body(
            "record_clock_event",
            Method::POST,
            "/api/v1/field-time/clock/events/",
            in_body("field_time.clock"),
            State::On,
            clock::record_clock_event,
        )
        .write_body(
            "record_crew_clock_event",
            Method::POST,
            "/api/v1/field-time/clock/events/crew/",
            in_body("field_time.clock"),
            State::On,
            clock::record_crew_clock_event,
        )
        .write_body(
            "approve_clock_event",
            Method::POST,
            "/api/v1/field-time/clock/events/{event_id}/approve/",
            approve,
            State::On,
            clock::approve,
        )
        .write_body(
            "reject_clock_event",
            Method::POST,
            "/api/v1/field-time/clock/events/{event_id}/reject/",
            approve,
            State::On,
            clock::reject,
        )
}

/// A list envelope as this module writes it: the offset before the limit.
#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

// ── Timesheets ───────────────────────────────────────────────────────────────

#[derive(FromRow)]
struct SheetRow {
    id: Id,
    project_id: Id,
    reference: String,
    date: String,
    status: String,
    submitted_by: Option<Id>,
    submitted_at: Option<String>,
    approved_by: Option<Id>,
    approved_at: Option<String>,
    reverses_id: Option<Id>,
    note: Option<String>,
    metadata: Stored<Record>,
    working_time_regime: Option<String>,
    /// Whether the chosen regime is the one Python ships, and its dates if it is.
    regime: bool,
    deadline: Option<String>,
    days_taken: Option<i32>,
    late: Option<bool>,
    retain_until: Option<String>,
    within_retention: Option<bool>,
    created_at: String,
    updated_at: String,
}

/// The one regime, `milog`: a record is due seven days after the day worked and is kept two years
/// from then.
macro_rules! sheet_rows {
    ($rest:expr) => {
        concat!(
            "SELECT s.id, s.project_id, s.reference, s.date::text AS date, s.status, s.submitted_by, ",
            moment!("s.submitted_at"),
            " AS submitted_at, s.approved_by, ",
            moment!("s.approved_at"),
            " AS approved_at, s.reverses_id, s.note, s.metadata::text AS metadata, s.working_time_regime, ",
            "COALESCE(lower(btrim(s.working_time_regime, E' \\t\\r\\n')) = 'milog', false) AS regime, ",
            "(s.date + 7)::text AS deadline, ((s.created_at AT TIME ZONE 'UTC')::date - s.date) AS days_taken, ",
            "(s.created_at AT TIME ZONE 'UTC')::date > s.date + 7 AS late, ",
            "((s.date + 7) + interval '2 years')::date::text AS retain_until, ",
            "(now() AT TIME ZONE 'UTC')::date <= ((s.date + 7) + interval '2 years')::date AS within_retention, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_field_time_timesheet s WHERE ",
            $rest
        )
    };
}

macro_rules! of_sheets {
    () => {
        "s.project_id = $1 AND ($2::text IS NULL OR s.date >= $2::date) \
         AND ($3::text IS NULL OR s.date <= $3::date) AND ($4::text IS NULL OR s.status = $4)"
    };
}

const SHEETS: &str = sheet_rows!(concat!(of_sheets!(), " ORDER BY s.date DESC LIMIT $5 OFFSET $6"));
const SHEET_COUNT: &str = concat!("SELECT count(*) FROM oe_field_time_timesheet s WHERE ", of_sheets!());
const SHEET: &str = sheet_rows!("s.id = $1");

#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    timesheet_id: Id,
    resource_id: Option<Id>,
    equipment_id: Option<Id>,
    hours: String,
    cost_code: String,
    wbs: Option<String>,
    boq_position_id: Option<Id>,
    is_daywork: bool,
    variation_id: Option<Id>,
    daywork_sheet_id: Option<Id>,
    note: Option<String>,
    started_at: Option<String>,
    ended_at: Option<String>,
    break_minutes: Option<i32>,
    employer_kind: Option<String>,
    employer_subcontractor_id: Option<Id>,
    hour_type: String,
    kind: String,
    hours_derived: bool,
    created_at: String,
    updated_at: String,
}

/// No order, as Python loads the lines of a timesheet without one.
const LINES: &str = concat!(
    "SELECT l.id, l.timesheet_id, l.resource_id, l.equipment_id, l.hours::text AS hours, l.cost_code, l.wbs, ",
    "l.boq_position_id, l.is_daywork, l.variation_id, l.daywork_sheet_id, l.note, ",
    moment!("l.started_at"),
    " AS started_at, ",
    moment!("l.ended_at"),
    " AS ended_at, l.break_minutes, l.employer_kind, l.employer_subcontractor_id, ",
    "COALESCE(NULLIF(l.hour_type, ''), 'regular') AS hour_type, ",
    "CASE WHEN l.equipment_id IS NULL THEN 'labour' ELSE 'plant' END AS kind, ",
    "l.started_at IS NOT NULL AND l.ended_at IS NOT NULL AS hours_derived, ",
    moment!("l.created_at"),
    " AS created_at, ",
    moment!("l.updated_at"),
    " AS updated_at FROM oe_field_time_line l WHERE l.timesheet_id = ANY($1)"
);

#[derive(Serialize)]
struct WorkingTime {
    regime: &'static str,
    provision: &'static str,
    deadline: String,
    days_taken: i32,
    late: bool,
    retain_until: String,
    within_retention: bool,
}

#[derive(Serialize)]
struct Sheet {
    id: Id,
    project_id: Id,
    reference: String,
    date: String,
    status: String,
    submitted_by: Option<Id>,
    submitted_at: Option<String>,
    approved_by: Option<Id>,
    approved_at: Option<String>,
    reverses_id: Option<Id>,
    note: Option<String>,
    metadata: Record,
    working_time_regime: Option<String>,
    working_time: Option<WorkingTime>,
    lines: Vec<Line>,
    labour_hours: String,
    plant_hours: String,
    created_at: String,
    updated_at: String,
}

/// The step a project rounds its hours to, or nothing for none.
fn increment(metadata: &Record) -> Result<Option<Num>, Stop> {
    positive(metadata, "hours_rounding_increment")
}

/// A number above zero in the metadata of a timesheet. Anything else counts as not set.
fn positive(metadata: &Record, key: &str) -> Result<Option<Num>, Stop> {
    let read = match metadata.get(key) {
        Some(Value::String(text)) => Num::read(text)?,
        Some(Value::Number(number)) => Num::read(&number.to_string())?,
        _ => None,
    };
    Ok(read.filter(|step| step.is_positive()))
}

/// Labour and plant hours of a timesheet, each line rounded first. A line that names both a worker
/// and a machine, or neither, counts for nothing.
fn rollup(lines: &[Line], step: Option<Num>) -> Result<(Num, Num), Stop> {
    let (mut labour, mut plant) = (Num::ZERO, Num::ZERO);
    for line in lines {
        let mut hours = Num::read(&line.hours)?.ok_or(Stop::Forward("hours that are no number"))?;
        if let Some(step) = step {
            hours = hours.over(step)?.round(0)?.times(step)?.round_even(2)?;
        }
        match (&line.resource_id, &line.equipment_id) {
            (Some(_), None) => labour = labour.plus(hours)?,
            (None, Some(_)) => plant = plant.plus(hours)?,
            _ => {}
        }
    }
    Ok((labour.round_even(2)?, plant.round_even(2)?))
}

/// What the workers of a day did above the threshold. A worker on several sheets works one day.
fn daily_overtime(lines: &[Line], threshold: Num) -> Result<Num, Stop> {
    let mut workers: std::collections::BTreeMap<&str, Num> = std::collections::BTreeMap::new();
    for line in lines {
        let Some(worker) = &line.resource_id else { continue };
        let hours = Num::read(&line.hours)?.ok_or(Stop::Forward("hours that are no number"))?;
        let total = workers.entry(worker.0.as_str()).or_insert(Num::ZERO);
        if hours.is_positive() {
            *total = total.plus(hours)?;
        }
    }
    let mut over = Num::ZERO;
    for total in workers.values() {
        let above = total.round_even(2)?.minus(threshold)?;
        if above.is_positive() {
            over = over.plus(above)?;
        }
    }
    over.round_even(2)
}

async fn answered(db: &mut PgConnection, rows: Vec<SheetRow>) -> Result<Vec<Sheet>, Stop> {
    let ids: Vec<&str> = rows.iter().map(|row| row.id.0.as_str()).collect();
    let lines: Vec<Line> = sqlx::query_as(LINES).bind(&ids).fetch_all(db).await.map_err(failed)?;
    let mut of: std::collections::HashMap<String, Vec<Line>> = std::collections::HashMap::new();
    for line in lines {
        of.entry(line.timesheet_id.0.clone()).or_default().push(line);
    }
    rows.into_iter()
        .map(|row| {
            let lines = of.remove(&row.id.0).unwrap_or_default();
            let (labour, plant) = rollup(&lines, increment(&row.metadata.0)?)?;
            let working_time = match (row.regime, row.deadline, row.days_taken, row.late, row.retain_until) {
                (true, Some(deadline), Some(days_taken), Some(late), Some(retain_until)) => Some(WorkingTime {
                    regime: "milog",
                    provision: "MiLoG § 17 (1)",
                    deadline,
                    days_taken,
                    late,
                    retain_until,
                    within_retention: row.within_retention.unwrap_or_default(),
                }),
                _ => None,
            };
            Ok(Sheet {
                id: row.id,
                project_id: row.project_id,
                reference: row.reference,
                date: row.date,
                status: row.status,
                submitted_by: row.submitted_by,
                submitted_at: row.submitted_at,
                approved_by: row.approved_by,
                approved_at: row.approved_at,
                reverses_id: row.reverses_id,
                note: row.note,
                metadata: row.metadata.0,
                working_time_regime: row.working_time_regime,
                working_time,
                lines,
                labour_hours: labour.to_string(),
                plant_hours: plant.to_string(),
                created_at: row.created_at,
                updated_at: row.updated_at,
            })
        })
        .collect()
}

async fn timesheets(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?;
    ask::day(&ctx, "date_from")?;
    ask::day(&ctx, "date_to")?;
    let project = ctx.project()?;
    let (from, to, status) = (ctx.query("date_from"), ctx.query("date_to"), ctx.query("status"));
    let total =
        sqlx::query_scalar(SHEET_COUNT).bind(project).bind(from).bind(to).bind(status).fetch_one(&ctx.pool).await?;
    let rows: Vec<SheetRow> = sqlx::query_as(SHEETS)
        .bind(project)
        .bind(from)
        .bind(to)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&Listed { items: answered(&mut db, rows).await?, total, offset, limit })
}

async fn timesheet(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("timesheet_id")?;
    let row: Option<SheetRow> = sqlx::query_as(SHEET).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    let mut db = ctx.pool.acquire().await?;
    let sheet = answered(&mut db, vec![row]).await?.pop().ok_or(Stop::Forward("no timesheet"))?;
    Reply::json(&sheet)
}

// ── Totals ───────────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct Totals {
    total: i64,
    by_status: std::collections::BTreeMap<String, i64>,
    labour_hours: String,
    plant_hours: String,
    overtime_hours: String,
}

/// Approved sheets count, and a correction does not count again.
const APPROVED: &str = "SELECT s.id, s.date::text, s.metadata::text AS metadata FROM oe_field_time_timesheet s \
     WHERE s.project_id = $1 AND s.status = 'approved' AND s.reverses_id IS NULL";

async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let by_status: std::collections::BTreeMap<String, i64> = sqlx::query_as::<_, (String, i64)>(
        "SELECT status, count(*) FROM oe_field_time_timesheet WHERE project_id = $1 GROUP BY status",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?
    .into_iter()
    .collect();
    let sheets: Vec<(String, String, Stored<Record>)> =
        sqlx::query_as(APPROVED).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let ids: Vec<&str> = sheets.iter().map(|(id, ..)| id.as_str()).collect();
    let lines: Vec<Line> = sqlx::query_as(LINES).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut of: std::collections::HashMap<String, Vec<Line>> = std::collections::HashMap::new();
    for line in lines {
        of.entry(line.timesheet_id.0.clone()).or_default().push(line);
    }
    let (mut labour, mut plant) = (Num::ZERO, Num::ZERO);
    let mut days: Vec<(&str, Num, Vec<Line>)> = Vec::new();
    for (id, day, metadata) in &sheets {
        let lines = of.remove(id).unwrap_or_default();
        let (of_labour, of_plant) = rollup(&lines, increment(&metadata.0)?)?;
        labour = labour.plus(of_labour)?;
        plant = plant.plus(of_plant)?;
        let Some(threshold) = positive(&metadata.0, "overtime_daily_threshold")? else { continue };
        let mut known = None;
        for (at, (other, most, _)) in days.iter().enumerate() {
            if *other == day.as_str() && most.compare(threshold)?.is_eq() {
                known = Some(at);
            }
        }
        match known {
            Some(at) => days[at].2.extend(lines),
            None => days.push((day.as_str(), threshold, lines)),
        }
    }
    let mut overtime = Num::ZERO;
    for (_, threshold, lines) in &days {
        overtime = overtime.plus(daily_overtime(lines, *threshold)?)?;
    }
    Reply::json(&Totals {
        total: by_status.values().sum(),
        by_status,
        labour_hours: labour.round_even(2)?.to_string(),
        plant_hours: plant.round_even(2)?.to_string(),
        overtime_hours: overtime.round_even(2)?.to_string(),
    })
}

#[derive(Serialize)]
struct LabourCost<'a> {
    project_id: &'a str,
    date_from: Option<&'a str>,
    date_to: Option<&'a str>,
    labour_hours: String,
    labour_cost: String,
    currency: String,
    timesheets: usize,
    from_clock_hours: String,
}

async fn labour_cost(ctx: Ctx, _: Principal) -> Outcome {
    ask::day(&ctx, "date_from")?;
    ask::day(&ctx, "date_to")?;
    let project = ctx.project()?;
    let (from, to) = (ctx.query("date_from"), ctx.query("date_to"));
    let sheets: Vec<(String, bool)> = sqlx::query_as(
        "SELECT id, COALESCE(metadata->>'source' = 'clock', false) FROM oe_field_time_timesheet \
          WHERE project_id = $1 AND status = 'approved' AND reverses_id IS NULL \
            AND ($2::text IS NULL OR date >= $2::date) AND ($3::text IS NULL OR date <= $3::date)",
    )
    .bind(project)
    .bind(from)
    .bind(to)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = sheets.iter().map(|(id, _)| id.as_str()).collect();
    let lines: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT timesheet_id, resource_id, hours::text FROM oe_field_time_line \
          WHERE timesheet_id = ANY($1) AND resource_id IS NOT NULL",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let workers: Vec<&str> = lines.iter().map(|(_, worker, _)| worker.as_str()).collect();
    let rates: std::collections::HashMap<String, String> = sqlx::query_as::<_, (String, String)>(
        "SELECT id, COALESCE(default_cost_rate, 0)::text FROM oe_resources_resource WHERE id = ANY($1)",
    )
    .bind(&workers)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?
    .into_iter()
    .collect();
    let number = |text: &str| Num::read(text)?.ok_or(Stop::Forward("a stored number that is none"));
    let clocked: std::collections::HashSet<&str> =
        sheets.iter().filter(|(_, clock)| *clock).map(|(id, _)| id.as_str()).collect();
    let (mut hours, mut cost, mut from_clock) = (Num::ZERO, Num::ZERO, Num::ZERO);
    for (sheet, worker, worked) in &lines {
        let worked = number(worked)?;
        hours = hours.plus(worked)?;
        if let Some(rate) = rates.get(worker) {
            cost = cost.plus(worked.times(number(rate)?)?)?;
        }
        if clocked.contains(sheet.as_str()) {
            from_clock = from_clock.plus(worked)?;
        }
    }
    let currency: Option<String> =
        sqlx::query_scalar("SELECT COALESCE(currency, '') FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&LabourCost {
        project_id: project,
        date_from: from,
        date_to: to,
        labour_hours: hours.round_even(2)?.to_string(),
        labour_cost: cost.round_even(2)?.to_string(),
        currency: py_strip(&currency.unwrap_or_default()).to_uppercase(),
        timesheets: sheets.len(),
        from_clock_hours: from_clock.round_even(2)?.to_string(),
    })
}

// ── Who is on site ───────────────────────────────────────────────────────────

/// A clock of the last week, its instant also in microseconds for the arithmetic.
#[derive(FromRow)]
struct Clocked {
    id: Id,
    resource_id: Id,
    name: String,
    kind: String,
    inside: bool,
    at: i64,
    occurred_at: String,
}

#[derive(Serialize)]
struct OnSite {
    resource_id: Id,
    resource_name: String,
    clocked_in_at: String,
    inside: bool,
    event_id: Id,
}

const HOUR: i64 = 3_600_000_000;

async fn clock_status(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let now: i64 = sqlx::query_scalar("SELECT (extract(epoch FROM now()) * 1000000)::bigint")
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    // The newest 20,000, then by worker and time, a clock-in before a clock-out of the same instant.
    let events: Vec<Clocked> = sqlx::query_as(concat!(
        "SELECT * FROM (SELECT e.id, e.resource_id, COALESCE(r.name, '') AS name, e.kind, ",
        "COALESCE(e.inside, false) AS inside, (extract(epoch FROM e.occurred_at) * 1000000)::bigint AS at, ",
        oe_core::moment!("e.occurred_at"),
        " AS occurred_at FROM oe_field_time_clock_event e ",
        "LEFT JOIN oe_resources_resource r ON r.id = e.resource_id ",
        "WHERE e.project_id = $1 AND e.occurred_at >= now() - interval '7 days' ",
        "ORDER BY e.occurred_at DESC LIMIT 20000) w ",
        "ORDER BY w.resource_id COLLATE \"C\", w.at, w.kind <> 'in'"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;

    // Shifts in that order: where each began, and when it ended.
    let mut shifts: Vec<(usize, Option<i64>)> = Vec::new();
    let mut open: Option<usize> = None;
    for (at, event) in events.iter().enumerate() {
        if open.is_some_and(|shift| events[shifts[shift].0].resource_id.0 != event.resource_id.0) {
            open = None;
        }
        if event.kind == "in" {
            open = Some(shifts.len());
            shifts.push((at, None));
        } else if let Some(shift) = open.take() {
            shifts[shift].1 = Some(event.at);
        }
    }

    let midnight = now - now.rem_euclid(24 * HOUR);
    let (mut on_site, mut missing, mut hours) = (Vec::new(), 0, Num::ZERO);
    for (index, &(first, ended)) in shifts.iter().enumerate() {
        let begun = &events[first];
        if begun.at >= midnight {
            let seconds = (ended.unwrap_or(now) - begun.at).max(0) as f64 / 1e6;
            hours = hours.plus(Num::of_float(seconds / 3600.0)?)?;
        }
        if ended.is_some() {
            continue;
        }
        // Forgotten: a later shift of the same worker, or open too long.
        let superseded = shifts.get(index + 1).is_some_and(|next| events[next.0].resource_id.0 == begun.resource_id.0);
        if superseded || now - begun.at > 16 * HOUR {
            missing += 1;
        } else {
            on_site.push(begun);
        }
    }
    on_site.sort_by_key(|event| event.at);
    let on_site: Vec<OnSite> = on_site
        .into_iter()
        .map(|event| OnSite {
            resource_id: Id(event.resource_id.0.clone()),
            resource_name: event.name.clone(),
            clocked_in_at: event.occurred_at.clone(),
            inside: event.inside,
            event_id: Id(event.id.0.clone()),
        })
        .collect();
    let pending: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_field_time_clock_event WHERE project_id = $1 AND approval_status = 'pending'",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&serde_json::json!({
        "project_id": project,
        "on_site": on_site,
        "on_site_count": on_site.len(),
        "pending_approvals": pending,
        "missing_clock_outs": missing,
        "today_hours": hours.round_even(2)?.to_string(),
    }))
}

// ── The time clock ───────────────────────────────────────────────────────────

#[derive(FromRow)]
struct FenceRow {
    name: String,
    shape: String,
    center_lat: Option<Fraction>,
    center_lng: Option<Fraction>,
    radius_m: Option<Fraction>,
    polygon: String,
    tolerance_m: Fraction,
    supervisor_user_ids: Stored<Vec<String>>,
    default_cost_code: String,
    active: bool,
    id: Id,
    project_id: Id,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Fence {
    name: String,
    shape: String,
    center_lat: Option<Fraction>,
    center_lng: Option<Fraction>,
    radius_m: Option<Fraction>,
    polygon: Vec<(f64, f64)>,
    tolerance_m: Fraction,
    supervisor_user_ids: Vec<String>,
    default_cost_code: String,
    active: bool,
    id: Id,
    project_id: Id,
    created_at: String,
    updated_at: String,
}

macro_rules! fences {
    ($rest:literal) => {
        concat!(
            "SELECT s.name, s.shape, s.center_lat::float8 AS center_lat, s.center_lng::float8 AS center_lng, ",
            "s.radius_m::float8 AS radius_m, COALESCE(NULLIF(s.polygon::text, 'null'), '[]') AS polygon, ",
            "s.tolerance_m::float8 AS tolerance_m, ",
            "COALESCE(NULLIF(s.supervisor_user_ids::text, 'null'), '[]') AS supervisor_user_ids, ",
            "s.default_cost_code, s.active, s.id, s.project_id, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_field_time_geofence s ",
            $rest
        )
    };
}

const FENCES: &str = fences!("WHERE s.project_id = $1 ORDER BY s.created_at, s.name LIMIT $2 OFFSET $3");
const FENCE: &str = fences!("WHERE s.id = $1");
const FENCE_COUNT: &str = "SELECT count(*) FROM oe_field_time_geofence WHERE project_id = $1";

/// The corners of a fence. Anything but pairs of numbers that both sides write alike is Python's.
fn corners(stored: &str) -> Result<Vec<(f64, f64)>, Stop> {
    let corners: Vec<(f64, f64)> =
        serde_json::from_str(stored).map_err(|_| Stop::Forward("a fence of another shape"))?;
    let plain = |number: f64| oe_core::stored::plain(number);
    if corners.iter().all(|&(a, b)| plain(a) && plain(b)) {
        Ok(corners)
    } else {
        Err(Stop::Forward("a corner Python writes another way"))
    }
}

fn fence(row: FenceRow) -> Result<Fence, Stop> {
    if !row.supervisor_user_ids.0.iter().all(|id| is_id(id)) {
        return Err(Stop::Forward("an id in another form"));
    }
    Ok(Fence {
        name: row.name,
        shape: row.shape,
        center_lat: row.center_lat,
        center_lng: row.center_lng,
        radius_m: row.radius_m,
        polygon: corners(&row.polygon)?,
        tolerance_m: row.tolerance_m,
        supervisor_user_ids: row.supervisor_user_ids.0,
        default_cost_code: row.default_cost_code,
        active: row.active,
        id: row.id,
        project_id: row.project_id,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

async fn geofences(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    let project = ctx.project()?;
    let total = sqlx::query_scalar(FENCE_COUNT).bind(project).fetch_one(&ctx.pool).await?;
    let rows: Vec<FenceRow> =
        sqlx::query_as(FENCES).bind(project).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    let items = rows.into_iter().map(fence).collect::<Result<_, _>>()?;
    Reply::json(&Listed::<Fence> { items, total, offset, limit })
}

#[derive(Serialize, FromRow)]
struct ClockSettings {
    project_id: Id,
    enabled: bool,
    retention_days: i32,
    default_break_minutes: i32,
    consent_text_version: String,
}

/// The stored settings of a project, or the ones Python makes up when it has none.
const SETTINGS: &str = "\
    SELECT p.id AS project_id, COALESCE(s.enabled, true) AS enabled, \
           COALESCE(s.retention_days, 90) AS retention_days, \
           COALESCE(s.default_break_minutes, 0) AS default_break_minutes, \
           COALESCE(NULLIF(s.consent_text_version, ''), '1') AS consent_text_version \
      FROM oe_projects_project p \
      LEFT JOIN oe_field_time_clock_settings s ON s.project_id = p.id \
     WHERE p.id = $1";

async fn clock_settings(ctx: Ctx, _: Principal) -> Outcome {
    let settings: ClockSettings =
        sqlx::query_as(SETTINGS).bind(ctx.project()?).fetch_one(&ctx.pool).await.map_err(failed)?;
    Reply::json(&settings)
}

#[derive(Serialize, FromRow)]
struct Consent {
    project_id: Id,
    resource_id: Id,
    granted: bool,
    granted_at: Option<String>,
    withdrawn_at: Option<String>,
    text_version: String,
}

const CONSENT: &str = concat!(
    "SELECT s.project_id, s.resource_id, s.granted, ",
    moment!("s.granted_at"),
    " AS granted_at, ",
    moment!("s.withdrawn_at"),
    " AS withdrawn_at, s.text_version FROM oe_field_time_clock_consent s ",
    "WHERE s.project_id = $1 AND s.resource_id = $2"
);

async fn clock_consent(ctx: Ctx, _: Principal) -> Outcome {
    let resource = ask::required(ask::id(&ctx, "resource_id")?)?;
    let project = ctx.project()?;
    let stored: Option<Consent> =
        sqlx::query_as(CONSENT).bind(project).bind(resource).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&stored.unwrap_or_else(|| Consent {
        project_id: Id(project.to_owned()),
        resource_id: Id(resource.to_owned()),
        granted: false,
        granted_at: None,
        withdrawn_at: None,
        text_version: "1".to_owned(),
    }))
}

#[derive(Serialize, FromRow)]
struct ClockEvent {
    id: Id,
    project_id: Id,
    resource_id: Id,
    resource_name: String,
    kind: String,
    occurred_at: String,
    latitude: Option<Fraction>,
    longitude: Option<Fraction>,
    accuracy_m: Option<Fraction>,
    geofence_id: Option<Id>,
    geofence_name: Option<String>,
    inside: bool,
    distance_m: Option<Fraction>,
    approval_status: String,
    approval_reason: Option<String>,
    approved_by: Option<Id>,
    approved_at: Option<String>,
    pair_event_id: Option<Id>,
    timesheet_id: Option<Id>,
    position_purged: bool,
    note: Option<String>,
    created_at: String,
}

macro_rules! of_events {
    () => {
        "e.project_id = $1 AND ($2::text IS NULL OR e.occurred_at >= ($2::date)::timestamp AT TIME ZONE 'UTC') \
         AND ($3::text IS NULL OR e.occurred_at < ($3::date + 1)::timestamp AT TIME ZONE 'UTC') \
         AND ($4::text IS NULL OR e.resource_id = $4) AND ($5::text IS NULL OR e.approval_status = $5)"
    };
}

/// The names of the worker and the fence come with the row, where Python asks for each fence.
macro_rules! event_rows {
    ($rest:expr) => {
        concat!(
            "SELECT e.id, e.project_id, e.resource_id, COALESCE(r.name, '') AS resource_name, e.kind, ",
            moment!("e.occurred_at"),
            " AS occurred_at, e.latitude::float8 AS latitude, e.longitude::float8 AS longitude, ",
            "e.accuracy_m::float8 AS accuracy_m, e.geofence_id, g.name AS geofence_name, e.inside, ",
            "e.distance_m::float8 AS distance_m, e.approval_status, e.approval_reason, e.approved_by, ",
            moment!("e.approved_at"),
            " AS approved_at, e.pair_event_id, e.timesheet_id, e.position_purged_at IS NOT NULL AS position_purged, ",
            "e.note, ",
            moment!("e.created_at"),
            " AS created_at FROM oe_field_time_clock_event e ",
            "LEFT JOIN oe_resources_resource r ON r.id = e.resource_id ",
            "LEFT JOIN oe_field_time_geofence g ON g.id = e.geofence_id WHERE ",
            $rest
        )
    };
}

const EVENTS: &str = event_rows!(concat!(of_events!(), " ORDER BY e.occurred_at DESC LIMIT $6 OFFSET $7"));
const EVENTS_BY_ID: &str = event_rows!("e.id = ANY($1) ORDER BY array_position($1, e.id::text)");
const EVENT_COUNT: &str = concat!("SELECT count(*) FROM oe_field_time_clock_event e WHERE ", of_events!());

#[derive(Serialize)]
struct Events {
    items: Vec<ClockEvent>,
    total: i64,
}

async fn clock_events(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 500, 2000)?;
    ask::day(&ctx, "date_from")?;
    ask::day(&ctx, "date_to")?;
    let resource = ask::id(&ctx, "resource_id")?;
    let approval = ask::one_of(&ctx, "approval_status", &["not_required", "pending", "approved", "rejected"])?;
    let project = ctx.project()?;
    let (from, to) = (ctx.query("date_from"), ctx.query("date_to"));
    let total = sqlx::query_scalar(EVENT_COUNT)
        .bind(project)
        .bind(from)
        .bind(to)
        .bind(resource)
        .bind(approval)
        .fetch_one(&ctx.pool)
        .await?;
    let items = sqlx::query_as(EVENTS)
        .bind(project)
        .bind(from)
        .bind(to)
        .bind(resource)
        .bind(approval)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Events { items, total })
}

// ── Payroll exports ──────────────────────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct Profile {
    id: Id,
    name: String,
    legal_entity_id: Option<Id>,
    is_sample: bool,
    config: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! layouts {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.name, s.legal_entity_id, s.is_sample, s.config::text AS config, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_field_time_payroll_profile s ",
            $rest
        )
    };
}

const PROFILES: &str = layouts!("ORDER BY s.name LIMIT $1 OFFSET $2");
const PROFILE: &str = layouts!("WHERE s.id = $1");
const PROFILE_COUNT: &str = "SELECT count(*) FROM oe_field_time_payroll_profile";

async fn profiles(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 200, 500)?;
    let total = sqlx::query_scalar(PROFILE_COUNT).fetch_one(&ctx.pool).await?;
    let items: Vec<Profile> =
        sqlx::query_as(PROFILES).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Listed { items, total, offset, limit })
}

#[derive(Serialize, FromRow)]
struct Run {
    id: Id,
    number: i32,
    profile_id: Option<Id>,
    profile_name: String,
    period_from: String,
    period_to: String,
    row_count: i32,
    correction_count: i32,
    worker_count: i32,
    total_hours: String,
    filename: String,
    sha256: String,
    created_at: String,
}

/// An administrator sees every run. Everyone else sees a run only when each of its lines belongs
/// to a project they own, are in a team of, or reach through their company.
macro_rules! visible {
    () => {
        "($1::bool OR NOT EXISTS (SELECT 1 FROM oe_field_time_payroll_run_line l \
             WHERE l.run_id = s.id AND l.project_id NOT IN ( \
                 SELECT p.id FROM oe_projects_project p WHERE p.owner_id = $2 \
                    OR p.id IN (SELECT t.project_id FROM oe_teams_membership m \
                                  JOIN oe_teams_team t ON t.id = m.team_id WHERE m.user_id = $2) \
                    OR COALESCE(p.legal_entity_id, \
                                (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
                       IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2))))"
    };
}

macro_rules! run_rows {
    ($rest:expr) => {
        concat!(
            "SELECT s.id, s.number, s.profile_id, s.profile_name, s.period_from::text AS period_from, ",
            "s.period_to::text AS period_to, s.row_count, s.correction_count, s.worker_count, ",
            "s.total_hours::text AS total_hours, s.filename, s.sha256, ",
            moment!("s.created_at"),
            " AS created_at FROM oe_field_time_payroll_run s WHERE ",
            $rest
        )
    };
}

const RUNS: &str = run_rows!(concat!(visible!(), " ORDER BY s.number DESC LIMIT $3 OFFSET $4"));
const RUN: &str = run_rows!("s.id = $1");
const RUN_FILE: &str = concat!(
    "SELECT s.filename, s.content, s.profile_snapshot::text FROM oe_field_time_payroll_run s WHERE s.id = $3 AND ",
    visible!()
);
const RUN_COUNT: &str = concat!("SELECT count(*) FROM oe_field_time_payroll_run s WHERE ", visible!());

async fn runs(ctx: Ctx, user: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?;
    let admin = user.role == "admin";
    let total = sqlx::query_scalar(RUN_COUNT).bind(admin).bind(&user.id).fetch_one(&ctx.pool).await?;
    let items: Vec<Run> = sqlx::query_as(RUNS)
        .bind(admin)
        .bind(&user.id)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Listed { items, total, offset, limit })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn corners_of_a_fence() {
        assert_eq!(corners("[[1, 2.5], [-13.4, 52]]").unwrap(), vec![(1.0, 2.5), (-13.4, 52.0)]);
        assert!(corners("[[1]]").is_err());
        assert!(corners(r#"[["1", 2]]"#).is_err());
    }
}
