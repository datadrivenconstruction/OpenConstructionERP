//! The answers of Python's schemas and the columns they come from.

use oe_core::{
    Money,
    stored::{Id, Record, Stored},
};
use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct DevelopmentResponse {
    pub id: Id,
    pub project_id: Id,
    pub code: String,
    pub name: String,
    pub description: Option<String>,
    pub dev_type: String,
    pub location_address: Option<String>,
    pub country_code: Option<String>,
    pub latitude: Option<Money>,
    pub longitude: Option<Money>,
    pub total_plots: i32,
    pub total_area_m2: Money,
    pub total_floors: i32,
    pub sales_phase: String,
    pub start_date: Option<String>,
    pub launch_date: Option<String>,
    pub completion_date: Option<String>,
    pub marketing_brief: Option<String>,
    pub status: String,
    pub units: String,
    pub sales_target_amount: Money,
    pub currency: String,
    pub developer_name: Option<String>,
    pub architect_name: Option<String>,
    pub general_contractor_name: Option<String>,
    pub cover_image_url: Option<String>,
    pub brochure_url: Option<String>,
    pub website_url: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`DevelopmentResponse`], from `oe_property_dev_development t`.
macro_rules! development_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.code, ",
            "t.name, ",
            "t.description, ",
            "t.dev_type, ",
            "t.location_address, ",
            "t.country_code, ",
            "t.latitude, ",
            "t.longitude, ",
            "t.total_plots, ",
            "t.total_area_m2, ",
            "t.total_floors, ",
            "t.sales_phase, ",
            "t.start_date, ",
            "t.launch_date, ",
            "t.completion_date, ",
            "t.marketing_brief, ",
            "t.status, ",
            "t.units, ",
            "t.sales_target_amount, ",
            "t.currency, ",
            "t.developer_name, ",
            "t.architect_name, ",
            "t.general_contractor_name, ",
            "t.cover_image_url, ",
            "t.brochure_url, ",
            "t.website_url, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use development_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct HouseTypeResponse {
    pub id: Id,
    pub development_id: Id,
    pub code: String,
    pub name: String,
    pub bedrooms: i32,
    pub bathrooms: i32,
    pub total_area_m2: Money,
    pub footprint_m2: Money,
    pub levels: i32,
    pub base_price: Money,
    pub currency: String,
    pub bim_model_ref: Option<String>,
    pub thumbnail_url: Option<String>,
    pub description: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`HouseTypeResponse`], from `oe_property_dev_house_type t`.
macro_rules! house_type_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.code, ",
            "t.name, ",
            "t.bedrooms, ",
            "t.bathrooms, ",
            "t.total_area_m2, ",
            "t.footprint_m2, ",
            "t.levels, ",
            "t.base_price, ",
            "t.currency, ",
            "t.bim_model_ref, ",
            "t.thumbnail_url, ",
            "t.description, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use house_type_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct HouseTypeVariantResponse {
    pub id: Id,
    pub house_type_id: Id,
    pub code: String,
    pub name: String,
    pub modifier_pct: Money,
    pub description: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`HouseTypeVariantResponse`], from `oe_property_dev_house_type_variant t`.
macro_rules! house_type_variant_response {
    () => {
        concat!(
            "t.id, ",
            "t.house_type_id, ",
            "t.code, ",
            "t.name, ",
            "t.modifier_pct, ",
            "t.description, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use house_type_variant_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PlotResponse {
    pub id: Id,
    pub development_id: Id,
    pub plot_number: String,
    pub house_type_id: Option<Id>,
    pub house_type_variant_id: Option<Id>,
    pub house_type_label: Option<String>,
    pub block_id: Option<Id>,
    pub level_in_block: Option<i32>,
    pub position_on_floor: Option<String>,
    pub orientation: Option<String>,
    pub view_type: Option<String>,
    pub area_m2: Money,
    pub garden_area_m2: Option<Money>,
    pub balcony_area_m2: Option<Money>,
    pub storage_area_m2: Option<Money>,
    pub bedrooms: i32,
    pub bathrooms: i32,
    pub parking_spaces: i32,
    pub sun_exposure_hours: Option<Money>,
    pub price_base: Money,
    pub computed_price: Option<Money>,
    pub currency: String,
    pub status: String,
    pub reservation_deadline: Option<String>,
    pub construction_status_percent: Money,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PlotResponse`], from `oe_property_dev_plot t`.
macro_rules! plot_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.plot_number, ",
            "t.house_type_id, ",
            "t.house_type_variant_id, ",
            "t.house_type_label, ",
            "t.block_id, ",
            "t.level_in_block, ",
            "t.position_on_floor, ",
            "t.orientation, ",
            "t.view_type, ",
            "t.area_m2, ",
            "t.garden_area_m2, ",
            "t.balcony_area_m2, ",
            "t.storage_area_m2, ",
            "t.bedrooms, ",
            "t.bathrooms, ",
            "t.parking_spaces, ",
            "t.sun_exposure_hours, ",
            "t.price_base, ",
            "t.computed_price, ",
            "t.currency, ",
            "t.status, ",
            "t.reservation_deadline, ",
            "t.construction_status_percent, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use plot_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct BuyerOptionGroupResponse {
    pub id: Id,
    pub development_id: Id,
    pub code: String,
    pub name: String,
    pub group_type: String,
    pub display_order: i32,
    pub allow_multiple: bool,
    pub max_count: Option<i32>,
    pub freeze_offset_days_before_handover: i32,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`BuyerOptionGroupResponse`], from `oe_property_dev_buyer_option_group t`.
macro_rules! buyer_option_group_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.code, ",
            "t.name, ",
            "t.group_type, ",
            "t.display_order, ",
            "t.allow_multiple, ",
            "t.max_count, ",
            "t.freeze_offset_days_before_handover, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use buyer_option_group_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct BuyerOptionResponse {
    pub id: Id,
    pub group_id: Id,
    pub code: String,
    pub name: String,
    pub sku: Option<String>,
    pub price_delta: Money,
    pub currency: String,
    pub lead_time_days: i32,
    pub supplier_name: Option<String>,
    pub thumbnail_url: Option<String>,
    pub is_active: bool,
    pub compatibility_rules: Stored<Record>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`BuyerOptionResponse`], from `oe_property_dev_buyer_option t`.
macro_rules! buyer_option_response {
    () => {
        concat!(
            "t.id, ",
            "t.group_id, ",
            "t.code, ",
            "t.name, ",
            "t.sku, ",
            "t.price_delta, ",
            "t.currency, ",
            "t.lead_time_days, ",
            "t.supplier_name, ",
            "t.thumbnail_url, ",
            "t.is_active, ",
            "t.compatibility_rules::text AS compatibility_rules, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use buyer_option_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct BuyerResponse {
    pub id: Id,
    pub development_id: Id,
    pub plot_id: Option<Id>,
    pub portal_user_id: Option<Id>,
    pub contact_id: Option<Id>,
    pub full_name: String,
    pub email: String,
    pub phone: Option<String>,
    pub language: String,
    pub status: String,
    pub contract_value: Money,
    pub currency: String,
    pub contract_signed_at: Option<String>,
    pub deposit_paid_at: Option<String>,
    pub freeze_deadline: Option<String>,
    pub deposit_amount: Money,
    pub deposit_forfeited: Money,
    pub deposit_refunded: Money,
    pub jurisdiction: String,
    pub cancelled_at: Option<String>,
    pub cancelled_reason: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`BuyerResponse`], from `oe_property_dev_buyer t`.
macro_rules! buyer_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.plot_id, ",
            "t.portal_user_id, ",
            "t.contact_id, ",
            "t.full_name, ",
            "t.email, ",
            "t.phone, ",
            "t.language, ",
            "t.status, ",
            "t.contract_value, ",
            "t.currency, ",
            "t.contract_signed_at, ",
            "t.deposit_paid_at, ",
            "t.freeze_deadline, ",
            "t.deposit_amount, ",
            "t.deposit_forfeited, ",
            "t.deposit_refunded, ",
            "t.jurisdiction, ",
            "t.cancelled_at, ",
            "t.cancelled_reason, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use buyer_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct BuyerSelectionResponse {
    pub id: Id,
    pub buyer_id: Id,
    pub status: String,
    pub submitted_at: Option<String>,
    pub locked_at: Option<String>,
    pub total_options_value: Money,
    pub currency: String,
    pub notes: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`BuyerSelectionResponse`], from `oe_property_dev_buyer_selection t`.
macro_rules! buyer_selection_response {
    () => {
        concat!(
            "t.id, ",
            "t.buyer_id, ",
            "t.status, ",
            "t.submitted_at, ",
            "t.locked_at, ",
            "t.total_options_value, ",
            "t.currency, ",
            "t.notes, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use buyer_selection_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct HandoverResponse {
    pub id: Id,
    pub plot_id: Id,
    pub scheduled_at: Option<String>,
    pub completed_at: Option<String>,
    pub snag_count_at_handover: i32,
    pub final_check_passed: bool,
    pub keys_handed_over_at: Option<String>,
    pub customer_signature_ref: Option<String>,
    pub notes: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`HandoverResponse`], from `oe_property_dev_handover t`.
macro_rules! handover_response {
    () => {
        concat!(
            "t.id, ",
            "t.plot_id, ",
            "t.scheduled_at, ",
            "t.completed_at, ",
            "t.snag_count_at_handover, ",
            "t.final_check_passed, ",
            "t.keys_handed_over_at, ",
            "t.customer_signature_ref, ",
            "t.notes, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use handover_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct HandoverDocResponse {
    pub id: Id,
    pub handover_id: Id,
    pub doc_type: String,
    pub title: String,
    pub file_url: Option<String>,
    pub is_required: bool,
    pub is_delivered: bool,
    pub delivered_at: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`HandoverDocResponse`], from `oe_property_dev_handover_doc t`.
macro_rules! handover_doc_response {
    () => {
        concat!(
            "t.id, ",
            "t.handover_id, ",
            "t.doc_type, ",
            "t.title, ",
            "t.file_url, ",
            "t.is_required, ",
            "t.is_delivered, ",
            "t.delivered_at, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use handover_doc_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SnagResponse {
    pub id: Id,
    pub handover_id: Id,
    pub buyer_id: Option<Id>,
    pub category: String,
    pub location_in_plot: Option<String>,
    pub severity: String,
    pub description: String,
    pub status: String,
    pub reported_at: Option<String>,
    pub fixed_at: Option<String>,
    pub fix_notes: Option<String>,
    pub cost_impact: Money,
    pub photos: Stored<Vec<String>>,
    pub linked_punch_item_id: Option<Id>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SnagResponse`], from `oe_property_dev_snag t`.
macro_rules! snag_response {
    () => {
        concat!(
            "t.id, ",
            "t.handover_id, ",
            "t.buyer_id, ",
            "t.category, ",
            "t.location_in_plot, ",
            "t.severity, ",
            "t.description, ",
            "t.status, ",
            "t.reported_at, ",
            "t.fixed_at, ",
            "t.fix_notes, ",
            "t.cost_impact, ",
            "t.photos::text AS photos, ",
            "t.linked_punch_item_id, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use snag_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WarrantyClaimResponse {
    pub id: Id,
    pub plot_id: Id,
    pub buyer_id: Id,
    pub handover_id: Option<Id>,
    pub source_snag_id: Option<Id>,
    pub assigned_to_user_id: Option<Id>,
    pub raised_at: Option<String>,
    pub category: String,
    pub severity: String,
    pub description: String,
    pub photos: Stored<Vec<String>>,
    pub status: String,
    pub sla_deadline: Option<String>,
    pub accepted_at: Option<String>,
    pub closed_at: Option<String>,
    pub resolution_notes: Option<String>,
    pub linked_service_ticket_id: Option<Id>,
    pub metadata: Stored<Record>,
    pub is_in_warranty: bool,
    /// When the linked handover was completed, for the warranty window.
    #[serde(skip)]
    pub completed_at: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`WarrantyClaimResponse`], from `oe_property_dev_warranty_claim t`.
macro_rules! warranty_claim_response {
    () => {
        concat!(
            "t.id, ",
            "t.plot_id, ",
            "t.buyer_id, ",
            "t.handover_id, ",
            "t.source_snag_id, ",
            "t.assigned_to_user_id, ",
            "t.raised_at, ",
            "t.category, ",
            "t.severity, ",
            "t.description, ",
            "t.photos::text AS photos, ",
            "t.status, ",
            "t.sla_deadline, ",
            "t.accepted_at, ",
            "t.closed_at, ",
            "t.resolution_notes, ",
            "t.linked_service_ticket_id, ",
            "t.metadata::text AS metadata, ",
            "false AS is_in_warranty, ",
            "(SELECT h.completed_at FROM oe_property_dev_handover h WHERE h.id = t.handover_id) AS completed_at, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use warranty_claim_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct LeadResponse {
    pub id: Id,
    pub development_id: Option<Id>,
    pub tenant_id: Option<Id>,
    pub contact_id: Option<Id>,
    pub source: String,
    pub lead_score: Money,
    pub assigned_agent_user_id: Option<Id>,
    pub status: String,
    pub nurture_stage: Option<String>,
    pub full_name: String,
    pub email: String,
    pub phone: Option<String>,
    pub language: String,
    pub budget_min: Option<Money>,
    pub budget_max: Option<Money>,
    pub currency: String,
    pub preferred_house_type_id: Option<Id>,
    pub notes: Option<String>,
    pub converted_to_buyer_id: Option<Id>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`LeadResponse`], from `oe_property_dev_lead t`.
macro_rules! lead_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.tenant_id, ",
            "t.contact_id, ",
            "t.source, ",
            "t.lead_score, ",
            "t.assigned_agent_user_id, ",
            "t.status, ",
            "t.nurture_stage, ",
            "t.full_name, ",
            "t.email, ",
            "t.phone, ",
            "t.language, ",
            "t.budget_min, ",
            "t.budget_max, ",
            "t.currency, ",
            "t.preferred_house_type_id, ",
            "t.notes, ",
            "t.converted_to_buyer_id, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use lead_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ReservationResponse {
    pub id: Id,
    pub plot_id: Id,
    pub lead_id: Option<Id>,
    pub buyer_id: Option<Id>,
    pub tenant_id: Option<Id>,
    pub reservation_number: String,
    pub deposit_amount: Money,
    pub currency: String,
    pub deposit_paid_at: Option<String>,
    pub cooling_off_days: i32,
    pub cooling_off_until: Option<String>,
    pub expires_at: Option<String>,
    pub status: String,
    pub price_breakdown_snapshot: Stored<Record>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ReservationResponse`], from `oe_property_dev_reservation t`.
macro_rules! reservation_response {
    () => {
        concat!(
            "t.id, ",
            "t.plot_id, ",
            "t.lead_id, ",
            "t.buyer_id, ",
            "t.tenant_id, ",
            "t.reservation_number, ",
            "t.deposit_amount, ",
            "t.currency, ",
            oe_core::moment!("t.deposit_paid_at"),
            " AS deposit_paid_at, ",
            "t.cooling_off_days, ",
            "t.cooling_off_until, ",
            "t.expires_at, ",
            "t.status, ",
            "t.price_breakdown_snapshot::text AS price_breakdown_snapshot, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use reservation_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SalesContractResponse {
    pub id: Id,
    pub contract_number: String,
    pub plot_id: Id,
    pub reservation_id: Option<Id>,
    pub tenant_id: Option<Id>,
    pub signing_date: Option<String>,
    pub governing_law: String,
    pub language: String,
    pub total_price_breakdown: Stored<Record>,
    pub total_value: Money,
    pub currency: String,
    pub e_sign_envelope_id: Option<String>,
    pub status: String,
    pub parent_contract_id: Option<Id>,
    pub revision_number: i32,
    pub terms_version: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SalesContractResponse`], from `oe_property_dev_sales_contract t`.
macro_rules! sales_contract_response {
    () => {
        concat!(
            "t.id, ",
            "t.contract_number, ",
            "t.plot_id, ",
            "t.reservation_id, ",
            "t.tenant_id, ",
            "t.signing_date, ",
            "t.governing_law, ",
            "t.language, ",
            "t.total_price_breakdown::text AS total_price_breakdown, ",
            "t.total_value, ",
            "t.currency, ",
            "t.e_sign_envelope_id, ",
            "t.status, ",
            "t.parent_contract_id, ",
            "t.revision_number, ",
            "t.terms_version, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use sales_contract_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PaymentScheduleResponse {
    pub id: Id,
    pub sales_contract_id: Id,
    pub tenant_id: Option<Id>,
    pub currency: String,
    pub total_amount: Money,
    pub late_fee_pct: Money,
    pub grace_period_days: i32,
    pub status: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PaymentScheduleResponse`], from `oe_property_dev_payment_schedule t`.
macro_rules! payment_schedule_response {
    () => {
        concat!(
            "t.id, ",
            "t.sales_contract_id, ",
            "t.tenant_id, ",
            "t.currency, ",
            "t.total_amount, ",
            "t.late_fee_pct, ",
            "t.grace_period_days, ",
            "t.status, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use payment_schedule_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct InstalmentResponse {
    pub id: Id,
    pub schedule_id: Id,
    pub sequence: i32,
    pub milestone_label: String,
    pub milestone_event: String,
    pub due_date: Option<String>,
    pub amount: Money,
    pub amount_paid: Money,
    pub paid_at: Option<String>,
    pub status: String,
    pub late_fee_accrued: Money,
    pub invoice_ref: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`InstalmentResponse`], from `oe_property_dev_instalment t`.
macro_rules! instalment_response {
    () => {
        concat!(
            "t.id, ",
            "t.schedule_id, ",
            "t.sequence, ",
            "t.milestone_label, ",
            "t.milestone_event, ",
            "t.due_date, ",
            "t.amount, ",
            "t.amount_paid, ",
            oe_core::moment!("t.paid_at"),
            " AS paid_at, ",
            "t.status, ",
            "t.late_fee_accrued, ",
            "t.invoice_ref, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use instalment_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ContractPartyResponse {
    pub id: Id,
    pub sales_contract_id: Id,
    pub buyer_id: Id,
    pub ownership_pct: Money,
    pub party_role: String,
    pub signing_order: i32,
    pub signed_at: Option<String>,
    pub signature_ref: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ContractPartyResponse`], from `oe_property_dev_contract_party t`.
macro_rules! contract_party_response {
    () => {
        concat!(
            "t.id, ",
            "t.sales_contract_id, ",
            "t.buyer_id, ",
            "t.ownership_pct, ",
            "t.party_role, ",
            "t.signing_order, ",
            oe_core::moment!("t.signed_at"),
            " AS signed_at, ",
            "t.signature_ref, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use contract_party_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PhaseResponse {
    pub id: Id,
    pub development_id: Id,
    pub code: String,
    pub name: String,
    pub sequence: i32,
    pub planned_start: Option<String>,
    pub planned_end: Option<String>,
    pub status: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PhaseResponse`], from `oe_property_dev_phase t`.
macro_rules! phase_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.code, ",
            "t.name, ",
            "t.sequence, ",
            "t.planned_start, ",
            "t.planned_end, ",
            "t.status, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use phase_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct BlockResponse {
    pub id: Id,
    pub phase_id: Id,
    pub code: String,
    pub name: String,
    pub levels_count: i32,
    pub units_per_level: i32,
    pub orientation: Option<String>,
    pub geo_coordinates: Option<Stored<Option<Record>>>,
    pub status: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`BlockResponse`], from `oe_property_dev_block t`.
macro_rules! block_response {
    () => {
        concat!(
            "t.id, ",
            "t.phase_id, ",
            "t.code, ",
            "t.name, ",
            "t.levels_count, ",
            "t.units_per_level, ",
            "t.orientation, ",
            "t.geo_coordinates::text AS geo_coordinates, ",
            "t.status, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use block_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct BrokerResponse {
    pub id: Id,
    pub tenant_id: Option<Id>,
    pub name: String,
    pub license_number: String,
    pub jurisdiction: String,
    pub contact_email: String,
    pub contact_phone: Option<String>,
    pub default_commission_pct: Money,
    pub kyc_status: String,
    pub kyc_verified_at: Option<String>,
    pub active: bool,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`BrokerResponse`], from `oe_property_dev_broker t`.
macro_rules! broker_response {
    () => {
        concat!(
            "t.id, ",
            "t.tenant_id, ",
            "t.name, ",
            "t.license_number, ",
            "t.jurisdiction, ",
            "t.contact_email, ",
            "t.contact_phone, ",
            "t.default_commission_pct, ",
            "t.kyc_status, ",
            oe_core::moment!("t.kyc_verified_at"),
            " AS kyc_verified_at, ",
            "t.active, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use broker_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct BrokerLicenceResponse {
    pub id: Id,
    pub broker_id: Id,
    pub authority_code: String,
    pub licence_number: String,
    pub valid_from: Option<String>,
    pub valid_to: Option<String>,
    pub status: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`BrokerLicenceResponse`], from `oe_property_dev_broker_licence t`.
macro_rules! broker_licence_response {
    () => {
        concat!(
            "t.id, ",
            "t.broker_id, ",
            "t.authority_code, ",
            "t.licence_number, ",
            "to_char(t.valid_from, 'YYYY-MM-DD') AS valid_from, ",
            "to_char(t.valid_to, 'YYYY-MM-DD') AS valid_to, ",
            "t.status, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use broker_licence_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CommissionAgreementResponse {
    pub id: Id,
    pub broker_id: Id,
    pub development_id: Option<Id>,
    pub specific_plot_ids: Option<Stored<Option<Vec<Value>>>>,
    pub structure_type: String,
    pub structure: Stored<Record>,
    pub accrual_trigger: String,
    pub payout_terms: String,
    pub withholding_tax_pct: Money,
    pub currency: String,
    pub effective_from: String,
    pub effective_to: Option<String>,
    pub status: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CommissionAgreementResponse`], from `oe_property_dev_commission_agreement t`.
macro_rules! commission_agreement_response {
    () => {
        concat!(
            "t.id, ",
            "t.broker_id, ",
            "t.development_id, ",
            "t.specific_plot_ids::text AS specific_plot_ids, ",
            "t.structure_type, ",
            "t.structure::text AS structure, ",
            "t.accrual_trigger, ",
            "t.payout_terms, ",
            "t.withholding_tax_pct, ",
            "t.currency, ",
            "t.effective_from, ",
            "t.effective_to, ",
            "t.status, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use commission_agreement_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CommissionAccrualResponse {
    pub id: Id,
    pub agreement_id: Id,
    pub broker_id: Id,
    pub trigger_event: String,
    pub trigger_entity_type: String,
    pub trigger_entity_id: Option<Id>,
    pub base_amount: Money,
    pub commission_amount: Money,
    pub currency: String,
    pub state: String,
    pub accrued_at: Option<String>,
    pub approved_at: Option<String>,
    pub paid_at: Option<String>,
    pub payment_ref: Option<String>,
    pub withholding_amount: Money,
    pub net_payable: Money,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CommissionAccrualResponse`], from `oe_property_dev_commission_accrual t`.
macro_rules! commission_accrual_response {
    () => {
        concat!(
            "t.id, ",
            "t.agreement_id, ",
            "t.broker_id, ",
            "t.trigger_event, ",
            "t.trigger_entity_type, ",
            "t.trigger_entity_id, ",
            "t.base_amount, ",
            "t.commission_amount, ",
            "t.currency, ",
            "t.state, ",
            oe_core::moment!("t.accrued_at"),
            " AS accrued_at, ",
            oe_core::moment!("t.approved_at"),
            " AS approved_at, ",
            oe_core::moment!("t.paid_at"),
            " AS paid_at, ",
            "t.payment_ref, ",
            "t.withholding_amount, ",
            "t.net_payable, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use commission_accrual_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct EscrowAccountResponse {
    pub id: Id,
    pub development_id: Id,
    pub regulator_ref: String,
    pub regulator_account_number: String,
    pub bank_name: String,
    pub iban: String,
    pub swift_bic: String,
    pub currency: String,
    pub opened_at: String,
    pub closed_at: Option<String>,
    pub is_active: bool,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`EscrowAccountResponse`], from `oe_property_dev_escrow_account t`.
macro_rules! escrow_account_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.regulator_ref, ",
            "t.regulator_account_number, ",
            "t.bank_name, ",
            "t.iban, ",
            "t.swift_bic, ",
            "t.currency, ",
            "t.opened_at, ",
            "t.closed_at, ",
            "t.is_active, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use escrow_account_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct EscrowTransactionResponse {
    pub id: Id,
    pub escrow_account_id: Id,
    pub direction: String,
    pub amount: Money,
    pub currency: String,
    pub source_type: String,
    pub source_instalment_id: Option<Id>,
    pub source_reference: String,
    pub bank_reference: Option<String>,
    pub transaction_date: String,
    pub reconciliation_state: String,
    pub reconciled_at: Option<String>,
    pub reconciled_by_user_id: Option<Id>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`EscrowTransactionResponse`], from `oe_property_dev_escrow_transaction t`.
macro_rules! escrow_transaction_response {
    () => {
        concat!(
            "t.id, ",
            "t.escrow_account_id, ",
            "t.direction, ",
            "t.amount, ",
            "t.currency, ",
            "t.source_type, ",
            "t.source_instalment_id, ",
            "t.source_reference, ",
            "t.bank_reference, ",
            "t.transaction_date, ",
            "t.reconciliation_state, ",
            oe_core::moment!("t.reconciled_at"),
            " AS reconciled_at, ",
            "t.reconciled_by_user_id, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use escrow_transaction_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PriceMatrixResponse {
    pub id: Id,
    pub development_id: Id,
    pub name: String,
    pub base_price_per_m2: Money,
    pub currency: String,
    pub effective_from: String,
    pub effective_to: Option<String>,
    pub rules: Stored<Vec<Value>>,
    pub status: String,
    pub version: i32,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PriceMatrixResponse`], from `oe_property_dev_price_matrix t`.
macro_rules! price_matrix_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.name, ",
            "t.base_price_per_m2, ",
            "t.currency, ",
            "t.effective_from, ",
            "t.effective_to, ",
            "t.rules::text AS rules, ",
            "t.status, ",
            "t.version, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use price_matrix_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PropertyDevHouseTypeResponse {
    pub id: Id,
    pub project_id: Option<Id>,
    pub country_code: Option<String>,
    pub region_label: Option<String>,
    pub code: String,
    pub name: String,
    pub description: Option<String>,
    pub area_typical_m2: Option<Money>,
    pub floors_typical: Option<i32>,
    pub typical_bedrooms: Option<i32>,
    pub typical_bathrooms: Option<i32>,
    pub parking_spots: Option<i32>,
    pub typical_price_min: Option<Money>,
    pub typical_price_max: Option<Money>,
    pub currency: Option<String>,
    pub construction_type: Option<String>,
    pub energy_class: Option<String>,
    pub sales_channel: Option<String>,
    pub image_url: Option<String>,
    pub tags: Stored<Vec<String>>,
    pub is_preset: bool,
    pub created_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PropertyDevHouseTypeResponse`], from `oe_property_dev_house_type_catalogue t`.
macro_rules! property_dev_house_type_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.country_code, ",
            "t.region_label, ",
            "t.code, ",
            "t.name, ",
            "t.description, ",
            "t.area_typical_m2, ",
            "t.floors_typical, ",
            "t.typical_bedrooms, ",
            "t.typical_bathrooms, ",
            "t.parking_spots, ",
            "t.typical_price_min, ",
            "t.typical_price_max, ",
            "t.currency, ",
            "t.construction_type, ",
            "t.energy_class, ",
            "t.sales_channel, ",
            "t.image_url, ",
            "t.tags::text AS tags, ",
            "t.is_preset, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use property_dev_house_type_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PriceListResponse {
    pub id: Id,
    pub development_id: Id,
    pub name: String,
    pub effective_from: String,
    pub effective_to: Option<String>,
    pub currency: String,
    pub status: String,
    pub created_by: Option<Id>,
    pub notes: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PriceListResponse`], from `oe_property_dev_price_list t`.
macro_rules! price_list_response {
    () => {
        concat!(
            "t.id, ",
            "t.development_id, ",
            "t.name, ",
            "t.effective_from, ",
            "t.effective_to, ",
            "t.currency, ",
            "t.status, ",
            "t.created_by, ",
            "t.notes, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use price_list_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PricingRuleResponse {
    pub id: Id,
    pub price_list_id: Id,
    pub name: String,
    pub rule_type: String,
    pub condition_json: Stored<Record>,
    pub adjustment_pct: Money,
    pub adjustment_fixed: Option<Money>,
    pub priority: i32,
    pub active: bool,
    pub effective_from: String,
    pub effective_to: Option<String>,
    pub max_uses: Option<i32>,
    pub times_used: i32,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PricingRuleResponse`], from `oe_property_dev_pricing_rule t`.
macro_rules! pricing_rule_response {
    () => {
        concat!(
            "t.id, ",
            "t.price_list_id, ",
            "t.name, ",
            "t.rule_type, ",
            "t.condition_json::text AS condition_json, ",
            "t.adjustment_pct, ",
            "t.adjustment_fixed, ",
            "t.priority, ",
            "t.active, ",
            "t.effective_from, ",
            "t.effective_to, ",
            "t.max_uses, ",
            "t.times_used, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use pricing_rule_response;
