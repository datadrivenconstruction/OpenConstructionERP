//! BI dashboards: the KPI definitions, dashboards, saved reports, schedules and filters a caller sees.
//! Anything that computes a figure stays in Python. The writes are in files of their own.

mod definitions;
mod figures;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

mod schedule;
mod sets;
mod widgets;
mod write;

const NAMED: &str = "the handler checks the project named in the query";

#[must_use]
pub fn module() -> Module {
    let reports_of = Access::NoProject { permission: Some("bi.report.read"), reason: NAMED };
    let filters_of = Access::NoProject { permission: Some("bi.filter.read"), reason: NAMED };
    let kpis_of = Access::NoProject { permission: Some("bi.kpi.read"), reason: NAMED };
    let dashboards_of = Access::NoProject { permission: Some("bi.dashboard.read"), reason: NAMED };
    let module = Module::new("bi_dashboards")
        .shipped(
            "get_dashboard_templates",
            "/api/v1/bi-dashboards/dashboard-templates",
            Access::Permission("bi.dashboard.read"),
        )
        .shipped("get_widget_types", "/api/v1/bi-dashboards/widget-types", Access::Permission("bi.dashboard.read"))
        .shipped("kpi_spec_catalog", "/api/v1/bi-dashboards/kpis/spec-catalog", Access::Permission("bi.kpi.read"))
        .shipped("performance_presets", "/api/v1/bi-dashboards/performance/presets", Access::Permission("bi.kpi.read"))
        .get("kpis", "/api/v1/bi-dashboards/kpis", kpis_of, State::On, kpis)
        .reading(|ctx| named(ctx).map(drop))
        .get("dashboards", "/api/v1/bi-dashboards/dashboards", dashboards_of, State::On, dashboards)
        .reading(|ctx| named(ctx).map(drop))
        .get("reports", "/api/v1/bi-dashboards/reports", reports_of, State::On, reports)
        .reading(|ctx| named(ctx).map(drop))
        .get("schedules", "/api/v1/bi-dashboards/report-schedules", reports_of, State::On, schedules)
        .reading(|ctx| named(ctx).map(drop))
        .get("saved_filters", "/api/v1/bi-dashboards/saved-filters", filters_of, State::On, filters)
        .reading(|ctx| named(ctx).map(drop))
        .get(
            "list_alerts",
            "/api/v1/bi-dashboards/alerts",
            Access::Permission("bi.alert.read"),
            State::On,
            figures::alerts,
        )
        .get("kpi_history", "/api/v1/bi-dashboards/kpis/{code}/history", kpis_of, State::On, figures::history)
        .reading(|ctx| figures::History::read(ctx).map(drop))
        .get(
            "list_benchmark_sets",
            "/api/v1/bi-dashboards/performance/benchmark-sets",
            Access::Permission("bi.kpi.read"),
            State::On,
            figures::benchmark_sets,
        )
        .reading(|ctx| figures::page(ctx).map(drop))
        .get(
            "get_benchmark_set",
            "/api/v1/bi-dashboards/performance/benchmark-sets/{set_id}",
            Access::NoProject { permission: Some("bi.kpi.read"), reason: "a set belongs to a person, not a project" },
            State::On,
            figures::benchmark_set,
        )
        .get(
            "performance_cohort_options",
            "/api/v1/bi-dashboards/performance/cohort-options",
            Access::Permission("bi.kpi.read"),
            State::On,
            figures::cohort_options,
        );
    widgets::routes(sets::routes(schedule::routes(write::routes(module))))
}

/// The project in the query, if one is named.
fn named(ctx: &Ctx) -> Result<Option<&str>, Stop> {
    ask::id(ctx, "project_id")
}

#[derive(Serialize, FromRow)]
struct Kpi {
    id: Id,
    code: String,
    name: String,
    description: String,
    formula_ref: String,
    source_modules: Stored<Vec<String>>,
    unit: String,
    target_default: Option<String>,
    aggregation: String,
    category: String,
    is_system: bool,
    spec_json: Stored<Record>,
    project_id: Option<Id>,
    scope: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Dashboard {
    id: Id,
    name: String,
    description: String,
    owner_user_id: Option<Id>,
    scope: String,
    role_ref: Option<String>,
    project_id: Option<Id>,
    layout_json: Stored<Record>,
    is_default: bool,
    refresh_interval_seconds: i32,
    cross_filter_enabled: bool,
    created_at: String,
    updated_at: String,
}

/// $1 the category or nothing, $2 the project or nothing. Every definition is listed.
const KPIS: &str = concat!(
    "SELECT k.id, k.code, k.name, k.description, k.formula_ref, k.source_modules::text AS source_modules, k.unit, ",
    "k.target_default::text AS target_default, k.aggregation, k.category, k.is_system, ",
    "k.spec_json::text AS spec_json, k.project_id, k.scope, ",
    moment!("k.created_at"),
    " AS created_at, ",
    moment!("k.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_kpi_definition k WHERE ($1::text IS NULL OR k.category = $1) ",
    "AND ($2::text IS NULL OR k.project_id = $2 OR k.project_id IS NULL) ORDER BY k.code"
);

/// $1 the caller, $2 the project or nothing.
const DASHBOARDS: &str = concat!(
    "SELECT d.id, d.name, d.description, d.owner_user_id, d.scope, d.role_ref, d.project_id, ",
    "d.layout_json::text AS layout_json, d.is_default, d.refresh_interval_seconds, d.cross_filter_enabled, ",
    moment!("d.created_at"),
    " AS created_at, ",
    moment!("d.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_dashboard d ",
    "WHERE (d.owner_user_id = $1 OR d.scope IN ('global', 'role')) ",
    "AND ($2::text IS NULL OR d.project_id = $2 OR d.project_id IS NULL) ORDER BY d.scope, d.name"
);

#[derive(Serialize, FromRow)]
struct Report {
    id: Id,
    code: String,
    name: String,
    description: String,
    owner_user_id: Option<Id>,
    source_modules: Stored<Vec<String>>,
    query_spec_json: Stored<Record>,
    output_format: String,
    template_ref: Option<String>,
    scope: String,
    project_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Schedule {
    id: Id,
    report_definition_id: Id,
    frequency: String,
    day_of_week: Option<i32>,
    day_of_month: Option<i32>,
    time_of_day: String,
    timezone: String,
    recipients_json: Stored<Vec<Record>>,
    enabled: bool,
    last_run_at: Option<String>,
    next_run_at: Option<String>,
    filter_overrides_json: Stored<Record>,
    project_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Filter {
    id: Id,
    name: String,
    owner_user_id: Option<Id>,
    scope: String,
    module: String,
    filter_json: Stored<Record>,
    is_default: bool,
    shared_with_user_ids_json: Stored<Vec<String>>,
    project_id: Option<Id>,
    created_at: String,
}

/// $1 the caller, $2 the project or nothing.
const REPORTS: &str = concat!(
    "SELECT r.id, r.code, r.name, r.description, r.owner_user_id, r.source_modules::text AS source_modules, ",
    "r.query_spec_json::text AS query_spec_json, r.output_format, r.template_ref, r.scope, r.project_id, ",
    moment!("r.created_at"),
    " AS created_at, ",
    moment!("r.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_report_definition r ",
    "WHERE (r.owner_user_id = $1 OR r.scope IN ('global', 'role')) ",
    "AND ($2::text IS NULL OR r.project_id = $2 OR r.project_id IS NULL) ORDER BY r.code"
);

/// A schedule is seen with its report, and both have to fit the project.
const SCHEDULES: &str = concat!(
    "SELECT s.id, s.report_definition_id, s.frequency, s.day_of_week, s.day_of_month, s.time_of_day, s.timezone, ",
    "s.recipients_json::text AS recipients_json, s.enabled, ",
    moment!("s.last_run_at"),
    " AS last_run_at, ",
    moment!("s.next_run_at"),
    " AS next_run_at, s.filter_overrides_json::text AS filter_overrides_json, s.project_id, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_report_schedule s ",
    "JOIN oe_bi_dashboards_report_definition r ON r.id = s.report_definition_id ",
    "WHERE (r.owner_user_id = $1 OR r.scope IN ('global', 'role')) ",
    "AND ($2::text IS NULL OR r.project_id = $2 OR r.project_id IS NULL) ",
    "AND ($2::text IS NULL OR s.project_id = $2 OR s.project_id IS NULL) ",
    "ORDER BY s.next_run_at ASC NULLS LAST"
);

/// The caller's own and the common filters first, then those shared by name. $3 the module or nothing.
const FILTERS: &str = concat!(
    "SELECT f.id, f.name, f.owner_user_id, f.scope, f.module, f.filter_json::text AS filter_json, f.is_default, ",
    "f.shared_with_user_ids_json::text AS shared_with_user_ids_json, f.project_id, ",
    moment!("f.created_at"),
    " AS created_at FROM oe_bi_dashboards_saved_filter f ",
    "WHERE (f.owner_user_id = $1 OR f.scope IN ('global', 'role') ",
    "OR f.shared_with_user_ids_json::jsonb @> to_jsonb($1::text)) ",
    "AND ($2::text IS NULL OR f.project_id = $2 OR f.project_id IS NULL) ",
    "AND ($3::text IS NULL OR f.module = $3) ",
    "ORDER BY coalesce(f.owner_user_id = $1 OR f.scope IN ('global', 'role'), false) DESC, f.name"
);

/// The project of the query after the caller has been let into it.
async fn opened<'a>(ctx: &'a Ctx, user: &Principal) -> Result<Option<&'a str>, Stop> {
    let project = named(ctx)?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    Ok(project)
}

async fn listed<T>(ctx: &Ctx, user: &Principal, query: &'static str) -> Result<Vec<T>, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let project = opened(ctx, user).await?;
    sqlx::query_as(query).bind(&user.id).bind(project).fetch_all(&ctx.pool).await.map_err(failed)
}

async fn kpis(ctx: Ctx, user: Principal) -> Outcome {
    let project = opened(&ctx, &user).await?;
    let rows: Vec<Kpi> =
        sqlx::query_as(KPIS).bind(ctx.query("category")).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn dashboards(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&listed::<Dashboard>(&ctx, &user, DASHBOARDS).await?)
}

async fn reports(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&listed::<Report>(&ctx, &user, REPORTS).await?)
}

async fn schedules(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&listed::<Schedule>(&ctx, &user, SCHEDULES).await?)
}

async fn filters(ctx: Ctx, user: Principal) -> Outcome {
    let project = opened(&ctx, &user).await?;
    let rows: Vec<Filter> = sqlx::query_as(FILTERS)
        .bind(&user.id)
        .bind(project)
        .bind(ctx.query("module"))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}
