//! Whether the current step of an approval is overdue, `approval_routes/escalation_service.py`.
//! Python works out the chain of a step that has a time limit; without one nothing can be overdue.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[derive(FromRow)]
struct Running {
    id: Id,
    target_kind: String,
    current_step_ordinal: i32,
    project_id: Option<String>,
    timed: bool,
}

#[derive(Serialize)]
struct Idle {
    instance_id: Id,
    target_kind: String,
    current_step_ordinal: i32,
    has_sla: bool,
    severity: &'static str,
    hours_overdue: f64,
    should_escalate: bool,
    next_target: Option<()>,
    level: u8,
    reason: &'static str,
    chain_length: u8,
    current_holder: Option<()>,
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Running> = sqlx::query_as(
        "SELECT i.id, i.target_kind, i.current_step_ordinal, r.project_id, i.status = 'pending' AND EXISTS \
            (SELECT FROM oe_approval_routes_step s WHERE s.route_id = i.route_id \
                AND s.ordinal = i.current_step_ordinal AND s.sla_hours IS NOT NULL) AS timed \
           FROM oe_approval_routes_instance i JOIN oe_approval_routes_route r ON r.id = i.route_id WHERE i.id = $1",
    )
    .bind(ctx.id("instance_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    if let Some(project) = &row.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    if row.timed {
        return Err(Stop::Forward("a step with a time limit"));
    }
    Reply::json(&Idle {
        instance_id: row.id,
        target_kind: row.target_kind,
        current_step_ordinal: row.current_step_ordinal,
        has_sla: false,
        severity: "on_time",
        hours_overdue: 0.0,
        should_escalate: false,
        next_target: None,
        level: 0,
        reason: "within_window",
        chain_length: 0,
        current_holder: None,
    })
}
