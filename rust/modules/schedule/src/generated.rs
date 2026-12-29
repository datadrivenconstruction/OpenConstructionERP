//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ScheduleResponse {
    pub id: Id,
    pub project_id: Id,
    pub name: String,
    pub schedule_type: String,
    pub description: String,
    pub start_date: Option<String>,
    pub end_date: Option<String>,
    pub status: String,
    pub data_date: Option<String>,
    pub created_by: Option<Id>,
    #[serde(rename = "metadata_")]
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ScheduleResponse`], from `oe_schedule_schedule t`.
macro_rules! schedule_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.name, ",
            "t.schedule_type, ",
            "t.description, ",
            "t.start_date, ",
            "t.end_date, ",
            "t.status, ",
            "t.data_date, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use schedule_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct BaselineResponse {
    pub id: Id,
    pub schedule_id: Option<Id>,
    pub project_id: Id,
    pub name: String,
    pub baseline_date: String,
    pub snapshot_data: Stored<Record>,
    pub is_active: bool,
    pub created_by: Option<Id>,
    #[serde(rename = "metadata_")]
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`BaselineResponse`], from `oe_schedule_baseline t`.
macro_rules! baseline_response {
    () => {
        concat!(
            "t.id, ",
            "t.schedule_id, ",
            "t.project_id, ",
            "t.name, ",
            "t.baseline_date, ",
            "t.snapshot_data::text AS snapshot_data, ",
            "t.is_active, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use baseline_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ProgressUpdateResponse {
    pub id: Id,
    pub project_id: Id,
    pub activity_id: Option<Id>,
    pub update_date: String,
    pub progress_pct: Option<String>,
    pub actual_start: Option<String>,
    pub actual_finish: Option<String>,
    pub remaining_duration: Option<String>,
    pub notes: Option<String>,
    pub status: String,
    pub submitted_by: Option<Id>,
    pub approved_by: Option<Id>,
    #[serde(rename = "metadata_")]
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ProgressUpdateResponse`], from `oe_schedule_progress t`.
macro_rules! progress_update_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.activity_id, ",
            "t.update_date, ",
            "t.progress_pct, ",
            "t.actual_start, ",
            "t.actual_finish, ",
            "t.remaining_duration, ",
            "t.notes, ",
            "t.status, ",
            "t.submitted_by, ",
            "t.approved_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use progress_update_response;

#[derive(Debug, Serialize)]
pub struct ScheduleListResponse {
    pub items: Vec<ScheduleResponse>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::list_schedules`].
#[derive(Debug)]
pub struct ListSchedules<'a> {
    pub offset: i64,
    pub limit: i64,
    pub archive_state: &'a str,
}

impl<'a> ListSchedules<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            archive_state: ask::one_of(ctx, "archive_state", &["current", "archived", "all"])?.unwrap_or("current"),
        })
    }
}

/// The query of [`super::list_progress_updates`].
#[derive(Debug)]
pub struct ListProgressUpdates<'a> {
    pub activity_id: Option<&'a str>,
}

impl<'a> ListProgressUpdates<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { activity_id: ask::id(ctx, "activity_id")? })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_schedules",
            "/api/v1/schedule/schedules/",
            Access::Project { permission: Some("schedule.read"), rule: Rule::Shared },
            State::On,
            super::list_schedules,
        )
        .reading(|ctx| ListSchedules::read(ctx).map(drop))
        .get(
            "list_baselines",
            "/api/v1/schedule/baselines/",
            Access::Project { permission: Some("schedule.read"), rule: Rule::Shared },
            State::On,
            super::list_baselines,
        )
        .get(
            "get_baseline",
            "/api/v1/schedule/baselines/{baseline_id}",
            Access::NoProject {
                permission: Some("schedule.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_baseline,
        )
        .get(
            "list_progress_updates",
            "/api/v1/schedule/progress-updates/",
            Access::Project { permission: Some("schedule.read"), rule: Rule::Shared },
            State::On,
            super::list_progress_updates,
        )
        .reading(|ctx| ListProgressUpdates::read(ctx).map(drop))
        .get(
            "get_progress_update",
            "/api/v1/schedule/progress-updates/{update_id}",
            Access::NoProject {
                permission: Some("schedule.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_progress_update,
        )
}
