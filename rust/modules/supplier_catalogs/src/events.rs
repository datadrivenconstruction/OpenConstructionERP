//! What happens to vendors, purchase orders and stock, and that other modules hear of. A record that
//! something still holds stays, and Python names the holders.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Money, Principal, Reply, Rule, State, Stop, Written,
    body::{decimal, id, text},
    new_id,
    num::Num,
    projects,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::json;
use sqlx::FromRow;

use crate::write::{TRANSLATED, answer, event, refusal, vendor_answer};

const ADMIN: &str = "supplier_catalogs.vendor.admin";
const SEND: &str = "supplier_catalogs.po.send";

pub(crate) fn routes(module: Module) -> Module {
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record, where it has one",
    };
    let stock = by("supplier_catalogs.warehouse.write");
    let post = Method::POST;
    module
        .write(
            "suspend_vendor",
            Method::PATCH,
            "/api/v1/supplier-catalogs/vendors/{vendor_id}/suspend",
            by(ADMIN),
            State::On,
            suspend_vendor,
        )
        .write(
            "blacklist_vendor",
            Method::PATCH,
            "/api/v1/supplier-catalogs/vendors/{vendor_id}/blacklist",
            by(ADMIN),
            State::On,
            blacklist_vendor,
        )
        .write(
            "delete_vendor",
            Method::DELETE,
            "/api/v1/supplier-catalogs/vendors/{vendor_id}",
            by(ADMIN),
            State::On,
            delete_vendor,
        )
        .write(
            "delete_catalog_item",
            Method::DELETE,
            "/api/v1/supplier-catalogs/catalog-items/{item_id}",
            by("supplier_catalogs.catalog.write"),
            State::On,
            delete_item,
        )
        .write(
            "delete_warehouse",
            Method::DELETE,
            "/api/v1/supplier-catalogs/warehouses/{warehouse_id}",
            by("supplier_catalogs.warehouse.manage"),
            State::On,
            delete_warehouse,
        )
        .write("send_po", post.clone(), "/api/v1/supplier-catalogs/pos/{po_id}/send", by(SEND), State::On, send_order)
        .write(
            "acknowledge_po",
            post.clone(),
            "/api/v1/supplier-catalogs/pos/{po_id}/acknowledge",
            by(SEND),
            State::On,
            acknowledge_order,
        )
        .write(
            "close_po",
            post.clone(),
            "/api/v1/supplier-catalogs/pos/{po_id}/close",
            by("supplier_catalogs.po.close"),
            State::On,
            close_order,
        )
        .write_body(
            "reserve_stock",
            post.clone(),
            "/api/v1/supplier-catalogs/stock/reserve",
            stock,
            State::On,
            reserve_stock,
        )
        .write_body("issue_stock", post, "/api/v1/supplier-catalogs/stock/issue", stock, State::On, issue_stock)
}

fn bad(detail: String) -> Stop {
    refusal(StatusCode::BAD_REQUEST, detail)
}

/// The project of a record, if it has one, has to be open to the caller.
async fn reach(ctx: &Ctx, user: &Principal, project: Option<&str>) -> Result<(), Stop> {
    match project {
        Some(project) => projects::check(&ctx.pool, project, user, Rule::Shared).await,
        None => Ok(()),
    }
}

// ── Vendors ────────────────────────────────────────────────────────────────

async fn move_vendor(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    to: &'static str,
    name: &'static str,
) -> Result<Written, Stop> {
    let vendor = ctx.id("vendor_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT code, status FROM oe_supplier_catalogs_vendor WHERE id = $1 FOR UPDATE")
            .bind(vendor)
            .fetch_optional(change.db())
            .await?;
    let (code, from) = found.ok_or(TRANSLATED)?;
    if from == to {
        return Err(bad(format!("Vendor is already '{to}'")));
    }
    if from != "active" && !(from == "suspended" && to == "blacklisted") {
        return Err(bad(format!("Illegal vendor status transition '{from}' → '{to}'")));
    }
    sqlx::query("UPDATE oe_supplier_catalogs_vendor SET status = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(to)
        .bind(vendor)
        .execute(change.db())
        .await?;
    let reply = vendor_answer(vendor, &mut change).await?;
    let data = json!({"vendor_id": vendor, "code": code, "previous_status": from, "new_status": to,
        "actor_id": user.id, "reason": ctx.query("reason")});
    let events = vec![event(name, format!("vendor:{vendor}"), data)];
    Ok(answer(change, reply, events))
}

async fn suspend_vendor(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_vendor(ctx, user, change, "suspended", "supplier_catalogs.vendor.suspended").await
}

async fn blacklist_vendor(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_vendor(ctx, user, change, "blacklisted", "supplier_catalogs.vendor.blacklisted").await
}

// ── Removals ───────────────────────────────────────────────────────────────

const HELD: Stop = Stop::Forward("Python names what holds the record");

async fn held(change: &mut Change, query: &'static str, id: &str) -> Result<(), Stop> {
    let held: bool = sqlx::query_scalar(query).bind(id).fetch_one(change.db()).await?;
    if held { Err(HELD) } else { Ok(()) }
}

async fn delete_vendor(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let vendor = ctx.id("vendor_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT code, name FROM oe_supplier_catalogs_vendor WHERE id = $1 FOR UPDATE")
            .bind(vendor)
            .fetch_optional(change.db())
            .await?;
    let (code, name) = found.ok_or(TRANSLATED)?;
    let holders = "SELECT EXISTS (SELECT 1 FROM oe_supplier_catalogs_price_list WHERE vendor_id = $1) \
                       OR EXISTS (SELECT 1 FROM oe_supplier_catalogs_po WHERE vendor_id = $1) \
                       OR EXISTS (SELECT 1 FROM oe_supplier_catalogs_invoice WHERE vendor_id = $1) \
                       OR EXISTS (SELECT 1 FROM oe_supplier_catalogs_kyc_document WHERE vendor_id = $1)";
    held(&mut change, holders, vendor).await?;
    sqlx::query("DELETE FROM oe_supplier_catalogs_vendor WHERE id = $1").bind(vendor).execute(change.db()).await?;
    let data = json!({"vendor_id": vendor, "code": code, "name": name, "actor_id": user.id});
    let events = vec![event("supplier_catalogs.vendor.deleted", format!("vendor:{vendor}"), data)];
    Ok(answer(change, Reply::nothing(), events))
}

async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let item = ctx.id("item_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT sku, name FROM oe_supplier_catalogs_catalog_item WHERE id = $1 FOR UPDATE")
            .bind(item)
            .fetch_optional(change.db())
            .await?;
    let (sku, name) = found.ok_or(TRANSLATED)?;
    let holders = "SELECT EXISTS (SELECT 1 FROM oe_supplier_catalogs_pr_line WHERE catalog_item_id = $1) \
                       OR EXISTS (SELECT 1 FROM oe_supplier_catalogs_po_line WHERE catalog_item_id = $1) \
                       OR EXISTS (SELECT 1 FROM oe_supplier_catalogs_catalog_entry WHERE catalog_item_id = $1) \
                       OR EXISTS (SELECT 1 FROM oe_supplier_catalogs_stock_balance \
                                   WHERE catalog_item_id = $1 AND quantity_on_hand <> 0)";
    held(&mut change, holders, item).await?;
    sqlx::query("DELETE FROM oe_supplier_catalogs_catalog_item WHERE id = $1").bind(item).execute(change.db()).await?;
    let data = json!({"catalog_item_id": item, "sku": sku, "name": name, "actor_id": user.id});
    let events = vec![event("supplier_catalogs.material.deleted", format!("catalog_item:{item}"), data)];
    Ok(answer(change, Reply::nothing(), events))
}

async fn delete_warehouse(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let warehouse = ctx.id("warehouse_id")?;
    let found: Option<(String, String, Option<String>)> =
        sqlx::query_as("SELECT code, name, project_id FROM oe_supplier_catalogs_warehouse WHERE id = $1 FOR UPDATE")
            .bind(warehouse)
            .fetch_optional(change.db())
            .await?;
    let (code, name, project) = found.ok_or_else(|| refusal(StatusCode::NOT_FOUND, "Warehouse not found"))?;
    reach(&ctx, &user, project.as_deref()).await?;
    let holders = "SELECT EXISTS (SELECT 1 FROM oe_supplier_catalogs_stock_balance \
                                   WHERE warehouse_id = $1 AND quantity_on_hand <> 0) \
                       OR EXISTS (SELECT 1 FROM oe_supplier_catalogs_gr WHERE warehouse_id = $1)";
    held(&mut change, holders, warehouse).await?;
    sqlx::query("DELETE FROM oe_supplier_catalogs_warehouse WHERE id = $1")
        .bind(warehouse)
        .execute(change.db())
        .await?;
    let data = json!({"warehouse_id": warehouse, "code": code, "name": name, "actor_id": user.id});
    let events = vec![event("supplier_catalogs.warehouse.deleted", format!("warehouse:{warehouse}"), data)];
    Ok(answer(change, Reply::nothing(), events))
}

// ── Purchase orders ────────────────────────────────────────────────────────

#[derive(FromRow, Serialize)]
struct OrderLine {
    id: Id,
    po_id: Id,
    catalog_item_id: Option<Id>,
    description: String,
    ordered_qty: Money,
    unit_of_measure: String,
    unit_price: Money,
    line_total: Money,
    received_qty: Money,
    invoiced_qty: Money,
    gross_unit_price: Option<Money>,
    discount_pct: Option<Money>,
    discount_source: Option<String>,
    catalog_entry_id: Option<Id>,
}

#[derive(FromRow, Serialize)]
struct Order {
    id: Id,
    number: String,
    vendor_id: Id,
    project_id: Id,
    contract_id: Option<String>,
    pr_id: Option<Id>,
    status: String,
    order_date: Option<String>,
    expected_delivery: Option<String>,
    currency: String,
    subtotal: Money,
    tax: Money,
    total: Money,
    terms: Option<String>,
    #[sqlx(skip)]
    lines: Vec<OrderLine>,
    /// `str(total)` for the event.
    #[serde(skip)]
    amount: String,
}

/// The order of the path with its lines, locked, once the caller may see its project.
async fn order(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Order, Stop> {
    let id = ctx.id("po_id")?;
    let found: Option<Order> = sqlx::query_as(
        "SELECT id, number, vendor_id, project_id, contract_id, pr_id, status, order_date, expected_delivery, \
         currency, subtotal, tax, total, terms, total::text AS amount FROM oe_supplier_catalogs_po WHERE id = $1 \
         FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let mut found = found.ok_or(TRANSLATED)?;
    reach(ctx, user, Some(&found.project_id.0)).await?;
    found.lines = sqlx::query_as(
        "SELECT id, po_id, catalog_item_id, description, ordered_qty, unit_of_measure, unit_price, line_total, \
         received_qty, invoiced_qty, gross_unit_price, discount_pct, discount_source, catalog_entry_id \
         FROM oe_supplier_catalogs_po_line WHERE po_id = $1 ORDER BY ctid",
    )
    .bind(id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    Ok(found)
}

async fn set_status(found: &mut Order, status: &str, change: &mut Change) -> Result<(), Stop> {
    sqlx::query("UPDATE oe_supplier_catalogs_po SET status = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(status)
        .bind(&found.id.0)
        .execute(change.db())
        .await?;
    found.status = status.to_owned();
    Ok(())
}

async fn send_order(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut found = order(&ctx, &user, &mut change).await?;
    if found.status != "draft" {
        return Err(bad(format!("Cannot send PO in status '{}'", found.status)));
    }
    set_status(&mut found, "sent", &mut change).await?;
    let data = json!({"po_id": found.id.0, "vendor_id": found.vendor_id.0, "project_id": found.project_id.0,
        "total": found.amount, "currency": found.currency, "actor_id": user.id});
    let events = vec![event("supplier_catalogs.po.sent", format!("po:{}", found.id.0), data)];
    let reply = Reply::json(&found)?;
    Ok(answer(change, reply, events))
}

async fn acknowledge_order(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut found = order(&ctx, &user, &mut change).await?;
    if found.status != "sent" {
        return Err(bad(format!("Cannot acknowledge PO in status '{}'", found.status)));
    }
    set_status(&mut found, "acknowledged", &mut change).await?;
    let data = json!({"po_id": found.id.0, "vendor_id": found.vendor_id.0});
    let events = vec![event("supplier_catalogs.po.acknowledged", format!("po:{}", found.id.0), data)];
    let reply = Reply::json(&found)?;
    Ok(answer(change, reply, events))
}

async fn close_order(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut found = order(&ctx, &user, &mut change).await?;
    if matches!(found.status.as_str(), "closed" | "cancelled") {
        return Err(bad(format!("PO already in terminal status '{}'", found.status)));
    }
    set_status(&mut found, "closed", &mut change).await?;
    let data = json!({"po_id": found.id.0, "project_id": found.project_id.0});
    let events = vec![event("supplier_catalogs.po.closed", format!("po:{}", found.id.0), data)];
    let reply = Reply::json(&found)?;
    Ok(answer(change, reply, events))
}

// ── Stock ──────────────────────────────────────────────────────────────────

struct Taken {
    item: String,
    warehouse: String,
    quantity: Num,
    project: Option<String>,
    batch: Option<String>,
    notes: Option<String>,
}

fn taken(fields: &Fields, project: &'static str, notes: bool) -> Result<Taken, Stop> {
    Ok(Taken {
        item: fields.get("catalog_item_id", id)?.required()?,
        warehouse: fields.get("warehouse_id", id)?.required()?,
        quantity: fields
            .get("quantity", |value| decimal(18, 4)(value).filter(|number| number.is_positive()))?
            .required()?,
        project: fields.get(project, id)?.optional(),
        batch: fields.get("batch_lot", text(0, usize::MAX))?.optional(),
        notes: if notes { fields.get("notes", text(0, 1000))?.optional() } else { None },
    })
}

pub struct Reserve(Taken);

impl Input for Reserve {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        taken(fields, "project_id", false).map(Self)
    }
}

pub struct Issue(Taken);

impl Input for Issue {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        taken(fields, "to_project_id", true).map(Self)
    }
}

/// What lies in the warehouse, as Python prints it.
#[derive(FromRow)]
struct Balance {
    id: String,
    on_hand: String,
    reserved: String,
    available: String,
    /// More is asked for than there is on hand, and than is not reserved yet.
    beyond_hand: bool,
    beyond_free: bool,
}

/// The locked balance the quantity is drawn from, after the checks both routes make.
async fn balance(ctx: &Ctx, user: &Principal, new: &Taken, change: &mut Change) -> Result<Option<Balance>, Stop> {
    let project: Option<Option<String>> =
        sqlx::query_scalar("SELECT project_id FROM oe_supplier_catalogs_warehouse WHERE id = $1")
            .bind(&new.warehouse)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(|| refusal(StatusCode::NOT_FOUND, "Warehouse not found"))?;
    reach(ctx, user, project.as_deref()).await?;
    reach(ctx, user, new.project.as_deref()).await?;
    let known: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_supplier_catalogs_catalog_item WHERE id = $1)")
            .bind(&new.item)
            .fetch_one(change.db())
            .await?;
    if !known {
        return Err(TRANSLATED);
    }
    Ok(sqlx::query_as(
        "SELECT id, quantity_on_hand::text AS on_hand, quantity_reserved::text AS reserved, \
         (quantity_on_hand - quantity_reserved)::text AS available, $4::text::numeric > quantity_on_hand AS beyond_hand, \
         $4::text::numeric > quantity_on_hand - quantity_reserved AS beyond_free \
         FROM oe_supplier_catalogs_stock_balance WHERE warehouse_id = $1 AND catalog_item_id = $2 AND batch_lot = $3 \
         FOR UPDATE",
    )
    .bind(&new.warehouse)
    .bind(&new.item)
    .bind(new.batch.as_deref().unwrap_or(""))
    .bind(new.quantity.to_string())
    .fetch_optional(change.db())
    .await?)
}

#[derive(FromRow, Serialize)]
struct Movement {
    id: Id,
    warehouse_id: Id,
    catalog_item_id: Id,
    movement_type: String,
    quantity: Money,
    unit_cost: Option<Money>,
    currency: Option<String>,
    reference_type: Option<String>,
    reference_id: Option<String>,
    batch_lot: Option<String>,
    project_id: Option<Id>,
    performed_by: Option<String>,
    performed_at: Option<String>,
    notes: Option<String>,
}

/// The line of the stock ledger, at the average cost of the balance it draws on.
async fn movement(
    change: &mut Change,
    user: &Principal,
    new: &Taken,
    held: &Balance,
    (kind, cause): (&'static str, &'static str),
    now: &str,
) -> Result<Reply, Stop> {
    let row: Movement = sqlx::query_as(
        "INSERT INTO oe_supplier_catalogs_stock_movement (id, created_at, updated_at, warehouse_id, catalog_item_id, \
         movement_type, quantity, unit_cost, currency, reference_type, reference_id, batch_lot, project_id, \
         performed_by, performed_at, notes, metadata) \
         SELECT $1, clock_timestamp(), clock_timestamp(), b.warehouse_id, b.catalog_item_id, $3, $4::text::numeric, \
         b.unit_cost_avg, b.currency, $5, $6, $7, $6, $8, $9, $10, '{}'::json \
         FROM oe_supplier_catalogs_stock_balance b WHERE b.id = $2 \
         RETURNING id, warehouse_id, catalog_item_id, movement_type, quantity, unit_cost, currency, reference_type, \
         reference_id, batch_lot, project_id, performed_by, performed_at, notes",
    )
    .bind(new_id())
    .bind(&held.id)
    .bind(kind)
    .bind(new.quantity.to_string())
    .bind(cause)
    .bind(&new.project)
    .bind(&new.batch)
    .bind(&user.id)
    .bind(now)
    .bind(&new.notes)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    Reply::json(&row)
}

async fn reserve_stock(ctx: Ctx, user: Principal, new: Reserve, mut change: Change) -> Result<Written, Stop> {
    let new = new.0;
    let held = balance(&ctx, &user, &new, &mut change).await?;
    // Python makes an empty balance first and prints its numbers in the refusal.
    let held = held.ok_or(Stop::Forward("nothing of the item in this warehouse"))?;
    if held.beyond_free {
        return Err(bad(format!(
            "Cannot reserve {}: only {} available (on_hand={}, reserved={})",
            new.quantity, held.available, held.on_hand, held.reserved
        )));
    }
    let now = change.now().await?.replace('Z', "+00:00");
    sqlx::query(
        "UPDATE oe_supplier_catalogs_stock_balance SET quantity_reserved = quantity_reserved + $2::text::numeric, \
         last_movement_at = $3, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&held.id)
    .bind(new.quantity.to_string())
    .bind(&now)
    .execute(change.db())
    .await?;
    let reply = movement(&mut change, &user, &new, &held, ("reservation", "reservation"), &now).await?;
    let data = json!({"catalog_item_id": new.item, "warehouse_id": new.warehouse,
        "quantity": new.quantity.to_string(), "project_id": new.project});
    let events = vec![event("supplier_catalogs.stock.reserved", format!("warehouse:{}", new.warehouse), data)];
    Ok(answer(change, reply, events))
}

async fn issue_stock(ctx: Ctx, user: Principal, new: Issue, mut change: Change) -> Result<Written, Stop> {
    let new = new.0;
    let held = balance(&ctx, &user, &new, &mut change).await?;
    let held = held.ok_or_else(|| bad("No stock balance for this item/warehouse".to_owned()))?;
    if held.beyond_hand {
        return Err(bad(format!("Cannot issue {}: only {} on hand", new.quantity, held.on_hand)));
    }
    let now = change.now().await?.replace('Z', "+00:00");
    sqlx::query(
        "UPDATE oe_supplier_catalogs_stock_balance SET quantity_on_hand = quantity_on_hand - $2::text::numeric, \
         quantity_reserved = GREATEST(0, quantity_reserved - $2::text::numeric), last_movement_at = $3, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&held.id)
    .bind(new.quantity.to_string())
    .bind(&now)
    .execute(change.db())
    .await?;
    let reply = movement(&mut change, &user, &new, &held, ("out", "issue"), &now).await?;
    let data = json!({"catalog_item_id": new.item, "warehouse_id": new.warehouse,
        "quantity": new.quantity.to_string(), "to_project_id": new.project});
    let events = vec![event("supplier_catalogs.stock.issued", format!("warehouse:{}", new.warehouse), data)];
    Ok(answer(change, reply, events))
}
