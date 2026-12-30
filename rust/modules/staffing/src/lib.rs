//! Staffing: the staffing models a project can pin and the handovers between fills. The plan, the
//! personnel files and whatever a catalogue labels stay in Python.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, catalogues,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("staffing.read"), rule: Rule::Shared };
    Module::new("staffing")
        .get("list_handovers", "/api/v1/staffing/projects/{project_id}/handovers", of_project, State::On, handovers)
        .get(
            "list_catalogues",
            "/api/v1/staffing/catalogues",
            Access::Permission("staffing.read"),
            State::On,
            list_catalogues,
        )
}

async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::page(&catalogues::available(&ctx, &user, "staffing_model", None).await?)
}

#[derive(Serialize, sqlx::FromRow)]
struct Handover {
    id: Id,
    from_fill_id: Id,
    to_position_id: Id,
    overlap_days: i32,
    scope: String,
    status: String,
}

#[derive(Serialize)]
struct Page {
    items: Vec<Handover>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn handovers(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Handover> = sqlx::query_as(
        "SELECT id, from_fill_id, to_position_id, overlap_days, scope, status FROM oe_staffing_handover \
          WHERE project_id = $1 ORDER BY created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}
