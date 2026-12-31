//! The dispatch board: columns, crews, cards, booked moves and view settings.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("dispatch.read");
    let module = Module::new("dispatch")
        .get("list_locations", "/api/v1/dispatch/locations", read, State::On, list_locations)
        .get("list_crews", "/api/v1/dispatch/crews", read, State::On, list_crews)
        .get("list_cards", "/api/v1/dispatch/cards", read, State::On, cards::list_cards)
        .get("list_moves", "/api/v1/dispatch/moves", read, State::On, list_moves)
        .get("get_preferences", "/api/v1/dispatch/preferences", read, State::On, get_preferences);
    write::declare(module)
}

/// The columns the caller may see: none bound to a project they cannot open. `$1` is the
/// caller, `$2` whether they are an administrator, as `accessible_project_ids` decides.
macro_rules! visible {
    () => {
        "SELECT l.id FROM oe_dispatch_location l WHERE $2::bool OR l.project_id IS NULL OR l.project_id IN \
         (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $1 \
          OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                      WHERE m.user_id = $1) \
          OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
             IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))"
    };
}

mod cards;
mod write;

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn paging(ctx: &Ctx, usual: i64) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 500)?.unwrap_or(usual);
    Ok((offset, limit))
}

#[derive(sqlx::FromRow, Serialize)]
struct Location {
    id: Id,
    name: String,
    kind: String,
    project_id: Option<Id>,
    sort_order: i32,
    is_active: bool,
}

async fn list_locations(ctx: Ctx, user: Principal) -> Outcome {
    let inactive = ask::flag(&ctx, "include_inactive")?.unwrap_or(false);
    let (offset, limit) = paging(&ctx, 500)?;
    let items: Vec<Location> = sqlx::query_as(concat!(
        "SELECT o.id, o.name, o.kind, o.project_id, o.sort_order, o.is_active FROM oe_dispatch_location o ",
        "WHERE ($3 OR o.is_active) AND o.id IN (",
        visible!(),
        ") ORDER BY o.sort_order, o.name OFFSET $4 LIMIT $5"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(inactive)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(concat!(
        "SELECT count(*) FROM oe_dispatch_location o WHERE ($3 OR o.is_active) AND o.id IN (",
        visible!(),
        ")"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(inactive)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(sqlx::FromRow)]
struct CrewRow {
    id: Id,
    name: String,
    foreman_resource_id: Option<String>,
    foreman_user_id: Option<Id>,
    member_ids: Stored<Vec<String>>,
    min_size: i32,
    trade: String,
    labor_crew_id: Option<Id>,
    is_active: bool,
}

#[derive(Serialize)]
struct Crew {
    id: Id,
    name: String,
    foreman_resource_id: Option<String>,
    foreman_user_id: Option<Id>,
    member_ids: Vec<String>,
    min_size: i32,
    trade: String,
    labor_crew_id: Option<Id>,
    is_active: bool,
}

async fn list_crews(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = paging(&ctx, 200)?;
    let rows: Vec<CrewRow> = sqlx::query_as(
        "SELECT id, name, foreman_resource_id, foreman_user_id, member_ids::text AS member_ids, min_size, trade, \
         labor_crew_id, is_active FROM oe_dispatch_crew WHERE is_active ORDER BY name OFFSET $1 LIMIT $2",
    )
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_dispatch_crew WHERE is_active")
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows
        .into_iter()
        .map(|row| Crew {
            id: row.id,
            name: row.name,
            foreman_resource_id: row.foreman_resource_id,
            foreman_user_id: row.foreman_user_id,
            member_ids: row.member_ids.0,
            min_size: row.min_size,
            trade: row.trade,
            labor_crew_id: row.labor_crew_id,
            is_active: row.is_active,
        })
        .collect();
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(sqlx::FromRow, Serialize)]
struct Move {
    id: Id,
    card_kind: String,
    card_ref: String,
    to_location_id: Id,
    effective_date: String,
    start_time: String,
    notes: String,
    status: String,
    applied_at: Option<String>,
}

async fn list_moves(ctx: Ctx, user: Principal) -> Outcome {
    let status = ask::one_of(&ctx, "status", &["pending", "applied", "cancelled"])?.unwrap_or("pending");
    let (offset, limit) = paging(&ctx, 500)?;
    let items: Vec<Move> = sqlx::query_as(concat!(
        "SELECT o.id, o.card_kind, o.card_ref, o.to_location_id, o.effective_date::text AS effective_date, ",
        "o.start_time, o.notes, o.status, ",
        oe_core::moment!("o.applied_at"),
        " AS applied_at FROM oe_dispatch_scheduled_move o WHERE o.status = $3 AND o.to_location_id IN (",
        visible!(),
        ") ORDER BY o.effective_date, o.created_at OFFSET $4 LIMIT $5"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(status)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(concat!(
        "SELECT count(*) FROM oe_dispatch_scheduled_move o WHERE o.status = $3 AND o.to_location_id IN (",
        visible!(),
        ")"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(status)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(Serialize)]
struct Preferences {
    card_density: String,
    settings: Record,
}

async fn get_preferences(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<(String, Stored<Record>)> =
        sqlx::query_as("SELECT card_density, settings::text FROM oe_dispatch_view_pref WHERE user_id::text = $1")
            .bind(&user.id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (card_density, settings) =
        row.map_or_else(|| ("detailed".to_owned(), Record::default()), |(density, settings)| (density, settings.0));
    if !["compact", "detailed"].contains(&card_density.as_str()) {
        return Err(Stop::Forward("a stored density Python refuses"));
    }
    Reply::json(&Preferences { card_density, settings })
}
