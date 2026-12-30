//! Commitment release: who fills each project role of the authority matrix.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State,
    stored::{Id, failed},
};
use serde::Serialize;

const PERMISSION: Option<&str> = Some("commitment.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    Module::new("commitment_release").get(
        "list_assignments",
        "/api/v1/commitment-release/projects/{project_id}/assignments",
        of_project,
        State::On,
        assignments,
    )
}

#[derive(Serialize, sqlx::FromRow)]
struct Assignment {
    id: Id,
    project_role: String,
    user_id: Id,
    deputy_user_id: Option<Id>,
    valid_from: Option<String>,
    valid_to: Option<String>,
}

#[derive(Serialize)]
struct Listed {
    items: Vec<Assignment>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn assignments(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Assignment> = sqlx::query_as(
        "SELECT id, project_role, user_id, deputy_user_id, valid_from, valid_to FROM oe_commitment_assignment \
          WHERE project_id = $1 ORDER BY project_role, created_at, id",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = items.len();
    Reply::json(&Listed { items, total, offset: 0, limit: total })
}
