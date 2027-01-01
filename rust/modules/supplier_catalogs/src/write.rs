//! The writes to vendors, catalogue items, item attachments, warehouses, identity documents and the
//! old requisitions. Python keeps no history of them. Loading the commodity codes stays in Python,
//! which reads them from its own data file.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Money, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written, ask,
    body::{Field, decimal, flag, id, list, one_of, stripped, text, whole},
    json::{self, exact},
    new_id,
    num::{Num, Plain},
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    VENDOR,
    generated::{ItemAttachmentResponse, VendorResponse, item_attachment_response},
    records::{CatalogItemResponse, WarehouseResponse, catalog_item_response, warehouse_response},
};

const KINDS: &[&str] = &["datasheet", "drawing", "certificate", "other"];
const SCHEMES: &[&str] = &["unspsc", "eclass", "cpv"];

pub(crate) fn routes(module: Module) -> Module {
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record, where it has one",
    };
    let vendor = by("supplier_catalogs.vendor.write");
    let catalog = by("supplier_catalogs.catalog.write");
    module
        .write_body(
            "update_vendor",
            Method::PATCH,
            "/api/v1/supplier-catalogs/vendors/{vendor_id}",
            vendor,
            State::On,
            update_vendor,
        )
        .write_body(
            "rate_vendor",
            Method::POST,
            "/api/v1/supplier-catalogs/vendors/{vendor_id}/rating",
            vendor,
            State::On,
            rate_vendor,
        )
        .write(
            "check_kyc_expiry",
            Method::POST,
            "/api/v1/supplier-catalogs/kyc/check-expiry",
            by("supplier_catalogs.vendor.admin"),
            State::On,
            check_kyc_expiry,
        )
        .reading(|ctx| ahead(ctx).map(drop))
        .write_body(
            "update_catalog_item",
            Method::PATCH,
            "/api/v1/supplier-catalogs/catalog-items/{item_id}",
            catalog,
            State::On,
            update_catalog_item,
        )
        .write_body(
            "add_item_attachment",
            Method::POST,
            "/api/v1/supplier-catalogs/catalog-items/{item_id}/attachments",
            catalog,
            State::On,
            add_item_attachment,
        )
        .write(
            "delete_item_attachment",
            Method::DELETE,
            "/api/v1/supplier-catalogs/catalog-items/{item_id}/attachments/{attachment_id}",
            catalog,
            State::On,
            delete_item_attachment,
        )
        .write_body(
            "update_warehouse",
            Method::PATCH,
            "/api/v1/supplier-catalogs/warehouses/{warehouse_id}",
            by("supplier_catalogs.warehouse.write"),
            State::On,
            update_warehouse,
        )
        .write(
            "submit_pr",
            Method::POST,
            "/api/v1/supplier-catalogs/prs/{pr_id}/submit",
            by("supplier_catalogs.pr.create"),
            State::On,
            submit_pr,
        )
        .write(
            "reject_pr",
            Method::POST,
            "/api/v1/supplier-catalogs/prs/{pr_id}/reject",
            by("supplier_catalogs.pr.approve"),
            State::On,
            reject_pr,
        )
}

pub(crate) fn answer(change: Change, reply: Reply, events: Vec<Event>) -> Written {
    change.done(reply, History::Silent("Python keeps no history of this"), Events::Send(events))
}

pub(crate) fn event(name: &'static str, object: String, data: Value) -> Event {
    Event { name, source_module: "oe_supplier_catalogs", object, data }
}

pub(crate) fn refusal(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail).into()
}

pub(crate) const TRANSLATED: Stop = Stop::Forward("Python translates this refusal");

/// A column that cannot be empty: an explicit `null` is refused by Python.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        Some(None) => Err(Stop::Forward("Python refuses an empty value here")),
        sent => Ok(sent.flatten()),
    }
}

/// A free JSON object that both sides write back alike.
fn object(value: &Value) -> Option<Record> {
    value.as_object().filter(|fields| fields.values().all(exact)).cloned()
}

fn dumped(values: Vec<Value>) -> String {
    json::dumps(&Value::Array(values))
}

// ── Vendors ────────────────────────────────────────────────────────────────

fn words(value: &Value) -> Option<Vec<Value>> {
    let words = list(0, usize::MAX, stripped(0, usize::MAX))(value)?;
    Some(words.into_iter().map(Value::String).collect())
}

/// One contact with the fields that are sent, as `exclude_unset` writes it. Its own texts are not stripped.
fn contact(value: &Value) -> Option<Value> {
    let fields = Fields::of(value)?;
    let name = fields.get("name", text(0, usize::MAX)).ok()?.required().ok()?;
    let mut kept = Map::from_iter([("name".to_owned(), json!(name))]);
    for free in ["role", "email", "phone"] {
        if let Some(value) = fields.get(free, text(0, usize::MAX)).ok()?.sent() {
            kept.insert(free.to_owned(), json!(value));
        }
    }
    if let Some(primary) = fields.get("primary", flag).ok()?.sent() {
        kept.insert("primary".to_owned(), json!(primary?));
    }
    Some(Value::Object(kept))
}

fn contacts(value: &Value) -> Option<Vec<Value>> {
    list(0, usize::MAX, contact)(value)
}

/// `_currency_code`: three letters in capitals, or blank.
fn currency(value: &Value) -> Option<String> {
    let code = value.as_str()?.trim().to_ascii_uppercase();
    (code.is_empty() || code.len() == 3 && code.bytes().all(|byte| byte.is_ascii_uppercase())).then_some(code)
}

pub struct VendorChange {
    /// Text columns that are sent, each with its new value.
    texts: Vec<(&'static str, Option<String>)>,
    days: Option<i32>,
    /// The JSON columns that are sent, already written out.
    lists: Vec<(&'static str, String)>,
}

impl Input for VendorChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        for (column, most) in [("name", 255), ("tolerance_profile_name", 64)] {
            if let Some(value) = kept(fields.get(column, stripped(0, most))?)? {
                texts.push((column, Some(value)));
            }
        }
        if let Some(value) = kept(fields.get("currency", currency)?)? {
            texts.push(("currency", Some(value)));
        }
        for (column, most) in [
            ("legal_name", 255),
            ("tax_id", 100),
            ("contact_id", 36),
            ("country_code", 8),
            ("region", 64),
            ("notes", 4000),
        ] {
            if let Some(value) = fields.get(column, stripped(0, most))?.sent() {
                texts.push((column, value));
            }
        }
        let days = kept(fields.get("payment_terms_days", whole(0, 365))?)?
            .map(i32::try_from)
            .transpose()
            .map_err(|_| Stop::Forward("too many days"))?;
        let mut lists = Vec::new();
        for (name, column, read) in [
            ("categories", "categories_json", words as fn(&Value) -> Option<Vec<Value>>),
            ("preferred_for", "preferred_for_json", words),
            ("contacts", "contacts_json", contacts),
        ] {
            if let Some(value) = fields.get(name, read)?.sent() {
                lists.push((column, dumped(value.unwrap_or_default())));
            }
        }
        Ok(Self { texts, days, lists })
    }
}

pub(crate) async fn vendor_answer(vendor: &str, change: &mut Change) -> Result<Reply, Stop> {
    let row: VendorResponse = sqlx::query_as(VENDOR).bind(vendor).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

async fn vendor_locked(vendor: &str, change: &mut Change) -> Result<(), Stop> {
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_supplier_catalogs_vendor WHERE id = $1 FOR UPDATE")
        .bind(vendor)
        .fetch_optional(change.db())
        .await?;
    found.map(drop).ok_or(TRANSLATED)
}

pub async fn update_vendor(ctx: Ctx, _: Principal, sent: VendorChange, mut change: Change) -> Result<Written, Stop> {
    let vendor = ctx.id("vendor_id")?;
    vendor_locked(vendor, &mut change).await?;
    // Python writes every sent column, so the row counts as changed even with equal values.
    let mut update = Update::new("oe_supplier_catalogs_vendor");
    for (column, value) in sent.texts {
        update.put(column, value, "");
    }
    if let Some(days) = sent.days {
        update.put("payment_terms_days", days, "");
    }
    for (column, value) in sent.lists {
        update.put(column, value, "::text::json");
    }
    update.run(vendor, change.db()).await?;
    let reply = vendor_answer(vendor, &mut change).await?;
    Ok(answer(change, reply, Vec::new()))
}

pub struct Rating {
    rating: i32,
    comment: Option<String>,
}

impl Input for Rating {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let rating = fields.get("rating", whole(1, 5))?.required()?;
        Ok(Self {
            rating: i32::try_from(rating).map_err(|_| Stop::Forward("an odd rating"))?,
            comment: fields.get("comment", text(0, 1000))?.optional(),
        })
    }
}

pub async fn rate_vendor(ctx: Ctx, user: Principal, sent: Rating, mut change: Change) -> Result<Written, Stop> {
    let vendor = ctx.id("vendor_id")?;
    vendor_locked(vendor, &mut change).await?;
    sqlx::query("UPDATE oe_supplier_catalogs_vendor SET rating = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(sent.rating)
        .bind(vendor)
        .execute(change.db())
        .await?;
    let reply = vendor_answer(vendor, &mut change).await?;
    let data = json!({"vendor_id": vendor, "rating": sent.rating, "actor_id": user.id, "comment": sent.comment});
    let events = vec![event("supplier_catalogs.vendor.rated", format!("vendor:{vendor}"), data)];
    Ok(answer(change, reply, events))
}

// ── Identity documents ─────────────────────────────────────────────────────

fn ahead(ctx: &Ctx) -> Result<i32, Stop> {
    let days = ask::whole(ctx, "days_ahead", 1, 365)?.unwrap_or(30);
    i32::try_from(days).map_err(|_| Stop::Forward("too many days"))
}

#[derive(FromRow)]
struct Expiring {
    id: String,
    vendor_id: String,
    doc_type: String,
    on: String,
    days: i32,
}

pub async fn check_kyc_expiry(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let docs: Vec<Expiring> = sqlx::query_as(
        "SELECT id, vendor_id, doc_type, expires_on::text AS on, \
         expires_on - (now() AT TIME ZONE 'UTC')::date AS days FROM oe_supplier_catalogs_kyc_document \
         WHERE status = 'active' AND expires_on <= (now() AT TIME ZONE 'UTC')::date + $1 FOR UPDATE",
    )
    .bind(ahead(&ctx)?)
    .fetch_all(change.db())
    .await?;
    let gone: Vec<String> = docs.iter().filter(|doc| doc.days < 0).map(|doc| doc.id.clone()).collect();
    if !gone.is_empty() {
        sqlx::query(
            "UPDATE oe_supplier_catalogs_kyc_document SET status = 'expired', updated_at = clock_timestamp() \
             WHERE id = ANY($1)",
        )
        .bind(&gone)
        .execute(change.db())
        .await?;
    }
    let (expiring, expired) = (docs.len() - gone.len(), gone.len());
    let events = docs
        .into_iter()
        .map(|doc| {
            let object = format!("vendor:{}", doc.vendor_id);
            if doc.days < 0 {
                let data = json!({"vendor_id": doc.vendor_id, "doc_id": doc.id, "doc_type": doc.doc_type,
                    "expired_on": doc.on});
                event("supplier_catalogs.kyc.expired", object, data)
            } else {
                let data = json!({"vendor_id": doc.vendor_id, "doc_id": doc.id, "doc_type": doc.doc_type,
                    "expires_on": doc.on, "days_until_expiry": doc.days});
                event("supplier_catalogs.kyc.expiring", object, data)
            }
        })
        .collect();
    let reply = Reply::json(&json!({"expiring": expiring, "expired": expired}))?;
    Ok(answer(change, reply, events))
}

// ── Catalogue items ────────────────────────────────────────────────────────

fn not_negative(value: &Value) -> Option<Num> {
    decimal(18, 4)(value).filter(|number| !number.is_negative())
}

/// Only the emptied address is read here; checking a real one stays in Python.
fn no_url(value: &Value) -> Option<()> {
    value.as_str().filter(|text| text.trim().is_empty()).map(drop)
}

pub struct ItemChange {
    texts: Vec<(&'static str, Option<String>)>,
    spec: Option<String>,
    shelf_life: Option<Option<i32>>,
    reorder_point: Option<Num>,
    active: Option<bool>,
    /// The names of the sent fields as the event lists them.
    fields: Vec<&'static str>,
}

impl Input for ItemChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        for (column, least, most) in [("name", 1, 255), ("unit_of_measure", 1, 20)] {
            if let Some(value) = kept(fields.get(column, stripped(least, most))?)? {
                texts.push((column, Some(value)));
            }
        }
        if let Some(scheme) = kept(fields.get("commodity_scheme", stripped(0, 16))?)? {
            if !SCHEMES.contains(&scheme.as_str()) {
                return Err(Stop::Forward("Python words the refusal of a scheme"));
            }
            texts.push(("commodity_scheme", Some(scheme)));
        }
        for (column, most) in [
            ("description", 4000),
            ("manufacturer", 255),
            ("mpn", 100),
            ("hazard_class", 50),
            ("gtin", 20),
            ("commodity_code", 32),
        ] {
            if let Some(value) = fields.get(column, stripped(0, most))?.sent() {
                texts.push((column, value));
            }
        }
        if let Some(value) = fields.get("category_id", id)?.sent() {
            texts.push(("category_id", value));
        }
        if fields.get("product_url", no_url)?.sent().is_some() {
            texts.push(("product_url", None));
        }
        let spec = fields.get("spec", object)?.sent().map(|spec| json::dumps(&Value::Object(spec.unwrap_or_default())));
        let shelf_life = fields
            .get("shelf_life_days", |value| whole(0, i32::MAX.into())(value).and_then(|days| i32::try_from(days).ok()))?
            .sent();
        let reorder_point = kept(fields.get("reorder_point", not_negative)?)?;
        let active = kept(fields.get("active", flag)?)?;
        let mut names: Vec<&'static str> = texts.iter().map(|(column, _)| *column).collect();
        names.extend(spec.as_ref().map(|_| "spec_json"));
        names.extend(shelf_life.map(|_| "shelf_life_days"));
        names.extend(reorder_point.map(|_| "reorder_point"));
        names.extend(active.map(|_| "active"));
        names.sort_unstable();
        Ok(Self { texts, spec, shelf_life, reorder_point, active, fields: names })
    }
}

pub async fn update_catalog_item(
    ctx: Ctx,
    _: Principal,
    sent: ItemChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let item = ctx.id("item_id")?;
    let was_active: Option<bool> =
        sqlx::query_scalar("SELECT active FROM oe_supplier_catalogs_catalog_item WHERE id = $1 FOR UPDATE")
            .bind(item)
            .fetch_optional(change.db())
            .await?;
    let was_active = was_active.ok_or(TRANSLATED)?;
    let mut update = Update::new("oe_supplier_catalogs_catalog_item");
    for (column, value) in sent.texts {
        update.put(column, value, "");
    }
    if let Some(spec) = sent.spec {
        update.put("spec_json", spec, "::text::json");
    }
    if let Some(days) = sent.shelf_life {
        update.put("shelf_life_days", days, "");
    }
    if let Some(point) = sent.reorder_point {
        update.put("reorder_point", Plain(point).to_string(), "::text::numeric");
    }
    if let Some(active) = sent.active {
        update.put("active", active, "");
    }
    update.run(item, change.db()).await?;
    let row: CatalogItemResponse = sqlx::query_as(concat!(
        "SELECT ",
        catalog_item_response!(),
        "FROM oe_supplier_catalogs_catalog_item t WHERE t.id = $1"
    ))
    .bind(item)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut events = vec![event(
        "supplier_catalogs.material.updated",
        format!("catalog_item:{item}"),
        json!({"catalog_item_id": item, "sku": row.sku, "name": row.name, "fields": sent.fields}),
    )];
    if was_active && !row.active {
        let data = json!({"catalog_item_id": item, "sku": row.sku});
        events.push(event("supplier_catalogs.material.deactivated", format!("catalog_item:{item}"), data));
    }
    let mut body = serde_json::to_value(&row).map_err(|_| Stop::Forward("an item JSON cannot hold"))?;
    // Python answers the number as it was sent, not as the column holds it.
    if let Some(point) = sent.reorder_point {
        body["reorder_point"] = Value::String(point.to_string());
    }
    let reply = Reply::json(&body)?;
    Ok(answer(change, reply, events))
}

// ── Attachments ────────────────────────────────────────────────────────────

pub struct Attach {
    document: String,
    kind: String,
    title: Option<String>,
}

impl Input for Attach {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            document: fields.get("document_id", id)?.required()?,
            kind: fields.get("kind", one_of(KINDS))?.or("datasheet".to_owned())?,
            title: fields.get("title", text(0, 255))?.optional(),
        })
    }
}

pub async fn add_item_attachment(ctx: Ctx, user: Principal, new: Attach, mut change: Change) -> Result<Written, Stop> {
    let item = ctx.id("item_id")?;
    let document: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT project_id, name FROM oe_documents_document WHERE id = $1")
            .bind(&new.document)
            .fetch_optional(change.db())
            .await?;
    let (project, name) = document.ok_or(TRANSLATED)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_supplier_catalogs_catalog_item WHERE id = $1 FOR UPDATE")
            .bind(item)
            .fetch_optional(change.db())
            .await?;
    found.ok_or(TRANSLATED)?;
    let title = new.title.filter(|title| !title.is_empty()).or(name).unwrap_or_default();
    let title: String = title.chars().take(255).collect();
    let title = if title.is_empty() { new.kind.clone() } else { title };
    // A document already attached is answered as it is.
    sqlx::query(
        "INSERT INTO oe_supplier_catalogs_item_attachment (id, created_at, updated_at, catalog_item_id, \
         document_id, project_id, kind, title, added_by) SELECT $1, now, now, $2, $3, $4, $5, $6, $7 \
         FROM clock_timestamp() now ON CONFLICT (catalog_item_id, document_id) DO NOTHING",
    )
    .bind(new_id())
    .bind(item)
    .bind(&new.document)
    .bind(&project)
    .bind(&new.kind)
    .bind(&title)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: ItemAttachmentResponse = sqlx::query_as(concat!(
        "SELECT ",
        item_attachment_response!(),
        "FROM oe_supplier_catalogs_item_attachment t WHERE t.catalog_item_id = $1 AND t.document_id = $2"
    ))
    .bind(item)
    .bind(&new.document)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply, Vec::new()))
}

pub async fn delete_item_attachment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (item, attachment) = (ctx.id("item_id")?, ctx.id("attachment_id")?);
    let project: Option<String> = sqlx::query_scalar(
        "SELECT project_id FROM oe_supplier_catalogs_item_attachment WHERE id = $1 AND catalog_item_id = $2 FOR UPDATE",
    )
    .bind(attachment)
    .bind(item)
    .fetch_optional(change.db())
    .await?;
    let project = project.ok_or(TRANSLATED)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_supplier_catalogs_item_attachment WHERE id = $1")
        .bind(attachment)
        .execute(change.db())
        .await?;
    Ok(answer(change, Reply::nothing(), Vec::new()))
}

// ── Warehouses ─────────────────────────────────────────────────────────────

pub struct WarehouseChange(Vec<(&'static str, Option<String>)>);

impl Input for WarehouseChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        if let Some(name) = kept(fields.get("name", stripped(1, 255))?)? {
            texts.push(("name", Some(name)));
        }
        for (column, most) in [("address", 1000), ("manager_user_id", 36)] {
            if let Some(value) = fields.get(column, stripped(0, most))?.sent() {
                texts.push((column, value));
            }
        }
        Ok(Self(texts))
    }
}

pub async fn update_warehouse(
    ctx: Ctx,
    user: Principal,
    sent: WarehouseChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let warehouse = ctx.id("warehouse_id")?;
    let project: Option<Option<String>> =
        sqlx::query_scalar("SELECT project_id FROM oe_supplier_catalogs_warehouse WHERE id = $1 FOR UPDATE")
            .bind(warehouse)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(|| refusal(StatusCode::NOT_FOUND, "Warehouse not found"))?;
    if let Some(project) = &project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let mut update = Update::new("oe_supplier_catalogs_warehouse");
    for (column, value) in sent.0 {
        update.put(column, value, "");
    }
    update.run(warehouse, change.db()).await?;
    let row: WarehouseResponse = sqlx::query_as(concat!(
        "SELECT ",
        warehouse_response!(),
        "FROM oe_supplier_catalogs_warehouse t WHERE t.id = $1"
    ))
    .bind(warehouse)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(answer(change, reply, Vec::new()))
}

// ── Requisitions ───────────────────────────────────────────────────────────

#[derive(FromRow, Serialize)]
struct Line {
    id: Id,
    pr_id: Id,
    catalog_item_id: Option<Id>,
    description: String,
    quantity: Money,
    unit_of_measure: String,
    estimated_unit_price: Money,
    estimated_total: Money,
    gross_unit_price: Option<Money>,
    discount_source: Option<String>,
}

#[derive(FromRow, Serialize)]
struct Requisition {
    id: Id,
    number: String,
    project_id: Id,
    requested_by: Option<String>,
    requested_at: Option<String>,
    needed_by: Option<String>,
    status: String,
    total_estimate: Money,
    currency: String,
    notes: Option<String>,
    approval_chain_json: Stored<Vec<Value>>,
    #[sqlx(skip)]
    lines: Vec<Line>,
}

/// The requisition of the path with its lines, locked, once the caller may see its project.
async fn requisition(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Requisition, Stop> {
    let id = ctx.id("pr_id")?;
    let found: Option<Requisition> = sqlx::query_as(
        "SELECT id, number, project_id, requested_by, requested_at, needed_by, status, total_estimate, currency, \
         notes, approval_chain_json::text AS approval_chain_json FROM oe_supplier_catalogs_pr WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let mut found = found.ok_or(TRANSLATED)?;
    projects::check(&ctx.pool, &found.project_id.0, user, Rule::Shared).await?;
    found.lines = sqlx::query_as(
        "SELECT id, pr_id, catalog_item_id, description, quantity, unit_of_measure, estimated_unit_price, \
         estimated_total, gross_unit_price, discount_source FROM oe_supplier_catalogs_pr_line WHERE pr_id = $1 \
         ORDER BY ctid",
    )
    .bind(id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    Ok(found)
}

async fn set_status(found: &mut Requisition, status: &str, change: &mut Change) -> Result<(), Stop> {
    sqlx::query("UPDATE oe_supplier_catalogs_pr SET status = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(status)
        .bind(&found.id.0)
        .execute(change.db())
        .await?;
    found.status = status.to_owned();
    Ok(())
}

pub async fn submit_pr(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut found = requisition(&ctx, &user, &mut change).await?;
    if found.status != "draft" {
        let detail = format!("Cannot submit PR in status '{}'", found.status);
        return Err(refusal(StatusCode::BAD_REQUEST, detail));
    }
    let next = if found.approval_chain_json.0.is_empty() { "submitted" } else { "approval_pending" };
    set_status(&mut found, next, &mut change).await?;
    let data = json!({"pr_id": found.id.0, "number": found.number, "project_id": found.project_id.0,
        "actor_id": user.id, "approval_chain": found.approval_chain_json.0});
    let events = vec![event("supplier_catalogs.pr.submitted", format!("pr:{}", found.id.0), data)];
    let reply = Reply::json(&found)?;
    Ok(answer(change, reply, events))
}

pub async fn reject_pr(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut found = requisition(&ctx, &user, &mut change).await?;
    if !matches!(found.status.as_str(), "approval_pending" | "submitted" | "draft") {
        let detail = format!("Cannot reject PR in status '{}'", found.status);
        return Err(refusal(StatusCode::BAD_REQUEST, detail));
    }
    let next_approver = found.approval_chain_json.0.first();
    if found.status == "approval_pending" && next_approver.is_some_and(|next| next.as_str() != Some(user.id.as_str())) {
        let detail = "Only the next designated approver in this requisition's approval chain may reject it.";
        return Err(refusal(StatusCode::FORBIDDEN, detail));
    }
    set_status(&mut found, "rejected", &mut change).await?;
    let data = json!({"pr_id": found.id.0, "approver_id": user.id, "reason": ctx.query("reason")});
    let events = vec![event("supplier_catalogs.pr.rejected", format!("pr:{}", found.id.0), data)];
    let reply = Reply::json(&found)?;
    Ok(answer(change, reply, events))
}
