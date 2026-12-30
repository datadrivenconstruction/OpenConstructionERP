//! Engineering brief: the requirements, the concept items and the space programme of a project.

mod requirements;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

const PERMISSION: Option<&str> = Some("engineering_brief.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    Module::new("engineering_brief")
        .get(
            "list_concepts",
            "/api/v1/engineering-brief/projects/{project_id}/concept",
            of_project,
            State::On,
            concepts,
        )
        .get(
            "list_programme",
            "/api/v1/engineering-brief/projects/{project_id}/programme",
            of_project,
            State::On,
            programme,
        )
        .get(
            "list_requirements",
            "/api/v1/engineering-brief/projects/{project_id}/requirements",
            of_project,
            State::On,
            requirements::list,
        )
}

/// The whole list at once, in the envelope of a page.
#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn listed<T>(ctx: &Ctx, sql: &'static str) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let items: Vec<T> = sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = items.len();
    Reply::json(&Listed { items, total, offset: 0, limit: total })
}

#[derive(Serialize, FromRow)]
struct Concept {
    id: Id,
    code: String,
    topic_code: String,
    title: String,
    description: String,
    decision: String,
    status: String,
    requirement_ids: Stored<Vec<String>>,
}

async fn concepts(ctx: Ctx, _: Principal) -> Outcome {
    listed::<Concept>(
        &ctx,
        "SELECT id, code, topic_code, title, description, decision, status, \
                COALESCE(requirement_ids::text, '[]') AS requirement_ids \
           FROM oe_engbrief_concept WHERE project_id = $1 ORDER BY sort_order, code, id",
    )
    .await
}

#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    code: String,
    kind_code: String,
    label: String,
    unit: String,
    quantity: Money,
    basis: String,
}

async fn programme(ctx: Ctx, _: Principal) -> Outcome {
    listed::<Line>(
        &ctx,
        "SELECT id, code, kind_code, label, unit, quantity, basis \
           FROM oe_engbrief_programme WHERE project_id = $1 ORDER BY sort_order, code, id",
    )
    .await
}
