//! Thousands of possible outcomes of a register, and what they add up to (`risk/mc_core.py`).
//! Python draws without a seed, so two runs are alike only where no risk has a range.

use std::collections::HashSet;

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{one_of, whole},
    json::dumps,
    num::float_of,
    stored::{failed, plain},
    text::py_strip,
    write::{Event, new_id},
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::figures::{CURRENCY, LINES, cents, drawn_on, simulation, usual};

const RISKS: &str = "\
    SELECT r.id, r.code, r.status, r.probability, r.probability_score, r.impact_cost, r.impact_schedule_days, \
           r.currency, r.cost_p10::float8 AS cost_p10, r.cost_p50::float8 AS cost_p50, \
           r.cost_p90::float8 AS cost_p90, r.schedule_p10::float8 AS schedule_p10, \
           r.schedule_p50::float8 AS schedule_p50, r.schedule_p90::float8 AS schedule_p90 \
      FROM oe_risk_register r WHERE r.project_id = $1 ORDER BY r.created_at, r.id";
/// More draws than this would hold up the other requests.
const MOST_DRAWS: usize = 20_000_000;
const BINS: usize = 10;

pub struct Settings {
    iterations: usize,
    mode: String,
    confidence: usize,
    low: f64,
    high: f64,
}

fn share(most: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|share| (0.0..=most).contains(share) && plain(*share))
}

impl Input for Settings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let iterations = fields.get("iterations", whole(1000, 100_000))?.or(10_000)?;
        Ok(Self {
            iterations: usize::try_from(iterations).unwrap_or(10_000),
            mode: fields.get("mode", one_of(&["cost", "schedule", "both"]))?.or("both".to_owned())?,
            confidence: usize::try_from(fields.get("confidence", whole(50, 99))?.or(80)?).unwrap_or(80),
            low: fields.get("range_low_pct", share(90.0))?.or(0.0)?,
            high: fields.get("range_high_pct", share(300.0))?.or(0.0)?,
        })
    }
}

#[derive(FromRow)]
struct Row {
    id: String,
    code: String,
    status: String,
    probability: String,
    probability_score: Option<i32>,
    impact_cost: String,
    impact_schedule_days: i32,
    currency: String,
    cost_p10: Option<f64>,
    cost_p50: Option<f64>,
    cost_p90: Option<f64>,
    schedule_p10: Option<f64>,
    schedule_p50: Option<f64>,
    schedule_p90: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq)]
struct Triple {
    low: f64,
    mode: f64,
    high: f64,
}

impl Triple {
    fn new(low: Option<f64>, mode: Option<f64>, high: Option<f64>, fallback: f64) -> Self {
        let (low, mode, high) = (low.unwrap_or(fallback), mode.unwrap_or(fallback), high.unwrap_or(fallback));
        let (low, high) = if high < low { (high, low) } else { (low, high) };
        Self { low, mode: mode.max(low).min(high), high }
    }

    /// Give a single value the chosen range. Tells whether it was one.
    fn widened(self, low: f64, high: f64) -> (Self, bool) {
        if self.high > self.low || self.mode <= 0.0 {
            return (self, false);
        }
        if low <= 0.0 && high <= 0.0 {
            return (self, true);
        }
        let value = self.mode;
        (Self { low: value * (1.0 - low / 100.0), mode: value, high: value * (1.0 + high / 100.0) }, true)
    }

    /// `random.triangular(low, high, mode)`.
    fn draw(self, dice: &mut Dice) -> f64 {
        if self.high <= self.low {
            return self.mode;
        }
        let (mut chance, mut turn) = (dice.roll(), (self.mode - self.low) / (self.high - self.low));
        let (mut low, mut high) = (self.low, self.high);
        if chance > turn {
            (chance, turn) = (1.0 - chance, 1.0 - turn);
            (low, high) = (high, low);
        }
        low + (high - low) * (chance * turn).sqrt()
    }
}

/// Counts here stay far below the 53 bits a float holds.
#[allow(clippy::cast_precision_loss)]
const fn number(count: usize) -> f64 {
    count as f64
}

/// The whole part of a number that is not negative and fits.
#[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
const fn floor(value: f64) -> usize {
    value as usize
}

/// A rounded number, which may be below zero.
#[allow(clippy::cast_possible_truncation)]
const fn counted(value: f64) -> i64 {
    value as i64
}

/// SplitMix64, started from the random bits of a new id.
struct Dice(u64);

impl Dice {
    fn new() -> Self {
        let digits = new_id().replace('-', "");
        // The version and the variant are in the middle, so take both ends.
        let half = |part: &str| u64::from_str_radix(part, 16).unwrap_or(0);
        Self((half(&digits[..12]) << 16) ^ half(&digits[20..]))
    }

    /// At least 0 and below 1.
    fn roll(&mut self) -> f64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut bits = self.0;
        bits = (bits ^ (bits >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        bits = (bits ^ (bits >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        bits ^= bits >> 31;
        number((bits >> 11) as usize) / number(1 << 53)
    }
}

/// How much of a risk the register still carries.
fn weight(status: &str, chance: f64, drawn: bool) -> f64 {
    let status = py_strip(status).to_lowercase();
    if drawn || status == "closed" {
        0.0
    } else if status == "occurred" {
        1.0
    } else {
        chance
    }
}

struct Risk {
    cost: Triple,
    days: Triple,
    cost_weight: f64,
    days_weight: f64,
    is_point: bool,
}

fn read(row: &Row, drawn: &HashSet<String>, asked: &Settings) -> Result<Risk, Stop> {
    let chance = match row.probability_score {
        Some(score) => f64::from(score) / 5.0,
        None => float_of(usual(&row.probability)?)?.unwrap_or(0.0),
    };
    let chance = chance.clamp(0.0, 1.0);
    let impact = float_of(&row.impact_cost)?.unwrap_or(0.0);
    let cost = Triple::new(row.cost_p10, row.cost_p50, row.cost_p90, impact);
    let delay = f64::from(row.impact_schedule_days);
    let days = Triple::new(row.schedule_p10, row.schedule_p50, row.schedule_p90, delay);
    let (cost, cost_point) = cost.widened(asked.low, asked.high);
    let (days, days_point) = days.widened(asked.low, asked.high);
    Ok(Risk {
        cost,
        days,
        cost_weight: weight(&row.status, chance, drawn.contains(&row.id)),
        days_weight: weight(&row.status, chance, false),
        is_point: cost_point && asked.mode != "schedule" || days_point && asked.mode != "cost",
    })
}

/// The totals of every run and the sums of every risk.
struct Sums {
    totals: Vec<f64>,
    of_risk: Vec<f64>,
}

impl Sums {
    fn new(runs: usize, risks: usize) -> Self {
        Self { totals: Vec::with_capacity(runs), of_risk: vec![0.0; risks] }
    }
}

fn run(risks: &[Risk], asked: &Settings) -> (Sums, Sums) {
    let (with_cost, with_days) = (asked.mode != "schedule", asked.mode != "cost");
    let (mut cost, mut days) = (Sums::new(asked.iterations, risks.len()), Sums::new(asked.iterations, risks.len()));
    let mut dice = Dice::new();
    for _ in 0..asked.iterations {
        let (mut cost_total, mut days_total) = (0.0, 0.0);
        for (at, risk) in risks.iter().enumerate() {
            if with_cost && risk.cost_weight > 0.0 {
                let part = risk.cost.draw(&mut dice) * risk.cost_weight;
                cost_total += part;
                cost.of_risk[at] += part;
            }
            if with_days && risk.days_weight > 0.0 {
                let part = risk.days.draw(&mut dice) * risk.days_weight;
                days_total += part;
                days.of_risk[at] += part;
            }
        }
        cost.totals.push(cost_total);
        days.totals.push(days_total);
    }
    (cost, days)
}

fn quantile(sorted: &[f64], share: f64) -> f64 {
    let place = share * number(sorted.len() - 1);
    let low = floor(place);
    let high = (low + 1).min(sorted.len() - 1);
    sorted[low] + (sorted[high] - sorted[low]) * (place - number(low))
}

fn bin(lower: f64, upper: f64, count: usize) -> Result<Value, Stop> {
    Ok(json!({"lower": cents(lower)?, "upper": cents(upper)?, "count": count}))
}

fn histogram(sorted: &[f64]) -> Result<Vec<Value>, Stop> {
    let (Some(low), Some(high)) = (sorted.first(), sorted.last()) else { return Ok(Vec::new()) };
    if high <= low {
        return Ok(vec![bin(*low, *high, sorted.len())?]);
    }
    let width = (high - low) / number(BINS);
    let mut counts = [0usize; BINS];
    for total in sorted {
        counts[floor((total - low) / width).min(BINS - 1)] += 1;
    }
    let bin = |(at, count)| bin(low + number(at) * width, low + number(at + 1) * width, count);
    counts.into_iter().enumerate().map(bin).collect()
}

/// The risks by what they add on average, the largest first.
fn tornado(rows: &[Row], sums: &[f64], runs: usize) -> Result<Vec<Value>, Stop> {
    let mut bars = Vec::new();
    for (row, sum) in rows.iter().zip(sums) {
        let mean = sum / number(runs);
        if mean > 0.0 {
            bars.push((cents(mean)?, row));
        }
    }
    bars.sort_by(|a, b| b.0.total_cmp(&a.0));
    Ok(bars.into_iter().map(|(mean, row)| json!({"risk_id": row.id, "code": row.code, "contribution": mean})).collect())
}

/// The record Python stores, with its fields in Python's order.
fn result(rows: &[Row], risks: &[Risk], asked: &Settings, currency: &str) -> Result<Value, Stop> {
    let (with_cost, with_days) = (asked.mode != "schedule", asked.mode != "cost");
    let mut currencies = HashSet::new();
    for (row, risk) in rows.iter().zip(risks) {
        let code = py_strip(&row.currency);
        if risk.cost_weight > 0.0 && risk.cost.low.max(risk.cost.mode).max(risk.cost.high) > 0.0 && !code.is_empty() {
            currencies.insert(code);
        }
    }
    // Totals over several currencies say nothing, so they are not told.
    let mixed = currencies.len() > 1;
    let (mut cost, mut days) = run(risks, asked);
    cost.totals.sort_by(f64::total_cmp);
    days.totals.sort_by(f64::total_cmp);

    let levels = [50, 80, 90, 95, asked.confidence].map(|level| number(level) / 100.0);
    let (mut costs, mut delays) = ([const { Value::Null }; 5], [const { Value::Null }; 5]);
    for (at, level) in levels.into_iter().enumerate() {
        if risks.is_empty() {
            break;
        }
        if with_cost && !mixed {
            costs[at] = cents(quantile(&cost.totals, level))?.into();
        }
        if with_days {
            delays[at] = counted(quantile(&days.totals, level).round_ties_even()).into();
        }
    }
    let shown = if with_cost && !mixed {
        Some(&cost)
    } else if with_days {
        Some(&days)
    } else {
        None
    };
    let (bins, bars) = match shown.filter(|_| !risks.is_empty()) {
        Some(sums) => (histogram(&sums.totals)?, tornado(rows, &sums.of_risk, asked.iterations)?),
        None => (Vec::new(), Vec::new()),
    };
    let mut fields = Map::new();
    let mut put = |name: &str, value: Value| fields.insert(name.to_owned(), value);
    put("iterations", asked.iterations.into());
    put("risk_count", risks.len().into());
    put("mode", asked.mode.as_str().into());
    for (name, value) in ["p50_cost", "p80_cost", "p90_cost", "p95_cost", "target_cost"].into_iter().zip(costs) {
        put(name, value);
    }
    let names =
        ["p50_schedule_days", "p80_schedule_days", "p90_schedule_days", "p95_schedule_days", "target_schedule_days"];
    for (name, value) in names.into_iter().zip(delays) {
        put(name, value);
    }
    put("point_estimate_risks", risks.iter().filter(|risk| risk.is_point).count().into());
    put("histogram_bins", bins.into());
    put("tornado", bars.into());
    put("currency", currency.into());
    put("mixed_currency", mixed.into());
    put("confidence", asked.confidence.into());
    put("range_low_pct", asked.low.into());
    put("range_high_pct", asked.high.into());
    Ok(Value::Object(fields))
}

pub async fn simulate(ctx: Ctx, _: Principal, asked: Settings, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let rows: Vec<Row> = sqlx::query_as(RISKS).bind(&project).fetch_all(change.db()).await.map_err(failed)?;
    if rows.len().saturating_mul(asked.iterations) > MOST_DRAWS {
        return Err(Stop::Forward("a simulation of very many draws"));
    }
    let currency: Option<String> =
        sqlx::query_scalar(CURRENCY).bind(&project).fetch_optional(change.db()).await?.flatten();
    let mut drawn = HashSet::new();
    if asked.mode != "schedule" && !rows.is_empty() {
        let lines: Vec<String> = sqlx::query_scalar(LINES).bind(&project).fetch_all(change.db()).await?;
        for line in &lines {
            drawn_on(line, &mut drawn)?;
        }
    }
    let risks = rows.iter().map(|row| read(row, &drawn, &asked)).collect::<Result<Vec<_>, _>>()?;
    let stored = dumps(&result(&rows, &risks, &asked, currency.as_deref().unwrap_or(""))?);
    let reply = Reply::json(&simulation(&stored)?)?;
    let history = History::Silent("Python writes none for this");
    if rows.is_empty() {
        return Ok(change.done(reply, history, Events::Silent("there is nothing to simulate")));
    }
    let query = "UPDATE oe_risk_register SET last_simulation = $1::text::json, updated_at = clock_timestamp() \
                  WHERE project_id = $2";
    sqlx::query(query).bind(&stored).bind(&project).execute(change.db()).await?;
    let event = Event {
        name: "risk.simulation.completed",
        source_module: "oe_risk",
        object: format!("project:{project}"),
        data: json!({
            "project_id": project,
            "iterations": asked.iterations,
            "mode": asked.mode,
            "risk_count": rows.len(),
        }),
    };
    Ok(change.done(reply, history, Events::Send(vec![event])))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(id: &str, impact: &str, days: i32) -> Row {
        Row {
            id: id.to_owned(),
            code: format!("R-{id}"),
            status: "identified".to_owned(),
            probability: "0.5".to_owned(),
            probability_score: None,
            impact_cost: impact.to_owned(),
            impact_schedule_days: days,
            currency: "EUR".to_owned(),
            cost_p10: None,
            cost_p50: None,
            cost_p90: None,
            schedule_p10: None,
            schedule_p50: None,
            schedule_p90: None,
        }
    }

    fn asked(low: f64, high: f64) -> Settings {
        Settings { iterations: 1000, mode: "both".to_owned(), confidence: 90, low, high }
    }

    fn simulated(rows: &[Row], asked: &Settings) -> Value {
        let none = HashSet::new();
        let risks: Vec<Risk> = rows.iter().map(|row| read(row, &none, asked).unwrap()).collect();
        result(rows, &risks, asked, "EUR").unwrap()
    }

    #[test]
    fn fixed_values_have_one_outcome() {
        let found = simulated(&[row("a", "100", 3), row("b", "250.5", 0)], &asked(0.0, 0.0));
        assert_eq!(found["p50_cost"], json!(175.25));
        assert_eq!(found["target_schedule_days"], json!(2));
        assert_eq!(found["histogram_bins"], json!([{"lower": 175.25, "upper": 175.25, "count": 1000}]));
        assert_eq!(found["tornado"][0]["code"], json!("R-b"));
        assert_eq!(found["point_estimate_risks"], json!(2));
    }

    #[test]
    fn a_range_spreads_the_outcome() {
        let found = simulated(&[row("a", "100", 0)], &asked(50.0, 100.0));
        let of = |name: &str| found[name].as_f64().unwrap();
        assert!(25.0 <= of("p50_cost") && of("p50_cost") < of("p80_cost") && of("p95_cost") <= 100.0);
        let bins = found["histogram_bins"].as_array().unwrap();
        assert_eq!(bins.iter().map(|bin| bin["count"].as_u64().unwrap()).sum::<u64>(), 1000);
    }

    #[test]
    fn several_currencies_have_no_total() {
        let other = Row { currency: "CHF".to_owned(), ..row("b", "5", 4) };
        let found = simulated(&[row("a", "100", 2), other], &asked(0.0, 0.0));
        assert_eq!((&found["p50_cost"], &found["mixed_currency"]), (&Value::Null, &json!(true)));
        assert_eq!(found["p50_schedule_days"], json!(3));
    }

    #[test]
    fn the_dice_stay_in_their_bounds() {
        let mut dice = Dice(0);
        let rolls: Vec<f64> = (0..10_000).map(|_| dice.roll()).collect();
        assert!(rolls.iter().all(|roll| (0.0..1.0).contains(roll)));
        let mean = rolls.iter().sum::<f64>() / 10_000.0;
        assert!((mean - 0.5).abs() < 0.02, "{mean}");
        assert_eq!(Triple::new(Some(5.0), None, Some(1.0), 9.0), Triple { low: 1.0, mode: 5.0, high: 5.0 });
    }
}
