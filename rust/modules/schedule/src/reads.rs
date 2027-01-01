//! Single reads around a schedule: values of own fields, layouts, earned value over time, the
//! scheduling profile, the file it came from and what deleting it would take along.

use std::collections::{BTreeMap, HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, moment, num, projects, room,
    stored::{Fraction, Id, Record, Stored, failed},
    text::{day, is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{activity::number, opened};

const GONE: Stop = Stop::Forward("no such record, which Python says");

/// Let the user pass if the activity is there and its project is open to them.
async fn opened_activity(ctx: &Ctx, user: &Principal, activity: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(
        "SELECT s.project_id FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         WHERE a.id = $1",
    )
    .bind(activity)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    projects::check(&ctx.pool, &project.ok_or(GONE)?, user, Rule::Shared).await
}

#[derive(Serialize)]
struct Revision<'a> {
    activity_id: &'a str,
    revision: i32,
}

pub async fn revision(ctx: Ctx, user: Principal) -> Outcome {
    let activity_id = ctx.id("activity_id")?;
    opened_activity(&ctx, &user, activity_id).await?;
    let revision: Option<i32> = sqlx::query_scalar("SELECT revision FROM oe_schedule_activity WHERE id = $1")
        .bind(activity_id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Revision { activity_id, revision: revision.ok_or(GONE)? })
}

#[derive(FromRow)]
struct UdfRow {
    udf_id: Id,
    value_type: String,
    value_text: Option<String>,
    value_number: Option<Fraction>,
    value_date: Option<String>,
    value_bool: Option<bool>,
}

#[derive(Serialize)]
pub(crate) struct UdfValue {
    udf_id: Id,
    value_type: String,
    value: Value,
}

pub async fn udf_values(ctx: Ctx, user: Principal) -> Outcome {
    let activity = ctx.id("activity_id")?;
    opened_activity(&ctx, &user, activity).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    Reply::json(&values_of(&mut db, activity).await?)
}

/// The own values of an activity, as the API shows them.
pub(crate) async fn values_of(db: &mut PgConnection, activity: &str) -> Result<Vec<UdfValue>, Stop> {
    let rows: Vec<UdfRow> = sqlx::query_as(
        "SELECT v.udf_id, u.value_type, v.value_text, v.value_number::float8 AS value_number, v.value_date, \
         v.value_bool FROM oe_schedule_udf_value v JOIN oe_schedule_udf u ON u.id = v.udf_id \
         WHERE v.activity_id = $1",
    )
    .bind(activity)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    let value = |row: UdfRow| UdfValue {
        value: match row.value_type.as_str() {
            "number" => json!(row.value_number.map(|number| number.0)),
            "date" => json!(row.value_date),
            "bool" => json!(row.value_bool),
            _ => json!(row.value_text),
        },
        udf_id: row.udf_id,
        value_type: row.value_type,
    };
    Ok(rows.into_iter().map(value).collect())
}

#[derive(FromRow, Serialize)]
struct Layout {
    id: Id,
    owner_id: Id,
    schedule_id: Id,
    project_id: Option<Id>,
    name: String,
    share_scope: String,
    is_default: bool,
    spec: Stored<Record>,
}

/// The caller's own layouts and those others share. A private one of somebody else is not told.
pub async fn layouts(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    opened(&ctx, &user, schedule).await?;
    let rows: Vec<Layout> = sqlx::query_as(
        "SELECT l.id, l.owner_id, l.schedule_id, l.project_id, l.name, l.share_scope, l.is_default, \
         l.spec::text AS spec FROM oe_schedule_layout l WHERE l.schedule_id = $1 \
         AND (l.owner_id = $2 OR l.share_scope = 'workspace' OR l.share_scope = 'project' \
              AND l.project_id = (SELECT s.project_id FROM oe_schedule_schedule s WHERE s.id = $1)) \
         ORDER BY l.is_default DESC, l.name",
    )
    .bind(schedule)
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(FromRow, Serialize)]
struct Snapshot {
    id: Id,
    schedule_id: Id,
    project_id: Id,
    data_date: String,
    pv: String,
    ev: String,
    bac: String,
    spi: Option<Fraction>,
    #[sqlx(rename = "at")]
    recorded_at: String,
}

#[derive(Serialize)]
struct Snapshots<'a> {
    schedule_id: &'a str,
    snapshots: Vec<Snapshot>,
    count: usize,
}

const SNAPSHOTS: &str = concat!(
    "SELECT id, schedule_id, project_id, data_date, pv::text AS pv, ev::text AS ev, bac::text AS bac, ",
    "spi::float8 AS spi, ",
    moment!("recorded_at"),
    " AS at FROM oe_schedule_evm_snapshot WHERE schedule_id = $1 ORDER BY data_date, recorded_at"
);

pub async fn evm_snapshots(ctx: Ctx, user: Principal) -> Outcome {
    let schedule_id = ctx.id("schedule_id")?;
    opened(&ctx, &user, schedule_id).await?;
    let snapshots: Vec<Snapshot> =
        sqlx::query_as(SNAPSHOTS).bind(schedule_id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Snapshots { schedule_id, count: snapshots.len(), snapshots })
}

#[derive(FromRow, Serialize)]
struct Entry {
    id: Id,
    task_id: Id,
    #[sqlx(rename = "at")]
    recorded_at: String,
    progress_percent: Fraction,
    notes: Option<String>,
    device: String,
    actual_start_date: Option<String>,
    actual_finish_date: Option<String>,
}

const HISTORY: &str = concat!(
    "SELECT id, task_id, ",
    moment!("recorded_at"),
    " AS at, progress_percent::float8 AS progress_percent, notes, device, actual_start_date, actual_finish_date ",
    "FROM oe_schedule_progress_entry WHERE task_id = $1 ORDER BY recorded_at"
);

pub async fn progress_history(ctx: Ctx, user: Principal) -> Outcome {
    let task = ctx.id("task_id")?;
    opened_activity(&ctx, &user, task).await?;
    let rows: Vec<Entry> = sqlx::query_as(HISTORY).bind(task).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(FromRow, Serialize)]
struct Link {
    id: Id,
    task_id: Id,
    rule_id: Option<Id>,
    predicate_json: Option<Stored<Option<Record>>>,
    mode: String,
    matched_element_count: i32,
    #[sqlx(rename = "at")]
    last_resolved_at: Option<String>,
}

const LINK: &str = concat!(
    "SELECT id, task_id, rule_id, predicate_json::text AS predicate_json, mode, matched_element_count, ",
    moment!("last_resolved_at"),
    " AS at FROM oe_schedule_eac_link WHERE id = $1"
);

pub async fn link(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Link> =
        sqlx::query_as(LINK).bind(ctx.id("link_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(GONE)?;
    opened_activity(&ctx, &user, &row.task_id.0).await?;
    Reply::json(&row)
}

#[derive(FromRow)]
struct Impact {
    activity_count: i64,
    baseline_count: i64,
    payment_milestone_count: i64,
    owned: bool,
    archived: bool,
}

#[derive(Serialize)]
struct DeleteImpact {
    activity_count: i64,
    baseline_count: i64,
    payment_milestone_count: i64,
    can_delete: bool,
    blocked_reason: Option<&'static str>,
}

pub async fn delete_impact(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    opened(&ctx, &user, schedule).await?;
    let row: Impact = sqlx::query_as(
        "SELECT (SELECT count(*) FROM oe_schedule_activity WHERE schedule_id = $1) AS activity_count, \
         (SELECT count(*) FROM oe_schedule_baseline WHERE schedule_id = $1) AS baseline_count, \
         (SELECT count(*) FROM oe_contracts_milestone WHERE schedule_id = $1) AS payment_milestone_count, \
         p.owner_id IS NOT DISTINCT FROM $2 AS owned, s.status = 'archived' AS archived \
         FROM oe_schedule_schedule s JOIN oe_projects_project p ON p.id = s.project_id WHERE s.id = $1",
    )
    .bind(schedule)
    .bind(&user.id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?
    .ok_or(GONE)?;
    // `RequireRole("admin")` reads the aliases of the role too.
    let administrator = matches!(user.role.trim().to_lowercase().as_str(), "admin" | "superuser" | "owner");
    let purges = administrator && ctx.holds(&user, "schedule.purge")?;
    let own = ctx.holds(&user, "schedule.delete")? && row.owned;
    let blocked_reason = if !purges && !own {
        Some("permission_denied")
    } else if !purges && row.baseline_count > 0 {
        Some("schedule_has_baselines")
    } else {
        (!row.archived).then_some("schedule_not_archived")
    };
    Reply::json(&DeleteImpact {
        activity_count: row.activity_count,
        baseline_count: row.baseline_count,
        payment_milestone_count: row.payment_milestone_count,
        can_delete: blocked_reason.is_none(),
        blocked_reason,
    })
}

#[derive(FromRow, Serialize)]
struct Settings {
    progress_mode: String,
    lag_calendar: String,
    open_ends: String,
    critical_rule: String,
    critical_float_threshold: i32,
}

#[derive(FromRow)]
struct Profile {
    id: Id,
    name: String,
    #[sqlx(flatten)]
    settings: Settings,
}

#[derive(Serialize)]
pub(crate) struct Effective<'a> {
    schedule_id: &'a str,
    profile_id: Option<Id>,
    profile_name: Option<String>,
    source: &'static str,
    settings: Settings,
}

/// The profile the schedule names, else the default of its project, else the built-in rules.
pub async fn scheduling_profile(ctx: Ctx, user: Principal) -> Outcome {
    let schedule_id = ctx.id("schedule_id")?;
    opened(&ctx, &user, schedule_id).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    Reply::json(&effective(&mut db, schedule_id).await?)
}

pub(crate) async fn effective<'a>(db: &mut PgConnection, schedule_id: &'a str) -> Result<Effective<'a>, Stop> {
    let metadata: Option<Stored<Value>> =
        sqlx::query_scalar("SELECT metadata::text FROM oe_schedule_schedule WHERE id = $1")
            .bind(schedule_id)
            .fetch_optional(&mut *db)
            .await
            .map_err(failed)?;
    let metadata = metadata.ok_or(GONE)?.0;
    let named = match metadata.get("scheduling_profile_id") {
        None | Some(Value::Null) => None,
        Some(Value::String(text)) if text.is_empty() || is_id(text) => Some(text.as_str()),
        Some(_) => return Err(Stop::Forward("a profile id in another form")),
    };
    let profile: Option<Profile> = sqlx::query_as(
        "SELECT p.id, p.name, p.progress_mode, p.lag_calendar, p.open_ends, p.critical_rule, \
         p.critical_float_threshold FROM oe_schedule_scheduling_profile p \
         JOIN oe_schedule_schedule s ON s.project_id = p.project_id \
         WHERE s.id = $1 AND (p.id = $2 OR p.is_default) ORDER BY (p.id = $2) IS TRUE DESC LIMIT 1",
    )
    .bind(schedule_id)
    .bind(named)
    .fetch_optional(&mut *db)
    .await
    .map_err(failed)?;
    Ok(match profile {
        Some(profile) => Effective {
            schedule_id,
            source: if named == Some(profile.id.0.as_str()) { "schedule" } else { "project_default" },
            profile_id: Some(profile.id),
            profile_name: Some(profile.name),
            settings: profile.settings,
        },
        None => Effective {
            schedule_id,
            profile_id: None,
            profile_name: None,
            source: "builtin",
            settings: Settings {
                progress_mode: "retained_logic".into(),
                lag_calendar: "elapsed".into(),
                open_ends: "project_finish".into(),
                critical_rule: "total_float".into(),
                critical_float_threshold: 0,
            },
        },
    })
}

/// Every column of an activity that a comparison keeps, in the order Python writes them.
#[derive(FromRow, Serialize)]
struct Captured {
    id: Id,
    wbs_code: String,
    name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    parent_id: Option<Id>,
    start_date: String,
    end_date: String,
    duration_days: i32,
    #[serde(skip_serializing_if = "Option::is_none")]
    early_start: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    early_finish: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    late_start: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    late_finish: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    total_float: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    free_float: Option<i32>,
    is_critical: bool,
    progress_pct: String,
    status: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    actual_start: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cost_planned: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cost_actual: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    constraint_type: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    constraint_date: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    calendar_id: Option<Id>,
    #[serde(skip_serializing_if = "unlinked")]
    boq_position_ids: Stored<Option<Vec<String>>>,
}

fn latest<'a>(ends: impl Iterator<Item = &'a String>) -> Option<String> {
    ends.filter(|end| !end.is_empty()).max().cloned()
}

fn unlinked(ids: &Stored<Option<Vec<String>>>) -> bool {
    ids.0.as_ref().is_none_or(Vec::is_empty)
}

#[derive(FromRow, Serialize)]
struct Tie {
    predecessor_id: Id,
    successor_id: Id,
    relationship_type: String,
    lag_days: i32,
}

#[derive(Serialize)]
struct Envelope {
    activities: Vec<Captured>,
    relationships: Vec<Tie>,
    calendars: Record,
    #[serde(skip_serializing_if = "Option::is_none")]
    project_finish: Option<String>,
}

#[derive(Serialize)]
struct Capture<'a> {
    schedule_id: &'a str,
    envelope: Envelope,
}

pub async fn snapshot_envelope(ctx: Ctx, user: Principal) -> Outcome {
    let schedule_id = ctx.id("schedule_id")?;
    opened(&ctx, &user, schedule_id).await?;
    room::big().await?;
    let activities: Vec<Captured> = sqlx::query_as(
        "SELECT id, wbs_code, name, parent_id, start_date, end_date, duration_days, early_start, early_finish, \
         late_start, late_finish, total_float, free_float, is_critical, progress_pct, status, actual_start, \
         cost_planned::text AS cost_planned, cost_actual::text AS cost_actual, constraint_type, constraint_date, \
         calendar_id, boq_position_ids::text AS boq_position_ids FROM oe_schedule_activity WHERE schedule_id = $1",
    )
    .bind(schedule_id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let relationships: Vec<Tie> = sqlx::query_as(
        "SELECT predecessor_id, successor_id, coalesce(nullif(relationship_type, ''), 'FS') AS relationship_type, \
         lag_days FROM oe_schedule_relationship WHERE schedule_id = $1",
    )
    .bind(schedule_id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let project_finish = latest(activities.iter().map(|row| &row.end_date));
    let envelope = Envelope { activities, relationships, calendars: Record::new(), project_finish };
    Reply::json(&Capture { schedule_id, envelope })
}

/// `date.fromisoformat(text[:10])` as the number of a day.
fn day_number(text: &str) -> Result<Option<i32>, Stop> {
    let head: String = text.chars().take(10).collect();
    if let Some(day) = day(&head) {
        return Ok(Some(day.to_julian_day()));
    }
    let digits = |text: &str| text.bytes().all(|b| b.is_ascii_digit());
    // Python also reads "20260302" and "2026-W10-1".
    if head.len() == 8 && digits(&head) || head.contains('W') {
        return Err(Stop::Forward("a day in another form"));
    }
    Ok(None)
}

fn deviation(source: Option<&str>, current: Option<&str>) -> Result<Option<i32>, Stop> {
    let days = (day_number(source.unwrap_or_default())?, day_number(current.unwrap_or_default())?);
    Ok(if let (Some(source), Some(current)) = days { Some(current - source) } else { None })
}

/// What a text field of the stored record holds.
fn word(fields: &Record, name: &str) -> Result<Option<String>, Stop> {
    match fields.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a stored value of another shape")),
    }
}

/// A field with a default, which Python refuses to read from a stored `null`.
fn or(fields: &Record, name: &str, default: &str) -> Result<String, Stop> {
    match fields.get(name) {
        None => Ok(default.to_owned()),
        Some(_) => word(fields, name)?.ok_or(Stop::Forward("a stored value of another shape")),
    }
}

fn count(fields: &Record, name: &str) -> Result<i64, Stop> {
    match fields.get(name) {
        None => Ok(0),
        Some(value) => value.as_i64().ok_or(Stop::Forward("a stored value of another shape")),
    }
}

#[derive(Serialize)]
struct Source {
    format: String,
    filename: String,
    sha256: String,
    size_bytes: i64,
    document_id: Option<String>,
    document_issue: Option<String>,
    imported_at: Option<String>,
    imported_by: Option<String>,
    activity_count: i64,
    status: String,
    accepted_at: Option<String>,
    accepted_by: Option<String>,
}

impl Source {
    fn read(fields: &Record) -> Result<Self, Stop> {
        Ok(Self {
            format: word(fields, "format")?.ok_or(Stop::Forward("a stored value of another shape"))?,
            filename: or(fields, "filename", "")?,
            sha256: or(fields, "sha256", "")?,
            size_bytes: count(fields, "size_bytes")?,
            document_id: word(fields, "document_id")?,
            document_issue: word(fields, "document_issue")?,
            imported_at: word(fields, "imported_at")?,
            imported_by: word(fields, "imported_by")?,
            activity_count: count(fields, "activity_count")?,
            status: or(fields, "status", "pending_review")?,
            accepted_at: word(fields, "accepted_at")?,
            accepted_by: word(fields, "accepted_by")?,
        })
    }
}

#[derive(FromRow)]
struct Imported {
    id: Id,
    activity_code: Option<String>,
    name: String,
    start_date: String,
    end_date: String,
    duration_days: i32,
    metadata: Stored<Value>,
}

#[derive(Serialize)]
struct Compared {
    activity_id: Id,
    activity_code: Option<String>,
    name: String,
    source_id: Option<String>,
    source_start: Option<String>,
    source_finish: Option<String>,
    source_duration_days: Option<i64>,
    current_start: String,
    current_finish: String,
    current_duration_days: i32,
    start_deviation_days: Option<i32>,
    finish_deviation_days: Option<i32>,
}

#[derive(Serialize)]
struct Comparison<'a> {
    schedule_id: &'a str,
    source: Source,
    activity_count: usize,
    deviating_count: usize,
    max_finish_deviation_days: i32,
    source_finish: Option<String>,
    current_finish: Option<String>,
    project_finish_deviation_days: Option<i32>,
    activities: Vec<Compared>,
}

/// The first id the importers stored, a number written out.
fn source_id(metadata: &Value) -> Result<Option<String>, Stop> {
    let set = |value: &&Value| !value.is_null() && value.as_str() != Some("");
    let found = ["msp_uid", "xer_task_id", "import_row"].iter().filter_map(|key| metadata.get(key)).find(set);
    match found {
        None => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(Value::Number(number)) if !number.is_f64() => Ok(Some(number.to_string())),
        Some(_) => Err(Stop::Forward("a stored value of another shape")),
    }
}

fn compared(row: Imported) -> Result<Option<Compared>, Stop> {
    let Some(dates) = row.metadata.0.get("source_dates").and_then(Value::as_object) else { return Ok(None) };
    let (source_start, source_finish) = (word(dates, "start")?, word(dates, "finish")?);
    Ok(Some(Compared {
        source_id: source_id(&row.metadata.0)?,
        source_duration_days: match dates.get("duration_days") {
            None | Some(Value::Null) => None,
            Some(_) => Some(count(dates, "duration_days")?),
        },
        start_deviation_days: deviation(source_start.as_deref(), Some(&row.start_date))?,
        finish_deviation_days: deviation(source_finish.as_deref(), Some(&row.end_date))?,
        activity_id: row.id,
        activity_code: row.activity_code,
        name: row.name,
        source_start,
        source_finish,
        current_start: row.start_date,
        current_finish: row.end_date,
        current_duration_days: row.duration_days,
    }))
}

pub async fn import_source(ctx: Ctx, user: Principal) -> Outcome {
    let schedule_id = ctx.id("schedule_id")?;
    opened(&ctx, &user, schedule_id).await?;
    let metadata: Option<Stored<Value>> =
        sqlx::query_scalar("SELECT metadata::text FROM oe_schedule_schedule WHERE id = $1")
            .bind(schedule_id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let metadata = metadata.ok_or(GONE)?.0;
    let source = metadata.get("import_source").and_then(Value::as_object);
    let source = Source::read(source.ok_or(Stop::Forward("a schedule of no file, which Python says"))?)?;
    room::big().await?;
    let rows: Vec<Imported> = sqlx::query_as(
        "SELECT id, activity_code, name, start_date, end_date, duration_days, metadata::text AS metadata \
         FROM oe_schedule_activity WHERE schedule_id = $1 ORDER BY sort_order",
    )
    .bind(schedule_id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut activities = Vec::new();
    for row in rows {
        activities.extend(compared(row)?);
    }
    let source_finish = latest(activities.iter().filter_map(|row| row.source_finish.as_ref()));
    let current_finish = latest(activities.iter().map(|row| &row.current_finish));
    let moved = |days: Option<i32>| days.is_some_and(|days| days != 0);
    Reply::json(&Comparison {
        schedule_id,
        source,
        activity_count: activities.len(),
        deviating_count: activities
            .iter()
            .filter(|row| moved(row.start_deviation_days) || moved(row.finish_deviation_days))
            .count(),
        max_finish_deviation_days: activities
            .iter()
            .map(|row| row.finish_deviation_days.unwrap_or(0).abs())
            .max()
            .unwrap_or(0),
        project_finish_deviation_days: deviation(source_finish.as_deref(), current_finish.as_deref())?,
        source_finish,
        current_finish,
        activities,
    })
}

#[derive(FromRow)]
struct Loaded {
    wbs_code: String,
    activity_type: String,
    start_date: String,
    end_date: String,
    resources: Stored<Option<Vec<Value>>>,
    boq_position_ids: Stored<Option<Vec<Value>>>,
}

#[derive(Serialize)]
struct Phase {
    phase: String,
    activity_count: i64,
    labor_cost: String,
    total_cost: String,
    start_date: Option<String>,
    end_date: Option<String>,
}

#[derive(Serialize)]
struct Phases {
    phases: Vec<Phase>,
    currency: String,
}

#[derive(Default)]
struct Sum {
    activities: i64,
    labor: f64,
    total: f64,
    start: String,
    end: String,
}

/// `_str_to_float` of a stored value.
fn amount(value: Option<&Value>) -> Result<f64, Stop> {
    match value {
        Some(Value::String(text)) => number(text),
        Some(Value::Number(number)) => Ok(number.as_f64().unwrap_or(0.0)),
        Some(Value::Bool(set)) => Ok(f64::from(u8::from(*set))),
        _ => Ok(0.0),
    }
}

fn labor(resources: &[Value]) -> Result<f64, Stop> {
    let mut sum = 0.0;
    for resource in resources.iter().filter(|resource| resource.get("type").and_then(Value::as_str) == Some("labor")) {
        let total = resource.get("total_cost");
        let given = match total {
            None | Some(Value::Null | Value::Bool(false)) => false,
            Some(Value::String(text)) => !text.is_empty(),
            Some(Value::Number(number)) => number.as_f64() != Some(0.0),
            Some(_) => true,
        };
        sum += if given { amount(total)? } else { amount(resource.get("units"))? * amount(resource.get("rate"))? };
    }
    Ok(sum)
}

/// The position a stored link names, if Python reads it as an id.
fn position(link: &Value) -> Result<Option<&str>, Stop> {
    let Some(text) = link.as_str() else { return Err(Stop::Forward("a link of another shape")) };
    if is_id(text) {
        return Ok(Some(text));
    }
    let hex = text.chars().filter(char::is_ascii_hexdigit).count();
    if hex >= 32 { Err(Stop::Forward("an id in another form")) } else { Ok(None) }
}

/// `round(value, 2)` through `Decimal`.
fn cents(value: f64) -> Result<String, Stop> {
    let rounded: f64 = format!("{value:.2}").parse().map_err(|_| Stop::Forward("a sum that does not round"))?;
    Ok(format!("{:?}", num::sure(rounded)?))
}

pub async fn labor_cost_by_phase(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let currency: Option<Option<String>> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    room::big().await?;
    let rows: Vec<Loaded> = sqlx::query_as(
        "SELECT a.wbs_code, a.activity_type, a.start_date, a.end_date, a.resources::text AS resources, \
         a.boq_position_ids::text AS boq_position_ids FROM oe_schedule_activity a \
         JOIN oe_schedule_schedule s ON a.schedule_id = s.id WHERE s.project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut linked = HashSet::new();
    for link in rows.iter().filter_map(|row| row.boq_position_ids.0.as_ref()).flatten() {
        linked.extend(position(link)?);
    }
    let mut totals = HashMap::new();
    if !linked.is_empty() {
        let ids: Vec<&str> = linked.into_iter().collect();
        let found: Vec<(String, Option<String>)> =
            sqlx::query_as("SELECT id, total::text FROM oe_boq_position WHERE id = ANY($1)")
                .bind(ids)
                .fetch_all(&ctx.pool)
                .await
                .map_err(failed)?;
        for (id, total) in found {
            totals.insert(id, number(total.as_deref().unwrap_or_default())?);
        }
    }
    let mut phases: BTreeMap<String, Sum> = BTreeMap::new();
    for row in &rows {
        let phase = match py_strip(&row.wbs_code) {
            "" => match py_strip(&row.activity_type) {
                "" => "task",
                kind => kind,
            },
            code => code.split('.').next().unwrap_or_default(),
        };
        let labor = labor(row.resources.0.as_deref().unwrap_or_default())?;
        let mut links = 0.0;
        for link in row.boq_position_ids.0.iter().flatten() {
            links += position(link)?.and_then(|id| totals.get(id)).copied().unwrap_or(0.0);
        }
        let sum = phases.entry(phase.to_owned()).or_default();
        sum.activities += 1;
        sum.labor += labor;
        sum.total = sum.total + labor + links;
        if !row.start_date.is_empty() && (sum.start.is_empty() || row.start_date < sum.start) {
            sum.start.clone_from(&row.start_date);
        }
        if row.end_date > sum.end {
            sum.end.clone_from(&row.end_date);
        }
    }
    let mut rows: Vec<(String, Sum)> = phases.into_iter().collect();
    rows.sort_by(|a, b| a.1.start.cmp(&b.1.start));
    let known = |text: String| (!text.is_empty()).then_some(text);
    let phases = rows
        .into_iter()
        .map(|(phase, sum)| {
            Ok(Phase {
                phase,
                activity_count: sum.activities,
                labor_cost: cents(sum.labor)?,
                total_cost: cents(sum.total)?,
                start_date: known(sum.start),
                end_date: known(sum.end),
            })
        })
        .collect::<Result<_, Stop>>()?;
    Reply::json(&Phases { phases, currency: currency.flatten().unwrap_or_default() })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days_apart() {
        assert_eq!(deviation(Some("2026-03-02T08:00"), Some("2026-03-05")).unwrap(), Some(3));
        assert_eq!(deviation(Some("2026-02-30"), Some("2026-03-05")).unwrap(), None);
        assert_eq!(deviation(None, Some("2026-03-05")).unwrap(), None);
        assert!(deviation(Some("20260302"), None).is_err());
    }

    #[test]
    fn labor_by_total_or_rate() {
        let all = [
            json!({"type": "labor", "total_cost": "12.5", "units": 9}),
            json!({"type": "labor", "total_cost": 0, "units": "2", "rate": 3.5}),
            json!({"type": "material", "total_cost": 100}),
            json!("labor"),
        ];
        assert!((labor(&all).unwrap() - 19.5).abs() < 1e-9);
        assert_eq!(cents(1.005).unwrap(), "1.0");
    }
}

// ── Plan against actual ──────────────────────────────────────────────────────

/// `TOLERANCE_PCT`: how far off the plan an activity may be and still be on track.
const TOLERANCE: f64 = 5.0;

#[derive(FromRow)]
struct Planned {
    id: Id,
    name: String,
    wbs_code: String,
    start_date: String,
    end_date: String,
    actual_start: Option<String>,
    actual_end: Option<String>,
    progress_pct: Option<String>,
    total_float: Option<i32>,
    is_critical: bool,
}

#[derive(Serialize)]
struct Against {
    id: Id,
    name: String,
    wbs_code: String,
    planned_start: String,
    planned_end: String,
    actual_start: Option<String>,
    actual_end: Option<String>,
    planned_pct: f64,
    actual_pct: f64,
    variance_pct: f64,
    state: &'static str,
    critical: bool,
    total_float: Option<i32>,
    element_ids: [&'static str; 0],
}

#[derive(Serialize)]
struct PlanActual<'a> {
    schedule_id: &'a str,
    as_of_date: &'a str,
    model_version_id: Option<&'a str>,
    has_cpm: bool,
    activities: Vec<Against>,
}

/// `_parse_iso`: the day a text begins with. Python also reads week and unseparated dates, so what
/// is not plainly a day goes there.
fn begins(value: Option<&str>) -> Result<Option<Date>, Stop> {
    match value {
        None | Some("") => Ok(None),
        Some(text) => text.get(..10).and_then(day).map(Some).ok_or(Stop::Forward("a date Python reads")),
    }
}

/// `float(value or 0)`, for the texts both read alike.
fn share(value: Option<&str>) -> Result<f64, Stop> {
    let text = value.unwrap_or_default();
    if text.is_empty() {
        return Ok(0.0);
    }
    let simple = text.bytes().all(|b| b.is_ascii_digit() || b == b'.' || b == b'-');
    simple.then(|| text.parse().ok()).flatten().ok_or(Stop::Forward("a progress Python reads"))
}

fn planned_share(start: Option<Date>, end: Option<Date>, as_of: Date) -> f64 {
    match (start, end) {
        (Some(start), Some(end)) if end >= start => {
            if as_of < start {
                0.0
            } else if as_of >= end {
                100.0
            } else {
                let days = |to: Date| f64::from(to.to_julian_day() - start.to_julian_day() + 1);
                days(as_of) / days(end) * 100.0
            }
        }
        _ if end.is_some_and(|end| as_of >= end) => 100.0,
        _ => 0.0,
    }
}

/// `round(value, 2)`.
fn two_places(value: f64) -> Result<f64, Stop> {
    let rounded: f64 = format!("{value:.2}").parse().map_err(|_| Stop::Forward("a share that is no number"))?;
    if rounded == 0.0 || oe_core::stored::plain(rounded) {
        Ok(rounded)
    } else {
        Err(Stop::Forward("a number Python writes otherwise"))
    }
}

pub async fn plan_actual(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    // Python refuses a day it cannot read before it looks for the schedule.
    if ctx.query("as_of_date").is_some_and(|asked| day(asked).is_none()) {
        return Err(Stop::Forward("today, a model or a day Python words"));
    }
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_schedule_schedule WHERE id = $1")
        .bind(schedule)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    projects::check(&ctx.pool, &project.ok_or(GONE)?, &user, Rule::Shared).await?;
    // Without a day Python takes the day of its own clock and zone.
    let asked = ctx.query("as_of_date").unwrap_or_default();
    let (Some(target), None) = (day(asked), ctx.query("model_version_id")) else {
        return Err(Stop::Forward("today, a model or a day Python words"));
    };
    let linked: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_schedule_eac_link l JOIN oe_schedule_activity a ON a.id = l.task_id \
          WHERE a.schedule_id = $1 AND l.mode <> 'excluded')",
    )
    .bind(schedule)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    if linked {
        return Err(Stop::Forward("model elements are resolved by Python"));
    }
    let rows: Vec<Planned> = sqlx::query_as(
        "SELECT id, name, wbs_code, start_date, end_date, actual_start, actual_end, progress_pct, total_float, \
         is_critical FROM oe_schedule_activity WHERE schedule_id = $1 ORDER BY sort_order, wbs_code",
    )
    .bind(schedule)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = rows.iter().map(|row| row.id.0.as_str()).collect();
    // Per activity the newest day up to the target and what was reported on it, one value only when
    // the reports of that day agree. An activity with reports but none that early counts as zero.
    type Reported = (String, Option<f64>, Option<f64>);
    let reported: HashMap<String, (Option<f64>, Option<f64>)> = sqlx::query_as::<_, Reported>(
        "WITH e AS (SELECT task_id, (recorded_at AT TIME ZONE 'UTC')::date AS day, progress_percent::float8 AS share \
           FROM oe_schedule_progress_entry WHERE task_id = ANY($1)) \
         SELECT t.task_id, min(e.share), max(e.share) FROM (SELECT task_id, max(day) FILTER (WHERE day <= $2::date) \
           AS newest FROM e GROUP BY task_id) t LEFT JOIN e ON e.task_id = t.task_id AND e.day = t.newest \
         GROUP BY t.task_id",
    )
    .bind(&ids)
    .bind(asked)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?
    .into_iter()
    .map(|(task, least, most)| (task, (least, most)))
    .collect();
    let has_cpm = rows.iter().any(|row| row.total_float.is_some());
    let mut activities = Vec::with_capacity(rows.len());
    for row in rows {
        let (start, end) = (begins(Some(&row.start_date))?, begins(Some(&row.end_date))?);
        let stored = share(row.progress_pct.as_deref())?;
        let began = begins(row.actual_start.as_deref())?;
        let ended = begins(row.actual_end.as_deref())?;
        let planned = planned_share(start, end, target);
        let actual = match reported.get(&row.id.0) {
            Some((least, most)) if least == most => most.unwrap_or(0.0),
            Some(_) => return Err(Stop::Forward("two reports of one day, of which Python takes the first it gets")),
            None if ended.is_some_and(|ended| target >= ended) && stored >= 100.0 => 100.0,
            None if began.is_some_and(|began| target < began) => 0.0,
            None if ended.is_some_and(|ended| target < ended) && stored >= 100.0 => 0.0,
            None => stored,
        };
        let variance = actual - planned;
        let state = if planned <= 0.0 && actual <= 0.0 {
            "not_started"
        } else if variance <= -TOLERANCE {
            "late"
        } else if variance >= TOLERANCE {
            "ahead"
        } else {
            "on_track"
        };
        activities.push(Against {
            id: row.id,
            name: row.name,
            wbs_code: row.wbs_code,
            planned_start: row.start_date,
            planned_end: row.end_date,
            actual_start: row.actual_start,
            actual_end: row.actual_end,
            planned_pct: two_places(planned)?,
            actual_pct: two_places(actual)?,
            variance_pct: two_places(variance)?,
            state,
            critical: row.is_critical,
            total_float: row.total_float,
            element_ids: [],
        });
    }
    Reply::json(&PlanActual { schedule_id: schedule, as_of_date: asked, model_version_id: None, has_cpm, activities })
}
