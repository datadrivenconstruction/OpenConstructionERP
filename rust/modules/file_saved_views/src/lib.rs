//! The saved filters of the file screen.

mod write;

use http::Method;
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
    let write = Access::NoProject {
        permission: Some("file_saved_views.write"),
        reason: "a view belongs to its author, and the handler checks the project of a shared one",
    };
    Module::new("file_saved_views")
        .get("list_saved_views", "/api/v1/file-saved-views/", read, State::On, list_views)
        .write_body(
            "create_saved_view",
            Method::POST,
            "/api/v1/file-saved-views/",
            write,
            State::On,
            write::create_saved_view,
        )
        .write_body(
            "update_saved_view",
            Method::PATCH,
            "/api/v1/file-saved-views/{view_id}/",
            write,
            State::On,
            write::update_saved_view,
        )
        .write(
            "delete_saved_view",
            Method::DELETE,
            "/api/v1/file-saved-views/{view_id}/",
            write,
            State::On,
            write::delete_saved_view,
        )
        .write(
            "use_saved_view",
            Method::POST,
            "/api/v1/file-saved-views/{view_id}/use/",
            read,
            State::On,
            write::use_saved_view,
        )
        .write(
            "duplicate_saved_view",
            Method::POST,
            "/api/v1/file-saved-views/{view_id}/duplicate/",
            write,
            State::On,
            write::duplicate_saved_view,
        )
}

#[derive(Serialize, sqlx::FromRow)]
struct View {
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

/// Views as the user `$1` sees them.
macro_rules! views {
    ($tail:literal) => {
        concat!(
            "SELECT v.id, v.user_id, v.project_id, v.name, v.icon, v.filter_json::text AS filter_json, v.sort_order, ",
            "v.is_pinned, v.is_shared, ",
            oe_core::moment!("v.last_used_at"),
            " AS last_used_at, v.use_count, ",
            oe_core::moment!("v.created_at"),
            " AS created_at, ",
            oe_core::moment!("v.updated_at"),
            " AS updated_at, v.user_id::text = $1 AS is_own FROM oe_file_saved_view v WHERE ",
            $tail
        )
    };
}

const VIEW: &str = views!("v.id = $2");
/// Without a project only the caller's views of no project; with one, those and the shared ones.
const VIEWS: &str = views!(
    "(v.user_id::text = $1 AND (v.project_id IS NULL OR v.project_id::text = $2)) \
     OR (v.project_id::text = $2 AND v.is_shared AND v.user_id::text <> $1) \
     ORDER BY v.is_pinned DESC, v.sort_order, v.last_used_at DESC NULLS LAST, v.created_at DESC"
);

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
    let items: Vec<View> =
        sqlx::query_as(VIEWS).bind(&user.id).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Views { total: items.len(), items })
}
