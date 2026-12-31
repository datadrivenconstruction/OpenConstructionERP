//! The payer's quantities on a claim line, `update_claim_line_quantities` (router.py:1606). A locked
//! quantity is Python's to refuse, and a line that ends up with a valuation finding is Python's to word.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{amount, decimal},
    num::Num,
    stored::failed,
};
use serde_json::{Map, Value, json};

use crate::{
    records::{CLAIM_LINE, ClaimLine},
    write::{MISSING, may_change, put, put_number, stored},
};

const LINES: &str = "oe_contracts_progress_claim_line";

/// `Decimal18_4` from zero to below 10**14, as it was sent or rounded to the column.
fn quantity(value: &Value) -> Option<Num> {
    let sent = amount(value)?;
    let most = Num::new(100_000_000_000_000, 0);
    let within = |number: &Num| !number.is_negative() && number.compare(most).is_ok_and(std::cmp::Ordering::is_lt);
    within(&sent).then(|| decimal(18, 4)(value)).flatten().filter(within)
}

pub struct Quantities {
    assessed: Option<Num>,
    certified: Option<Num>,
}

impl Input for Quantities {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            assessed: fields.get("assessed_qty", quantity)?.optional(),
            certified: fields.get("certified_qty", quantity)?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Before {
    contract_id: String,
    status: String,
    assessed: Option<String>,
    certified: Option<String>,
}

const BEFORE: &str = "\
    SELECT c.contract_id, c.status, \
           CASE WHEN l.assessed_recorded_at IS NOT NULL OR l.assessed_qty <> 0 THEN l.assessed_qty::text END \
             AS assessed, \
           CASE WHEN l.certified_recorded_at IS NOT NULL OR l.certified_qty <> 0 THEN l.certified_qty::text END \
             AS certified \
      FROM oe_contracts_progress_claim_line l \
      JOIN oe_contracts_progress_claim c ON c.id = l.progress_claim_id \
     WHERE l.id = $1 FOR UPDATE OF l";

pub async fn update(ctx: Ctx, user: Principal, sent: Quantities, mut change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped("commercial_control")?;
    let id = ctx.id("line_id")?.to_owned();
    let before: Option<Before> = sqlx::query_as(BEFORE).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let before = before.ok_or(MISSING)?;
    may_change(&ctx, &user, &mut change, &before.contract_id).await?;
    let open = |status: &str| matches!(status, "draft" | "submitted");
    if sent.assessed.is_some() && !open(&before.status)
        || sent.certified.is_some() && !(open(&before.status) || before.status == "approved")
    {
        return Err(MISSING);
    }
    let now: String = sqlx::query_scalar(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')",
    )
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut update = Update::new(LINES);
    let mut told = Map::new();
    for (column, stamp, value, old) in [
        ("assessed_qty", "assessed_recorded_at", sent.assessed, before.assessed),
        ("certified_qty", "certified_recorded_at", sent.certified, before.certified),
    ] {
        if let Some(value) = value {
            put_number(&mut update, column, Some(value));
            put(&mut update, stamp, Some(now.clone()), "::text::timestamptz");
            told.insert(column.to_owned(), json!({"from": old, "to": value.to_string()}));
        }
    }
    update.run(&id, change.db()).await?;
    let row: ClaimLine = stored(&mut change, CLAIM_LINE, &id).await?;
    if row.has_finding() {
        return Err(Stop::Forward("a valuation finding, which Python words"));
    }
    let reply = Reply::json(&row)?;
    let events = Events::Silent("Python publishes no event for this change");
    if told.is_empty() {
        return Ok(change.done(reply, History::Silent("nothing was sent to change"), events));
    }
    let entry = Activity {
        entity_type: "progress_claim_line",
        entity_id: id,
        action: "quantities_updated",
        module: Some("contracts"),
        metadata: told,
    };
    Ok(change.done(reply, History::Rows(vec![entry]), events))
}
