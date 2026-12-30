//! The safety figures of a project: counts, frequency rates, their trend and the two families of indicators.

use std::collections::BTreeMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    json::truthy,
    num::{Num, float_of, sure},
    stored::failed,
    text::{day, py_strip},
};
use serde::{Serialize, Serializer};
use serde_json::{Map, Value};
use sqlx::{FromRow, PgPool};
use time::{Date, OffsetDateTime};

/// Without an order, like Python: the breakdowns name what is found in the order of the rows.
const INCIDENTS: &str = "\
    SELECT s.incident_date, s.incident_type, s.status, s.treatment_type, s.days_lost, s.osha_recordable, \
           s.metadata->>'man_hours_total' AS hours_text, json_typeof((s.metadata->'man_hours_total')::json) AS hours_type, \
           json_typeof(s.metadata::json) AS metadata_type, s.corrective_actions::text AS actions \
      FROM oe_safety_incident s WHERE s.project_id = $1";
const OBSERVATIONS: &str = "\
    SELECT s.observation_type, s.status, s.risk_score, \
           to_char(s.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS created_on \
      FROM oe_safety_observation s WHERE s.project_id = $1";

const TRIR_HOURS: u32 = 200_000;
const LTIFR_HOURS: u32 = 1_000_000;

#[derive(FromRow)]
struct Incident {
    incident_date: String,
    incident_type: String,
    status: String,
    treatment_type: Option<String>,
    days_lost: i32,
    osha_recordable: bool,
    hours_text: Option<String>,
    hours_type: Option<String>,
    metadata_type: Option<String>,
    actions: Option<String>,
}

#[derive(FromRow)]
struct Observation {
    observation_type: String,
    status: String,
    risk_score: i32,
    created_on: String,
}

impl Incident {
    /// Nobody was hurt in the three other kinds, so they enter no rate.
    fn injury(&self) -> bool {
        !["near_miss", "property_damage", "environmental"].contains(&self.incident_type.as_str())
    }

    fn treated(&self, kinds: &[&str]) -> bool {
        self.treatment_type.as_deref().is_some_and(|treatment| kinds.contains(&treatment))
    }

    fn recordable(&self) -> bool {
        self.injury() && (self.osha_recordable || self.treated(&["medical", "hospital", "fatality"]))
    }

    fn lost_time(&self) -> bool {
        self.injury() && (self.days_lost > 0 || self.treated(&["fatality"]))
    }

    /// The hours as stored, `None` for what can be no number.
    fn hours(&self) -> Result<Option<&str>, Stop> {
        if !matches!(self.metadata_type.as_deref(), None | Some("object" | "null")) {
            return Err(Stop::Forward("metadata of another shape"));
        }
        let Some(text) = self.hours_text.as_deref() else { return Ok(None) };
        let lower = text.to_lowercase();
        if lower.contains("nan") || lower.contains("inf") {
            return Err(Stop::Forward("hours that are not finite"));
        }
        Ok(matches!(self.hours_type.as_deref(), Some("number" | "string" | "boolean")).then_some(text))
    }

    /// `float(hours)`, where true counts as one hour.
    fn float_hours(&self) -> Result<f64, Stop> {
        let Some(text) = self.hours()? else { return Ok(0.0) };
        if self.hours_type.as_deref() == Some("boolean") {
            return Ok(if text == "true" { 1.0 } else { 0.0 });
        }
        Ok(float_of(text)?.filter(|hours| *hours > 0.0).unwrap_or(0.0))
    }

    /// `Decimal(str(hours))`, where true is no number.
    fn exact_hours(&self) -> Result<Num, Stop> {
        let Some(text) = self.hours()? else { return Ok(Num::ZERO) };
        let hours = if self.hours_type.as_deref() == Some("number") && text.contains(['.', 'e', 'E']) {
            Some(Num::of_float(text.parse().map_err(|_| Stop::Forward("hours of another form"))?)?)
        } else {
            Num::read(text)?
        };
        Ok(hours.filter(|hours| hours.is_positive()).unwrap_or(Num::ZERO))
    }

    /// The status of every corrective action, null where there is none.
    fn actions(&self) -> Result<Vec<Value>, Stop> {
        let Some(text) = &self.actions else { return Ok(Vec::new()) };
        match serde_json::from_str(text) {
            Ok(Value::Array(actions)) => {
                let status = |mut action: Value| action.get_mut("status").map(Value::take).unwrap_or_default();
                Ok(actions.into_iter().filter(Value::is_object).map(status).collect())
            }
            Ok(Value::Null | Value::String(_) | Value::Object(_)) => Ok(Vec::new()),
            _ => Err(Stop::Forward("corrective actions of another shape")),
        }
    }
}

const ODD_DAY: Stop = Stop::Forward("a day in a form that Python may still read");

/// The day of an incident, which is stored as text. `None` is a text that names no day.
fn day_of(text: &str) -> Result<Option<Date>, Stop> {
    let text = py_strip(text);
    let first: String = text.chars().take(10).collect();
    if let Some(found) = day(&first) {
        return Ok(Some(found));
    }
    if !text.chars().any(char::is_numeric) {
        return Ok(None);
    }
    if text.len() == 10 && text.split('-').map(str::len).eq([4, 2, 2]) && digits_but(text, '-') {
        return Ok(None);
    }
    for (mark, year_first) in [('/', true), ('.', false), ('.', true)] {
        let parts: Vec<&str> = text.split(mark).collect();
        let [first, month, last] = parts[..] else { continue };
        let (year, day_of_month) = if year_first { (first, last) } else { (last, first) };
        if digits_but(text, mark) && year.len() == 4 && [month, day_of_month].iter().all(|part| part.len() == 2) {
            return Ok(day(&format!("{year}-{month}-{day_of_month}")));
        }
    }
    Err(ODD_DAY)
}

fn digits_but(text: &str, mark: char) -> bool {
    text.chars().all(|c| c == mark || c.is_ascii_digit())
}

/// `round(value, 2)` in Python.
fn cents(value: f64) -> Result<f64, Stop> {
    let eighths = value.abs() * 8.0;
    // Only an odd eighth can lie exactly between two hundredths, and Python then takes the even one.
    let rounded = if eighths < 1e15 && eighths.fract() == 0.0 && eighths % 2.0 == 1.0 {
        let hundredths = match eighths % 8.0 {
            1.0 => "12",
            3.0 => "38",
            5.0 => "62",
            _ => "88",
        };
        format!("{}{}.{hundredths}", if value < 0.0 { "-" } else { "" }, value.abs().trunc())
    } else {
        format!("{value:.2}")
    };
    sure(rounded.parse().map_err(|_| Stop::Forward("a rate that is no number"))?)
}

/// `sum()` in Python, which carries the rounding error of every step along.
fn sum(values: impl Iterator<Item = f64>) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = total + value;
        lost += if total.abs() >= value.abs() { (total - next) + value } else { (value - next) + total };
        total = next;
    }
    total + lost
}

/// Cases per so many hours, or nothing when no hours are known.
fn rate(cases: u32, per: u32, hours: f64) -> Result<Option<f64>, Stop> {
    if hours > 0.0 { cents(f64::from(cases) * f64::from(per) / hours).map(Some) } else { Ok(None) }
}

async fn load(pool: &PgPool, project: &str) -> Result<(Vec<Incident>, Vec<Observation>), Stop> {
    let incidents = sqlx::query_as(INCIDENTS).bind(project).fetch_all(pool).await.map_err(failed)?;
    let observations = sqlx::query_as(OBSERVATIONS).bind(project).fetch_all(pool).await.map_err(failed)?;
    Ok((incidents, observations))
}

fn count(found: &mut Map<String, Value>, name: &str) {
    let before = found.get(name).and_then(Value::as_u64).unwrap_or(0);
    found.insert(name.to_owned(), (before + 1).into());
}

fn is_open(status: &str) -> bool {
    ["open", "in_progress"].contains(&status)
}

fn tier(score: i32) -> &'static str {
    match score {
        16.. => "critical",
        11.. => "high",
        6.. => "medium",
        _ => "low",
    }
}

#[derive(Serialize)]
struct Stats {
    total_incidents: usize,
    total_observations: usize,
    open_observations: usize,
    days_without_incident: Option<i64>,
    days_without_incident_status: &'static str,
    unparseable_incident_dates: u32,
    total_days_lost: i64,
    recordable_incidents: u32,
    ltifr: Option<f64>,
    trir: Option<f64>,
    incidents_by_type: Map<String, Value>,
    incidents_by_status: Map<String, Value>,
    observations_by_risk_tier: Map<String, Value>,
    open_corrective_actions: usize,
}

pub async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let (incidents, observations) = load(&ctx.pool, ctx.project()?).await?;
    Reply::json(&stats_of(&incidents, &observations, OffsetDateTime::now_utc().date())?)
}

fn stats_of(incidents: &[Incident], observations: &[Observation], today: Date) -> Result<Stats, Stop> {
    let (mut by_type, mut by_status, mut by_tier) = (Map::new(), Map::new(), Map::new());
    let (mut recordable, mut lost_time, mut unread, mut open_actions) = (0, 0, 0, 0);
    let (mut days_lost, mut hours) = (0, 0.0);
    let mut latest: Option<Date> = None;
    for incident in incidents {
        days_lost += i64::from(incident.days_lost);
        count(&mut by_type, &incident.incident_type);
        count(&mut by_status, &incident.status);
        recordable += u32::from(incident.recordable());
        lost_time += u32::from(incident.lost_time());
        hours += incident.float_hours()?;
        if !incident.incident_date.is_empty() {
            match day_of(&incident.incident_date)? {
                Some(day) => latest = latest.max(Some(day)),
                None => unread += 1,
            }
        }
        open_actions += incident.actions()?.iter().filter(|status| status.as_str().is_some_and(is_open)).count();
    }
    for observation in observations {
        count(&mut by_tier, tier(observation.risk_score));
    }
    Ok(Stats {
        total_incidents: incidents.len(),
        total_observations: observations.len(),
        open_observations: observations.iter().filter(|row| is_open(&row.status)).count(),
        days_without_incident: latest.map(|day| (today - day).whole_days().max(0)),
        days_without_incident_status: match latest {
            Some(_) => "ok",
            None if incidents.is_empty() => "none",
            None => "unconfirmed",
        },
        unparseable_incident_dates: unread,
        total_days_lost: days_lost,
        recordable_incidents: recordable,
        ltifr: rate(lost_time, LTIFR_HOURS, hours)?,
        trir: rate(recordable, TRIR_HOURS, hours)?,
        incidents_by_type: by_type,
        incidents_by_status: by_status,
        observations_by_risk_tier: by_tier,
        open_corrective_actions: open_actions,
    })
}

pub fn weekly(ctx: &Ctx) -> Result<bool, Stop> {
    Ok(ask::one_of(ctx, "period", &["monthly", "weekly"])? == Some("weekly"))
}

fn period_type(weekly: bool) -> &'static str {
    if weekly { "weekly" } else { "monthly" }
}

#[derive(Default)]
struct Bucket {
    incidents: u32,
    observations: u32,
    days_lost: i64,
    hours: f64,
    recordable: u32,
    lost_time: u32,
    /// The place of the period on an axis without gaps, or nothing for the days that could not be read.
    place: Option<i32>,
}

/// The incidents and observations by period. Texts sort like Python's, with "unknown" behind every year.
fn buckets(
    incidents: &[Incident],
    observations: &[Observation],
    weekly: bool,
) -> Result<BTreeMap<String, Bucket>, Stop> {
    fn at(buckets: &mut BTreeMap<String, Bucket>, day: Option<Date>, weekly: bool) -> &mut Bucket {
        let (name, place) = match day {
            None => ("unknown".to_owned(), None),
            Some(day) if weekly => {
                let (year, week, _) = day.to_iso_week_date();
                (format!("{year}-W{week:02}"), Some(day.to_julian_day().div_euclid(7)))
            }
            Some(day) => {
                let month = u8::from(day.month());
                (format!("{:04}-{month:02}", day.year()), Some(day.year() * 12 + i32::from(month)))
            }
        };
        let bucket = buckets.entry(name).or_default();
        bucket.place = place;
        bucket
    }

    let mut found = BTreeMap::new();
    for incident in incidents {
        let bucket = at(&mut found, day_of(&incident.incident_date)?, weekly);
        bucket.incidents += 1;
        bucket.days_lost += i64::from(incident.days_lost);
        bucket.hours += incident.float_hours()?;
        bucket.recordable += u32::from(incident.recordable());
        bucket.lost_time += u32::from(incident.lost_time());
    }
    for observation in observations {
        at(&mut found, Some(day(&observation.created_on).ok_or(ODD_DAY)?), weekly).observations += 1;
    }
    Ok(found)
}

#[derive(Serialize)]
struct Trends<T> {
    period_type: &'static str,
    entries: Vec<T>,
}

#[derive(Serialize)]
struct Period {
    period: String,
    incident_count: u32,
    observation_count: u32,
    days_lost: i64,
}

pub async fn trends(ctx: Ctx, _: Principal) -> Outcome {
    let weekly = weekly(&ctx)?;
    let (incidents, observations) = load(&ctx.pool, ctx.project()?).await?;
    let one = |(period, bucket): (String, Bucket)| Period {
        period,
        incident_count: bucket.incidents,
        observation_count: bucket.observations,
        days_lost: bucket.days_lost,
    };
    let entries = buckets(&incidents, &observations, weekly)?.into_iter().map(one).collect();
    Reply::json(&Trends { period_type: period_type(weekly), entries })
}

#[derive(Serialize)]
struct Rates {
    period: String,
    incident_count: u32,
    observation_count: u32,
    days_lost: i64,
    ltifr: Option<f64>,
    trir: Option<f64>,
    man_hours_total: f64,
    recordable_incidents: u32,
    lost_time_incidents: u32,
}

#[derive(Serialize)]
struct Extended {
    #[serde(flatten)]
    trends: Trends<Rates>,
    rolling_12_month_ltifr: Option<f64>,
    rolling_12_month_trir: Option<f64>,
    current_period_ltifr: Option<f64>,
    current_period_trir: Option<f64>,
    trend_direction: &'static str,
}

pub async fn trends_extended(ctx: Ctx, _: Principal) -> Outcome {
    let weekly = weekly(&ctx)?;
    let (incidents, observations) = load(&ctx.pool, ctx.project()?).await?;
    Reply::json(&extended(buckets(&incidents, &observations, weekly)?, weekly)?)
}

fn extended(buckets: BTreeMap<String, Bucket>, weekly: bool) -> Result<Extended, Stop> {
    // The year that ends with the latest period, as cases over hours and never as a mean of rates.
    let window = if weekly { 52 } else { 12 };
    let last = buckets.values().filter_map(|bucket| bucket.place).max();
    let within = |bucket: &&Bucket| bucket.place.zip(last).is_some_and(|(place, last)| place > last - window);
    let recent: Vec<&Bucket> = buckets.values().filter(within).collect();
    let hours = sum(recent.iter().map(|bucket| bucket.hours));
    let rolling_ltifr = rate(recent.iter().map(|bucket| bucket.lost_time).sum(), LTIFR_HOURS, hours)?;
    let rolling_trir = rate(recent.iter().map(|bucket| bucket.recordable).sum(), TRIR_HOURS, hours)?;

    let one = |(period, bucket): (String, Bucket)| -> Result<Rates, Stop> {
        Ok(Rates {
            period,
            incident_count: bucket.incidents,
            observation_count: bucket.observations,
            days_lost: bucket.days_lost,
            ltifr: rate(bucket.lost_time, LTIFR_HOURS, bucket.hours)?,
            trir: rate(bucket.recordable, TRIR_HOURS, bucket.hours)?,
            man_hours_total: cents(bucket.hours)?,
            recordable_incidents: bucket.recordable,
            lost_time_incidents: bucket.lost_time,
        })
    };
    let entries: Vec<Rates> = buckets.into_iter().map(one).collect::<Result<_, Stop>>()?;
    let dated = || entries.iter().rev().filter(|entry| entry.period != "unknown");
    let mut latest: Vec<f64> = dated().filter_map(|entry| entry.ltifr).take(3).collect();
    latest.reverse();
    Ok(Extended {
        rolling_12_month_ltifr: rolling_ltifr,
        rolling_12_month_trir: rolling_trir,
        current_period_ltifr: dated().next().and_then(|entry| entry.ltifr),
        current_period_trir: dated().next().and_then(|entry| entry.trir),
        trend_direction: direction(&latest),
        trends: Trends { period_type: period_type(weekly), entries },
    })
}

/// The slope through the last three rates. A falling rate is the good direction.
fn direction(rates: &[f64]) -> &'static str {
    if rates.len() < 3 {
        return "unknown";
    }
    let mean = sum(rates.iter().copied()) / 3.0;
    let slope = sum([-1.0, 0.0, 1.0].iter().zip(rates).map(|(x, rate)| x * (rate - mean))) / 2.0;
    if slope < -0.2 {
        "improving"
    } else if slope > 0.2 {
        "declining"
    } else {
        "stable"
    }
}

/// The first and the last day that count.
pub fn period(ctx: &Ctx) -> Result<(Option<Date>, Option<Date>), Stop> {
    Ok((ask::day(ctx, "period_start")?, ask::day(ctx, "period_end")?))
}

#[derive(Serialize)]
struct Indicators<'a> {
    project_id: &'a str,
    #[serde(serialize_with = "written")]
    period_start: Option<Date>,
    #[serde(serialize_with = "written")]
    period_end: Option<Date>,
    leading: Leading,
    lagging: Lagging,
}

fn written<S: Serializer>(day: &Option<Date>, serializer: S) -> Result<S::Ok, S::Error> {
    day.map(|day| day.to_string()).serialize(serializer)
}

#[derive(Serialize)]
struct Leading {
    near_misses_reported: usize,
    observations_total: usize,
    observations_open: usize,
    observations_closed: usize,
    corrective_actions_total: usize,
    corrective_actions_open: usize,
    corrective_actions_closed: usize,
    corrective_action_close_rate: Option<Num>,
}

#[derive(Serialize)]
struct Lagging {
    total_incidents: usize,
    recordable_incidents: usize,
    lost_time_incidents: usize,
    total_days_lost: i64,
    total_hours_worked: Num,
    trir: Option<Num>,
    ltifr: Option<Num>,
    severity_rate: Option<Num>,
}

fn whole(number: usize) -> Num {
    Num::new(number as u128, 0)
}

fn exact_rate(cases: Num, per: u32, hours: Num) -> Result<Option<Num>, Stop> {
    if !hours.is_positive() {
        return Ok(None);
    }
    cases.times(Num::new(per.into(), 0))?.over(hours)?.round(2).map(Some)
}

pub async fn indicators(ctx: Ctx, _: Principal) -> Outcome {
    let (start, end) = period(&ctx)?;
    let project = ctx.project()?;
    let (incidents, observations) = load(&ctx.pool, project).await?;
    // A row without a day only counts when no period was asked for.
    let within = |day: Option<Date>| match day {
        None => start.is_none() && end.is_none(),
        Some(day) => start.is_none_or(|start| day >= start) && end.is_none_or(|end| day <= end),
    };
    // Python reads every row before it leaves any out.
    let mut counted = Vec::new();
    for incident in &incidents {
        let (day, hours, actions) = (day_of(&incident.incident_date)?, incident.exact_hours()?, incident.actions()?);
        if within(day) {
            counted.push((incident, hours, actions));
        }
    }
    let mut seen = Vec::new();
    for observation in &observations {
        if within(Some(day(&observation.created_on).ok_or(ODD_DAY)?)) {
            seen.push(observation);
        }
    }

    let actions: Vec<&Value> = counted.iter().flat_map(|(_, _, actions)| actions).filter(|a| truthy(a)).collect();
    let with_status = |statuses: &[&str]| {
        actions.iter().filter(|status| status.as_str().is_some_and(|status| statuses.contains(&status))).count()
    };
    let closed = with_status(&["completed", "closed", "verified"]);
    let near_misses = counted.iter().filter(|(incident, ..)| incident.incident_type == "near_miss").count()
        + seen.iter().filter(|row| row.observation_type == "near_miss").count();
    let mut hours = Num::ZERO;
    for (_, more, _) in &counted {
        hours = hours.plus(*more)?;
    }
    let recordable = counted.iter().filter(|(incident, ..)| incident.recordable()).count();
    let lost_time = counted.iter().filter(|(incident, ..)| incident.lost_time()).count();
    let days_lost: i64 = counted.iter().map(|(incident, ..)| i64::from(incident.days_lost)).sum();
    let days = Num::read(&days_lost.to_string())?.unwrap_or(Num::ZERO);
    Reply::json(&Indicators {
        project_id: project,
        period_start: start,
        period_end: end,
        leading: Leading {
            near_misses_reported: near_misses,
            observations_total: seen.len(),
            observations_open: seen.iter().filter(|row| is_open(&row.status)).count(),
            observations_closed: seen.iter().filter(|row| row.status == "closed").count(),
            corrective_actions_total: actions.len(),
            corrective_actions_open: with_status(&["open", "in_progress"]),
            corrective_actions_closed: closed,
            corrective_action_close_rate: match actions.len() {
                0 => None,
                all => Some(whole(closed).over(whole(all))?.round(4)?),
            },
        },
        lagging: Lagging {
            total_incidents: counted.len(),
            recordable_incidents: recordable,
            lost_time_incidents: lost_time,
            total_days_lost: days_lost,
            total_hours_worked: hours,
            trir: exact_rate(whole(recordable), TRIR_HOURS, hours)?,
            ltifr: exact_rate(whole(lost_time), LTIFR_HOURS, hours)?,
            severity_rate: exact_rate(days, LTIFR_HOURS, hours)?,
        },
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days() {
        for (text, wanted) in [
            ("2026-05-01", Some("2026-05-01")),
            (" 2026-05-01T08:15:00+00:00", Some("2026-05-01")),
            ("01.05.2026", Some("2026-05-01")),
            ("2026.05.01", Some("2026-05-01")),
            ("2026/05/01", Some("2026-05-01")),
            ("2026-02-30", None),
            ("9999-99-99", None),
            ("30.02.2026", None),
            ("unknown", None),
            ("", None),
        ] {
            assert_eq!(day_of(text).unwrap().map(|day| day.to_string()).as_deref(), wanted, "{text}");
        }
        for unsure in ["20260501", "2026-W18-5", "01/05/2026", "1.5.2026", "2026-13-01T00:00"] {
            assert!(day_of(unsure).is_err(), "{unsure}");
        }
    }

    #[test]
    fn rates_round_as_python_does() {
        for (value, wanted) in [
            (0.125, 0.12),
            (1.375, 1.38),
            (2.625, 2.62),
            (0.875, 0.88),
            (2.675, 2.67),
            (1.005, 1.0),
            (100.0 / 3.0, 33.33),
        ] {
            assert_eq!(cents(value).unwrap(), wanted, "{value}");
        }
        assert_eq!(rate(1, TRIR_HOURS, 0.0).unwrap(), None);
    }

    #[test]
    fn directions() {
        assert_eq!(direction(&[1.0, 2.0]), "unknown");
        assert_eq!(direction(&[1.0, 5.0, 1.3]), "stable");
        assert_eq!(direction(&[1.0, 1.0, 1.5]), "declining");
        assert_eq!(direction(&[1.5, 9.0, 1.0]), "improving");
    }
}
