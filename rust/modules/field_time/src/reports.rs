//! Two reports of one project: the clock rules over a day, and the working-time record.

use std::collections::{BTreeSet, HashMap};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, moment,
    num::{Num, Plain},
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use sqlx::FromRow;

const TEXTS: &str = "core/validation/messages";

#[derive(FromRow)]
struct Stamp {
    id: String,
    worker: String,
    name: String,
    kind: String,
    approval: Option<String>,
    metres: f64,
    clock: String,
    stamped: String,
    at: i64,
    /// Open longer than a shift may be.
    stale: bool,
}

/// The newest first: the day itself and the sixteen hours after it, where its shifts may end.
const DAY_EVENTS: &str = "\
    SELECT e.id, e.resource_id AS worker, COALESCE(NULLIF(r.name, ''), e.resource_id) AS name, e.kind, \
           e.approval_status AS approval, COALESCE(e.distance_m, 0)::float8 AS metres, \
           to_char(e.occurred_at AT TIME ZONE 'UTC', 'HH24:MI') AS clock, \
           to_char(e.occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS stamped, \
           (extract(epoch FROM e.occurred_at) * 1000000)::bigint AS at, \
           now() - e.occurred_at > interval '16 hours' AS stale \
      FROM oe_field_time_clock_event e LEFT JOIN oe_resources_resource r ON r.id = e.resource_id \
     WHERE e.project_id = $1 AND e.occurred_at >= ($2::date)::timestamp AT TIME ZONE 'UTC' \
       AND e.occurred_at < (($2::date + 1)::timestamp + interval '16 hours') AT TIME ZONE 'UTC' \
     ORDER BY e.occurred_at DESC LIMIT 20000";

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    rule_name: &'static str,
    severity: &'static str,
    category: &'static str,
    passed: bool,
    message: String,
    element_ref: String,
    suggestion: String,
}

/// Where each clock-in without a clock-out stands, by worker and time: the ones that are forgotten.
fn forgotten(events: &[Stamp]) -> Vec<&Stamp> {
    let mut ordered: Vec<&Stamp> = events.iter().rev().collect();
    // Stable: by worker, and at one instant a clock-in before a clock-out.
    ordered.sort_by(|a, b| (&a.worker, a.at, a.kind != "in").cmp(&(&b.worker, b.at, b.kind != "in")));
    let mut shifts: Vec<(&Stamp, bool)> = Vec::new();
    let mut open: Option<usize> = None;
    for event in ordered {
        if open.is_some_and(|shift| shifts[shift].0.worker != event.worker) {
            open = None;
        }
        if event.kind == "in" {
            open = Some(shifts.len());
            shifts.push((event, false));
        } else if let Some(shift) = open.take() {
            shifts[shift].1 = true;
        }
    }
    let superseded = |at: usize| shifts.get(at + 1).is_some_and(|next| next.0.worker == shifts[at].0.worker);
    shifts
        .iter()
        .enumerate()
        .filter(|(at, (begun, closed))| !closed && (superseded(*at) || begun.stale))
        .map(|(_, (begun, _))| *begun)
        .collect()
}

pub(crate) async fn clock_validation(ctx: Ctx, _: Principal) -> Outcome {
    ask::required(ask::day(&ctx, "date")?)?;
    let day = ask::required(ctx.query("date"))?;
    let project = ctx.project()?;
    ctx.state.runs_as_shipped("field_time")?;
    let events: Vec<Stamp> =
        sqlx::query_as(DAY_EVENTS).bind(project).bind(day).fetch_all(&ctx.pool).await.map_err(failed)?;
    let texts = ctx.texts(TEXTS)?;
    let names: HashMap<&str, &str> = events.iter().map(|e| (e.worker.as_str(), e.name.as_str())).collect();
    let name = |worker: &str| names.get(worker).copied().unwrap_or_default();
    let mut results = Vec::new();
    for event in events.iter().filter(|e| matches!(e.approval.as_deref(), Some("pending" | "rejected"))) {
        let distance = format!("{:.0}", event.metres);
        let values = [("worker", name(&event.worker)), ("time", event.clock.as_str()), ("distance", &distance)];
        results.push(Finding {
            rule_id: "field_time.clock_outside_unapproved",
            rule_name: "Field Time Clock Outside Fence Approved",
            severity: "error",
            category: "compliance",
            passed: false,
            message: texts.say("field_time.clock_outside_unapproved.fail", &values)?,
            element_ref: event.id.clone(),
            suggestion: texts.say("field_time.clock_outside_unapproved.suggestion", &[])?,
        });
    }
    // Python also has a rule for overlapping shifts. Shifts paired in order of time cannot overlap.
    let errors = results.len();
    for begun in forgotten(&events) {
        let values = [("worker", name(&begun.worker)), ("time", begun.stamped.as_str())];
        results.push(Finding {
            rule_id: "field_time.clock_missing_clock_out",
            rule_name: "Field Time Clock Missing Clock-Out",
            severity: "warning",
            category: "completeness",
            passed: false,
            message: texts.say("field_time.clock_missing_clock_out.fail", &values)?,
            element_ref: begun.id.clone(),
            suggestion: texts.say("field_time.clock_missing_clock_out.suggestion", &[])?,
        });
    }
    let status = match (results.len(), errors) {
        (0, _) => "skipped",
        (_, 0) => "warnings",
        _ => "errors",
    };
    Reply::json(&serde_json::json!({
        "status": status,
        // Only failures are told, so nothing passed.
        "score": (!results.is_empty()).then_some(0.0_f64),
        "counts": {
            "total": results.len(),
            "passed": 0,
            "errors": errors,
            "warnings": results.len() - errors,
            "infos": 0,
            "engine_errors": 0,
        },
        "results": results,
    }))
}

#[derive(FromRow)]
struct DayRow {
    date: String,
    resource_id: String,
    worker: String,
    employer_kind: String,
    employer_id: Option<String>,
    employer: String,
    started_at: Option<String>,
    ended_at: Option<String>,
    break_minutes: i64,
    duration_hours: String,
    segments: i64,
    segments_without_times: i64,
    reference_list: Vec<String>,
    status: String,
    recorded_at: Option<String>,
    days_taken: i32,
    late: bool,
    deadline: String,
    retain_until: String,
    within_retention: bool,
    total: String,
}

#[derive(Serialize)]
struct WorkerDay {
    date: String,
    resource_id: Id,
    worker: String,
    employer_kind: String,
    employer_subcontractor_id: Option<Id>,
    employer: String,
    started_at: Option<String>,
    ended_at: Option<String>,
    break_minutes: i64,
    duration_hours: String,
    segments: i64,
    segments_without_times: i64,
    references: Vec<String>,
    status: String,
    recorded_at: Option<String>,
    days_taken: Option<i32>,
    late: bool,
    deadline: Option<String>,
    retain_until: Option<String>,
    within_retention: bool,
}

/// One row per day, worker and employer. The deadline is seven days after the day worked and the
/// record is kept two years from it, the one regime Python ships.
const WORKER_DAYS: &str = concat!(
    "WITH g AS (SELECT s.date AS day, l.resource_id, ",
    "CASE WHEN lower(btrim(l.employer_kind)) IN ('own', 'subcontractor') ",
    "THEN lower(btrim(l.employer_kind)) ELSE '' END AS kind, ",
    "COALESCE(l.employer_subcontractor_id, '') AS employer_id, ",
    "min(l.started_at) AS started, max(l.ended_at) AS ended, ",
    "sum(greatest(COALESCE(l.break_minutes, 0), 0))::bigint AS pause, sum(l.hours) AS hours, ",
    "count(*) AS segments, count(*) FILTER (WHERE l.started_at IS NULL OR l.ended_at IS NULL) AS untimed, ",
    "COALESCE(array_agg(DISTINCT btrim(s.reference) COLLATE \"C\" ORDER BY btrim(s.reference) COLLATE \"C\") ",
    "FILTER (WHERE btrim(s.reference) <> ''), '{}') AS refs, ",
    "CASE WHEN count(DISTINCT s.status) = 1 THEN min(s.status) ELSE 'mixed' END AS status, ",
    "max(s.created_at) AS recorded ",
    "FROM oe_field_time_timesheet s JOIN oe_field_time_line l ON l.timesheet_id = s.id ",
    "WHERE s.project_id = $1 AND s.date >= $2::date AND s.date <= $3::date ",
    "AND s.status <> 'reversed' AND s.reverses_id IS NULL AND l.resource_id IS NOT NULL ",
    "GROUP BY 1, 2, 3, 4) ",
    "SELECT g.day::text AS date, g.resource_id, COALESCE(NULLIF(r.name, ''), g.resource_id) AS worker, ",
    "g.kind AS employer_kind, NULLIF(g.employer_id, '') AS employer_id, ",
    "CASE WHEN g.employer_id = '' THEN '' ",
    "ELSE COALESCE(NULLIF(c.legal_name, ''), g.employer_id) END AS employer, ",
    moment!("g.started"),
    " AS started_at, ",
    moment!("g.ended"),
    " AS ended_at, g.pause AS break_minutes, g.hours::text AS duration_hours, g.segments, ",
    "g.untimed AS segments_without_times, g.refs AS reference_list, g.status, ",
    moment!("g.recorded"),
    " AS recorded_at, (g.recorded AT TIME ZONE 'UTC')::date - g.day AS days_taken, ",
    "(g.recorded AT TIME ZONE 'UTC')::date > g.day + 7 AS late, (g.day + 7)::text AS deadline, ",
    "((g.day + 7) + interval '2 years')::date::text AS retain_until, ",
    "(now() AT TIME ZONE 'UTC')::date <= ((g.day + 7) + interval '2 years')::date AS within_retention, ",
    "sum(g.hours) OVER ()::text AS total ",
    "FROM g LEFT JOIN oe_resources_resource r ON r.id = g.resource_id ",
    "LEFT JOIN oe_subcontractors_subcontractor c ON c.id = g.employer_id ",
    "ORDER BY g.day, g.resource_id COLLATE \"C\", g.kind COLLATE \"C\", g.employer_id COLLATE \"C\""
);

/// The sheets that a correction took out, and whether a counted one is under the German regime.
const PERIOD: &str = "\
    SELECT count(*) FILTER (WHERE status = 'reversed' OR reverses_id IS NOT NULL), \
           COALESCE(bool_or(lower(btrim(working_time_regime)) = 'milog') \
                    FILTER (WHERE status <> 'reversed' AND reverses_id IS NULL), false), \
           to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"') \
      FROM oe_field_time_timesheet WHERE project_id = $1 AND date >= $2::date AND date <= $3::date";

pub(crate) async fn working_time(ctx: Ctx, _: Principal) -> Outcome {
    ask::required(ask::day(&ctx, "date_from")?)?;
    ask::required(ask::day(&ctx, "date_to")?)?;
    let from = ask::required(ctx.query("date_from"))?;
    let to = ask::required(ctx.query("date_to"))?;
    let asked = ctx.query("regime").is_some_and(|code| py_strip(code).eq_ignore_ascii_case("milog"));
    let project = ctx.project()?;
    let (excluded, stored, generated_at): (i64, bool, String) =
        sqlx::query_as(PERIOD).bind(project).bind(from).bind(to).fetch_one(&ctx.pool).await.map_err(failed)?;
    let regime = asked || stored;
    let rows: Vec<DayRow> =
        sqlx::query_as(WORKER_DAYS).bind(project).bind(from).bind(to).fetch_all(&ctx.pool).await.map_err(failed)?;
    // Half to even, as `quantize` of Python rounds.
    let total = match rows.first() {
        Some(row) => Num::read(&row.total)?.ok_or(Stop::Forward("hours that are no number"))?,
        None => Num::ZERO,
    };
    let total_hours = Plain(total.round_even(2)?).to_string();
    let workers: BTreeSet<&str> = rows.iter().map(|row| row.resource_id.as_str()).collect();
    let workers = workers.len();
    let late_days = rows.iter().filter(|row| regime && row.late).count();
    let days_missing_times = rows.iter().filter(|row| row.segments_without_times > 0).count();
    let days: Vec<WorkerDay> = rows
        .into_iter()
        .map(|row| WorkerDay {
            date: row.date,
            resource_id: Id(row.resource_id),
            worker: row.worker,
            employer_kind: row.employer_kind,
            employer_subcontractor_id: row.employer_id.map(Id),
            employer: row.employer,
            started_at: row.started_at,
            ended_at: row.ended_at,
            break_minutes: row.break_minutes,
            duration_hours: row.duration_hours,
            segments: row.segments,
            segments_without_times: row.segments_without_times,
            references: row.reference_list,
            status: row.status,
            recorded_at: row.recorded_at,
            days_taken: regime.then_some(row.days_taken),
            late: regime && row.late,
            deadline: regime.then_some(row.deadline),
            retain_until: regime.then_some(row.retain_until),
            within_retention: !regime || row.within_retention,
        })
        .collect();
    Reply::json(&serde_json::json!({
        "project_id": project,
        "date_from": from,
        "date_to": to,
        "regime": regime.then_some("milog"),
        "provision": if regime { "MiLoG § 17 (1)" } else { "" },
        "generated_at": generated_at.replace(".000000Z", "Z"),
        "days": days,
        "workers": workers,
        "total_hours": total_hours,
        "late_days": late_days,
        "days_missing_times": days_missing_times,
        "excluded_corrections": excluded,
    }))
}
