//! The markup lines of a bill: the list, and what each line adds to the direct cost.

use std::cmp::Ordering;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::truthy,
    moment,
    num::{Num, Plain, float_of, sure},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgPool;

use crate::{
    access,
    stored::{Fields, object, shown},
};

#[derive(sqlx::FromRow)]
pub struct Row {
    id: String,
    pub boq_id: String,
    name: String,
    markup_type: String,
    category: String,
    percentage: String,
    fixed_amount: String,
    apply_to: String,
    sort_order: i32,
    is_active: bool,
    scope_position_id: Option<String>,
    overrides_id: Option<String>,
    metadata: Option<String>,
    created: String,
    updated: String,
}

const ROWS: &str = concat!(
    "SELECT id, boq_id, name, markup_type, category, percentage, fixed_amount, apply_to, sort_order, is_active, ",
    "scope_position_id, overrides_id, metadata::text AS metadata, ",
    moment!("created_at"),
    " AS created, ",
    moment!("updated_at"),
    " AS updated FROM oe_boq_markup WHERE boq_id = ANY($1) ORDER BY sort_order, created_at"
);

/// The markup lines of these bills, each bill's in its own order.
pub async fn read(pool: &PgPool, bills: &[&str]) -> Result<Vec<Row>, Stop> {
    Ok(sqlx::query_as(ROWS).bind(bills).fetch_all(pool).await?)
}

/// One line as the API writes it.
#[derive(Serialize)]
pub struct Shown<'a> {
    id: &'a str,
    boq_id: &'a str,
    name: &'a str,
    markup_type: &'a str,
    category: &'a str,
    percentage: f64,
    fixed_amount: Plain,
    apply_to: &'a str,
    sort_order: i32,
    is_active: bool,
    scope_position_id: Option<&'a str>,
    overrides_id: Option<&'a str>,
    escalation_factor: Option<Num>,
    metadata: Fields,
    created_at: &'a str,
    updated_at: &'a str,
}

#[derive(Serialize)]
pub struct Calculated<'a> {
    #[serde(flatten)]
    line: Shown<'a>,
    amount: Plain,
    /// Only a charge on the final price has one, and those bills are Python's.
    base: Option<Plain>,
}

const UNREADABLE: Stop = Stop::Forward("a markup line with an unreadable number");

impl Row {
    fn kind(&self) -> String {
        if self.markup_type.is_empty() { "percentage".into() } else { self.markup_type.to_lowercase() }
    }

    pub fn shown(&self) -> Result<Shown<'_>, Stop> {
        // The factor comes from an index series, which is not read here.
        if self.is_active && self.kind() == "escalation" {
            return Err(Stop::Forward("a markup line that follows a cost index"));
        }
        let fixed = if self.fixed_amount.is_empty() { "0" } else { &self.fixed_amount };
        Ok(Shown {
            id: &self.id,
            boq_id: &self.boq_id,
            name: &self.name,
            markup_type: &self.markup_type,
            category: &self.category,
            percentage: sure(float_of(&self.percentage)?.ok_or(UNREADABLE)?)?,
            fixed_amount: Plain(Num::read(fixed)?.ok_or(UNREADABLE)?),
            apply_to: &self.apply_to,
            sort_order: self.sort_order,
            is_active: self.is_active,
            scope_position_id: self.scope_position_id.as_deref(),
            overrides_id: self.overrides_id.as_deref(),
            escalation_factor: None,
            metadata: object(self.metadata.as_deref())?,
            created_at: &self.created,
            updated_at: &self.updated,
        })
    }

    /// The line with what it adds to the bill. Python takes its fixed amount through a float here.
    pub fn calculated(&self, amount: Num) -> Result<Calculated<'_>, Stop> {
        let mut line = self.shown()?;
        line.fixed_amount = Plain(Num::of_float(float_of(&self.fixed_amount)?.unwrap_or_default())?);
        Ok(Calculated { line, amount: Plain(amount), base: None })
    }

    /// The line as the cascade reads it.
    pub fn step(&self) -> Result<Step, Stop> {
        let metadata = object(self.metadata.as_deref())?;
        let number = |text: &str| match text {
            "" => Ok(Num::ZERO),
            text => Num::read(text)?.ok_or(UNREADABLE),
        };
        let charge = if !self.is_active {
            Charge::Nothing
        } else if self.scope_position_id.is_some() {
            return Err(Stop::Forward("a markup line for a part of the bill"));
        } else if self.apply_to.to_lowercase() == "final_price" {
            return Err(Stop::Forward("a markup line on the final price"));
        } else {
            match self.kind().as_str() {
                "percentage" => Charge::Percentage(number(&self.percentage)?),
                "fixed" => Charge::Fixed(number(&self.fixed_amount)?),
                "banded" => Charge::Banded(bands(&metadata)?),
                "escalation" => return Err(Stop::Forward("a markup line that follows a cost index")),
                _ => Charge::Nothing,
            }
        };
        Ok(Step {
            charge,
            on_running_sum: matches!(self.apply_to.to_lowercase().as_str(), "cumulative" | "subtotal"),
            is_tax: self.category.to_lowercase() == "tax",
            compounds: !metadata.get("not_compounded").is_some_and(truthy),
            threshold: threshold(&metadata)?,
        })
    }
}

#[derive(Serialize)]
struct List<'a> {
    markups: &'a [Shown<'a>],
    items: &'a [Shown<'a>],
    total: usize,
}

pub async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let rows = read(&ctx.pool, &[bill]).await?;
    let shown = rows.iter().map(Row::shown).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&List { markups: &shown, items: &shown, total: shown.len() })
}

/// What a line charges.
#[derive(Debug)]
pub enum Charge {
    Nothing,
    Percentage(Num),
    Fixed(Num),
    /// Ceilings and rates, the one without a ceiling last.
    Banded(Vec<(Option<Num>, Num)>),
}

#[derive(Debug)]
pub struct Step {
    pub charge: Charge,
    /// On the direct cost with the lines before it, else on the direct cost alone.
    pub on_running_sum: bool,
    pub is_tax: bool,
    /// Whether the lines after it are charged on this one, too.
    pub compounds: bool,
    /// Nothing is charged unless the base is above this value.
    pub threshold: Option<Num>,
}

/// `Decimal(str(value))` of a stored value, `None` when it is no number.
fn number(value: &Value) -> Result<Option<Num>, Stop> {
    let text = match value {
        Value::Array(_) | Value::Object(_) => return Ok(None),
        value => shown(value)?,
    };
    let lower = text.to_lowercase();
    if value.is_string() && (lower.contains("nan") || lower.contains("inf")) {
        return Err(Stop::Forward("a stored number without an end"));
    }
    Num::read(&text)
}

fn threshold(metadata: &Fields) -> Result<Option<Num>, Stop> {
    match metadata.get("threshold_amount") {
        None | Some(Value::Null) => Ok(None),
        Some(value) => number(value),
    }
}

/// The rate card of a banded line, lowest ceiling first. Entries that cannot be read are left out.
fn bands(metadata: &Fields) -> Result<Vec<(Option<Num>, Num)>, Stop> {
    if ["rounding_step", "minimum_amount"].iter().any(|key| metadata.get(*key).is_some_and(truthy)) {
        return Err(Stop::Forward("a rate card with a minimum or a rounding step"));
    }
    let mut capped: Vec<(Num, Num)> = Vec::new();
    let mut open = Vec::new();
    for entry in metadata.get("bands").and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_object) {
        let rate = match entry.get("percentage") {
            Some(value) if truthy(value) => number(value)?,
            _ => Some(Num::ZERO),
        };
        let Some(rate) = rate else { continue };
        let ceiling = match entry.get("up_to") {
            None | Some(Value::Null) => None,
            Some(Value::String(text)) if oe_core::text::py_strip(text).is_empty() => None,
            Some(value) => match number(value)? {
                Some(ceiling) => Some(ceiling),
                None => continue,
            },
        };
        match ceiling {
            None => open.push((None, rate)),
            Some(ceiling) => {
                let mut at = capped.len();
                while at > 0 && ceiling.compare(capped[at - 1].0)? == Ordering::Less {
                    at -= 1;
                }
                capped.insert(at, (ceiling, rate));
            }
        }
    }
    Ok(capped.into_iter().map(|(ceiling, rate)| (Some(ceiling), rate)).chain(open).collect())
}

fn percent(base: Num, rate: Num) -> Result<Num, Stop> {
    base.times(rate)?.over(Num::HUNDRED)
}

/// Each part of the base at the rate of its own band.
fn banded(base: Num, bands: &[(Option<Num>, Num)]) -> Result<Num, Stop> {
    let (mut total, mut lower) = (Num::ZERO, Num::ZERO);
    for (ceiling, rate) in bands {
        let top = match ceiling {
            Some(ceiling) if ceiling.compare(base)? == Ordering::Less => *ceiling,
            _ => base,
        };
        if top.compare(lower)? != Ordering::Greater {
            continue;
        }
        total = total.plus(percent(top.minus(lower)?, *rate)?)?;
        lower = top;
        if lower.compare(base)? != Ordering::Less {
            break;
        }
    }
    Ok(total)
}

/// The amount of every line, not rounded. `tax_inclusive` is the part of the direct cost that
/// already has its tax in it, so a tax line is not charged on it.
pub fn cascade(direct_cost: Num, tax_inclusive: Num, steps: &[Step]) -> Result<Vec<Num>, Stop> {
    let mut running = Num::ZERO;
    let mut amounts = Vec::with_capacity(steps.len());
    for step in steps {
        let mut base = if step.on_running_sum { direct_cost.plus(running)? } else { direct_cost };
        if step.is_tax && !tax_inclusive.is_zero() {
            base = base.minus(tax_inclusive)?;
        }
        let mut amount = match &step.charge {
            Charge::Nothing => Num::ZERO,
            Charge::Percentage(rate) => percent(base, *rate)?,
            Charge::Fixed(amount) => *amount,
            Charge::Banded(bands) => banded(base, bands)?,
        };
        if let Some(threshold) = step.threshold
            && base.compare(threshold)? != Ordering::Greater
        {
            amount = Num::ZERO;
        }
        if step.compounds {
            running = running.plus(amount)?;
        }
        amounts.push(amount);
    }
    Ok(amounts)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn row(kind: &str, value: &str, apply_to: &str, category: &str, metadata: Value) -> Row {
        Row {
            id: "m".into(),
            boq_id: "b".into(),
            name: "n".into(),
            markup_type: kind.into(),
            category: category.into(),
            percentage: value.into(),
            fixed_amount: value.into(),
            apply_to: apply_to.into(),
            sort_order: 0,
            is_active: true,
            scope_position_id: None,
            overrides_id: None,
            metadata: Some(metadata.to_string()),
            created: String::new(),
            updated: String::new(),
        }
    }

    fn amounts(cost: &str, inclusive: &str, rows: &[Row]) -> Vec<String> {
        let steps: Vec<Step> = rows.iter().map(|row| row.step().unwrap()).collect();
        cascade(num(cost), num(inclusive), &steps).unwrap().iter().map(ToString::to_string).collect()
    }

    #[test]
    fn compounds_as_the_lines_say() {
        let rows = [
            row("percentage", "10", "direct_cost", "overhead", json!({})),
            row("Percentage", "5", "Cumulative", "profit", json!({"not_compounded": true})),
            row("fixed", "12.50", "direct_cost", "other", json!({})),
            row("", "19", "subtotal", "TAX", json!({})),
            row("something", "19", "subtotal", "tax", json!({})),
        ];
        assert_eq!(amounts("1000.00", "0", &rows), ["100.00", "55.00", "12.50", "211.375", "0"]);
        assert_eq!(amounts("1000.00", "200", &rows)[3], "173.375");
    }

    #[test]
    fn an_inactive_line_charges_nothing() {
        let mut off = row("fixed", "oops", "final_price", "tax", json!({}));
        off.is_active = false;
        assert_eq!(amounts("10", "0", &[off]), ["0"]);
    }

    #[test]
    fn thresholds() {
        let line = |limit: Value| row("percentage", "1", "direct_cost", "levy", json!({"threshold_amount": limit}));
        for (limit, amount) in [(json!(1000), "0"), (json!("999.99"), "10"), (json!(""), "10"), (json!("x"), "10")] {
            assert_eq!(num(&amounts("1000", "0", &[line(limit)])[0]).compare(num(amount)).unwrap(), Ordering::Equal);
        }
    }

    #[test]
    fn rate_cards() {
        let card = json!({"bands": [
            {"up_to": null, "percentage": 1},
            {"up_to": 5_000_000, "percentage": "1.5"},
            {"up_to": "1000000", "percentage": 2.5},
            {"up_to": "x", "percentage": 9}, {"percentage": "x"}, 5
        ]});
        let line = [row("banded", "0", "direct_cost", "bond", card)];
        for (base, premium) in
            [("1500000", "32500"), ("1000000", "25000"), ("6000000", "95000"), ("0", "0"), ("-5", "0")]
        {
            assert_eq!(num(&amounts(base, "0", &line)[0]).compare(num(premium)).unwrap(), Ordering::Equal, "{base}");
        }
        assert!(row("banded", "0", "direct_cost", "bond", json!({"minimum_amount": 5})).step().is_err());
    }

    #[test]
    fn leaves_the_rest_to_python() {
        assert!(row("percentage", "x", "direct_cost", "tax", json!({})).step().is_err());
        assert!(row("percentage", "1", "Final_Price", "tax", json!({})).step().is_err());
        assert!(row("escalation", "1", "direct_cost", "tax", json!({})).step().is_err());
        assert!(row("escalation", "1", "direct_cost", "tax", json!({})).shown().is_err());
        let mut scoped = row("percentage", "1", "direct_cost", "tax", json!({}));
        scoped.scope_position_id = Some("p".into());
        assert!(scoped.step().is_err() && scoped.shown().is_ok());
    }

    #[test]
    fn shows_numbers_as_python_does() {
        let row = row("percentage", "12.50", "direct_cost", "tax", json!({}));
        let shown = serde_json::to_value(row.shown().unwrap()).unwrap();
        assert_eq!((&shown["percentage"], &shown["fixed_amount"]), (&json!(12.5), &json!("12.50")));
        let shown = serde_json::to_value(row.calculated(num("3.10")).unwrap()).unwrap();
        assert_eq!((&shown["fixed_amount"], &shown["amount"]), (&json!("12.5"), &json!("3.10")));
    }
}
