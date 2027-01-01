//! The cost of poor quality, `qms/service.py::compute_copq` and `compute_copq_detailed`. Amounts of
//! different currencies are never added without a rate of the project.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::Num,
    stored::{Stored, failed},
    text::py_strip,
};
use serde::{Serialize, Serializer, ser::SerializeMap};
use serde_json::Value;

/// Amounts by currency, in the order the currencies are met.
#[derive(Default)]
struct Amounts(Vec<(String, Num)>);

impl Amounts {
    fn get(&self, code: &str) -> Option<Num> {
        self.0.iter().find(|(own, _)| own == code).map(|(_, amount)| *amount)
    }

    fn set(&mut self, code: String, amount: Num) {
        match self.0.iter_mut().find(|(own, _)| *own == code) {
            Some((_, old)) => *old = amount,
            None => self.0.push((code, amount)),
        }
    }

    fn add(&mut self, code: String, amount: Num) -> Result<(), Stop> {
        let sum = self.get(&code).unwrap_or(Num::ZERO).plus(amount)?;
        self.set(code, sum);
        Ok(())
    }
}

impl Serialize for Amounts {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (code, amount) in &self.0 {
            map.serialize_entry(code, amount)?;
        }
        map.end()
    }
}

#[derive(Serialize)]
pub(crate) struct Extra {
    warranty_cost: Num,
    delay_penalty_cost: Num,
}

/// Where the cost of rework comes from.
#[derive(Default)]
struct Rework {
    basis: &'static str,
    total: Num,
    by_currency: Amounts,
    priced: usize,
    unpriced: usize,
    unreadable: usize,
    mixed: bool,
}

#[derive(Serialize)]
pub(crate) struct Report<'a> {
    pub(crate) rework_cost_basis: &'static str,
    rework_priced_count: usize,
    rework_unpriced_count: usize,
    rework_unreadable_count: usize,
    rework_by_currency: Amounts,
    rework_currency_mixed: bool,
    ncr_by_currency: Amounts,
    ncr_unconverted_currencies: Vec<String>,
    ncr_currency_mixed: bool,
    project_id: &'a str,
    ncr_cost_total: Num,
    pub(crate) open_punch_count: i64,
    rework_cost_estimate: Num,
    #[serde(flatten)]
    extra: Option<Extra>,
    pub(crate) copq_total: Num,
    pub(crate) currency: String,
}

fn code(text: &str) -> String {
    py_strip(text).to_uppercase()
}

/// What one unit of another currency is worth in that of the project. The last entry counts.
fn rates(stored: &Value) -> Result<HashMap<String, Num>, Stop> {
    let mut rates = HashMap::new();
    for entry in stored.as_array().into_iter().flatten().filter_map(Value::as_object) {
        let own = match entry.get("code") {
            None | Some(Value::Null) => continue,
            Some(Value::String(text)) => code(text),
            Some(_) => return Err(Stop::Forward("a currency code that is no text")),
        };
        let rate = match entry.get("rate") {
            None | Some(Value::Null) => continue,
            Some(Value::Number(number)) if number.as_f64() == Some(0.0) => continue,
            Some(Value::Number(number)) => number.to_string(),
            Some(Value::String(text)) => py_strip(text).to_owned(),
            Some(_) => return Err(Stop::Forward("a rate in another form")),
        };
        if !own.is_empty() && !rate.is_empty() {
            rates.insert(own, Num::read(&rate)?.ok_or(Stop::Forward("a rate that is no number"))?);
        }
    }
    Ok(rates)
}

/// `FiniteDecimal` ends here.
const LIMIT: Num = Num::new(10u128.pow(22), 0);

async fn rework(ctx: &Ctx, project: &str, currency: &str) -> Result<Rework, Stop> {
    // The currencies are listed as they are met, so without an order, as in Python.
    let rows: Vec<(Option<String>, String)> = sqlx::query_as(
        "SELECT rework_cost, rework_cost_currency FROM oe_punchlist_item \
          WHERE project_id = $1 AND status NOT IN ('closed', 'verified')",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found = Rework::default();
    for (amount, own) in &rows {
        let Some(amount) = amount.as_deref().map(py_strip).filter(|amount| !amount.is_empty()) else {
            found.unpriced += 1;
            continue;
        };
        let Some(amount) = Num::read(amount)? else {
            found.unreadable += 1;
            continue;
        };
        if !amount.abs().compare(LIMIT)?.is_lt() {
            return Err(Stop::Forward("an amount that Python refuses"));
        }
        found.priced += 1;
        found.by_currency.add(code(own), amount)?;
    }
    let base = code(currency);
    let foldable = found.by_currency.get(&base).filter(|_| !base.is_empty());
    found.total = foldable.unwrap_or(Num::ZERO);
    found.mixed = if base.is_empty() {
        found.by_currency.0.len() > 1
    } else {
        found.by_currency.0.iter().any(|(own, _)| *own != base)
    };
    found.basis = if rows.is_empty() {
        "no_open_punch_items"
    } else if found.priced == 0 {
        "none_priced"
    } else if base.is_empty() {
        "currency_unknown"
    } else if foldable.is_none() {
        "currency_mismatch"
    } else {
        "recorded"
    };
    Ok(found)
}

pub(crate) async fn cost<'a>(
    ctx: &Ctx,
    project: &'a str,
    asked: &str,
    rate: Option<Num>,
    extra: Option<Extra>,
) -> Result<Report<'a>, Stop> {
    let (own, stored): (Option<String>, Option<Stored<Value>>) =
        sqlx::query_as("SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let own = own.unwrap_or_default();
    let rates = rates(&stored.map_or(Value::Null, |stored| stored.0))?;
    let base = code(if asked.is_empty() { &own } else { asked });

    // The database groups them in the order Python lists them in.
    let sums: Vec<(String, String)> = sqlx::query_as(
        "SELECT cost_impact_currency, coalesce(sum(cost_impact_amount), 0)::text FROM oe_qms_ncr \
          WHERE project_id = $1 AND status != 'cancelled' AND cost_impact_amount IS NOT NULL \
          GROUP BY cost_impact_currency",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut by_currency = Amounts::default();
    for (own, sum) in &sums {
        let sum = Num::read(sum)?.ok_or(Stop::Forward("a sum that is no number"))?;
        by_currency.add(code(own), if sum.is_zero() { Num::ZERO } else { sum })?;
    }
    let mut total = Num::ZERO;
    let mut unconverted = vec![];
    let mut shown = Amounts::default();
    for (own, amount) in by_currency.0 {
        if own.is_empty() || base.is_empty() || own == base {
            total = total.plus(amount)?;
        } else if let Some(rate) = rates.get(&own).filter(|rate| rate.is_positive()) {
            total = total.plus(amount.times(*rate)?)?;
        } else if !amount.is_zero() {
            unconverted.push(own.clone());
        }
        shown.set(if own.is_empty() { base.clone() } else { own }, amount);
    }
    unconverted.sort();

    let open: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_qms_punch_item WHERE project_id = $1 AND status NOT IN ('closed', 'rejected')",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let currency = if !asked.is_empty() {
        asked.to_owned()
    } else if base.is_empty() {
        own
    } else {
        base
    };
    let rework = match rate {
        Some(rate) => Rework {
            basis: "override",
            total: rate.times(Num::new(open.unsigned_abs().into(), 0))?,
            ..Rework::default()
        },
        None => rework(ctx, project, &currency).await?,
    };
    let mut all = total.plus(rework.total)?;
    if let Some(extra) = &extra {
        all = all.plus(extra.warranty_cost)?.plus(extra.delay_penalty_cost)?;
    }
    Ok(Report {
        rework_cost_basis: rework.basis,
        rework_priced_count: rework.priced,
        rework_unpriced_count: rework.unpriced,
        rework_unreadable_count: rework.unreadable,
        rework_by_currency: rework.by_currency,
        rework_currency_mixed: rework.mixed,
        ncr_by_currency: shown,
        ncr_currency_mixed: !unconverted.is_empty(),
        ncr_unconverted_currencies: unconverted,
        project_id: project,
        ncr_cost_total: total,
        open_punch_count: open,
        rework_cost_estimate: rework.total,
        extra,
        copq_total: all,
        currency,
    })
}

async fn report(ctx: &Ctx, rate: Option<Num>, extra: Option<Extra>) -> Outcome {
    let asked = ctx.query("currency").unwrap_or_default();
    Reply::json(&cost(ctx, ctx.project()?, asked, rate, extra).await?)
}

pub(crate) async fn plain(ctx: Ctx, _: Principal) -> Outcome {
    report(&ctx, None, None).await
}

/// An amount the caller supposes: digits and at most one point, up to 1e15.
fn supposed(ctx: &Ctx, name: &str) -> Result<Option<Num>, Stop> {
    const OTHER: Stop = Stop::Forward("Python reads or refuses this amount");
    let Some(text) = ctx.query(name) else { return Ok(None) };
    let whole = text.split('.').next().unwrap_or_default().len();
    let simple = text.bytes().all(|b| b.is_ascii_digit() || b == b'.') && (1..=15).contains(&whole) && text.len() <= 28;
    if !simple || text.ends_with('.') {
        return Err(OTHER);
    }
    Num::read(text)?.map(Some).ok_or(OTHER)
}

pub(crate) async fn detailed(ctx: Ctx, _: Principal) -> Outcome {
    let rate = supposed(&ctx, "rework_cost_per_punch")?;
    let cost = |name| supposed(&ctx, name).map(|cost| cost.filter(|cost| !cost.is_zero()).unwrap_or(Num::ZERO));
    let extra = Extra { warranty_cost: cost("warranty_cost")?, delay_penalty_cost: cost("delay_penalty_cost")? };
    report(&ctx, rate, Some(extra)).await
}
