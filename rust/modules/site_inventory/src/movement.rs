//! Recording a movement of the ledger. A movement one of the site rules would refuse is Python's to
//! word; its warnings only go to the log.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::{Moment, id, moment as sent_moment, one_of, record, stripped},
    json::dumps,
    moment, new_id,
    stored::Id,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::write_more::exact;

const TYPES: &[&str] = &["INBOUND", "CONSUMPTION", "WASTE", "TRANSFER"];

pub(crate) fn declare(module: Module) -> Module {
    let project = Access::Project { permission: Some("site_inventory.write"), rule: Rule::Shared };
    module.write_body(
        "record_movement",
        Method::POST,
        "/api/v1/site-inventory/projects/{project_id}/movements",
        project,
        State::On,
        record_movement,
    )
}

/// A quantity or a price as text, in the one form Python echoes unchanged.
fn number(value: &Value) -> Option<String> {
    let text = stripped(1, 50)(value)?;
    exact(&text).map(|_| text)
}

struct New {
    item: String,
    kind: String,
    quantity: String,
    cost: String,
    currency: String,
    location: Option<String>,
    target: Option<String>,
    position: Option<String>,
    receipt: Option<String>,
    at: Option<Moment>,
    note: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            item: fields.get("item_id", id)?.required()?,
            kind: fields.get("movement_type", one_of(TYPES))?.required()?,
            quantity: fields.get("quantity", number)?.required()?,
            cost: fields.get("unit_cost", number)?.or("0".to_owned())?,
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            location: fields.get("location_id", id)?.optional(),
            target: fields.get("to_location_id", id)?.optional(),
            position: fields.get("boq_position_id", id)?.optional(),
            receipt: fields.get("goods_receipt_id", id)?.optional(),
            at: fields.get("occurred_at", sent_moment)?.optional(),
            note: fields.get("note", stripped(0, 2000))?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

#[derive(Serialize, FromRow)]
struct Movement {
    id: Id,
    project_id: Id,
    item_id: Id,
    movement_type: String,
    #[sqlx(skip)]
    quantity: String,
    #[sqlx(skip)]
    unit_cost: String,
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

const LOCATION: &str = "SELECT EXISTS (SELECT 1 FROM oe_site_inventory_location WHERE id = $1 AND project_id = $2)";

async fn record_movement(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let item: String =
        sqlx::query_scalar("SELECT currency FROM oe_site_inventory_item WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(&new.item)
            .bind(project)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Stock item not found in this project"))?;
    if new.kind == "TRANSFER" && (new.location.is_none() || new.target.is_none() || new.location == new.target) {
        return Err(Stop::Forward("a transfer Python refuses"));
    }
    let links = [
        (&new.location, LOCATION, "Storage location not found in this project"),
        (&new.target, LOCATION, "Storage location not found in this project"),
        (
            &new.position,
            "SELECT EXISTS (SELECT 1 FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
             WHERE p.id = $1 AND b.project_id = $2)",
            "BoQ position not found in this project",
        ),
        (
            &new.receipt,
            "SELECT EXISTS (SELECT 1 FROM oe_procurement_goods_receipt g JOIN oe_procurement_po o ON o.id = g.po_id \
             WHERE g.id = $1 AND o.project_id = $2)",
            "Goods receipt not found in this project",
        ),
    ];
    for (link, query, refusal) in links {
        let Some(link) = link else { continue };
        let found: bool = sqlx::query_scalar(query).bind(link).bind(project).fetch_one(change.db()).await?;
        if !found {
            return Err(Refusal::new(StatusCode::NOT_FOUND, refusal).into());
        }
    }
    // The site rules that refuse: nothing moves, more leaves than is there, a day to come, and a
    // price without a currency.
    let at = new.at.as_ref().map(Moment::stored);
    let refused: bool = sqlx::query_scalar(
        "SELECT $2::text::numeric <= 0 \
            OR COALESCE($3::text::timestamptz > clock_timestamp(), false) \
            OR ($4::text::numeric > 0 AND $5 = '' AND $6 = '') \
            OR ($7 <> 'INBOUND' AND count(*) > 0 AND $2::text::numeric > COALESCE(sum(CASE movement_type \
                WHEN 'INBOUND' THEN quantity WHEN 'CONSUMPTION' THEN -quantity WHEN 'WASTE' THEN -quantity \
                ELSE 0 END), 0)) \
           FROM oe_site_inventory_movement WHERE item_id = $1",
    )
    .bind(&new.item)
    .bind(&new.quantity)
    .bind(at.as_deref())
    .bind(&new.cost)
    .bind(&new.currency)
    .bind(&item)
    .bind(&new.kind)
    .fetch_one(change.db())
    .await?;
    if refused {
        return Err(Stop::Forward("a movement a site rule refuses"));
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_site_inventory_movement (id, project_id, item_id, movement_type, quantity, unit_cost, \
         currency, location_id, to_location_id, boq_position_id, goods_receipt_id, occurred_at, actor_id, note, \
         metadata, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7, $8, $9, $10, $11, \
         COALESCE($12::text::timestamptz, t), $13, $14, $15::text::json, t, t FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(project)
    .bind(&new.item)
    .bind(&new.kind)
    .bind(&new.quantity)
    .bind(&new.cost)
    .bind(&new.currency)
    .bind(new.location)
    .bind(new.target)
    .bind(new.position)
    .bind(new.receipt)
    .bind(at)
    .bind(&user.id)
    .bind(new.note)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    let mut movement: Movement = sqlx::query_as(concat!(
        "SELECT id, project_id, item_id, movement_type, currency, location_id, to_location_id, boq_position_id, ",
        "goods_receipt_id, ",
        moment!("occurred_at"),
        " AS occurred_at, actor_id, note, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_site_inventory_movement WHERE id = $1"
    ))
    .bind(&row)
    .fetch_one(change.db())
    .await?;
    movement.quantity = new.quantity;
    movement.unit_cost = new.cost;
    if let Some(at) = new.at {
        movement.occurred_at = at.shown();
    }
    let reply = Reply::json(&movement)?.created();
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
