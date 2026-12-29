//! Written by rust/port.py.

use oe_core::{Access, Ctx, Module, Money, Rule, State, Stop, ask, stored::Id};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct MasterScheduleResponse {
    pub id: Id,
    pub project_id: Id,
    pub name: String,
    pub baseline_date: Option<String>,
    pub planned_start: Option<String>,
    pub planned_finish: Option<String>,
    pub status: String,
    pub notes: String,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`MasterScheduleResponse`], from `oe_schedule_advanced_master_schedule t`.
macro_rules! master_schedule_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.name, ",
            "to_char(t.baseline_date, 'YYYY-MM-DD') AS baseline_date, ",
            "to_char(t.planned_start, 'YYYY-MM-DD') AS planned_start, ",
            "to_char(t.planned_finish, 'YYYY-MM-DD') AS planned_finish, ",
            "t.status, ",
            "t.notes, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use master_schedule_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PhasePlanResponse {
    pub id: Id,
    pub master_schedule_id: Id,
    pub name: String,
    pub planned_start: Option<String>,
    pub planned_finish: Option<String>,
    pub milestone_target_id: Option<Id>,
    pub pulled_status: String,
    pub pull_session_at: Option<String>,
    pub facilitator_id: Option<Id>,
    pub notes: String,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PhasePlanResponse`], from `oe_schedule_advanced_phase_plan t`.
macro_rules! phase_plan_response {
    () => {
        concat!(
            "t.id, ",
            "t.master_schedule_id, ",
            "t.name, ",
            "to_char(t.planned_start, 'YYYY-MM-DD') AS planned_start, ",
            "to_char(t.planned_finish, 'YYYY-MM-DD') AS planned_finish, ",
            "t.milestone_target_id, ",
            "t.pulled_status, ",
            oe_core::moment!("t.pull_session_at"),
            " AS pull_session_at, ",
            "t.facilitator_id, ",
            "t.notes, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use phase_plan_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct LookAheadResponse {
    pub id: Id,
    pub master_schedule_id: Id,
    pub period_start: String,
    pub period_end: String,
    pub window_weeks: i32,
    pub generated_at: Option<String>,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`LookAheadResponse`], from `oe_schedule_advanced_look_ahead t`.
macro_rules! look_ahead_response {
    () => {
        concat!(
            "t.id, ",
            "t.master_schedule_id, ",
            "to_char(t.period_start, 'YYYY-MM-DD') AS period_start, ",
            "to_char(t.period_end, 'YYYY-MM-DD') AS period_end, ",
            "t.window_weeks, ",
            oe_core::moment!("t.generated_at"),
            " AS generated_at, ",
            "t.status, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use look_ahead_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ConstraintResponse {
    pub id: Id,
    pub look_ahead_id: Option<Id>,
    pub task_ref: Id,
    pub constraint_type: String,
    pub description: String,
    pub owner_user_id: Option<Id>,
    pub target_clear_date: Option<String>,
    pub cleared_at: Option<String>,
    pub cleared_by: Option<Id>,
    pub status: String,
    pub linked_type: Option<String>,
    pub linked_id: Option<Id>,
    pub link_resolved_at: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ConstraintResponse`], from `oe_schedule_advanced_constraint t`.
macro_rules! constraint_response {
    () => {
        concat!(
            "t.id, ",
            "t.look_ahead_id, ",
            "t.task_ref, ",
            "t.constraint_type, ",
            "t.description, ",
            "t.owner_user_id, ",
            "to_char(t.target_clear_date, 'YYYY-MM-DD') AS target_clear_date, ",
            oe_core::moment!("t.cleared_at"),
            " AS cleared_at, ",
            "t.cleared_by, ",
            "t.status, ",
            "t.linked_type, ",
            "t.linked_id, ",
            oe_core::moment!("t.link_resolved_at"),
            " AS link_resolved_at, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use constraint_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WeeklyWorkPlanResponse {
    pub id: Id,
    pub master_schedule_id: Id,
    pub week_start_date: String,
    pub week_end_date: String,
    pub generated_at: Option<String>,
    pub facilitator_id: Option<Id>,
    pub status: String,
    pub ppc_percent: Option<Money>,
    pub notes: String,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`WeeklyWorkPlanResponse`], from `oe_schedule_advanced_weekly_plan t`.
macro_rules! weekly_work_plan_response {
    () => {
        concat!(
            "t.id, ",
            "t.master_schedule_id, ",
            "to_char(t.week_start_date, 'YYYY-MM-DD') AS week_start_date, ",
            "to_char(t.week_end_date, 'YYYY-MM-DD') AS week_end_date, ",
            oe_core::moment!("t.generated_at"),
            " AS generated_at, ",
            "t.facilitator_id, ",
            "t.status, ",
            "t.ppc_percent, ",
            "t.notes, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use weekly_work_plan_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CommitmentResponse {
    pub id: Id,
    pub week_plan_id: Id,
    pub task_ref: Id,
    pub worker_or_crew: String,
    pub promised_qty: Money,
    pub unit: String,
    pub planned_start: Option<String>,
    pub planned_finish: Option<String>,
    pub status: String,
    pub made_by_user_id: Option<Id>,
    pub made_at: Option<String>,
    pub completed_at: Option<String>,
    pub actual_qty: Option<Money>,
    pub subcontractor_id: Option<Id>,
    pub target_progress_pct: Option<Money>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CommitmentResponse`], from `oe_schedule_advanced_commitment t`.
macro_rules! commitment_response {
    () => {
        concat!(
            "t.id, ",
            "t.week_plan_id, ",
            "t.task_ref, ",
            "t.worker_or_crew, ",
            "t.promised_qty, ",
            "t.unit, ",
            "to_char(t.planned_start, 'YYYY-MM-DD') AS planned_start, ",
            "to_char(t.planned_finish, 'YYYY-MM-DD') AS planned_finish, ",
            "t.status, ",
            "t.made_by_user_id, ",
            oe_core::moment!("t.made_at"),
            " AS made_at, ",
            oe_core::moment!("t.completed_at"),
            " AS completed_at, ",
            "t.actual_qty, ",
            "t.subcontractor_id, ",
            "t.target_progress_pct, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use commitment_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct RNCResponse {
    pub id: Id,
    pub commitment_id: Id,
    pub category: String,
    pub description: String,
    pub recorded_at: Option<String>,
    pub recorded_by: Option<Id>,
    pub root_cause_notes: String,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`RNCResponse`], from `oe_schedule_advanced_rnc t`.
macro_rules! rncresponse {
    () => {
        concat!(
            "t.id, ",
            "t.commitment_id, ",
            "t.category, ",
            "t.description, ",
            oe_core::moment!("t.recorded_at"),
            " AS recorded_at, ",
            "t.recorded_by, ",
            "t.root_cause_notes, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use rncresponse;

/// The query of [`super::list_master_schedules`].
#[derive(Debug)]
pub struct ListMasterSchedules<'a> {
    pub offset: i64,
    pub limit: i64,
    pub status: Option<&'a str>,
}

impl<'a> ListMasterSchedules<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
            status: ask::text(ctx, "status", 0, usize::MAX)?,
        })
    }
}

/// The query of [`super::list_phase_plans`].
#[derive(Debug)]
pub struct ListPhasePlans<'a> {
    pub master_schedule_id: &'a str,
}

impl<'a> ListPhasePlans<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { master_schedule_id: ask::required(ask::id(ctx, "master_schedule_id")?)? })
    }
}

/// The query of [`super::list_look_aheads`].
#[derive(Debug)]
pub struct ListLookAheads<'a> {
    pub master_schedule_id: &'a str,
}

impl<'a> ListLookAheads<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { master_schedule_id: ask::required(ask::id(ctx, "master_schedule_id")?)? })
    }
}

/// The query of [`super::list_constraints`].
#[derive(Debug)]
pub struct ListConstraints<'a> {
    pub look_ahead_id: &'a str,
}

impl<'a> ListConstraints<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { look_ahead_id: ask::required(ask::id(ctx, "look_ahead_id")?)? })
    }
}

/// The query of [`super::list_weekly_work_plans`].
#[derive(Debug)]
pub struct ListWeeklyWorkPlans<'a> {
    pub master_schedule_id: &'a str,
    pub limit: i64,
}

impl<'a> ListWeeklyWorkPlans<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            master_schedule_id: ask::required(ask::id(ctx, "master_schedule_id")?)?,
            limit: ask::whole(ctx, "limit", 1, 520)?.unwrap_or(52),
        })
    }
}

/// The query of [`super::list_commitments`].
#[derive(Debug)]
pub struct ListCommitments<'a> {
    pub week_plan_id: &'a str,
}

impl<'a> ListCommitments<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { week_plan_id: ask::required(ask::id(ctx, "week_plan_id")?)? })
    }
}

/// The query of [`super::list_rncs`].
#[derive(Debug)]
pub struct ListRncs<'a> {
    pub commitment_id: &'a str,
}

impl<'a> ListRncs<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { commitment_id: ask::required(ask::id(ctx, "commitment_id")?)? })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_master_schedules",
            "/api/v1/schedule-advanced/master-schedules/",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            super::list_master_schedules,
        )
        .reading(|ctx| ListMasterSchedules::read(ctx).map(drop))
        .get(
            "get_master_schedule",
            "/api/v1/schedule-advanced/master-schedules/{master_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_master_schedule,
        )
        .get(
            "list_phase_plans",
            "/api/v1/schedule-advanced/phase-plans/",
            Access::SignedIn,
            State::On,
            super::list_phase_plans,
        )
        .get(
            "get_phase_plan",
            "/api/v1/schedule-advanced/phase-plans/{phase_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_phase_plan,
        )
        .get(
            "list_look_aheads",
            "/api/v1/schedule-advanced/look-aheads/",
            Access::SignedIn,
            State::On,
            super::list_look_aheads,
        )
        .get(
            "get_look_ahead",
            "/api/v1/schedule-advanced/look-aheads/{la_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_look_ahead,
        )
        .get(
            "list_constraints",
            "/api/v1/schedule-advanced/constraints/",
            Access::SignedIn,
            State::On,
            super::list_constraints,
        )
        .get(
            "get_constraint",
            "/api/v1/schedule-advanced/constraints/{cid}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_constraint,
        )
        .get(
            "list_weekly_work_plans",
            "/api/v1/schedule-advanced/weekly-work-plans/",
            Access::SignedIn,
            State::On,
            super::list_weekly_work_plans,
        )
        .get(
            "get_weekly_work_plan",
            "/api/v1/schedule-advanced/weekly-work-plans/{wp_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_weekly_work_plan,
        )
        .get(
            "list_commitments",
            "/api/v1/schedule-advanced/commitments/",
            Access::SignedIn,
            State::On,
            super::list_commitments,
        )
        .get(
            "get_commitment",
            "/api/v1/schedule-advanced/commitments/{cid}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_commitment,
        )
        .get("list_rncs", "/api/v1/schedule-advanced/rncs/", Access::SignedIn, State::On, super::list_rncs)
        .get(
            "get_rnc",
            "/api/v1/schedule-advanced/rncs/{rid}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_rnc,
        )
}
