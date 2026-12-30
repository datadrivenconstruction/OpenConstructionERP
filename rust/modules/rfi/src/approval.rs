//! The latest approval a request was routed through.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, moment, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[derive(FromRow, Serialize)]
struct Decision {
    id: Id,
    instance_id: Id,
    step_id: Id,
    approver_user_id: Option<Id>,
    decision: String,
    comment: Option<String>,
    decided_at: Option<String>,
    created_at: String,
}

#[derive(FromRow, Serialize)]
struct Approval {
    id: Id,
    route_id: Id,
    target_kind: String,
    target_id: Id,
    current_step_ordinal: i32,
    status: String,
    started_at: String,
    completed_at: Option<String>,
    started_by: Option<Id>,
    current_assignee_user_id: Option<Id>,
    amount: Option<String>,
    amount_currency: Option<String>,
    #[sqlx(skip)]
    skipped_step_ordinals: [(); 0],
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    step_states: Vec<Decision>,
}

const LATEST: &str = concat!(
    "SELECT i.id, i.route_id, i.target_kind, i.target_id, i.current_step_ordinal, i.status, ",
    moment!("i.started_at"),
    " AS started_at, ",
    moment!("i.completed_at"),
    " AS completed_at, i.started_by, i.current_assignee_user_id, i.amount::text AS amount, i.amount_currency, ",
    moment!("i.created_at"),
    " AS created_at, ",
    moment!("i.updated_at"),
    " AS updated_at FROM oe_approval_routes_instance i WHERE i.target_kind = 'rfi' AND i.target_id = $1 ",
    "ORDER BY i.started_at DESC LIMIT 1"
);

const DECISIONS: &str = concat!(
    "SELECT s.id, s.instance_id, s.step_id, s.approver_user_id, s.decision, s.comment, ",
    moment!("s.decided_at"),
    " AS decided_at, ",
    moment!("s.created_at"),
    " AS created_at FROM oe_approval_routes_step_state s WHERE s.instance_id = $1 ORDER BY s.created_at"
);

const BANDS: &str = "\
    SELECT EXISTS (SELECT 1 FROM oe_approval_routes_step WHERE route_id = $1 \
    AND (amount_min IS NOT NULL OR amount_max IS NOT NULL))";

pub async fn latest(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("rfi_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_rfi_rfi WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("no such request, which Python says"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let approval: Option<Approval> = sqlx::query_as(LATEST).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let Some(mut approval) = approval else { return Reply::json(&None::<Approval>) };
    let bands: bool =
        sqlx::query_scalar(BANDS).bind(&approval.route_id.0).fetch_one(&ctx.pool).await.map_err(failed)?;
    if bands {
        return Err(Stop::Forward("which steps an amount skips is for Python to say"));
    }
    approval.step_states = sqlx::query_as(DECISIONS).bind(&approval.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&approval)
}
