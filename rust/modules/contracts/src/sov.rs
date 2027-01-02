//! The schedule of values: what of each line was billed, and adding and changing lines. Lines are added
//! only to a draft, and changed only while nothing was billed on them. Python keeps no history of it and publishes no
//! event.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, State, Stop, Update,
    Written,
    body::{Field, id, list, stripped, whole},
    json, new_id,
    num::Num,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use std::collections::HashMap;

use crate::records::{Line, ONE_LINE};
use crate::write::{MISSING, amounted, choice, locked, may_change, money, new_meta, put, same_contract, stored};

const LINE: &str = "oe_contracts_contract_line";
const LINE_TYPES: [&str; 6] = ["work", "material", "labor", "fee", "contingency", "allowance"];
const SILENT: (History, Events) =
    (History::Silent("Python logs no activity for these records"), Events::Silent("and publishes no event"));

pub(crate) fn add(module: Module) -> Module {
    let may = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the contract",
    };
    let read = Access::NoProject {
        permission: Some("contracts.read"),
        reason: "the handler checks the project of the contract",
    };
    module
        .get("sov_status", "/api/v1/contracts/contracts/{contract_id}/sov-status", read, State::On, status)
        .write_body(
            "update_contract_line",
            Method::PATCH,
            "/api/v1/contracts/contracts/lines/{line_id}",
            may("contracts.update"),
            State::On,
            update_line,
        )
        .write_body(
            "create_contract_line",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/lines",
            may("contracts.create"),
            State::On,
            create_line,
        )
        .write_body(
            "bulk_create_contract_lines",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/lines/bulk",
            may("contracts.create"),
            State::On,
            create_lines,
        )
}

/// The links of a line in its metadata, through which it takes the cost line of something else.
const LINKS: [&str; 2] = ["boq_position_id", "bid_package_line_id"];

/// `ContractLineCreate`
pub struct NewLine {
    contract: String,
    parent: Option<String>,
    code: String,
    description: String,
    section: Option<String>,
    kind: String,
    unit: Option<String>,
    quantity: Num,
    rate: Num,
    order: i32,
    metadata: Record,
}

/// `Decimal(str(value or 0))`
fn sent_amount(fields: &Fields, name: &'static str) -> Result<Num, Stop> {
    let value = fields.get(name, money)?.or(Num::ZERO)?;
    Ok(if value.is_zero() { Num::ZERO } else { value })
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Self::of(fields)
    }
}

impl NewLine {
    fn of(fields: &Fields) -> Result<Self, Stop> {
        let place = |value: &Value| whole(0, i32::MAX.into())(value).and_then(|n| i32::try_from(n).ok());
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            parent: fields.get("parent_line_id", id)?.optional(),
            code: fields.get("code", stripped(0, 80))?.or(String::new())?,
            description: fields.get("description", stripped(0, 2000))?.or(String::new())?,
            section: fields.get("scope_section", stripped(0, 255))?.optional(),
            kind: fields.get("line_type", choice(&LINE_TYPES))?.or("work".into())?,
            unit: fields.get("unit", stripped(0, 20))?.optional(),
            quantity: sent_amount(fields, "quantity")?,
            rate: sent_amount(fields, "unit_rate")?,
            order: fields.get("order_index", place)?.or(0)?,
            metadata: new_meta(fields)?,
        })
    }
}

/// `ContractLineBulkCreate`
pub struct NewLines(Vec<NewLine>);

impl Input for NewLines {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let one = |value: &Value| NewLine::of(&Fields::of(value)?).ok();
        Ok(Self(fields.get("lines", list(0, 2000, one))?.or(Vec::new())?))
    }
}

/// Lines are added to a draft only. A line that would take a cost line from its contract, its bill
/// position or its bid line is for Python, which writes the split too.
async fn takes_lines(change: &mut Change, contract: &str, new: &[NewLine]) -> Result<(), Stop> {
    let (draft, accounted): (bool, bool) =
        sqlx::query_as("SELECT status = 'draft', cost_line_id IS NOT NULL FROM oe_contracts_contract WHERE id = $1")
            .bind(contract)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if !draft {
        return Err(MISSING);
    }
    if !new.is_empty() && accounted {
        return Err(Stop::Forward("a line that takes the cost line of its contract"));
    }
    if new.iter().any(|line| LINKS.iter().any(|link| line.metadata.contains_key(*link))) {
        return Err(Stop::Forward("a line linked to a bill position or a bid line"));
    }
    Ok(())
}

async fn insert(change: &mut Change, contract: &str, new: NewLine) -> Result<Line, Stop> {
    let id = new_id();
    let total = new.quantity.times(new.rate)?;
    sqlx::query(
        "INSERT INTO oe_contracts_contract_line (id, created_at, updated_at, contract_id, parent_line_id, code, \
         description, scope_section, line_type, unit, quantity, unit_rate, total_value, order_index, origin, \
         metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::numeric, $10::text::numeric, \
         $11::text::numeric, $12, 'original', $13::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(contract)
    .bind(&new.parent)
    .bind(&new.code)
    .bind(&new.description)
    .bind(&new.section)
    .bind(&new.kind)
    .bind(&new.unit)
    .bind(new.quantity.to_string())
    .bind(new.rate.to_string())
    .bind(total.to_string())
    .bind(new.order)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    // The answer shows the amounts as they were sent and multiplied, not as the columns keep them.
    let mut row: Line = stored(change, ONE_LINE, &id).await?;
    row.quantity = amounted(new.quantity)?;
    row.unit_rate = amounted(new.rate)?;
    row.total_value = amounted(total)?;
    row.metadata.0 = new.metadata;
    Ok(row)
}

async fn create_line(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    same_contract(&ctx, &new.contract)?;
    let contract = new.contract.clone();
    may_change(&ctx, &user, &mut change, &contract).await?;
    takes_lines(&mut change, &contract, std::slice::from_ref(&new)).await?;
    let row = insert(&mut change, &contract, new).await?;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn create_lines(ctx: Ctx, user: Principal, NewLines(new): NewLines, mut change: Change) -> Result<Written, Stop> {
    let contract = ctx.id("contract_id")?.to_owned();
    may_change(&ctx, &user, &mut change, &contract).await?;
    if new.iter().any(|line| line.contract != contract) {
        return Err(MISSING);
    }
    takes_lines(&mut change, &contract, &new).await?;
    let mut rows = Vec::with_capacity(new.len());
    for line in new {
        rows.push(insert(&mut change, &contract, line).await?);
    }
    let reply = Reply::json(&rows)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// A column that cannot be empty. Python lets a `null` through to the database.
fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Is(value) => Ok(Some(value)),
        Field::Absent => Ok(None),
        Field::Null => Err(Stop::Forward("a null the column does not take")),
    }
}

pub struct LineChange {
    parent: Option<Option<String>>,
    code: Option<String>,
    description: Option<String>,
    section: Option<Option<String>>,
    kind: Option<String>,
    unit: Option<Option<String>>,
    quantity: Option<Num>,
    rate: Option<Num>,
    order: Option<i32>,
}

impl LineChange {
    fn is_empty(&self) -> bool {
        self.parent.is_none()
            && self.code.is_none()
            && self.description.is_none()
            && self.section.is_none()
            && self.kind.is_none()
            && self.unit.is_none()
            && self.quantity.is_none()
            && self.rate.is_none()
            && self.order.is_none()
    }
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The metadata holds the links of a line, which Python checks against the other modules.
        if fields.get("metadata", |_| Some(()))? != Field::Absent {
            return Err(Stop::Forward("the metadata of a line"));
        }
        let place = |value: &serde_json::Value| whole(0, i32::MAX.into())(value).and_then(|n| i32::try_from(n).ok());
        let sent = Self {
            parent: fields.get("parent_line_id", id)?.sent(),
            code: filled(fields.get("code", stripped(0, 80))?)?,
            description: filled(fields.get("description", stripped(0, 2000))?)?,
            section: fields.get("scope_section", stripped(0, 255))?.sent(),
            kind: filled(fields.get("line_type", choice(&LINE_TYPES))?)?,
            unit: fields.get("unit", stripped(0, 20))?.sent(),
            quantity: filled(fields.get("quantity", money)?)?,
            rate: filled(fields.get("unit_rate", money)?)?,
            order: filled(fields.get("order_index", place)?)?,
        };
        if sent.is_empty() {
            return Err(Stop::Forward("a change of nothing"));
        }
        Ok(sent)
    }
}

async fn update_line(ctx: Ctx, user: Principal, sent: LineChange, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, LINE, "line_id").await?;
    let (free, unpriced, quantity, rate): (bool, bool, String, String) = sqlx::query_as(
        "SELECT c.status = 'draft' \
         AND NOT EXISTS (SELECT 1 FROM oe_contracts_progress_claim_line b WHERE b.contract_line_id = l.id), \
         l.cost_line_id IS NULL AND COALESCE(l.metadata ->> 'boq_position_id', '') <> '', \
         l.quantity::text, l.unit_rate::text \
         FROM oe_contracts_contract_line l JOIN oe_contracts_contract c ON c.id = l.contract_id WHERE l.id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await?;
    if !free {
        return Err(MISSING);
    }
    if unpriced {
        return Err(Stop::Forward("a linked line that takes the cost line of its position"));
    }
    let mut update = Update::new(LINE);
    if sent.quantity.is_some() || sent.rate.is_some() {
        let held = |text: &str| Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"));
        let quantity = match sent.quantity {
            Some(quantity) => quantity,
            None => held(&quantity)?,
        };
        let rate = match sent.rate {
            Some(rate) => rate,
            None => held(&rate)?,
        };
        put(&mut update, "total_value", Some(quantity.times(rate)?.to_string()), "::text::numeric");
    }
    put(&mut update, "parent_line_id", sent.parent, "");
    put(&mut update, "code", sent.code, "");
    put(&mut update, "description", sent.description, "");
    put(&mut update, "scope_section", sent.section, "");
    put(&mut update, "line_type", sent.kind, "");
    put(&mut update, "unit", sent.unit, "");
    put(&mut update, "quantity", sent.quantity.map(|number| number.to_string()), "::text::numeric");
    put(&mut update, "unit_rate", sent.rate.map(|number| number.to_string()), "::text::numeric");
    put(&mut update, "order_index", sent.order, "");
    update.run(&id, change.db()).await?;
    let row: Line = stored(&mut change, ONE_LINE, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

// What was billed on each line.

#[derive(Clone, Serialize)]
struct Position {
    scheduled: Num,
    billed: Num,
    earned: Num,
    paid: Num,
    retained: Num,
    net_paid: Num,
    percent_complete: f64,
}

#[derive(Serialize)]
struct Totals {
    scheduled: Num,
    billed: Num,
    earned: Num,
    paid: Num,
    retained: Num,
    percent_complete: f64,
}

#[derive(Serialize)]
struct Status {
    by_line: Map<String, Value>,
    totals: Totals,
}

/// One claim line with what its claim says.
#[derive(sqlx::FromRow)]
struct Billed {
    line: String,
    claim: String,
    status: String,
    value: String,
    retention: Option<String>,
}

#[derive(Clone, Default)]
struct Sums {
    billed: Option<Num>,
    earned: Option<Num>,
    paid: Option<Num>,
    /// The claim and the retention it recorded to date.
    held: Option<(String, Num)>,
    held_paid: Option<(String, Num)>,
}

fn held(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// `Decimal(str(value or 0))`: a zero of any scale is written as "0".
fn bare(text: &str) -> Result<Num, Stop> {
    let value = held(text)?;
    Ok(if value.is_zero() { Num::ZERO } else { value })
}

fn sum_up(sum: &mut Option<Num>, value: Num) -> Result<(), Stop> {
    *sum = Some(sum.unwrap_or(Num::ZERO).plus(value)?);
    Ok(())
}

/// `round(float(part / whole * 100), 4)`, nothing of nothing.
fn percent(part: Num, whole: Num) -> Result<f64, Stop> {
    if !whole.is_positive() {
        return Ok(0.0);
    }
    let share = part.over(whole)?.times(Num::HUNDRED)?.float()?;
    format!("{share:.4}").parse().map_err(|_| Stop::Forward("a share that is no number"))
}

/// The recorded figure of the latest claim, or the flat rate of the contract on the amount.
fn kept(recorded: Option<&(String, Num)>, amount: Num, rate: Num) -> Result<Num, Stop> {
    match recorded {
        Some((_, figure)) => Ok(*figure),
        None => amount.times(rate)?.over(Num::HUNDRED),
    }
}

/// `sov_status`, with `compute_sov_status`.
async fn status(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    crate::may_open(&ctx, &user, id).await?;
    let rate: Option<String> =
        sqlx::query_scalar("SELECT retention_percent::text FROM oe_contracts_contract WHERE id = $1")
            .bind(id)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let rate = rate.as_deref().map(held).transpose()?.filter(|rate| !rate.is_zero()).unwrap_or(Num::ZERO);
    let lines: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id::text, quantity::text, unit_rate::text FROM oe_contracts_contract_line \
         WHERE contract_id = $1 ORDER BY order_index, code",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    // `claim_order_key`, then the id.
    let billed: Vec<Billed> = sqlx::query_as(
        "SELECT l.contract_line_id::text AS line, c.id::text AS claim, lower(COALESCE(c.status, '')) AS status, \
         COALESCE(l.period_completed_value, 0)::text AS value, l.retention_to_date::text AS retention \
         FROM oe_contracts_progress_claim_line l JOIN oe_contracts_progress_claim c ON c.id = l.progress_claim_id \
         WHERE c.contract_id = $1 ORDER BY COALESCE(c.period_to, (c.created_at AT TIME ZONE 'UTC')::date), \
         c.created_at, COALESCE(c.claim_number, '') COLLATE \"C\", c.id::text COLLATE \"C\"",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut sums: HashMap<&str, Sums> = lines.iter().map(|line| (line.0.as_str(), Sums::default())).collect();
    for row in &billed {
        let Some(sum) = sums.get_mut(row.line.as_str()) else { continue };
        let value = bare(&row.value)?;
        let status = row.status.as_str();
        let certified = matches!(status, "approved" | "certified" | "paid");
        if certified || status == "submitted" {
            sum_up(&mut sum.earned, value)?;
        }
        if certified {
            sum_up(&mut sum.billed, value)?;
        }
        if status == "paid" {
            sum_up(&mut sum.paid, value)?;
        }
        let Some(retention) = row.retention.as_deref() else { continue };
        let retention = held(retention)?;
        for (bucket, counts) in [(&mut sum.held, certified), (&mut sum.held_paid, status == "paid")] {
            if counts && bucket.as_ref().is_none_or(|(claim, _)| *claim != row.claim) {
                *bucket = Some((row.claim.clone(), retention));
            }
        }
    }
    let mut by_line = Map::new();
    let mut totals = Totals {
        scheduled: Num::ZERO,
        billed: Num::ZERO,
        earned: Num::ZERO,
        paid: Num::ZERO,
        retained: Num::ZERO,
        percent_complete: 0.0,
    };
    for (line, quantity, unit_rate) in &lines {
        let sum = sums.get(line.as_str()).cloned().unwrap_or_default();
        let scheduled = bare(quantity)?.times(bare(unit_rate)?)?;
        let billed = sum.billed.unwrap_or(Num::ZERO);
        let earned = sum.earned.unwrap_or(Num::ZERO);
        let paid = sum.paid.unwrap_or(Num::ZERO);
        let retained = kept(sum.held.as_ref(), billed, rate)?.round_even(4)?;
        let net_paid = paid.minus(kept(sum.held_paid.as_ref(), paid, rate)?.round_even(4)?)?;
        let position = Position {
            scheduled,
            billed,
            earned,
            paid,
            retained,
            net_paid,
            percent_complete: percent(earned, scheduled)?,
        };
        totals.scheduled = totals.scheduled.plus(scheduled)?;
        totals.billed = totals.billed.plus(billed)?;
        totals.earned = totals.earned.plus(earned)?;
        totals.paid = totals.paid.plus(paid)?;
        totals.retained = totals.retained.plus(retained)?;
        let position = serde_json::to_value(position).map_err(|_| Stop::Forward("a figure that cannot be written"))?;
        by_line.insert(line.clone(), position);
    }
    totals.percent_complete = percent(totals.earned, totals.scheduled)?;
    Reply::json(&Status { by_line, totals })
}
