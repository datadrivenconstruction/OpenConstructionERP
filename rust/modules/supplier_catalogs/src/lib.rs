//! Supplier catalogues: vendors, catalogue items, price lists and what they cost after discounts,
//! warehouses and stock.
//!
//! Lists that Python cuts out of everything it has read are paged in SQL here. A net price is worked
//! out as in Python, to the same decimals.

use std::{cmp::Ordering, collections::HashMap};

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask,
    num::Num,
    projects,
    stored::{Id, failed},
    text::{day, py_strip},
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};
use time::{Date, OffsetDateTime};

mod checks;
mod events;
mod generated;
mod records;
mod write;

use generated::{
    CommodityCodeResponse, DiscountAgreementListResponse, DiscountAgreementResponse, ItemAttachmentListResponse,
    ItemAttachmentResponse, ItemCategoryResponse, KYCDocumentResponse, ListCommodityCodes, ListItemAttachments,
    ListVendorDiscounts, ListVendorScorecards, ListVendors, ScorecardResponse, TolerianceProfileResponse,
    VendorListResponse, VendorResponse, commodity_code_response, discount_agreement_response, item_attachment_response,
    item_category_response, kycdocument_response, scorecard_response, toleriance_profile_response, vendor_response,
};
use records::{
    CatalogItemResponse, PriceListResponse, StockBalanceResponse, WarehouseResponse, catalog_item_response,
    price_list_response, stock_balance_response, warehouse_response,
};

const CATALOG: Option<&str> = Some("supplier_catalogs.catalog.read");
const WAREHOUSE: &str = "supplier_catalogs.warehouse.read";

#[must_use]
pub fn module() -> Module {
    let catalog = Access::Permission("supplier_catalogs.catalog.read");
    let record = Access::NoProject { permission: CATALOG, reason: "the record belongs to no project" };
    let balances =
        Access::NoProject { permission: Some(WAREHOUSE), reason: "the handler checks the project of the warehouse" };
    let module = generated::declare(Module::new("supplier_catalogs"))
        .shipped("list_import_presets", "/api/v1/supplier-catalogs/price-list-import-presets", catalog)
        .get("list_catalog_items", "/api/v1/supplier-catalogs/catalog-items", catalog, State::On, list_catalog_items)
        .get(
            "price_comparison",
            "/api/v1/supplier-catalogs/catalog-items/{item_id}/price-comparison",
            record,
            State::On,
            price_comparison,
        )
        .get(
            "list_vendor_price_lists",
            "/api/v1/supplier-catalogs/vendors/{vendor_id}/price-lists",
            record,
            State::On,
            list_vendor_price_lists,
        )
        .get(
            "list_price_list_entries",
            "/api/v1/supplier-catalogs/price-lists/{price_list_id}/entries",
            record,
            State::On,
            list_price_list_entries,
        )
        .get(
            "validate_price_list",
            "/api/v1/supplier-catalogs/price-lists/{price_list_id}/validation",
            record,
            State::On,
            checks::validate_price_list,
        )
        .get(
            "list_warehouses",
            "/api/v1/supplier-catalogs/warehouses",
            Access::Permission(WAREHOUSE),
            State::On,
            list_warehouses,
        )
        .get(
            "list_warehouse_balances",
            "/api/v1/supplier-catalogs/warehouses/{warehouse_id}/balances",
            balances,
            State::On,
            list_warehouse_balances,
        );
    events::routes(write_more::routes(write::routes(module)))
}

/// The projects the user may open, archived ones included. `$1` is the user and `$2` whether they
/// are an administrator.
macro_rules! own_projects {
    () => {
        "(SELECT j.id FROM oe_projects_project j WHERE $2::bool OR j.owner_id = $1 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                      WHERE m.user_id = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))"
    };
}

const ITEM_EXISTS: &str = "SELECT EXISTS (SELECT 1 FROM oe_supplier_catalogs_catalog_item WHERE id = $1)";
const VENDOR_EXISTS: &str = "SELECT EXISTS (SELECT 1 FROM oe_supplier_catalogs_vendor WHERE id = $1)";

const ATTACHMENTS_COUNT: &str = concat!(
    "SELECT count(*) FROM oe_supplier_catalogs_item_attachment a WHERE a.catalog_item_id = $3 AND a.project_id IN ",
    own_projects!()
);
const ATTACHMENTS: &str = concat!(
    "SELECT ",
    item_attachment_response!(),
    "FROM oe_supplier_catalogs_item_attachment t WHERE t.catalog_item_id = $3 AND t.project_id IN ",
    own_projects!(),
    " ORDER BY t.created_at, t.ctid LIMIT $4 OFFSET $5"
);

const CATEGORIES: &str = concat!(
    "SELECT ",
    item_category_response!(),
    "FROM oe_supplier_catalogs_item_category t ORDER BY t.code LIMIT 2000"
);
const CODES: &str = concat!(
    "SELECT ",
    commodity_code_response!(),
    "FROM oe_supplier_catalogs_commodity_code t WHERE t.active AND ($1::text IS NULL OR t.scheme = $1) \
     AND ($2::text IS NULL OR t.parent_code = $2) AND ($3::bigint IS NULL OR t.level = $3) \
     AND ($4::text IS NULL OR lower(t.name) LIKE $5 OR t.code = $4) ORDER BY t.scheme, t.code LIMIT $6 OFFSET $7"
);
const PROFILES: &str =
    concat!("SELECT ", toleriance_profile_response!(), "FROM oe_supplier_catalogs_tolerance_profile t ORDER BY t.name");

macro_rules! vendors_of {
    () => {
        "FROM oe_supplier_catalogs_vendor t WHERE ($1::text IS NULL OR t.status = $1) \
         AND ($2::text IS NULL OR t.country_code = $2)"
    };
}
const VENDORS_COUNT: &str = concat!("SELECT count(*) ", vendors_of!());
const VENDORS: &str = concat!("SELECT ", vendor_response!(), vendors_of!(), " ORDER BY t.code LIMIT $3 OFFSET $4");
const VENDOR: &str = concat!("SELECT ", vendor_response!(), "FROM oe_supplier_catalogs_vendor t WHERE t.id = $1");

const DISCOUNTS_COUNT: &str = "SELECT count(*) FROM oe_supplier_catalogs_discount_agreement WHERE vendor_id = $1";
const DISCOUNTS: &str = concat!(
    "SELECT ",
    discount_agreement_response!(),
    "FROM oe_supplier_catalogs_discount_agreement t WHERE t.vendor_id = $1 \
     ORDER BY t.created_at, t.ctid LIMIT $2 OFFSET $3"
);
const KYC: &str = concat!(
    "SELECT ",
    kycdocument_response!(),
    "FROM oe_supplier_catalogs_kyc_document t WHERE t.vendor_id = $1 ORDER BY t.doc_type, t.expires_on DESC, t.ctid"
);
const SCORECARDS: &str = concat!(
    "SELECT ",
    scorecard_response!(),
    "FROM oe_supplier_catalogs_scorecard t WHERE t.vendor_id = $1 ORDER BY t.period_end DESC, t.ctid LIMIT $2"
);

macro_rules! items_of {
    () => {
        "FROM oe_supplier_catalogs_catalog_item t WHERE ($1::text IS NULL OR t.category_id = $1) \
         AND ($2::text IS NULL OR lower(t.name) LIKE $2 ESCAPE '\\' OR lower(t.sku) LIKE $2 ESCAPE '\\' \
              OR lower(COALESCE(t.mpn, '')) LIKE $2 ESCAPE '\\' \
              OR lower(COALESCE(t.manufacturer, '')) LIKE $2 ESCAPE '\\' \
              OR lower(COALESCE(t.gtin, '')) LIKE $2 ESCAPE '\\')"
    };
}
const ITEMS_COUNT: &str = concat!("SELECT count(*) ", items_of!());
const ITEMS: &str = concat!(
    "SELECT ",
    catalog_item_response!(),
    ", (SELECT count(*) FROM oe_supplier_catalogs_item_attachment a WHERE a.catalog_item_id = t.id) AS attachments ",
    items_of!(),
    " ORDER BY t.sku LIMIT $3 OFFSET $4"
);

const LISTS_COUNT: &str = "SELECT count(*) FROM oe_supplier_catalogs_price_list WHERE vendor_id = $1";
macro_rules! lists_with_entries {
    () => {
        concat!(
            "SELECT ",
            price_list_response!(),
            ", (SELECT count(*) FROM oe_supplier_catalogs_catalog_entry e WHERE e.price_list_id = t.id) AS entries \
             FROM oe_supplier_catalogs_price_list t "
        )
    };
}
const LISTS: &str =
    concat!(lists_with_entries!(), "WHERE t.vendor_id = $1 ORDER BY t.created_at DESC, t.ctid LIMIT $2 OFFSET $3");
const LIST: &str = concat!(lists_with_entries!(), "WHERE t.id = $1");

/// The columns of [`Entry`].
macro_rules! entry {
    () => {
        "e.id AS entry_id, e.catalog_item_id, e.vendor_sku, e.unit_price::text AS gross, e.min_order_qty, \
         e.lead_time_days, e.discount_pct::text AS own_pct, e.discount_source AS own_source, i.category_id "
    };
}
macro_rules! entries_of {
    () => {
        "FROM oe_supplier_catalogs_catalog_entry e \
         JOIN oe_supplier_catalogs_catalog_item i ON i.id = e.catalog_item_id WHERE e.price_list_id = $1 \
         AND ($2::text IS NULL OR i.sku ILIKE $2 OR i.name ILIKE $2 OR e.vendor_sku ILIKE $2 OR i.mpn ILIKE $2)"
    };
}
const ENTRIES_COUNT: &str = concat!("SELECT count(*) ", entries_of!());
const ENTRIES: &str = concat!(
    "SELECT ",
    entry!(),
    ", i.sku, i.name, i.unit_of_measure, i.mpn, i.gtin, i.product_url, \
     (SELECT count(*) FROM oe_supplier_catalogs_item_attachment a WHERE a.catalog_item_id = i.id) AS attachments ",
    entries_of!(),
    " ORDER BY i.sku LIMIT $3 OFFSET $4"
);
/// Every price of one item from an active list of an active vendor.
const OFFERS: &str = concat!(
    "SELECT ",
    entry!(),
    ", v.id AS vendor_id, v.code AS vendor_code, v.name AS vendor_name, v.rating, p.id AS price_list_id, \
     p.currency, p.valid_from, p.valid_to FROM oe_supplier_catalogs_catalog_entry e \
     JOIN oe_supplier_catalogs_price_list p ON p.id = e.price_list_id \
     JOIN oe_supplier_catalogs_vendor v ON v.id = p.vendor_id \
     JOIN oe_supplier_catalogs_catalog_item i ON i.id = e.catalog_item_id \
     WHERE e.catalog_item_id = $1 AND p.status = 'active' AND v.status = 'active' ORDER BY e.ctid"
);
/// The agreements of these vendors, the newest first: the first that fits wins.
const AGREEMENTS: &str = "SELECT id, vendor_id, price_list_id, category_id, catalog_item_id, \
    discount_pct::text AS pct, fixed_net_price::text AS fixed, valid_from, valid_to \
    FROM oe_supplier_catalogs_discount_agreement WHERE vendor_id = ANY($1) AND active \
    ORDER BY created_at DESC, id::text COLLATE \"C\" DESC";
const PARENTS: &str = "SELECT id, parent_id FROM oe_supplier_catalogs_item_category";

const WAREHOUSES: &str = concat!(
    "SELECT ",
    warehouse_response!(),
    "FROM oe_supplier_catalogs_warehouse t WHERE $2::bool OR t.project_id IS NULL OR t.project_id IN ",
    own_projects!(),
    " ORDER BY t.code LIMIT 1000"
);
const WAREHOUSE_PROJECT: &str = "SELECT project_id FROM oe_supplier_catalogs_warehouse WHERE id = $1";
const BALANCES: &str = concat!(
    "SELECT ",
    stock_balance_response!(),
    "FROM oe_supplier_catalogs_stock_balance t WHERE t.warehouse_id = $1 ORDER BY t.catalog_item_id, t.ctid"
);

async fn all<T>(ctx: &Ctx, sql: &'static str, of: &str) -> Result<Vec<T>, Stop>
where
    T: Send + Unpin + for<'r> FromRow<'r, PgRow>,
{
    sqlx::query_as(sql).bind(of).fetch_all(&ctx.pool).await.map_err(failed)
}

/// Stop for a record that is not there: Python words that answer.
async fn there(ctx: &Ctx, sql: &'static str, id: &str) -> Result<(), Stop> {
    let there: bool = sqlx::query_scalar(sql).bind(id).fetch_one(&ctx.pool).await?;
    if there { Ok(()) } else { Err(Stop::Forward("no such record, which Python says")) }
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn paging(ctx: &Ctx, default: i64, most: i64) -> Result<(i64, i64), Stop> {
    let limit = ask::whole(ctx, "limit", 1, most)?.unwrap_or(default);
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((limit, offset))
}

fn given(value: Option<&str>) -> Option<&str> {
    value.filter(|value| !value.is_empty())
}

async fn list_item_attachments(ctx: Ctx, user: Principal) -> Outcome {
    let item = ctx.id("item_id")?;
    let asked = ListItemAttachments::read(&ctx)?;
    there(&ctx, ITEM_EXISTS, item).await?;
    let total = sqlx::query_scalar(ATTACHMENTS_COUNT)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(item)
        .fetch_one(&ctx.pool)
        .await?;
    let items: Vec<ItemAttachmentResponse> = sqlx::query_as(ATTACHMENTS)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(item)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&ItemAttachmentListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

async fn list_categories(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<ItemCategoryResponse> = sqlx::query_as(CATEGORIES).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn list_commodity_codes(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListCommodityCodes::read(&ctx)?;
    let search = given(asked.search);
    let rows: Vec<CommodityCodeResponse> = sqlx::query_as(CODES)
        .bind(given(asked.scheme))
        .bind(asked.parent_code)
        .bind(asked.level)
        .bind(search)
        .bind(search.map(|text| format!("%{}%", text.to_lowercase())))
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn list_tolerance_profiles(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<TolerianceProfileResponse> = sqlx::query_as(PROFILES).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn list_vendors(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListVendors::read(&ctx)?;
    let (status, country) = (given(asked.status), given(asked.country_code));
    let total = sqlx::query_scalar(VENDORS_COUNT).bind(status).bind(country).fetch_one(&ctx.pool).await?;
    let items: Vec<VendorResponse> = sqlx::query_as(VENDORS)
        .bind(status)
        .bind(country)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&VendorListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

async fn get_vendor(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<VendorResponse> =
        sqlx::query_as(VENDOR).bind(ctx.id("vendor_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such record, which Python says"))?)
}

async fn list_vendor_discounts(ctx: Ctx, _: Principal) -> Outcome {
    let vendor = ctx.id("vendor_id")?;
    let asked = ListVendorDiscounts::read(&ctx)?;
    there(&ctx, VENDOR_EXISTS, vendor).await?;
    let total = sqlx::query_scalar(DISCOUNTS_COUNT).bind(vendor).fetch_one(&ctx.pool).await?;
    let items: Vec<DiscountAgreementResponse> = sqlx::query_as(DISCOUNTS)
        .bind(vendor)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&DiscountAgreementListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

async fn list_vendor_kyc(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&all::<KYCDocumentResponse>(&ctx, KYC, ctx.id("vendor_id")?).await?)
}

async fn list_vendor_scorecards(ctx: Ctx, _: Principal) -> Outcome {
    let vendor = ctx.id("vendor_id")?;
    let asked = ListVendorScorecards::read(&ctx)?;
    let rows: Vec<ScorecardResponse> =
        sqlx::query_as(SCORECARDS).bind(vendor).bind(asked.limit).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(FromRow)]
struct CountedItem {
    #[sqlx(flatten)]
    item: CatalogItemResponse,
    attachments: i64,
}

async fn list_catalog_items(ctx: Ctx, _: Principal) -> Outcome {
    let category = ask::id(&ctx, "category_id")?;
    let like = given(ask::text(&ctx, "search", 0, usize::MAX)?).map(|text| {
        let text = text.to_lowercase().replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_");
        format!("%{text}%")
    });
    let (limit, offset) = paging(&ctx, 50, 200)?;
    let total = sqlx::query_scalar(ITEMS_COUNT).bind(category).bind(&like).fetch_one(&ctx.pool).await?;
    let rows: Vec<CountedItem> = sqlx::query_as(ITEMS)
        .bind(category)
        .bind(&like)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items: Vec<CatalogItemResponse> =
        rows.into_iter().map(|row| CatalogItemResponse { attachment_count: row.attachments, ..row.item }).collect();
    Reply::json(&Page { items, total, offset, limit })
}

/// The day a stored text stands for. Anything that is clearly no date stands for none, as in
/// Python; another way to write a date is left to Python.
fn stored_day(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else { return Ok(None) };
    let head: String = text.chars().take(10).collect();
    match day(&head) {
        Some(day) => Ok(Some(day)),
        None if head.chars().take(4).all(|c| c.is_ascii_digit()) => Err(Stop::Forward("a date in another spelling")),
        None => Ok(None),
    }
}

fn today() -> Date {
    OffsetDateTime::now_utc().date()
}

/// Whether a list's last valid day lies before `on`.
fn expired(valid_to: Option<&str>, on: Date) -> Result<bool, Stop> {
    Ok(stored_day(valid_to)?.is_some_and(|last| last < on))
}

#[derive(FromRow)]
struct CountedList {
    #[sqlx(flatten)]
    list: PriceListResponse,
    entries: i64,
}

async fn list_vendor_price_lists(ctx: Ctx, _: Principal) -> Outcome {
    let vendor = ctx.id("vendor_id")?;
    let (limit, offset) = paging(&ctx, 200, 1000)?;
    there(&ctx, VENDOR_EXISTS, vendor).await?;
    let total = sqlx::query_scalar(LISTS_COUNT).bind(vendor).fetch_one(&ctx.pool).await?;
    let rows: Vec<CountedList> =
        sqlx::query_as(LISTS).bind(vendor).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    let on = today();
    let mut items = Vec::with_capacity(rows.len());
    for CountedList { mut list, entries } in rows {
        list.entry_count = entries;
        list.expired = expired(list.valid_to.as_deref(), on)?;
        items.push(list);
    }
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(FromRow)]
struct Entry {
    entry_id: Id,
    catalog_item_id: Id,
    vendor_sku: Option<String>,
    gross: String,
    min_order_qty: Money,
    lead_time_days: i32,
    own_pct: Option<String>,
    own_source: Option<String>,
    category_id: Option<String>,
}

#[derive(FromRow)]
struct Agreement {
    id: Id,
    vendor_id: String,
    price_list_id: Option<String>,
    category_id: Option<String>,
    catalog_item_id: Option<String>,
    pct: Option<String>,
    fixed: Option<String>,
    valid_from: Option<String>,
    valid_to: Option<String>,
}

/// The discounts in force on one day and the category tree they are looked up in.
struct Terms {
    agreements: Vec<Agreement>,
    parents: HashMap<String, Option<String>>,
}

struct Price {
    gross: Num,
    net: Num,
    discount_pct: Option<Num>,
    source: &'static str,
    agreement: Option<String>,
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("an amount Python reads its own way"))
}

fn less(gross: Num, pct: Num) -> Result<Num, Stop> {
    gross.times(Num::HUNDRED.minus(pct)?)?.over(Num::HUNDRED)?.round(4)
}

/// The agreement that wins among those that fit: one on this very list beats one on the whole
/// vendor, and the newest comes first.
fn pick<'a>(usable: &[&'a Agreement], list: &str, fits: impl Fn(&Agreement) -> bool) -> Option<&'a Agreement> {
    let fitting = || usable.iter().copied().filter(|a| fits(a));
    fitting().find(|a| a.price_list_id.as_deref() == Some(list)).or_else(|| fitting().next())
}

impl Terms {
    async fn read(ctx: &Ctx, vendors: &[String], on: Date) -> Result<Self, Stop> {
        let all: Vec<Agreement> =
            sqlx::query_as(AGREEMENTS).bind(vendors).fetch_all(&ctx.pool).await.map_err(failed)?;
        let parents: Vec<(String, Option<String>)> =
            sqlx::query_as(PARENTS).fetch_all(&ctx.pool).await.map_err(failed)?;
        Self::of(all, parents, on)
    }

    fn of(all: Vec<Agreement>, parents: Vec<(String, Option<String>)>, on: Date) -> Result<Self, Stop> {
        let mut agreements = Vec::with_capacity(all.len());
        for agreement in all {
            let start = stored_day(agreement.valid_from.as_deref())?;
            let end = stored_day(agreement.valid_to.as_deref())?;
            let in_force = start.is_none_or(|start| start <= on) && end.is_none_or(|end| on <= end);
            if in_force && (agreement.pct.is_some() || agreement.fixed.is_some()) {
                agreements.push(agreement);
            }
        }
        Ok(Self { agreements, parents: parents.into_iter().collect() })
    }

    /// The price of one entry: a fixed price of the item, else the percentage of the item, else of
    /// its nearest category, else of the vendor, else what the vendor's own file says.
    fn price(&self, entry: &Entry, vendor: &str, list: &str) -> Result<Price, Stop> {
        let gross = number(&entry.gross)?;
        let usable: Vec<&Agreement> = self
            .agreements
            .iter()
            .filter(|a| a.vendor_id == vendor && a.price_list_id.as_deref().is_none_or(|of| of == list))
            .collect();
        let item = entry.catalog_item_id.0.as_str();
        let of_item = |a: &Agreement| a.catalog_item_id.as_deref() == Some(item);

        if let Some(agreement) = pick(&usable, list, |a| of_item(a) && a.fixed.is_some()) {
            let net = number(agreement.fixed.as_deref().unwrap_or_default())?.round(4)?;
            let discount_pct = if gross.is_zero() {
                None
            } else {
                Some(gross.minus(net)?.over(gross)?.times(Num::HUNDRED)?.round(4)?)
            };
            return Ok(Price {
                gross,
                net,
                discount_pct,
                source: "item_fixed",
                agreement: Some(agreement.id.0.clone()),
            });
        }
        let mut chosen = pick(&usable, list, |a| of_item(a) && a.pct.is_some()).map(|a| (a, "item"));
        let mut seen: Vec<&str> = Vec::new();
        let mut category = entry.category_id.as_deref();
        while chosen.is_none() {
            let Some(of) = category.filter(|of| !seen.contains(of) && seen.len() < 32) else { break };
            seen.push(of);
            chosen = pick(&usable, list, |a| {
                a.catalog_item_id.is_none() && a.category_id.as_deref() == Some(of) && a.pct.is_some()
            })
            .map(|a| (a, "category"));
            category = self.parents.get(of).and_then(Option::as_deref);
        }
        let chosen = chosen.or_else(|| {
            pick(&usable, list, |a| a.catalog_item_id.is_none() && a.category_id.is_none() && a.pct.is_some())
                .map(|a| (a, "overall"))
        });
        if let Some((agreement, source)) = chosen {
            let pct = number(agreement.pct.as_deref().unwrap_or_default())?;
            return Ok(Price {
                gross,
                net: less(gross, pct)?,
                discount_pct: Some(pct),
                source,
                agreement: Some(agreement.id.0.clone()),
            });
        }
        match (&entry.own_pct, entry.own_source.as_deref()) {
            (Some(pct), Some("manual")) => {
                let pct = number(pct)?;
                Ok(Price { gross, net: less(gross, pct)?, discount_pct: Some(pct), source: "manual", agreement: None })
            }
            _ => Ok(Price { gross, net: gross, discount_pct: None, source: "none", agreement: None }),
        }
    }
}

/// Python refuses to answer with a percentage of a thousand or more.
fn shown(pct: Option<Num>) -> Result<Option<Num>, Stop> {
    match pct {
        Some(pct) if pct.abs().compare(Num::new(1000, 0))? != Ordering::Less => {
            Err(Stop::Forward("a percentage out of range"))
        }
        pct => Ok(pct),
    }
}

#[derive(FromRow)]
struct Line {
    #[sqlx(flatten)]
    entry: Entry,
    sku: String,
    name: String,
    unit_of_measure: String,
    mpn: Option<String>,
    gtin: Option<String>,
    product_url: Option<String>,
    attachments: i64,
}

#[derive(Serialize)]
struct EntryRow {
    entry_id: Id,
    catalog_item_id: Id,
    sku: String,
    name: String,
    unit_of_measure: String,
    vendor_sku: Option<String>,
    mpn: Option<String>,
    gtin: Option<String>,
    gross_price: Num,
    net_price: Num,
    discount_pct: Option<Num>,
    discount_source: &'static str,
    discount_agreement_id: Option<String>,
    min_order_qty: Money,
    lead_time_days: i32,
    product_url: Option<String>,
    attachment_count: i64,
}

#[derive(Serialize)]
struct Entries {
    price_list: PriceListResponse,
    items: Vec<EntryRow>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_price_list_entries(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("price_list_id")?;
    let search = given(ask::text(&ctx, "search", 0, 200)?);
    let like = search.map(|text| format!("%{}%", py_strip(text)));
    let (limit, offset) = paging(&ctx, 50, 200)?;
    let found: Option<CountedList> = sqlx::query_as(LIST).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut list = found.ok_or(Stop::Forward("no such record, which Python says"))?.list;
    let total = sqlx::query_scalar(ENTRIES_COUNT).bind(id).bind(&like).fetch_one(&ctx.pool).await?;
    let lines: Vec<Line> = sqlx::query_as(ENTRIES)
        .bind(id)
        .bind(&like)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let on = today();
    let vendor = list.vendor_id.0.clone();
    let terms = Terms::read(&ctx, std::slice::from_ref(&vendor), on).await?;
    let mut items = Vec::with_capacity(lines.len());
    for line in lines {
        let price = terms.price(&line.entry, &vendor, id)?;
        items.push(EntryRow {
            gross_price: price.gross,
            net_price: price.net,
            discount_pct: shown(price.discount_pct)?,
            discount_source: price.source,
            discount_agreement_id: price.agreement,
            entry_id: line.entry.entry_id,
            catalog_item_id: line.entry.catalog_item_id,
            sku: line.sku,
            name: line.name,
            unit_of_measure: line.unit_of_measure,
            vendor_sku: line.entry.vendor_sku,
            mpn: line.mpn,
            gtin: line.gtin,
            min_order_qty: line.entry.min_order_qty,
            lead_time_days: line.entry.lead_time_days,
            product_url: line.product_url,
            attachment_count: line.attachments,
        });
    }
    // Python counts the entries here only when nothing is searched for.
    list.entry_count = if search.is_none() { total } else { 0 };
    list.expired = expired(list.valid_to.as_deref(), on)?;
    Reply::json(&Entries { price_list: list, items, total, offset, limit })
}

#[derive(FromRow)]
struct Offer {
    #[sqlx(flatten)]
    entry: Entry,
    vendor_id: Id,
    vendor_code: String,
    vendor_name: String,
    rating: Option<i32>,
    price_list_id: Id,
    currency: String,
    valid_from: Option<String>,
    valid_to: Option<String>,
}

#[derive(Serialize)]
struct Comparison {
    vendor_id: Id,
    vendor_code: String,
    vendor_name: String,
    unit_price: Num,
    currency: String,
    min_order_qty: Money,
    lead_time_days: i32,
    price_list_id: Id,
    rating: Option<i32>,
    gross_price: Num,
    net_price: Num,
    discount_pct: Option<Num>,
    discount_source: &'static str,
    entry_id: Id,
    valid_to: Option<String>,
}

async fn price_comparison(ctx: Ctx, _: Principal) -> Outcome {
    let item = ctx.id("item_id")?;
    there(&ctx, ITEM_EXISTS, item).await?;
    let on = today();
    let mut offers: Vec<Offer> = Vec::new();
    for offer in all::<Offer>(&ctx, OFFERS, item).await? {
        let started = stored_day(offer.valid_from.as_deref())?.is_none_or(|first| first <= on);
        if started && !expired(offer.valid_to.as_deref(), on)? {
            offers.push(offer);
        }
    }
    let vendors: Vec<String> = offers.iter().map(|offer| offer.vendor_id.0.clone()).collect();
    let terms = Terms::read(&ctx, &vendors, on).await?;
    let mut rows = Vec::with_capacity(offers.len());
    for offer in offers {
        let price = terms.price(&offer.entry, &offer.vendor_id.0, &offer.price_list_id.0)?;
        rows.push(Comparison {
            unit_price: price.gross,
            gross_price: price.gross,
            net_price: price.net,
            discount_pct: shown(price.discount_pct)?,
            discount_source: price.source,
            vendor_id: offer.vendor_id,
            vendor_code: offer.vendor_code,
            vendor_name: offer.vendor_name,
            currency: offer.currency,
            min_order_qty: offer.entry.min_order_qty,
            lead_time_days: offer.entry.lead_time_days,
            price_list_id: offer.price_list_id,
            rating: offer.rating,
            entry_id: offer.entry.entry_id,
            valid_to: offer.valid_to,
        });
    }
    // Cheapest net price first, then the shortest wait; stable, as Python's sort is.
    rows.sort_by(|a, b| {
        a.net_price.compare(b.net_price).unwrap_or(Ordering::Equal).then(a.lead_time_days.cmp(&b.lead_time_days))
    });
    Reply::json(&rows)
}

async fn list_warehouses(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<WarehouseResponse> =
        sqlx::query_as(WAREHOUSES).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn list_warehouse_balances(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("warehouse_id")?;
    let project: Option<Option<String>> =
        sqlx::query_scalar(WAREHOUSE_PROJECT).bind(id).fetch_optional(&ctx.pool).await?;
    let project = project.ok_or(Stop::Forward("no such record, which Python says"))?;
    if let Some(project) = project {
        projects::check(&ctx.pool, &project, &user, Rule::Shared)
            .await
            .map_err(|_| Stop::Forward("Python words this refusal"))?;
    }
    Reply::json(&all::<StockBalanceResponse>(&ctx, BALANCES, id).await?)
}

mod write_more;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_discount_keeps_four_places() {
        let gross = number("10.0000").unwrap();
        assert_eq!(less(gross, number("33.3333").unwrap()).unwrap().to_string(), "6.6667");
        assert_eq!(less(number("0.0001").unwrap(), number("50.0000").unwrap()).unwrap().to_string(), "0.0001");
    }
}
