//! What a person or a machine is booked for, week by week or month by month, against what is there
//! and what it costs.

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Id, failed, plain},
};
use rust_decimal::Decimal;
use serde::Serialize;
use sqlx::FromRow;
use time::{Date, OffsetDateTime};

use crate::{
    planning::{OPEN, numbers, shaped},
    reads::moment_asked,
    written,
};

const RESOURCE: &str = "SELECT capacity_percent, default_cost_rate FROM oe_resources_resource WHERE id = $1";
/// Python reads the bookings in no order, and the sums depend on it. So this has none either, and is
/// written so that the database reads the table the same way.
const BOOKINGS: &str = "SELECT a.id, a.project_id, (extract(epoch FROM a.start_at) * 1000000)::bigint AS begins, \
     (extract(epoch FROM a.end_at) * 1000000)::bigint AS ends, \
     COALESCE(a.units, a.allocation_percent, 0)::float8 AS units, a.unit_kind, a.cost_rate, \
     (SELECT c.curve_type FROM oe_resources_assignment_curve c WHERE c.assignment_id = a.id) AS curve_type, \
     (SELECT c.manual_weights::text FROM oe_resources_assignment_curve c WHERE c.assignment_id = a.id) AS manual_weights \
     FROM oe_resources_assignment a \
     WHERE a.resource_id = $1 AND a.start_at < to_timestamp($3::bigint) AND a.end_at > to_timestamp($2::bigint) \
     AND a.status || '' IN ('proposed', 'confirmed', 'in_progress')";
const RATES: &str = "SELECT rate, effective_from, effective_to FROM oe_resources_rate \
     WHERE resource_id = $1 AND COALESCE(NULLIF(rate_type, ''), 'cost') = $2 ORDER BY effective_from, created_at, id";
const CLOSED: &str = "SELECT (extract(epoch FROM start_at) * 1000000)::bigint, \
     (extract(epoch FROM end_at) * 1000000)::bigint FROM oe_resources_availability_window \
     WHERE resource_id = $1 AND window_type IN ('unavailable', 'holiday', 'sick') \
     AND end_at >= to_timestamp($2::bigint) AND start_at <= to_timestamp($3::bigint)";

const DAY: i64 = 86_400;
const MICROS: i64 = 1_000_000;
const MOST_BUCKETS: usize = 60;
const LARGE: Stop = Stop::Forward("a cost beyond the exact range");

pub(crate) fn declare(module: Module) -> Module {
    let access = Access::NoProject {
        permission: Some("resources.read"),
        reason: "the register of the company; bookings of projects the user may not open are left out",
    };
    module.get(
        "resource_histogram_view",
        "/api/v1/resources/resources/{resource_id}/histogram",
        access,
        State::On,
        histogram,
    )
}

#[derive(FromRow)]
struct Booked {
    id: String,
    project_id: Option<String>,
    begins: i64,
    ends: i64,
    units: f64,
    unit_kind: Option<String>,
    cost_rate: Money,
    curve_type: Option<String>,
    manual_weights: Option<String>,
}

#[derive(FromRow)]
struct Rate {
    rate: Money,
    effective_from: Date,
    effective_to: Option<Date>,
}

/// How a booking is spread over its time.
struct Spread {
    curve: String,
    weights: Vec<f64>,
}

impl Spread {
    fn new(curve: Option<&str>, weights: Option<&str>) -> Result<Self, Stop> {
        let weights: Option<Vec<f64>> = weights.map(shaped).transpose()?.flatten();
        Ok(Self { curve: curve.unwrap_or("flat").to_owned(), weights: weights.unwrap_or_default() })
    }

    /// The share before the point `t` of the time.
    fn before(&self, t: f64) -> f64 {
        if t <= 0.0 {
            return 0.0;
        }
        if t >= 1.0 {
            return 1.0;
        }
        match self.curve.as_str() {
            "front_load" => 2.0 * t - t * t,
            "back_load" => t * t,
            "bell" if t <= 0.5 => 2.0 * t * t,
            "bell" => 1.0 - 2.0 * (1.0 - t) * (1.0 - t),
            _ => t,
        }
    }

    /// The share between two points of the time.
    fn between(&self, from: f64, to: f64) -> Result<f64, Stop> {
        let share = by_weights(&self.weights, from, to)?;
        if share > 0.0 {
            return Ok(share);
        }
        match self.curve.as_str() {
            "front_load" | "back_load" | "bell" => Ok(self.before(to) - self.before(from)),
            _ => Ok(to - from),
        }
    }
}

/// The share of weights that split the time evenly. Python adds them up without any error, so
/// weights whose plain sum has one are left to it.
#[allow(clippy::cast_precision_loss)]
fn by_weights(weights: &[f64], from: f64, to: f64) -> Result<f64, Stop> {
    let mut total = 0.0_f64;
    for weight in weights.iter().map(|weight| weight.max(0.0)) {
        let sum = total + weight;
        let part = sum - total;
        if (total - (sum - part)) + (weight - part) != 0.0 {
            return Err(Stop::Forward("weights that do not add up exactly"));
        }
        total = sum;
    }
    if weights.is_empty() || total <= 0.0 || to <= from {
        return Ok(0.0);
    }
    let width = 1.0 / weights.len() as f64;
    let mut share = 0.0;
    for (at, weight) in weights.iter().enumerate() {
        let inside = to.min((at + 1) as f64 * width) - from.max(at as f64 * width);
        if inside > 0.0 {
            share += (weight.max(0.0) / total) * (inside / width);
        }
    }
    Ok(share)
}

/// Seconds as Python's `timestamp()` gives them.
#[allow(clippy::cast_precision_loss)]
fn seconds(micros: i64) -> f64 {
    micros as f64 / 1e6
}

/// The share of a booking that falls between two moments, all in microseconds.
fn share(booking: &Booked, spread: &Spread, from: i64, to: i64) -> Result<f64, Stop> {
    let (begins, ends) = (seconds(booking.begins), seconds(booking.ends));
    let span = ends - begins;
    let (from, to) = (begins.max(seconds(from)), ends.min(seconds(to)));
    if span <= 0.0 || to <= from {
        return Ok(0.0);
    }
    spread.between((from - begins) / span, (to - begins) / span)
}

/// The moment in seconds, from the one form `moment_asked` lets through.
fn moment(text: &str) -> Result<i64, Stop> {
    const ODD: Stop = Stop::Forward("a moment in another form");
    let day = oe_core::text::day(&text[..10]).filter(|day| day.year() < 9990).ok_or(ODD)?;
    let two = |at: usize| text[at..at + 2].parse::<u8>().map_err(|_| ODD);
    let time = day.with_hms(two(11)?, two(14)?, two(17)?).map_err(|_| ODD)?;
    Ok(time.assume_utc().unix_timestamp())
}

fn at(seconds: i64) -> Result<OffsetDateTime, Stop> {
    OffsetDateTime::from_unix_timestamp(seconds).map_err(|_| Stop::Forward("a moment out of range"))
}

fn text_of(moment: OffsetDateTime) -> String {
    format!("{}T{:02}:{:02}:{:02}Z", written(moment.date()), moment.hour(), moment.minute(), moment.second())
}

/// The columns from `start` to `end`, the last one cut off at the end.
fn columns(start: i64, end: i64, days: i64) -> Vec<(i64, i64)> {
    let mut from = start;
    let mut columns = Vec::new();
    while from < end && columns.len() < MOST_BUCKETS {
        let to = (from + days * DAY).min(end);
        columns.push((from, to));
        from = to;
    }
    columns
}

/// The rate that holds on a day: the latest to have begun and not ended yet, else the one given.
fn in_force(rates: &[Rate], day: Date, otherwise: Decimal) -> Decimal {
    let mut best: Option<&Rate> = None;
    for rate in rates {
        let holds = rate.effective_from <= day && rate.effective_to.is_none_or(|end| day < end);
        if holds && best.is_none_or(|best| rate.effective_from > best.effective_from) {
            best = Some(rate);
        }
    }
    best.map_or(otherwise, |rate| rate.rate.0)
}

/// The number as Python's `Decimal(str(number))`.
fn exact(number: f64) -> Result<Decimal, Stop> {
    if !plain(number) {
        return Err(Stop::Forward("a number Python writes its own way"));
    }
    Decimal::from_str_exact(&number.to_string()).map_err(|_| LARGE)
}

#[derive(Serialize)]
struct Part<'a> {
    assignment_id: &'a str,
    project_id: Option<&'a str>,
    units: f64,
    unit_kind: &'a str,
}

#[derive(Serialize)]
struct Cell<'a> {
    bucket_index: usize,
    start: String,
    end: String,
    label: String,
    demand_units: f64,
    demand_cost: Money,
    available: Option<f64>,
    capacity_unknown: bool,
    over_allocated: bool,
    bookings: Vec<Part<'a>>,
}

#[derive(Serialize)]
struct Histogram<'a> {
    resource_id: Id,
    bucket: &'a str,
    capacity_units: Option<f64>,
    peak_demand: f64,
    over_allocated_buckets: usize,
    cells: Vec<Cell<'a>>,
}

/// Hours of a working day: digits with at most one point, more than 0 and up to 24.
fn hours_asked(ctx: &Ctx) -> Result<f64, Stop> {
    let Some(value) = ctx.query("hours_per_day") else { return Ok(8.0) };
    let simple = value.len() < 10
        && value.starts_with(|first: char| first.is_ascii_digit())
        && value.ends_with(|last: char| last.is_ascii_digit())
        && value.bytes().all(|byte| byte.is_ascii_digit() || byte == b'.');
    let hours = value.parse().ok().filter(|hours: &f64| simple && *hours > 0.0 && *hours <= 24.0);
    hours.ok_or(Stop::Forward("hours of a day that Python judges"))
}

async fn histogram(ctx: Ctx, user: Principal) -> Outcome {
    let resource = ctx.id("resource_id")?;
    let start = moment(ask::required(moment_asked(&ctx, "start")?)?)?;
    let end = moment(ask::required(moment_asked(&ctx, "end")?)?)?;
    let bucket = ask::one_of(&ctx, "bucket", &["week", "month"])?.unwrap_or("week");
    let kind = ask::text(&ctx, "rate_type", 0, 16)?.unwrap_or("cost");
    let hours = hours_asked(&ctx)?;
    if end <= start {
        return Err(Stop::Forward("a window that ends before it starts"));
    }
    let known: Option<(Option<i32>, Money)> =
        sqlx::query_as(RESOURCE).bind(resource).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let (capacity, default_rate) = known.ok_or(Stop::Forward("no such resource"))?;
    let capacity = capacity.map(f64::from);
    let columns = columns(start, end, if bucket == "month" { 30 } else { 7 });
    let last = columns.last().map_or(end, |column| column.1);

    let mut booked: Vec<Booked> =
        sqlx::query_as(BOOKINGS).bind(resource).bind(start).bind(last).fetch_all(&ctx.pool).await.map_err(failed)?;
    if !user.is_admin() {
        let asked: Vec<&str> = booked.iter().filter_map(|booking| booking.project_id.as_deref()).collect();
        let open: Vec<String> =
            sqlx::query_scalar(OPEN).bind(&asked).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?;
        booked.retain(|booking| booking.project_id.as_ref().is_none_or(|project| open.contains(project)));
    }
    let spreads = booked
        .iter()
        .map(|booking| Spread::new(booking.curve_type.as_deref(), booking.manual_weights.as_deref()))
        .collect::<Result<Vec<_>, Stop>>()?;
    let rates: Vec<Rate> =
        sqlx::query_as(RATES).bind(resource).bind(kind).fetch_all(&ctx.pool).await.map_err(failed)?;
    let closed: Vec<(i64, i64)> =
        sqlx::query_as(CLOSED).bind(resource).bind(start).bind(last).fetch_all(&ctx.pool).await.map_err(failed)?;

    let mut cells = Vec::with_capacity(columns.len());
    for (index, (from, to)) in columns.into_iter().enumerate() {
        let (begins, ends) = (from * MICROS, to * MICROS);
        let day = at(from)?;
        let worked = exact((seconds(ends) - seconds(begins)) / 86_400.0 * hours)?;
        let (mut demand, mut cost, mut bookings) = (0.0, Decimal::ZERO, Vec::new());
        for (booking, spread) in booked.iter().zip(&spreads) {
            if booking.begins >= ends || begins >= booking.ends {
                continue;
            }
            let units = booking.units * share(booking, spread, begins, ends)?;
            if units == 0.0 {
                continue;
            }
            demand += units;
            let own = if booking.cost_rate.0.is_zero() { default_rate.0 } else { booking.cost_rate.0 };
            let price = in_force(&rates, day.date(), own);
            let part = exact(units)?.checked_mul(worked).and_then(|spent| spent.checked_mul(price)).ok_or(LARGE)?;
            cost = cost.checked_add(part).ok_or(LARGE)?;
            bookings.push(Part {
                assignment_id: &booking.id,
                project_id: booking.project_id.as_deref(),
                units,
                unit_kind: booking.unit_kind.as_deref().filter(|kind| !kind.is_empty()).unwrap_or("labor"),
            });
        }
        numbers([demand])?;
        let shut = closed.iter().any(|(first, last)| *first < ends && begins < *last);
        let month = day.month().to_string();
        cells.push(Cell {
            bucket_index: index,
            start: text_of(day),
            end: text_of(at(to)?),
            label: format!("{} {:02}", &month[..3], day.day()),
            demand_units: demand,
            demand_cost: Money(cost).round(2),
            available: capacity.map(|capacity| if shut { 0.0 } else { capacity }),
            capacity_unknown: capacity.is_none(),
            over_allocated: capacity.is_some_and(|capacity| demand > capacity),
            bookings,
        });
    }
    Reply::json(&Histogram {
        resource_id: Id(resource.to_owned()),
        bucket,
        capacity_units: capacity,
        peak_demand: cells.iter().map(|cell| cell.demand_units).fold(0.0, f64::max),
        over_allocated_buckets: cells.iter().filter(|cell| cell.over_allocated).count(),
        cells,
    })
}

#[cfg(test)]
#[allow(clippy::float_cmp)]
mod tests {
    use time::Month;

    use super::*;

    fn spread(curve: &str, weights: &[f64]) -> Spread {
        Spread { curve: curve.to_owned(), weights: weights.to_vec() }
    }

    #[test]
    fn a_curve_only_moves_the_work() {
        for curve in ["flat", "front_load", "back_load", "bell", "other"] {
            let curve = spread(curve, &[]);
            assert_eq!(curve.between(0.0, 0.5).unwrap() + curve.between(0.5, 1.0).unwrap(), 1.0);
        }
        assert_eq!(spread("front_load", &[]).between(0.0, 0.5).unwrap(), 0.75);
        assert_eq!(spread("bell", &[]).between(0.0, 0.25).unwrap(), 0.125);
        assert_eq!(spread("bell", &[1.0, 3.0]).between(0.0, 0.5).unwrap(), 0.25);
        assert_eq!(spread("flat", &[0.0, -2.0]).between(0.0, 0.5).unwrap(), 0.5);
        assert!(spread("flat", &[0.1, 0.2, 0.3]).between(0.0, 0.5).is_err());
    }

    #[test]
    fn columns_of_a_window() {
        let start = moment("2026-05-01T00:00:00Z").unwrap();
        assert_eq!(
            columns(start, start + 10 * DAY, 7),
            [(start, start + 7 * DAY), (start + 7 * DAY, start + 10 * DAY)]
        );
        assert_eq!(columns(start, start + 9_000 * DAY, 30).len(), MOST_BUCKETS);
        assert_eq!(text_of(at(start + 3_661).unwrap()), "2026-05-01T01:01:01Z");
    }

    #[test]
    fn the_rate_of_a_day() {
        let day = |month, day| Date::from_calendar_date(2026, month, day).unwrap();
        let rate =
            |rate: i64, from, to| Rate { rate: Money(Decimal::from(rate)), effective_from: from, effective_to: to };
        let rates =
            [rate(0, day(Month::January, 1), Some(day(Month::March, 31))), rate(150, day(Month::April, 1), None)];
        let other = Decimal::from(9);
        assert_eq!(in_force(&rates, day(Month::March, 30), other), Decimal::ZERO);
        assert_eq!(in_force(&rates, day(Month::March, 31), other), other);
        assert_eq!(in_force(&rates, day(Month::April, 1), other), Decimal::from(150));
    }
}
