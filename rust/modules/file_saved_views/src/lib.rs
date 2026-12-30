//! The saved filters of the file screen.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, ask, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let read = Access::NoProject {
        permission: Some("file_saved_views.read"),
        reason: "the handler checks the project when one is named",
    };
    Module::new("file_saved_views").get("list_saved_views", "/api/v1/file-saved-views/", read, State::On, list_views)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    user_id: Id,
    project_id: Option<Id>,
    name: String,
    icon: Option<String>,
    filter_json: Stored<Record>,
    sort_order: i32,
    is_pinned: bool,
    is_shared: bool,
    last_used_at: Option<String>,
    use_count: i32,
    created_at: String,
    updated_at: String,
    is_own: bool,
}

#[derive(Serialize)]
struct View {
    id: Id,
    user_id: Id,
    project_id: Option<Id>,
    name: String,
    icon: Option<String>,
    filter_json: Record,
    sort_order: i32,
    is_pinned: bool,
    is_shared: bool,
    last_used_at: Option<String>,
    use_count: i32,
    created_at: String,
    updated_at: String,
    is_own: bool,
}

#[derive(Serialize)]
struct Views {
    items: Vec<View>,
    total: usize,
}

async fn list_views(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    // Without a project only the caller's views of no project; with one, those and the shared ones.
    let rows: Vec<Row> = sqlx::query_as(concat!(
        "SELECT v.id, v.user_id, v.project_id, v.name, v.icon, v.filter_json::text AS filter_json, v.sort_order, ",
        "v.is_pinned, v.is_shared, ",
        oe_core::moment!("v.last_used_at"),
        " AS last_used_at, v.use_count, ",
        oe_core::moment!("v.created_at"),
        " AS created_at, ",
        oe_core::moment!("v.updated_at"),
        " AS updated_at, v.user_id::text = $1 AS is_own FROM oe_file_saved_view v WHERE ",
        "(v.user_id::text = $1 AND (v.project_id IS NULL OR v.project_id::text = $2)) ",
        "OR (v.project_id::text = $2 AND v.is_shared AND v.user_id::text <> $1) ",
        "ORDER BY v.is_pinned DESC, v.sort_order, v.last_used_at DESC NULLS LAST, v.created_at DESC"
    ))
    .bind(&user.id)
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items: Vec<View> = rows
        .into_iter()
        .map(|row| View {
            id: row.id,
            user_id: row.user_id,
            project_id: row.project_id,
            name: row.name,
            icon: row.icon,
            filter_json: row.filter_json.0,
            sort_order: row.sort_order,
            is_pinned: row.is_pinned,
            is_shared: row.is_shared,
            last_used_at: row.last_used_at,
            use_count: row.use_count,
            created_at: row.created_at,
            updated_at: row.updated_at,
            is_own: row.is_own,
        })
        .collect();
    Reply::json(&Views { total: items.len(), items })
}
