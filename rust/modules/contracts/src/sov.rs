//! The schedule of values: what of each line was billed, and changing a line. The change holds only
//! while the contract is a draft and nothing was billed. Python keeps no history of it and publishes no
//! event.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, State, Stop, Update,
    Written,
    body::{Field, id, stripped, whole},
    num::Num,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Map, Value};
use std::collections::HashMap;

use crate::records::{Line, ONE_LINE};
use crate::write::{MISSING, choice, locked, money, put, stored};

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
