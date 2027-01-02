//! What a reference field of a project may point at. The kinds that need contacts, governance or the
//! numbering scheme stay with Python.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, stored::failed};
use serde::Serialize;
use sqlx::FromRow;

pub(crate) fn routes(module: Module) -> Module {
    module.get(
        "reference_options",
        "/api/v1/design-management/projects/{project_id}/options/{kind}",
        Access::Project { permission: Some("design.read"), rule: Rule::Shared },
        State::On,
        options,
    )
}

#[derive(Serialize, FromRow)]
struct Item {
    id: String,
    label: Option<String>,
    code: Option<String>,
}

#[derive(Serialize)]
struct Options<'a> {
    kind: &'a str,
    available: bool,
    reason: Option<&'static str>,
    items: Vec<Item>,
}

async fn options(ctx: Ctx, user: Principal) -> Outcome {
    let (project, kind) = (ctx.project()?, ctx.word("kind")?);
    let statement = match kind {
        "contract_packages" => None,
        "recipient_lists" => Some(
            "SELECT id::text AS id, name AS label, NULL::text AS code FROM oe_file_distribution_list \
             WHERE project_id = $1 OR (project_id IS NULL AND owner_id = $2) ORDER BY name",
        ),
        "review_cycles" => Some(
            "SELECT id::text AS id, concat_ws(' ', nullif(authority_name, ''), nullif(submission_ref, '')) AS label, \
             status AS code FROM oe_review_authority_cycle WHERE project_id = $1 AND $2::text IS NOT NULL \
             ORDER BY created_at",
        ),
        "authority_submissions" => Some(
            "SELECT id::text AS id, title AS label, status AS code FROM oe_authority_submission_submission \
             WHERE project_id = $1 AND $2::text IS NOT NULL ORDER BY created_at",
        ),
        "wbs_nodes" => Some(
            "SELECT id::text AS id, concat_ws(' ', nullif(code, ''), nullif(name, '')) AS label, code \
             FROM oe_projects_wbs WHERE project_id = $1 AND $2::text IS NOT NULL \
             AND coalesce(metadata::jsonb -> 'closed', 'false'::jsonb) IN \
             ('false'::jsonb, 'null'::jsonb, '0'::jsonb, '\"\"'::jsonb) ORDER BY level, sort_order, code",
        ),
        _ => return Err(Stop::Forward("a kind that Python answers")),
    };
    let (items, reason) = match statement {
        Some(statement) => {
            (sqlx::query_as(statement).bind(project).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?, None)
        }
        None => (Vec::new(), Some("source_not_installed")),
    };
    Reply::json(&Options { kind, available: reason.is_none(), reason, items })
}
