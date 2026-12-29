//! Bills with their totals: the register of a project, one bill flat or by section, its statistics.

use std::{
    collections::{BTreeMap, HashMap},
    ops::Range,
};

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Stop,
    json::{Writer, one_decimal, truthy},
    moment,
    num::{Num, Plain, float_of},
    room, rows,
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

/// Bills with more lines than this are read as [`room::big`].
const MANY: i64 = 1000;

/// Wait for a place among the long reads if these bills have many lines.
async fn make_room(pool: &PgPool, bills: &[&str]) -> Result<(), Stop> {
    let sql = "SELECT count(*) FROM (SELECT 1 FROM oe_boq_position WHERE boq_id = ANY($1) LIMIT $2) AS lines";
    let lines: i64 = sqlx::query_scalar(sql).bind(bills).bind(MANY + 1).fetch_one(pool).await?;
    if lines > MANY { room::big().await } else { Ok(()) }
}

/// The sum of the lines of a bill, line by line.
#[derive(Debug, Default)]
struct Costs {
    direct: Num,
    tax_inclusive: Num,
}

impl Costs {
    /// Headers cost nothing; every other line counts, filled in or not. Says what this one adds.
    fn add(&mut self, line: &Line, fx: &Fx) -> Result<Num, Stop> {
        if line.is_section()? {
            return Ok(Num::ZERO);
        }
        let cost = line.cost(fx)?;
        self.direct = self.direct.plus(cost)?;
        if line.is_tax_inclusive() {
            self.tax_inclusive = self.tax_inclusive.plus(cost)?;
        }
        Ok(cost)
    }

    fn totals(&self, steps: &[Step]) -> Result<Totals, Stop> {
        Ok(Totals { direct: self.direct, markups: cascade(self.direct, self.tax_inclusive, steps)? })
    }
}

/// What a bill costs, not rounded.
struct Totals {
    direct: Num,
    /// What each markup line adds, in the order of the lines.
    markups: Vec<Num>,
}

impl Totals {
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

    make_room(&ctx.pool, &ids).await?;

    // The sum of each bill and how many of its lines count.
    let mut lines_of: HashMap<String, (Costs, i64)> = HashMap::new();
    let lines = sqlx::query_as::<_, Priced>(PRICED).bind(&ids).fetch(&ctx.pool);
    rows::each(lines, |line| {
        let metadata = costing(line.metadata.as_deref())?;
        let counts = i64::from(line.counts()?);
        let priced = Line {
            unit: &line.unit,
            description: "",
            quantity: &line.quantity,
            unit_rate: &line.unit_rate,
            total: &line.total,
            metadata: &metadata,
        };
        let (costs, count) = lines_of.entry(line.boq_id.clone()).or_default();
        costs.add(&priced, &fx)?;
        *count += counts;
        Ok(())
    })
    .await?;
    let mut markups_of: HashMap<String, Vec<markups::Row>> = HashMap::new();
    for row in markups::read(&ctx.pool, &ids).await? {
        markups_of.entry(row.boq_id.clone()).or_default().push(row);
    }

    let shown = bills.iter().map(|bill| {
        let steps = steps(markups_of.get(&bill.id).map_or(&[], Vec::as_slice))?;
        let (costs, position_count) = lines_of.remove(&bill.id).unwrap_or_default();
        let totals = costs.totals(&steps)?;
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

/// A bill with its markups, before its lines are read.
struct Bill {
    row: Row,
    markups: Vec<markups::Row>,
    fx: Fx,
}

impl Bill {
    async fn open(ctx: &Ctx, user: &Principal) -> Result<Self, Stop> {
        let id = access::bill(ctx, user).await?;
        make_room(&ctx.pool, &[id]).await?;
        let row = read(&ctx.pool, id).await?;
        Ok(Self { fx: row.fx()?, row, markups: markups::read(&ctx.pool, &[id]).await? })
    }

    /// The totals, after every line has been handed over with what it costs.
    async fn each(&self, ctx: &Ctx, mut take: impl FnMut(Position, Num) -> Result<(), Stop>) -> Result<Totals, Stop> {
        let mut costs = Costs::default();
        let one = |position: Position| -> Result<(), Stop> {
            let cost = costs.add(&position.line(), &self.fx)?;
            take(position, cost)
        };
        positions::each(&ctx.pool, &self.row.id, one).await?;
        costs.totals(&steps(&self.markups)?)
    }
}

#[derive(Serialize)]
struct Sums {
    direct_cost_total: Plain,
    markups_total: Plain,
    grand_total: Plain,
    position_count: usize,
    tax_included_in_prices: bool,
}

/// One bill with its lines in one list.
pub async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let bill = Bill::open(&ctx, &user).await?;
    let head = bill.row.head()?;
    let mut answer = Writer::default();
    answer.fields(&head)?;
    answer.open_list("positions")?;
    let mut position_count = 0;
    let totals = bill
        .each(&ctx, |position, _| {
            position_count += usize::from(!position.line().is_section()? && !position.line().is_empty()?);
            answer.entry(&position.shown()?)
        })
        .await?;
    answer.close_list();
    let money = |amount| Ok::<_, Stop>(Plain(bill.fx.round(through_float(amount, &bill.fx)?)?));
    answer.fields(&Sums {
        direct_cost_total: money(totals.direct)?,
        markups_total: money(totals.markup()?)?,
        grand_total: money(totals.grand()?)?,
        position_count,
        tax_included_in_prices: head.tax_included(),
    })?;
    answer.finish()
}

#[derive(Serialize)]
struct Section<'a> {
    id: &'a str,
    ordinal: &'a str,
    description: &'a str,
    parent_id: Option<&'a str>,
    level: usize,
}

#[derive(Serialize)]
struct Subtotal {
    subtotal: Plain,
}

#[derive(Serialize)]
struct Cascade<'a> {
    direct_cost: Plain,
    markups: Vec<Calculated<'a>>,
    net_total: Plain,
    tax_rate: Option<Plain>,
    tax_amount: Plain,
    grand_total: Plain,
    tax_included_in_prices: bool,
}

/// What the view by section keeps of a line.
struct Kept {
    id: String,
    parent: Option<String>,
    cost: Num,
    is: Is,
}

enum Is {
    /// A header with its ordinal and its description.
    Header(String, String),
    /// Any other line, and where its JSON is.
    Line(Range<usize>),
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
    // The lines come in their own order, so their JSON waits here until the sections are known.
    let (mut lines, mut written) = (Vec::new(), Vec::new());
    let totals = bill
        .each(&ctx, |position, cost| {
            let is = if position.line().is_section()? {
                Is::Header(position.row.ordinal.clone(), position.description()?)
            } else {
                let start = written.len();
                serde_json::to_writer(&mut written, &position.shown()?)
                    .map_err(|_| Stop::Forward("a line that could not be written as JSON"))?;
                Is::Line(start..written.len())
            };
            lines.push(Kept { id: position.row.id, parent: position.row.parent_id, cost, is });
            Ok(())
        })
        .await?;
    let places = lines.iter().map(|line| (&*line.id, line.parent.as_deref(), matches!(line.is, Is::Header(..))));
    let tree = Tree::new(&places.collect::<Vec<_>>())?;

    // A section carries its subsections, and each of those comes after it.
    let mut subtotals = HashMap::new();
    for (at, _) in tree.sections.iter().rev() {
        let mut own = subtotals.remove(at).unwrap_or(Num::ZERO);
        for line in tree.under.get(at).into_iter().flatten() {
            own = own.plus(lines[*line].cost)?;
        }
        subtotals.insert(*at, own);
        if let Some(above) = tree.above.get(at) {
            let sum = subtotals.get(above).copied().unwrap_or(Num::ZERO).plus(own)?;
            subtotals.insert(*above, sum);
        }
    }

    let head = bill.row.head()?;
    let mut answer = Writer::default();
    let list = |answer: &mut Writer, places: &[usize]| {
        answer.open_list("positions")?;
        for at in places {
            if let Is::Line(range) = &lines[*at].is {
                answer.written(&written[range.clone()]);
            }
        }
        answer.close_list();
        Ok::<_, Stop>(())
    };
    answer.fields(&head)?;
    answer.open_list("sections")?;
    for (at, level) in &tree.sections {
        let Is::Header(ordinal, description) = &lines[*at].is else { continue };
        let parent_id = tree.above.get(at).map(|above| lines[*above].id.as_str());
        answer.open_entry();
        answer.fields(&Section { id: &lines[*at].id, ordinal, description, parent_id, level: *level })?;
        list(&mut answer, tree.under.get(at).map_or(&[], Vec::as_slice))?;
        let subtotal = Plain(bill.fx.round(subtotals.get(at).copied().unwrap_or(Num::ZERO))?);
        answer.fields(&Subtotal { subtotal })?;
        answer.close_entry();
    }
    answer.close_list();
    list(&mut answer, &tree.loose)?;

    let amounts = bill.markups.iter().zip(&totals.markups);
    let markups = amounts.map(|(row, amount)| row.calculated(bill.fx.round(*amount)?));
    let net_total = Plain(bill.fx.round(totals.grand()?)?);
    answer.fields(&Cascade {
        direct_cost: Plain(bill.fx.round(totals.direct)?),
        markups: markups.collect::<Result<_, Stop>>()?,
        net_total,
        tax_rate: None,
        tax_amount: Plain(Num::ZERO),
        grand_total: net_total,
        tax_included_in_prices: head.tax_included(),
    })?;
    answer.finish()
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
    let (mut section_count, mut position_count, mut complete, mut classified) = (0, 0, 0, 0);
    let mut rates: BTreeMap<(String, String), Vec<Num>> = BTreeMap::new();
    let (mut units, mut sources) = (Map::new(), Map::new());
    let one = |position: Position, _: Num| -> Result<(), Stop> {
        let line = position.line();
        if line.is_section()? {
            section_count += 1;
            return Ok(());
        }
        if line.is_empty()? {
            return Ok(());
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
        Ok(())
    };
    let totals = bill.each(&ctx, one).await?;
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
        let mut costs = Costs::default();
        for line in lines {
            costs.add(&line, &Fx::default()).unwrap();
        }
        let totals = costs.totals(&[tax]).unwrap();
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
