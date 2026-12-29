//! Last Planner reads: the look-ahead board, the constraints log and the plan-complete history.
//!
//! Where Python names no order, the same unordered query runs here and is sorted the same way.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::PgPool;
use time::{Date, Duration, Month};

use super::generated::{ConstraintResponse, constraint_response};
use super::{OF_LOOK_AHEAD, OF_MASTER, opened};

/// Constraint states that still hold a task back.
const OPEN: [&str; 3] = ["open", "in_progress", "escalated"];
const COMMITTED: [&str; 5] = ["committed", "in_progress", "completed", "missed", "at_risk"];

/// `num / den` to the nearest whole, a half to the even one, as `Decimal.quantize` does it.
/// Both are zero or more.
pub fn half_even(num: i64, den: i64) -> i64 {
    let (whole, rest) = (num / den, num % den);
    whole + i64::from(2 * rest > den || (2 * rest == den && whole % 2 == 1))
}

fn hundredths(value: i64) -> Money {
    Money(sqlx::types::Decimal::new(value, 2))
}

#[derive(Serialize)]
struct LogRow {
    id: Id,
    task_ref: Id,
    task_name: String,
    constraint_type: String,
    description: String,
    owner_user_id: Option<Id>,
    target_clear_date: Option<String>,
    status: String,
    cleared_at: Option<String>,
    linked_type: Option<String>,
    linked_id: Option<Id>,
    linked_label: Option<String>,
    linked_status: Option<String>,
    link_resolved_at: Option<String>,
}

/// The number and state of each record the constraints point at, by its id.
async fn linked(pool: &PgPool, found: &[ConstraintResponse]) -> Result<HashMap<String, (String, String)>, Stop> {
    const SOURCES: [(&str, &str); 4] = [
        ("rfi", "SELECT id, COALESCE(rfi_number, ''), status FROM oe_rfi_rfi WHERE id = ANY($1)"),
        ("submittal", "SELECT id, COALESCE(title, ''), status FROM oe_submittals_submittal WHERE id = ANY($1)"),
        ("purchase_order", "SELECT id, COALESCE(po_number, ''), status FROM oe_procurement_po WHERE id = ANY($1)"),
        ("goods_receipt", "SELECT id, id, status FROM oe_procurement_goods_receipt WHERE id = ANY($1)"),
    ];
    let mut out = HashMap::new();
    for (kind, sql) in SOURCES {
        let ids: Vec<&str> = found
            .iter()
            .filter(|c| c.linked_type.as_deref() == Some(kind))
            .filter_map(|c| c.linked_id.as_ref().map(|id| id.0.as_str()))
            .collect();
        if ids.is_empty() {
            continue;
        }
        let rows: Vec<(String, String, String)> =
            sqlx::query_as(sql).bind(ids).fetch_all(pool).await.map_err(failed)?;
        out.extend(rows.into_iter().map(|(id, label, status)| (id, (label, status))));
    }
    Ok(out)
}

fn log_row(c: ConstraintResponse, task_name: String, links: &HashMap<String, (String, String)>) -> LogRow {
    let link = c.linked_id.as_ref().and_then(|id| links.get(&id.0)).cloned();
    let (linked_label, linked_status) = link.map_or((None, None), |(label, status)| (Some(label), Some(status)));
    LogRow {
        id: c.id,
        task_ref: c.task_ref,
        task_name,
        constraint_type: c.constraint_type,
        description: c.description,
        owner_user_id: c.owner_user_id,
        target_clear_date: c.target_clear_date,
        status: c.status,
        cleared_at: c.cleared_at,
        linked_type: c.linked_type,
        linked_id: c.linked_id,
        linked_label,
        linked_status,
        link_resolved_at: c.link_resolved_at,
    }
}

#[derive(sqlx::FromRow)]
struct Task {
    id: String,
    parent_id: Option<String>,
    name: String,
    wbs_code: String,
    start_date: String,
    end_date: String,
    progress_pct: String,
}

/// The activities of a project that have nothing under them.
async fn leaves(pool: &PgPool, project: &str) -> Result<Vec<Task>, Stop> {
    let mut rows: Vec<Task> = sqlx::query_as(
        "SELECT a.id, a.parent_id, a.name, COALESCE(a.wbs_code, '') AS wbs_code, a.start_date, a.end_date, \
         COALESCE(a.progress_pct, '') AS progress_pct FROM oe_schedule_activity a \
         JOIN oe_schedule_schedule s ON s.id = a.schedule_id WHERE s.project_id = $1",
    )
    .bind(project)
    .fetch_all(pool)
    .await
    .map_err(failed)?;
    let parents: HashSet<String> = rows.iter().filter_map(|row| row.parent_id.clone()).collect();
    rows.retain(|row| !parents.contains(&row.id));
    Ok(rows)
}

const LOG: &str = concat!(
    "SELECT ",
    constraint_response!(),
    "FROM oe_schedule_advanced_constraint t WHERE t.look_ahead_id IN \
     (SELECT l.id FROM oe_schedule_advanced_look_ahead l WHERE l.master_schedule_id = $1) OR t.task_ref = ANY($2)"
);

#[derive(Serialize)]
struct Log {
    items: Vec<LogRow>,
    total: usize,
    offset: i64,
    limit: i64,
}

pub struct LogQuery {
    offset: i64,
    limit: i64,
}

impl LogQuery {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 2000)?.unwrap_or(500),
        })
    }
}

async fn project_of(pool: &PgPool, master: &str) -> Result<String, Stop> {
    sqlx::query_scalar(OF_MASTER)
        .bind(master)
        .fetch_optional(pool)
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("no such programme, which Python says"))
}

pub async fn constraints_log(ctx: Ctx, user: Principal) -> Outcome {
    let master = ctx.id("master_id")?;
    let asked = LogQuery::read(&ctx)?;
    opened(&ctx, &user, OF_MASTER, master).await?;
    let project = project_of(&ctx.pool, master).await?;
    let tasks = leaves(&ctx.pool, &project).await?;
    let ids: Vec<&str> = tasks.iter().map(|t| t.id.as_str()).collect();
    let mut found: Vec<ConstraintResponse> =
        sqlx::query_as(LOG).bind(master).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let links = linked(&ctx.pool, &found).await?;
    let names: HashMap<&str, &str> = tasks.iter().map(|t| (t.id.as_str(), t.name.as_str())).collect();
    found.sort_by_cached_key(|c| {
        (!OPEN.contains(&c.status.as_str()), c.target_clear_date.clone().unwrap_or_else(|| "9999-12-31".to_owned()))
    });
    let total = found.len();
    let skip = usize::try_from(asked.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(asked.limit).unwrap_or(0);
    let items = found
        .into_iter()
        .skip(skip)
        .take(take)
        .map(|c| {
            let name = names.get(c.task_ref.0.as_str()).map_or_else(String::new, |n| (*n).to_owned());
            log_row(c, name, &links)
        })
        .collect();
    Reply::json(&Log { items, total, offset: asked.offset, limit: asked.limit })
}

/// A stored day written `YYYY-MM-DD`; nothing for an empty or impossible one.
fn stored_day(text: &str) -> Result<Option<Date>, Stop> {
    if text.is_empty() {
        return Ok(None);
    }
    let other = || Stop::Forward("a date written another way");
    let head = text.get(..10).ok_or_else(other)?;
    let shaped = head.bytes().enumerate().all(|(i, b)| if i == 4 || i == 7 { b == b'-' } else { b.is_ascii_digit() });
    if !shaped || head.starts_with("0000") {
        return Err(other());
    }
    let year: i32 = head[..4].parse().map_err(|_| other())?;
    let month: u8 = head[5..7].parse().map_err(|_| other())?;
    let day: u8 = head[8..].parse().map_err(|_| other())?;
    Ok(Month::try_from(month).ok().and_then(|month| Date::from_calendar_date(year, month, day).ok()))
}

fn written(day: Date) -> String {
    format!("{:04}-{:02}-{:02}", day.year(), u8::from(day.month()), day.day())
}

fn monday(day: Date) -> Result<Date, Stop> {
    day.checked_sub(Duration::days(i64::from(day.weekday().number_days_from_monday())))
        .ok_or(Stop::Forward("a date at the edge of the calendar"))
}

/// A share as Python's `Decimal` writes it back: only the plain spellings are certain.
fn share(text: &str) -> Result<String, Stop> {
    let text = if text.is_empty() { "0" } else { text };
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = digits.split_once('.').map_or((digits, None), |(w, p)| (w, Some(p)));
    let number = |s: &str, most: usize| !s.is_empty() && s.len() <= most && s.bytes().all(|b| b.is_ascii_digit());
    if number(whole, 20) && (whole == "0" || !whole.starts_with('0')) && part.is_none_or(|p| number(p, 6)) {
        Ok(text.to_owned())
    } else {
        Err(Stop::Forward("a progress that is no plain number"))
    }
}

#[derive(Serialize)]
struct BoardTask {
    task_ref: String,
    name: String,
    wbs_code: String,
    start_date: String,
    end_date: String,
    week_start: String,
    progress_pct: String,
    is_ready: bool,
    open_constraints: usize,
    committed: bool,
    constraints: Vec<LogRow>,
}

#[derive(Serialize)]
struct Board<'a> {
    look_ahead_id: &'a str,
    master_schedule_id: String,
    project_id: String,
    period_start: String,
    period_end: String,
    weeks: Vec<String>,
    tasks: Vec<BoardTask>,
    ready_count: usize,
    blocked_count: usize,
}

const WINDOW: &str = "SELECT l.master_schedule_id, m.project_id, to_char(l.period_start, 'YYYY-MM-DD'), \
    to_char(l.period_end, 'YYYY-MM-DD') FROM oe_schedule_advanced_look_ahead l \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = l.master_schedule_id WHERE l.id = $1";
const BOARD_HELD: &str = concat!(
    "SELECT ",
    constraint_response!(),
    "FROM oe_schedule_advanced_constraint t WHERE t.task_ref = ANY($1) OR t.look_ahead_id = $2"
);
const PROMISED: &str = "SELECT c.task_ref FROM oe_schedule_advanced_commitment c \
    JOIN oe_schedule_advanced_weekly_plan w ON w.id = c.week_plan_id \
    WHERE w.master_schedule_id = $1 AND c.task_ref = ANY($2)";

pub async fn board(ctx: Ctx, user: Principal) -> Outcome {
    let la = ctx.id("la_id")?;
    opened(&ctx, &user, OF_LOOK_AHEAD, la).await?;
    let window: Option<(String, String, String, String)> =
        sqlx::query_as(WINDOW).bind(la).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let (master, project, from, to) = window.ok_or(Stop::Forward("no such look-ahead, which Python says"))?;
    let other = || Stop::Forward("a window Python words");
    let start = stored_day(&from)?.ok_or_else(other)?;
    let end = stored_day(&to)?.ok_or_else(other)?;
    if (end - start).whole_days() > 3660 {
        return Err(Stop::Forward("a window of more than ten years"));
    }
    let mut weeks = Vec::new();
    let mut week = monday(start)?;
    while week <= end {
        weeks.push(week);
        week = week.checked_add(Duration::weeks(1)).ok_or_else(other)?;
    }

    let mut inside = Vec::new();
    for task in leaves(&ctx.pool, &project).await? {
        let (Some(a_start), Some(a_end)) = (stored_day(&task.start_date)?, stored_day(&task.end_date)?) else {
            continue;
        };
        if a_end >= start && a_start <= end {
            inside.push((task, a_start, a_end));
        }
    }
    let ids: Vec<String> = inside.iter().map(|(t, _, _)| t.id.clone()).collect();
    let held: Vec<ConstraintResponse> =
        sqlx::query_as(BOARD_HELD).bind(&ids[..]).bind(la).fetch_all(&ctx.pool).await.map_err(failed)?;
    let links = linked(&ctx.pool, &held).await?;
    let mut by_task: HashMap<String, Vec<ConstraintResponse>> = HashMap::new();
    for constraint in held {
        by_task.entry(constraint.task_ref.0.clone()).or_default().push(constraint);
    }
    let promised: Vec<String> =
        sqlx::query_scalar(PROMISED).bind(master.as_str()).bind(&ids[..]).fetch_all(&ctx.pool).await.map_err(failed)?;
    let promised: HashSet<String> = promised.into_iter().collect();

    inside.sort_by(|a, b| (a.1, &a.0.name).cmp(&(b.1, &b.0.name)));
    let mut tasks = Vec::with_capacity(inside.len());
    for (task, a_start, a_end) in inside {
        let held = by_task.remove(&task.id).unwrap_or_default();
        let open = held.iter().filter(|c| OPEN.contains(&c.status.as_str())).count();
        let own = monday(a_start)?;
        tasks.push(BoardTask {
            committed: promised.contains(&task.id),
            task_ref: task.id,
            name: task.name,
            wbs_code: task.wbs_code,
            start_date: written(a_start),
            end_date: written(a_end),
            week_start: written(weeks.first().map_or(own, |first| own.max(*first))),
            progress_pct: share(&task.progress_pct)?,
            is_ready: open == 0,
            open_constraints: open,
            constraints: held.into_iter().map(|c| log_row(c, String::new(), &links)).collect(),
        });
    }
    let ready_count = tasks.iter().filter(|t| t.is_ready).count();
    Reply::json(&Board {
        look_ahead_id: la,
        master_schedule_id: master,
        project_id: project,
        period_start: from,
        period_end: to,
        weeks: weeks.into_iter().map(written).collect(),
        blocked_count: tasks.len() - ready_count,
        ready_count,
        tasks,
    })
}

#[derive(Serialize)]
struct Week {
    week_plan_id: Id,
    week_start_date: String,
    status: String,
    committed: i64,
    completed: i64,
    ppc_percent: Option<Money>,
}

#[derive(Serialize)]
struct Reason {
    category: String,
    count: i64,
    percent: Money,
    cumulative_percent: Money,
}

#[derive(Serialize)]
struct History<'a> {
    master_schedule_id: &'a str,
    weeks: Vec<Week>,
    average_ppc: Option<Money>,
    pareto: Vec<Reason>,
}

const PLANS: &str = "SELECT w.id, to_char(w.week_start_date, 'YYYY-MM-DD'), w.status, w.ppc_percent \
    FROM oe_schedule_advanced_weekly_plan w WHERE w.master_schedule_id = $1 \
    ORDER BY w.week_start_date DESC LIMIT 26";

/// Reasons by how often they were given, then by name, with their share of all.
fn pareto(categories: Vec<String>) -> Vec<Reason> {
    let total = i64::try_from(categories.len()).unwrap_or(i64::MAX);
    let mut counts: HashMap<String, i64> = HashMap::new();
    for category in categories {
        *counts.entry(category).or_default() += 1;
    }
    let mut sorted: Vec<(String, i64)> = counts.into_iter().collect();
    sorted.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    let tenths = |count: i64| Money(sqlx::types::Decimal::new(half_even(count * 1000, total), 1));
    let mut running = 0;
    sorted
        .into_iter()
        .map(|(category, count)| {
            running += count;
            Reason { category, count, percent: tenths(count), cumulative_percent: tenths(running) }
        })
        .collect()
}

pub async fn ppc_history(ctx: Ctx, user: Principal) -> Outcome {
    let master = ctx.id("master_id")?;
    opened(&ctx, &user, OF_MASTER, master).await?;
    let mut plans: Vec<(Id, String, String, Option<Money>)> =
        sqlx::query_as(PLANS).bind(master).fetch_all(&ctx.pool).await.map_err(failed)?;
    plans.reverse();
    let plan_ids: Vec<&str> = plans.iter().map(|p| p.0.0.as_str()).collect();
    let promises: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id, week_plan_id, status FROM oe_schedule_advanced_commitment WHERE week_plan_id = ANY($1)",
    )
    .bind(plan_ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut by_plan: HashMap<&str, (i64, i64)> = HashMap::new();
    for (_, plan, status) in &promises {
        if COMMITTED.contains(&status.as_str()) {
            let counted = by_plan.entry(plan).or_default();
            counted.0 += 1;
            counted.1 += i64::from(status == "completed");
        }
    }
    let weeks: Vec<Week> = plans
        .into_iter()
        .map(|(id, week_start_date, status, recorded)| {
            let (committed, completed) = by_plan.get(id.0.as_str()).copied().unwrap_or_default();
            let computed = (committed > 0).then(|| hundredths(half_even(completed * 10_000, committed)));
            Week { week_plan_id: id, week_start_date, status, committed, completed, ppc_percent: recorded.or(computed) }
        })
        .collect();

    let (mut sum, mut counted) = (0i64, 0i64);
    for week in weeks.iter().filter(|w| w.status == "closed") {
        if let Some(value) = week.ppc_percent {
            let mut cents = value.0;
            cents.rescale(2);
            let cents = i64::try_from(cents.mantissa()).ok().filter(|c| *c >= 0);
            sum += cents.ok_or(Stop::Forward("a share below zero"))?;
            counted += 1;
        }
    }
    let average_ppc = (counted > 0).then(|| hundredths(half_even(sum, counted)));
    let promise_ids: Vec<&str> = promises.iter().map(|p| p.0.as_str()).collect();
    let categories: Vec<String> =
        sqlx::query_scalar("SELECT category FROM oe_schedule_advanced_rnc WHERE commitment_id = ANY($1)")
            .bind(promise_ids)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&History { master_schedule_id: master, weeks, average_ppc, pareto: pareto(categories) })
}
