//! Engineering brief: the catalogues, the requirements, the concept items and the space programme of a project.

mod requirements;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State,
    catalogues::{self, Named, Pin},
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

const PERMISSION: Option<&str> = Some("engineering_brief.read");
const KIND: &str = "engineering_brief_model";
const NAMED: Named = Named { module: "engineering_brief", prefix: "engineering_brief.errors" };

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
        .get(
            "list_catalogues",
            "/api/v1/engineering-brief/catalogues",
            Access::Permission("engineering_brief.read"),
            State::On,
            list_catalogues,
        )
        .get(
            "pinned_catalogue",
            "/api/v1/engineering-brief/projects/{project_id}/catalogue",
            of_project,
            State::On,
            pinned_catalogue,
        )
}

async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::page(&catalogues::available(&ctx, &user, KIND, None).await?)
}

async fn pinned_catalogue(ctx: Ctx, _: Principal) -> Outcome {
    let pin: Option<Pin> = sqlx::query_as(
        "SELECT catalogue_source, catalogue_id, catalogue_version FROM oe_engbrief_brief WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await?;
    let pin = pin.ok_or_else(|| NAMED.not_found(&ctx, "brief_missing"))?;
    let mut body = (*catalogues::pinned(&ctx, KIND, &pin, NAMED)?).clone();
    body.extend((*ctx.registry::<Record>("tables/engineering_brief_words.json")?).clone());
    catalogues::answer(&body)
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
