//! Stage gates: the catalogues, the decisions taken at a gate and the changes asked for controlled documents.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    catalogues::{self, Named},
    stored::Id,
};
use serde::Serialize;

mod generated;

use generated::*;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("governance.read"), rule: Rule::Shared };
    generated::declare(Module::new("project_governance"))
        .get(
            "document_history",
            "/api/v1/project-governance/projects/{project_id}/documents/{document_id}/history",
            of_project,
            State::On,
            document_history,
        )
        .get(
            "list_catalogues",
            "/api/v1/project-governance/catalogues",
            Access::Permission("governance.read"),
            State::On,
            list_catalogues,
        )
        .get(
            "diff_catalogue",
            "/api/v1/project-governance/catalogues/{catalogue_id}/diff",
            Access::NoProject {
                permission: Some("governance.read"),
                reason: "a catalogue belongs to the user who wrote it, and only that user finds it",
            },
            State::On,
            diff_catalogue,
        )
}

async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    let kind = ask::text(&ctx, "kind", 0, 40)?.unwrap_or("phase_model");
    let country = ask::text(&ctx, "country", 0, 2)?;
    catalogues::page(&catalogues::available(&ctx, &user, kind, country).await?)
}

async fn diff_catalogue(ctx: Ctx, user: Principal) -> Outcome {
    let named = Named { module: "project_governance", prefix: "governance.errors" };
    catalogues::changes(&ctx, &user, None, named).await
}

async fn list_change_requests(ctx: Ctx, _user: Principal) -> Outcome {
    let items: Vec<ChangeRequestOut> = sqlx::query_as(concat!(
        "SELECT ",
        change_request_out!(),
        "FROM oe_governance_change_request t WHERE t.project_id = $1 ORDER BY t.created_at"
    ))
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await?;
    let total = i64::try_from(items.len()).map_err(|_| Stop::Forward("too many rows"))?;
    Reply::json(&PageChangeRequestOut { items, total, offset: 0, limit: total })
}

async fn list_gate_decisions(ctx: Ctx, _user: Principal) -> Outcome {
    let (project, gate) = (ctx.project()?, ctx.id("gate_id")?);
    let known: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_governance_gate WHERE project_id = $1 AND id = $2")
        .bind(project)
        .bind(gate)
        .fetch_optional(&ctx.pool)
        .await?;
    known.ok_or(Stop::Forward("no such gate"))?;
    let items: Vec<DecisionOut> = sqlx::query_as(concat!(
        "SELECT ",
        decision_out!(),
        "FROM oe_governance_decision t WHERE t.project_id = $1 AND t.gate_id = $2 ",
        "ORDER BY t.decided_at, t.attempt_no"
    ))
    .bind(project)
    .bind(gate)
    .fetch_all(&ctx.pool)
    .await?;
    let total = i64::try_from(items.len()).map_err(|_| Stop::Forward("too many rows"))?;
    Reply::json(&PageDecisionOut { items, total, offset: 0, limit: total })
}

#[derive(Serialize, sqlx::FromRow)]
struct Revision {
    id: Id,
    revision_code: String,
    revision_number: i32,
    content_hash: Option<String>,
    file_name: String,
    created_at: Option<String>,
    in_force: bool,
}

#[derive(Serialize)]
struct History {
    document_id: Id,
    revisions: Vec<Revision>,
    change_requests: Vec<ChangeRequestOut>,
}

async fn document_history(ctx: Ctx, _user: Principal) -> Outcome {
    let (project, document) = (ctx.project()?, ctx.id("document_id")?);
    let known: Option<(Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT container_id, bound_revision_id FROM oe_governance_document WHERE project_id = $1 AND id = $2",
    )
    .bind(project)
    .bind(document)
    .fetch_optional(&ctx.pool)
    .await?;
    let (container, bound) = known.ok_or(Stop::Forward("no such document"))?;
    // The times are written as Python's `isoformat` writes them.
    let revisions: Vec<Revision> = sqlx::query_as(
        "SELECT id, revision_code, revision_number, content_hash, file_name, \
         replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+') \
         AS created_at, COALESCE(id = $2, false) AS in_force FROM oe_cde_revision WHERE container_id = $1 \
         ORDER BY revision_number",
    )
    .bind(container)
    .bind(bound)
    .fetch_all(&ctx.pool)
    .await?;
    let change_requests: Vec<ChangeRequestOut> = sqlx::query_as(concat!(
        "SELECT ",
        change_request_out!(),
        "FROM oe_governance_change_request t WHERE t.project_id = $1 AND t.document_id = $2 ORDER BY t.created_at"
    ))
    .bind(project)
    .bind(document)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&History { document_id: Id(document.to_owned()), revisions, change_requests })
}
