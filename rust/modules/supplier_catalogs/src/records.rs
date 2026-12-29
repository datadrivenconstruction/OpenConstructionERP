//! Written with the record writer of rust/port.py; the fields a handler counts are added by hand.

use oe_core::{
    Money,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CatalogItemResponse {
    pub id: Id,
    pub sku: String,
    pub name: String,
    pub description: Option<String>,
    pub category_id: Option<Id>,
    pub unit_of_measure: String,
    pub manufacturer: Option<String>,
    pub mpn: Option<String>,
    pub spec_json: Stored<Record>,
    pub hazard_class: Option<String>,
    pub shelf_life_days: Option<i32>,
    pub reorder_point: Money,
    pub gtin: Option<String>,
    pub commodity_code: Option<String>,
    pub commodity_scheme: String,
    pub active: bool,
    pub product_url: Option<String>,
    #[sqlx(skip)]
    pub attachment_count: i64,
}

/// The columns of [`CatalogItemResponse`], from `oe_supplier_catalogs_catalog_item t`.
macro_rules! catalog_item_response {
    () => {
        concat!(
            "t.id, ",
            "t.sku, ",
            "t.name, ",
            "t.description, ",
            "t.category_id, ",
            "t.unit_of_measure, ",
            "t.manufacturer, ",
            "t.mpn, ",
            "t.spec_json::text AS spec_json, ",
            "t.hazard_class, ",
            "t.shelf_life_days, ",
            "t.reorder_point, ",
            "t.gtin, ",
            "t.commodity_code, ",
            "t.commodity_scheme, ",
            "t.active, ",
            "t.product_url ",
        )
    };
}
pub(crate) use catalog_item_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PriceListResponse {
    pub id: Id,
    pub vendor_id: Id,
    pub name: String,
    pub valid_from: Option<String>,
    pub valid_to: Option<String>,
    pub currency: String,
    pub status: String,
    pub uploaded_by: Option<String>,
    #[sqlx(skip)]
    pub entry_count: i64,
    #[sqlx(skip)]
    pub expired: bool,
}

/// The columns of [`PriceListResponse`], from `oe_supplier_catalogs_price_list t`.
macro_rules! price_list_response {
    () => {
        concat!(
            "t.id, ",
            "t.vendor_id, ",
            "t.name, ",
            "t.valid_from, ",
            "t.valid_to, ",
            "t.currency, ",
            "t.status, ",
            "t.uploaded_by ",
        )
    };
}
pub(crate) use price_list_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WarehouseResponse {
    pub id: Id,
    pub code: String,
    pub name: String,
    pub project_id: Option<Id>,
    pub address: Option<String>,
    pub manager_user_id: Option<String>,
    pub status: String,
}

/// The columns of [`WarehouseResponse`], from `oe_supplier_catalogs_warehouse t`.
macro_rules! warehouse_response {
    () => {
        concat!("t.id, ", "t.code, ", "t.name, ", "t.project_id, ", "t.address, ", "t.manager_user_id, ", "t.status ",)
    };
}
pub(crate) use warehouse_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct StockBalanceResponse {
    pub id: Id,
    pub warehouse_id: Id,
    pub catalog_item_id: Id,
    pub batch_lot: String,
    pub quantity_on_hand: Money,
    pub quantity_reserved: Money,
    pub unit_cost_avg: Option<Money>,
    pub currency: Option<String>,
    pub cost_state: String,
    pub last_movement_at: Option<String>,
}

/// The columns of [`StockBalanceResponse`], from `oe_supplier_catalogs_stock_balance t`.
macro_rules! stock_balance_response {
    () => {
        concat!(
            "t.id, ",
            "t.warehouse_id, ",
            "t.catalog_item_id, ",
            "t.batch_lot, ",
            "t.quantity_on_hand, ",
            "t.quantity_reserved, ",
            "t.unit_cost_avg, ",
            "t.currency, ",
            "t.cost_state, ",
            "t.last_movement_at ",
        )
    };
}
pub(crate) use stock_balance_response;
