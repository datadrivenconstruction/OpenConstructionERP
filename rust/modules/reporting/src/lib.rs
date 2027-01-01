//! Reporting: stored figures, generated reports and the templates. The latest figures are worked out
//! and written by Python, and the files are made there.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

mod cron;
mod generated;
mod retainage;

use generated::{
    GeneratedReportResponse, KPISnapshotResponse, ListKpiHistory, ListReports, generated_report_response,
    kpisnapshot_response,
};

#[must_use]
pub fn module() -> Module {
    generated::declare(Module::new("reporting"))
        .get(
            "get_latest_kpi",
            "/api/v1/reporting/kpi/",
            Access::Project { permission: Some("reporting.read"), rule: Rule::Shared },
            State::On,
            latest_kpi,
        )
        .get(
            "list_templates",
            "/api/v1/reporting/templates/",
            Access::Permission("reporting.read"),
            State::On,
            list_templates,
        )
        .get(
            "list_scheduled_templates",
            "/api/v1/reporting/templates/scheduled/",
            Access::SignedIn,
            State::On,
            list_scheduled_templates,
        )
        .get(
            "get_po_retainage_reconciliation",
            "/api/v1/reporting/po-retainage-reconciliation/",
            Access::Project { permission: Some("reporting.read"), rule: Rule::Shared },
            State::On,
            retainage::reconciliation,
        )
        .write_body(
            "create_kpi_snapshot",
            Method::POST,
            "/api/v1/reporting/kpi/snapshot/",
            Access::ProjectInBody { permission: Some("reporting.create"), rule: Rule::Shared },
            State::On,
            create::create_kpi_snapshot,
        )
        .write_body(
            "create_template",
            Method::POST,
            "/api/v1/reporting/templates/",
            Access::Permission("reporting.create"),
            State::On,
            create::create_template,
        )
        .write_body(
            "schedule_template",
            Method::POST,
            "/api/v1/reporting/templates/{template_id}/schedule/",
            Access::NoProject {
                permission: Some("reporting.distribute"),
                reason: "the handler checks the project of the schedule",
            },
            State::On,
            create::schedule_template,
        )
        .write(
            "delete_report",
            Method::DELETE,
            "/api/v1/reporting/reports/{report_id}",
            of_report("reporting.delete"),
            State::On,
            write::delete_report,
        )
        .write(
            "publish_report",
            Method::POST,
            "/api/v1/reporting/reports/{report_id}/publish",
            of_report("reporting.distribute"),
            State::On,
            write::publish_report,
        )
        .write(
            "unpublish_report",
            Method::POST,
            "/api/v1/reporting/reports/{report_id}/unpublish",
            of_report("reporting.distribute"),
            State::On,
            write::unpublish_report,
        )
}

fn of_report(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the report" }
}

async fn list_kpi_history(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListKpiHistory::read(&ctx)?;
    let rows: Vec<KPISnapshotResponse> = sqlx::query_as(concat!(
        "SELECT ",
        kpisnapshot_response!(),
        "FROM oe_reporting_kpi_snapshot t WHERE t.project_id = $1 ORDER BY t.snapshot_date DESC, t.id \
         LIMIT $2 OFFSET $3"
    ))
    .bind(ctx.project()?)
    .bind(asked.limit)
    .bind(asked.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

/// Today's snapshot. Without one Python works the figures out and stores them.
async fn latest_kpi(ctx: Ctx, _: Principal) -> Outcome {
    let found: Option<KPISnapshotResponse> = sqlx::query_as(concat!(
        "SELECT ",
        kpisnapshot_response!(),
        "FROM oe_reporting_kpi_snapshot t WHERE t.project_id = $1 \
         AND t.snapshot_date >= to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD') ORDER BY t.snapshot_date DESC LIMIT 1"
    ))
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&found.ok_or(Stop::Forward("no snapshot of today, which Python works out"))?)
}

async fn list_reports(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListReports::read(&ctx)?;
    let rows: Vec<GeneratedReportResponse> = sqlx::query_as(concat!(
        "SELECT ",
        generated_report_response!(),
        "FROM oe_reporting_generated t WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3"
    ))
    .bind(ctx.project()?)
    .bind(asked.limit)
    .bind(asked.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_report(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<GeneratedReportResponse> = sqlx::query_as(concat!(
        "SELECT ",
        generated_report_response!(),
        "FROM oe_reporting_generated t WHERE t.id = $1"
    ))
    .bind(ctx.id("report_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such report"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

#[derive(Serialize, FromRow)]
struct Template {
    id: Id,
    name: String,
    name_translations: Option<Stored<Option<Record>>>,
    report_type: String,
    description: Option<String>,
    template_data: Stored<Record>,
    is_system: bool,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    schedule_cron: Option<String>,
    recipients: Stored<Vec<String>>,
    is_scheduled: bool,
    last_run_at: Option<String>,
    next_run_at: Option<String>,
    project_id_scope: Option<Id>,
    created_at: String,
    updated_at: String,
}

macro_rules! templates {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.name, t.name_translations::text AS name_translations, t.report_type, t.description, ",
            "t.template_data::text AS template_data, t.is_system, t.created_by, t.metadata::text AS metadata, ",
            "t.schedule_cron, t.recipients::text AS recipients, t.is_scheduled, t.last_run_at, t.next_run_at, ",
            "t.project_id_scope, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_reporting_template t ",
            $rest
        )
    };
}

async fn list_templates(ctx: Ctx, _: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(50);
    let rows: Vec<Template> = sqlx::query_as(templates!("ORDER BY t.name, t.id LIMIT $1 OFFSET $2"))
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

/// A schedule bound to a project is shown to its owner and to an administrator.
async fn list_scheduled_templates(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Template> = sqlx::query_as(templates!(
        "WHERE t.schedule_cron IS NOT NULL AND ($1 OR t.project_id_scope IS NULL \
         OR t.project_id_scope IN (SELECT p.id FROM oe_projects_project p WHERE p.owner_id = $2)) \
         ORDER BY t.next_run_at ASC NULLS LAST, t.id"
    ))
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

// Last, so that the macros above are in scope.
mod create;
mod write;
