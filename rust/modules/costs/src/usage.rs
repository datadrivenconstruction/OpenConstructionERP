//! The badges of many cost items at once, and the note that one rate was used.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Written,
    body::{amount, id, list, one_of, text},
    num::Num,
    projects,
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

use crate::{
    not_found,
    rates::{Certainty, USES, Use, badge},
};

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for the use of a rate");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

pub struct Wanted {
    ids: Vec<String>,
}

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { ids: fields.get("ids", list(1, 200, id))?.required()? })
    }
}

async fn found(change: &mut Change, user: &Principal, ids: &[String]) -> Result<HashMap<String, Use>, Stop> {
    let rows: Vec<Use> =
        sqlx::query_as(USES).bind(ids).bind(&user.id).bind(user.is_admin()).fetch_all(change.db()).await?;
    Ok(rows.into_iter().map(|row| (row.id.clone(), row)).collect())
}

pub async fn badges(_: Ctx, user: Principal, sent: Wanted, mut change: Change) -> Result<Written, Stop> {
    let mut seen = HashSet::new();
    let ids: Vec<String> = sent.ids.into_iter().filter(|id| seen.insert(id.clone())).collect();
    let mut rows = found(&mut change, &user, &ids).await?;
    // In the order asked for; an unknown id gets none.
    let badges: Vec<Certainty> = ids.iter().filter_map(|id| rows.remove(id)).map(badge).collect::<Result<_, _>>()?;
    let reply = Reply::json(&badges)?;
    Ok(done(change, reply))
}

/// `Decimal` with `ge=0`.
fn not_negative(value: &Value) -> Option<Num> {
    amount(value).filter(|rate| !rate.is_negative())
}

pub struct Used {
    project: String,
    context: String,
    rate: Num,
    currency: Option<String>,
}

impl Input for Used {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            context: fields.get("context", one_of(&["boq", "assembly", "tender"]))?.or("boq".to_owned())?,
            rate: fields.get("unit_rate_at_use", not_negative)?.required()?,
            currency: fields.get("currency_at_use", text(0, 10))?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Recorded<'a> {
    id: String,
    cost_item_id: &'a str,
    used_at: String,
    currency_at_use: Option<String>,
    certainty: Certainty,
}

/// `datetime.isoformat()` of a moment in UTC.
const INSERT: &str = concat!(
    "INSERT INTO oe_cost_item_usage (id, cost_item_id, project_id, unit_rate_at_use, currency_at_use, context, ",
    "used_by, created_at, updated_at) VALUES (gen_random_uuid()::text, $1, $2, $3::text::numeric, $4, $5, $6, ",
    "clock_timestamp(), clock_timestamp()) RETURNING id, ",
    r#"replace(to_char(used_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+', '+')"#
);

const KNOWN: &str = concat!(
    "SELECT EXISTS (SELECT 1 FROM oe_costs_item i WHERE i.id = $1 AND ",
    oe_core::visible_costs!("i", "$2", "$3"),
    ")"
);

pub async fn record(ctx: Ctx, user: Principal, sent: Used, mut change: Change) -> Result<Written, Stop> {
    let item = ctx.id("item_id")?;
    let known: bool =
        sqlx::query_scalar(KNOWN).bind(item).bind(&user.id).bind(user.is_admin()).fetch_one(change.db()).await?;
    if !known {
        return Err(not_found(format!("CostItem {item} not found")).into());
    }
    projects::check(&ctx.pool, &sent.project, &user, Rule::Shared).await?;
    let currency = sent.currency.map(|code| py_strip(&code).to_uppercase()).filter(|code| !code.is_empty());
    let (id, used_at): (String, String) = sqlx::query_as(INSERT)
        .bind(item)
        .bind(&sent.project)
        .bind(sent.rate.to_string())
        .bind(&currency)
        .bind(&sent.context)
        .bind(&user.id)
        .fetch_one(change.db())
        .await?;
    let ids = [item.to_owned()];
    let row = found(&mut change, &user, &ids).await?.remove(item).ok_or(Stop::Forward("the item is gone"))?;
    let recorded = Recorded { id, cost_item_id: item, used_at, currency_at_use: currency, certainty: badge(row)? };
    let reply = Reply::json(&recorded)?.created();
    Ok(done(change, reply))
}
