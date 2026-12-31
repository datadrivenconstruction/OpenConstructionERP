//! The stock of a project: storage locations, items and the movements of its material ledger.
//!
//! The reports that price the ledger against the bill stay with Python.

mod movement;
mod reports;
mod write;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    stored::{Id, failed},
    text,
};
use serde::Serialize;
use sqlx::FromRow;

/// `SELECT` of stock items from `t`, with what follows it.
macro_rules! items {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.sku, t.unit, t.boq_position_id, t.procurement_req_item_id, \
             t.default_location_id, t.standard_unit_cost, t.currency, t.reorder_point, t.is_active, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at FROM oe_site_inventory_item t ",
            $tail
        )
    };
}

mod write_more;

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some("site_inventory.read"), rule: Rule::Shared };
    movement::declare(write_more::declare(write::declare(Module::new("site_inventory"))))
        .get("list_items", "/api/v1/site-inventory/projects/{project_id}/items", project, State::On, items)
        .get("list_locations", "/api/v1/site-inventory/projects/{project_id}/locations", project, State::On, locations)
        .get("list_movements", "/api/v1/site-inventory/projects/{project_id}/movements", project, State::On, movements)
        .get(
            "stock_on_hand",
            "/api/v1/site-inventory/projects/{project_id}/stock-on-hand",
            project,
            State::On,
            reports::stock_on_hand,
        )
        .get(
            "waste_report",
            "/api/v1/site-inventory/projects/{project_id}/reports/waste",
            project,
            State::On,
            reports::waste,
        )
}

#[derive(Serialize, FromRow)]
struct Location {
    id: Id,
    project_id: Id,
    name: String,
    code: Option<String>,
    latitude: Option<Money>,
    longitude: Option<Money>,
    address: Option<String>,
    is_active: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Item {
    id: Id,
    project_id: Id,
    name: String,
    sku: Option<String>,
    unit: String,
    boq_position_id: Option<Id>,
    procurement_req_item_id: Option<Id>,
    default_location_id: Option<Id>,
    standard_unit_cost: Option<Money>,
    currency: String,
    reorder_point: Option<Money>,
    is_active: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Movement {
    id: Id,
    project_id: Id,
    item_id: Id,
    movement_type: String,
    quantity: Money,
    unit_cost: Money,
    currency: String,
    location_id: Option<Id>,
    to_location_id: Option<Id>,
    boq_position_id: Option<Id>,
    goods_receipt_id: Option<Id>,
    occurred_at: String,
    actor_id: Option<String>,
    note: Option<String>,
    created_at: String,
    updated_at: String,
}

async fn locations(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Location> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.name, t.code, t.latitude, t.longitude, t.address, t.is_active, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_site_inventory_location t WHERE t.project_id = $1 ORDER BY t.created_at DESC"
    ))
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn items(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Item> = sqlx::query_as(items!("WHERE t.project_id = $1 ORDER BY t.created_at DESC"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

/// An id to narrow by. Another spelling of one, or anything else, is Python's to read.
fn narrowed_to<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    match ctx.query(name) {
        Some(value) if !text::is_id(value) => Err(Stop::Forward("a filter that is not an id")),
        value => Ok(value),
    }
}

async fn movements(ctx: Ctx, _: Principal) -> Outcome {
    let item = narrowed_to(&ctx, "item_id")?;
    let location = narrowed_to(&ctx, "location_id")?;
    let kind = ctx.query("movement_type");
    if kind.is_some_and(|kind| kind.contains('\0')) {
        return Err(Stop::Forward("a filter the database refuses"));
    }
    let limit = ask::whole(&ctx, "limit", 1, 5000)?.unwrap_or(500);
    let rows: Vec<Movement> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.item_id, t.movement_type, t.quantity, t.unit_cost, t.currency, \
         t.location_id, t.to_location_id, t.boq_position_id, t.goods_receipt_id, ",
        moment!("t.occurred_at"),
        " AS occurred_at, t.actor_id, t.note, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_site_inventory_movement t WHERE t.project_id = $1 \
         AND ($2::text IS NULL OR t.item_id = $2) \
         AND ($3::text IS NULL OR t.location_id = $3 OR t.to_location_id = $3) \
         AND ($4::text IS NULL OR t.movement_type = $4) \
         ORDER BY t.occurred_at DESC LIMIT $5"
    ))
    .bind(ctx.project()?)
    .bind(item)
    .bind(location)
    .bind(kind)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}
