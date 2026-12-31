//! The arithmetic of `project_intelligence/forecast.py`.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::{Num, Plain},
    registry::Currencies,
    text::py_strip,
};
use serde::Serialize;
use serde_json::json;
use sqlx::FromRow;
use time::{Date, Duration, Month, OffsetDateTime};

const FINDING: Stop = Stop::Forward("Python words the finding");
const ZERO: Num = Num::new(0, 0);
const ONE: Num = Num::new(1, 0);
const HUNDRED: Num = Num::new(100, 0);
/// `MAX_SANE_AMOUNT`.
const SANE: Num = Num::new(1_000_000_000_000, 0);

#[derive(Default, Serialize)]
struct Cost {
    available: bool,
    reason: Option<&'static str>,
    currency: String,
    snapshot_date: Option<String>,
    bac: Option<String>,
    ev: Option<String>,
    ac: Option<String>,
    pv: Option<String>,
    cpi: Option<f64>,
    spi: Option<f64>,
    eac: Option<String>,
    etc: Option<String>,
    vac: Option<String>,
    tcpi: Option<String>,
    eac_over_bac: Option<f64>,
}

#[derive(Default, Serialize)]
struct Slip {
    available: bool,
    reason: Option<&'static str>,
    activities_total: usize,
    activities_complete: usize,
    planned_pct_complete: Option<f64>,
    actual_pct_complete: Option<f64>,
    baseline_finish: Option<String>,
    forecast_finish: Option<String>,
    finish_variance_days: Option<i64>,
    at_risk_task_count: usize,
}

#[derive(Serialize)]
struct Risk {
    score: f64,
    band: &'static str,
    confidence: f64,
    rationale: Vec<String>,
}

/// What the risk score takes from the cost section, before it is written out.
#[derive(Default)]
struct Signals {
    cpi: Option<Num>,
    spi: Option<Num>,
    money: Option<(Num, Num)>,
}

/// `to_decimal`, for a stored text. A text that is no plain number is left to Python.
fn number(text: Option<&str>) -> Result<Num, Stop> {
    match py_strip(text.unwrap_or_default()) {
        "" => Ok(ZERO),
        text => Num::read(text)?.ok_or(Stop::Forward("a value that is no number")),
    }
}

fn index(value: Num) -> Result<f64, Stop> {
    value.round(4)?.float()
}

#[derive(FromRow)]
struct Snapshot {
    snapshot_date: Option<String>,
    bac: Option<String>,
    ev: Option<String>,
    ac: Option<String>,
    pv: Option<String>,
}

const SNAPSHOT: &str = "SELECT snapshot_date::text AS snapshot_date, bac::text AS bac, ev::text AS ev, \
     ac::text AS ac, pv::text AS pv FROM oe_finance_evm_snapshot WHERE project_id = $1 \
     ORDER BY oe_finance_evm_snapshot.snapshot_date DESC LIMIT 1";

fn cost(row: Option<Snapshot>, currency: &str, places: u32) -> Result<(Cost, Signals), Stop> {
    let missing = |reason| {
        let cost = Cost { reason: Some(reason), currency: currency.to_owned(), ..Cost::default() };
        Ok((cost, Signals::default()))
    };
    let Some(row) = row else {
        return missing("no_evm_snapshot");
    };
    let bac = number(row.bac.as_deref())?;
    if !bac.is_positive() {
        return missing("no_budget_at_completion");
    }
    let [ev, ac, pv] = [number(row.ev.as_deref())?, number(row.ac.as_deref())?, number(row.pv.as_deref())?];
    let money = |value: Num| -> Result<Num, Stop> { value.round(places) };
    let text = |value: Num| Plain(value).to_string();
    let inputs = [money(bac)?, money(ev)?, money(ac)?, money(pv)?];
    for value in inputs {
        if value.is_negative() && !value.is_zero() || value.compare(SANE)?.is_gt() {
            return Err(FINDING);
        }
    }
    if inputs.iter().any(|value| !value.is_zero()) && py_strip(currency).is_empty() {
        return Err(FINDING);
    }
    if inputs[1].compare(inputs[0])?.is_gt() || inputs[3].compare(inputs[0])?.is_gt() {
        return Err(FINDING);
    }
    let cpi = if ac.is_zero() { None } else { Some(ev.over(ac)?) };
    let spi = if pv.is_zero() { None } else { Some(ev.over(pv)?) };
    for ratio in [cpi, spi].into_iter().flatten() {
        let ratio = ratio.round(4)?;
        if ratio.is_negative() && !ratio.is_zero() || ratio.compare(Num::new(10, 0))?.is_gt() {
            return Err(FINDING);
        }
    }
    let eac = match cpi.filter(|cpi| !cpi.is_zero()) {
        Some(cpi) => bac.over(cpi)?,
        None => bac,
    };
    let remaining = bac.minus(ev)?;
    let denominator = bac.minus(ac)?;
    let tcpi = if !denominator.is_zero() {
        text(remaining.over(denominator)?.round(4)?)
    } else if remaining.is_positive() {
        "not_achievable".to_owned()
    } else {
        "1.0".to_owned()
    };
    let vac = money(bac.minus(eac)?)?;
    let signals = Signals {
        cpi: cpi.map(|cpi| cpi.round(4)).transpose()?,
        spi: spi.map(|spi| spi.round(4)).transpose()?,
        money: Some((vac, inputs[0])),
    };
    let cost = Cost {
        available: true,
        reason: None,
        currency: currency.to_owned(),
        snapshot_date: row.snapshot_date.filter(|day| !day.is_empty()),
        bac: Some(text(inputs[0])),
        ev: Some(text(inputs[1])),
        ac: Some(text(inputs[2])),
        pv: Some(text(inputs[3])),
        cpi: cpi.map(index).transpose()?,
        spi: spi.map(index).transpose()?,
        eac: Some(text(money(eac)?)),
        etc: Some(text(money(eac.minus(ac)?)?)),
        vac: Some(text(vac)),
        tcpi: Some(tcpi),
        eac_over_bac: Some(index(eac.over(bac)?)?),
    };
    Ok((cost, signals))
}

/// `_parse_iso_date`, for the `YYYY-MM-DD` form. Python reads other forms too, so those are left to it.
fn day(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else {
        return Ok(None);
    };
    let head: String = text.chars().take(10).collect();
    let read = || {
        let bytes = head.as_bytes();
        let shaped = bytes.len() == 10
            && bytes.iter().enumerate().all(|(i, b)| if i == 4 || i == 7 { *b == b'-' } else { b.is_ascii_digit() });
        if !shaped {
            return None;
        }
        let month = Month::try_from(head[5..7].parse::<u8>().ok()?).ok()?;
        Date::from_calendar_date(head[..4].parse().ok()?, month, head[8..].parse().ok()?).ok()
    };
    read().map(Some).ok_or(Stop::Forward("a date of another form"))
}

#[derive(FromRow)]
struct Schedule {
    id: String,
    start_date: Option<String>,
    end_date: Option<String>,
    data_date: Option<String>,
}

const SCHEDULE: &str = "SELECT id::text AS id, start_date::text AS start_date, end_date::text AS end_date, \
     data_date::text AS data_date FROM oe_schedule_schedule WHERE project_id = $1 \
     ORDER BY created_at ASC LIMIT 1";

#[derive(FromRow)]
struct Activity {
    start_date: Option<String>,
    end_date: Option<String>,
    progress_pct: Option<String>,
}

const ACTIVITIES: &str = "SELECT start_date::text AS start_date, end_date::text AS end_date, \
     progress_pct::text AS progress_pct FROM oe_schedule_activity WHERE schedule_id = $1";

const BASELINE: &str = "SELECT baseline_date::text FROM oe_schedule_baseline \
     WHERE (schedule_id = $1 OR project_id = $2) AND is_active = TRUE ORDER BY baseline_date DESC LIMIT 1";

/// The percent an activity should have reached at `now`, linear over its own span.
fn planned(activity: &Activity, now: Date) -> Result<Num, Stop> {
    let (start, end) = (day(activity.start_date.as_deref())?, day(activity.end_date.as_deref())?);
    let (Some(start), Some(end)) = (start, end) else {
        return Ok(ZERO);
    };
    if end <= start || now <= start {
        return Ok(ZERO);
    }
    if now >= end {
        return Ok(HUNDRED);
    }
    let share = (now - start).whole_days() as f64 / (end - start).whole_days() as f64 * 100.0;
    number(Some(&format!("{share:.4}")))
}

fn slip(activities: &[Activity], baseline: Option<String>, data_date: Option<&str>) -> Result<Slip, Stop> {
    if activities.is_empty() {
        return Ok(Slip { reason: Some("no_schedule_activities"), ..Slip::default() });
    }
    let dated = day(data_date)?;
    let now = dated.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let mut values = Vec::with_capacity(activities.len());
    for activity in activities {
        values.push((planned(activity, now)?, number(activity.progress_pct.as_deref())?));
    }
    let total = Num::new(values.len() as u128, 0);
    let (mut planned_sum, mut actual_sum, mut complete, mut at_risk) = (ZERO, ZERO, 0, 0);
    for (planned, actual) in &values {
        planned_sum = planned_sum.plus(*planned)?;
        actual_sum = actual_sum.plus(*actual)?;
        if actual.compare(HUNDRED)?.is_ge() {
            complete += 1;
        } else if planned.minus(*actual)?.compare(Num::new(10, 0))?.is_gt() {
            at_risk += 1;
        }
    }
    let planned_mean = planned_sum.over(total)?;
    let actual_mean = actual_sum.over(total)?;
    for mean in [planned_mean, actual_mean] {
        let mean = mean.round(4)?;
        if mean.is_negative() && !mean.is_zero() || mean.compare(HUNDRED)?.is_gt() {
            return Err(FINDING);
        }
    }
    let mut slip = Slip {
        available: true,
        activities_total: values.len(),
        activities_complete: complete,
        planned_pct_complete: Some(index(planned_mean)?),
        actual_pct_complete: Some(index(actual_mean)?),
        baseline_finish: baseline,
        at_risk_task_count: at_risk,
        ..Slip::default()
    };
    let finish = day(slip.baseline_finish.as_deref())?;
    let (true, Some(finish)) = (planned_mean.is_positive(), finish) else {
        slip.reason = Some("insufficient_progress_or_no_baseline_finish");
        return Ok(slip);
    };
    // Without a data date Python counts from the day of its own clock.
    let as_of = dated.ok_or(Stop::Forward("the day of the Python server"))?;
    let remaining = (finish - as_of).whole_days().max(0);
    let pace = actual_mean.over(planned_mean)?;
    let projected: i64 = if !pace.is_positive() {
        remaining * 2
    } else {
        let days = Num::new(remaining.unsigned_abs().into(), 0).over(pace)?.round(0)?;
        Plain(days).to_string().parse().map_err(|_| FINDING)?
    };
    let variance = (as_of - finish).whole_days().saturating_add(projected);
    if variance.unsigned_abs() > 3650 {
        return Err(FINDING);
    }
    let forecast = as_of.checked_add(Duration::days(projected)).ok_or(FINDING)?;
    slip.forecast_finish = Some(forecast.to_string());
    slip.finish_variance_days = Some(variance);
    Ok(slip)
}

fn score(signals: &Signals, late: Option<i64>, open_risks: i64) -> Result<Risk, Stop> {
    let least = |value: Num| -> Result<Num, Stop> { Ok(if value.compare(ONE)?.is_gt() { ONE } else { value }) };
    let shortfall = |ratio: Num| -> Result<Num, Stop> {
        let gap = ONE.minus(ratio)?;
        least(if gap.is_positive() { gap.over(Num::new(5, 1))? } else { ZERO })
    };
    let (mut present, mut weighted) = (ZERO, ZERO);
    let mut rationale = Vec::new();
    let mut add = |signal: Num, weight: Num| -> Result<(), Stop> {
        weighted = weighted.plus(signal.times(weight)?)?;
        present = present.plus(weight)?;
        Ok(())
    };
    if let Some(cpi) = signals.cpi {
        add(shortfall(cpi)?, Num::new(35, 2))?;
        let word = if cpi.compare(ONE)?.is_lt() { "below" } else { "on or above" };
        rationale.push(format!("Cost performance index is {word} plan (CPI {:.2}).", cpi.float()?));
    }
    if let Some(spi) = signals.spi {
        add(shortfall(spi)?, Num::new(20, 2))?;
        if spi.compare(ONE)?.is_lt() {
            rationale.push(format!("Schedule performance index is behind plan (SPI {:.2}).", spi.float()?));
        }
    }
    if let Some((vac, bac)) = signals.money.filter(|(_, bac)| !bac.is_zero()) {
        let ratio = ZERO.minus(vac)?.over(bac)?;
        let ratio = if ratio.is_positive() { ratio } else { ZERO };
        add(least(ratio.over(Num::new(20, 2))?)?, Num::new(25, 2))?;
        if vac.is_negative() && !vac.is_zero() {
            let percent = Plain(ratio.times(HUNDRED)?.round(1)?);
            rationale.push(format!("Forecast variance at completion is negative ({percent}% over budget)."));
        }
    }
    let count = Num::new(open_risks.max(0).unsigned_abs().into(), 0);
    add(least(count.over(Num::new(5, 0))?)?, Num::new(20, 2))?;
    if open_risks > 0 {
        let many = if open_risks == 1 { "" } else { "s" };
        rationale.push(format!("{open_risks} open high-severity risk{many} without mitigation."));
    }
    let mut score = weighted.over(present)?;
    if let Some(days) = late.filter(|days| *days > 0) {
        let nudge = Num::new(days.unsigned_abs().into(), 0).over(Num::new(300, 0))?;
        let cap = Num::new(10, 2);
        score = least(score.plus(if nudge.compare(cap)?.is_gt() { cap } else { nudge })?)?;
        rationale.push(format!("Schedule is forecast to finish {days} day(s) late."));
    }
    if rationale.is_empty() {
        rationale.push("No cost or schedule pressure detected from the available data.".to_owned());
    }
    let band = if score.compare(Num::new(67, 2))?.is_ge() {
        "red"
    } else if score.compare(Num::new(34, 2))?.is_ge() {
        "amber"
    } else {
        "green"
    };
    Ok(Risk { score: index(score)?, band, confidence: index(present)?, rationale })
}

const OPEN_RISKS: &str = "SELECT COUNT(*) FROM oe_risk_register WHERE project_id = $1 \
     AND impact_severity IN ('high', 'very_high', 'critical') \
     AND status NOT IN ('closed', 'retired', 'resolved') \
     AND (mitigation_strategy = '' OR mitigation_strategy IS NULL)";

pub(crate) async fn project_forecast(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let found: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT name, currency FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    let (name, currency) = found.ok_or(Stop::Forward("no such project"))?;
    let (name, currency) = (name.unwrap_or_default(), currency.unwrap_or_default());
    let places = ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(&currency);
    let snapshot: Option<Snapshot> = sqlx::query_as(SNAPSHOT).bind(project).fetch_optional(&ctx.pool).await?;
    let (cost, signals) = cost(snapshot, &currency, places)?;

    let schedule: Option<Schedule> = sqlx::query_as(SCHEDULE).bind(project).fetch_optional(&ctx.pool).await?;
    let slip = match schedule {
        None => Slip { reason: Some("no_schedule"), ..Slip::default() },
        Some(schedule) => {
            let activities: Vec<Activity> = sqlx::query_as(ACTIVITIES).bind(&schedule.id).fetch_all(&ctx.pool).await?;
            let set: Option<Option<String>> =
                sqlx::query_scalar(BASELINE).bind(&schedule.id).bind(project).fetch_optional(&ctx.pool).await?;
            let baseline = set.flatten().filter(|day| !day.is_empty()).or(schedule.end_date);
            let data_date = schedule.data_date.filter(|day| !day.is_empty()).or(schedule.start_date);
            slip(&activities, baseline, data_date.as_deref())?
        }
    };

    let open: i64 = sqlx::query_scalar(OPEN_RISKS).bind(project).fetch_one(&ctx.pool).await?;
    let risk = score(&signals, slip.finish_variance_days, open)?;
    Reply::json(&json!({
        "project_id": project,
        "project_name": name,
        "currency": currency,
        "generated_at": written(OffsetDateTime::now_utc()),
        "cost": cost,
        "schedule": slip,
        "risk": risk,
        "review_required": true,
        "findings": [],
    }))
}

/// `datetime.isoformat()` in UTC.
fn written(now: OffsetDateTime) -> String {
    let (day, clock) = (now.date(), now.time());
    let decimals = if clock.microsecond() == 0 { String::new() } else { format!(".{:06}", clock.microsecond()) };
    format!("{day}T{:02}:{:02}:{:02}{decimals}+00:00", clock.hour(), clock.minute(), clock.second())
}
