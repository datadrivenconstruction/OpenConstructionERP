//! Categories, price lists, discount agreements, warehouses, invoices and tolerance profiles.
//! Whatever changes what a price list costs stores the net prices again. Refusals are Python's.

use std::collections::HashSet;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    bill::minor_units,
    body::{amount, day, decimal, flag, id, list, stripped, text, whole},
    new_id,
    num::Num,
    projects,
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{
    AGREEMENTS, Agreement, Entry, PARENTS, Terms,
    generated::{ItemCategoryResponse, TolerianceProfileResponse, item_category_response, toleriance_profile_response},
    records::{PriceListResponse, WarehouseResponse, price_list_response, warehouse_response},
    shown, today,
};

const MISSING: Stop = Stop::Forward("Python words this refusal");
const WRITE: &str = "supplier_catalogs.catalog.write";
const DISCOUNT: &str = "supplier_catalogs.discount.manage";
const ADMIN: &str = "supplier_catalogs.vendor.admin";

pub(crate) fn routes(module: Module) -> Module {
    let checked = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the record names",
    };
    module
        .write_body(
            "create_category",
            Method::POST,
            "/api/v1/supplier-catalogs/categories",
            Access::Permission(WRITE),
            State::On,
            create_category,
        )
        .write_body(
            "create_price_list",
            Method::POST,
            "/api/v1/supplier-catalogs/price-lists/{vendor_id}",
            Access::NoProject { permission: Some(WRITE), reason: "price lists and terms belong to no project" },
            State::On,
            create_price_list,
        )
        .write_body(
            "create_vendor_discount",
            Method::POST,
            "/api/v1/supplier-catalogs/vendors/{vendor_id}/discounts",
            Access::NoProject { permission: Some(DISCOUNT), reason: "price lists and terms belong to no project" },
            State::On,
            create_vendor_discount,
        )
        .write_body(
            "update_vendor_discount",
            Method::PATCH,
            "/api/v1/supplier-catalogs/discounts/{agreement_id}",
            Access::NoProject { permission: Some(DISCOUNT), reason: "price lists and terms belong to no project" },
            State::On,
            update_vendor_discount,
        )
        .write(
            "delete_vendor_discount",
            Method::DELETE,
            "/api/v1/supplier-catalogs/discounts/{agreement_id}",
            Access::NoProject { permission: Some(DISCOUNT), reason: "price lists and terms belong to no project" },
            State::On,
            delete_vendor_discount,
        )
        .write_body(
            "create_warehouse",
            Method::POST,
            "/api/v1/supplier-catalogs/warehouses",
            checked("supplier_catalogs.warehouse.write"),
            State::On,
            create_warehouse,
        )
        .write_body(
            "create_invoice",
            Method::POST,
            "/api/v1/supplier-catalogs/invoices",
            checked("supplier_catalogs.invoice.match"),
            State::On,
            create_invoice,
        )
        .write_body(
            "create_tolerance_profile",
            Method::POST,
            "/api/v1/supplier-catalogs/tolerance-profiles",
            Access::Permission(ADMIN),
            State::On,
            create_tolerance_profile,
        )
        .write_body(
            "update_tolerance_profile",
            Method::PATCH,
            "/api/v1/supplier-catalogs/tolerance-profiles/{profile_id}",
            Access::NoProject { permission: Some(ADMIN), reason: "price lists and terms belong to no project" },
            State::On,
            update_tolerance_profile,
        )
        .write(
            "delete_tolerance_profile",
            Method::DELETE,
            "/api/v1/supplier-catalogs/tolerance-profiles/{profile_id}",
            Access::NoProject { permission: Some(ADMIN), reason: "price lists and terms belong to no project" },
            State::On,
            delete_tolerance_profile,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python records no activity for the catalogue"),
        Events::Silent("and publishes no event"),
    )
}

async fn exists(change: &mut Change, query: &'static str, value: &str) -> Result<bool, Stop> {
    let found: Option<i32> = sqlx::query_scalar(query).bind(value).fetch_optional(change.db()).await?;
    Ok(found.is_some())
}

/// A number from nought with at most `whole` digits before the point, in a spelling that Python
/// answers as sent. Every other spelling is left to Python.
fn plain(value: &Value, whole: usize, places: usize) -> Option<String> {
    let sent = match value {
        Value::String(sent) => sent.clone(),
        Value::Number(number) => number.as_u64()?.to_string(),
        _ => return None,
    };
    let (before, after) = sent.split_once('.').unwrap_or((&sent, "0"));
    let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let good = digits(before)
        && digits(after)
        && after.len() <= places
        && before.len() <= whole
        && (before == "0" || !before.starts_with('0'));
    good.then_some(sent)
}

fn percent(value: &Value) -> Option<String> {
    plain(value, 3, 4).filter(|sent| sent.parse::<f64>().is_ok_and(|n| n <= 100.0))
}

fn price(value: &Value) -> Option<String> {
    plain(value, 14, 4)
}

fn date(value: &Value) -> Option<String> {
    day(value).map(|day| day.to_string())
}

/// `finite_decimal` with `ge=0`: the bound sees the rounded number.
fn counted(value: &Value, digits: u32, places: u32) -> Option<Num> {
    amount(value).filter(|n| !n.is_negative()).and_then(|_| decimal(digits, places)(value)).filter(|n| !n.is_negative())
}

// ── Categories ───────────────────────────────────────────────────────────────

pub(crate) struct NewCategory {
    code: String,
    name: String,
    parent_id: Option<String>,
    level: i64,
    classification_ref: Option<String>,
}

impl Input for NewCategory {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(1, 64))?.required()?,
            name: fields.get("name", text(1, 255))?.required()?,
            parent_id: fields.get("parent_id", id)?.optional(),
            level: fields.get("level", whole(0, 10))?.or(0)?,
            classification_ref: fields.get("classification_ref", text(0, 64))?.optional(),
        })
    }
}

async fn create_category(_: Ctx, _: Principal, new: NewCategory, mut change: Change) -> Result<Written, Stop> {
    if exists(&mut change, "SELECT 1 FROM oe_supplier_catalogs_item_category WHERE code = $1", &new.code).await? {
        return Err(MISSING);
    }
    if let Some(parent) = &new.parent_id
        && !exists(&mut change, "SELECT 1 FROM oe_supplier_catalogs_item_category WHERE id = $1", parent).await?
    {
        return Err(MISSING);
    }
    let category_id = new_id();
    sqlx::query(
        "INSERT INTO oe_supplier_catalogs_item_category (id, code, name, parent_id, level, classification_ref, \
         created_at, updated_at) SELECT $1, $2, $3, $4, $5::int8::int4, $6, t, t FROM clock_timestamp() t",
    )
    .bind(&category_id)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.parent_id)
    .bind(new.level)
    .bind(&new.classification_ref)
    .execute(change.db())
    .await?;
    let row: ItemCategoryResponse = sqlx::query_as(concat!(
        "SELECT ",
        item_category_response!(),
        "FROM oe_supplier_catalogs_item_category t WHERE t.id = $1"
    ))
    .bind(&category_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

// ── Net prices ───────────────────────────────────────────────────────────────

#[derive(FromRow)]
struct Listed {
    #[sqlx(flatten)]
    entry: Entry,
    list_id: String,
}

const LISTED: &str = concat!(
    "SELECT ",
    entry!(),
    ", e.price_list_id::text AS list_id FROM oe_supplier_catalogs_catalog_entry e \
     JOIN oe_supplier_catalogs_catalog_item i ON i.id = e.catalog_item_id \
     JOIN oe_supplier_catalogs_price_list p ON p.id = e.price_list_id \
     WHERE p.vendor_id = $1 AND ($2::text IS NULL OR p.id = $2) FOR UPDATE OF e"
);

/// `recompute_net_prices`: the net, the discount and where it comes from, as of today.
async fn recompute(change: &mut Change, vendor: &str, price_list: Option<&str>) -> Result<(), Stop> {
    let agreements: Vec<Agreement> = sqlx::query_as(AGREEMENTS)
        .bind(std::slice::from_ref(&vendor.to_owned()))
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let parents: Vec<(String, Option<String>)> =
        sqlx::query_as(PARENTS).fetch_all(change.db()).await.map_err(failed)?;
    let terms = Terms::of(agreements, parents, today())?;
    let lines: Vec<Listed> =
        sqlx::query_as(LISTED).bind(vendor).bind(price_list).fetch_all(change.db()).await.map_err(failed)?;
    for line in lines {
        let price = terms.price(&line.entry, vendor, &line.list_id)?;
        let pct = shown(price.discount_pct)?;
        sqlx::query(
            "UPDATE oe_supplier_catalogs_catalog_entry SET net_price = $2::text::numeric, \
             discount_pct = $3::text::numeric, discount_source = $4, discount_agreement_id = $5, \
             updated_at = clock_timestamp() WHERE id = $1 AND \
             (net_price, discount_pct, discount_source, discount_agreement_id) IS DISTINCT FROM \
             ($2::text::numeric, $3::text::numeric, $4, $5)",
        )
        .bind(&line.entry.entry_id.0)
        .bind(price.net.to_string())
        .bind(pct.map(|pct| pct.to_string()))
        .bind(price.source)
        .bind(price.agreement)
        .execute(change.db())
        .await?;
    }
    Ok(())
}

// ── Price lists ──────────────────────────────────────────────────────────────

struct NewEntry {
    catalog_item_id: String,
    vendor_sku: Option<String>,
    unit_price: Num,
    min_order_qty: Num,
    lead_time_days: i64,
    notes: Option<String>,
}

fn entry(value: &Value) -> Option<NewEntry> {
    let fields = Fields::of(value)?;
    let price = |value: &Value| counted(value, 18, 4);
    Some(NewEntry {
        catalog_item_id: fields.get("catalog_item_id", id).ok()?.required().ok()?,
        vendor_sku: fields.get("vendor_sku", text(0, 100)).ok()?.optional(),
        unit_price: fields.get("unit_price", price).ok()?.required().ok()?,
        min_order_qty: fields.get("min_order_qty", price).ok()?.or(Num::new(1, 0)).ok()?,
        lead_time_days: fields.get("lead_time_days", whole(0, i64::from(i32::MAX))).ok()?.or(7).ok()?,
        notes: fields.get("notes", text(0, 1000)).ok()?.optional(),
    })
}

/// A currency of a document: three letters in capitals, or blank.
fn currency(value: &Value) -> Option<String> {
    let code = py_strip(value.as_str()?).to_ascii_uppercase();
    (code.is_empty() || code.len() == 3 && code.bytes().all(|b| b.is_ascii_uppercase())).then_some(code)
}

pub(crate) struct NewPriceList {
    name: String,
    valid_from: Option<String>,
    valid_to: Option<String>,
    currency: Option<String>,
    entries: Vec<NewEntry>,
}

impl Input for NewPriceList {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            valid_from: fields.get("valid_from", date)?.optional(),
            valid_to: fields.get("valid_to", date)?.optional(),
            currency: fields.get("currency", currency)?.optional(),
            entries: fields.get("entries", list(0, 2000, entry))?.or(Vec::new())?,
        })
    }
}

async fn create_price_list(ctx: Ctx, user: Principal, new: NewPriceList, mut change: Change) -> Result<Written, Stop> {
    let vendor_id = ctx.id("vendor_id")?.to_owned();
    let vendor_currency: Option<String> =
        sqlx::query_scalar("SELECT currency FROM oe_supplier_catalogs_vendor WHERE id = $1")
            .bind(&vendor_id)
            .fetch_optional(change.db())
            .await?;
    let vendor_currency = vendor_currency.ok_or(MISSING)?;
    // Both are written as YYYY-MM-DD, which orders as text.
    if matches!((&new.valid_from, &new.valid_to), (Some(from), Some(to)) if to < from) {
        return Err(MISSING);
    }
    let wanted: HashSet<&str> = new.entries.iter().map(|e| e.catalog_item_id.as_str()).collect();
    if wanted.len() != new.entries.len() {
        return Err(MISSING);
    }
    if !wanted.is_empty() {
        let ids: Vec<&str> = wanted.iter().copied().collect();
        let known: i64 =
            sqlx::query_scalar("SELECT count(*) FROM oe_supplier_catalogs_catalog_item WHERE id = ANY($1)")
                .bind(ids)
                .fetch_one(change.db())
                .await?;
        if usize::try_from(known).ok() != Some(wanted.len()) {
            return Err(MISSING);
        }
    }
    let list_id = new_id();
    sqlx::query(
        "INSERT INTO oe_supplier_catalogs_price_list (id, vendor_id, name, valid_from, valid_to, currency, status, \
         uploaded_by, created_at, updated_at) SELECT $1, $2, $3, $4, $5, $6, 'active', $7, t, t \
         FROM clock_timestamp() t",
    )
    .bind(&list_id)
    .bind(&vendor_id)
    .bind(&new.name)
    .bind(&new.valid_from)
    .bind(&new.valid_to)
    .bind(new.currency.clone().unwrap_or(vendor_currency))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    for line in &new.entries {
        sqlx::query(
            "INSERT INTO oe_supplier_catalogs_catalog_entry (id, price_list_id, catalog_item_id, vendor_sku, \
             unit_price, min_order_qty, lead_time_days, notes, created_at, updated_at) \
             SELECT $1, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::int8::int4, $8, t, t \
             FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&list_id)
        .bind(&line.catalog_item_id)
        .bind(&line.vendor_sku)
        .bind(line.unit_price.to_string())
        .bind(line.min_order_qty.to_string())
        .bind(line.lead_time_days)
        .bind(&line.notes)
        .execute(change.db())
        .await?;
    }
    if !new.entries.is_empty() {
        recompute(&mut change, &vendor_id, Some(&list_id)).await?;
    }
    let row: PriceListResponse = sqlx::query_as(concat!(
        "SELECT ",
        price_list_response!(),
        "FROM oe_supplier_catalogs_price_list t WHERE t.id = $1"
    ))
    .bind(&list_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

// ── Discount agreements ──────────────────────────────────────────────────────

/// `DiscountAgreementResponse`, with the numbers as text so that a sent one can be answered as sent.
#[derive(Serialize, FromRow)]
struct AgreementOut {
    id: String,
    vendor_id: String,
    name: String,
    reference: Option<String>,
    price_list_id: Option<String>,
    category_id: Option<String>,
    catalog_item_id: Option<String>,
    discount_pct: Option<String>,
    fixed_net_price: Option<String>,
    valid_from: Option<String>,
    valid_to: Option<String>,
    active: bool,
    notes: Option<String>,
}

async fn agreement(change: &mut Change, agreement_id: &str) -> Result<AgreementOut, Stop> {
    let row: Option<AgreementOut> = sqlx::query_as(
        "SELECT id::text AS id, vendor_id::text AS vendor_id, name, reference, \
         price_list_id::text AS price_list_id, category_id::text AS category_id, \
         catalog_item_id::text AS catalog_item_id, discount_pct::text AS discount_pct, \
         fixed_net_price::text AS fixed_net_price, valid_from, valid_to, active, notes \
         FROM oe_supplier_catalogs_discount_agreement WHERE id = $1 FOR UPDATE",
    )
    .bind(agreement_id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    row.ok_or(MISSING)
}

/// The rules on the agreement as it would be stored, `_check_fixed_net` among them.
async fn check_agreement(change: &mut Change, row: &AgreementOut) -> Result<(), Stop> {
    if row.discount_pct.is_none() == row.fixed_net_price.is_none()
        || row.fixed_net_price.is_some() && row.catalog_item_id.is_none()
        || matches!((&row.valid_from, &row.valid_to), (Some(from), Some(to)) if !from.is_empty() && !to.is_empty() && to < from)
    {
        return Err(MISSING);
    }
    let (Some(net), Some(item)) = (&row.fixed_net_price, &row.catalog_item_id) else { return Ok(()) };
    let above: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_supplier_catalogs_catalog_entry e \
         JOIN oe_supplier_catalogs_price_list p ON p.id = e.price_list_id \
         WHERE e.catalog_item_id = $1 AND p.vendor_id = $2 AND ($3::text IS NULL OR p.id = $3) \
         AND e.unit_price < $4::text::numeric)",
    )
    .bind(item)
    .bind(&row.vendor_id)
    .bind(&row.price_list_id)
    .bind(net)
    .fetch_one(change.db())
    .await?;
    if above { Err(MISSING) } else { Ok(()) }
}

pub(crate) struct NewAgreement {
    name: String,
    reference: Option<String>,
    price_list_id: Option<String>,
    category_id: Option<String>,
    catalog_item_id: Option<String>,
    discount_pct: Option<String>,
    fixed_net_price: Option<String>,
    valid_from: Option<String>,
    valid_to: Option<String>,
    active: bool,
    notes: Option<String>,
}

impl Input for NewAgreement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            reference: fields.get("reference", stripped(0, 100))?.optional(),
            price_list_id: fields.get("price_list_id", id)?.optional(),
            category_id: fields.get("category_id", id)?.optional(),
            catalog_item_id: fields.get("catalog_item_id", id)?.optional(),
            discount_pct: fields.get("discount_pct", percent)?.optional(),
            fixed_net_price: fields.get("fixed_net_price", price)?.optional(),
            valid_from: fields.get("valid_from", date)?.optional(),
            valid_to: fields.get("valid_to", date)?.optional(),
            active: fields.get("active", flag)?.or(true)?,
            notes: fields.get("notes", stripped(0, 2000))?.optional(),
        })
    }
}

async fn create_vendor_discount(
    ctx: Ctx,
    _: Principal,
    new: NewAgreement,
    mut change: Change,
) -> Result<Written, Stop> {
    let vendor_id = ctx.id("vendor_id")?.to_owned();
    let row = AgreementOut {
        id: new_id(),
        vendor_id,
        name: new.name,
        reference: new.reference,
        price_list_id: new.price_list_id,
        category_id: new.category_id,
        catalog_item_id: new.catalog_item_id,
        discount_pct: new.discount_pct,
        fixed_net_price: new.fixed_net_price,
        valid_from: new.valid_from,
        valid_to: new.valid_to,
        active: new.active,
        notes: new.notes,
    };
    if row.category_id.is_some() && row.catalog_item_id.is_some() {
        return Err(MISSING);
    }
    if !exists(&mut change, "SELECT 1 FROM oe_supplier_catalogs_vendor WHERE id = $1", &row.vendor_id).await? {
        return Err(MISSING);
    }
    if let Some(price_list) = &row.price_list_id {
        let of: Option<String> =
            sqlx::query_scalar("SELECT vendor_id::text FROM oe_supplier_catalogs_price_list WHERE id = $1")
                .bind(price_list)
                .fetch_optional(change.db())
                .await?;
        if of.as_deref() != Some(row.vendor_id.as_str()) {
            return Err(MISSING);
        }
    }
    if let Some(category) = &row.category_id
        && !exists(&mut change, "SELECT 1 FROM oe_supplier_catalogs_item_category WHERE id = $1", category).await?
    {
        return Err(MISSING);
    }
    if let Some(item) = &row.catalog_item_id
        && !exists(&mut change, "SELECT 1 FROM oe_supplier_catalogs_catalog_item WHERE id = $1", item).await?
    {
        return Err(MISSING);
    }
    check_agreement(&mut change, &row).await?;
    sqlx::query(
        "INSERT INTO oe_supplier_catalogs_discount_agreement (id, vendor_id, price_list_id, category_id, \
         catalog_item_id, name, reference, discount_pct, fixed_net_price, valid_from, valid_to, active, notes, \
         created_at, updated_at) SELECT $1, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9::text::numeric, $10, \
         $11, $12, $13, t, t FROM clock_timestamp() t",
    )
    .bind(&row.id)
    .bind(&row.vendor_id)
    .bind(&row.price_list_id)
    .bind(&row.category_id)
    .bind(&row.catalog_item_id)
    .bind(&row.name)
    .bind(&row.reference)
    .bind(&row.discount_pct)
    .bind(&row.fixed_net_price)
    .bind(&row.valid_from)
    .bind(&row.valid_to)
    .bind(row.active)
    .bind(&row.notes)
    .execute(change.db())
    .await?;
    recompute(&mut change, &row.vendor_id, None).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

/// `DiscountAgreementUpdate`: the outer option is "was it sent".
pub(crate) struct AgreementChange {
    name: Option<String>,
    reference: Option<Option<String>>,
    discount_pct: Option<Option<String>>,
    fixed_net_price: Option<Option<String>>,
    valid_from: Option<Option<String>>,
    valid_to: Option<Option<String>>,
    active: Option<bool>,
    notes: Option<Option<String>>,
}

/// A column that takes no null: an explicit one is refused.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(MISSING),
        sent => Ok(sent.flatten()),
    }
}

impl Input for AgreementChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: kept(fields.get("name", stripped(1, 255))?.sent())?,
            reference: fields.get("reference", stripped(0, 100))?.sent(),
            discount_pct: fields.get("discount_pct", percent)?.sent(),
            fixed_net_price: fields.get("fixed_net_price", price)?.sent(),
            valid_from: fields.get("valid_from", date)?.sent(),
            valid_to: fields.get("valid_to", date)?.sent(),
            active: kept(fields.get("active", flag)?.sent())?,
            notes: fields.get("notes", stripped(0, 2000))?.sent(),
        })
    }
}

async fn update_vendor_discount(
    ctx: Ctx,
    _: Principal,
    new: AgreementChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let agreement_id = ctx.id("agreement_id")?.to_owned();
    let mut row = agreement(&mut change, &agreement_id).await?;
    if let Some(name) = new.name {
        row.name = name;
    }
    if let Some(active) = new.active {
        row.active = active;
    }
    if let Some(reference) = new.reference {
        row.reference = reference;
    }
    if let Some(pct) = new.discount_pct {
        row.discount_pct = pct;
    }
    if let Some(net) = new.fixed_net_price {
        row.fixed_net_price = net;
    }
    if let Some(from) = new.valid_from {
        row.valid_from = from;
    }
    if let Some(to) = new.valid_to {
        row.valid_to = to;
    }
    if let Some(notes) = new.notes {
        row.notes = notes;
    }
    check_agreement(&mut change, &row).await?;
    // A value equal to the stored one writes nothing.
    sqlx::query(
        "UPDATE oe_supplier_catalogs_discount_agreement SET name = $2, reference = $3, \
         discount_pct = $4::text::numeric, fixed_net_price = $5::text::numeric, valid_from = $6, valid_to = $7, \
         active = $8, notes = $9, updated_at = clock_timestamp() WHERE id = $1 AND \
         (name, reference, discount_pct, fixed_net_price, valid_from, valid_to, active, notes) IS DISTINCT FROM \
         ($2, $3, $4::text::numeric, $5::text::numeric, $6, $7, $8, $9)",
    )
    .bind(&agreement_id)
    .bind(&row.name)
    .bind(&row.reference)
    .bind(&row.discount_pct)
    .bind(&row.fixed_net_price)
    .bind(&row.valid_from)
    .bind(&row.valid_to)
    .bind(row.active)
    .bind(&row.notes)
    .execute(change.db())
    .await?;
    recompute(&mut change, &row.vendor_id, None).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn delete_vendor_discount(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let agreement_id = ctx.id("agreement_id")?.to_owned();
    let row = agreement(&mut change, &agreement_id).await?;
    sqlx::query("DELETE FROM oe_supplier_catalogs_discount_agreement WHERE id = $1")
        .bind(&agreement_id)
        .execute(change.db())
        .await?;
    recompute(&mut change, &row.vendor_id, None).await?;
    Ok(done(change, Reply::nothing()))
}

// ── Warehouses ───────────────────────────────────────────────────────────────

/// `verify_project_access`, when the record names a project.
async fn reach(ctx: &Ctx, user: &Principal, project: Option<&str>) -> Result<(), Stop> {
    let Some(project) = project else { return Ok(()) };
    projects::check(&ctx.pool, project, user, Rule::Shared).await.map_err(|_| MISSING)
}

pub(crate) struct NewWarehouse {
    code: String,
    name: String,
    project_id: Option<String>,
    address: Option<String>,
    manager_user_id: Option<String>,
}

impl Input for NewWarehouse {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(1, 50))?.required()?,
            name: fields.get("name", text(1, 255))?.required()?,
            project_id: fields.get("project_id", id)?.optional(),
            address: fields.get("address", text(0, 1000))?.optional(),
            manager_user_id: fields.get("manager_user_id", text(0, 36))?.optional(),
        })
    }
}

async fn create_warehouse(ctx: Ctx, user: Principal, new: NewWarehouse, mut change: Change) -> Result<Written, Stop> {
    reach(&ctx, &user, new.project_id.as_deref()).await?;
    if exists(&mut change, "SELECT 1 FROM oe_supplier_catalogs_warehouse WHERE code = $1", &new.code).await? {
        return Err(MISSING);
    }
    let warehouse_id = new_id();
    sqlx::query(
        "INSERT INTO oe_supplier_catalogs_warehouse (id, code, name, project_id, address, manager_user_id, status, \
         created_at, updated_at) SELECT $1, $2, $3, $4, $5, $6, 'active', t, t FROM clock_timestamp() t",
    )
    .bind(&warehouse_id)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.project_id)
    .bind(&new.address)
    .bind(&new.manager_user_id)
    .execute(change.db())
    .await?;
    let row: WarehouseResponse = sqlx::query_as(concat!(
        "SELECT ",
        warehouse_response!(),
        "FROM oe_supplier_catalogs_warehouse t WHERE t.id = $1"
    ))
    .bind(&warehouse_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

// ── Vendor invoices ──────────────────────────────────────────────────────────

pub(crate) struct NewInvoice {
    number: String,
    vendor_id: String,
    po_id: Option<String>,
    invoice_date: Option<String>,
    due_date: Option<String>,
    currency: Option<String>,
    subtotal: Num,
    tax: Num,
}

impl Input for NewInvoice {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let money = |value: &Value| counted(value, 18, 2);
        Ok(Self {
            number: fields.get("number", text(1, 100))?.required()?,
            vendor_id: fields.get("vendor_id", id)?.required()?,
            po_id: fields.get("po_id", id)?.optional(),
            invoice_date: fields.get("invoice_date", text(0, 40))?.optional(),
            due_date: fields.get("due_date", text(0, 40))?.optional(),
            currency: fields.get("currency", currency)?.optional(),
            subtotal: fields.get("subtotal", money)?.required()?,
            tax: fields.get("tax", money)?.or(Num::new(0, 0))?,
        })
    }
}

#[derive(Serialize, FromRow)]
struct InvoiceOut {
    id: String,
    number: String,
    vendor_id: String,
    po_id: Option<String>,
    invoice_date: Option<String>,
    due_date: Option<String>,
    currency: String,
    subtotal: String,
    tax: String,
    total: String,
    status: String,
    three_way_match_status: String,
    exception_reason: Option<String>,
}

async fn create_invoice(ctx: Ctx, user: Principal, new: NewInvoice, mut change: Change) -> Result<Written, Stop> {
    let vendor_currency: Option<String> =
        sqlx::query_scalar("SELECT currency FROM oe_supplier_catalogs_vendor WHERE id = $1")
            .bind(&new.vendor_id)
            .fetch_optional(change.db())
            .await?;
    let vendor_currency = vendor_currency.ok_or(MISSING)?;
    let mut order_currency = None;
    if let Some(po_id) = &new.po_id {
        let order: Option<(Option<String>, Option<String>)> =
            sqlx::query_as("SELECT project_id::text, currency FROM oe_supplier_catalogs_po WHERE id = $1")
                .bind(po_id)
                .fetch_optional(change.db())
                .await?;
        let (project, currency) = order.ok_or(MISSING)?;
        reach(&ctx, &user, project.as_deref()).await?;
        order_currency = currency.filter(|code| !code.is_empty());
    }
    let currency = new.currency.clone().unwrap_or_else(|| order_currency.unwrap_or(vendor_currency));
    // The columns hold two decimals, so a currency with three is kept at two.
    let places = minor_units(&currency).min(2);
    let subtotal = new.subtotal.round(places)?;
    let tax = new.tax.round(places)?;
    let invoice_id = new_id();
    sqlx::query(
        "INSERT INTO oe_supplier_catalogs_invoice (id, number, vendor_id, po_id, invoice_date, due_date, currency, \
         subtotal, tax, total, status, three_way_match_status, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9::text::numeric, $10::text::numeric, 'received', \
         'pending', t, t FROM clock_timestamp() t",
    )
    .bind(&invoice_id)
    .bind(&new.number)
    .bind(&new.vendor_id)
    .bind(&new.po_id)
    .bind(&new.invoice_date)
    .bind(&new.due_date)
    .bind(&currency)
    .bind(subtotal.to_string())
    .bind(tax.to_string())
    .bind(subtotal.plus(tax)?.to_string())
    .execute(change.db())
    .await?;
    let row: InvoiceOut = sqlx::query_as(
        "SELECT id::text AS id, number, vendor_id::text AS vendor_id, po_id::text AS po_id, invoice_date, due_date, \
         currency, subtotal::text AS subtotal, tax::text AS tax, total::text AS total, status, \
         three_way_match_status, exception_reason FROM oe_supplier_catalogs_invoice WHERE id = $1",
    )
    .bind(&invoice_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

// ── Tolerance profiles ───────────────────────────────────────────────────────

/// `normalise_floor_currency`: the code in capitals, none when blank.
fn label(code: Option<&str>) -> Result<Option<String>, Stop> {
    let code = py_strip(code.unwrap_or_default());
    if !code.is_ascii() {
        return Err(MISSING);
    }
    Ok((!code.is_empty()).then(|| code.to_ascii_uppercase()))
}

const DEMOTE: &str = "UPDATE oe_supplier_catalogs_tolerance_profile SET is_default = false, \
    updated_at = clock_timestamp() WHERE is_default AND id <> $1";
const PROFILE: &str =
    concat!("SELECT ", toleriance_profile_response!(), "FROM oe_supplier_catalogs_tolerance_profile t WHERE t.id = $1");

async fn profile(change: &mut Change, profile_id: &str) -> Result<TolerianceProfileResponse, Stop> {
    let row: Option<TolerianceProfileResponse> =
        sqlx::query_as(PROFILE).bind(profile_id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(MISSING)
}

pub(crate) struct NewProfile {
    name: String,
    description: Option<String>,
    price_tolerance_pct: String,
    price_tolerance_abs: String,
    currency: Option<String>,
    qty_tolerance_pct: String,
    period_tolerance_days: i64,
    require_gr: bool,
    is_default: bool,
}

impl Input for NewProfile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 64))?.required()?,
            description: fields.get("description", text(0, 1000))?.optional(),
            price_tolerance_pct: fields.get("price_tolerance_pct", percent)?.or("2.0".to_owned())?,
            price_tolerance_abs: fields.get("price_tolerance_abs", price)?.or("0".to_owned())?,
            currency: fields.get("currency", text(3, 3))?.optional(),
            qty_tolerance_pct: fields.get("qty_tolerance_pct", percent)?.or("0".to_owned())?,
            period_tolerance_days: fields.get("period_tolerance_days", whole(0, 365))?.or(7)?,
            require_gr: fields.get("require_gr", flag)?.or(true)?,
            is_default: fields.get("is_default", flag)?.or(false)?,
        })
    }
}

/// Whether a floor is a sum of money, which then needs its currency.
fn is_sum(floor: &str) -> bool {
    floor.bytes().any(|b| (b'1'..=b'9').contains(&b))
}

async fn create_tolerance_profile(_: Ctx, _: Principal, new: NewProfile, mut change: Change) -> Result<Written, Stop> {
    let currency = label(new.currency.as_deref())?;
    if is_sum(&new.price_tolerance_abs) && currency.is_none() {
        return Err(MISSING);
    }
    let taken = "SELECT 1 FROM oe_supplier_catalogs_tolerance_profile WHERE name = $1";
    if exists(&mut change, taken, &new.name).await? {
        return Err(MISSING);
    }
    let profile_id = new_id();
    if new.is_default {
        sqlx::query(DEMOTE).bind(&profile_id).execute(change.db()).await?;
    }
    sqlx::query(
        "INSERT INTO oe_supplier_catalogs_tolerance_profile (id, name, description, price_tolerance_pct, \
         price_tolerance_abs, currency, qty_tolerance_pct, period_tolerance_days, require_gr, is_default, \
         created_at, updated_at) SELECT $1, $2, $3, $4::text::numeric, $5::text::numeric, $6, \
         $7::text::numeric, $8::int8::int4, $9, $10, t, t FROM clock_timestamp() t",
    )
    .bind(&profile_id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.price_tolerance_pct)
    .bind(&new.price_tolerance_abs)
    .bind(currency)
    .bind(&new.qty_tolerance_pct)
    .bind(new.period_tolerance_days)
    .bind(new.require_gr)
    .bind(new.is_default)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&profile(&mut change, &profile_id).await?)?.created();
    Ok(done(change, reply))
}

pub(crate) struct ProfileChange {
    name: Option<String>,
    description: Option<Option<String>>,
    price_tolerance_pct: Option<String>,
    price_tolerance_abs: Option<String>,
    currency: Option<Option<String>>,
    qty_tolerance_pct: Option<String>,
    period_tolerance_days: Option<i64>,
    require_gr: Option<bool>,
    is_default: Option<bool>,
}

impl Input for ProfileChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: kept(fields.get("name", text(1, 64))?.sent())?,
            description: fields.get("description", text(0, 1000))?.sent(),
            price_tolerance_pct: kept(fields.get("price_tolerance_pct", percent)?.sent())?,
            price_tolerance_abs: kept(fields.get("price_tolerance_abs", price)?.sent())?,
            currency: fields.get("currency", text(3, 3))?.sent(),
            qty_tolerance_pct: kept(fields.get("qty_tolerance_pct", percent)?.sent())?,
            period_tolerance_days: kept(fields.get("period_tolerance_days", whole(0, 365))?.sent())?,
            require_gr: kept(fields.get("require_gr", flag)?.sent())?,
            is_default: kept(fields.get("is_default", flag)?.sent())?,
        })
    }
}

/// Whether a vendor names this profile.
const HELD: &str = "SELECT 1 FROM oe_supplier_catalogs_vendor WHERE tolerance_profile_name = $1 LIMIT 1";

async fn update_tolerance_profile(
    ctx: Ctx,
    _: Principal,
    new: ProfileChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let profile_id = ctx.id("profile_id")?.to_owned();
    let held: Option<(String, String, Option<String>)> = sqlx::query_as(
        "SELECT name, price_tolerance_abs::text, currency FROM oe_supplier_catalogs_tolerance_profile \
         WHERE id = $1 FOR UPDATE",
    )
    .bind(&profile_id)
    .fetch_optional(change.db())
    .await?;
    let (name, floor, stored) = held.ok_or(MISSING)?;
    let sent_currency = new.currency.is_some();
    let resulting = match &new.currency {
        Some(sent) => label(sent.as_deref())?,
        None => label(stored.as_deref())?,
    };
    if is_sum(new.price_tolerance_abs.as_deref().unwrap_or(&floor)) && resulting.is_none() {
        return Err(MISSING);
    }
    if let Some(renamed) = new.name.as_ref().filter(|sent| **sent != name) {
        let taken = "SELECT 1 FROM oe_supplier_catalogs_tolerance_profile WHERE name = $1";
        if exists(&mut change, HELD, &name).await? || exists(&mut change, taken, renamed).await? {
            return Err(MISSING);
        }
    }
    if new.is_default == Some(true) {
        sqlx::query(DEMOTE).bind(&profile_id).execute(change.db()).await?;
    }
    let touched = json!([
        new.name.is_some(),
        new.description.is_some(),
        new.price_tolerance_pct.is_some(),
        new.price_tolerance_abs.is_some(),
        sent_currency,
        new.qty_tolerance_pct.is_some(),
        new.period_tolerance_days.is_some(),
        new.require_gr.is_some(),
        new.is_default.is_some()
    ]);
    if touched.as_array().is_some_and(|sent| sent.contains(&Value::Bool(true))) {
        sqlx::query(
            "UPDATE oe_supplier_catalogs_tolerance_profile SET name = COALESCE($2, name), \
             description = CASE WHEN $3 THEN $4 ELSE description END, \
             price_tolerance_pct = COALESCE($5::text::numeric, price_tolerance_pct), \
             price_tolerance_abs = COALESCE($6::text::numeric, price_tolerance_abs), \
             currency = CASE WHEN $7 THEN $8 ELSE currency END, \
             qty_tolerance_pct = COALESCE($9::text::numeric, qty_tolerance_pct), \
             period_tolerance_days = COALESCE($10::int8::int4, period_tolerance_days), \
             require_gr = COALESCE($11, require_gr), is_default = COALESCE($12, is_default), \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&profile_id)
        .bind(&new.name)
        .bind(new.description.is_some())
        .bind(new.description.clone().flatten())
        .bind(&new.price_tolerance_pct)
        .bind(&new.price_tolerance_abs)
        .bind(sent_currency)
        .bind(if sent_currency { resulting } else { None })
        .bind(&new.qty_tolerance_pct)
        .bind(new.period_tolerance_days)
        .bind(new.require_gr)
        .bind(new.is_default)
        .execute(change.db())
        .await?;
    }
    let mut row = serde_json::to_value(profile(&mut change, &profile_id).await?)
        .map_err(|_| Stop::Forward("an answer Python words"))?;
    // Python answers a number it has just been sent as it was sent.
    for (field, sent) in [
        ("price_tolerance_pct", &new.price_tolerance_pct),
        ("price_tolerance_abs", &new.price_tolerance_abs),
        ("qty_tolerance_pct", &new.qty_tolerance_pct),
    ] {
        if let Some(sent) = sent {
            row[field] = Value::from(sent.as_str());
        }
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn delete_tolerance_profile(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let profile_id = ctx.id("profile_id")?.to_owned();
    let held: Option<(String, bool)> =
        sqlx::query_as("SELECT name, is_default FROM oe_supplier_catalogs_tolerance_profile WHERE id = $1 FOR UPDATE")
            .bind(&profile_id)
            .fetch_optional(change.db())
            .await?;
    let (name, is_default) = held.ok_or(MISSING)?;
    if is_default || exists(&mut change, HELD, &name).await? {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_supplier_catalogs_tolerance_profile WHERE id = $1")
        .bind(&profile_id)
        .execute(change.db())
        .await?;
    Ok(done(change, Reply::nothing()))
}
