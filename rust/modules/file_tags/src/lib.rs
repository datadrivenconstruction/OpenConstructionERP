//! The file tags of a project with how often each is used.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("file_tags.read"), rule: Rule::Shared };
    let module = Module::new("file_tags").get("list_project_tags", "/api/v1/file-tags/", read, State::On, list_tags);
    write::declare(module)
}

mod write;

#[derive(sqlx::FromRow, Serialize)]
struct Tag {
    id: Id,
    project_id: Id,
    name: String,
    display_name: String,
    color: String,
    category: Option<String>,
    created_at: String,
    updated_at: String,
    created_by_id: Option<Id>,
    assignment_count: i64,
}

async fn list_tags(ctx: Ctx, _: Principal) -> Outcome {
    let tags: Vec<Tag> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.name, t.display_name, t.color, t.category, ",
        oe_core::moment!("t.created_at"),
        " AS created_at, ",
        oe_core::moment!("t.updated_at"),
        " AS updated_at, t.created_by_id, ",
        "(SELECT count(*) FROM oe_file_tag_assignment a WHERE a.tag_id = t.id) AS assignment_count ",
        "FROM oe_file_tag t WHERE t.project_id::text = $1 AND ($2::text IS NULL OR t.category = $2) ",
        "ORDER BY t.category NULLS LAST, t.display_name"
    ))
    .bind(ctx.project()?)
    .bind(ctx.query("category"))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&tags)
}
