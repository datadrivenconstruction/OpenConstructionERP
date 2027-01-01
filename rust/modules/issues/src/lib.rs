//! The issues of a project out of every module, saved views of that list and the answers guests left.

mod register;
mod shares;
mod sources;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

const VIEW: &str = "/api/v1/issues/views/{view_id}/";
const ACKNOWLEDGE: &str = "/api/v1/issues/guest-responses/{response_id}/acknowledge/";

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("issues.read"), rule: Rule::Shared };
    let new = Access::ProjectInBody { permission: Some("issues.views.write"), rule: Rule::Shared };
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let (view, answer) = (of_record("issues.views.write"), of_record("issues.respond_ack"));
    Module::new("issues")
        .get("list_issues", "/api/v1/issues/", read, State::On, register::list)
        .get("issue_kpis", "/api/v1/issues/kpis/", read, State::On, register::kpis)
        .get("issue_checks", "/api/v1/issues/checks/", read, State::On, register::checks)
        .get("list_views", "/api/v1/issues/views/", read, State::On, list_views)
        .get("list_guest_responses", "/api/v1/issues/guest-responses/", read, State::On, list_guest_responses)
        .write_body("create_view", Method::POST, "/api/v1/issues/views/", new, State::On, write::create)
        .write_body("update_view", Method::PATCH, VIEW, view, State::On, write::update)
        .write("delete_view", Method::DELETE, VIEW, view, State::On, write::delete)
        .write("acknowledge_guest_response", Method::POST, ACKNOWLEDGE, answer, State::On, write::acknowledge)
        .get(
            "issue_share_events",
            "/api/v1/issues/share-links/{link_id}/events/",
            Access::NoProject { permission: Some("issues.read"), reason: "the handler checks the project of the link" },
            State::On,
            shares::events,
        )
}

#[derive(sqlx::FromRow)]
struct ViewRow {
    id: Id,
    project_id: Id,
    owner_id: Id,
    name: String,
    filters: Stored<Record>,
    sort: String,
    is_shared: bool,
    is_mine: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct View {
    id: Id,
    project_id: Id,
    owner_id: Id,
    name: String,
    filters: Record,
    sort: String,
    is_shared: bool,
    is_mine: bool,
    created_at: String,
    updated_at: String,
}

impl From<ViewRow> for View {
    fn from(row: ViewRow) -> Self {
        Self {
            id: row.id,
            project_id: row.project_id,
            owner_id: row.owner_id,
            name: row.name,
            filters: row.filters.0,
            sort: row.sort,
            is_shared: row.is_shared,
            is_mine: row.is_mine,
            created_at: row.created_at,
            updated_at: row.updated_at,
        }
    }
}

async fn list_views(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<ViewRow> = sqlx::query_as(concat!(
        "SELECT v.id, v.project_id, v.owner_id, v.name, v.filters::text AS filters, v.sort, v.is_shared, ",
        "v.owner_id::text = $2 AS is_mine, ",
        oe_core::moment!("v.created_at"),
        " AS created_at, ",
        oe_core::moment!("v.updated_at"),
        " AS updated_at FROM oe_issues_saved_view v ",
        "WHERE v.project_id::text = $1 AND (v.owner_id::text = $2 OR v.is_shared) ORDER BY v.name"
    ))
    .bind(ctx.project()?)
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let views: Vec<View> = rows.into_iter().map(View::from).collect();
    Reply::json(&views)
}

#[derive(sqlx::FromRow, Serialize)]
struct GuestResponse {
    id: Id,
    kind: String,
    guest_name: String,
    guest_company: Option<String>,
    body: String,
    created_at: String,
    guest_email: String,
    source: String,
    source_id: String,
    share_link_id: Id,
    acknowledged: bool,
}

#[derive(Serialize)]
struct Responses {
    items: Vec<GuestResponse>,
    total: i64,
    offset: i64,
    limit: i64,
}

macro_rules! asked {
    () => {
        " FROM oe_issues_guest_response g WHERE g.project_id::text = $1 \
         AND ($2::text IS NULL OR (g.source = $2 AND g.source_id = $3)) AND NOT ($4 AND g.acknowledged)"
    };
}

async fn list_guest_responses(ctx: Ctx, _: Principal) -> Outcome {
    let issue = ctx.query("issue_id");
    if issue.is_some_and(|id| id.chars().count() > 80) {
        return Err(Stop::Forward("an issue id Python refuses"));
    }
    let (source, source_id) = issue.and_then(|id| id.split_once(':')).unzip();
    let open = ask::flag(&ctx, "unacknowledged")?.unwrap_or(false);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(500);
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*)", asked!()))
        .bind(project)
        .bind(source)
        .bind(source_id)
        .bind(open)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let items: Vec<GuestResponse> = sqlx::query_as(concat!(
        "SELECT g.id, g.kind, g.guest_name, g.guest_company, g.body, ",
        oe_core::moment!("g.created_at"),
        " AS created_at, g.guest_email, g.source, g.source_id, g.share_link_id, g.acknowledged",
        asked!(),
        " ORDER BY g.created_at DESC OFFSET $5 LIMIT $6"
    ))
    .bind(project)
    .bind(source)
    .bind(source_id)
    .bind(open)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Responses { items, total, offset, limit })
}
