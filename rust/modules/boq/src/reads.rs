//! What a project's estimate costs by classification, the ranking of a bill's lines, and the trees of
//! branches and revisions with their totals.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Db, Outcome, Principal, Reply, Stop, moment,
    num::{Num, Plain},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

use crate::{
    access, markups,
    money::{Fx, Line, minor_units},
    positions,
    stored::{costing, object},
    widgets,
};

const OTHER: Stop = Stop::Forward("a stored value Python reads its own way");

#[derive(sqlx::FromRow)]
struct Costed {
    unit: String,
    description: String,
    quantity: String,
    unit_rate: String,
    total: String,
    classification: Option<String>,
    metadata: Option<String>,
}

#[derive(Serialize)]
struct Rollup {
    code: String,
    label: String,
    total: f64,
    position_count: usize,
}

/// `str(value or "").strip()` of a stored code.
fn code(value: Option<&Value>) -> Result<String, Stop> {
    match value {
        None | Some(Value::Null | Value::Bool(false)) => Ok(String::new()),
        Some(Value::String(text)) => Ok(py_strip(text).to_owned()),
        Some(Value::Number(number)) if number.is_i64() => {
            Ok(if number.as_i64() == Some(0) { String::new() } else { number.to_string() })
        }
        Some(_) => Err(OTHER),
    }
}

pub(crate) async fn cost_rollup(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let group = ctx.query("group_by").unwrap_or("din276");
    let key = if group == "cost_code" { "din276" } else { group };
    let bills = widgets::governing_bills(&ctx.pool, project).await?;
    let lines: Vec<Costed> = sqlx::query_as(
        "SELECT unit, description, quantity, unit_rate, total, classification::text AS classification, \
         metadata::text AS metadata FROM oe_boq_position WHERE boq_id = ANY($1) AND unit NOT IN ('', 'section') \
         ORDER BY sort_order, ordinal LIMIT 20000",
    )
    .bind(bills)
    .fetch_all(&ctx.pool)
    .await?;
    if lines.is_empty() {
        return Reply::json(&[(); 0]);
    }
    let facts: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    let (currency, rates) = facts.unwrap_or_default();
    let fx = Fx::new(currency.as_deref(), rates.as_deref())?;
    let mut buckets: Vec<(String, Num, usize)> = Vec::new();
    let mut at: HashMap<String, usize> = HashMap::new();
    for line in &lines {
        let classification = match line.classification.as_deref() {
            Some(text) => serde_json::from_str::<Value>(text).map_err(|_| OTHER)?,
            None => Value::Null,
        };
        let found = code(classification.get(key))?;
        let found = if found.is_empty() { "(unclassified)".to_owned() } else { found };
        let metadata = costing(line.metadata.as_deref())?;
        let cost = Line {
            unit: &line.unit,
            description: &line.description,
            quantity: &line.quantity,
            unit_rate: &line.unit_rate,
            total: &line.total,
            metadata: &metadata,
        }
        .cost(&fx)?;
        let index = *at.entry(found.clone()).or_insert_with(|| {
            buckets.push((found, Num::ZERO, 0));
            buckets.len() - 1
        });
        buckets[index].1 = buckets[index].1.plus(cost)?;
        buckets[index].2 += 1;
    }
    let mut failed = None;
    buckets.sort_by(|a, b| {
        let by_total = b.1.compare(a.1).unwrap_or_else(|stop| {
            failed = Some(stop);
            std::cmp::Ordering::Equal
        });
        by_total.then_with(|| a.0.cmp(&b.0))
    });
    if let Some(stop) = failed {
        return Err(stop);
    }
    let rows = buckets.into_iter().map(|(code, total, position_count)| {
        Ok(Rollup { label: code.clone(), code, total: total.round(2)?.float()?, position_count })
    });
    Reply::json(&rows.collect::<Result<Vec<_>, Stop>>()?)
}

struct Ranked {
    id: String,
    ordinal: String,
    description: String,
    unit: String,
    total: Num,
}

#[derive(Serialize)]
struct AbcPosition {
    position_id: String,
    ordinal: String,
    description: String,
    unit: String,
    total: Plain,
    share_pct: Plain,
    cumulative_pct: Plain,
    abc_class: &'static str,
}

#[derive(Serialize)]
struct AbcClass {
    abc_class: &'static str,
    positions: usize,
    total: Plain,
    share_pct: Plain,
}

#[derive(Serialize)]
struct Abc {
    grand_total: Plain,
    positions: Vec<AbcPosition>,
    classes: Vec<AbcClass>,
}

/// `build_abc_report`: the class is taken from the share before a line.
fn ranked(mut priced: Vec<Ranked>) -> Result<Abc, Stop> {
    let mut failed = None;
    priced.sort_by(|a, b| {
        let by_total = b.total.compare(a.total).unwrap_or_else(|stop| {
            failed = Some(stop);
            std::cmp::Ordering::Equal
        });
        by_total.then_with(|| a.ordinal.cmp(&b.ordinal))
    });
    if let Some(stop) = failed {
        return Err(stop);
    }
    let grand = priced.iter().try_fold(Num::ZERO, |sum, line| sum.plus(line.total))?;
    let hundred = Num::new(100, 0);
    let mut before = Num::ZERO;
    let mut positions = Vec::new();
    for line in priced {
        let share = line.total.times(hundred)?.over(grand)?;
        let class = if before.compare(Num::new(80, 0))?.is_lt() {
            "A"
        } else if before.compare(Num::new(95, 0))?.is_lt() {
            "B"
        } else {
            "C"
        };
        before = before.plus(share)?;
        let cumulative = if before.compare(hundred)?.is_gt() { hundred } else { before };
        positions.push(AbcPosition {
            position_id: line.id,
            ordinal: line.ordinal,
            description: line.description,
            unit: line.unit,
            total: Plain(line.total.round(2)?),
            share_pct: Plain(share.round(2)?),
            cumulative_pct: Plain(cumulative.round(2)?),
            abc_class: class,
        });
    }
    let mut classes = Vec::new();
    for class in ["A", "B", "C"] {
        let members = positions.iter().filter(|line| line.abc_class == class);
        let count = members.clone().count();
        // The sum of the rounded totals.
        let total = members.map(|line| line.total.0).try_fold(Num::ZERO, Num::plus)?;
        let share = if grand.is_zero() { Num::ZERO } else { total.times(hundred)?.over(grand)?.round(2)? };
        classes.push(AbcClass { abc_class: class, positions: count, total: Plain(total), share_pct: Plain(share) });
    }
    Ok(Abc { grand_total: Plain(grand.round(2)?), positions, classes })
}

pub(crate) async fn abc(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let mut priced = Vec::new();
    positions::each(&ctx.pool, bill, |position| {
        let line = position.line();
        let left_out = position.metadata.get("gaeb_provis").and_then(Value::as_str);
        if line.is_section()? || left_out.is_some_and(|p| py_strip(p).to_lowercase() == "withouttotal") {
            return Ok(());
        }
        let total = Num::read(&position.row.total)?.ok_or(OTHER)?;
        if total.is_positive() {
            let description = position.description()?;
            priced.push(Ranked {
                total,
                description,
                id: position.row.id,
                ordinal: position.row.ordinal,
                unit: position.row.unit,
            });
        }
        Ok(())
    })
    .await?;
    Reply::json(&ranked(priced)?)
}

/// What `BOQRepository.totals_for_boqs` gives for a bill: stored totals added by the database,
/// without conversion, and the markups in their simple form.
struct Money {
    direct: Num,
    markups: Num,
    grand: Num,
}

const DIRECT: &str = "\
    SELECT boq_id, sum(CASE WHEN total ~ '^\\s*[-+]?[0-9]+(\\.[0-9]+)?([eE][-+]?[0-9]+)?\\s*$' \
                            THEN total::double precision ELSE 0 END) \
      FROM oe_boq_position \
     WHERE boq_id = ANY($1) \
       AND NOT (lower(coalesce(trim(unit), '')) IN ('', 'section') \
                AND coalesce(CASE WHEN quantity ~ '^\\s*[-+]?[0-9]+(\\.[0-9]+)?([eE][-+]?[0-9]+)?\\s*$' \
                                  THEN quantity::double precision ELSE 0 END, 0) = 0 \
                AND coalesce(CASE WHEN unit_rate ~ '^\\s*[-+]?[0-9]+(\\.[0-9]+)?([eE][-+]?[0-9]+)?\\s*$' \
                                  THEN unit_rate::double precision ELSE 0 END, 0) = 0) \
       AND lower(trim(coalesce(metadata ->> 'gaeb_provis', ''))) != 'withouttotal' \
     GROUP BY boq_id";

async fn plain_totals(pool: &Db, bills: &[&str]) -> Result<HashMap<String, Money>, Stop> {
    let sums: Vec<(String, Option<f64>)> = sqlx::query_as(DIRECT).bind(bills).fetch_all(pool).await?;
    let mut direct = HashMap::new();
    for (bill, sum) in sums {
        direct.insert(bill, Num::of_float(sum.unwrap_or(0.0))?);
    }
    let currencies: Vec<(String, Option<String>)> = sqlx::query_as(
        "SELECT b.id, p.currency FROM oe_boq_boq b JOIN oe_projects_project p ON p.id = b.project_id \
         WHERE b.id = ANY($1)",
    )
    .bind(bills)
    .fetch_all(pool)
    .await?;
    let currencies: HashMap<String, Option<String>> = currencies.into_iter().collect();
    let lines: Vec<(String, Option<String>, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT boq_id, markup_type, percentage, fixed_amount, apply_to FROM oe_boq_markup \
         WHERE boq_id = ANY($1) AND is_active ORDER BY sort_order",
    )
    .bind(bills)
    .fetch_all(pool)
    .await?;
    let mut totals = HashMap::new();
    for bill in bills {
        let direct = direct.get(*bill).copied().unwrap_or(Num::ZERO);
        let mut running = direct;
        for (_, kind, percentage, fixed, apply_to) in lines.iter().filter(|line| line.0 == *bill) {
            if apply_to.as_deref().is_some_and(|to| to.eq_ignore_ascii_case("final_price")) {
                return Err(Stop::Forward("a markup on the final price"));
            }
            let read = |text: &Option<String>| -> Result<Num, Stop> {
                match text.as_deref() {
                    None | Some("") => Ok(Num::ZERO),
                    Some(text) => Num::read(text)?.ok_or(OTHER),
                }
            };
            match kind.as_deref() {
                Some("percentage") => {
                    let cumulative = matches!(apply_to.as_deref(), Some("cumulative" | "subtotal"));
                    let base = if cumulative { running } else { direct };
                    running = running.plus(base.times(read(percentage)?)?.over(Num::new(100, 0))?)?;
                }
                Some("fixed") => running = running.plus(read(fixed)?)?,
                _ => {}
            }
        }
        let currency = currencies.get(*bill).and_then(Option::as_deref).filter(|currency| !currency.is_empty());
        let places = currency.map_or(2, minor_units);
        let money = Money {
            direct: direct.round(places)?,
            markups: running.minus(direct)?.round(places)?,
            grand: running.round(places)?,
        };
        totals.insert((*bill).to_owned(), money);
    }
    Ok(totals)
}

/// Full name, else email, of each of these users.
async fn names(pool: &Db, users: &[&str]) -> Result<HashMap<String, String>, Stop> {
    let rows: Vec<(String, Option<String>, Option<String>)> =
        sqlx::query_as("SELECT id, full_name, email FROM oe_users_user WHERE id = ANY($1)")
            .bind(users)
            .fetch_all(pool)
            .await?;
    let named = |name: Option<String>| name.filter(|name| !name.is_empty());
    Ok(rows.into_iter().map(|(id, full, email)| (id, named(full).or(named(email)).unwrap_or_default())).collect())
}

#[derive(sqlx::FromRow)]
pub(crate) struct Version {
    pub(crate) id: String,
    project_id: String,
    name: String,
    status: String,
    is_locked: bool,
    created: String,
    created_by: Option<String>,
    parent_estimate_id: Option<String>,
    branch_of_id: Option<String>,
    metadata: Option<String>,
}

macro_rules! versions {
    ($rest:literal) => {
        concat!(
            "SELECT id, project_id, name, status, is_locked, ",
            moment!("created_at"),
            " AS created, created_by, parent_estimate_id, branch_of_id, metadata::text AS metadata ",
            "FROM oe_boq_boq WHERE ",
            $rest
        )
    };
}

/// The bills of a lineage walk; a real chain is a handful.
const MOST: usize = 500;

impl Version {
    fn metadata(&self) -> Result<Value, Stop> {
        match self.metadata.as_deref() {
            Some(text) => serde_json::from_str(text).map_err(|_| OTHER),
            None => Ok(Value::Null),
        }
    }

    /// An estimate branch or a what-if scenario.
    fn is_alternative(&self) -> Result<bool, Stop> {
        Ok(self.branch_of_id.is_some() || self.metadata()?.get("scenario").is_some_and(Value::is_object))
    }

    /// The revision number written on the bill.
    pub(crate) fn number(&self) -> Result<Option<i64>, Stop> {
        let metadata = self.metadata()?;
        Ok(metadata.pointer("/revision/number").and_then(Value::as_i64).filter(|number| *number >= 0))
    }
}

async fn version(pool: &Db, bill: &str) -> Result<Option<Version>, Stop> {
    Ok(sqlx::query_as(versions!("id = $1")).bind(bill).fetch_optional(pool).await?)
}

/// The first bill of the chain and every formal revision below it, oldest first.
pub(crate) async fn members(pool: &Db, bill: &str) -> Result<Vec<Version>, Stop> {
    let mut node = version(pool, bill).await?.ok_or(Stop::Forward("the bill is gone"))?;
    let mut seen: HashSet<String> = HashSet::from([node.id.clone()]);
    while let Some(parent) = node.parent_estimate_id.clone() {
        if node.is_alternative()? {
            break;
        }
        let Some(parent) = version(pool, &parent).await? else { break };
        if parent.project_id != node.project_id || seen.contains(&parent.id) || seen.len() > MOST {
            break;
        }
        if parent.is_alternative()? {
            break;
        }
        seen.insert(parent.id.clone());
        node = parent;
    }
    let (root, project) = (node.id.clone(), node.project_id.clone());
    let mut seen: HashSet<String> = HashSet::from([root.clone()]);
    let mut frontier = vec![root.clone()];
    let mut family = vec![node];
    while !frontier.is_empty() && family.len() < MOST {
        let children: Vec<Version> =
            sqlx::query_as(versions!("parent_estimate_id = ANY($1) AND project_id = $2 ORDER BY id"))
                .bind(&frontier)
                .bind(&project)
                .fetch_all(pool)
                .await?;
        frontier.clear();
        for child in children {
            if !seen.contains(&child.id) && !child.is_alternative()? {
                seen.insert(child.id.clone());
                frontier.push(child.id.clone());
                family.push(child);
            }
        }
    }
    let mut keyed = Vec::new();
    for member in family {
        let key = (member.id != root, member.created.clone(), member.number()?.unwrap_or(-1), member.id.clone());
        keyed.push((key, member));
    }
    // `moment` drops a fraction of zero, which would sort after the fractions of the same second.
    keyed.sort_by(|((a, b, c, d), _), ((e, f, g, h), _)| {
        (a, b.trim_end_matches('Z'), c, d).cmp(&(e, f.trim_end_matches('Z'), g, h))
    });
    Ok(keyed.into_iter().map(|(_, member)| member).collect())
}

#[derive(Serialize)]
struct Revision<'a> {
    boq_id: &'a str,
    number: i64,
    label: String,
    number_is_derived: bool,
    name: &'a str,
    status: &'a str,
    is_locked: bool,
    parent_id: Option<&'a str>,
    created_at: &'a str,
    created_by: Option<&'a str>,
    created_by_name: Option<&'a str>,
    grand_total: Plain,
    delta_vs_parent: Option<Plain>,
    is_current: bool,
}

#[derive(Serialize)]
struct Lineage<'a> {
    boq_id: &'a str,
    root_id: &'a str,
    current_in_lineage: bool,
    previous_id: Option<&'a str>,
    next_id: Option<&'a str>,
    revisions: Vec<Revision<'a>>,
}

pub(crate) async fn lineage(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let family = members(&ctx.pool, bill).await?;
    let Some(root) = family.first() else { return Err(OTHER) };
    let ids: Vec<&str> = family.iter().map(|member| member.id.as_str()).collect();
    let totals = plain_totals(&ctx.pool, &ids).await?;
    let authors: Vec<&str> = family.iter().filter_map(|member| member.created_by.as_deref()).collect();
    let authors = names(&ctx.pool, &authors).await?;
    let grand = |id: &str| totals.get(id).map_or(Num::ZERO, |money| money.grand);
    let mut revisions = Vec::new();
    for (place, member) in family.iter().enumerate() {
        let is_root = member.id == root.id;
        let stored = if is_root { Some(0) } else { member.number()? };
        let number = match stored {
            Some(number) => number,
            None => i64::try_from(place).map_err(|_| OTHER)?,
        };
        let parent = member.parent_estimate_id.as_deref().filter(|_| !is_root);
        let delta = match parent.filter(|parent| ids.contains(parent)) {
            Some(parent) => Some(Plain(grand(&member.id).minus(grand(parent))?)),
            None => None,
        };
        revisions.push(Revision {
            boq_id: &member.id,
            number,
            label: format!("R{number}"),
            number_is_derived: stored.is_none(),
            name: &member.name,
            status: &member.status,
            is_locked: member.is_locked,
            parent_id: parent,
            created_at: &member.created,
            created_by: member.created_by.as_deref(),
            created_by_name: member
                .created_by
                .as_ref()
                .and_then(|id| authors.get(id))
                .map(String::as_str)
                .filter(|name| !name.is_empty()),
            grand_total: Plain(grand(&member.id)),
            delta_vs_parent: delta,
            is_current: member.id == bill,
        });
    }
    let position = ids.iter().position(|id| *id == bill);
    Reply::json(&Lineage {
        boq_id: bill,
        root_id: &root.id,
        current_in_lineage: position.is_some(),
        previous_id: position.and_then(|at| at.checked_sub(1)).map(|at| ids[at]),
        next_id: position.and_then(|at| ids.get(at + 1)).copied(),
        revisions,
    })
}

#[derive(sqlx::FromRow)]
struct Branch {
    boq_id: String,
    parent_boq_id: Option<String>,
    status: String,
    note: Option<String>,
    created: Option<String>,
    created_by: Option<String>,
    base_snapshot_id: Option<String>,
    source_snapshot_id: Option<String>,
    merged_at: Option<String>,
    merged_by: Option<String>,
    merge_snapshot_id: Option<String>,
}

#[derive(sqlx::FromRow)]
struct Header {
    id: String,
    name: String,
    project_id: String,
    is_locked: bool,
    created: Option<String>,
    created_by: Option<String>,
}

/// `datetime.isoformat()`.
macro_rules! iso {
    () => {
        r#"replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+', '+') AS created"#
    };
}

#[derive(Serialize, Clone)]
struct Choice {
    id: String,
    name: String,
    set_id: String,
    set_name: String,
    boq_id: Option<String>,
}

#[derive(Serialize)]
struct Node {
    boq_id: String,
    name: String,
    is_main: bool,
    parent_boq_id: Option<String>,
    status: String,
    note: String,
    is_locked: bool,
    created_at: Option<String>,
    created_by: Option<String>,
    author: String,
    position_count: i64,
    direct_cost: Plain,
    grand_total: Plain,
    delta_vs_parent: Option<Plain>,
    base_snapshot_id: Option<String>,
    source_snapshot_id: Option<String>,
    merged_at: Option<String>,
    merged_by: Option<String>,
    merge_snapshot_id: Option<String>,
    design_option: Option<Choice>,
}

#[derive(Serialize)]
struct Tree {
    main_boq_id: String,
    currency: String,
    can_merge: bool,
    nodes: Vec<Node>,
    design_options: Vec<Choice>,
}

pub(crate) async fn branch_tree(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let main: Option<String> = sqlx::query_scalar("SELECT main_boq_id FROM oe_boq_branch WHERE boq_id = $1")
        .bind(bill)
        .fetch_optional(&ctx.pool)
        .await?;
    let main = main.unwrap_or_else(|| bill.to_owned());
    let branches: Vec<Branch> = sqlx::query_as(concat!(
        "SELECT boq_id, parent_boq_id, status, note, ",
        iso!(),
        ", created_by, base_snapshot_id, source_snapshot_id, merged_at, merged_by, merge_snapshot_id ",
        "FROM oe_boq_branch WHERE main_boq_id = $1 ORDER BY oe_boq_branch.created_at"
    ))
    .bind(&main)
    .fetch_all(&ctx.pool)
    .await?;
    let ids: Vec<&str> =
        std::iter::once(main.as_str()).chain(branches.iter().map(|branch| branch.boq_id.as_str())).collect();
    let headers: Vec<Header> = sqlx::query_as(concat!(
        "SELECT id, name, project_id, is_locked, ",
        iso!(),
        ", created_by FROM oe_boq_boq WHERE id = ANY($1)"
    ))
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await?;
    let headers: HashMap<&str, &Header> = headers.iter().map(|header| (header.id.as_str(), header)).collect();
    let totals = plain_totals(&ctx.pool, &ids).await?;
    let counts: Vec<(String, i64)> =
        sqlx::query_as("SELECT boq_id, count(*) FROM oe_boq_position WHERE boq_id = ANY($1) GROUP BY boq_id")
            .bind(&ids)
            .fetch_all(&ctx.pool)
            .await?;
    let counts: HashMap<String, i64> = counts.into_iter().collect();
    let authors: Vec<&str> = branches
        .iter()
        .filter_map(|branch| branch.created_by.as_deref())
        .chain(headers.values().filter_map(|header| header.created_by.as_deref()))
        .collect();
    let authors = names(&ctx.pool, &authors).await?;
    let author = |id: Option<&String>| id.and_then(|id| authors.get(id)).cloned().unwrap_or_default();
    let main_header = headers.get(main.as_str()).copied();
    let project = main_header.map(|header| header.project_id.as_str());
    let currency: Option<Option<String>> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(&ctx.pool)
        .await?;
    let currency = currency.flatten().unwrap_or_default();
    let places = if currency.is_empty() { 2 } else { minor_units(&currency) };
    let options: Vec<(String, Option<String>, String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT o.id, o.name, o.set_id, o.boq_id, s.name FROM oe_design_options_option o \
         JOIN oe_design_options_set s ON s.id = o.set_id WHERE o.project_id = $1 ORDER BY s.name, o.sort_order",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let options: Vec<Choice> = options
        .into_iter()
        .map(|(id, name, set, priced, set_name)| Choice {
            id,
            name: name.unwrap_or_default(),
            set_id: set,
            set_name: set_name.unwrap_or_default(),
            boq_id: priced,
        })
        .collect();
    let option = |bill: &str| options.iter().find(|o| o.boq_id.as_deref() == Some(bill)).cloned();
    let grand = |id: &str| totals.get(id).map_or(Num::ZERO, |money| money.grand);
    let direct = |id: &str| totals.get(id).map_or(Num::ZERO, |money| money.direct);
    let money = |amount: Num| Ok::<_, Stop>(Plain(amount.round_even(places)?));
    let count = |id: &str| counts.get(id).copied().unwrap_or(0);

    let mut nodes = vec![Node {
        boq_id: main.clone(),
        name: main_header.map(|header| header.name.clone()).unwrap_or_default(),
        is_main: true,
        parent_boq_id: None,
        status: "open".to_owned(),
        note: String::new(),
        is_locked: main_header.is_some_and(|header| header.is_locked),
        created_at: main_header.and_then(|header| header.created.clone()),
        created_by: main_header.and_then(|header| header.created_by.clone()),
        author: author(main_header.and_then(|header| header.created_by.as_ref())),
        position_count: count(&main),
        direct_cost: money(direct(&main))?,
        grand_total: money(grand(&main))?,
        delta_vs_parent: None,
        base_snapshot_id: None,
        source_snapshot_id: None,
        merged_at: None,
        merged_by: None,
        merge_snapshot_id: None,
        design_option: option(&main),
    }];
    for branch in &branches {
        let Some(header) = headers.get(branch.boq_id.as_str()) else { continue };
        let parent = branch.parent_boq_id.as_deref().filter(|parent| headers.contains_key(parent)).unwrap_or(&main);
        nodes.push(Node {
            boq_id: branch.boq_id.clone(),
            name: header.name.clone(),
            is_main: false,
            parent_boq_id: Some(parent.to_owned()),
            status: branch.status.clone(),
            note: branch.note.clone().unwrap_or_default(),
            is_locked: header.is_locked,
            created_at: branch.created.clone(),
            created_by: branch.created_by.clone(),
            author: author(branch.created_by.as_ref()),
            position_count: count(&branch.boq_id),
            direct_cost: money(direct(&branch.boq_id))?,
            grand_total: money(grand(&branch.boq_id))?,
            delta_vs_parent: Some(money(grand(&branch.boq_id).minus(grand(parent))?)?),
            base_snapshot_id: branch.base_snapshot_id.clone(),
            source_snapshot_id: branch.source_snapshot_id.clone(),
            merged_at: branch.merged_at.clone(),
            merged_by: branch.merged_by.clone(),
            merge_snapshot_id: branch.merge_snapshot_id.clone(),
            design_option: option(&branch.boq_id),
        });
    }
    Reply::json(&Tree {
        main_boq_id: main,
        currency,
        can_merge: user.is_admin() || ctx.holds(&user, "boq.branch_merge")?,
        nodes,
        design_options: options,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_that_crosses_eighty_still_belongs_to_a() {
        let line = |id: &str, total: u128| Ranked {
            id: id.into(),
            ordinal: id.into(),
            description: String::new(),
            unit: String::new(),
            total: Num::new(total, 0),
        };
        let report = ranked(vec![line("b", 15), line("a", 79), line("c", 6)]).unwrap();
        let classes: Vec<&str> = report.positions.iter().map(|line| line.abc_class).collect();
        assert_eq!(classes, ["A", "A", "B"]);
        assert_eq!(report.grand_total.to_string(), "100.00");
    }
}
