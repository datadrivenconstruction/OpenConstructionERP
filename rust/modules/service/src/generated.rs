//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct AssetChecklistResponse {
    pub id: Id,
    pub name: String,
    pub description: String,
    pub asset_type: Option<String>,
    pub items: Stored<Vec<Record>>,
    pub is_active: bool,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`AssetChecklistResponse`], from `oe_service_checklist t`.
macro_rules! asset_checklist_response {
    () => {
        concat!(
            "t.id, ",
            "t.name, ",
            "t.description, ",
            "t.asset_type, ",
            "t.items::text AS items, ",
            "t.is_active, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use asset_checklist_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct RecurringScheduleResponse {
    pub id: Id,
    pub project_id: Option<Id>,
    pub contract_id: Option<Id>,
    pub name: String,
    pub rrule: String,
    pub template_ticket_data: Stored<Record>,
    pub next_run_at: Option<String>,
    pub last_run_at: Option<String>,
    pub enabled: bool,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`RecurringScheduleResponse`], from `oe_service_recurring_schedule t`.
macro_rules! recurring_schedule_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.contract_id, ",
            "t.name, ",
            "t.rrule, ",
            "t.template_ticket_data::text AS template_ticket_data, ",
            "t.next_run_at, ",
            "t.last_run_at, ",
            "t.enabled, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use recurring_schedule_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SLADefinitionResponse {
    pub id: Id,
    pub name: String,
    pub description: String,
    pub response_time_minutes: i32,
    pub resolution_time_minutes: i32,
    pub severity_levels: Stored<Record>,
    pub is_active: bool,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SLADefinitionResponse`], from `oe_service_sla_definition t`.
macro_rules! sladefinition_response {
    () => {
        concat!(
            "t.id, ",
            "t.name, ",
            "t.description, ",
            "t.response_time_minutes, ",
            "t.resolution_time_minutes, ",
            "t.severity_levels::text AS severity_levels, ",
            "t.is_active, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use sladefinition_response;

/// The query of [`super::list_checklists`].
#[derive(Debug)]
pub struct ListChecklists<'a> {
    pub asset_type: Option<&'a str>,
    pub active_only: bool,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListChecklists<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            asset_type: ask::text(ctx, "asset_type", 0, usize::MAX)?,
            active_only: ask::flag(ctx, "active_only")?.unwrap_or(false),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
        })
    }
}

/// The query of [`super::list_slas`].
#[derive(Debug)]
pub struct ListSlas {
    pub active_only: bool,
    pub offset: i64,
    pub limit: i64,
}

impl ListSlas {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            active_only: ask::flag(ctx, "active_only")?.unwrap_or(false),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_checklists",
            "/api/v1/service/checklists/",
            Access::Permission("service.read"),
            State::On,
            super::list_checklists,
        )
        .get(
            "get_checklist",
            "/api/v1/service/checklists/{checklist_id}",
            Access::NoProject { permission: Some("service.read"), reason: "the record belongs to no project" },
            State::On,
            super::get_checklist,
        )
        .get(
            "get_recurring_schedule",
            "/api/v1/service/recurring-schedules/{schedule_id}",
            Access::NoProject {
                permission: Some("service.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_recurring_schedule,
        )
        .get(
            "list_slas",
            "/api/v1/service/sla-definitions/",
            Access::Permission("service.read"),
            State::On,
            super::list_slas,
        )
        .get(
            "get_sla",
            "/api/v1/service/sla-definitions/{sla_id}",
            Access::NoProject { permission: Some("service.read"), reason: "the record belongs to no project" },
            State::On,
            super::get_sla,
        )
}
