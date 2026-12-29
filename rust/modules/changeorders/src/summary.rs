//! The totals of a project. Amounts in another currency are converted at the rates of the project;
//! those without a rate stay beside the total.

use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop,
    stored::{Stored, failed},
    text::py_strip,
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::{Map, Value};

#[derive(Serialize)]
struct Summary {
    total: usize,
    total_orders: usize,
    by_status: Map<String, Value>,
    by_type: Map<String, Value>,
    draft_count: i64,
    submitted_count: i64,
    approved_count: i64,
    rejected_count: i64,
    total_approved_amount: Money,
    total_cost_impact: Money,
    total_time_impact_days: i64,
    total_schedule_impact_days: i64,
    currency: String,
    unconverted_by_currency: BTreeMap<String, Money>,
}

#[derive(sqlx::FromRow)]
struct Row {
    status: String,
    reason_category: String,
    currency: String,
    cost_impact: Money,
    schedule_impact_days: i32,
    time_impact_days: Option<i32>,
}

/// Without an order, as in Python: the statuses are listed as they are met.
const ROWS: &str = "\
    SELECT status, reason_category, currency, cost_impact, schedule_impact_days, time_impact_days \
      FROM oe_changeorders_order WHERE project_id = $1";
const PROJECT: &str = "SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1";

/// More digits than this and Python rounds on the way.
const DIGITS: i128 = 10_i128.pow(28);
const INEXACT: Stop = Stop::Forward("an amount with more digits than can be kept exactly");

/// An exact sum: a whole number and how many of its digits are decimals.
#[derive(Default, Clone, Copy)]
struct Sum {
    value: i128,
    scale: u32,
}

impl Sum {
    fn of(amount: Decimal) -> Self {
        Self { value: amount.mantissa(), scale: amount.scale() }
    }

    fn at(self, scale: u32) -> Option<i128> {
        self.value.checked_mul(10_i128.checked_pow(scale - self.scale)?)
    }

    fn sure(self) -> Result<Self, Stop> {
        if self.value.abs() < DIGITS && self.scale <= 28 { Ok(self) } else { Err(INEXACT) }
    }

    fn plus(self, other: Self) -> Result<Self, Stop> {
        let scale = self.scale.max(other.scale);
        let value = self.at(scale).zip(other.at(scale)).and_then(|(a, b)| a.checked_add(b));
        Self { value: value.ok_or(INEXACT)?, scale }.sure()
    }

    fn times(self, rate: Self) -> Result<Self, Stop> {
        let value = self.value.checked_mul(rate.value).ok_or(INEXACT)?;
        Self { value, scale: self.scale + rate.scale }.sure()
    }

    fn cents(self) -> Result<Money, Stop> {
        let exact = Decimal::try_from_i128_with_scale(self.value, self.scale).map_err(|_| INEXACT)?;
        let cents = Money(exact).round(2);
        if cents.0.scale() == 2 { Ok(cents) } else { Err(INEXACT) }
    }
}

/// A currency code as it is compared: trimmed, in capitals.
fn code(text: &str) -> String {
    py_strip(text).to_uppercase()
}

/// What one unit of another currency is worth, for every usable entry. The last one counts.
fn rates(stored: &Value) -> Result<HashMap<String, Sum>, Stop> {
    let mut rates = HashMap::new();
    for entry in stored.as_array().into_iter().flatten().filter_map(Value::as_object) {
        let code = match entry.get("code") {
            None | Some(Value::Null) => continue,
            Some(Value::String(text)) => code(text),
            Some(_) => return Err(Stop::Forward("a currency code that is no text")),
        };
        let rate = match entry.get("rate") {
            None | Some(Value::Null) => continue,
            Some(Value::Number(number)) => number.to_string(),
            Some(Value::String(text)) => text.clone(),
            Some(_) => return Err(Stop::Forward("a rate in another form")),
        };
        let digits = rate.bytes().filter(u8::is_ascii_digit).count();
        let plain = rate.bytes().all(|b| b.is_ascii_digit() || b == b'.') && (1..=28).contains(&digits);
        let rate: Decimal = rate.parse().ok().filter(|_| plain).ok_or(Stop::Forward("a rate in another form"))?;
        if !code.is_empty() && !rate.is_zero() {
            rates.insert(code, Sum::of(rate));
        }
    }
    Ok(rates)
}

fn count(counts: &mut Map<String, Value>, name: &str) {
    let before = counts.get(name).and_then(Value::as_i64).unwrap_or(0);
    counts.insert(name.to_owned(), Value::from(before + 1));
}

fn sum_up(rows: &[Row], currency: String, rates: &HashMap<String, Sum>) -> Result<Summary, Stop> {
    let base = code(&currency);
    let (mut by_status, mut by_type) = (Map::new(), Map::new());
    let mut approved = Sum::default();
    let mut unconverted: BTreeMap<String, Sum> = BTreeMap::new();
    let (mut days, mut time) = (0, 0);
    for row in rows {
        count(&mut by_status, &row.status);
        count(&mut by_type, if row.reason_category.is_empty() { "other" } else { &row.reason_category });
        if row.status != "approved" {
            continue;
        }
        let amount = Sum::of(row.cost_impact.0);
        let own = code(&row.currency);
        if own.is_empty() || own == base {
            approved = approved.plus(amount)?;
        } else if let Some(rate) = rates.get(&own) {
            approved = approved.plus(amount.times(*rate)?)?;
        } else {
            let sum = unconverted.entry(own).or_default();
            *sum = sum.plus(amount)?;
        }
        days += i64::from(row.schedule_impact_days);
        time += i64::from(row.time_impact_days.unwrap_or(row.schedule_impact_days));
    }
    let of = |status: &str| by_status.get(status).and_then(Value::as_i64).unwrap_or(0);
    Ok(Summary {
        total: rows.len(),
        total_orders: rows.len(),
        draft_count: of("draft"),
        submitted_count: of("submitted"),
        approved_count: of("approved"),
        rejected_count: of("rejected"),
        by_status,
        by_type,
        total_approved_amount: approved.cents()?,
        total_cost_impact: approved.cents()?,
        total_time_impact_days: time,
        total_schedule_impact_days: days,
        currency,
        unconverted_by_currency: unconverted
            .into_iter()
            .map(|(code, sum)| Ok((code, sum.cents()?)))
            .collect::<Result<_, Stop>>()?,
    })
}

pub async fn answer(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let rows: Vec<Row> = sqlx::query_as(ROWS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let (currency, stored): (String, Stored<Value>) =
        sqlx::query_as(PROJECT).bind(project).fetch_one(&ctx.pool).await.map_err(failed)?;
    Reply::json(&sum_up(&rows, currency, &rates(&stored.0)?)?)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn row(status: &str, currency: &str, amount: &str, time: Option<i32>) -> Row {
        Row {
            status: status.into(),
            reason_category: String::new(),
            currency: currency.into(),
            cost_impact: Money(amount.parse().unwrap()),
            schedule_impact_days: 3,
            time_impact_days: time,
        }
    }

    #[test]
    fn currencies_are_never_mixed() {
        let rates = rates(&json!([{"code": " usd", "rate": "0.925"}, {"code": "GBP", "rate": 0}, 5])).unwrap();
        let rows = [
            row("approved", "", "100.10", None),
            row("approved", "eur ", "-0.10", Some(0)),
            row("approved", "USD", "10.05", Some(5)),
            row("approved", "GBP", "7.00", None),
            row("draft", "GBP", "9.00", None),
        ];
        let sum = sum_up(&rows, "EUR".into(), &rates).unwrap();
        // 100 + 10.05 * 0.925 = 109.29625
        assert_eq!(sum.total_cost_impact.to_string(), "109.30");
        assert_eq!(serde_json::to_string(&sum.unconverted_by_currency).unwrap(), r#"{"GBP":"7.00"}"#);
        assert_eq!((sum.total_time_impact_days, sum.total_schedule_impact_days), (11, 12));
        assert_eq!(Value::Object(sum.by_type), json!({"other": 5}));
        assert_eq!((sum.draft_count, sum.approved_count), (1, 4));
    }

    #[test]
    fn nothing_is_rounded_on_the_way() {
        let rate = |text: &str| rates(&json!([{"code": "USD", "rate": text}]));
        assert!(rate("1e-3").is_err() && rate("").is_err() && rate("-1").is_err());
        let long = rate("0.123456789012345678901234567").unwrap();
        assert!(sum_up(&[row("approved", "USD", "123.45", None)], "EUR".into(), &long).is_err());
        assert_eq!(sum_up(&[], String::new(), &long).unwrap().total_cost_impact.to_string(), "0.00");
    }
}
