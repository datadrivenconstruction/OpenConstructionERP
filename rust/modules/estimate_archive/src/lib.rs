//! Sealed estimates: the register, its figures, the custody logs and the recorded openings.

mod custody;
mod openings;
mod register;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let by_record = Access::NoProject {
        permission: Some("estimate_archive.read"),
        reason: "the handler checks the project of the record",
    };
    let listed = Access::NoProject {
        permission: Some("estimate_archive.read"),
        reason: "the handler lists what is in the projects the caller can reach",
    };
    let module = Module::new("estimate_archive")
        .get("seal_events", "/api/v1/estimate-archive/seals/{seal_id}/events", by_record, State::On, seal_events)
        .get("events", "/api/v1/estimate-archive/events", listed, State::On, register::events)
        .reading(|ctx| register::Logged::read(ctx).map(drop))
        .get("seals", "/api/v1/estimate-archive/seals", listed, State::On, register::seals)
        .reading(|ctx| register::Wanted::read(ctx).map(drop))
        .get("policy", "/api/v1/estimate-archive/policy", listed, State::On, register::policy)
        .get("kpis", "/api/v1/estimate-archive/kpis", listed, State::On, register::kpis)
        .reading(|ctx| ask::id(ctx, "project_id").map(drop))
        .get("list_openings", "/api/v1/estimate-archive/openings", listed, State::On, openings::openings);
    custody::declare(module)
}

#[derive(sqlx::FromRow)]
pub(crate) struct Row {
    id: Id,
    seal_id: Id,
    opening_id: Option<Id>,
    event_type: String,
    actor_id: Option<Id>,
    actor_name: String,
    actor_organisation: String,
    detail: Stored<Record>,
    created_at: String,
}

#[derive(Serialize)]
pub(crate) struct Event {
    id: Id,
    seal_id: Id,
    opening_id: Option<Id>,
    event_type: String,
    actor_id: Option<Id>,
    actor_name: String,
    actor_organisation: String,
    detail: Record,
    created_at: String,
}

#[derive(Serialize)]
pub(crate) struct Events {
    items: Vec<Event>,
    total: usize,
}

async fn seal_events(ctx: Ctx, user: Principal) -> Outcome {
    let seal = ctx.id("seal_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_estimate_archive_seal WHERE id::text = $1")
            .bind(seal)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("no such sealed estimate, which Python says"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let rows: Vec<Row> = sqlx::query_as(concat!(
        "SELECT e.id, e.seal_id, e.opening_id, e.event_type, e.actor_id, e.actor_name, e.actor_organisation, ",
        "e.detail::text AS detail, ",
        oe_core::moment!("e.created_at"),
        " AS created_at FROM oe_estimate_archive_event e WHERE e.seal_id::text = $1 ",
        "ORDER BY e.created_at DESC LIMIT 500"
    ))
    .bind(seal)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Events::of(rows))
}

impl Events {
    pub(crate) fn of(rows: Vec<Row>) -> Self {
        let items: Vec<Event> = rows
            .into_iter()
            .map(|row| Event {
                id: row.id,
                seal_id: row.seal_id,
                opening_id: row.opening_id,
                event_type: row.event_type,
                actor_id: row.actor_id,
                actor_name: row.actor_name,
                actor_organisation: row.actor_organisation,
                detail: row.detail.0,
                created_at: row.created_at,
            })
            .collect();
        Self { total: items.len(), items }
    }
}
