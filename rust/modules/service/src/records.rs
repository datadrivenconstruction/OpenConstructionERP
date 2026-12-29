//! Written with the record writer of rust/port.py; `items` of a work order is added by hand.

use oe_core::{
    Money,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ServiceContractResponse {
    pub id: Id,
    pub customer_id: Id,
    pub project_id: Option<Id>,
    pub contract_number: String,
    pub title: String,
    pub description: String,
    pub period_start: String,
    pub period_end: String,
    pub sla_definition_id: Option<Id>,
    pub sla_tier: String,
    pub status: String,
    pub value: Money,
    pub currency: String,
    pub auto_renew: bool,
    pub created_by: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ServiceContractResponse`], from `oe_service_contract t`.
macro_rules! service_contract_response {
    () => {
        concat!(
            "t.id, ",
            "t.customer_id, ",
            "t.project_id, ",
            "t.contract_number, ",
            "t.title, ",
            "t.description, ",
            "t.period_start, ",
            "t.period_end, ",
            "t.sla_definition_id, ",
            "t.sla_tier, ",
            "t.status, ",
            "t.value, ",
            "t.currency, ",
            "t.auto_renew, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use service_contract_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ServiceAssetResponse {
    pub id: Id,
    pub contract_id: Id,
    pub asset_tag: Option<String>,
    pub asset_type: String,
    pub name: String,
    pub location: Option<String>,
    pub manufacturer: Option<String>,
    pub model: Option<String>,
    pub serial: Option<String>,
    pub install_date: Option<String>,
    pub warranty_until: Option<String>,
    pub status: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ServiceAssetResponse`], from `oe_service_asset t`.
macro_rules! service_asset_response {
    () => {
        concat!(
            "t.id, ",
            "t.contract_id, ",
            "t.asset_tag, ",
            "t.asset_type, ",
            "t.name, ",
            "t.location, ",
            "t.manufacturer, ",
            "t.model, ",
            "t.serial, ",
            "t.install_date, ",
            "t.warranty_until, ",
            "t.status, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use service_asset_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ServiceTicketResponse {
    pub id: Id,
    pub contract_id: Id,
    pub asset_id: Option<Id>,
    pub ticket_number: String,
    pub title: String,
    pub description: String,
    pub priority: String,
    pub reported_at: String,
    pub sla_due_at: Option<String>,
    pub response_due_at: Option<String>,
    pub resolution_due_at: Option<String>,
    pub awaiting_customer_since: Option<String>,
    pub status: String,
    pub source: String,
    pub reported_by: Option<String>,
    pub assigned_to: Option<String>,
    pub resolved_at: Option<String>,
    pub closed_at: Option<String>,
    pub sla_breach_notified_at: Option<String>,
    pub sla_breached_at: Option<String>,
    pub recurring_schedule_id: Option<Id>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ServiceTicketResponse`], from `oe_service_ticket t`.
macro_rules! service_ticket_response {
    () => {
        concat!(
            "t.id, ",
            "t.contract_id, ",
            "t.asset_id, ",
            "t.ticket_number, ",
            "t.title, ",
            "t.description, ",
            "t.priority, ",
            "t.reported_at, ",
            "t.sla_due_at, ",
            "t.response_due_at, ",
            "t.resolution_due_at, ",
            "t.awaiting_customer_since, ",
            "t.status, ",
            "t.source, ",
            "t.reported_by, ",
            "t.assigned_to, ",
            "t.resolved_at, ",
            "t.closed_at, ",
            "t.sla_breach_notified_at, ",
            "t.sla_breached_at, ",
            "t.recurring_schedule_id, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use service_ticket_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WorkOrderResponse {
    pub id: Id,
    pub ticket_id: Id,
    pub work_order_number: String,
    pub scheduled_for: Option<String>,
    pub technician_id: Option<String>,
    pub status: String,
    pub debrief_summary: String,
    pub customer_signature: Option<String>,
    pub billed_amount: Money,
    pub currency: String,
    pub completed_at: Option<String>,
    pub billed_at: Option<String>,
    #[sqlx(skip)]
    pub items: Vec<WorkOrderItemResponse>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`WorkOrderResponse`], from `oe_service_work_order t`.
macro_rules! work_order_response {
    () => {
        concat!(
            "t.id, ",
            "t.ticket_id, ",
            "t.work_order_number, ",
            "t.scheduled_for, ",
            "t.technician_id, ",
            "t.status, ",
            "t.debrief_summary, ",
            "t.customer_signature, ",
            "t.billed_amount, ",
            "t.currency, ",
            "t.completed_at, ",
            "t.billed_at, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use work_order_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WorkOrderItemResponse {
    pub id: Id,
    pub work_order_id: Id,
    pub item_type: String,
    pub description: String,
    pub quantity: Money,
    pub unit: String,
    pub unit_rate: Money,
    pub total: Money,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`WorkOrderItemResponse`], from `oe_service_work_order_item t`.
macro_rules! work_order_item_response {
    () => {
        concat!(
            "t.id, ",
            "t.work_order_id, ",
            "t.item_type, ",
            "t.description, ",
            "t.quantity, ",
            "t.unit, ",
            "t.unit_rate, ",
            "t.total, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use work_order_item_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ServiceScheduleResponse {
    pub id: Id,
    pub asset_id: Id,
    pub frequency: String,
    pub next_due_date: String,
    pub last_completed_at: Option<String>,
    pub checklist_template_id: Option<Id>,
    pub is_active: bool,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ServiceScheduleResponse`], from `oe_service_schedule t`.
macro_rules! service_schedule_response {
    () => {
        concat!(
            "t.id, ",
            "t.asset_id, ",
            "t.frequency, ",
            "t.next_due_date, ",
            "t.last_completed_at, ",
            "t.checklist_template_id, ",
            "t.is_active, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use service_schedule_response;
