//! The rate proposals that wait for a decision, with the findings of the module's rules.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, State, Stop, Written, ask,
    body::text,
    moment,
    stored::{Id, Stored, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("rate_feedback.read");
    let decide = Access::NoProject {
        permission: Some("rate_feedback.confirm"),
        reason: "a proposal belongs to a cost item, not to a project",
    };
    let path = "/api/v1/rate-feedback/proposals/{proposal_id}/reject";
    Module::new("rate_feedback")
        .get("list_proposals", "/api/v1/rate-feedback/proposals", read, State::On, proposals)
        .write_body("reject", Method::POST, path, decide, State::On, reject)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    cost_item_id: Id,
    cost_item_code: Option<String>,
    cost_item_description: Option<String>,
    unit: String,
    current_rate: String,
    suggested_rate: String,
    variance_pct: Option<String>,
    current_hours_per_unit: Option<String>,
    observed_hours_per_unit: Option<String>,
    hours_variance_pct: Option<String>,
    project_count: i32,
    line_count: i32,
    total_quantity: String,
    spread_pct: Option<String>,
    confidence: String,
    status: String,
    decided_at: Option<String>,
    applied_rate: Option<String>,
    decision_note: Option<String>,
    warnings: Stored<Vec<String>>,
}

#[derive(Serialize)]
struct Proposal {
    id: Id,
    cost_item_id: Id,
    cost_item_code: Option<String>,
    cost_item_description: Option<String>,
    unit: String,
    current_rate: String,
    suggested_rate: String,
    variance_pct: Option<String>,
    current_hours_per_unit: Option<String>,
    observed_hours_per_unit: Option<String>,
    hours_variance_pct: Option<String>,
    project_count: i32,
    line_count: i32,
    total_quantity: String,
    spread_pct: Option<String>,
    confidence: String,
    status: String,
    decided_at: Option<String>,
    applied_rate: Option<String>,
    decision_note: Option<String>,
    warnings: Vec<String>,
}

#[derive(Serialize)]
struct Proposals {
    items: Vec<Proposal>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn proposals(ctx: Ctx, user: Principal) -> Outcome {
    let status = ask::one_of(&ctx, "status", &["pending", "accepted", "rejected", "superseded", "all"])?;
    let status = Some(status.unwrap_or("pending")).filter(|status| *status != "all");
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(50);
    let total: i64 = sqlx::query_scalar(concat!(
        "SELECT count(*) FROM oe_rate_feedback_proposal p JOIN oe_costs_item c ON c.id = p.cost_item_id AND ",
        oe_core::visible_costs!("c", "$2", "$3"),
        " WHERE $1::text IS NULL OR p.status = $1"
    ))
    .bind(status)
    .bind(&user.id)
    .bind(user.is_admin())
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    // The warnings are the rules of `validators.py`, in their order.
    let rows: Vec<Row> = sqlx::query_as(concat!(
        "SELECT p.id, p.cost_item_id, c.code AS cost_item_code, c.description AS cost_item_description, p.unit, ",
        "p.current_rate::text AS current_rate, p.suggested_rate::text AS suggested_rate, ",
        "p.variance_pct::text AS variance_pct, p.current_hours_per_unit::text AS current_hours_per_unit, ",
        "p.observed_hours_per_unit::text AS observed_hours_per_unit, ",
        "p.hours_variance_pct::text AS hours_variance_pct, p.project_count, p.line_count, ",
        "p.total_quantity::text AS total_quantity, p.spread_pct::text AS spread_pct, ",
        "p.confidence::text AS confidence, p.status, ",
        oe_core::moment!("p.decided_at"),
        " AS decided_at, p.applied_rate::text AS applied_rate, p.decision_note, ",
        "to_json(array_remove(ARRAY[",
        "CASE WHEN p.suggested_rate <= 0 THEN 'rate_feedback.rate_positive' END, ",
        "CASE WHEN p.project_count < 1 OR p.line_count < 1 THEN 'rate_feedback.sample_present' END, ",
        "CASE WHEN p.confidence < 0 OR p.confidence > 1 THEN 'rate_feedback.confidence_range' END, ",
        "CASE WHEN COALESCE(p.unit, '') <> COALESCE(c.unit, '') THEN 'rate_feedback.unit_matches' END, ",
        "CASE WHEN p.confidence < 0.3 THEN 'rate_feedback.low_confidence' END, ",
        "CASE WHEN p.current_rate > 0 AND (p.suggested_rate * 3 < p.current_rate ",
        "OR p.suggested_rate > p.current_rate * 3) THEN 'rate_feedback.jump_plausible' END",
        "], NULL))::text AS warnings ",
        "FROM oe_rate_feedback_proposal p JOIN oe_costs_item c ON c.id = p.cost_item_id AND ",
        oe_core::visible_costs!("c", "$4", "$5"),
        " WHERE $1::text IS NULL OR p.status = $1 ",
        "ORDER BY abs(COALESCE(p.variance_pct, 0)) * p.confidence DESC, p.id OFFSET $2 LIMIT $3"
    ))
    .bind(status)
    .bind(offset)
    .bind(limit)
    .bind(&user.id)
    .bind(user.is_admin())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items = rows.into_iter().map(Proposal::from).collect();
    Reply::json(&Proposals { items, total, offset, limit })
}

struct Rejection {
    note: Option<String>,
}

impl Input for Rejection {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { note: fields.get("note", text(0, 1000))?.optional() })
    }
}

/// Python answers with the proposal alone, without the cost item and without findings.
async fn reject(ctx: Ctx, user: Principal, asked: Rejection, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("proposal_id")?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_rate_feedback_proposal WHERE id = $1 FOR NO KEY UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    if status.as_deref() != Some("pending") {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let row: Row = sqlx::query_as(concat!(
        "UPDATE oe_rate_feedback_proposal SET status = 'rejected', decided_by = $2, decided_at = clock_timestamp(), ",
        "decision_note = $3, updated_at = clock_timestamp() WHERE id = $1 RETURNING id, cost_item_id, ",
        "NULL::text AS cost_item_code, NULL::text AS cost_item_description, unit, ",
        "current_rate::text AS current_rate, suggested_rate::text AS suggested_rate, ",
        "variance_pct::text AS variance_pct, current_hours_per_unit::text AS current_hours_per_unit, ",
        "observed_hours_per_unit::text AS observed_hours_per_unit, ",
        "hours_variance_pct::text AS hours_variance_pct, project_count, line_count, ",
        "total_quantity::text AS total_quantity, spread_pct::text AS spread_pct, ",
        "confidence::text AS confidence, status, ",
        moment!("decided_at"),
        " AS decided_at, applied_rate::text AS applied_rate, decision_note, '[]'::text AS warnings"
    ))
    .bind(id)
    .bind(&user.id)
    .bind(&asked.note)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&Proposal::from(row))?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

impl From<Row> for Proposal {
    fn from(row: Row) -> Self {
        Self {
            id: row.id,
            cost_item_id: row.cost_item_id,
            cost_item_code: row.cost_item_code,
            cost_item_description: row.cost_item_description,
            unit: row.unit,
            current_rate: row.current_rate,
            suggested_rate: row.suggested_rate,
            variance_pct: row.variance_pct,
            current_hours_per_unit: row.current_hours_per_unit,
            observed_hours_per_unit: row.observed_hours_per_unit,
            hours_variance_pct: row.hours_variance_pct,
            project_count: row.project_count,
            line_count: row.line_count,
            total_quantity: row.total_quantity,
            spread_pct: row.spread_pct,
            confidence: row.confidence,
            status: row.status,
            decided_at: row.decided_at,
            applied_rate: row.applied_rate,
            decision_note: row.decision_note,
            warnings: row.warnings.0,
        }
    }
}
