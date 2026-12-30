//! File distribution: the caller's distribution lists and subscriptions.

mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, Stored, failed},
};
use serde::Serialize;

const READ: &str = "file_distribution.read";
const WRITE: &str = "file_distribution.write";

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject {
        permission: Some(READ),
        reason: "the caller's own records; the handler checks a project that is asked for",
    };
    let change = Access::NoProject {
        permission: Some(WRITE),
        reason: "only the owner of a list changes it; the handler checks that",
    };
    let leave = Access::NoProject {
        permission: Some("file_distribution.subscribe"),
        reason: "the handler checks the project of the subscription and whose it is",
    };
    Module::new("file_distribution")
        .get("list_distribution_lists", "/api/v1/file-distribution/lists/", own, State::On, list_distribution_lists)
        .get("list_subscriptions", "/api/v1/file-distribution/subscriptions/", own, State::On, list_subscriptions)
        .write_body(
            "update_distribution_list",
            Method::PATCH,
            "/api/v1/file-distribution/lists/{list_id}/",
            change,
            State::On,
            write::update_distribution_list,
        )
        .write(
            "delete_distribution_list",
            Method::DELETE,
            "/api/v1/file-distribution/lists/{list_id}/",
            change,
            State::On,
            write::delete_distribution_list,
        )
        .write_body(
            "add_distribution_member",
            Method::POST,
            "/api/v1/file-distribution/lists/{list_id}/members/",
            change,
            State::On,
            write::add_distribution_member,
        )
        .write(
            "remove_distribution_member",
            Method::DELETE,
            "/api/v1/file-distribution/lists/{list_id}/members/{member_id}/",
            change,
            State::On,
            write::remove_distribution_member,
        )
        .write(
            "delete_subscription",
            Method::DELETE,
            "/api/v1/file-distribution/subscriptions/{subscription_id}/",
            leave,
            State::On,
            write::delete_subscription,
        )
}

#[derive(Debug, Serialize, sqlx::FromRow)]
struct Member {
    id: Id,
    list_id: Id,
    email: String,
    display_name: Option<String>,
    role: Option<String>,
    created_at: String,
}

#[derive(Debug, Serialize, sqlx::FromRow)]
struct List {
    id: Id,
    owner_id: Id,
    project_id: Option<Id>,
    name: String,
    description: Option<String>,
    is_shared: bool,
    #[sqlx(skip)]
    members: Vec<Member>,
    created_at: String,
    updated_at: String,
    is_own: bool,
}

#[derive(Debug, Serialize, sqlx::FromRow)]
struct Subscription {
    id: Id,
    project_id: Id,
    file_kind: String,
    subscriber_email: String,
    subscriber_user_id: Option<Id>,
    notify_on: Stored<Vec<String>>,
    active: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
}

/// Without a project: the caller's lists of no project. With one: those, the caller's lists of it
/// and the lists others share in it.
const LISTS: &str = concat!(
    "SELECT t.id, t.owner_id, t.project_id, t.name, t.description, t.is_shared, ",
    oe_core::moment!("t.created_at"),
    " AS created_at, ",
    oe_core::moment!("t.updated_at"),
    " AS updated_at, t.owner_id = $1 AS is_own FROM oe_file_distribution_list t \
     WHERE (t.owner_id = $1 AND (t.project_id IS NULL OR t.project_id = $2)) \
     OR (t.project_id = $2 AND t.is_shared AND t.owner_id <> $1) ORDER BY t.name, t.ctid"
);
const MEMBERS: &str = concat!(
    "SELECT t.id, t.list_id, t.email, t.display_name, t.role, ",
    oe_core::moment!("t.created_at"),
    " AS created_at FROM oe_file_distribution_member t WHERE t.list_id = ANY($1) ORDER BY t.ctid"
);
const SUBSCRIPTIONS: &str = concat!(
    "SELECT t.id, t.project_id, t.file_kind, t.subscriber_email, t.subscriber_user_id, \
     coalesce(t.notify_on::text, '[]') AS notify_on, t.active, ",
    oe_core::moment!("t.created_at"),
    " AS created_at, ",
    oe_core::moment!("t.updated_at"),
    " AS updated_at FROM oe_file_distribution_subscription t \
     WHERE t.subscriber_user_id = $1 AND ($2::text IS NULL OR t.project_id = $2) \
     ORDER BY t.project_id, t.file_kind, t.ctid"
);

async fn list_distribution_lists(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared)
            .await
            .map_err(|_| Stop::Forward("Python words this refusal"))?;
    }
    let mut items: Vec<List> =
        sqlx::query_as(LISTS).bind(&user.id).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let ids: Vec<&str> = items.iter().map(|list| list.id.0.as_str()).collect();
    let members: Vec<Member> = sqlx::query_as(MEMBERS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for member in members {
        if let Some(list) = items.iter_mut().find(|list| list.id.0 == member.list_id.0) {
            list.members.push(member);
        }
    }
    Reply::json(&Page { total: items.len(), items })
}

async fn list_subscriptions(ctx: Ctx, user: Principal) -> Outcome {
    let items: Vec<Subscription> = sqlx::query_as(SUBSCRIPTIONS)
        .bind(&user.id)
        .bind(ask::id(&ctx, "project_id")?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Page { total: items.len(), items })
}
