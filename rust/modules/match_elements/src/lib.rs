//! Matching elements to cost positions: the stored templates, prompts and the models to match.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    stored::{Id, Stored},
};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let own = Access::NoProject { permission: None, reason: "a prompt is shown to its author only" };
    Module::new("match_elements")
        .get("list_templates", "/api/v1/match-elements/templates", Access::SignedIn, State::On, list_templates)
        .get(
            "get_prompt_template",
            "/api/v1/match-elements/prompt-templates/{template_id}",
            own,
            State::On,
            get_prompt_template,
        )
        .get(
            "list_project_bim_models",
            "/api/v1/match-elements/projects/{project_id}/bim-models",
            of_project,
            State::On,
            list_project_bim_models,
        )
}

#[derive(Debug, Serialize, FromRow)]
struct Template {
    id: Id,
    tenant_id: Option<Id>,
    signature: String,
    label: Option<String>,
    cwicr_position_id: Id,
    source_fields: Stored<Vec<String>>,
    use_count: i32,
    last_used_at: Option<String>,
    created_at: String,
}

/// An administrator sees every template, anyone else their own.
async fn list_templates(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Template> = sqlx::query_as(concat!(
        "SELECT t.id, t.tenant_id, t.signature, t.label, t.cwicr_position_id, ",
        "t.source_fields::text AS source_fields, t.use_count, ",
        oe_core::moment!("t.last_used_at"),
        " AS last_used_at, ",
        oe_core::moment!("t.created_at"),
        " AS created_at FROM oe_match_elements_template t WHERE $1 OR t.created_by = $2 ",
        "ORDER BY t.use_count DESC LIMIT 500"
    ))
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

#[derive(Debug, Serialize, FromRow)]
struct Prompt {
    id: Id,
    key: String,
    name: String,
    description: Option<String>,
    system_prompt: String,
    user_template: String,
    allowed_providers: Option<String>,
    version: i32,
    is_system: bool,
    created_by: Option<Id>,
    forked_from_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

async fn get_prompt_template(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Prompt> = sqlx::query_as(concat!(
        "SELECT t.id, t.key, t.name, t.description, t.system_prompt, t.user_template, t.allowed_providers, ",
        "t.version, t.is_system, t.created_by, t.forked_from_id, ",
        oe_core::moment!("t.created_at"),
        " AS created_at, ",
        oe_core::moment!("t.updated_at"),
        " AS updated_at FROM oe_match_elements_prompt_template t ",
        "WHERE t.id = $1 AND (t.is_system OR t.created_by = $2)"
    ))
    .bind(ctx.id("template_id")?)
    .bind(&user.id)
    .fetch_optional(&ctx.pool)
    .await?;
    // Python refuses in the language of the request.
    Reply::json(&row.ok_or(Stop::Forward("no such prompt for this user"))?)
}

#[derive(Debug, Serialize, FromRow)]
struct Model {
    id: Id,
    name: String,
    model_format: Option<String>,
    element_count: i32,
    storey_count: i32,
    status: String,
    created_at: String,
}

async fn list_project_bim_models(ctx: Ctx, _user: Principal) -> Outcome {
    let rows: Vec<Model> = sqlx::query_as(concat!(
        "SELECT t.id, t.name, t.model_format, t.element_count, t.storey_count, t.status, ",
        oe_core::moment!("t.created_at"),
        " AS created_at FROM oe_bim_model t WHERE t.project_id = $1 ORDER BY t.created_at DESC"
    ))
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}
