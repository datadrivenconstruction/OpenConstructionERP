//! The stored forecast of a quarter, and a deal that is won.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Stop, Written, ask, body,
    moment,
    money::Money,
    num::Num,
    stored::{Id, Shape, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;
use time::OffsetDateTime;

use crate::{OPPORTUNITY, generated::OpportunityResponse};

#[derive(Serialize)]
struct Subtotal {
    currency: String,
    total: String,
}

/// As the forecast was filed. An amount in another spelling is left to Python.
impl Shape for Subtotal {
    fn read(value: Value) -> Option<Self> {
        let currency = value.get("currency")?.as_str()?.to_owned();
        let total = value.get("total")?.as_str()?;
        let same = Num::read(total).ok()??.to_string() == total;
        same.then(|| Self { currency, total: total.to_owned() })
    }
}

#[derive(Serialize, FromRow)]
struct Forecast {
    id: Id,
    period: String,
    owner_user_id: Option<Id>,
    pipeline_value: Money,
    weighted_value: Money,
    won_value: Money,
    committed_value: Money,
    computed_at: Option<String>,
    created_at: String,
    updated_at: String,
    by_currency: Option<Stored<Option<Vec<Subtotal>>>>,
    mixed_currency: Option<bool>,
}

const FORECAST: &str = concat!(
    "SELECT t.id, t.period, t.owner_user_id, t.pipeline_value, t.weighted_value, t.won_value, t.committed_value, \
     t.computed_at, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at, t.by_currency::text AS by_currency, t.mixed_currency FROM oe_crm_forecast t \
     WHERE t.period = $1 AND t.owner_user_id IS NOT DISTINCT FROM $2 LIMIT 2"
);

pub async fn forecast(ctx: Ctx, _: Principal) -> Outcome {
    let owner = ask::id(&ctx, "owner_user_id")?;
    let rows: Vec<Forecast> =
        sqlx::query_as(FORECAST).bind(ctx.word("period")?).bind(owner).fetch_all(&ctx.pool).await.map_err(failed)?;
    match rows.as_slice() {
        [row] => Reply::json(row),
        [] => Err(Stop::Forward("a period without a forecast, which Python computes and files")),
        _ => Err(Stop::Forward("a period filed twice, which Python fails on")),
    }
}

pub struct Win {
    won_at: Option<String>,
    reason: Option<String>,
}

/// Four, two and two digits. The pattern does not ask for a day that exists.
pub(crate) fn day(value: &Value) -> Option<String> {
    let text = value.as_str().filter(|text| text.len() == 10)?;
    let fits = text.bytes().enumerate().all(|(at, byte)| match at {
        4 | 7 => byte == b'-',
        _ => byte.is_ascii_digit(),
    });
    fits.then(|| text.to_owned())
}

impl Input for Win {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            won_at: fields.get("won_at", day)?.optional(),
            reason: fields.get("win_reason_code", body::text(0, 64))?.optional(),
        })
    }
}

fn bad(detail: String) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

/// `convert_opportunity_to_project_payload`
fn project_payload(deal: &OpportunityResponse) -> Value {
    let id = |id: &Option<Id>| id.as_ref().map(|id| id.0.clone());
    let value = if deal.estimated_value.0.is_zero() { "0".to_owned() } else { deal.estimated_value.to_string() };
    json!({
        "name": if deal.title.is_empty() { "Opportunity Project" } else { deal.title.as_str() },
        "description": deal.description,
        "estimated_value": value,
        "currency": deal.currency,
        "owner_user_id": id(&deal.owner_user_id),
        "source_module": "crm",
        "source_entity": "opportunity",
        "source_id": deal.id.0,
        "account_id": deal.account_id.0,
        "existing_project_id": id(&deal.project_id),
        "primary_contact_id": id(&deal.primary_contact_id),
    })
}

/// Python takes no lock: of two at once both win the deal and both tell of it.
pub async fn win(ctx: Ctx, user: Principal, sent: Win, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("opportunity_id")?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_crm_opportunity WHERE id = $1 FOR NO KEY UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let status = status.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Opportunity not found"))?;
    if status != "open" {
        return Err(bad(format!("Cannot win an opportunity with status '{status}'")));
    }
    if let Some(code) = &sent.reason {
        let wins: Option<bool> = sqlx::query_scalar("SELECT is_win_reason FROM oe_crm_win_loss_reason WHERE code = $1")
            .bind(code)
            .fetch_optional(change.db())
            .await?;
        match wins {
            None => return Err(bad(format!("Unknown win_reason_code '{code}'"))),
            Some(false) => {
                return Err(bad(format!("Reason '{code}' is not flagged as a win reason in the catalogue")));
            }
            Some(true) => {}
        }
    }
    let won_at = sent.won_at.unwrap_or_else(|| OffsetDateTime::now_utc().date().to_string());
    sqlx::query(
        "UPDATE oe_crm_opportunity SET status = 'won', won_at = $2, probability_percent = 100, \
         weighted_value = estimated_value, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&won_at)
    .execute(change.db())
    .await?;
    let deal: OpportunityResponse =
        sqlx::query_as(OPPORTUNITY).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let data = json!({
        "opportunity_id": deal.id.0,
        "account_id": deal.account_id.0,
        "won_at": won_at,
        "win_reason_code": sent.reason,
        "project_payload": project_payload(&deal),
        "won_by": user.id,
    });
    let event =
        Event { name: "crm.opportunity.won", source_module: "crm", object: format!("opportunity:{}", deal.id.0), data };
    let reply = Reply::json(&deal)?;
    let silent = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, silent, Events::Send(vec![event])))
}
