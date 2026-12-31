//! The market soundings and the permit conditions every open lot inherits.

use oe_core::{Ctx, Outcome, Principal, Reply, stored::Id, stored::Stored, text::py_strip};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{Flag, answer};

const EDIT: &str = "procurement_concept.edit";

#[derive(Serialize, FromRow)]
struct Sounding {
    id: Id,
    package_ids: Stored<Value>,
    trade: String,
    held_on: String,
    method: String,
    participant_candidate_ids: Stored<Value>,
    findings: String,
    capacity_signal: String,
    price_signal: String,
    lead_time_signal_days: Option<i32>,
    mitigation: String,
    resplit: bool,
    #[sqlx(default)]
    unmitigated: bool,
}

const SOUNDINGS: &str = "SELECT id, package_ids::text AS package_ids, trade, held_on, method, \
     participant_candidate_ids::text AS participant_candidate_ids, findings, capacity_signal, price_signal, \
     lead_time_signal_days, mitigation, resplit FROM oe_procurement_concept_sounding \
     WHERE project_id = $1 ORDER BY held_on DESC";

#[derive(Serialize)]
struct May {
    create: Flag,
    edit: Flag,
    delete: Flag,
}

/// Recording a sounding is data entry: the edit permission is all it takes.
pub(crate) async fn soundings(ctx: Ctx, user: Principal) -> Outcome {
    let refused = (!ctx.holds(&user, EDIT)?).then_some("permission_denied");
    let mut items: Vec<Sounding> = sqlx::query_as(SOUNDINGS).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    for one in &mut items {
        one.unmitigated = matches!(one.capacity_signal.as_str(), "tight" | "insufficient")
            && py_strip(&one.mitigation).is_empty()
            && !one.resplit;
    }
    let total = items.len();
    let can = May { create: answer(refused), edit: answer(refused), delete: answer(refused) };
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total, "can": can}))
}

#[derive(Serialize, FromRow)]
struct Condition {
    condition_id: Id,
    permit_id: Id,
    permit_reference: String,
    number: String,
    requirement: String,
    trigger: String,
    due_date: Option<String>,
    topic: String,
    responsible_party: String,
    evidence_required: String,
    for_tender_documents: bool,
}

/// Confirmed conditions in a state that still demands something. Administrative filings bind no bidder.
const CONDITIONS: &str = "SELECT c.id AS condition_id, c.permit_id, p.reference AS permit_reference, c.number, \
     c.text AS requirement, c.trigger, c.due_date::text AS due_date, c.topic, c.responsible_party, \
     c.evidence_required, c.topic <> 'admin' AS for_tender_documents \
     FROM oe_permits_condition c JOIN oe_permits_permit p ON p.id = c.permit_id AND p.project_id = c.project_id \
     WHERE c.project_id = $1 AND c.confirmed \
     AND c.status IN ('open', 'evidence_submitted', 'discharge_applied', 'breach') \
     ORDER BY p.reference COLLATE \"C\", c.number COLLATE \"C\", c.permit_id, c.created_at";

pub(crate) async fn permit_conditions(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Condition> = sqlx::query_as(CONDITIONS).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    let tender = items.iter().filter(|one| one.for_tender_documents).count();
    Reply::json(&json!({"available": true, "reason": "", "items": items, "tender_count": tender}))
}
