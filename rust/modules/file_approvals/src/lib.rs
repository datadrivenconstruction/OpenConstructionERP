//! File approvals: the stamp templates.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let access = Access::NoProject {
        permission: Some("file_approvals.read"),
        reason: "a project is optional, and the handler checks it",
    };
    let path = "/api/v1/file-approvals/stamp-templates/";
    Module::new("file_approvals").get("list_stamp_templates", path, access, State::On, list_stamp_templates)
}

#[derive(Serialize, sqlx::FromRow)]
struct Template {
    id: Id,
    project_id: Option<Id>,
    name: String,
    text: String,
    color: String,
    svg_template: String,
    is_active: bool,
    created_at: String,
    updated_at: String,
}

const LIST: &str = concat!(
    "SELECT t.id, t.project_id, t.name, t.text, t.color, t.svg_template, t.is_active, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_file_stamp_template t WHERE t.is_active AND (t.project_id IS NULL OR t.project_id = $1) \
     ORDER BY (t.project_id IS NULL) DESC, t.name, t.ctid"
);

async fn list_stamp_templates(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared)
            .await
            .map_err(|_| Stop::Forward("Python words this refusal"))?;
    }
    let rows: Vec<Template> = sqlx::query_as(LIST).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
