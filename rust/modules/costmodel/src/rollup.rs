//! The cost spine rolled up: what every downstream record puts on a cost line.

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Outcome, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, stripped},
    json::dumps,
    num::{Num, Plain},
    projects,
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::making::{fx, in_base};
use crate::write::{LINE_PROJECT, done, project_of};
use crate::{Account, AccountRow, tree, written};

#[derive(Serialize, Default, Clone)]
struct Links {
    boq_position_ids: Vec<String>,
    budget_line_ids: Vec<String>,
    po_item_ids: Vec<String>,
    contract_line_ids: Vec<String>,
    rfq_ids: Vec<String>,
}

#[derive(Serialize)]
struct Rolled {
    cost_line_id: String,
    code: String,
    control_account_id: Option<String>,
    description: String,
    currency: String,
    estimate_amount: String,
    budget_planned: String,
    budget_committed: String,
    budget_actual: String,
    po_committed: String,
    contracted_value: String,
    claimed_to_date: String,
    variance_estimate_vs_budget: String,
    links: Links,
}

#[derive(FromRow)]
struct CostLine {
    id: String,
    code: String,
    control_account_id: Option<String>,
    description: String,
    currency: String,
    estimate_amount: Option<String>,
}

/// The grouped sums of one project, by cost line.
#[derive(Default)]
struct Sums {
    /// Planned, committed, actual.
    budget: HashMap<String, Num3>,
    po: HashMap<String, Num3>,
    contracted: HashMap<String, Num3>,
    claimed: HashMap<String, Num3>,
    links: HashMap<String, Links>,
}

/// Sums that start at `Decimal("0")`.
#[derive(Clone, Copy)]
struct Num3([Num; 3]);

impl Default for Num3 {
    fn default() -> Self {
        Self([Num::new(0, 0); 3])
    }
}

fn add(sum: &mut Num, amount: Num) -> Result<(), Stop> {
    *sum = sum.plus(amount)?;
    Ok(())
}

fn plain(number: Num) -> String {
    Plain(number).to_string()
}

fn code_of(currency: Option<&str>) -> String {
    py_strip(currency.unwrap_or_default()).to_uppercase()
}

/// A split row is shared out by Python's vectors.
async fn split(db: &mut PgConnection, source: &str, rows: &[String]) -> Result<(), Stop> {
    let stored: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_costmodel_line_allocation WHERE source_type = $1 AND source_id::text = ANY($2))",
    )
    .bind(source)
    .bind(rows)
    .fetch_one(db)
    .await?;
    if stored {
        return Err(Stop::Forward("a row split over several cost lines"));
    }
    Ok(())
}

/// A budget line: its cost line and id, the planned, committed and actual amounts and their currency.
type Budgeted = (String, String, Option<String>, Option<String>, Option<String>, Option<String>);
/// An ordered item: its cost line and id, its amount, and the currency and status of the order.
type Ordered = (String, String, Option<String>, Option<String>, String);

async fn sums(db: &mut PgConnection, project: &str) -> Result<Sums, Stop> {
    let (base, rates) = fx(db, project).await?;
    let value = |raw: Option<&str>, currency: &str| in_base(raw.unwrap_or_default(), currency, &base, &rates);
    let mut all = Sums::default();

    let budget: Vec<Budgeted> = sqlx::query_as(
        "SELECT cost_line_id::text, id::text, planned_amount::text, committed_amount::text, actual_amount::text, \
         currency FROM oe_costmodel_budget_line WHERE project_id = $1 AND cost_line_id IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    for (line, row, planned, committed, actual, currency) in budget {
        let currency = code_of(currency.as_deref());
        let bucket = all.budget.entry(line.clone()).or_default();
        for (sum, raw) in bucket.0.iter_mut().zip([planned, committed, actual]) {
            add(sum, value(raw.as_deref(), &currency)?)?;
        }
        all.links.entry(line).or_default().budget_line_ids.push(row);
    }

    let positions: Vec<(String, String)> = sqlx::query_as(
        "SELECT cost_line_id::text, id::text FROM oe_boq_position WHERE cost_line_id::text IN \
         (SELECT id::text FROM oe_costmodel_cost_line WHERE project_id = $1)",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    for (line, row) in positions {
        all.links.entry(line).or_default().boq_position_ids.push(row);
    }

    let items: Vec<Ordered> = sqlx::query_as(
        "SELECT i.cost_line_id::text, i.id::text, i.amount::text, p.currency_code, p.status \
         FROM oe_procurement_po_item i JOIN oe_procurement_po p ON p.id = i.po_id \
         WHERE p.project_id = $1 AND i.cost_line_id IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let mut counted = Vec::new();
    for (line, row, amount, currency, status) in items {
        if matches!(status.as_str(), "issued" | "partially_received" | "completed") {
            let amount = value(amount.as_deref(), &code_of(currency.as_deref()))?;
            add(&mut all.po.entry(line.clone()).or_default().0[0], amount)?;
            counted.push(row.clone());
        }
        all.links.entry(line).or_default().po_item_ids.push(row);
    }
    split(db, "po_item", &counted).await?;

    let scheduled: Vec<(String, String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT l.cost_line_id::text, l.id::text, l.total_value::text, c.currency \
         FROM oe_contracts_contract_line l JOIN oe_contracts_contract c ON c.id = l.contract_id \
         WHERE c.project_id = $1 AND l.cost_line_id IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let mut counted = Vec::new();
    for (line, row, total, currency) in scheduled {
        let total = value(Some(total.as_deref().unwrap_or("0")), &code_of(currency.as_deref()))?;
        add(&mut all.contracted.entry(line.clone()).or_default().0[0], total)?;
        all.links.entry(line).or_default().contract_line_ids.push(row.clone());
        counted.push(row);
    }
    split(db, "contract_line", &counted).await?;

    let claims: Vec<(String, String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT l.cost_line_id::text, l.id::text, x.cumulative_completed_value::text, p.currency \
         FROM oe_contracts_progress_claim_line x \
         JOIN oe_contracts_contract_line l ON l.id = x.contract_line_id \
         JOIN oe_contracts_contract c ON c.id = l.contract_id \
         JOIN oe_contracts_progress_claim p ON p.id = x.progress_claim_id \
         WHERE c.project_id = $1 AND l.cost_line_id IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    // The value is a running total: the largest of each schedule line counts once.
    let mut largest: HashMap<(String, String), Num> = HashMap::new();
    for (line, row, cumulative, currency) in claims {
        let amount = value(Some(cumulative.as_deref().unwrap_or("0")), &code_of(currency.as_deref()))?;
        match largest.get(&(line.clone(), row.clone())) {
            Some(held) if !amount.compare(*held)?.is_gt() => {}
            _ => {
                largest.insert((line, row), amount);
            }
        }
    }
    for ((line, _), amount) in largest {
        add(&mut all.claimed.entry(line).or_default().0[0], amount)?;
    }

    let rfqs: Vec<(String, Option<String>)> =
        sqlx::query_as("SELECT id::text, cost_line_ids::text FROM oe_rfq_rfq WHERE project_id = $1")
            .bind(project)
            .fetch_all(&mut *db)
            .await?;
    for (rfq, lines) in rfqs {
        let Some(Ok(Value::Array(lines))) = lines.map(|text| serde_json::from_str(&text)) else { continue };
        for line in lines {
            match line {
                Value::String(line) if !line.is_empty() => {
                    all.links.entry(line).or_default().rfq_ids.push(rfq.clone());
                }
                Value::String(_) | Value::Null => {}
                _ => return Err(Stop::Forward("a cost line id that is not a text")),
            }
        }
    }
    Ok(all)
}

/// `_assemble_line_rollup`, and the estimate and planned amounts for the totals.
fn assemble(line: CostLine, all: &Sums) -> Result<(Rolled, [Num; 7]), Stop> {
    let zero = Num::new(0, 0);
    let budget = all.budget.get(&line.id).map_or([zero; 3], |sum| sum.0);
    let first = |map: &HashMap<String, Num3>| map.get(&line.id).map_or(zero, |sum| sum.0[0]);
    let raw = line.estimate_amount.as_deref().filter(|text| !text.is_empty()).unwrap_or("0");
    let estimate = Num::read(raw)?.ok_or(Stop::Forward("an amount that is no number"))?;
    let amounts =
        [estimate, budget[0], budget[1], budget[2], first(&all.po), first(&all.contracted), first(&all.claimed)];
    let rolled = Rolled {
        links: all.links.get(&line.id).cloned().unwrap_or_default(),
        cost_line_id: line.id,
        code: line.code,
        control_account_id: line.control_account_id,
        description: line.description,
        currency: line.currency,
        estimate_amount: plain(amounts[0]),
        budget_planned: plain(amounts[1]),
        budget_committed: plain(amounts[2]),
        budget_actual: plain(amounts[3]),
        po_committed: plain(amounts[4]),
        contracted_value: plain(amounts[5]),
        claimed_to_date: plain(amounts[6]),
        variance_estimate_vs_budget: plain(estimate.minus(budget[0])?),
    };
    Ok((rolled, amounts))
}

const ONE_LINE: &str = "SELECT id::text AS id, code, control_account_id::text AS control_account_id, description, \
                        currency, estimate_amount::text AS estimate_amount FROM oe_costmodel_cost_line WHERE id = $1";

async fn of_line(db: &mut PgConnection, project: &str, line_id: &str) -> Result<Rolled, Stop> {
    let line: CostLine = sqlx::query_as(ONE_LINE).bind(line_id).fetch_one(&mut *db).await?;
    let all = sums(db, project).await?;
    Ok(assemble(line, &all)?.0)
}

pub(crate) async fn line(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("line_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_costmodel_cost_line WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("Python words the missing line"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    Reply::json(&of_line(&mut db, &project, id).await?)
}

#[derive(Serialize)]
struct Totals {
    estimate_amount: String,
    budget_planned: String,
    budget_committed: String,
    budget_actual: String,
    po_committed: String,
    contracted_value: String,
    claimed_to_date: String,
    variance_estimate_vs_budget: String,
}

#[derive(Serialize)]
struct Spine<'a> {
    currency: String,
    mixed_currency: bool,
    accounts: Vec<Account<'a>>,
    lines: Vec<Rolled>,
    totals: Totals,
}

const CURRENCIES: &str = "\
    SELECT currency FROM oe_costmodel_cost_line WHERE project_id = $1 \
    UNION ALL SELECT currency FROM oe_costmodel_budget_line WHERE project_id = $1 AND cost_line_id IS NOT NULL \
    UNION ALL SELECT p.currency_code FROM oe_procurement_po p JOIN oe_procurement_po_item i ON i.po_id = p.id \
      WHERE p.project_id = $1 AND i.cost_line_id IS NOT NULL \
    UNION ALL SELECT c.currency FROM oe_contracts_contract c JOIN oe_contracts_contract_line l \
      ON l.contract_id = c.id WHERE c.project_id = $1 AND l.cost_line_id IS NOT NULL";

pub(crate) async fn project(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let accounts = crate::accounts(&mut db, project).await?;
    let lines: Vec<CostLine> = sqlx::query_as(
        "SELECT id::text AS id, code, control_account_id::text AS control_account_id, description, currency, \
         estimate_amount::text AS estimate_amount FROM oe_costmodel_cost_line WHERE project_id = $1 \
         ORDER BY code, created_at LIMIT 100000",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let all = sums(&mut db, project).await?;
    let mut totals = [Num::new(0, 0); 7];
    let mut rolled = Vec::with_capacity(lines.len());
    for line in lines {
        let (line, amounts) = assemble(line, &all)?;
        for (total, amount) in totals.iter_mut().zip(amounts) {
            add(total, amount)?;
        }
        rolled.push(line);
    }
    let currency: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(&mut *db)
        .await
        .map_err(failed)?
        .flatten();
    let found: Vec<Option<String>> =
        sqlx::query_scalar(CURRENCIES).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let distinct: HashSet<String> = found.iter().map(|c| code_of(c.as_deref())).filter(|c| !c.is_empty()).collect();
    let accounts = tree(&accounts)?
        .into_iter()
        .map(|at| {
            let row: &AccountRow = &accounts[at];
            Ok(Account { head: &row.head, own_amount: written(&row.own)?, tail: &row.tail })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Spine {
        currency: currency.unwrap_or_default(),
        mixed_currency: distinct.len() > 1,
        accounts,
        lines: rolled,
        totals: Totals {
            estimate_amount: plain(totals[0]),
            budget_planned: plain(totals[1]),
            budget_committed: plain(totals[2]),
            budget_actual: plain(totals[3]),
            po_committed: plain(totals[4]),
            contracted_value: plain(totals[5]),
            claimed_to_date: plain(totals[6]),
            variance_estimate_vs_budget: plain(totals[0].minus(totals[1])?),
        },
    })
}

pub(crate) struct Link {
    kind: String,
    target: String,
}

impl Input for Link {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("target_type", stripped(0, 1000))?.required()?,
            target: fields.get("target_id", id)?.required()?,
        })
    }
}

fn absent() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, json!("Target not found")).into()
}

pub(crate) async fn link(ctx: Ctx, user: Principal, sent: Link, mut change: Change) -> Result<Written, Stop> {
    let line_id = ctx.id("line_id")?.to_owned();
    let project = project_of(&ctx, &user, &mut change, LINE_PROJECT, &line_id, "Cost line not found").await?;
    let (find, write) = match py_strip(&sent.kind).to_lowercase().as_str() {
        "boq_position" => (
            "SELECT b.project_id::text FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = $1",
            "UPDATE oe_boq_position SET cost_line_id = $2, updated_at = clock_timestamp() WHERE id = $1",
        ),
        "budget_line" => (
            "SELECT project_id::text FROM oe_costmodel_budget_line WHERE id = $1",
            "UPDATE oe_costmodel_budget_line SET cost_line_id = $2, control_account_id = \
             (SELECT control_account_id FROM oe_costmodel_cost_line WHERE id = $2), updated_at = clock_timestamp() \
             WHERE id = $1",
        ),
        "po_item" => (
            "SELECT p.project_id::text FROM oe_procurement_po_item i JOIN oe_procurement_po p ON p.id = i.po_id \
             WHERE i.id = $1",
            "UPDATE oe_procurement_po_item SET cost_line_id = $2, updated_at = clock_timestamp() WHERE id = $1",
        ),
        "contract_line" => (
            "SELECT c.project_id::text FROM oe_contracts_contract_line l JOIN oe_contracts_contract c \
             ON c.id = l.contract_id WHERE l.id = $1",
            "UPDATE oe_contracts_contract_line SET cost_line_id = $2, updated_at = clock_timestamp() WHERE id = $1",
        ),
        "rfq" => ("SELECT project_id::text FROM oe_rfq_rfq WHERE id = $1", ""),
        _ => return Err(Stop::Forward("Python words the unknown kind of target")),
    };
    let of: Option<String> = sqlx::query_scalar(find).bind(&sent.target).fetch_optional(change.db()).await?;
    if of.as_deref() != Some(project.as_str()) {
        return Err(absent());
    }
    if write.is_empty() {
        let held: Option<String> = sqlx::query_scalar("SELECT cost_line_ids::text FROM oe_rfq_rfq WHERE id = $1")
            .bind(&sent.target)
            .fetch_one(change.db())
            .await?;
        let held: Value = serde_json::from_str(held.as_deref().unwrap_or("[]"))
            .map_err(|_| Stop::Forward("a list Python reads its own way"))?;
        let Value::Array(mut held) = held else { return Err(Stop::Forward("cost lines that are not a list")) };
        if !held.iter().any(|line| line.as_str() == Some(line_id.as_str())) {
            held.push(Value::String(line_id.clone()));
        }
        sqlx::query(
            "UPDATE oe_rfq_rfq SET cost_line_ids = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&sent.target)
        .bind(dumps(&Value::Array(held)))
        .execute(change.db())
        .await?;
    } else {
        sqlx::query(write).bind(&sent.target).bind(&line_id).execute(change.db()).await?;
    }
    let rolled = of_line(change.db(), &project, &line_id).await?;
    let reply = Reply::json(&rolled)?;
    Ok(done(change, reply))
}
