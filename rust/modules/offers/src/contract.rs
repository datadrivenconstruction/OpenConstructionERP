//! The contract value of a project: the accepted offer and its approved change orders.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::truthy,
    num::Num,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

#[derive(sqlx::FromRow)]
struct Accepted {
    id: Id,
    currency: String,
    metadata: Stored<Option<Record>>,
}

#[derive(sqlx::FromRow)]
struct Order {
    id: Id,
    code: String,
    title: String,
    status: String,
    currency: String,
    amount: String,
    signed: bool,
}

#[derive(Serialize)]
struct Line {
    id: Id,
    code: String,
    title: String,
    status: String,
    amount: Num,
    counted: bool,
    client_signed: bool,
}

#[derive(Serialize)]
struct ContractValue {
    offer_id: Id,
    currency: String,
    baseline: Num,
    approved_changes: Num,
    contract_value: Num,
    pending_changes: Num,
    change_orders: Vec<Line>,
    skipped_currency_mismatch: Vec<String>,
    baseline_at: Option<String>,
}

const ACCEPTED: &str = "SELECT t.id, t.currency, coalesce(t.metadata::text, 'null') AS metadata \
     FROM oe_offers_offer t WHERE t.project_id = $1 AND t.status = 'accepted' ORDER BY t.decided_at DESC LIMIT 1";
const ORDERS: &str = "SELECT t.id, t.code, t.title, t.status, coalesce(t.currency, '') AS currency, \
     coalesce(t.approved_amount, t.cost_impact)::text AS amount, \
     EXISTS (SELECT 1 FROM oe_signing_session s \
             WHERE s.document_ref = 'changeorder:' || t.id AND s.status = 'fully_signed') AS signed \
     FROM oe_changeorders_order t \
     WHERE t.project_id = $1 AND t.status NOT IN ('rejected', 'draft', 'void', 'cancelled') ORDER BY t.code, t.ctid";
const OTHER: Stop = Stop::Forward("a baseline of another shape");

/// A text of the baseline, or nothing where Python takes the next best.
fn text(baseline: &Record, name: &str) -> Result<Option<String>, Stop> {
    match baseline.get(name) {
        Some(Value::String(text)) if !text.is_empty() => Ok(Some(text.clone())),
        Some(value) if truthy(value) => Err(OTHER),
        _ => Ok(None),
    }
}

fn amount(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(OTHER)
}

pub async fn contract_value(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let offer: Option<Accepted> =
        sqlx::query_as(ACCEPTED).bind(project).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let offer = offer.ok_or(Stop::Forward("no accepted offer"))?;
    let baseline = match offer.metadata.0.unwrap_or_default().remove("baseline") {
        Some(Value::Object(fields)) => fields,
        Some(value) if truthy(&value) => return Err(OTHER),
        _ => Record::new(),
    };
    let baseline_at = match baseline.get("at") {
        None | Some(Value::Null) => None,
        Some(Value::String(at)) => Some(at.clone()),
        Some(_) => return Err(OTHER),
    };
    let currency = text(&baseline, "currency")?.unwrap_or(offer.currency);
    let base = amount(text(&baseline, "net")?.as_deref().unwrap_or("0"))?;

    let orders: Vec<Order> = sqlx::query_as(ORDERS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let (mut approved, mut pending) = (Num::ZERO, Num::ZERO);
    let mut skipped: Vec<String> = Vec::new();
    let mut lines = Vec::with_capacity(orders.len());
    for order in orders {
        let amount = amount(&order.amount)?;
        let foreign = !order.currency.is_empty() && !currency.is_empty() && order.currency != currency;
        let counted = !foreign && matches!(order.status.as_str(), "approved" | "executed");
        if foreign {
            skipped.push(order.code.clone());
        }
        if counted {
            approved = approved.plus(amount)?;
        } else if !skipped.contains(&order.code) {
            pending = pending.plus(amount)?;
        }
        lines.push(Line {
            id: order.id,
            code: order.code,
            title: order.title,
            status: order.status,
            amount,
            counted,
            client_signed: order.signed,
        });
    }
    Reply::json(&ContractValue {
        offer_id: offer.id,
        currency,
        baseline: base,
        approved_changes: approved,
        contract_value: base.plus(approved)?,
        pending_changes: pending,
        change_orders: lines,
        skipped_currency_mismatch: skipped,
        baseline_at,
    })
}
