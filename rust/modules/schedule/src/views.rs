//! The cost curve, the planned against actual dashboard and the answer to a strike suggestion.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Outcome, Principal, Reply, Rule, State, Stop, Update, Written, ask,
    bill::minor_units,
    json,
    num::{self, Num},
    projects,
    stored::failed,
    text::{day, py_strip},
};
use serde_json::{Map, Value, json};
use sqlx::PgPool;
use time::{Date, Duration};

use crate::events::{answer, opened};
use crate::profile_write::{list_profiles, update_profile};

const ODD: Stop = Stop::Forward("a value that Python reads in its own way");
const UNRECORDED: History = History::Silent("Python writes no history for this change");
const SUGGESTION: &str = "strike_suggestion";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    module
        .get("list_profiles", "/api/v1/schedule/scheduling-profiles/", of("schedule.read"), State::On, list_profiles)
        .write_body(
            "update_profile",
            Method::PATCH,
            "/api/v1/schedule/scheduling-profiles/{profile_id}",
            of("schedule.update"),
            State::On,
            update_profile,
        )
        .get(
            "get_snapshot_cost_curve",
            "/api/v2/schedules/{schedule_id}/snapshot-cost/curve",
            of("schedule.read"),
            State::On,
            curve,
        )
        .get(
            "get_evm_summary",
            "/api/v1/schedule/schedules/{schedule_id}/evm-summary/",
            of("schedule.read"),
            State::On,
            evm_summary,
        )
        .get("get_dashboard", "/api/v2/schedules/{schedule_id}/dashboard", of("schedule.read"), State::On, dashboard)
        .write(
            "dismiss_strike_suggestion",
            Method::POST,
            "/api/v1/schedule/activities/{activity_id}/strike-suggestion/dismiss",
            of("schedule.update"),
            State::On,
            dismiss,
        )
}

struct Costed {
    start: Option<Date>,
    end: Option<Date>,
    planned: Option<Num>,
    actual: Option<Num>,
    progress: String,
    days: i32,
    wbs: String,
}

/// `_parse_iso`, for the forms of a day that are read here.
fn iso(text: &str) -> Result<Option<Date>, Stop> {
    if text.is_empty() {
        return Ok(None);
    }
    let head: String = text.chars().take(10).collect();
    day(&head).map(Some).ok_or(ODD)
}

fn stored(text: Option<String>) -> Result<Option<Num>, Stop> {
    text.map(|text| Num::read(&text)?.ok_or(ODD)).transpose()
}

/// `coerce_progress_decimal`: between 0 and 100.
fn share_done(text: &str) -> Result<Num, Stop> {
    let value = Num::read(text)?.ok_or(ODD)?;
    let value = if value.is_negative() {
        Num::ZERO
    } else if value.compare(Num::HUNDRED)?.is_gt() {
        Num::HUNDRED
    } else {
        value
    };
    value.over(Num::HUNDRED)
}

fn count(days: i64) -> Result<Num, Stop> {
    Ok(Num::new(u128::try_from(days).map_err(|_| ODD)?, 0))
}

/// The part of the planned cost that is due on a day: `planned_value_decimal`.
fn due(start: Date, end: Date, cost: Num, on: Date) -> Result<Num, Stop> {
    if on >= end {
        Ok(cost)
    } else if on >= start {
        cost.times(count((on - start).whole_days())?.over(count((end - start).whole_days().max(1))?)?)
    } else {
        Ok(Num::ZERO)
    }
}

/// The activities of a schedule the user may see, and the currency of its project.
async fn costed(pool: &PgPool, user: &Principal, schedule: &str) -> Result<(Vec<Costed>, String), Stop> {
    let found: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT s.project_id, p.currency FROM oe_schedule_schedule s \
         LEFT JOIN oe_projects_project p ON p.id = s.project_id WHERE s.id = $1",
    )
    .bind(schedule)
    .fetch_optional(pool)
    .await
    .map_err(failed)?;
    let (project, currency) = found.ok_or(Stop::Forward("no such schedule, which Python says"))?;
    projects::check(pool, &project, user, Rule::Shared).await?;
    type Row = (String, String, Option<String>, Option<String>, String, i32, String);
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT start_date, end_date, cost_planned::text, cost_actual::text, progress_pct, duration_days, wbs_code \
         FROM oe_schedule_activity WHERE schedule_id = $1",
    )
    .bind(schedule)
    .fetch_all(pool)
    .await
    .map_err(failed)?;
    let mut read = Vec::with_capacity(rows.len());
    for (start, end, planned, actual, progress, days, wbs) in rows {
        read.push(Costed {
            start: iso(&start)?,
            end: iso(&end)?,
            planned: stored(planned)?,
            actual: stored(actual)?,
            progress,
            days,
            wbs,
        });
    }
    Ok((read, py_strip(currency.as_deref().unwrap_or_default()).to_uppercase()))
}

/// The first and the last day of all activities, when both are known.
fn span(rows: &[Costed]) -> Option<(Date, Date)> {
    Some((rows.iter().filter_map(|row| row.start).min()?, rows.iter().filter_map(|row| row.end).max()?))
}

async fn curve(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    let (rows, currency) = costed(&ctx.pool, &user, schedule).await?;
    let places = minor_units(&currency);
    let money = |value: Num| -> Result<String, Stop> { Ok(value.round(places)?.to_string()) };
    let has_cost = rows.iter().any(|row| row.planned.is_some() || row.actual.is_some());
    let mut budget = Num::ZERO;
    for row in &rows {
        budget = budget.plus(row.planned.unwrap_or(Num::ZERO))?;
    }
    let mut points = Vec::new();
    if let (true, Some((first, last))) = (has_cost, span(&rows)) {
        let length = (last - first).whole_days().max(0);
        // MAX_POINTS of the curve is 60.
        let step = ((length + 58) / 59).max(1);
        let mut offsets: Vec<i64> = (0..=length).step_by(usize::try_from(step).map_err(|_| ODD)?).collect();
        if offsets.last() != Some(&length) {
            offsets.push(length);
        }
        for offset in offsets {
            let on = first.checked_add(Duration::days(offset)).ok_or(ODD)?;
            let mut value = Num::ZERO;
            for row in &rows {
                if let (Some(start), Some(end), Some(cost)) = (row.start, row.end, row.planned)
                    && !cost.is_zero()
                {
                    value = value.plus(due(start, end, cost, on)?)?;
                }
            }
            points.push(json!({"date": on.to_string(), "pv": money(value)?}));
        }
    }
    Reply::json(&json!({
        "schedule_id": schedule,
        "currency": currency,
        "has_cost_data": has_cost,
        "bac": money(budget)?,
        "points": points,
    }))
}

/// `round(value, 4)`.
fn four(value: f64) -> Result<f64, Stop> {
    let rounded: f64 = format!("{value:.4}").parse().map_err(|_| ODD)?;
    num::sure(rounded)
}

#[derive(Default)]
struct Bucket {
    count: u32,
    planned: Num,
    earned: Num,
    actual: Num,
    weight: f64,
    weighted: f64,
}

async fn dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    // Without a day Python takes the server's own today; a bad one it refuses.
    let asked = ask::text(&ctx, "as_of_date", 0, 40)?.filter(|text| !text.is_empty());
    let on = iso(asked.ok_or(ODD)?)?.ok_or(ODD)?;
    let (rows, currency) = costed(&ctx.pool, &user, schedule).await?;
    let places = minor_units(&currency);
    let money = |value: Num| -> Result<String, Stop> { Ok(value.round(places)?.to_string()) };

    let (mut weight, mut weighted) = (0.0_f64, 0.0_f64);
    let (mut planned, mut earned, mut spent) = (Num::ZERO, Num::ZERO, Num::ZERO);
    let mut any_cost = false;
    let mut buckets: Vec<(String, Bucket)> = Vec::new();
    for row in &rows {
        let own = f64::from(row.days.max(1));
        let percent: f64 = row.progress.parse().map_err(|_| ODD)?;
        weight += own;
        weighted += own * num::sure(percent)?;

        let cost = row.planned.unwrap_or(Num::ZERO);
        let done = share_done(&row.progress)?;
        any_cost |= row.planned.is_some() || row.actual.is_some();
        if let (Some(start), Some(end)) = (row.start, row.end)
            && !cost.is_zero()
        {
            planned = planned.plus(due(start, end, cost, on)?)?;
        }
        if !cost.is_zero() {
            earned = earned.plus(cost.times(done)?)?;
        }
        spent = spent.plus(row.actual.unwrap_or(Num::ZERO))?;

        let key = row.wbs.split('.').next().filter(|head| !head.is_empty()).unwrap_or("_root");
        let at = match buckets.iter().position(|(name, _)| name == key) {
            Some(at) => at,
            None => {
                buckets.push((key.to_owned(), Bucket::default()));
                buckets.len() - 1
            }
        };
        let bucket = &mut buckets[at].1;
        bucket.count += 1;
        bucket.planned = bucket.planned.plus(cost)?;
        bucket.actual = bucket.actual.plus(row.actual.unwrap_or(Num::ZERO))?;
        bucket.earned = bucket.earned.plus(cost.times(done)?)?;
        bucket.weight += own;
        bucket.weighted += own * percent;
    }
    let overall = if rows.is_empty() { 0.0 } else { weighted / weight };
    let ratio = |base: Num| -> Result<Option<f64>, Stop> {
        if any_cost && base.is_positive() { Ok(Some(four(earned.over(base)?.float()?)?)) } else { Ok(None) }
    };

    let mut points = Vec::new();
    if let Some((first, last)) = span(&rows) {
        let end = last.min(on);
        let length = (end - first).whole_days();
        let step = if length > 90 { (length / 90).max(1) } else { 1 };
        let mut offset = 0;
        while offset <= length {
            let cursor = first.checked_add(Duration::days(offset)).ok_or(ODD)?;
            let (mut pv, mut ev, mut ac) = (Num::ZERO, Num::ZERO, Num::ZERO);
            for row in &rows {
                let (Some(start), Some(finish), Some(cost)) = (row.start, row.end, row.planned) else { continue };
                if cost.is_zero() {
                    continue;
                }
                pv = pv.plus(due(start, finish, cost, cursor)?)?;
                if cursor >= start {
                    let whole = (finish - start).whole_days().max(1);
                    let fraction = count((cursor - start).whole_days().min(whole))?.over(count(whole)?)?;
                    ev = ev.plus(cost.times(share_done(&row.progress)?)?.times(fraction)?)?;
                    ac = ac.plus(row.actual.unwrap_or(Num::ZERO).times(fraction)?)?;
                }
            }
            points.push(json!({
                "date": cursor.to_string(),
                "planned_value": money(pv)?,
                "earned_value": money(ev)?,
                "actual_cost": money(ac)?,
            }));
            offset += step;
        }
    }

    let mut by_wbs = Map::new();
    for (key, bucket) in buckets {
        let progress = if bucket.weight > 0.0 { bucket.weighted / bucket.weight } else { 0.0 };
        let entry = json!({
            "wbs_code": key,
            "activity_count": bucket.count,
            "progress_percent": num::sure(progress)?,
            "planned_value": money(bucket.planned)?,
            "earned_value": money(bucket.earned)?,
            "actual_cost": money(bucket.actual)?,
        });
        by_wbs.insert(key, entry);
    }
    Reply::json(&json!({
        "schedule_id": schedule,
        "as_of_date": on.to_string(),
        "overall_progress_percent": four(overall)?,
        "spi": ratio(planned)?,
        "cpi": ratio(spent)?,
        "s_curve_data": points,
        "by_wbs": by_wbs,
        "activity_count": rows.len(),
        "has_cost_data": any_cost,
        "currency": currency,
    }))
}

/// `compute_evm_summary`: the earned value of a schedule as single figures.
async fn evm_summary(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    let asked = ask::text(&ctx, "as_of_date", 0, 40)?.filter(|text| !text.is_empty());
    let on = iso(asked.ok_or(ODD)?)?.ok_or(ODD)?;
    let (rows, currency) = costed(&ctx.pool, &user, schedule).await?;
    // Python reads no more than this many.
    if rows.len() > 5000 {
        return Err(ODD);
    }
    let places = minor_units(&currency);
    let money = |value: Num| -> Result<String, Stop> { Ok(value.round(places)?.to_string()) };
    let (mut planned, mut earned, mut spent, mut budget) = (Num::ZERO, Num::ZERO, Num::ZERO, Num::ZERO);
    let mut any_cost = false;
    for row in &rows {
        let cost = row.planned.unwrap_or(Num::ZERO);
        any_cost |= row.planned.is_some() || row.actual.is_some();
        let done = share_done(&row.progress)?;
        if let (Some(start), Some(end)) = (row.start, row.end)
            && !cost.is_zero()
        {
            planned = planned.plus(due(start, end, cost, on)?)?;
        }
        if !cost.is_zero() {
            earned = earned.plus(cost.times(done)?)?;
        }
        spent = spent.plus(row.actual.unwrap_or(Num::ZERO))?;
        budget = budget.plus(cost)?;
    }
    let ratio = |base: Num| -> Result<Option<f64>, Stop> {
        if any_cost && base.is_positive() { Ok(Some(earned.over(base)?.float()?)) } else { Ok(None) }
    };
    let (spi, cpi) = (ratio(planned)?, ratio(spent)?);
    // At completion by the cost index, as it is before rounding.
    let at_end = match cpi.filter(|index| *index > 0.0) {
        Some(index) => Some(budget.over(Num::read(&index.to_string())?.ok_or(ODD)?)?),
        None => None,
    };
    let to_go = at_end.map(|total| money(total.minus(spent)?)).transpose()?;
    let left = at_end.map(|total| money(budget.minus(total)?)).transpose()?;
    Reply::json(&json!({
        "schedule_id": schedule,
        "as_of_date": on.to_string(),
        "currency": currency,
        "planned_value": money(planned)?,
        "earned_value": money(earned)?,
        "actual_cost": money(spent)?,
        "budget_at_completion": money(budget)?,
        "schedule_variance": money(earned.minus(planned)?)?,
        "cost_variance": money(earned.minus(spent)?)?,
        "estimate_at_completion": at_end.map(money).transpose()?,
        "estimate_to_complete": to_go,
        "variance_at_completion": left,
        "spi": spi.map(four).transpose()?,
        "cpi": cpi.map(four).transpose()?,
        "has_cost_data": any_cost,
    }))
}

async fn dismiss(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    opened(&ctx, &user, &mut change, id).await?;
    let (metadata, now): (String, String) = sqlx::query_as(
        "SELECT metadata::text, to_char(clock_timestamp() AT TIME ZONE 'UTC', \
         'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') FROM oe_schedule_activity WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    let mut fields = if metadata == "null" { Map::new() } else { json::record(&metadata)? };
    let pending = fields
        .get(SUGGESTION)
        .and_then(Value::as_object)
        .filter(|one| one.get("status").and_then(Value::as_str) == Some("pending"));
    let Some(mut suggestion) = pending.cloned() else {
        return Err(Stop::Forward("nothing is pending, which Python says"));
    };
    suggestion.insert("status".to_owned(), json!("dismissed"));
    suggestion.insert("resolved_by".to_owned(), json!(user.id));
    suggestion.insert("resolved_at".to_owned(), json!(now));
    fields.insert(SUGGESTION.to_owned(), Value::Object(suggestion));
    let mut update = Update::new("oe_schedule_activity");
    update.put("metadata", json::dumps(&Value::Object(fields)), "::text::json");
    update.run(id, change.db()).await?;
    let reply = answer(&mut change, id).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(Vec::new())))
}
