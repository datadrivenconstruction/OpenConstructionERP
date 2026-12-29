//! Bills with their totals: the register of a project, one bill flat or by section, its statistics.

use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Stop,
    json::{one_decimal, truthy},
    moment,
    num::{Num, Plain, float_of},
    sanitize::sanitised,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::PgPool;

use crate::{
    access,
    markups::{self, Calculated, Step, cascade},
    money::{Fx, Line},
    positions::{self, Position},
    stored::{Fields, costing, object},
};

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    project_id: String,
    name: String,
    description: String,
    status: String,
    metadata: Option<String>,
    created: String,
    updated: String,
    base_date: Option<String>,
    tax_date: Option<String>,
    estimate_type: Option<String>,
    is_locked: bool,
    parent_estimate_id: Option<String>,
    approved_by: Option<String>,
    approved_at: Option<String>,
    variation_request_id: Option<String>,
    currency: Option<String>,
    fx_rates: Option<String>,
}

macro_rules! rows {
    ($rest:literal) => {
        concat!(
            "SELECT b.id, b.project_id, b.name, b.description, b.status, b.metadata::text AS metadata, ",
            moment!("b.created_at"),
            " AS created, ",
            moment!("b.updated_at"),
            " AS updated, b.base_date, b.tax_date, b.estimate_type, b.is_locked, b.parent_estimate_id, ",
            "b.approved_by, b.approved_at, b.variation_request_id, p.currency, p.fx_rates::text AS fx_rates ",
            "FROM oe_boq_boq b JOIN oe_projects_project p ON p.id = b.project_id WHERE ",
            $rest
        )
    };
}

/// The head of a bill. Who started it and what it is a branch of are never told by these reads.
#[derive(Serialize)]
struct Head<'a> {
    id: &'a str,
    project_id: &'a str,
    name: String,
    description: String,
    status: &'a str,
    metadata: Fields,
    created_at: &'a str,
    updated_at: &'a str,
    base_date: Option<&'a str>,
    tax_date: Option<&'a str>,
    estimate_type: Option<&'a str>,
    is_locked: bool,
    parent_estimate_id: Option<&'a str>,
    approved_by: Option<&'a str>,
    approved_at: Option<&'a str>,
    variation_request_id: Option<&'a str>,
    created_by: Option<&'a str>,
    branch_of_id: Option<&'a str>,
}

impl Row {
    fn fx(&self) -> Result<Fx, Stop> {
        Fx::new(self.currency.as_deref(), self.fx_rates.as_deref())
    }

    /// The head as the register shows it, without lock, dates and approval.
    fn listed(&self) -> Result<Head<'_>, Stop> {
        Ok(Head {
            id: &self.id,
            project_id: &self.project_id,
            name: sanitised(&self.name)?,
            description: sanitised(&self.description)?,
            status: &self.status,
            metadata: object(self.metadata.as_deref())?,
            created_at: &self.created,
            updated_at: &self.updated,
            base_date: None,
            tax_date: None,
            estimate_type: None,
            is_locked: false,
            parent_estimate_id: None,
            approved_by: None,
            approved_at: None,
            variation_request_id: None,
            created_by: None,
            branch_of_id: None,
        })
    }

    fn head(&self) -> Result<Head<'_>, Stop> {
        Ok(Head {
            base_date: self.base_date.as_deref(),
            tax_date: self.tax_date.as_deref(),
            estimate_type: self.estimate_type.as_deref(),
            is_locked: self.is_locked,
            parent_estimate_id: self.parent_estimate_id.as_deref(),
            approved_by: self.approved_by.as_deref(),
            approved_at: self.approved_at.as_deref(),
            variation_request_id: self.variation_request_id.as_deref(),
            ..self.listed()?
        })
    }
}

impl Head<'_> {
    fn tax_included(&self) -> bool {
        self.metadata.get("tax_included_in_prices") == Some(&Value::Bool(true))
    }
}

async fn read(pool: &PgPool, bill: &str) -> Result<Row, Stop> {
    let row = sqlx::query_as(rows!("b.id = $1")).bind(bill).fetch_optional(pool).await?;
    row.ok_or(Stop::Forward("the bill is gone"))
}

/// What a bill costs, not rounded.
struct Totals {
    direct: Num,
    /// What each markup line adds, in the order of the lines.
    markups: Vec<Num>,
}

impl Totals {
    /// Headers cost nothing; every other line counts, filled in or not.
    fn of<'a>(lines: impl Iterator<Item = Line<'a>>, steps: &[Step], fx: &Fx) -> Result<Self, Stop> {
        let (mut direct, mut tax_inclusive) = (Num::ZERO, Num::ZERO);
        for line in lines {
            if line.is_section()? {
                continue;
            }
            let cost = line.cost(fx)?;
            direct = direct.plus(cost)?;
            if line.is_tax_inclusive() {
                tax_inclusive = tax_inclusive.plus(cost)?;
            }
        }
        Ok(Self { direct, markups: cascade(direct, tax_inclusive, steps)? })
    }

    fn markup(&self) -> Result<Num, Stop> {
        self.markups.iter().try_fold(Num::ZERO, |sum, amount| sum.plus(*amount))
    }

    fn grand(&self) -> Result<Num, Stop> {
        self.direct.plus(self.markup()?)
    }
}

/// Rounded and taken through a float, as the shared total of Python hands it on.
fn through_float(amount: Num, fx: &Fx) -> Result<Num, Stop> {
    Num::of_float(fx.round(amount)?.float()?)
}

fn steps(rows: &[markups::Row]) -> Result<Vec<Step>, Stop> {
    rows.iter().map(markups::Row::step).collect()
}

// The register of a project.

#[derive(Serialize)]
struct Listed<'a> {
    #[serde(flatten)]
    head: Head<'a>,
    direct_cost_total: Plain,
    markups_total: Plain,
    tax_rate: Option<Plain>,
    tax_amount: Plain,
    grand_total: Plain,
    position_count: i64,
    tax_included_in_prices: bool,
}

/// The columns of a line that a total needs.
#[derive(sqlx::FromRow)]
struct Priced {
    boq_id: String,
    unit: String,
    blank: bool,
    quantity: String,
    unit_rate: String,
    total: String,
    metadata: Option<String>,
}

impl Priced {
    /// Whether the register counts the line. It knows a header by its unit alone.
    fn counts(&self) -> Result<bool, Stop> {
        if matches!(self.unit.as_str(), "" | "section") {
            return Ok(false);
        }
        Ok(!self.blank || float_of(&self.quantity)?.unwrap_or_default() != 0.0)
    }
}

const PRICED: &str = "\
    SELECT boq_id, unit, trim(description) = '' AS blank, quantity, unit_rate, total, metadata::text AS metadata \
      FROM oe_boq_position WHERE boq_id = ANY($1)";

/// The bills of a project, newest first, without those that price a variation or are a branch.
pub async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let bills: Vec<Row> = sqlx::query_as(rows!(
        "b.project_id = $1 AND b.variation_request_id IS NULL AND b.branch_of_id IS NULL \
         ORDER BY b.created_at DESC, b.id DESC LIMIT $2 OFFSET $3"
    ))
    .bind(project)
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await?;
    let Some(first) = bills.first() else { return Reply::json(&[(); 0]) };
    let fx = first.fx()?;
    let ids: Vec<&str> = bills.iter().map(|bill| bill.id.as_str()).collect();

    let lines: Vec<Priced> = sqlx::query_as(PRICED).bind(&ids).fetch_all(&ctx.pool).await?;
    let mut lines_of: HashMap<&str, Vec<(&Priced, Fields)>> = HashMap::new();
    for line in &lines {
        lines_of.entry(&line.boq_id).or_default().push((line, costing(line.metadata.as_deref())?));
    }
    let mut markups_of: HashMap<String, Vec<markups::Row>> = HashMap::new();
    for row in markups::read(&ctx.pool, &ids).await? {
        markups_of.entry(row.boq_id.clone()).or_default().push(row);
    }

    let shown = bills.iter().map(|bill| {
        let lines = lines_of.get(bill.id.as_str()).map_or(&[][..], Vec::as_slice);
        let priced = lines.iter().map(|(line, metadata)| Line {
            unit: &line.unit,
            description: "",
            quantity: &line.quantity,
            unit_rate: &line.unit_rate,
            total: &line.total,
            metadata,
        });
        let steps = steps(markups_of.get(&bill.id).map_or(&[], Vec::as_slice))?;
        let totals = Totals::of(priced, &steps, &fx)?;
        let mut position_count = 0;
        for (line, _) in lines {
            position_count += i64::from(line.counts()?);
        }
        let head = bill.listed()?;
        Ok(Listed {
            tax_included_in_prices: head.tax_included(),
            head,
            direct_cost_total: Plain(through_float(totals.direct, &fx)?),
            markups_total: Plain(through_float(totals.markup()?, &fx)?),
            tax_rate: None,
            tax_amount: Plain(Num::ZERO),
            grand_total: Plain(through_float(totals.grand()?, &fx)?),
            position_count,
        })
    });
    Reply::json(&shown.collect::<Result<Vec<_>, Stop>>()?)
}

// One bill.

/// A bill with its lines and markups, read once for whichever view is asked.
struct Bill {
    row: Row,
    positions: Vec<Position>,
    markups: Vec<markups::Row>,
    fx: Fx,
}

impl Bill {
    async fn open(ctx: &Ctx, user: &Principal) -> Result<Self, Stop> {
        let id = access::bill(ctx, user).await?;
        let row = read(&ctx.pool, id).await?;
        oe_core::room::held("before");
        let positions = positions::read(&ctx.pool, id).await?;
        oe_core::room::held("rows");
        Ok(Self {
            fx: row.fx()?,
            row,
            positions: positions.into_iter().map(Position::new).collect::<Result<_, _>>()?,
            markups: markups::read(&ctx.pool, &[id]).await?,
        })
    }

    fn totals(&self) -> Result<Totals, Stop> {
        Totals::of(self.positions.iter().map(Position::line), &steps(&self.markups)?, &self.fx)
    }
}

#[derive(Serialize)]
struct Detail<'a> {
    #[serde(flatten)]
    head: Head<'a>,
    positions: Vec<positions::Shown<'a>>,
    direct_cost_total: Plain,
    markups_total: Plain,
    grand_total: Plain,
    position_count: usize,
    tax_included_in_prices: bool,
}

/// One bill with its lines in one list.
pub async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let bill = Bill::open(&ctx, &user).await?;
    let totals = bill.totals()?;
    let money = |amount| Ok::<_, Stop>(Plain(bill.fx.round(through_float(amount, &bill.fx)?)?));
    let mut position_count = 0;
    for position in &bill.positions {
        position_count += usize::from(!position.line().is_section()? && !position.line().is_empty()?);
    }
    let head = bill.row.head()?;
    oe_core::room::held("rows and records");
    let positions = bill.positions.iter().map(Position::shown).collect::<Result<_, _>>()?;
    oe_core::room::held("rows, records and the tree");
    let reply = Reply::json(&Detail {
        tax_included_in_prices: head.tax_included(),
        head,
        positions,
        direct_cost_total: money(totals.direct)?,
        markups_total: money(totals.markup()?)?,
        grand_total: money(totals.grand()?)?,
        position_count,
    });
    oe_core::room::held("rows, records, tree and body");
    reply
}

#[derive(Serialize)]
struct Section<'a> {
    id: &'a str,
    ordinal: &'a str,
    description: String,
    parent_id: Option<&'a str>,
    level: usize,
    positions: Vec<positions::Shown<'a>>,
    subtotal: Plain,
}

#[derive(Serialize)]
struct Structured<'a> {
    #[serde(flatten)]
    head: Head<'a>,
    sections: Vec<Section<'a>>,
    positions: Vec<positions::Shown<'a>>,
    direct_cost: Plain,
    markups: Vec<Calculated<'a>>,
    net_total: Plain,
    tax_rate: Option<Plain>,
    tax_amount: Plain,
    grand_total: Plain,
    tax_included_in_prices: bool,
}

/// Where the lines of a bill hang. All numbers are places in the list of lines.
#[derive(Debug, Default, PartialEq)]
struct Tree {
    /// The sections, each before its own subsections, with their depth.
    sections: Vec<(usize, usize)>,
    /// The section above a section.
    above: HashMap<usize, usize>,
    /// The lines right under a section.
    under: HashMap<usize, Vec<usize>>,
    /// The lines in no section.
    loose: Vec<usize>,
}

impl Tree {
    /// From the id, the parent and whether it is a header, of every line in its order.
    fn new(lines: &[(&str, Option<&str>, bool)]) -> Result<Self, Stop> {
        let headers = lines.iter().enumerate().filter(|(_, line)| line.2).map(|(at, line)| (line.0, at));
        let place: HashMap<&str, usize> = headers.collect();
        let mut tree = Self::default();
        let mut below: HashMap<usize, Vec<usize>> = HashMap::new();
        let mut early = Vec::new();
        for (at, (_, parent, header)) in lines.iter().enumerate() {
            match (parent.and_then(|parent| place.get(parent)), header) {
                (Some(&parent), true) => {
                    tree.above.insert(at, parent);
                    below.entry(parent).or_default().push(at);
                }
                (Some(&parent), false) if parent < at => tree.under.entry(parent).or_default().push(at),
                // Python adds a line that stands before its section after the others.
                (Some(&parent), false) => early.push((parent, at)),
                (None, true) => {}
                (None, false) => tree.loose.push(at),
            }
        }
        for (parent, at) in early {
            tree.under.entry(parent).or_default().push(at);
        }
        let roots = lines.iter().enumerate().filter(|(at, line)| line.2 && !tree.above.contains_key(at));
        let mut waiting: Vec<(usize, usize)> = roots.map(|(at, _)| (at, 0)).rev().collect();
        while let Some((at, level)) = waiting.pop() {
            tree.sections.push((at, level));
            waiting.extend(below.get(&at).into_iter().flatten().rev().map(|child| (*child, level + 1)));
        }
        if tree.sections.len() != lines.iter().filter(|line| line.2).count() {
            return Err(Stop::Forward("sections that contain each other"));
        }
        Ok(tree)
    }
}

/// One bill by section, with subtotals and the amount of each markup line.
pub async fn structured(ctx: Ctx, user: Principal) -> Outcome {
    let bill = Bill::open(&ctx, &user).await?;
    let totals = bill.totals()?;
    let mut lines = Vec::with_capacity(bill.positions.len());
    for position in &bill.positions {
        lines.push((position.row.id.as_str(), position.row.parent_id.as_deref(), position.line().is_section()?));
    }
    let tree = Tree::new(&lines)?;
    let shown = |places: Option<&Vec<usize>>| {
        places.into_iter().flatten().map(|at| bill.positions[*at].shown()).collect::<Result<Vec<_>, _>>()
    };

    // A section carries its subsections, and each of those comes after it.
    let mut subtotals = HashMap::new();
    for (at, _) in tree.sections.iter().rev() {
        let mut own = subtotals.remove(at).unwrap_or(Num::ZERO);
        for line in tree.under.get(at).into_iter().flatten() {
            own = own.plus(bill.positions[*line].line().cost(&bill.fx)?)?;
        }
        subtotals.insert(*at, own);
        if let Some(above) = tree.above.get(at) {
            let sum = subtotals.get(above).copied().unwrap_or(Num::ZERO).plus(own)?;
            subtotals.insert(*above, sum);
        }
    }
    let mut sections = Vec::with_capacity(tree.sections.len());
    for (at, level) in &tree.sections {
        let position = &bill.positions[*at];
        sections.push(Section {
            id: &position.row.id,
            ordinal: &position.row.ordinal,
            description: position.description()?,
            parent_id: tree.above.get(at).map(|above| bill.positions[*above].row.id.as_str()),
            level: *level,
            positions: shown(tree.under.get(at))?,
            subtotal: Plain(bill.fx.round(subtotals.get(at).copied().unwrap_or(Num::ZERO))?),
        });
    }

    let amounts = bill.markups.iter().zip(&totals.markups);
    let markups = amounts.map(|(row, amount)| row.calculated(bill.fx.round(*amount)?));
    let net_total = Plain(bill.fx.round(totals.grand()?)?);
    let head = bill.row.head()?;
    Reply::json(&Structured {
        tax_included_in_prices: head.tax_included(),
        head,
        sections,
        positions: shown(Some(&tree.loose))?,
        direct_cost: Plain(bill.fx.round(totals.direct)?),
        markups: markups.collect::<Result<_, Stop>>()?,
        net_total,
        tax_rate: None,
        tax_amount: Plain(Num::ZERO),
        grand_total: net_total,
    })
}

#[derive(Serialize)]
struct Average {
    unit: String,
    currency: String,
    avg_unit_rate: Plain,
    position_count: usize,
}

#[derive(Serialize)]
struct Statistics<'a> {
    boq_id: &'a str,
    boq_name: &'a str,
    status: &'a str,
    position_count: usize,
    section_count: usize,
    direct_cost: Plain,
    grand_total: Plain,
    avg_unit_rate: Option<Plain>,
    avg_unit_rate_by_unit: Vec<Average>,
    completion_pct: f64,
    unit_breakdown: Map<String, Value>,
    source_breakdown: Map<String, Value>,
    classification_coverage_pct: f64,
    created_at: &'a str,
    updated_at: &'a str,
}

/// `round(part / whole * 100, 1)`: the exact value decides, a tie goes to the even digit.
fn percentage(part: usize, whole: usize) -> f64 {
    if whole == 0 {
        return 0.0;
    }
    one_decimal(part as f64 / whole as f64 * 100.0)
}

/// Counted in the order in which each key first appears.
fn count(counts: &mut Map<String, Value>, key: String) {
    let seen = counts.get(&key).and_then(Value::as_u64).unwrap_or_default();
    counts.insert(key, (seen + 1).into());
}

pub async fn statistics(ctx: Ctx, user: Principal) -> Outcome {
    let bill = Bill::open(&ctx, &user).await?;
    let totals = bill.totals()?;
    let (mut section_count, mut position_count, mut complete, mut classified) = (0, 0, 0, 0);
    let mut rates: BTreeMap<(String, String), Vec<Num>> = BTreeMap::new();
    let (mut units, mut sources) = (Map::new(), Map::new());
    for position in &bill.positions {
        let line = position.line();
        if line.is_section()? {
            section_count += 1;
            continue;
        }
        if line.is_empty()? {
            continue;
        }
        position_count += 1;
        let unit = py_strip(line.unit);
        let rate = Num::read(line.unit_rate)?.unwrap_or(Num::ZERO);
        if rate.is_positive() {
            let currency =
                Some(line.currency()).filter(|code| !code.is_empty()).unwrap_or_else(|| bill.fx.base.clone());
            rates.entry((unit.to_owned(), currency)).or_default().push(rate);
            complete += usize::from(Num::read(line.quantity)?.is_some_and(Num::is_positive));
        }
        count(&mut units, if unit.is_empty() { "other".into() } else { unit.to_lowercase() });
        let source = &position.row.source;
        count(&mut sources, if source.is_empty() { "manual".into() } else { source.clone() });
        classified += usize::from(position.classification.values().any(truthy));
    }
    let averages = rates.into_iter().map(|((unit, currency), rates)| {
        let sum = rates.iter().try_fold(Num::ZERO, |sum, rate| sum.plus(*rate))?;
        let mean = sum.over(Num::new(rates.len() as u128, 0))?;
        Ok(Average { unit, currency, avg_unit_rate: Plain(mean.round(2)?), position_count: rates.len() })
    });
    let averages = averages.collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Statistics {
        boq_id: &bill.row.id,
        boq_name: &bill.row.name,
        status: &bill.row.status,
        position_count,
        section_count,
        direct_cost: Plain(bill.fx.round(totals.direct)?),
        grand_total: Plain(bill.fx.round(Num::of_float(totals.grand()?.float()?)?)?),
        avg_unit_rate: if let [only] = averages.as_slice() { Some(only.avg_unit_rate) } else { None },
        avg_unit_rate_by_unit: averages,
        completion_pct: percentage(complete, position_count),
        unit_breakdown: units,
        source_breakdown: sources,
        classification_coverage_pct: percentage(classified, position_count),
        created_at: &bill.row.created,
        updated_at: &bill.row.updated,
    })
}

// The records a bill keeps in its metadata.

async fn entry(ctx: &Ctx, user: &Principal, name: &str) -> Result<Option<Value>, Stop> {
    let bill = access::bill(ctx, user).await?;
    let sql = "SELECT metadata::text FROM oe_boq_boq WHERE id = $1";
    let text: Option<Option<String>> = sqlx::query_scalar(sql).bind(bill).fetch_optional(&ctx.pool).await?;
    let text = text.flatten().ok_or(Stop::Forward("a bill without its record"))?;
    let value: Value = serde_json::from_str(&text).map_err(|_| Stop::Forward("a stored record of another shape"))?;
    Ok(value.get(name).cloned())
}

pub async fn columns(ctx: Ctx, user: Principal) -> Outcome {
    match entry(&ctx, &user, "custom_columns").await? {
        None => Reply::json(&[(); 0]),
        Some(list) => Reply::json(&crate::stored::objects(&list)?),
    }
}

pub async fn variables(ctx: Ctx, user: Principal) -> Outcome {
    match entry(&ctx, &user, "variables").await? {
        Some(list) if list.is_array() => Reply::json(&crate::stored::objects(&list)?),
        _ => Reply::json(&[(); 0]),
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_tree_of_sections() {
        let tree = Tree::new(&[
            ("early", Some("b"), false),
            ("a", None, true),
            ("a1", Some("a"), false),
            ("b", Some("gone"), true),
            ("b1", Some("b"), false),
            ("a.b", Some("a"), true),
            ("deep", Some("a.b"), true),
            ("deep1", Some("deep"), false),
            ("child of a line", Some("a1"), false),
            ("free", None, false),
        ])
        .unwrap();
        assert_eq!(tree.sections, [(1, 0), (5, 1), (6, 2), (3, 0)]);
        assert_eq!(tree.under[&3], [4, 0]);
        assert_eq!(tree.under[&6], [7]);
        assert_eq!(tree.loose, [8, 9]);
        assert_eq!(tree.above, HashMap::from([(5, 1), (6, 5)]));
        assert!(Tree::new(&[("a", Some("b"), true), ("b", Some("a"), true)]).is_err());
        assert!(Tree::new(&[("a", Some("a"), true)]).is_err());
        assert_eq!(Tree::new(&[]).unwrap(), Tree::default());
    }

    #[test]
    fn percentages() {
        for (part, whole, rounded) in [
            (0, 0, 0.0),
            (1, 3, 33.3),
            (2, 3, 66.7),
            (1, 16, 6.2),
            (3, 16, 18.8),
            (5, 16, 31.2),
            (7, 16, 43.8),
            (4, 4, 100.0),
        ] {
            assert_eq!(percentage(part, whole), rounded, "{part} of {whole}");
        }
    }

    #[test]
    fn totals_of_a_bill() {
        let (plain, inclusive) = (json!({}), json!({"tax_inclusive": true}));
        let line = |unit, quantity, total, metadata: &'_ Value| (unit, quantity, total, metadata.clone());
        let lines = [
            line("", "0", "999", &plain),
            line("m2", "2", "100.005", &plain),
            line("m2", "0", "1", &plain),
            line("m3", "1", "50", &inclusive),
        ];
        let lines = lines.iter().map(|(unit, quantity, total, metadata)| Line {
            unit,
            description: "",
            quantity,
            unit_rate: "0",
            total,
            metadata: metadata.as_object().unwrap(),
        });
        let tax = Step {
            charge: markups::Charge::Percentage(Num::new(20, 0)),
            on_running_sum: true,
            is_tax: true,
            compounds: true,
            threshold: None,
        };
        let totals = Totals::of(lines, &[tax], &Fx::default()).unwrap();
        assert_eq!(totals.direct.to_string(), "151.005");
        assert_eq!(totals.markup().unwrap().to_string(), "20.201");
        assert_eq!(through_float(totals.grand().unwrap(), &Fx::default()).unwrap().to_string(), "171.21");
        assert_eq!(through_float(Num::new(5, 0), &Fx::default()).unwrap().to_string(), "5.0");
    }

    #[test]
    fn what_the_register_counts() {
        let line = |unit: &str, blank, quantity: &str| Priced {
            boq_id: String::new(),
            unit: unit.into(),
            blank,
            quantity: quantity.into(),
            unit_rate: "0".into(),
            total: "0".into(),
            metadata: None,
        };
        assert!(line("m", false, "0").counts().unwrap() && line("m", true, "1").counts().unwrap());
        assert!(line("Section", false, "0").counts().unwrap());
        assert!(!line("m", true, "0.00").counts().unwrap() && !line("m", true, "x").counts().unwrap());
        assert!(!line("section", false, "1").counts().unwrap() && !line("", false, "1").counts().unwrap());
    }
}
