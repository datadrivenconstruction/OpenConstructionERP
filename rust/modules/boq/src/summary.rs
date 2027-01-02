//! The resources of a bill added up by name and type, with their ABC classes.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::truthy,
    num::{Num, Plain, float_of, sure},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::{
    access,
    insights::{category_of_text, project},
    money::{Fx, minor_units, shown},
    positions::{self, Position},
    widgets::{rounded, total},
};

#[derive(Serialize)]
struct Place {
    position_id: String,
    resource_idx: usize,
}

#[derive(Default)]
struct Entry {
    name: String,
    kind: String,
    unit: String,
    quantity: f64,
    cost: Num,
    rates: Vec<f64>,
    lines: HashSet<String>,
    variants: Option<Value>,
    stats: Option<Value>,
    currency: Option<String>,
    code: Option<String>,
    labels: HashSet<String>,
    unpicked: bool,
    defaults: HashSet<String>,
    places: Vec<Place>,
}

#[derive(Default)]
struct Gathered {
    at: HashMap<(String, String), usize>,
    entries: Vec<Entry>,
    unconverted: Vec<(String, Num)>,
}

/// What `float(value)` and `Decimal(str(value))` read, or `None` where Python leaves the row out.
fn factor_of(value: Option<&Value>, absent: f64) -> Result<Option<(f64, Num)>, Stop> {
    let Some(value) = value else { return Ok(Some((absent, Num::of_float(absent)?))) };
    let float = match value {
        Value::String(text) => float_of(text)?,
        Value::Number(number) => number.as_f64(),
        Value::Bool(_) => return Err(Stop::Forward("a flag in the place of a number")),
        _ => None,
    };
    let Some(float) = float.filter(|float| float.is_finite()) else { return Ok(None) };
    Ok(Num::read(&shown(value)?)?.map(|exact| (float, exact)))
}

/// `str(raw.get(name, absent))`.
fn word(raw: &Map<String, Value>, name: &str, absent: &str) -> Result<String, Stop> {
    let text = raw.get(name).map(shown).transpose()?;
    Ok(py_strip(text.as_deref().unwrap_or(absent)).to_owned())
}

impl Gathered {
    fn add(
        &mut self,
        raw: &Map<String, Value>,
        fx: &Fx,
        line: &str,
        times: f64,
        index: Option<usize>,
    ) -> Result<(), Stop> {
        let name = match raw.get("name") {
            Some(_) => word(raw, "name", "")?,
            None => word(raw, "code", "")?,
        };
        let kind = word(raw, "type", "other")?.to_lowercase();
        if name.is_empty() {
            return Ok(());
        }
        let unit = word(raw, "unit", "")?;
        let (Some((quantity, exact_quantity)), Some((rate, exact_rate))) =
            (factor_of(raw.get("quantity"), 1.0)?, factor_of(raw.get("unit_rate"), 0.0)?)
        else {
            return Ok(());
        };
        let mut cost = exact_quantity.times(exact_rate)?.times(Num::of_float(times)?)?;
        let currency = crate::money::row_currency(raw)?;
        match fx.factor(&currency)? {
            None => {
                match self.unconverted.iter_mut().find(|(code, _)| *code == currency) {
                    Some((_, amount)) => *amount = amount.plus(cost)?,
                    None => self.unconverted.push((currency, Num::ZERO.plus(cost)?)),
                }
                cost = Num::ZERO;
            }
            Some(factor) => {
                let foreign = !currency.is_empty() && !fx.base.is_empty() && currency != fx.base;
                cost = cost.times(if foreign { factor } else { Num::ONE })?;
            }
        }
        let key = (name.to_lowercase(), kind.clone());
        let at = match self.at.get(&key) {
            Some(at) => *at,
            None => {
                let at = self.entries.len();
                self.at.insert(key, at);
                self.entries.push(Entry { name, kind, unit, ..Entry::default() });
                at
            }
        };
        let entry = &mut self.entries[at];
        entry.quantity += quantity * times;
        entry.cost = entry.cost.plus(cost)?;
        entry.rates.push(rate);
        entry.lines.insert(line.to_owned());
        if entry.variants.is_none()
            && let Some(Value::Array(variants)) = raw.get("available_variants")
            && variants.len() >= 2
        {
            if !variants.iter().all(Value::is_object) {
                return Err(Stop::Forward("variants that are no records"));
            }
            entry.variants = Some(Value::Array(variants.clone()));
        }
        if entry.stats.is_none() {
            let held = raw.get("variant_stats").filter(|value| truthy(value));
            entry.stats = held.or_else(|| raw.get("available_variant_stats")).filter(|v| v.is_object()).cloned();
        }
        let text = |name: &str| raw.get(name).and_then(Value::as_str);
        if entry.currency.is_none() {
            entry.currency = text("currency").filter(|code| !code.is_empty()).map(str::to_owned);
        }
        if entry.code.is_none() {
            entry.code = text("code").map(py_strip).filter(|code| !code.is_empty()).map(str::to_owned);
        }
        match raw.get("variant") {
            Some(Value::Object(variant)) => {
                let label = variant.get("label").and_then(Value::as_str).filter(|label| !label.is_empty());
                entry.labels.extend(label.map(str::to_owned));
            }
            _ => entry.unpicked = true,
        }
        if let Some(pick @ ("mean" | "median")) = text("variant_default") {
            entry.defaults.insert(pick.to_owned());
        }
        if let Some(resource_idx) = index {
            entry.places.push(Place { position_id: line.to_owned(), resource_idx });
        }
        Ok(())
    }

    /// The rows of a line, or the line itself as one resource where it has none.
    fn line(&mut self, position: &Position, fx: &Fx) -> Result<(), Stop> {
        let line = position.line();
        let id = position.row.id.as_str();
        let amount = |text: &str| -> Result<f64, Stop> {
            let number = Num::read(text)?.ok_or(Stop::Forward("a line with an unreadable number"))?;
            number.float()
        };
        let times = amount(line.quantity)?;
        if let Some(Value::Array(rows)) = position.metadata.get("resources")
            && !rows.is_empty()
        {
            for (index, raw) in rows.iter().enumerate() {
                if let Value::Object(raw) = raw {
                    self.add(raw, fx, id, times, Some(index))?;
                }
            }
            return Ok(());
        }
        let description = position.description()?;
        if py_strip(&description).is_empty() {
            return Ok(());
        }
        let rate = amount(line.unit_rate)?;
        if rate * times == 0.0 {
            return Ok(());
        }
        let number = |value: f64| sure(value).map(Value::from);
        let named = |name: &str| position.metadata.get(name).filter(|value| truthy(value));
        let currency = named("currency").or_else(|| named("position_currency")).cloned().unwrap_or_default();
        let mut raw = Map::new();
        raw.insert("name".to_owned(), description.chars().take(80).collect::<String>().into());
        raw.insert("type".to_owned(), category_of_text(&description).into());
        raw.insert("unit".to_owned(), line.unit.into());
        raw.insert("quantity".to_owned(), number(times)?);
        raw.insert("unit_rate".to_owned(), number(rate)?);
        raw.insert("currency".to_owned(), currency);
        self.add(&raw, fx, id, 1.0, None)
    }
}

#[derive(Serialize)]
struct Item {
    name: String,
    r#type: String,
    unit: String,
    total_quantity: f64,
    avg_unit_rate: Plain,
    total_cost: Plain,
    positions_used: usize,
    available_variants: Option<Value>,
    variant_stats: Option<Value>,
    current_variant_label: Option<String>,
    variant_default: Option<String>,
    currency: Option<String>,
    resource_code: Option<String>,
    position_refs: Vec<Place>,
    abc_percentage: f64,
    abc_class: Option<&'static str>,
    #[serde(skip)]
    cost: Num,
}

fn item(entry: Entry, base: &str) -> Result<Item, Stop> {
    let average = if entry.quantity != 0.0 {
        entry.cost.over(Num::of_float(entry.quantity)?)?
    } else if entry.rates.is_empty() {
        Num::ZERO
    } else {
        #[expect(clippy::cast_precision_loss, reason = "a bill has far fewer rows than 2^52")]
        let count = entry.rates.len() as f64;
        Num::of_float(total(entry.rates.iter().copied()) / count)?
    };
    let label = match entry.labels.len() {
        1 if !entry.unpicked => entry.labels.into_iter().next(),
        0 | 1 => None,
        _ => Some("__mixed__".to_owned()),
    };
    let default = if entry.defaults.len() == 1 { entry.defaults.into_iter().next() } else { None };
    let cost = entry.cost.round_even(2)?;
    Ok(Item {
        name: entry.name,
        r#type: entry.kind,
        unit: entry.unit,
        total_quantity: rounded(sure(entry.quantity)?, 3),
        avg_unit_rate: Plain(average.round(2)?),
        total_cost: Plain(cost),
        positions_used: entry.lines.len(),
        available_variants: entry.variants,
        variant_stats: entry.stats,
        current_variant_label: label,
        variant_default: default,
        currency: if base.is_empty() { entry.currency } else { Some(base.to_owned()) },
        resource_code: entry.code,
        position_refs: entry.places,
        abc_percentage: 0.0,
        abc_class: None,
        cost,
    })
}

/// A catalogue of variants is sent with the first resource that has it.
fn once(items: &mut [Item]) -> Result<(), Stop> {
    let (mut codes, mut hashes) = (HashSet::new(), HashSet::new());
    for item in items {
        let Some(Value::Array(variants)) = &item.available_variants else { continue };
        let mut labels = Vec::new();
        for variant in variants {
            labels.push(match variant.get("label") {
                Some(Value::String(label)) => py_strip(label),
                Some(other) if truthy(other) => return Err(Stop::Forward("a variant label that is no text")),
                _ => "",
            });
        }
        let hash = labels.join("|");
        let seen = item.resource_code.as_ref().is_some_and(|code| codes.contains(code))
            || !hash.is_empty() && hashes.contains(&hash);
        if seen {
            item.available_variants = None;
            item.variant_stats = None;
            item.current_variant_label = None;
            item.variant_default = None;
        } else {
            codes.extend(item.resource_code.clone());
            if !hash.is_empty() {
                hashes.insert(hash);
            }
        }
    }
    Ok(())
}

#[derive(Serialize)]
struct Kind {
    count: usize,
    total_cost: Plain,
}

#[derive(Serialize)]
struct Summary {
    total_resources: usize,
    by_type: Map<String, Value>,
    resources: Vec<Item>,
    grand_total: Plain,
    unconverted: Map<String, Value>,
}

pub(crate) async fn resource_summary(ctx: Ctx, user: Principal) -> Outcome {
    const UNWRITTEN: Stop = Stop::Forward("a total that is not written");
    let bill = access::bill(&ctx, &user).await?;
    let indexed: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_boq_markup WHERE boq_id = $1 AND is_active \
         AND lower(markup_type) = 'escalation')",
    )
    .bind(bill)
    .fetch_one(&ctx.pool)
    .await?;
    if indexed {
        return Err(Stop::Forward("a markup line that follows a cost index"));
    }
    let (fx, _) = project(&ctx, bill).await?;
    let mut gathered = Gathered::default();
    positions::each(&ctx.pool, bill, |position| gathered.line(&position, &fx)).await?;
    let mut items = Vec::with_capacity(gathered.entries.len());
    for entry in gathered.entries {
        items.push(item(entry, &fx.base)?);
    }
    items.sort_by(|a, b| b.cost.compare(a.cost).unwrap_or(std::cmp::Ordering::Equal));
    once(&mut items)?;
    let mut kinds: Vec<(String, usize, Num)> = Vec::new();
    let mut grand = Num::ZERO;
    for item in &items {
        let at = kinds.iter().position(|(kind, ..)| *kind == item.r#type).unwrap_or_else(|| {
            kinds.push((item.r#type.clone(), 0, Num::ZERO));
            kinds.len() - 1
        });
        kinds[at].1 += 1;
        kinds[at].2 = kinds[at].2.plus(item.cost)?.round(2)?;
        grand = grand.plus(item.cost)?;
    }
    let grand = grand.round(2)?;
    if grand.is_positive() {
        let whole = grand.float()?;
        let mut cumulative = 0.0;
        for item in &mut items {
            let share = item.cost.float()? / whole * 100.0;
            item.abc_percentage = rounded(share, 2);
            item.abc_class = Some(if cumulative < 80.0 {
                "A"
            } else if cumulative < 95.0 {
                "B"
            } else {
                "C"
            });
            cumulative += share;
        }
    }
    let mut by_type = Map::new();
    for (kind, count, cost) in kinds {
        let row = serde_json::to_value(Kind { count, total_cost: Plain(cost) }).map_err(|_| UNWRITTEN)?;
        by_type.insert(kind, row);
    }
    gathered.unconverted.sort_by(|a, b| a.0.cmp(&b.0));
    let mut unconverted = Map::new();
    for (code, amount) in gathered.unconverted {
        let amount = Plain(amount.round(minor_units(&code))?).to_string();
        unconverted.insert(code, amount.into());
    }
    Reply::json(&Summary {
        total_resources: items.len(),
        by_type,
        resources: items,
        grand_total: Plain(grand),
        unconverted,
    })
}
