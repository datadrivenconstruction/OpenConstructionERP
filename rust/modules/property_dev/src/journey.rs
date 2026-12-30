//! What happened to one buyer, from the first contact to the last warranty claim, and the links
//! to the portal that are open for them.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, moment,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{READ, allowed, below, of, record, under, wanted};

/// A moment as `isoformat()` writes it.
macro_rules! iso {
    ($column:literal) => {
        concat!("replace(", moment!($column), ", 'Z', '+00:00')")
    };
}

const BUYER: &str = concat!(
    "SELECT development_id, plot_id, full_name, email, status, ",
    iso!("created_at"),
    " AS created_at FROM oe_property_dev_buyer WHERE id = $1"
);
const LEAD: &str = concat!(
    "SELECT id, source, status, ",
    iso!("created_at"),
    " AS created_at FROM oe_property_dev_lead WHERE development_id = $1 AND email = $2 \
     ORDER BY oe_property_dev_lead.created_at LIMIT 1"
);
const RESERVATIONS: &str = concat!(
    "SELECT id, reservation_number, status, deposit_amount::text AS deposit_amount, currency, ",
    iso!("COALESCE(deposit_paid_at, created_at)"),
    " AS at FROM oe_property_dev_reservation WHERE buyer_id = $1 ORDER BY created_at"
);
const CONTRACTS: &str = "SELECT s.id, s.contract_number, s.status, s.signing_date, \
     s.total_value::text AS total_value, s.currency, p.ownership_pct::text AS ownership_pct, p.party_role \
     FROM oe_property_dev_sales_contract s JOIN oe_property_dev_contract_party p ON p.sales_contract_id = s.id \
     WHERE p.buyer_id = $1 ORDER BY s.created_at";
const SCHEDULES: &str = "SELECT id, currency, status FROM oe_property_dev_payment_schedule \
     WHERE sales_contract_id = ANY($1)";
const INSTALMENTS: &str = "SELECT schedule_id, count(*) AS total, count(*) FILTER (WHERE status = 'paid') AS paid, \
     min(due_date COLLATE \"C\") FILTER (WHERE due_date <> '') AS due \
     FROM oe_property_dev_instalment WHERE schedule_id = ANY($1) GROUP BY schedule_id";
const HANDOVERS: &str = "SELECT id, scheduled_at, completed_at FROM oe_property_dev_handover \
     WHERE plot_id = $1 ORDER BY created_at DESC";
const SNAGS: &str = "SELECT id, handover_id, severity, status, reported_at FROM oe_property_dev_snag \
     WHERE handover_id = ANY($1) AND reported_at <> '' ORDER BY created_at";
const CLAIMS: &str = "SELECT id, category, raised_at, closed_at FROM oe_property_dev_warranty_claim \
     WHERE buyer_id = $1 ORDER BY created_at DESC";
const LINKS: &str = concat!(
    "SELECT id, buyer_id, reservation_id, sales_contract_id, jwt_id, ",
    moment!("t.issued_at"),
    " AS issued_at, ",
    moment!("t.expires_at"),
    " AS expires_at, ",
    moment!("t.revoked_at"),
    " AS revoked_at, ",
    moment!("t.last_used_at"),
    " AS last_used_at, last_used_ip, issued_by_user_id, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_propdev_portal_token t \
     WHERE t.buyer_id = $1 AND t.revoked_at IS NULL AND t.expires_at > now() ORDER BY t.issued_at DESC"
);

pub fn declare(module: Module) -> Module {
    module
        .get(
            "dashboard_buyer_journey",
            "/api/v1/property-dev/dashboards/buyer-journey",
            Access::Permission(READ),
            State::On,
            journey,
        )
        .get(
            "list_buyer_portal_tokens",
            "/api/v1/property-dev/portal/buyer-links/{buyer_id}/",
            record(READ),
            State::On,
            |c, u| below::<Link>(c, u, "buyer_id", of::BUYER, LINKS),
        )
}

#[derive(Serialize, FromRow)]
struct Link {
    id: Id,
    buyer_id: Id,
    reservation_id: Option<Id>,
    sales_contract_id: Option<Id>,
    jwt_id: String,
    issued_at: String,
    expires_at: String,
    revoked_at: Option<String>,
    last_used_at: Option<String>,
    last_used_ip: Option<String>,
    issued_by_user_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

#[derive(FromRow)]
struct Buyer {
    development_id: String,
    plot_id: Option<String>,
    full_name: String,
    email: String,
    status: String,
    created_at: String,
}

#[derive(FromRow)]
struct Lead {
    id: String,
    source: String,
    status: String,
    created_at: String,
}

#[derive(FromRow, Serialize)]
struct Reservation {
    id: String,
    reservation_number: String,
    status: String,
    deposit_amount: String,
    currency: String,
    at: String,
}

#[derive(FromRow, Serialize)]
struct Contract {
    id: String,
    contract_number: String,
    status: String,
    signing_date: Option<String>,
    total_value: String,
    currency: String,
    ownership_pct: String,
    party_role: String,
}

#[derive(FromRow)]
struct Schedule {
    id: String,
    currency: String,
    status: String,
}

#[derive(FromRow)]
struct Instalments {
    schedule_id: String,
    total: i64,
    paid: i64,
    due: Option<String>,
}

#[derive(FromRow, Serialize)]
struct Handover {
    id: String,
    scheduled_at: Option<String>,
    completed_at: Option<String>,
}

#[derive(FromRow)]
struct Snag {
    id: String,
    handover_id: String,
    severity: String,
    status: String,
    reported_at: String,
}

#[derive(FromRow, Serialize)]
struct Claim {
    id: String,
    category: String,
    raised_at: Option<String>,
    closed_at: Option<String>,
}

#[derive(Serialize)]
struct Event {
    code: &'static str,
    label: String,
    timestamp: Option<String>,
    state: &'static str,
    entity: &'static str,
    entity_id: String,
    detail: Map<String, Value>,
}

#[derive(Serialize)]
struct Journey {
    buyer_id: String,
    development_id: String,
    full_name: String,
    status: String,
    events: Vec<Event>,
    event_count: usize,
}

const DONE: &str = "completed";
const UNDER_WAY: &str = "in_progress";
const AHEAD: &str = "upcoming";

fn detail(value: Value) -> Map<String, Value> {
    if let Value::Object(fields) = value { fields } else { Map::new() }
}

fn done(yes: bool) -> &'static str {
    if yes { DONE } else { UNDER_WAY }
}

fn there(text: Option<String>) -> Option<String> {
    text.filter(|text| !text.is_empty())
}

fn first_contact(buyer_id: &str, buyer: &Buyer, lead: Option<Lead>) -> Event {
    let (entity, id, at, detail) = match lead {
        Some(lead) => ("lead", lead.id, lead.created_at, detail(json!({"source": lead.source, "status": lead.status}))),
        None => ("buyer", buyer_id.to_owned(), buyer.created_at.clone(), Map::new()),
    };
    Event {
        code: "lead_created",
        label: "Lead created".to_owned(),
        timestamp: Some(at),
        state: DONE,
        entity,
        entity_id: id,
        detail,
    }
}

impl From<Reservation> for Event {
    fn from(row: Reservation) -> Self {
        Self {
            code: "reservation",
            label: format!("Reservation {}", row.reservation_number),
            timestamp: Some(row.at),
            state: done(row.status != "active"),
            entity: "reservation",
            entity_id: row.id,
            detail: detail(json!({
                "status": row.status, "deposit_amount": row.deposit_amount, "currency": row.currency,
            })),
        }
    }
}

impl From<Contract> for Event {
    fn from(row: Contract) -> Self {
        let (code, state) = match row.status.as_str() {
            "signed" | "countersigned" => ("spa_signed", DONE),
            "sent_for_signature" | "partially_signed" => ("spa_draft", UNDER_WAY),
            _ => ("spa_draft", AHEAD),
        };
        Self {
            code,
            label: format!("SPA {}", row.contract_number),
            timestamp: there(row.signing_date),
            state,
            entity: "sales_contract",
            entity_id: row.id,
            detail: detail(json!({
                "status": row.status, "total_value": row.total_value, "currency": row.currency,
                "ownership_pct": row.ownership_pct, "party_role": row.party_role,
            })),
        }
    }
}

fn payments(row: Schedule, sums: Option<&Instalments>) -> Event {
    let (paid, total) = sums.map_or((0, 0), |sums| (sums.paid, sums.total));
    Event {
        code: "payment_schedule",
        label: format!("Payment schedule ({paid}/{total} paid)"),
        timestamp: sums.and_then(|sums| sums.due.clone()),
        state: if paid == 0 { AHEAD } else { done(paid == total) },
        entity: "payment_schedule",
        entity_id: row.id,
        detail: detail(json!({
            "paid": paid, "total_lines": total, "currency": row.currency, "status": row.status,
        })),
    }
}

fn handed_over(row: &Handover) -> impl Iterator<Item = Event> + use<> {
    let completed = there(row.completed_at.clone());
    let event = |code, label: &str, at, state, id: &String| Event {
        code,
        label: label.to_owned(),
        timestamp: Some(at),
        state,
        entity: "handover",
        entity_id: id.clone(),
        detail: Map::new(),
    };
    let scheduled = there(row.scheduled_at.clone())
        .map(|at| event("handover_scheduled", "Handover scheduled", at, done(completed.is_some()), &row.id));
    let completed = completed.map(|at| event("handover_completed", "Handover completed", at, DONE, &row.id));
    scheduled.into_iter().chain(completed)
}

impl From<Snag> for Event {
    fn from(row: Snag) -> Self {
        Self {
            code: "snag_raised",
            label: format!("Snag ({})", row.severity),
            timestamp: Some(row.reported_at),
            state: done(matches!(row.status.as_str(), "fixed" | "wont_fix")),
            entity: "snag",
            entity_id: row.id,
            detail: detail(json!({"status": row.status})),
        }
    }
}

fn claimed(row: Claim) -> impl Iterator<Item = Event> {
    let closed = there(row.closed_at);
    let raised = there(row.raised_at).map(|at| Event {
        code: "warranty_raised",
        label: format!("Warranty: {}", row.category),
        timestamp: Some(at),
        state: done(closed.is_some()),
        entity: "warranty",
        entity_id: row.id.clone(),
        detail: Map::new(),
    });
    let closed = closed.map(|at| Event {
        code: "warranty_closed",
        label: "Warranty closed".to_owned(),
        timestamp: Some(at),
        state: DONE,
        entity: "warranty",
        entity_id: row.id,
        detail: Map::new(),
    });
    raised.into_iter().chain(closed)
}

/// By time as text, what has none at the end.
fn in_order(events: &mut [Event]) {
    events.sort_by(|a, b| {
        let at = |event: &Event| event.timestamp.clone().unwrap_or_else(|| "9999-99-99".to_owned());
        at(a).cmp(&at(b))
    });
}

async fn journey(ctx: Ctx, user: Principal) -> Outcome {
    let id = wanted(&ctx, "buyer_id")?;
    allowed(&ctx, &user, of::BUYER, id).await?;
    let buyer: Buyer = crate::fetch(&ctx, BUYER, id).await?;
    let lead: Option<Lead> = if buyer.email.is_empty() {
        None
    } else {
        sqlx::query_as(LEAD)
            .bind(&buyer.development_id)
            .bind(&buyer.email)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?
    };
    let mut events = vec![first_contact(id, &buyer, lead)];
    events.extend(under::<Reservation>(&ctx, RESERVATIONS, id).await?.into_iter().map(Event::from));
    let contracts: Vec<Contract> = under(&ctx, CONTRACTS, id).await?;
    let ids: Vec<String> = contracts.iter().map(|contract| contract.id.clone()).collect();
    events.extend(contracts.into_iter().map(Event::from));
    if !ids.is_empty() {
        let schedules: Vec<Schedule> =
            sqlx::query_as(SCHEDULES).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
        let ids: Vec<&str> = schedules.iter().map(|schedule| schedule.id.as_str()).collect();
        let sums: Vec<Instalments> =
            sqlx::query_as(INSTALMENTS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
        let sums: HashMap<&str, &Instalments> = sums.iter().map(|sums| (sums.schedule_id.as_str(), sums)).collect();
        for schedule in schedules {
            let sums = sums.get(schedule.id.as_str()).copied();
            events.push(payments(schedule, sums));
        }
    }
    if let Some(plot) = buyer.plot_id.as_deref() {
        let handovers: Vec<Handover> = under(&ctx, HANDOVERS, plot).await?;
        let ids: Vec<&str> = handovers.iter().map(|handover| handover.id.as_str()).collect();
        let snags: Vec<Snag> = sqlx::query_as(SNAGS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
        let mut of_handover: HashMap<String, Vec<Snag>> = HashMap::new();
        for snag in snags {
            of_handover.entry(snag.handover_id.clone()).or_default().push(snag);
        }
        for handover in &handovers {
            events.extend(handed_over(handover));
            events.extend(of_handover.remove(&handover.id).into_iter().flatten().map(Event::from));
        }
    }
    events.extend(under::<Claim>(&ctx, CLAIMS, id).await?.into_iter().flat_map(claimed));
    in_order(&mut events);
    let event_count = events.len();
    Reply::json(&Journey {
        buyer_id: id.to_owned(),
        development_id: buyer.development_id,
        full_name: buyer.full_name,
        status: buyer.status,
        events,
        event_count,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn orders_what_has_no_time_last() {
        let claim = |raised: Option<&str>, closed: Option<&str>| Claim {
            id: "c".into(),
            category: "mep".into(),
            raised_at: raised.map(str::to_owned),
            closed_at: closed.map(str::to_owned),
        };
        let mut events: Vec<Event> = claimed(claim(Some("2026-02-01"), Some("2026-03-01"))).collect();
        events.insert(0, payments(Schedule { id: "s".into(), currency: String::new(), status: "x".into() }, None));
        in_order(&mut events);
        let seen: Vec<_> = events.iter().map(|event| (event.code, event.state)).collect();
        assert_eq!(seen, [("warranty_raised", DONE), ("warranty_closed", DONE), ("payment_schedule", AHEAD)]);
        assert_eq!(events[2].label, "Payment schedule (0/0 paid)");
        assert_eq!(claimed(claim(Some(""), None)).count(), 0);
    }
}
