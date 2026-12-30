//! Written with the record writer of rust/port.py.

use oe_core::{
    Money,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SustainabilityReportResponse {
    pub id: Id,
    pub project_id: Id,
    pub inventory_id: Option<Id>,
    pub period_start: String,
    pub period_end: String,
    pub framework: String,
    pub totals: Stored<Record>,
    pub narrative: Option<String>,
    pub generated_at: Option<String>,
    pub generated_by: Option<Id>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SustainabilityReportResponse`], from `oe_carbon_report t`.
macro_rules! sustainability_report_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.inventory_id, ",
            "to_char(t.period_start, 'YYYY-MM-DD') AS period_start, ",
            "to_char(t.period_end, 'YYYY-MM-DD') AS period_end, ",
            "t.framework, ",
            "t.totals::text AS totals, ",
            "t.narrative, ",
            "to_char(t.generated_at, 'YYYY-MM-DD') AS generated_at, ",
            "t.generated_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use sustainability_report_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct EPDRecordResponse {
    pub supplier_catalog_item_id: Option<Id>,
    pub epd_format: Option<String>,
    pub id: Id,
    pub epd_id: String,
    pub source: String,
    pub material_class: String,
    pub product_name: String,
    pub manufacturer: Option<String>,
    pub region: String,
    pub declared_unit: String,
    pub gwp_a1a3: Money,
    pub gwp_a4: Option<Money>,
    pub gwp_a5: Option<Money>,
    pub gwp_b_total: Option<Money>,
    pub gwp_c_total: Option<Money>,
    pub gwp_d_credits: Option<Money>,
    pub validity_until: Option<String>,
    pub document_url: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`EPDRecordResponse`], from `oe_carbon_epd_record t`.
macro_rules! epd_record_response {
    () => {
        concat!(
            "t.supplier_catalog_item_id, ",
            "t.epd_format, ",
            "t.id, ",
            "t.epd_id, ",
            "t.source, ",
            "t.material_class, ",
            "t.product_name, ",
            "t.manufacturer, ",
            "t.region, ",
            "t.declared_unit, ",
            "t.gwp_a1a3, ",
            "t.gwp_a4, ",
            "t.gwp_a5, ",
            "t.gwp_b_total, ",
            "t.gwp_c_total, ",
            "t.gwp_d_credits, ",
            "to_char(t.validity_until, 'YYYY-MM-DD') AS validity_until, ",
            "t.document_url, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use epd_record_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ActivityOut {
    pub reporting_year: i32,
    pub scope: i32,
    pub scope3_category: Option<i32>,
    pub category: String,
    pub description: String,
    pub activity_amount: Money,
    pub activity_unit: String,
    pub emission_factor: Money,
    pub factor_source: String,
    pub energy_kwh: Money,
    pub renewable_share_pct: Money,
    pub market_based_co2e_kg: Option<Money>,
    pub data_quality: String,
    pub project_id: Option<Id>,
    pub carrier: String,
    pub period: String,
    pub id: Id,
    pub co2e_kg: Money,
    pub source_module: String,
    pub status: String,
    pub confidence: Option<Money>,
    pub document_ref: String,
}

/// The columns of [`ActivityOut`], from `oe_carbon_company_activity t`.
macro_rules! activity_out {
    () => {
        concat!(
            "t.reporting_year, ",
            "t.scope, ",
            "t.scope3_category, ",
            "t.category, ",
            "t.description, ",
            "t.activity_amount, ",
            "t.activity_unit, ",
            "t.emission_factor, ",
            "t.factor_source, ",
            "t.energy_kwh, ",
            "t.renewable_share_pct, ",
            "t.market_based_co2e_kg, ",
            "t.data_quality, ",
            "t.project_id, ",
            "t.carrier, ",
            "t.period, ",
            "t.id, ",
            "t.co2e_kg, ",
            "t.source_module, ",
            "t.status, ",
            "t.confidence, ",
            "t.document_ref ",
        )
    };
}
pub(crate) use activity_out;
