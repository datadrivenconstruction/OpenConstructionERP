//! The critical path of a sent network or of a stored schedule, the movement since a baseline and the
//! windows of a delay analysis. The arithmetic of the passes is [`oe_core::cpm`].

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Outcome, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, list, stripped, whole},
    cpm, new_id,
    num::Num,
    projects,
    stored::failed,
    text,
};
use serde::Serialize;
use serde_json::Value;
use time::{Date, Month};

use crate::{
    patch::BASELINE_OF,
    write::{done, missing, opened},
};

const MOST: i64 = 1_000_000_000;
pub(crate) const SCHEDULE_OF: &str = "SELECT s.project_id FROM oe_schedule_schedule s WHERE s.id = $1";

/// `CPMRequest`
pub struct Sent {
    pub tasks: Vec<cpm::Task>,
    pub links: Vec<(String, String)>,
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let any = usize::MAX;
        let mut tasks = Vec::new();
        for one in fields.get("activities", list(0, any, Fields::of))?.required()? {
            one.get("name", stripped(0, 255))?.or(String::new())?;
            tasks.push(cpm::Task {
                id: one.get("id", stripped(1, 80))?.required()?,
                duration: one.get("duration", whole(0, MOST))?.or(0)?,
                predecessors: one.get("predecessors", list(0, any, stripped(0, any)))?.or(Vec::new())?,
            });
        }
        let mut links = Vec::new();
        for one in fields.get("dependencies", list(0, any, Fields::of))?.optional().unwrap_or_default() {
            let end = |name: &str| -> Result<String, Stop> { one.get(name, stripped(0, any))?.required() };
            links.push((end("predecessor")?, end("successor")?));
        }
        Ok(Self { tasks, links })
    }
}

fn passed(tasks: &[cpm::Task], links: &[(String, String)]) -> Result<Vec<cpm::Float>, Stop> {
    cpm::finish_to_start(tasks, links).ok_or(Stop::Forward("a duration too large to add up"))
}

#[derive(Serialize)]
struct Dated<'a> {
    id: &'a str,
    es: i64,
    ef: i64,
    ls: i64,
    lf: i64,
    total_float: i64,
    free_float: i64,
    is_critical: bool,
    duration: i64,
}

#[derive(Serialize)]
struct Passed<'a> {
    project_finish_workday: i64,
    critical_path_count: usize,
    activities: Vec<Dated<'a>>,
}

pub async fn run(_: Ctx, _: Principal, sent: Sent, change: Change) -> Result<Written, Stop> {
    let found = passed(&sent.tasks, &sent.links)?;
    let dated = found.iter().map(|f| Dated {
        id: &f.id,
        es: f.es,
        ef: f.ef,
        ls: f.ls,
        lf: f.lf,
        total_float: f.total_float,
        free_float: f.free_float,
        is_critical: f.critical,
        duration: f.duration,
    });
    let reply = Reply::json(&Passed {
        project_finish_workday: found.iter().map(|f| f.ef).max().unwrap_or(0),
        critical_path_count: found.iter().filter(|f| f.critical).count(),
        activities: dated.collect(),
    })?;
    Ok(done(change, reply))
}

/// `TIARequest`
pub struct Delayed {
    sent: Sent,
    activity: String,
    days: i64,
}

impl Input for Delayed {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            sent: Sent::read(ctx, fields)?,
            activity: fields.get("impacted_activity_id", stripped(0, usize::MAX))?.required()?,
            days: fields.get("delay_days", whole(0, MOST))?.required()?,
        })
    }
}

#[derive(Serialize)]
struct Impact<'a> {
    original_finish_workday: i64,
    impacted_finish_workday: i64,
    delta_days: i64,
    newly_critical_activity_ids: Vec<&'a str>,
    no_longer_critical_activity_ids: Vec<&'a str>,
}

/// The ids in `these` and not in `those`, in the order of their text.
fn only<'a>(these: &'a [cpm::Float], those: &[cpm::Float]) -> Vec<&'a str> {
    let those: HashSet<&str> = those.iter().filter(|f| f.critical).map(|f| f.id.as_str()).collect();
    let mut found: Vec<&str> =
        these.iter().filter(|f| f.critical && !those.contains(f.id.as_str())).map(|f| f.id.as_str()).collect();
    found.sort_unstable();
    found
}

/// Time impact analysis: the pass once as sent and once with one activity made longer.
pub async fn impact(_: Ctx, _: Principal, asked: Delayed, change: Change) -> Result<Written, Stop> {
    let Delayed { sent, activity, days } = asked;
    let base = passed(&sent.tasks, &sent.links)?;
    let mut longer = sent.tasks;
    longer.iter_mut().filter(|task| task.id == activity).for_each(|task| task.duration += days);
    let after = passed(&longer, &sent.links)?;
    let finish = |found: &[cpm::Float]| found.iter().map(|f| f.ef).max().unwrap_or(0);
    let reply = Reply::json(&Impact {
        original_finish_workday: finish(&base),
        impacted_finish_workday: finish(&after),
        delta_days: finish(&after) - finish(&base),
        newly_critical_activity_ids: only(&after, &base),
        no_longer_critical_activity_ids: only(&base, &after),
    })?;
    Ok(done(change, reply))
}

struct Earning {
    budget: Num,
    percent: Num,
    cost: Num,
    start: i64,
    finish: i64,
}

impl Earning {
    fn read(fields: &Fields) -> Result<Self, Stop> {
        fields.get("id", stripped(1, 80))?.required()?;
        let money = |name: &str| -> Result<Num, Stop> {
            let sent = fields.get(name, amount)?.or(Num::new(0, 0))?;
            // `FiniteDecimal`: below 10 to the 22nd.
            if sent.abs().compare(Num::new(10u128.pow(22), 0))?.is_lt() {
                Ok(sent)
            } else {
                Err(Stop::Forward("an amount that Python refuses"))
            }
        };
        let day = |name: &str| fields.get(name, whole(-MOST, MOST))?.or(0);
        Ok(Self {
            budget: money("budget_at_completion")?,
            percent: money("percent_complete")?,
            cost: money("actual_cost")?,
            start: day("planned_start_workday")?,
            finish: day("planned_finish_workday")?,
        })
    }
}

/// `EVMRequest`
pub struct Valued {
    activities: Vec<Earning>,
    today: i64,
}

impl Input for Valued {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = fields.get("activities", list(0, usize::MAX, Fields::of))?.required()?;
        Ok(Self {
            activities: sent.iter().map(Earning::read).collect::<Result<_, _>>()?,
            today: fields.get("today_workday", whole(0, MOST))?.required()?,
        })
    }
}

#[derive(Serialize)]
struct Figures {
    bac: Num,
    pv: Num,
    ev: Num,
    ac: Num,
    spi: Num,
    cpi: Num,
    eac: Num,
    etc: Num,
    vac: Num,
    sv: Num,
    cv: Num,
}

/// `compute_evm`, in the order of its operations.
fn earned(asked: &Valued) -> Result<Figures, Stop> {
    let (zero, hundred) = (Num::new(0, 0), Num::new(100, 0));
    let whole = |value: i64| {
        let number = Num::new(u128::from(value.unsigned_abs()), 0);
        if value < 0 { zero.minus(number) } else { Ok(number) }
    };
    let (mut bac, mut pv, mut ev, mut ac) = (zero, zero, zero, zero);
    let today = asked.today;
    for one in &asked.activities {
        bac = bac.plus(one.budget)?;
        ac = ac.plus(one.cost)?;
        ev = ev.plus(one.budget.times(one.percent.over(hundred)?)?)?;
        let (start, finish) = (one.start, one.finish);
        let planned = if finish <= start {
            if today >= start { hundred } else { zero }
        } else if today <= start {
            zero
        } else if today >= finish {
            hundred
        } else {
            whole(today - start)?.over(whole(finish - start)?)?.times(hundred)?
        };
        pv = pv.plus(one.budget.times(planned.over(hundred)?)?)?;
    }
    let spi = if pv.compare(zero)?.is_gt() { ev.over(pv)? } else { zero };
    let cpi = if ac.compare(zero)?.is_gt() { ev.over(ac)? } else { zero };
    let left = bac.minus(ev)?;
    let eac = ac.plus(if cpi.compare(zero)?.is_gt() { left.over(cpi)? } else { left })?;
    let cents = |value: Num| value.round_even(2);
    Ok(Figures {
        bac: cents(bac)?,
        pv: cents(pv)?,
        ev: cents(ev)?,
        ac: cents(ac)?,
        spi: spi.round_even(4)?,
        cpi: cpi.round_even(4)?,
        eac: cents(eac)?,
        etc: cents(eac.minus(ac)?)?,
        vac: cents(bac.minus(eac)?)?,
        sv: cents(ev.minus(pv)?)?,
        cv: cents(ev.minus(ac)?)?,
    })
}

pub async fn value(_: Ctx, _: Principal, asked: Valued, change: Change) -> Result<Written, Stop> {
    let reply = Reply::json(&earned(&asked)?)?;
    Ok(done(change, reply))
}

#[derive(sqlx::FromRow)]
struct Planned {
    id: String,
    duration_days: i32,
    early_start: Option<String>,
    early_finish: Option<String>,
    late_start: Option<String>,
    late_finish: Option<String>,
    total_float: Option<i32>,
    free_float: Option<i32>,
    is_critical: bool,
}

#[derive(Serialize)]
struct Computed<'a> {
    schedule_id: &'a str,
    critical_path: Vec<&'a str>,
    project_duration_days: i64,
    num_critical: usize,
    num_activities: usize,
}

fn small(value: i64) -> Result<i32, Stop> {
    i32::try_from(value).map_err(|_| Stop::Forward("a float too large for its column"))
}

/// Forward and backward pass over a stored schedule, kept on its activities.
pub async fn compute(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    opened(&ctx, &user, &mut change, SCHEDULE_OF, schedule, "Schedule not found").await?;
    let rows: Vec<Planned> = sqlx::query_as(
        "SELECT id, duration_days, early_start, early_finish, late_start, late_finish, total_float, free_float, \
         is_critical FROM oe_schedule_activity WHERE schedule_id = $1 FOR UPDATE",
    )
    .bind(schedule)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let links: Vec<(String, String, Option<String>, Option<i32>)> = sqlx::query_as(
        "SELECT predecessor_id, successor_id, relationship_type, lag_days FROM oe_schedule_relationship \
         WHERE schedule_id = $1",
    )
    .bind(schedule)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    if rows.iter().any(|row| !text::is_id(&row.id)) {
        return Err(Stop::Forward("an activity id in another spelling"));
    }
    let mut leading: HashMap<&str, Vec<(String, cpm::Link, i64)>> = HashMap::new();
    for (from, to, code, lag) in &links {
        let link = cpm::Link::read(code.as_deref().unwrap_or("FS"));
        leading.entry(to).or_default().push((from.clone(), link, i64::from(lag.unwrap_or(0))));
    }
    let activities: Vec<cpm::Activity> = rows
        .iter()
        .map(|row| cpm::Activity {
            id: row.id.clone(),
            duration: i64::from(row.duration_days),
            after: leading.remove(row.id.as_str()).unwrap_or_default(),
        })
        .collect();
    let network = cpm::Network::new(&activities).ok_or(Stop::Forward("a lag too large to add up"))?;
    let timings = network.compute().map_err(|_| Stop::Forward("a circle of links, which Python reports"))?;
    let by_id: HashMap<&str, &Planned> = rows.iter().map(|row| (row.id.as_str(), row)).collect();
    for timing in &timings {
        let Some(row) = by_id.get(network.id(timing.at)) else { continue };
        let text = |value: i64| Some(value.to_string());
        let mut update = Update::new("oe_schedule_activity");
        update.set("early_start", &row.early_start, text(timing.early_start));
        update.set("early_finish", &row.early_finish, text(timing.early_finish));
        update.set("late_start", &row.late_start, text(timing.late_start));
        update.set("late_finish", &row.late_finish, text(timing.late_finish));
        update.set("total_float", &row.total_float, Some(small(timing.total_float)?));
        update.set("free_float", &row.free_float, Some(small(timing.free_float)?));
        update.set("is_critical", &row.is_critical, timing.critical);
        update.run(&row.id, change.db()).await?;
    }
    let reply = Reply::json(&Computed {
        schedule_id: schedule,
        critical_path: network.critical_path(&timings).iter().map(|&at| network.id(at)).collect(),
        project_duration_days: timings.iter().map(|t| t.early_finish).fold(0, i64::max),
        num_critical: timings.iter().filter(|t| t.critical).count(),
        num_activities: timings.len(),
    })?;
    Ok(done(change, reply))
}

/// `date.fromisoformat(text[:10])`, or `None` where that fails. The other ISO forms are Python's.
pub(crate) fn day(stored: &str) -> Result<Option<Date>, Stop> {
    let head: String = stored.chars().take(10).collect();
    let bytes = head.as_bytes();
    let dashed = bytes.len() == 10
        && bytes.iter().enumerate().all(|(at, b)| if at == 4 || at == 7 { *b == b'-' } else { b.is_ascii_digit() });
    if !dashed {
        return if bytes.len() >= 4 && bytes[..4].iter().all(u8::is_ascii_digit) {
            Err(Stop::Forward("a date in another ISO form"))
        } else {
            Ok(None)
        };
    }
    let number = |from: usize, to: usize| head[from..to].parse::<u16>().unwrap_or(0);
    let year = i32::from(number(0, 4));
    let month = u8::try_from(number(5, 7)).ok().and_then(|month| Month::try_from(month).ok());
    let date = u8::try_from(number(8, 10)).ok();
    Ok(match (month, date) {
        (Some(month), Some(date)) if year > 0 => Date::from_calendar_date(year, month, date).ok(),
        _ => None,
    })
}

fn iso(day: Date) -> String {
    format!("{:04}-{:02}-{:02}", day.year(), u8::from(day.month()), day.day())
}

/// One task of a baseline or of the schedule sent against it.
pub struct Task {
    key: Option<String>,
    start: Option<Date>,
    finish: Option<Date>,
}

impl Task {
    /// The key is `task_ref or id`; a row without one is skipped by Python.
    fn of(fields: &Fields) -> Result<Self, Stop> {
        let mut key = None;
        for name in ["task_ref", "id"] {
            key = match fields.get(name, Some)?.optional() {
                Some(Value::String(text)) if !text.is_empty() => Some(text::guid(text.clone())?),
                None | Some(Value::String(_) | Value::Bool(false)) => None,
                Some(_) => return Err(Stop::Forward("a task key that is no text")),
            };
            if key.is_some() {
                break;
            }
        }
        let date = |name: &str| -> Result<Option<Date>, Stop> {
            match fields.get(name, Some)?.optional() {
                Some(Value::String(text)) => day(text),
                _ => Ok(None),
            }
        };
        Ok(Self { key, start: date("planned_start")?, finish: date("planned_finish")? })
    }
}

impl Input for Task {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Self::of(fields)
    }
}

/// The tasks of a stored snapshot: a list, or the list under `tasks`.
fn snapshot(stored: &str) -> Result<Vec<Task>, Stop> {
    let odd = Stop::Forward("a snapshot of another shape");
    let value: Value = serde_json::from_str(stored).map_err(|_| Stop::Forward("a snapshot of another shape"))?;
    let rows = match &value {
        Value::Array(rows) => rows.as_slice(),
        Value::Object(fields) => match fields.get("tasks") {
            None | Some(Value::Null) => &[],
            Some(Value::Array(rows)) => rows.as_slice(),
            Some(_) => return Err(odd),
        },
        _ => &[],
    };
    rows.iter().map(|row| Task::of(&Fields::of(row).ok_or(Stop::Forward("a snapshot of another shape"))?)).collect()
}

#[derive(Serialize)]
struct Entry {
    task_ref: String,
    planned_start_baseline: Option<String>,
    planned_start_current: Option<String>,
    planned_finish_baseline: Option<String>,
    planned_finish_current: Option<String>,
    schedule_variance_days: i32,
    name: Option<()>,
}

#[derive(Serialize)]
struct Answered<'a> {
    baseline_id: &'a str,
    current_master_id: &'a str,
    entries: &'a [Entry],
    total_tasks: usize,
    delayed_tasks: usize,
    accelerated_tasks: usize,
}

/// Replace the stored deltas of a baseline with those against the tasks sent.
pub async fn baseline_delta(
    ctx: Ctx,
    user: Principal,
    current: Vec<Task>,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("bid")?;
    opened(&ctx, &user, &mut change, BASELINE_OF, id, "Baseline not found").await?;
    let (master, stored): (String, String) = sqlx::query_as(
        "SELECT master_schedule_id, snapshot::text FROM oe_schedule_advanced_baseline WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let now_by_key: HashMap<&str, &Task> = current.iter().filter_map(|t| Some((t.key.as_deref()?, t))).collect();
    let mut entries = Vec::new();
    for before in snapshot(&stored)? {
        let Some(key) = before.key else { continue };
        if !text::is_id(&key) {
            continue;
        }
        let now = now_by_key.get(key.as_str());
        let finish = now.and_then(|task| task.finish);
        let variance = match (before.finish, finish) {
            (Some(was), Some(is)) => small((is - was).whole_days())?,
            _ => 0,
        };
        entries.push(Entry {
            task_ref: key,
            planned_start_baseline: before.start.map(iso),
            planned_start_current: now.and_then(|task| task.start).map(iso),
            planned_finish_baseline: before.finish.map(iso),
            planned_finish_current: finish.map(iso),
            schedule_variance_days: variance,
            name: None,
        });
    }
    sqlx::query("DELETE FROM oe_schedule_advanced_baseline_delta WHERE baseline_id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let computed = change.now().await?;
    for entry in &entries {
        sqlx::query(
            "INSERT INTO oe_schedule_advanced_baseline_delta (id, created_at, updated_at, baseline_id, \
             current_master_id, task_ref, planned_start_baseline, planned_start_current, planned_finish_baseline, \
             planned_finish_current, schedule_variance_days, computed_at) \
             VALUES ($1, now(), now(), $2, $3, $4, $5::text::date, $6::text::date, $7::text::date, \
             $8::text::date, $9, $10::text::timestamptz)",
        )
        .bind(new_id())
        .bind(id)
        .bind(&master)
        .bind(&entry.task_ref)
        .bind(&entry.planned_start_baseline)
        .bind(&entry.planned_start_current)
        .bind(&entry.planned_finish_baseline)
        .bind(&entry.planned_finish_current)
        .bind(entry.schedule_variance_days)
        .bind(&computed)
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    let reply = Reply::json(&Answered {
        baseline_id: id,
        current_master_id: &master,
        total_tasks: entries.len(),
        delayed_tasks: entries.iter().filter(|e| e.schedule_variance_days > 0).count(),
        accelerated_tasks: entries.iter().filter(|e| e.schedule_variance_days < 0).count(),
        entries: &entries,
    })?;
    Ok(done(change, reply))
}

const MAX_WINDOWS: usize = 60;
const MODES: [&str; 3] = ["snapshot", "month", "quarter"];

pub fn mode(ctx: &Ctx) -> Result<&str, Stop> {
    Ok(oe_core::ask::one_of(ctx, "mode", &MODES)?.unwrap_or("snapshot"))
}

/// The first of each month, or of each quarter, after `start` and before `end`.
fn month_starts(start: Date, end: Date, step: u8) -> Vec<Date> {
    let mut found = Vec::new();
    let (mut year, mut month) = (start.year(), start.month());
    loop {
        month = month.next();
        if month == Month::January {
            year += 1;
        }
        let Ok(first) = Date::from_calendar_date(year, month, 1) else { return found };
        // A span of centuries is cut at the limit of windows anyway.
        if first >= end || found.len() > MAX_WINDOWS {
            return found;
        }
        if (u8::from(month) - 1) % step == 0 {
            found.push(first);
        }
    }
}

#[derive(Serialize)]
struct Window<'a> {
    sequence_order: usize,
    opens: String,
    closes: String,
    snapshot_open: Option<&'a str>,
    snapshot_close: Option<&'a str>,
    no_snapshot: bool,
}

#[derive(Serialize)]
struct Windows<'a> {
    mode: &'a str,
    windows: Vec<Window<'a>>,
}

/// The latest snapshot on or before the day, else the earliest. They come by capture time.
fn picked(day: Date, snapshots: &[(String, Date)]) -> Option<usize> {
    let mut order: Vec<usize> = (0..snapshots.len()).collect();
    order.sort_by_key(|&at| snapshots[at].1);
    order.iter().rev().find(|&&at| snapshots[at].1 <= day).or_else(|| order.first()).copied()
}

/// Cut the schedule of a delay analysis into windows, without keeping them.
/// A column that may be empty.
type Text = Option<String>;

pub async fn preview_windows(ctx: Ctx, user: Principal) -> Outcome {
    let asked = mode(&ctx)?;
    let id = ctx.id("analysis_id")?;
    let analysis: Option<(String, Text, Text, Text)> = sqlx::query_as(
        "SELECT project_id, schedule_id, data_date::text, as_planned_baseline_id \
         FROM oe_schedule_advanced_delay_analysis WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let (project, schedule, data_date, baseline) = analysis.ok_or_else(|| missing("Delay analysis not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let schedule = schedule.ok_or_else(|| {
        Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, "Analysis has no schedule to cut into windows.")
    })?;
    let written: Vec<Option<String>> =
        sqlx::query_scalar("SELECT start_date::text FROM oe_schedule_activity WHERE schedule_id = $1")
            .bind(&schedule)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let mut start: Option<Date> = None;
    for text in written.iter().flatten() {
        if let Some(day) = day(text)? {
            start = Some(start.map_or(day, |earliest| earliest.min(day)));
        }
    }
    let Some(start) = start else { return Reply::json(&Windows { mode: asked, windows: Vec::new() }) };
    let closing = data_date.as_deref().map(day).transpose()?.flatten();
    let closing = closing.ok_or(Stop::Forward("a last window that closes today"))?;
    let stored: Vec<(String, String)> = sqlx::query_as(
        "SELECT b.name, to_char(b.captured_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') \
         FROM oe_schedule_advanced_baseline b \
         JOIN oe_schedule_advanced_master_schedule m ON m.id = b.master_schedule_id \
         WHERE m.project_id = $1 AND b.captured_at IS NOT NULL AND b.master_schedule_id = COALESCE((SELECT \
         c.master_schedule_id FROM oe_schedule_advanced_baseline c WHERE c.id = $2), b.master_schedule_id) \
         ORDER BY b.captured_at",
    )
    .bind(&project)
    .bind(baseline)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut snapshots = Vec::with_capacity(stored.len());
    for (name, captured) in stored {
        snapshots.push((name, day(&captured)?.ok_or(Stop::Forward("a capture date out of range"))?));
    }
    let mut windows = Vec::new();
    if closing > start {
        let cuts = match asked {
            "snapshot" => {
                let mut cuts: Vec<Date> =
                    snapshots.iter().map(|s| s.1).filter(|&day| start < day && day < closing).collect();
                cuts.sort_unstable();
                cuts.dedup();
                cuts
            }
            "month" => month_starts(start, closing, 1),
            _ => month_starts(start, closing, 3),
        };
        let mut bounds = vec![start];
        bounds.extend(cuts);
        bounds.push(closing);
        if bounds.len() - 1 > MAX_WINDOWS {
            bounds.truncate(MAX_WINDOWS);
            bounds.push(closing);
        }
        for (at, pair) in bounds.windows(2).enumerate() {
            let (opens, closes) = (pair[0], pair[1]);
            let open = picked(opens, &snapshots);
            // The last window closes on the current schedule, not on a snapshot.
            let close = if closes >= closing { None } else { picked(closes, &snapshots) };
            windows.push(Window {
                sequence_order: at + 1,
                opens: iso(opens),
                closes: iso(closes),
                snapshot_open: open.map(|at| snapshots[at].0.as_str()),
                snapshot_close: close.map(|at| snapshots[at].0.as_str()),
                no_snapshot: open.is_none() || (close.is_some() && open == close),
            });
        }
    }
    Reply::json(&Windows { mode: asked, windows })
}
