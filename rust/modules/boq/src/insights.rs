//! What is worked out from the lines of one bill: how far the estimate is, where its cost lies and
//! how it differs from another bill.

use std::collections::{HashMap, HashSet, hash_map::Entry};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::truthy,
    num::{Num, Plain},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

use crate::{
    access, markups,
    money::{Fx, shown},
    positions::{self, Position},
    totals::{Costs, steps},
    widgets::{number, rounded, total},
};

/// `_resolve_project_fx`, with the country of the project.
pub(crate) async fn project(ctx: &Ctx, bill: &str) -> Result<(Fx, Option<String>), Stop> {
    let (currency, rates, country): (Option<String>, Option<String>, Option<String>) = sqlx::query_as(
        "SELECT p.currency, p.fx_rates::text, p.country_code FROM oe_boq_boq b \
         JOIN oe_projects_project p ON p.id = b.project_id WHERE b.id = $1",
    )
    .bind(bill)
    .fetch_one(&ctx.pool)
    .await?;
    Ok((Fx::new(currency.as_deref(), rates.as_deref())?, country))
}

struct Class {
    label: &'static str,
    accuracy: (&'static str, &'static str),
    definition: (u8, u8),
    methodology: &'static str,
}

/// AACE 18R-97, class 1 first.
const AACE: [Class; 5] = [
    Class {
        label: "Definitive / Check / Bid",
        accuracy: ("-10%", "+15%"),
        definition: (65, 100),
        methodology: "Detailed unit costs with detailed takeoff and resource-loaded schedule. \
                      Based on complete or near-complete design.",
    },
    Class {
        label: "Control / Bid / Tender",
        accuracy: ("-15%", "+20%"),
        definition: (30, 75),
        methodology: "Detailed unit costs with forced detailed takeoff. Based on detailed design or tender \
                      documentation.",
    },
    Class {
        label: "Budget / Authorization",
        accuracy: ("-20%", "+30%"),
        definition: (10, 40),
        methodology: "Semi-detailed unit costs with assembly-level line items. Based on preliminary design or \
                      developed design.",
    },
    Class {
        label: "Feasibility / Study",
        accuracy: ("-30%", "+50%"),
        definition: (1, 15),
        methodology: "Equipment-factored or parametric models. Based on schematic or conceptual design \
                      information.",
    },
    Class {
        label: "Screening / Order of Magnitude",
        accuracy: ("-50%", "+100%"),
        definition: (0, 2),
        methodology: "Capacity-factored, parametric models, judgment, or analogy. Based on very limited project \
                      information.",
    },
];

/// Canadian classes, A first.
const CANADIAN: [Class; 4] = [
    Class {
        label: "Pre-tender Estimate",
        accuracy: ("-5%", "+10%"),
        definition: (65, 100),
        methodology: "Based on complete or near-complete tender documentation with firm subcontractor and \
                      supplier pricing. Comparable to AACE Class 1.",
    },
    Class {
        label: "Detailed Estimate",
        accuracy: ("-10%", "+15%"),
        definition: (30, 70),
        methodology: "Based on developed design with detailed quantity takeoff and trade-level pricing. \
                      Comparable to AACE Class 2.",
    },
    Class {
        label: "Substantive Estimate",
        accuracy: ("-15%", "+30%"),
        definition: (5, 30),
        methodology: "Based on schematic design with elemental unit rates and outline specification. \
                      Comparable to AACE Class 3.",
    },
    Class {
        label: "Order of Magnitude",
        accuracy: ("-30%", "+50%"),
        definition: (0, 5),
        methodology: "High-level estimate based on gross floor area or capacity, used for initial project \
                      screening. Comparable to AACE Class 5/4.",
    },
];

fn aace(lines: usize, rates: f64, resources: f64) -> usize {
    if lines < 5 || rates < 20.0 {
        5
    } else if lines < 20 || rates < 50.0 {
        4
    } else if lines < 50 || rates < 75.0 {
        3
    } else if lines < 100 || resources < 90.0 {
        2
    } else {
        1
    }
}

fn canadian(lines: usize, rates: f64, resources: f64) -> usize {
    if lines < 10 || rates < 30.0 {
        3
    } else if lines < 50 || rates < 70.0 {
        2
    } else if lines < 100 || resources < 85.0 {
        1
    } else {
        0
    }
}

#[derive(Default, Serialize)]
struct Metrics {
    total_positions: usize,
    positions_with_rates: usize,
    positions_with_resources: usize,
    positions_with_classification: usize,
    rate_completeness_pct: f64,
    resource_completeness_pct: f64,
    classification_completeness_pct: f64,
}

#[derive(Serialize)]
struct Classified {
    estimate_class: Value,
    classification_system: &'static str,
    class_label: &'static str,
    accuracy_low: &'static str,
    accuracy_high: &'static str,
    definition_level_low: u8,
    definition_level_high: u8,
    methodology: &'static str,
    metrics: Metrics,
}

pub(crate) async fn classification(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let (_, country) = project(&ctx, bill).await?;
    let mut seen = Metrics::default();
    positions::each(&ctx.pool, bill, |position| {
        let line = position.line();
        if line.is_section()? {
            return Ok(());
        }
        let rated = number(Some(line.unit_rate))? > 0.0;
        seen.total_positions += 1;
        seen.positions_with_rates += usize::from(rated);
        let whole = rated && !py_strip(line.description).is_empty() && number(Some(line.quantity))? > 0.0;
        seen.positions_with_resources += usize::from(whole);
        seen.positions_with_classification += usize::from(position.classification.values().any(truthy));
        Ok(())
    })
    .await?;
    let lines = seen.total_positions;
    #[expect(clippy::cast_precision_loss, reason = "a bill has far fewer lines than 2^52")]
    let share = |part: usize| if lines == 0 { 0.0 } else { part as f64 / lines as f64 * 100.0 };
    let (rates, resources) = (share(seen.positions_with_rates), share(seen.positions_with_resources));
    seen.rate_completeness_pct = rounded(rates, 1);
    seen.resource_completeness_pct = rounded(resources, 1);
    seen.classification_completeness_pct = rounded(share(seen.positions_with_classification), 1);
    let canada = country.is_some_and(|code| py_strip(&code).to_uppercase() == "CA");
    let (system, class, estimate_class) = if canada {
        let at = canadian(lines, rates, resources);
        ("ca_cca", &CANADIAN[at], Value::from(["A", "B", "C", "D"][at]))
    } else {
        let class = aace(lines, rates, resources);
        ("aace", &AACE[class - 1], Value::from(class))
    };
    Reply::json(&Classified {
        estimate_class,
        classification_system: system,
        class_label: class.label,
        accuracy_low: class.accuracy.0,
        accuracy_high: class.accuracy.1,
        definition_level_low: class.definition.0,
        definition_level_high: class.definition.1,
        methodology: class.methodology,
        metrics: seen,
    })
}

const MATERIAL: &[&str] = &[
    "beton",
    "concrete",
    "stahl",
    "steel",
    "holz",
    "timber",
    "wood",
    "ziegel",
    "brick",
    "glas",
    "glass",
    "daemmung",
    "insulation",
    "fliesen",
    "tile",
    "putz",
    "plaster",
    "farbe",
    "paint",
    "rohr",
    "pipe",
    "kabel",
    "cable",
    "mortar",
    "kies",
    "gravel",
    "sand",
    "zement",
    "cement",
    "bitumen",
    "asphalt",
    "kupfer",
    "copper",
    "aluminium",
    "aluminum",
    "lieferung",
    "delivery",
    "material",
];
const LABOR: &[&str] = &[
    "montage",
    "installation",
    "verlegung",
    "laying",
    "einbau",
    "abbruch",
    "demolition",
    "aushub",
    "excavation",
    "erdarbeit",
    "earthwork",
    "schalung",
    "formwork",
    "bewehrung",
    "reinforcement",
    "anstrich",
    "painting",
    "labor",
    "labour",
    "arbeit",
    "work",
    "verlegen",
    "install",
    "mauern",
    "betonieren",
];
const MACHINERY: &[&str] = &[
    "kran",
    "crane",
    "bagger",
    "excavator",
    "machine",
    "maschine",
    "mechanism",
    "pump",
    "pumpe",
    "lader",
    "loader",
    "walze",
    "roller",
    "planierraupe",
    "bulldozer",
    "dozer",
];
const EQUIPMENT: &[&str] =
    &["geruest", "scaffold", "equipment", "geraet", "container", "transport", "miete", "rental", "hire"];

/// `_classify_position_category`: the first list with a word found in the description.
pub(crate) fn category_of_text(description: &str) -> &'static str {
    let text = description.to_lowercase();
    [("material", MATERIAL), ("labor", LABOR), ("machinery", MACHINERY), ("equipment", EQUIPMENT)]
        .into_iter()
        .find(|(_, words)| words.iter().any(|word| text.contains(word)))
        .map_or("other", |(category, _)| category)
}

/// `_normalize_resource_category`.
fn category_of_type(kind: &str) -> &'static str {
    match py_strip(&kind.to_lowercase()) {
        "labor" | "labour" | "work" | "lohn" | "arbeit" => "labor",
        "material" | "materials" | "mat" | "baustoff" | "baustoffe" => "material",
        "machinery" | "machine" | "maschine" | "mechanism" | "mechanisms" => "machinery",
        "equipment" | "plant" | "geraet" => "equipment",
        "subcontractor" | "sub" | "nachunternehmer" | "fremdleistung" => "subcontractor",
        _ => "other",
    }
}

/// `_str_to_float` of a stored value.
fn float(value: Option<&Value>) -> Result<f64, Stop> {
    Ok(match value {
        Some(Value::String(text)) => number(Some(text))?,
        Some(Value::Number(value)) => value.as_f64().filter(|value| value.is_finite()).unwrap_or(0.0),
        Some(Value::Bool(yes)) => f64::from(u8::from(*yes)),
        _ => 0.0,
    })
}

/// Amounts by a name, in the order the names are first met.
#[derive(Default)]
struct Sums {
    at: HashMap<String, usize>,
    rows: Vec<Sum>,
}

struct Sum {
    name: String,
    category: &'static str,
    amount: Num,
    items: usize,
    lines: HashSet<String>,
}

impl Sums {
    fn add(&mut self, name: &str, category: &'static str, amount: Num, line: Option<&str>) -> Result<(), Stop> {
        let at = match self.at.get(name) {
            Some(at) => *at,
            None => {
                let (name, at) = (name.to_owned(), self.rows.len());
                self.at.insert(name.clone(), at);
                self.rows.push(Sum { name, category, amount: Num::ZERO, items: 0, lines: HashSet::new() });
                at
            }
        };
        let sum = &mut self.rows[at];
        sum.category = category;
        sum.amount = sum.amount.plus(amount)?;
        sum.items += 1;
        sum.lines.extend(line.map(str::to_owned));
        Ok(())
    }

    /// The largest first; equal ones stay as they are.
    fn sorted(mut self) -> Vec<Sum> {
        self.rows.sort_by(|a, b| b.amount.compare(a.amount).unwrap_or(std::cmp::Ordering::Equal));
        self.rows
    }
}

#[derive(Default)]
struct Breakdown {
    direct: Num,
    costs: Costs,
    categories: Sums,
    resources: Sums,
}

impl Breakdown {
    fn add(&mut self, position: &Position, fx: &Fx) -> Result<(), Stop> {
        let line = position.line();
        if line.is_section()? {
            return Ok(());
        }
        let cost = self.costs.add(&line, fx)?;
        self.direct = self.direct.plus(cost)?;
        let mut shares: Vec<(&'static str, String, f64)> = Vec::new();
        let rows = position.metadata.get("resources").and_then(Value::as_array);
        for row in rows.into_iter().flatten().filter_map(Value::as_object) {
            let given = |name: &str| row.get(name).filter(|value| !value.is_null());
            let weight = match (given("quantity"), given("unit_rate")) {
                (Some(quantity), Some(rate)) => float(Some(quantity))? * float(Some(rate))?,
                _ => float(row.get("total"))?,
            };
            let weight = if weight.is_finite() { weight } else { 0.0 };
            let Some(factor) = fx.factor(&crate::money::row_currency(row)?)? else { continue };
            let kind = row.get("type").map(shown).transpose()?;
            let name = row.get("name").map(shown).transpose()?;
            shares.push((
                category_of_type(kind.as_deref().unwrap_or("other")),
                name.as_deref().unwrap_or("Unknown").to_owned(),
                weight * factor.float()?,
            ));
        }
        let sum = total(shares.iter().map(|share| share.2));
        let id = position.row.id.as_str();
        if shares.is_empty() || sum == 0.0 || !sum.is_finite() {
            let category = category_of_text(line.description);
            let short: String = line.description.chars().take(60).collect();
            self.categories.add(category, category, cost, None)?;
            return self.resources.add(&short, category, cost, Some(id));
        }
        let mut allotted = Num::ZERO;
        let last = shares.len() - 1;
        for (index, (category, name, weight)) in shares.into_iter().enumerate() {
            let amount = if index == last {
                cost.minus(allotted)?
            } else {
                let amount = cost.times(Num::of_float(weight / sum)?)?;
                allotted = allotted.plus(amount)?;
                amount
            };
            self.categories.add(category, category, amount, None)?;
            self.resources.add(&name, category, amount, Some(id))?;
        }
        Ok(())
    }
}

#[derive(Serialize)]
struct Category {
    r#type: String,
    amount: Plain,
    percentage: f64,
    item_count: usize,
}

#[derive(Serialize)]
struct Markup<'a> {
    name: &'a str,
    percentage: f64,
    amount: Plain,
}

#[derive(Serialize)]
struct Resource {
    name: String,
    r#type: &'static str,
    total_cost: Plain,
    positions_count: usize,
}

#[derive(Serialize)]
struct CostBreakdown<'a> {
    boq_id: &'a str,
    grand_total: Plain,
    direct_cost: Plain,
    categories: Vec<Category>,
    markups: Vec<Markup<'a>>,
    top_resources: Vec<Resource>,
}

pub(crate) async fn cost_breakdown(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let (fx, _) = project(&ctx, bill).await?;
    let mut seen = Breakdown::default();
    positions::each(&ctx.pool, bill, |position| seen.add(&position, &fx)).await?;
    let direct = seen.direct;
    let mut categories = Vec::new();
    for sum in seen.categories.sorted() {
        let percentage =
            if direct.is_positive() { sum.amount.over(direct)?.times(Num::HUNDRED)?.float()? } else { 0.0 };
        categories.push(Category {
            r#type: sum.name,
            amount: Plain(fx.round(sum.amount)?),
            percentage: rounded(percentage, 1),
            item_count: sum.items,
        });
    }
    let rows = markups::read(&ctx.pool, &[bill]).await?;
    let mut lines = Vec::new();
    let mut charged = Num::ZERO;
    let amounts = seen.costs.totals(&steps(&rows)?)?.markups;
    for (row, amount) in rows.iter().zip(amounts) {
        if row.is_active {
            let amount = fx.round(amount)?;
            lines.push(Markup { name: &row.name, percentage: number(Some(&row.percentage))?, amount: Plain(amount) });
            charged = charged.plus(amount)?;
        }
    }
    let grand = fx.round(fx.round(direct)?.plus(charged)?)?;
    let mut top_resources = Vec::new();
    for sum in seen.resources.sorted().into_iter().take(10) {
        top_resources.push(Resource {
            name: sum.name,
            r#type: sum.category,
            total_cost: Plain(fx.round(sum.amount)?),
            positions_count: sum.lines.len(),
        });
    }
    Reply::json(&CostBreakdown {
        boq_id: bill,
        grand_total: Plain(grand),
        direct_cost: Plain(fx.round(direct)?),
        categories,
        markups: lines,
        top_resources,
    })
}

/// A priced line of one side of a comparison.
struct Side {
    reference_code: Option<String>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
    total: String,
    currency: String,
    base: Num,
}

/// `_to_decimal` of a stored text.
fn decimal(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

/// `_quantize_money_str`.
fn four(amount: Num) -> Result<String, Stop> {
    Ok(amount.round_even(4)?.to_string())
}

/// The lines in order, and where each key is.
type Keyed = (Vec<(String, Side)>, HashMap<String, usize>);

/// The lines of a bill by what they are matched on, the first of equal ones.
async fn side(ctx: &Ctx, bill: &str, fx: &Fx) -> Result<Keyed, Stop> {
    let (mut rows, mut at) = (Vec::new(), HashMap::new());
    positions::each(&ctx.pool, bill, |position| {
        let line = position.line();
        if line.is_section()? {
            return Ok(());
        }
        let row = &position.row;
        let reference = py_strip(row.reference_code.as_deref().unwrap_or_default());
        let key =
            if reference.is_empty() { format!("ord:{}", py_strip(&row.ordinal)) } else { format!("rc:{reference}") };
        if let Entry::Vacant(slot) = at.entry(key) {
            let side = Side {
                reference_code: row.reference_code.clone(),
                ordinal: row.ordinal.clone(),
                description: row.description.clone(),
                unit: row.unit.clone(),
                quantity: row.quantity.clone(),
                unit_rate: row.unit_rate.clone(),
                total: row.total.clone(),
                currency: line.currency(),
                base: line.cost(fx)?,
            };
            let key = slot.key().clone();
            slot.insert(rows.len());
            rows.push((key, side));
        }
        Ok(())
    })
    .await?;
    Ok((rows, at))
}

#[derive(Serialize)]
struct Compared {
    change_type: &'static str,
    match_key: String,
    reference_code: Option<String>,
    ordinal: String,
    description: String,
    unit: String,
    old_quantity: Option<String>,
    new_quantity: Option<String>,
    old_unit_rate: Option<String>,
    new_unit_rate: Option<String>,
    old_total: Option<String>,
    new_total: Option<String>,
    old_total_base: Option<String>,
    new_total_base: Option<String>,
    currency: String,
    total_delta_base: String,
}

#[derive(Default, Serialize)]
struct Summary {
    base_currency: String,
    added: usize,
    removed: usize,
    qty_changed: usize,
    rate_changed: usize,
    changed: usize,
    unchanged: usize,
    old_direct_cost_base: String,
    new_direct_cost_base: String,
    direct_cost_delta_base: String,
}

#[derive(Serialize)]
struct Comparison<'a> {
    base_boq_id: &'a str,
    other_boq_id: &'a str,
    base_boq_name: String,
    other_boq_name: String,
    summary: Summary,
    rows: Vec<Compared>,
}

fn compared(
    key: String,
    old: Option<&Side>,
    new: Option<&Side>,
    summary: &mut Summary,
) -> Result<Option<Compared>, Stop> {
    let Some(shown) = new.or(old) else { return Ok(None) };
    let (change_type, count) = match (old, new) {
        (Some(_), None) => ("removed", &mut summary.removed),
        (None, _) => ("added", &mut summary.added),
        (Some(old), Some(new)) => {
            let differ = |a: &str, b: &str| -> Result<bool, Stop> { Ok(!decimal(a)?.minus(decimal(b)?)?.is_zero()) };
            match (differ(&old.quantity, &new.quantity)?, differ(&old.unit_rate, &new.unit_rate)?) {
                (true, true) => ("changed", &mut summary.changed),
                (true, false) => ("qty_changed", &mut summary.qty_changed),
                (false, true) => ("rate_changed", &mut summary.rate_changed),
                (false, false) => ("unchanged", &mut summary.unchanged),
            }
        }
    };
    *count += 1;
    let stored = |side: Option<&Side>, text: fn(&Side) -> &str| side.map(|side| four(decimal(text(side))?)).transpose();
    let delta = new.map_or(Num::ZERO, |side| side.base).minus(old.map_or(Num::ZERO, |side| side.base))?;
    Ok(Some(Compared {
        change_type,
        match_key: key,
        // `new.reference_code or old.reference_code` on a pair.
        reference_code: match (old, new) {
            (Some(old), Some(new)) if new.reference_code.as_deref().unwrap_or_default().is_empty() => {
                old.reference_code.clone()
            }
            _ => shown.reference_code.clone(),
        },
        ordinal: shown.ordinal.clone(),
        description: shown.description.clone(),
        unit: shown.unit.clone(),
        old_quantity: stored(old, |side| &side.quantity)?,
        new_quantity: stored(new, |side| &side.quantity)?,
        old_unit_rate: stored(old, |side| &side.unit_rate)?,
        new_unit_rate: stored(new, |side| &side.unit_rate)?,
        old_total: stored(old, |side| &side.total)?,
        new_total: stored(new, |side| &side.total)?,
        old_total_base: old.map(|side| four(side.base)).transpose()?,
        new_total_base: new.map(|side| four(side.base)).transpose()?,
        currency: shown.currency.clone(),
        total_delta_base: four(delta)?,
    }))
}

pub(crate) async fn compare(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let other = ctx.id("other_id")?;
    access::named_bill(&ctx, &user, other).await?;
    let mut names = Vec::new();
    for id in [bill, other] {
        let name: String =
            sqlx::query_scalar("SELECT name FROM oe_boq_boq WHERE id = $1").bind(id).fetch_one(&ctx.pool).await?;
        names.push(name);
    }
    let [base_boq_name, other_boq_name] =
        <[String; 2]>::try_from(names).map_err(|_| Stop::Forward("a bill that is gone"))?;
    let ((base_fx, _), (other_fx, _)) = (project(&ctx, bill).await?, project(&ctx, other).await?);
    let (old_rows, old_at) = side(&ctx, bill, &base_fx).await?;
    let (new_rows, new_at) = side(&ctx, other, &other_fx).await?;
    let sum = |rows: &[(String, Side)]| rows.iter().try_fold(Num::ZERO, |sum, (_, side)| sum.plus(side.base));
    let (old_total, new_total) = (sum(&old_rows)?, sum(&new_rows)?);
    let currency = if base_fx.base.is_empty() { &other_fx.base } else { &base_fx.base };
    let mut summary = Summary {
        base_currency: currency.clone(),
        old_direct_cost_base: four(old_total)?,
        new_direct_cost_base: four(new_total)?,
        direct_cost_delta_base: four(new_total.minus(old_total)?)?,
        ..Summary::default()
    };
    let mut rows = Vec::new();
    for (key, old) in &old_rows {
        let new = new_at.get(key).map(|at| &new_rows[*at].1);
        rows.extend(compared(key.clone(), Some(old), new, &mut summary)?);
    }
    for (key, new) in &new_rows {
        if !old_at.contains_key(key) {
            rows.extend(compared(key.clone(), None, Some(new), &mut summary)?);
        }
    }
    Reply::json(&Comparison { base_boq_id: bill, other_boq_id: other, base_boq_name, other_boq_name, summary, rows })
}
