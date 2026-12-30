//! What a spec quantifies through its positions: derived lines, and the cost still open.

use std::collections::{BTreeMap, HashMap};

use oe_core::{Ctx, Outcome, Principal, Reply, Rule, Stop, num::Num, projects, stored::failed, text};
use serde::{Deserialize, Serialize, Serializer, ser::SerializeMap};
use serde_json::Value;
use sqlx::FromRow;

const ODD: Stop = Stop::Forward("stored spec data of another shape");

/// Units that count one to one within a dimension. Any other pair is weighed in Python.
fn dimension(unit: &str) -> Option<&'static str> {
    match unit {
        "m" | "lm" => Some("length"),
        "m2" | "m²" => Some("area"),
        "m3" | "m³" => Some("volume"),
        "kg" => Some("mass"),
        "pcs" | "ea" | "nr" | "no" | "stk" => Some("count"),
        "h" | "hr" | "hrs" => Some("time"),
        _ => None,
    }
}

/// Whether a quantity in one unit adds up with those in the other.
fn adds_up(from: &str, to: &str) -> Result<bool, Stop> {
    let (from, to) = (text::py_strip(from).to_lowercase(), text::py_strip(to).to_lowercase());
    if from == to {
        return Ok(true);
    }
    match (dimension(&from), dimension(&to)) {
        (Some(from), Some(to)) => Ok(from == to),
        _ => Err(Stop::Forward("units the unit service of Python weighs")),
    }
}

/// `to_decimal` of a text: a comma counts as a point.
fn number(text: &str) -> Result<Option<Num>, Stop> {
    Num::read(&text::py_strip(text).replace(',', "."))
}

/// Python's `value or Decimal("0")`.
fn or_zero(value: Option<Num>) -> Num {
    value.filter(|value| !value.is_zero()).unwrap_or(Num::ZERO)
}

/// The linked quantity of each spec in the unit of the spec.
async fn quantities(ctx: &Ctx, specs: &[&str]) -> Result<HashMap<String, Num>, Stop> {
    let links: Vec<(String, String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT s.id, s.unit, p.unit, p.quantity FROM oe_product_specs_position_link l \
         JOIN oe_product_specs_spec s ON s.id = l.spec_id JOIN oe_boq_position p ON p.id = l.boq_position_id \
         WHERE l.spec_id = ANY($1)",
    )
    .bind(specs)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut totals: HashMap<String, Num> = HashMap::new();
    for (spec, wanted, unit, quantity) in links {
        if adds_up(unit.as_deref().unwrap_or_default(), &wanted)? {
            let quantity = or_zero(number(quantity.as_deref().unwrap_or_default())?);
            let total = totals.entry(spec).or_default();
            *total = total.plus(quantity)?;
        }
    }
    Ok(totals)
}

fn per_unit() -> String {
    "per_unit".to_owned()
}

fn nought() -> String {
    "0".to_owned()
}

#[derive(Serialize, Deserialize)]
struct Line {
    derived_code: String,
    #[serde(default)]
    description: String,
    #[serde(default)]
    unit: String,
    #[serde(default = "per_unit")]
    basis: String,
    #[serde(default)]
    factor: Option<String>,
    #[serde(default = "nought")]
    waste_pct: String,
    #[serde(default)]
    source: String,
    #[serde(default)]
    component_id: Option<String>,
    #[serde(skip_deserializing)]
    quantity: Option<Num>,
    #[serde(skip_deserializing)]
    applied: bool,
}

#[derive(Serialize)]
struct Lines<'a> {
    spec_id: &'a str,
    parent_quantity: Num,
    lines: Vec<Line>,
}

/// `quantity x factor x (1 + waste %)`, only for a rule that names its source.
fn line(rule: Value, parent: Num) -> Result<Line, Stop> {
    let mut line: Line = serde_json::from_value(rule).map_err(|_| ODD)?;
    if line.component_id.as_deref().is_some_and(|id| !text::is_id(id)) {
        return Err(ODD);
    }
    let factor = line.factor.as_deref().map(number).transpose()?.flatten();
    let waste = number(&line.waste_pct)?.unwrap_or_default();
    if let Some(factor) = factor.filter(|_| !text::py_strip(&line.source).is_empty()) {
        let share = Num::ONE.plus(waste.over(Num::HUNDRED)?)?;
        line.quantity = Some(parent.times(factor)?.times(share)?.round(3)?);
        line.applied = true;
    }
    Ok(line)
}

pub(crate) async fn derived(ctx: Ctx, user: Principal) -> Outcome {
    let spec: Option<(String, String, String)> =
        sqlx::query_as("SELECT id, project_id, derived_rules::text FROM oe_product_specs_spec WHERE id = $1")
            .bind(ctx.id("spec_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (spec, project, rules) = spec.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let parent = or_zero(quantities(&ctx, &[&spec]).await?.remove(&spec));
    let rules = match serde_json::from_str(&rules).map_err(|_| ODD)? {
        Value::Array(rules) => rules,
        Value::Null => Vec::new(),
        _ => return Err(ODD),
    };
    let lines = rules.into_iter().filter(Value::is_object).map(|rule| line(rule, parent)).collect::<Result<_, _>>()?;
    Reply::json(&Lines { spec_id: &spec, parent_quantity: parent, lines })
}

#[derive(FromRow)]
struct Figures {
    id: String,
    status: String,
    currency: String,
    benchmark: Option<String>,
    approved: Option<String>,
}

#[derive(Default, Serialize)]
struct Bucket {
    currency: String,
    unconfirmed_count: u32,
    unconfirmed_at_benchmark: Num,
    unpriced_count: u32,
    approved_count: u32,
    approved_cost: Num,
    approved_at_benchmark: Num,
    variance: Num,
    swap_variance: Num,
    allowance_held: Num,
    allowance_drawn: Num,
}

/// Counts in the order the statuses are met.
struct Counts(Vec<(String, u32)>);

impl Counts {
    fn add(&mut self, status: &str) {
        match self.0.iter_mut().find(|(name, _)| name == status) {
            Some((_, count)) => *count += 1,
            None => self.0.push((status.to_owned(), 1)),
        }
    }
}

impl Serialize for Counts {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (status, count) in &self.0 {
            map.serialize_entry(status, count)?;
        }
        map.end()
    }
}

#[derive(Serialize)]
struct Exposure<'a> {
    project_id: &'a str,
    status_counts: Counts,
    by_currency: Vec<Bucket>,
}

#[derive(Default)]
struct Buckets(BTreeMap<String, Bucket>);

impl Buckets {
    fn of(&mut self, currency: &str) -> &mut Bucket {
        let currency = currency.to_uppercase();
        self.0.entry(currency.clone()).or_insert_with(|| Bucket { currency, ..Bucket::default() })
    }
}

fn weigh(bucket: &mut Bucket, spec: &Figures, quantity: Num) -> Result<(), Stop> {
    let read = |text: &Option<String>| text.as_deref().map(Num::read).transpose().map(Option::flatten);
    let (benchmark, approved) = (read(&spec.benchmark)?, read(&spec.approved)?);
    match spec.status.as_str() {
        "placeholder" | "candidates" => {
            bucket.unconfirmed_count += 1;
            match benchmark {
                None => bucket.unpriced_count += 1,
                Some(rate) => {
                    bucket.unconfirmed_at_benchmark = bucket.unconfirmed_at_benchmark.plus(quantity.times(rate)?)?;
                }
            }
        }
        "approved" | "procured" => {
            bucket.approved_count += 1;
            let Some(approved) = approved else { return Ok(()) };
            let cost = quantity.times(approved)?;
            bucket.approved_cost = bucket.approved_cost.plus(cost)?;
            if let Some(rate) = benchmark {
                let before = quantity.times(rate)?;
                bucket.approved_at_benchmark = bucket.approved_at_benchmark.plus(before)?;
                bucket.variance = bucket.variance.plus(cost.minus(before)?)?;
            }
        }
        _ => {}
    }
    Ok(())
}

/// The variance a substitution stored in its event.
fn variance(payload: &str) -> Result<Option<Num>, Stop> {
    match serde_json::from_str(payload).map_err(|_| ODD)? {
        Value::Null => Ok(None),
        Value::Object(payload) => match payload.get("variance") {
            None | Some(Value::Null | Value::Bool(_)) => Ok(None),
            Some(Value::String(text)) => number(text),
            Some(Value::Number(whole)) if whole.is_i64() => number(&whole.to_string()),
            Some(_) => Err(ODD),
        },
        _ => Err(ODD),
    }
}

pub(crate) async fn exposure(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let specs: Vec<Figures> = sqlx::query_as(
        "SELECT id, status, currency, benchmark_unit_rate::text AS benchmark, approved_unit_rate::text AS approved \
         FROM oe_product_specs_spec WHERE project_id = $1 ORDER BY code",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = specs.iter().map(|spec| spec.id.as_str()).collect();
    let quantities = quantities(&ctx, &ids).await?;
    let mut counts = Counts(["placeholder", "candidates", "approved", "procured"].map(|s| (s.to_owned(), 0)).into());
    let mut buckets = Buckets::default();
    for spec in &specs {
        counts.add(&spec.status);
        weigh(buckets.of(&spec.currency), spec, or_zero(quantities.get(&spec.id).copied()))?;
    }
    let events: Vec<(String, String)> = sqlx::query_as(
        "SELECT s.currency, e.payload::text FROM oe_product_specs_event e \
         JOIN oe_product_specs_spec s ON s.id = e.spec_id \
         WHERE s.project_id = $1 AND e.action IN ('supplier_changed', 'rate_changed')",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for (currency, payload) in events {
        if let Some(variance) = variance(&payload)? {
            let bucket = buckets.of(&currency);
            bucket.swap_variance = bucket.swap_variance.plus(variance)?;
        }
    }
    let allowances: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT a.currency, a.held_amount::text, coalesce((SELECT sum(CASE WHEN d.kind = 'release' THEN -d.amount \
           ELSE d.amount END) FROM oe_allowances_drawdown d WHERE d.allowance_id = a.id), 0)::text \
         FROM oe_allowances_allowance a \
         WHERE a.id IN (SELECT allowance_id FROM oe_product_specs_spec WHERE project_id = $1)",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for (currency, held, drawn) in allowances {
        let bucket = buckets.of(&currency);
        bucket.allowance_held = bucket.allowance_held.plus(or_zero(Num::read(&held)?))?;
        bucket.allowance_drawn = bucket.allowance_drawn.plus(Num::read(&drawn)?.ok_or(ODD)?)?;
    }
    Reply::json(&Exposure {
        project_id: project,
        status_counts: counts,
        by_currency: buckets.0.into_values().collect(),
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    #[test]
    fn units() {
        assert!(adds_up(" M2", "m²").unwrap() && adds_up("Satz", "satz").unwrap() && adds_up("pcs", "stk").unwrap());
        assert!(!adds_up("m2", "pcs").unwrap());
        assert!(adds_up("t", "kg").is_err() && adds_up("ft", "m").is_err());
    }

    #[test]
    fn derived_lines() {
        let rule = json!({"derived_code": "SCR", "factor": "2.6", "waste_pct": "5", "source": "sheet"});
        assert_eq!(line(rule, num("10.5")).unwrap().quantity.unwrap().to_string(), "28.665");
        let open = line(json!({"derived_code": "SCR", "factor": "2.6", "source": " "}), num("10")).unwrap();
        assert!(open.quantity.is_none() && !open.applied && open.basis == "per_unit");
        for odd in [json!({}), json!({"derived_code": "A", "factor": 2.5}), json!({"derived_code": "A", "unit": null})]
        {
            assert!(line(odd, num("1")).is_err());
        }
    }

    #[test]
    fn variances() {
        assert_eq!(variance(r#"{"variance": "-12,50"}"#).unwrap().unwrap().to_string(), "-12.50");
        assert!(variance(r#"{"variance": null}"#).unwrap().is_none());
        assert!(variance("null").unwrap().is_none());
        assert!(variance(r#"{"variance": 1.5}"#).is_err());
    }
}
