//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Money, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CarbonInventoryResponse {
    pub id: Id,
    pub project_id: Id,
    pub name: String,
    pub scope: String,
    pub as_of_date: Option<String>,
    pub status: String,
    pub totals: Stored<Record>,
    pub notes: Option<String>,
    pub created_by: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CarbonInventoryResponse`], from `oe_carbon_inventory t`.
macro_rules! carbon_inventory_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.name, ",
            "t.scope, ",
            "to_char(t.as_of_date, 'YYYY-MM-DD') AS as_of_date, ",
            "t.status, ",
            "t.totals::text AS totals, ",
            "t.notes, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use carbon_inventory_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct EmbodiedCarbonEntryResponse {
    pub data_quality: String,
    pub id: Id,
    pub inventory_id: Id,
    pub element_ref: Option<String>,
    pub element_id: Option<Id>,
    pub description: String,
    pub quantity: Money,
    pub unit: String,
    pub factor_id: Option<Id>,
    pub factor_value_used: Money,
    pub carbon_kg: Money,
    pub stage: String,
    pub source: String,
    pub match_confidence: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`EmbodiedCarbonEntryResponse`], from `oe_carbon_embodied_entry t`.
macro_rules! embodied_carbon_entry_response {
    () => {
        concat!(
            "t.data_quality, ",
            "t.id, ",
            "t.inventory_id, ",
            "t.element_ref, ",
            "t.element_id, ",
            "t.description, ",
            "t.quantity, ",
            "t.unit, ",
            "t.factor_id, ",
            "t.factor_value_used, ",
            "t.carbon_kg, ",
            "t.stage, ",
            "t.source, ",
            "t.match_confidence, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use embodied_carbon_entry_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct LifeCycleCostEntryResponse {
    pub id: Id,
    pub inventory_id: Id,
    pub element_id: Option<Id>,
    pub element_ref: Option<String>,
    pub description: String,
    pub category: String,
    pub currency: String,
    pub capex: Money,
    pub annual_opex: Money,
    pub replacement_cost: Money,
    pub service_life_years: i32,
    pub eol_cost: Money,
    pub discount_rate: Money,
    pub study_period_years: i32,
    pub capex_pv: Money,
    pub opex_pv: Money,
    pub replacement_pv: Money,
    pub replacement_count: i32,
    pub eol_pv: Money,
    pub whole_life_cost: Money,
    pub source: String,
    pub confidence: Option<String>,
    pub status: String,
    pub assumptions: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`LifeCycleCostEntryResponse`], from `oe_carbon_lcc_entry t`.
macro_rules! life_cycle_cost_entry_response {
    () => {
        concat!(
            "t.id, ",
            "t.inventory_id, ",
            "t.element_id, ",
            "t.element_ref, ",
            "t.description, ",
            "t.category, ",
            "t.currency, ",
            "t.capex, ",
            "t.annual_opex, ",
            "t.replacement_cost, ",
            "t.service_life_years, ",
            "t.eol_cost, ",
            "t.discount_rate, ",
            "t.study_period_years, ",
            "t.capex_pv, ",
            "t.opex_pv, ",
            "t.replacement_pv, ",
            "t.replacement_count, ",
            "t.eol_pv, ",
            "t.whole_life_cost, ",
            "t.source, ",
            "t.confidence, ",
            "t.status, ",
            "t.assumptions, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use life_cycle_cost_entry_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct OperationalCarbonEntryResponse {
    pub id: Id,
    pub inventory_id: Id,
    pub element_id: Option<Id>,
    pub element_ref: Option<String>,
    pub system: String,
    pub description: String,
    pub end_use: String,
    pub energy_source: String,
    pub annual_energy_kwh: Money,
    pub grid_country: String,
    pub grid_year: Option<i32>,
    pub grid_factor_kg_co2e_per_kwh: Money,
    pub study_period_years: i32,
    pub annual_carbon_kg: Money,
    pub carbon_kg: Money,
    pub stage: String,
    pub source: String,
    pub match_confidence: Option<String>,
    pub status: String,
    pub assumptions: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`OperationalCarbonEntryResponse`], from `oe_carbon_operational_entry t`.
macro_rules! operational_carbon_entry_response {
    () => {
        concat!(
            "t.id, ",
            "t.inventory_id, ",
            "t.element_id, ",
            "t.element_ref, ",
            "t.system, ",
            "t.description, ",
            "t.end_use, ",
            "t.energy_source, ",
            "t.annual_energy_kwh, ",
            "t.grid_country, ",
            "t.grid_year, ",
            "t.grid_factor_kg_co2e_per_kwh, ",
            "t.study_period_years, ",
            "t.annual_carbon_kg, ",
            "t.carbon_kg, ",
            "t.stage, ",
            "t.source, ",
            "t.match_confidence, ",
            "t.status, ",
            "t.assumptions, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use operational_carbon_entry_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct Scope1EntryResponse {
    pub data_quality: String,
    pub id: Id,
    pub inventory_id: Id,
    pub period_start: String,
    pub period_end: String,
    pub fuel_type: String,
    pub litres_or_m3: Money,
    pub emission_factor_kg_co2e_per_unit: Money,
    pub total_co2e_kg: Money,
    pub source: String,
    pub source_ref: Option<Id>,
    pub notes: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`Scope1EntryResponse`], from `oe_carbon_scope1_entry t`.
macro_rules! scope1_entry_response {
    () => {
        concat!(
            "t.data_quality, ",
            "t.id, ",
            "t.inventory_id, ",
            "to_char(t.period_start, 'YYYY-MM-DD') AS period_start, ",
            "to_char(t.period_end, 'YYYY-MM-DD') AS period_end, ",
            "t.fuel_type, ",
            "t.litres_or_m3, ",
            "t.emission_factor_kg_co2e_per_unit, ",
            "t.total_co2e_kg, ",
            "t.source, ",
            "t.source_ref, ",
            "t.notes, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use scope1_entry_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct Scope2EntryResponse {
    pub data_quality: String,
    pub id: Id,
    pub inventory_id: Id,
    pub period_start: String,
    pub period_end: String,
    pub energy_type: String,
    pub kwh: Money,
    pub emission_factor_kg_co2e_per_kwh: Money,
    pub market_or_location: String,
    pub total_co2e_kg: Money,
    pub supplier_name: Option<String>,
    pub notes: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`Scope2EntryResponse`], from `oe_carbon_scope2_entry t`.
macro_rules! scope2_entry_response {
    () => {
        concat!(
            "t.data_quality, ",
            "t.id, ",
            "t.inventory_id, ",
            "to_char(t.period_start, 'YYYY-MM-DD') AS period_start, ",
            "to_char(t.period_end, 'YYYY-MM-DD') AS period_end, ",
            "t.energy_type, ",
            "t.kwh, ",
            "t.emission_factor_kg_co2e_per_kwh, ",
            "t.market_or_location, ",
            "t.total_co2e_kg, ",
            "t.supplier_name, ",
            "t.notes, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use scope2_entry_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct Scope3EntryResponse {
    pub data_quality: String,
    pub id: Id,
    pub inventory_id: Id,
    pub period_start: String,
    pub period_end: String,
    pub category: String,
    pub description: String,
    pub activity_data: Money,
    pub activity_unit: String,
    pub emission_factor: Money,
    pub total_co2e_kg: Money,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`Scope3EntryResponse`], from `oe_carbon_scope3_entry t`.
macro_rules! scope3_entry_response {
    () => {
        concat!(
            "t.data_quality, ",
            "t.id, ",
            "t.inventory_id, ",
            "to_char(t.period_start, 'YYYY-MM-DD') AS period_start, ",
            "to_char(t.period_end, 'YYYY-MM-DD') AS period_end, ",
            "t.category, ",
            "t.description, ",
            "t.activity_data, ",
            "t.activity_unit, ",
            "t.emission_factor, ",
            "t.total_co2e_kg, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use scope3_entry_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct MaterialCarbonFactorResponse {
    pub factor_set: Option<String>,
    pub factor_set_year: Option<i32>,
    pub id: Id,
    pub cost_item_id: Option<Id>,
    pub epd_id: Option<Id>,
    pub manual_override_factor: Option<Money>,
    pub unit_for_factor: String,
    pub region: String,
    pub last_reviewed_at: Option<String>,
    pub confidence: String,
    pub notes: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`MaterialCarbonFactorResponse`], from `oe_carbon_material_factor t`.
macro_rules! material_carbon_factor_response {
    () => {
        concat!(
            "t.factor_set, ",
            "t.factor_set_year, ",
            "t.id, ",
            "t.cost_item_id, ",
            "t.epd_id, ",
            "t.manual_override_factor, ",
            "t.unit_for_factor, ",
            "t.region, ",
            "to_char(t.last_reviewed_at, 'YYYY-MM-DD') AS last_reviewed_at, ",
            "t.confidence, ",
            "t.notes, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use material_carbon_factor_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ReportOut {
    pub id: Id,
    pub reporting_year: i32,
    pub template: String,
    pub company_name: String,
    pub net_revenue: Money,
    pub currency: String,
    pub status: String,
    pub datapoints: Stored<Record>,
    pub audit: Stored<Record>,
}

/// The columns of [`ReportOut`], from `oe_carbon_company_report t`.
macro_rules! report_out {
    () => {
        concat!(
            "t.id, ",
            "t.reporting_year, ",
            "t.template, ",
            "t.company_name, ",
            "t.net_revenue, ",
            "t.currency, ",
            "t.status, ",
            "t.datapoints::text AS datapoints, ",
            "t.audit::text AS audit ",
        )
    };
}
pub(crate) use report_out;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CarbonTargetResponse {
    pub id: Id,
    pub project_id: Id,
    pub name: String,
    pub target_type: String,
    pub baseline_value: Money,
    pub target_value: Money,
    pub baseline_year: i32,
    pub target_year: i32,
    pub scope_set: Stored<Vec<String>>,
    pub status: String,
    pub notes: Option<String>,
    pub created_by: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CarbonTargetResponse`], from `oe_carbon_target t`.
macro_rules! carbon_target_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.name, ",
            "t.target_type, ",
            "t.baseline_value, ",
            "t.target_value, ",
            "t.baseline_year, ",
            "t.target_year, ",
            "t.scope_set::text AS scope_set, ",
            "t.status, ",
            "t.notes, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use carbon_target_response;

#[derive(Debug, Serialize)]
pub struct ReportListResponse {
    pub items: Vec<ReportOut>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::list_inventories`].
#[derive(Debug)]
pub struct ListInventories {
    pub offset: i64,
    pub limit: i64,
}

impl ListInventories {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
        })
    }
}

/// The query of [`super::list_embodied`].
#[derive(Debug)]
pub struct ListEmbodied<'a> {
    pub stage: Option<&'a str>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListEmbodied<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            stage: ask::text(ctx, "stage", 0, usize::MAX)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 2000)?.unwrap_or(500),
        })
    }
}

/// The query of [`super::list_factors`].
#[derive(Debug)]
pub struct ListFactors<'a> {
    pub cost_item_id: Option<&'a str>,
    pub region: Option<&'a str>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListFactors<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            cost_item_id: ask::id(ctx, "cost_item_id")?,
            region: ask::text(ctx, "region", 0, usize::MAX)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
        })
    }
}

/// The query of [`super::list_reports`].
#[derive(Debug)]
pub struct ListReports {
    pub offset: i64,
    pub limit: i64,
}

impl ListReports {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_inventories",
            "/api/v1/carbon/inventories",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            super::list_inventories,
        )
        .reading(|ctx| ListInventories::read(ctx).map(drop))
        .get(
            "get_inventory",
            "/api/v1/carbon/inventories/{inventory_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_inventory,
        )
        .get(
            "list_embodied",
            "/api/v1/carbon/inventories/{inventory_id}/embodied",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::list_embodied,
        )
        .get(
            "list_life_cycle_cost",
            "/api/v1/carbon/inventories/{inventory_id}/life-cycle-cost",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::list_life_cycle_cost,
        )
        .get(
            "list_operational_carbon",
            "/api/v1/carbon/inventories/{inventory_id}/operational-carbon",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::list_operational_carbon,
        )
        .get(
            "list_scope1",
            "/api/v1/carbon/inventories/{inventory_id}/scope1",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::list_scope1,
        )
        .get(
            "list_scope2",
            "/api/v1/carbon/inventories/{inventory_id}/scope2",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::list_scope2,
        )
        .get(
            "list_scope3",
            "/api/v1/carbon/inventories/{inventory_id}/scope3",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::list_scope3,
        )
        .get("list_factors", "/api/v1/carbon/material-factors", Access::SignedIn, State::On, super::list_factors)
        .get(
            "get_factor",
            "/api/v1/carbon/material-factors/{factor_id}",
            Access::NoProject { permission: None, reason: "the record belongs to no project" },
            State::On,
            super::get_factor,
        )
        .get("list_reports", "/api/v1/carbon/company/reports", Access::SignedIn, State::On, super::list_reports)
        .get(
            "list_targets",
            "/api/v1/carbon/targets",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            super::list_targets,
        )
}
