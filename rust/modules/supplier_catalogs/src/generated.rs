//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Money, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ItemAttachmentResponse {
    pub id: Id,
    pub catalog_item_id: Id,
    pub document_id: Id,
    pub project_id: Id,
    pub kind: String,
    pub title: String,
}

/// The columns of [`ItemAttachmentResponse`], from `oe_supplier_catalogs_item_attachment t`.
macro_rules! item_attachment_response {
    () => {
        concat!("t.id, ", "t.catalog_item_id, ", "t.document_id, ", "t.project_id, ", "t.kind, ", "t.title ",)
    };
}
pub(crate) use item_attachment_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ItemCategoryResponse {
    pub id: Id,
    pub code: String,
    pub name: String,
    pub parent_id: Option<Id>,
    pub level: i32,
    pub classification_ref: Option<String>,
}

/// The columns of [`ItemCategoryResponse`], from `oe_supplier_catalogs_item_category t`.
macro_rules! item_category_response {
    () => {
        concat!("t.id, ", "t.code, ", "t.name, ", "t.parent_id, ", "t.level, ", "t.classification_ref ",)
    };
}
pub(crate) use item_category_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CommodityCodeResponse {
    pub id: Id,
    pub scheme: String,
    pub code: String,
    pub name: String,
    pub description: Option<String>,
    pub parent_code: Option<String>,
    pub level: i32,
    pub active: bool,
}

/// The columns of [`CommodityCodeResponse`], from `oe_supplier_catalogs_commodity_code t`.
macro_rules! commodity_code_response {
    () => {
        concat!(
            "t.id, ",
            "t.scheme, ",
            "t.code, ",
            "t.name, ",
            "t.description, ",
            "t.parent_code, ",
            "t.level, ",
            "t.active ",
        )
    };
}
pub(crate) use commodity_code_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct TolerianceProfileResponse {
    pub id: Id,
    pub name: String,
    pub description: Option<String>,
    pub price_tolerance_pct: Money,
    pub price_tolerance_abs: Money,
    pub currency: Option<String>,
    pub qty_tolerance_pct: Money,
    pub period_tolerance_days: i32,
    pub require_gr: bool,
    pub is_default: bool,
}

/// The columns of [`TolerianceProfileResponse`], from `oe_supplier_catalogs_tolerance_profile t`.
macro_rules! toleriance_profile_response {
    () => {
        concat!(
            "t.id, ",
            "t.name, ",
            "t.description, ",
            "t.price_tolerance_pct, ",
            "t.price_tolerance_abs, ",
            "t.currency, ",
            "t.qty_tolerance_pct, ",
            "t.period_tolerance_days, ",
            "t.require_gr, ",
            "t.is_default ",
        )
    };
}
pub(crate) use toleriance_profile_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct VendorResponse {
    pub id: Id,
    pub code: String,
    pub name: String,
    pub legal_name: Option<String>,
    pub tax_id: Option<String>,
    pub contact_id: Option<String>,
    pub status: String,
    pub currency: String,
    pub payment_terms_days: i32,
    pub rating: Option<i32>,
    pub country_code: Option<String>,
    pub region: Option<String>,
    pub categories_json: Stored<Vec<Value>>,
    pub preferred_for_json: Stored<Vec<Value>>,
    pub contacts_json: Stored<Vec<Value>>,
    pub notes: Option<String>,
    pub tolerance_profile_name: String,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`VendorResponse`], from `oe_supplier_catalogs_vendor t`.
macro_rules! vendor_response {
    () => {
        concat!(
            "t.id, ",
            "t.code, ",
            "t.name, ",
            "t.legal_name, ",
            "t.tax_id, ",
            "t.contact_id, ",
            "t.status, ",
            "t.currency, ",
            "t.payment_terms_days, ",
            "t.rating, ",
            "t.country_code, ",
            "t.region, ",
            "t.categories_json::text AS categories_json, ",
            "t.preferred_for_json::text AS preferred_for_json, ",
            "t.contacts_json::text AS contacts_json, ",
            "t.notes, ",
            "t.tolerance_profile_name, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use vendor_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct DiscountAgreementResponse {
    pub id: Id,
    pub vendor_id: Id,
    pub name: String,
    pub reference: Option<String>,
    pub price_list_id: Option<Id>,
    pub category_id: Option<Id>,
    pub catalog_item_id: Option<Id>,
    pub discount_pct: Option<Money>,
    pub fixed_net_price: Option<Money>,
    pub valid_from: Option<String>,
    pub valid_to: Option<String>,
    pub active: bool,
    pub notes: Option<String>,
}

/// The columns of [`DiscountAgreementResponse`], from `oe_supplier_catalogs_discount_agreement t`.
macro_rules! discount_agreement_response {
    () => {
        concat!(
            "t.id, ",
            "t.vendor_id, ",
            "t.name, ",
            "t.reference, ",
            "t.price_list_id, ",
            "t.category_id, ",
            "t.catalog_item_id, ",
            "t.discount_pct, ",
            "t.fixed_net_price, ",
            "t.valid_from, ",
            "t.valid_to, ",
            "t.active, ",
            "t.notes ",
        )
    };
}
pub(crate) use discount_agreement_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct KYCDocumentResponse {
    pub id: Id,
    pub vendor_id: Id,
    pub doc_type: String,
    pub document_number: Option<String>,
    pub issued_on: Option<String>,
    pub expires_on: Option<String>,
    pub issuing_country: Option<String>,
    pub issuing_authority: Option<String>,
    pub file_url: Option<String>,
    pub status: String,
    pub verified_at: Option<String>,
    pub verified_by: Option<String>,
    pub notes: Option<String>,
}

/// The columns of [`KYCDocumentResponse`], from `oe_supplier_catalogs_kyc_document t`.
macro_rules! kycdocument_response {
    () => {
        concat!(
            "t.id, ",
            "t.vendor_id, ",
            "t.doc_type, ",
            "t.document_number, ",
            "to_char(t.issued_on, 'YYYY-MM-DD') AS issued_on, ",
            "to_char(t.expires_on, 'YYYY-MM-DD') AS expires_on, ",
            "t.issuing_country, ",
            "t.issuing_authority, ",
            "t.file_url, ",
            "t.status, ",
            oe_core::moment!("t.verified_at"),
            " AS verified_at, ",
            "t.verified_by, ",
            "t.notes ",
        )
    };
}
pub(crate) use kycdocument_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ScorecardResponse {
    pub id: Id,
    pub vendor_id: Id,
    pub period_start: String,
    pub period_end: String,
    pub delivery_score: Money,
    pub quality_score: Money,
    pub price_score: Money,
    pub esg_score: Money,
    pub composite_score: Money,
    pub inputs_json: Stored<Record>,
    pub weights_json: Stored<Record>,
    pub computed_at: String,
}

/// The columns of [`ScorecardResponse`], from `oe_supplier_catalogs_scorecard t`.
macro_rules! scorecard_response {
    () => {
        concat!(
            "t.id, ",
            "t.vendor_id, ",
            "to_char(t.period_start, 'YYYY-MM-DD') AS period_start, ",
            "to_char(t.period_end, 'YYYY-MM-DD') AS period_end, ",
            "t.delivery_score, ",
            "t.quality_score, ",
            "t.price_score, ",
            "t.esg_score, ",
            "t.composite_score, ",
            "t.inputs_json::text AS inputs_json, ",
            "t.weights_json::text AS weights_json, ",
            oe_core::moment!("t.computed_at"),
            " AS computed_at ",
        )
    };
}
pub(crate) use scorecard_response;

#[derive(Debug, Serialize)]
pub struct ItemAttachmentListResponse {
    pub items: Vec<ItemAttachmentResponse>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

#[derive(Debug, Serialize)]
pub struct VendorListResponse {
    pub items: Vec<VendorResponse>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

#[derive(Debug, Serialize)]
pub struct DiscountAgreementListResponse {
    pub items: Vec<DiscountAgreementResponse>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::list_item_attachments`].
#[derive(Debug)]
pub struct ListItemAttachments {
    pub offset: i64,
    pub limit: i64,
}

impl ListItemAttachments {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(200),
        })
    }
}

/// The query of [`super::list_commodity_codes`].
#[derive(Debug)]
pub struct ListCommodityCodes<'a> {
    pub scheme: Option<&'a str>,
    pub search: Option<&'a str>,
    pub parent_code: Option<&'a str>,
    pub level: Option<i64>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListCommodityCodes<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            scheme: ask::text(ctx, "scheme", 0, usize::MAX)?,
            search: ask::text(ctx, "search", 0, 255)?,
            parent_code: ask::text(ctx, "parent_code", 0, 32)?,
            level: ask::whole(ctx, "level", 1, 10)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(200),
        })
    }
}

/// The query of [`super::list_vendors`].
#[derive(Debug)]
pub struct ListVendors<'a> {
    pub status: Option<&'a str>,
    pub country_code: Option<&'a str>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListVendors<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            country_code: ask::text(ctx, "country_code", 0, usize::MAX)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

/// The query of [`super::list_vendor_discounts`].
#[derive(Debug)]
pub struct ListVendorDiscounts {
    pub offset: i64,
    pub limit: i64,
}

impl ListVendorDiscounts {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(200),
        })
    }
}

/// The query of [`super::list_vendor_scorecards`].
#[derive(Debug)]
pub struct ListVendorScorecards {
    pub limit: i64,
}

impl ListVendorScorecards {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self { limit: ask::whole(ctx, "limit", 1, 120)?.unwrap_or(24) })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_item_attachments",
            "/api/v1/supplier-catalogs/catalog-items/{item_id}/attachments",
            Access::NoProject {
                permission: Some("supplier_catalogs.catalog.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::list_item_attachments,
        )
        .get(
            "list_categories",
            "/api/v1/supplier-catalogs/categories",
            Access::Permission("supplier_catalogs.catalog.read"),
            State::On,
            super::list_categories,
        )
        .get(
            "list_commodity_codes",
            "/api/v1/supplier-catalogs/commodity-codes",
            Access::Permission("supplier_catalogs.catalog.read"),
            State::On,
            super::list_commodity_codes,
        )
        .get(
            "list_tolerance_profiles",
            "/api/v1/supplier-catalogs/tolerance-profiles",
            Access::Permission("supplier_catalogs.invoice.match"),
            State::On,
            super::list_tolerance_profiles,
        )
        .get(
            "list_vendors",
            "/api/v1/supplier-catalogs/vendors",
            Access::Permission("supplier_catalogs.vendor.read"),
            State::On,
            super::list_vendors,
        )
        .get(
            "get_vendor",
            "/api/v1/supplier-catalogs/vendors/{vendor_id}",
            Access::NoProject {
                permission: Some("supplier_catalogs.vendor.read"),
                reason: "the record belongs to no project",
            },
            State::On,
            super::get_vendor,
        )
        .get(
            "list_vendor_discounts",
            "/api/v1/supplier-catalogs/vendors/{vendor_id}/discounts",
            Access::NoProject {
                permission: Some("supplier_catalogs.discount.read"),
                reason: "the record belongs to no project",
            },
            State::On,
            super::list_vendor_discounts,
        )
        .get(
            "list_vendor_kyc",
            "/api/v1/supplier-catalogs/vendors/{vendor_id}/kyc",
            Access::NoProject {
                permission: Some("supplier_catalogs.vendor.read"),
                reason: "the record belongs to no project",
            },
            State::On,
            super::list_vendor_kyc,
        )
        .get(
            "list_vendor_scorecards",
            "/api/v1/supplier-catalogs/vendors/{vendor_id}/scorecards",
            Access::NoProject {
                permission: Some("supplier_catalogs.vendor.read"),
                reason: "the record belongs to no project",
            },
            State::On,
            super::list_vendor_scorecards,
        )
}
