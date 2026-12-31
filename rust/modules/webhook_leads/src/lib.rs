//! Lead webhooks: sources, their mappings and the deliveries. A source is seen by who made it, by who
//! may open its project and by an administrator. Python words every refusal here.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

mod generated;
mod write;

use generated::{
    ListLogs, ListSources, WebhookLogResponse, WebhookSourceResponse, webhook_log_response, webhook_source_response,
};

/// The ids of the sources the user `$2` sees; `$1` says that they are an administrator.
macro_rules! seen {
    () => {
        "(SELECT s.id FROM oe_webhook_leads_source s WHERE $1 OR s.created_by = $2 OR s.project_id IN ( \
           SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 \
              OR j.id IN (SELECT m.project_id FROM oe_teams_team m JOIN oe_teams_membership u ON u.team_id = m.id \
                           WHERE u.user_id = $2) \
              OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
                 IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)))"
    };
}

#[must_use]
pub fn module() -> Module {
    let by_source = Access::NoProject {
        permission: Some("webhook_leads.read"),
        reason: "the handler checks who may see the source",
    };
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks who may see the source",
    };
    const ONE: &str = "/api/v1/webhook-leads/sources/{source_id}";
    const MAPPING: &str = "/api/v1/webhook-leads/mappings/{mapping_id}";
    let (create, update, delete) = ("webhook_leads.create", "webhook_leads.update", "webhook_leads.delete");
    generated::declare(Module::new("webhook_leads"))
        .write("delete_source", Method::DELETE, ONE, of_record(delete), State::On, write::delete_source)
        .write_body(
            "create_mapping",
            Method::POST,
            "/api/v1/webhook-leads/sources/{source_id}/mappings/",
            of_record(create),
            State::On,
            write::create_mapping,
        )
        .write_body("update_mapping", Method::PATCH, MAPPING, of_record(update), State::On, write::update_mapping)
        .write("delete_mapping", Method::DELETE, MAPPING, of_record(delete), State::On, write::delete_mapping)
        .write(
            "delete_time_map",
            Method::DELETE,
            "/api/v1/webhook-leads/sources/{source_id}/time-map/",
            of_record(update),
            State::On,
            write::delete_time_map,
        )
        .write_body(
            "put_time_map",
            Method::PUT,
            "/api/v1/webhook-leads/sources/{source_id}/time-map/",
            of_record(update),
            State::On,
            write::put_time_map,
        )
        .get("get_source", "/api/v1/webhook-leads/sources/{source_id}", by_source, State::On, get_source)
        .get(
            "list_mappings",
            "/api/v1/webhook-leads/sources/{source_id}/mappings/",
            by_source,
            State::On,
            list_mappings,
        )
        .get("get_time_map", "/api/v1/webhook-leads/sources/{source_id}/time-map/", by_source, State::On, get_time_map)
        .get(
            "list_time_imports",
            "/api/v1/webhook-leads/sources/{source_id}/time-imports/",
            by_source,
            State::On,
            list_time_imports,
        )
}

async fn list_sources(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ListSources::read(&ctx)?;
    let rows: Vec<WebhookSourceResponse> = sqlx::query_as(concat!(
        "SELECT ",
        webhook_source_response!(),
        "FROM oe_webhook_leads_source t WHERE t.id IN ",
        seen!(),
        " AND ($3::boolean IS NULL OR t.is_active = $3) ORDER BY t.created_at DESC, t.id LIMIT $4 OFFSET $5"
    ))
    .bind(user.is_admin())
    .bind(&user.id)
    .bind(asked.is_active)
    .bind(asked.limit)
    .bind(asked.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn list_logs(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ListLogs::read(&ctx)?;
    // A delivery to no source at all is for the administrator.
    let rows: Vec<WebhookLogResponse> = sqlx::query_as(concat!(
        "SELECT ",
        webhook_log_response!(),
        "FROM oe_webhook_leads_log t WHERE ($1 OR t.source_id IN ",
        seen!(),
        ") AND ($3::text IS NULL OR t.source_id = $3) AND ($4::text IS NULL OR t.status = $4) \
         ORDER BY t.created_at DESC, t.id LIMIT $5 OFFSET $6"
    ))
    .bind(user.is_admin())
    .bind(&user.id)
    .bind(asked.source_id)
    .bind(asked.status)
    .bind(asked.limit)
    .bind(asked.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

/// The source of the path, if the user sees it.
async fn source<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let id = ctx.id("source_id")?;
    sees(ctx, user, id).await?;
    Ok(id)
}

async fn sees(ctx: &Ctx, user: &Principal, id: &str) -> Result<(), Stop> {
    let seen: Option<String> =
        sqlx::query_scalar(concat!("SELECT t.id FROM oe_webhook_leads_source t WHERE t.id = $3 AND t.id IN ", seen!()))
            .bind(user.is_admin())
            .bind(&user.id)
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await?;
    seen.map(drop).ok_or(Stop::Forward("no such source for this user"))
}

async fn get_source(ctx: Ctx, user: Principal) -> Outcome {
    let id = source(&ctx, &user).await?;
    let row: WebhookSourceResponse = sqlx::query_as(concat!(
        "SELECT ",
        webhook_source_response!(),
        "FROM oe_webhook_leads_source t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&row)
}

#[derive(Serialize, FromRow)]
struct Mapping {
    id: Id,
    source_id: Id,
    target_field: String,
    source_path: String,
    transform: Option<String>,
    required: bool,
    created_at: String,
    updated_at: String,
}

async fn list_mappings(ctx: Ctx, user: Principal) -> Outcome {
    let id = source(&ctx, &user).await?;
    let rows: Vec<Mapping> = sqlx::query_as(concat!(
        "SELECT t.id, t.source_id, t.target_field, t.source_path, t.transform, t.required, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_webhook_leads_mapping t WHERE t.source_id = $1 ORDER BY t.created_at, t.id"
    ))
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, FromRow)]
struct TimeMap {
    source_id: Id,
    field_map: Stored<Record>,
    updated_at: Option<String>,
}

async fn get_time_map(ctx: Ctx, user: Principal) -> Outcome {
    let id = source(&ctx, &user).await?;
    let row: Option<TimeMap> = sqlx::query_as(concat!(
        "SELECT t.source_id, t.field_map::text AS field_map, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_webhook_leads_time_map t WHERE t.source_id = $1"
    ))
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no time entry map"))?)
}

#[derive(Serialize, FromRow)]
struct TimeRef {
    external_id: String,
    timesheet_id: Id,
    line_id: Option<Id>,
    created_at: Option<String>,
}

#[derive(Serialize)]
struct TimeRefs {
    items: Vec<TimeRef>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_time_imports(ctx: Ctx, user: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let id = source(&ctx, &user).await?;
    let items: Vec<TimeRef> = sqlx::query_as(concat!(
        "SELECT t.external_id, t.timesheet_id, t.line_id, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_webhook_leads_time_ref t WHERE t.source_id = $1 \
         ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3"
    ))
    .bind(id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_webhook_leads_time_ref WHERE source_id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&TimeRefs { items, total, offset, limit })
}
