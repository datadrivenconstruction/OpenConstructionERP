//! The checks of one delay analysis: `schedule_advanced/validators.py`.

use std::collections::HashMap;

use oe_core::{Ctx, Outcome, Principal, Reply, Rule, Stop, cpm, projects, stored::failed, text};
use serde::Serialize;
use serde_json::{Map, Value};
use time::{Date, Duration, Weekday};

use crate::{critical::day, write::missing};

/// An activity, its duration, start and finish.
type Bar = (String, Option<i32>, Option<String>, Option<String>);

#[derive(Serialize)]
struct Details<'a> {
    message_key: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    analysis: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    event: Option<&'a str>,
}

#[derive(Serialize)]
struct Judged<'a> {
    rule_id: String,
    passed: bool,
    severity: &'static str,
    message: String,
    element_ref: &'a str,
    details: Details<'a>,
}

#[derive(Serialize)]
struct Report<'a> {
    results: Vec<Judged<'a>>,
    failed: usize,
}

struct Seen {
    id: String,
    code: String,
    outside: Option<bool>,
    cycle: Option<bool>,
}

type Stored = (String, String, String, String, Option<i32>, Option<i32>);
/// Event, mode, host, added days, inserted activities and rewires as stored.
type Fragment = (String, String, String, i32, String, String);

const ODD: Stop = Stop::Forward("a fragnet of another shape");

fn list(stored: &str) -> Result<Vec<Value>, Stop> {
    match serde_json::from_str(stored).map_err(|_| ODD)? {
        Value::Array(rows) => Ok(rows),
        Value::Null => Ok(Vec::new()),
        _ => Err(ODD),
    }
}

fn string<'a>(fields: &'a Map<String, Value>, key: &str) -> Result<&'a str, Stop> {
    fields.get(key).and_then(Value::as_str).ok_or(ODD)
}

fn whole(value: Option<&Value>) -> Result<i64, Stop> {
    value.map_or(Ok(0), |value| value.as_i64().ok_or(ODD))
}

fn link(value: Option<&Value>) -> Result<cpm::Link, Stop> {
    value.map_or(Ok(cpm::Link::read("FS")), |value| value.as_str().map(cpm::Link::read).ok_or(ODD))
}

/// `_activity_from_dict`.
fn inserted(value: &Value) -> Result<cpm::Activity, Stop> {
    let fields = value.as_object().ok_or(ODD)?;
    let mut after = Vec::new();
    match fields.get("predecessors") {
        None => {}
        Some(Value::Array(rows)) => {
            for row in rows {
                let Some([from, kind, lag, ..]) = row.as_array().map(Vec::as_slice) else { return Err(ODD) };
                after.push((from.as_str().ok_or(ODD)?.to_owned(), link(Some(kind))?, lag.as_i64().ok_or(ODD)?));
            }
        }
        Some(_) => return Err(ODD),
    }
    if fields.get("required_resources").is_some_and(|held| !held.is_object()) {
        return Err(ODD);
    }
    let duration = whole(fields.get("duration"))?.max(0);
    Ok(cpm::Activity { id: string(fields, "id")?.to_owned(), duration, after })
}

/// `apply_fragnets` for one event, and whether the network then has a circle.
fn closes_a_circle(base: &[cpm::Activity], fragments: &[&Fragment]) -> Result<bool, Stop> {
    let mut acts = base.to_vec();
    let mut places: HashMap<String, usize> =
        acts.iter().enumerate().map(|(at, activity)| (activity.id.clone(), at)).collect();
    for (_, mode, host, added, new, rewires) in fragments.iter().copied() {
        let rewires = list(rewires)?;
        let new = list(new)?;
        if mode == "lengthen_activity" || mode == "suspend_resume" {
            if let Some(&at) = places.get(host).filter(|_| !host.is_empty()) {
                let longer = acts[at].duration.checked_add(i64::from(*added)).ok_or(ODD)?;
                acts[at].duration = longer.max(0);
            }
            continue;
        }
        for value in &new {
            let activity = inserted(value)?;
            match places.get(&activity.id) {
                Some(&at) => acts[at] = activity,
                None => {
                    places.insert(activity.id.clone(), acts.len());
                    acts.push(activity);
                }
            }
        }
        for rewire in &rewires {
            let Some(fields) = rewire.as_object() else { continue };
            if !fields.contains_key("successor_id") || !fields.contains_key("pred_id") {
                continue;
            }
            let (successor, pred) = (string(fields, "successor_id")?, string(fields, "pred_id")?);
            let kind = link(fields.get("dep_type"))?;
            let lag = whole(fields.get("lag"))?;
            let Some(&at) = places.get(successor) else { continue };
            if fields.get("op").is_some_and(|op| op.as_str() == Some("add")) {
                // A repeated link changes no circle, so it need not be told apart here.
                acts[at].after.push((pred.to_owned(), kind, lag));
            } else if !host.is_empty() {
                for held in acts[at].after.iter_mut().filter(|held| held.0 == *host) {
                    held.0 = pred.to_owned();
                }
            }
        }
    }
    let network = cpm::Network::new(&acts).ok_or(ODD)?;
    Ok(network.cycle().is_some())
}

/// `workday_index`: Monday to Friday days from `start` up to, not including, `end`.
fn workdays(start: Date, end: Date) -> i64 {
    if end <= start {
        return 0;
    }
    let days = (end - start).whole_days();
    let rest = (0..days % 7)
        .filter_map(|over| start.checked_add(Duration::days(days / 7 * 7 + over)))
        .filter(|day| !matches!(day.weekday(), Weekday::Saturday | Weekday::Sunday))
        .count();
    days / 7 * 5 + i64::try_from(rest).unwrap_or(0)
}

fn judged<'a>(
    rule: &str,
    severity: &'static str,
    passed: bool,
    finding: String,
    element_ref: &'a str,
    analysis: Option<&'a str>,
    event: Option<&'a str>,
) -> Judged<'a> {
    Judged {
        rule_id: format!("delay_analysis.{rule}"),
        passed,
        severity,
        message: if passed { "OK".to_owned() } else { finding },
        element_ref,
        details: Details { message_key: format!("schedule.delay.rules.{rule}"), analysis, event },
    }
}

pub async fn validate(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("analysis_id")?;
    let analysis: Option<(String, Option<String>, String, Option<String>)> = sqlx::query_as(
        "SELECT project_id, schedule_id, name, as_planned_baseline_id \
         FROM oe_schedule_advanced_delay_analysis WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let (project, schedule, name, baseline) = analysis.ok_or_else(|| missing("Delay analysis not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    ctx.state.runs_as_shipped("schedule_delay")?;

    let mut base: Vec<cpm::Activity> = Vec::new();
    let mut start: Option<Date> = None;
    let mut finish: Option<Date> = None;
    if let Some(schedule) = &schedule {
        let rows: Vec<Bar> = sqlx::query_as(
            "SELECT id, duration_days, start_date::text, end_date::text FROM oe_schedule_activity \
             WHERE schedule_id = $1",
        )
        .bind(schedule)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        let links: Vec<(String, String, Option<String>, Option<i32>)> = sqlx::query_as(
            "SELECT predecessor_id, successor_id, relationship_type, lag_days FROM oe_schedule_relationship \
             WHERE schedule_id = $1",
        )
        .bind(schedule)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        if rows.iter().any(|row| !text::is_id(&row.0)) {
            return Err(Stop::Forward("an activity id in another spelling"));
        }
        let mut leading: HashMap<&str, Vec<(String, cpm::Link, i64)>> = HashMap::new();
        for (from, to, code, lag) in &links {
            let code = code.as_deref().filter(|code| !code.is_empty()).unwrap_or("FS");
            let link = (from.clone(), cpm::Link::read(code), i64::from(lag.unwrap_or(0)));
            leading.entry(to).or_default().push(link);
        }
        for (id, duration, starts, ends) in &rows {
            if let Some(found) = starts.as_deref().map(day).transpose()?.flatten() {
                start = Some(start.map_or(found, |held| held.min(found)));
            }
            if let Some(found) = ends.as_deref().map(day).transpose()?.flatten() {
                finish = Some(finish.map_or(found, |held| held.max(found)));
            }
            base.push(cpm::Activity {
                id: id.clone(),
                duration: i64::from(duration.unwrap_or(0)),
                after: leading.remove(id.as_str()).unwrap_or_default(),
            });
        }
    }
    let last = start.zip(finish).map(|(start, finish)| workdays(start, finish));

    let has_baseline = if baseline.is_some() {
        true
    } else {
        // Python reads every snapshot it counts, and fails on one that is a number.
        let kinds: Vec<Option<String>> = sqlx::query_scalar(
            "SELECT jsonb_typeof(COALESCE(NULLIF(b.snapshot::jsonb -> 'tasks', 'null'::jsonb), '[]'::jsonb)) \
             FROM oe_schedule_advanced_baseline b \
             JOIN oe_schedule_advanced_master_schedule m ON m.id = b.master_schedule_id \
             WHERE m.project_id = $1 AND b.captured_at IS NOT NULL",
        )
        .bind(&project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        if kinds.iter().flatten().any(|kind| kind == "number" || kind == "boolean") {
            return Err(Stop::Forward("a snapshot of another shape"));
        }
        !kinds.is_empty()
    };

    let events: Vec<Stored> = sqlx::query_as(
        "SELECT id, code, title, insert_at_activity_ref, start_workday, end_workday \
         FROM oe_schedule_advanced_delay_event WHERE analysis_id = $1 ORDER BY created_at",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let fragments: Vec<Fragment> = sqlx::query_as(
        "SELECT f.delay_event_id, f.insert_mode, f.insert_at_activity_ref, f.added_duration_days, \
         COALESCE(f.fragnet_activities::text, 'null'), COALESCE(f.rewires::text, 'null') \
         FROM oe_schedule_advanced_fragnet f \
         JOIN oe_schedule_advanced_delay_event e ON e.id = f.delay_event_id \
         WHERE e.analysis_id = $1 ORDER BY f.created_at",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;

    let mut seen = Vec::with_capacity(events.len());
    for (event, code, title, _, lo, hi) in events {
        let dated = lo.is_some() || hi.is_some();
        let outside =
            last.filter(|_| dated).map(|last| lo.is_some_and(|lo| lo < 0) || hi.is_some_and(|hi| i64::from(hi) > last));
        let own: Vec<&Fragment> = fragments.iter().filter(|fragment| fragment.0 == event).collect();
        let cycle = if base.is_empty() || own.is_empty() { None } else { Some(closes_a_circle(&base, &own)?) };
        let code = if code.is_empty() { title } else { code };
        seen.push(Seen { id: event, code, outside, cycle });
    }

    let analysis_id = id.to_string();
    let mut results = vec![judged(
        "no_baseline",
        "warning",
        has_baseline,
        format!("{name} has no as-planned baseline, so the slip has nothing to be measured against"),
        &analysis_id,
        Some(&name),
        None,
    )];
    for event in &seen {
        let Some(outside) = event.outside else { continue };
        results.push(judged(
            "event_outside_project_dates",
            "warning",
            !outside,
            format!("Event {} is dated outside the project, so it cannot be a cause of delay", event.code),
            &event.id,
            None,
            Some(&event.code),
        ));
    }
    for event in &seen {
        let Some(cycle) = event.cycle else { continue };
        results.push(judged(
            "fragnet_cycle",
            "error",
            !cycle,
            format!("The fragnet of event {} creates a logic loop, so the schedule cannot be calculated", event.code),
            &event.id,
            None,
            Some(&event.code),
        ));
    }
    let failed = results.iter().filter(|result| !result.passed).count();
    Reply::json(&Report { results, failed })
}
