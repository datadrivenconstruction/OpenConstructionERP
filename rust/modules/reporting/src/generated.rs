//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct KPISnapshotResponse {
    pub id: Id,
    pub project_id: Id,
    pub snapshot_date: String,
    pub cpi: Option<String>,
    pub spi: Option<String>,
    pub budget_consumed_pct: Option<String>,
    pub open_defects: i32,
    pub open_observations: i32,
    pub schedule_progress_pct: Option<String>,
    pub open_rfis: i32,
    pub open_submittals: i32,
    pub risk_score_avg: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`KPISnapshotResponse`], from `oe_reporting_kpi_snapshot t`.
macro_rules! kpisnapshot_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.snapshot_date, ",
            "t.cpi, ",
            "t.spi, ",
            "t.budget_consumed_pct, ",
            "t.open_defects, ",
            "t.open_observations, ",
            "t.schedule_progress_pct, ",
            "t.open_rfis, ",
            "t.open_submittals, ",
            "t.risk_score_avg, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use kpisnapshot_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct GeneratedReportResponse {
    pub id: Id,
    pub project_id: Id,
    pub template_id: Option<Id>,
    pub report_type: String,
    pub title: String,
    pub generated_at: String,
    pub generated_by: Option<Id>,
    pub format: String,
    pub storage_key: Option<String>,
    pub currency: Option<String>,
    pub data_snapshot: Option<Stored<Option<Record>>>,
    pub metadata: Stored<Record>,
    pub published_at: Option<String>,
    pub published_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`GeneratedReportResponse`], from `oe_reporting_generated t`.
macro_rules! generated_report_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.template_id, ",
            "t.report_type, ",
            "t.title, ",
            "t.generated_at, ",
            "t.generated_by, ",
            "t.format, ",
            "t.storage_key, ",
            "t.currency, ",
            "t.data_snapshot::text AS data_snapshot, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.published_at"),
            " AS published_at, ",
            "t.published_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use generated_report_response;

/// The query of [`super::list_kpi_history`].
#[derive(Debug)]
pub struct ListKpiHistory {
    pub offset: i64,
    pub limit: i64,
}

impl ListKpiHistory {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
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
            "list_kpi_history",
            "/api/v1/reporting/kpi/history/",
            Access::Project { permission: Some("reporting.read"), rule: Rule::Shared },
            State::On,
            super::list_kpi_history,
        )
        .reading(|ctx| ListKpiHistory::read(ctx).map(drop))
        .get(
            "list_reports",
            "/api/v1/reporting/reports/",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            super::list_reports,
        )
        .reading(|ctx| ListReports::read(ctx).map(drop))
        .get(
            "get_report",
            "/api/v1/reporting/reports/{report_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_report,
        )
}
