//! Cost-value reconciliation: the monthly reports and their lines, the cashflow points and the
//! payment applications, and the writes to them. The WBS rollup carries validation findings
//! and stays in Python.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, json,
    page::PageQuery,
    projects,
    stored::{Id, failed},
};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

mod cash;

const WRITE: Option<&str> = Some("cvr.write");
const POINT: &str = "/api/v1/cvr/cashflow/{point_id}";

fn held() -> Access {
    Access::NoProject { permission: WRITE, reason: "the handler checks the project of the record" }
}

#[must_use]
pub fn module() -> Module {
    let read = "cvr.read";
    let of_project = Access::Project { permission: Some(read), rule: Rule::Shared };
    let by_record =
        Access::NoProject { permission: Some(read), reason: "the handler checks the project of the record" };
    write_more::routes(Module::new("cvr"))
        .write_body(
            "create_report",
            Method::POST,
            "/api/v1/cvr/reports/",
            Access::ProjectInBody { permission: WRITE, rule: Rule::Shared },
            State::On,
            write::create_report,
        )
        .write_body(
            "update_report",
            Method::PATCH,
            "/api/v1/cvr/reports/{report_id}",
            held(),
            State::On,
            write::update_report,
        )
        .write(
            "finalize_report",
            Method::POST,
            "/api/v1/cvr/reports/{report_id}/finalize/",
            Access::NoProject {
                permission: Some("cvr.finalize"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            write::finalize_report,
        )
        .write(
            "delete_report",
            Method::DELETE,
            "/api/v1/cvr/reports/{report_id}",
            held(),
            State::On,
            write::delete_report,
        )
        .write_body(
            "create_line",
            Method::POST,
            "/api/v1/cvr/reports/{report_id}/lines/",
            held(),
            State::On,
            write::create_line,
        )
        .write("delete_line", Method::DELETE, "/api/v1/cvr/lines/{line_id}", held(), State::On, write::delete_line)
        .write_body(
            "create_cashflow_point",
            Method::POST,
            "/api/v1/cvr/cashflow/",
            Access::ProjectInBody { permission: WRITE, rule: Rule::Shared },
            State::On,
            write::create_point,
        )
        .write_body("update_cashflow_point", Method::PATCH, POINT, held(), State::On, write::update_point)
        .write("delete_cashflow_point", Method::DELETE, POINT, held(), State::On, write::delete_point)
        .write(
            "delete_payment_application",
            Method::DELETE,
            "/api/v1/cvr/payment-applications/{app_id}",
            held(),
            State::On,
            write::delete_application,
        )
        .get("get_report", "/api/v1/cvr/reports/{report_id}", by_record, State::On, report)
        .get("get_report_summary", "/api/v1/cvr/reports/{report_id}/summary/", by_record, State::On, summary)
        .get("list_lines", "/api/v1/cvr/reports/{report_id}/lines/", by_record, State::On, lines)
        .get("get_line", "/api/v1/cvr/lines/{line_id}", by_record, State::On, line)
        .get("cashflow_series", "/api/v1/cvr/cashflow/series/", of_project, State::On, cash::series)
        .get("get_cashflow_point", "/api/v1/cvr/cashflow/{point_id}", by_record, State::On, cash::point)
        .get("list_progress_claim_options", "/api/v1/cvr/progress-claims/", of_project, State::On, cash::claims)
        .get(
            "get_payment_application",
            "/api/v1/cvr/payment-applications/{app_id}",
            by_record,
            State::On,
            cash::application,
        )
        .get("list_reports", "/api/v1/cvr/reports", of_project, State::On, reports)
        .get("list_reports_slash", "/api/v1/cvr/reports/", of_project, State::On, reports)
        .get("list_cashflow_points", "/api/v1/cvr/cashflow", of_project, State::On, cash::points)
        .get("list_cashflow_points_slash", "/api/v1/cvr/cashflow/", of_project, State::On, cash::points)
        .get("list_payment_applications", "/api/v1/cvr/payment-applications", of_project, State::On, cash::applications)
        .get(
            "list_payment_applications_slash",
            "/api/v1/cvr/payment-applications/",
            of_project,
            State::On,
            cash::applications,
        )
}

/// A stored money figure, which is read as text so that its places stay as stored.
fn amount(text: &str) -> Result<Decimal, Stop> {
    Decimal::from_str_exact(text).map_err(|_| Stop::Forward("a figure that is no decimal"))
}

/// Python's `quantize` to cents, halves away from zero, a negative zero keeping its sign.
fn q2(value: Decimal) -> String {
    let mut cents = value.round_dp_with_strategy(2, RoundingStrategy::MidpointAwayFromZero);
    if cents.is_zero() {
        return if value < Decimal::ZERO { "-0.00".to_owned() } else { "0.00".to_owned() };
    }
    cents.rescale(2);
    cents.to_string()
}

/// The advisory flags of a forecast below the position to date.
fn flags(cost: Decimal, value: Decimal, forecast_cost: Decimal, forecast_value: Decimal) -> Vec<&'static str> {
    let mut flags = Vec::new();
    if forecast_cost < cost {
        flags.push("forecast_cost_below_cost_to_date");
    }
    if forecast_value < value {
        flags.push("forecast_value_below_value_to_date");
    }
    flags
}

async fn checked(ctx: &Ctx, user: &Principal, project: &str) -> Result<(), Stop> {
    projects::check(&ctx.pool, project, user, Rule::Shared).await
}

const MISSING: Stop = Stop::Forward("Python translates this refusal");

#[derive(FromRow)]
struct ReportRow {
    id: Id,
    project_id: String,
    period: String,
    title: Option<String>,
    status: String,
    currency: String,
    notes: Option<String>,
    line_count: i64,
    created_by: Option<String>,
    metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Report {
    id: Id,
    project_id: String,
    period: String,
    title: Option<String>,
    status: String,
    currency: String,
    notes: Option<String>,
    line_count: i64,
    created_by: Option<String>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

impl ReportRow {
    fn out(self) -> Result<Report, Stop> {
        Ok(Report {
            metadata: json::record(&self.metadata)?,
            id: self.id,
            project_id: self.project_id,
            period: self.period,
            title: self.title,
            status: self.status,
            currency: self.currency,
            notes: self.notes,
            line_count: self.line_count,
            created_by: self.created_by,
            created_at: self.created_at,
            updated_at: self.updated_at,
        })
    }
}

macro_rules! report_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, period, title, status, currency, notes, \
             (SELECT count(*) FROM oe_cvr_line l WHERE l.report_id = r.id) AS line_count, created_by, \
             metadata::text AS metadata, ",
            oe_core::moment!("r.created_at"),
            " AS created_at, ",
            oe_core::moment!("r.updated_at"),
            " AS updated_at FROM oe_cvr_report r ",
            $tail
        )
    };
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
}

async fn reports(ctx: Ctx, _: Principal) -> Outcome {
    let cut = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let (project, status) = (ctx.project()?, ctx.query("status"));
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_cvr_report WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)",
    )
    .bind(project)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let rows: Vec<ReportRow> = sqlx::query_as(report_sql!(
        "WHERE project_id = $1 AND ($2::text IS NULL OR status = $2) ORDER BY r.period DESC LIMIT $3 OFFSET $4"
    ))
    .bind(project)
    .bind(status)
    .bind(cut.limit)
    .bind(cut.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items = rows.into_iter().map(ReportRow::out).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&Listed { items, total })
}

/// The report of the path, once the caller may see its project.
async fn one_report(ctx: &Ctx, user: &Principal, id: &str) -> Result<ReportRow, Stop> {
    let row: Option<ReportRow> =
        sqlx::query_as(report_sql!("WHERE id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(MISSING)?;
    checked(ctx, user, &row.project_id).await?;
    Ok(row)
}

async fn report(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("report_id")?;
    Reply::json(&one_report(&ctx, &user, id).await?.out()?)
}

#[derive(FromRow)]
struct LineRow {
    id: Id,
    report_id: String,
    cost_code: String,
    wbs_id: Option<Id>,
    description: String,
    cost_to_date: String,
    value_to_date: String,
    accruals: String,
    forecast_cost: String,
    forecast_value: String,
    budget_cost: String,
    committed_cost: String,
    sort_order: i32,
    metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Line {
    id: Id,
    report_id: String,
    cost_code: String,
    wbs_id: Option<Id>,
    description: String,
    cost_to_date: String,
    value_to_date: String,
    accruals: String,
    forecast_cost: String,
    forecast_value: String,
    budget_cost: String,
    committed_cost: String,
    sort_order: i32,
    margin_to_date: String,
    forecast_margin: String,
    flags: Vec<&'static str>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

impl LineRow {
    fn out(self) -> Result<Line, Stop> {
        let (cost, value) = (amount(&self.cost_to_date)?, amount(&self.value_to_date)?);
        let (forecast_cost, forecast_value) = (amount(&self.forecast_cost)?, amount(&self.forecast_value)?);
        Ok(Line {
            margin_to_date: q2(value - cost),
            forecast_margin: q2(forecast_value - forecast_cost),
            flags: flags(cost, value, forecast_cost, forecast_value),
            metadata: json::record(&self.metadata)?,
            id: self.id,
            report_id: self.report_id,
            cost_code: self.cost_code,
            wbs_id: self.wbs_id,
            description: self.description,
            cost_to_date: self.cost_to_date,
            value_to_date: self.value_to_date,
            accruals: self.accruals,
            forecast_cost: self.forecast_cost,
            forecast_value: self.forecast_value,
            budget_cost: self.budget_cost,
            committed_cost: self.committed_cost,
            sort_order: self.sort_order,
            created_at: self.created_at,
            updated_at: self.updated_at,
        })
    }
}

macro_rules! line_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, report_id, cost_code, wbs_id, description, cost_to_date::text AS cost_to_date, \
             value_to_date::text AS value_to_date, accruals::text AS accruals, \
             forecast_cost::text AS forecast_cost, forecast_value::text AS forecast_value, \
             budget_cost::text AS budget_cost, committed_cost::text AS committed_cost, sort_order, \
             metadata::text AS metadata, ",
            oe_core::moment!("l.created_at"),
            " AS created_at, ",
            oe_core::moment!("l.updated_at"),
            " AS updated_at FROM oe_cvr_line l ",
            $tail
        )
    };
}

mod write;
// Declared after the SQL macros, which it uses.
mod write_more;

async fn of_report(ctx: &Ctx, id: &str) -> Result<Vec<LineRow>, Stop> {
    sqlx::query_as(line_sql!("WHERE report_id = $1 ORDER BY l.sort_order, l.created_at"))
        .bind(id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

async fn lines(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("report_id")?;
    one_report(&ctx, &user, id).await?;
    let rows = of_report(&ctx, id).await?;
    Reply::json(&rows.into_iter().map(LineRow::out).collect::<Result<Vec<_>, _>>()?)
}

async fn line(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<LineRow> = sqlx::query_as(line_sql!("WHERE id = $1"))
        .bind(ctx.id("line_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(MISSING)?;
    one_report(&ctx, &user, &row.report_id).await?;
    Reply::json(&row.out()?)
}

#[derive(Serialize)]
struct Summary {
    report_id: Id,
    project_id: String,
    period: String,
    status: String,
    currency: String,
    line_count: usize,
    total_cost_to_date: String,
    total_value_to_date: String,
    total_accruals: String,
    total_forecast_cost: String,
    total_forecast_value: String,
    total_budget_cost: String,
    total_committed_cost: String,
    margin_to_date: String,
    forecast_margin: String,
    margin_to_date_pct: String,
    forecast_margin_pct: String,
    warnings: Vec<String>,
}

/// Margin over its value base in percent, zero when the base is not positive.
fn percent(margin: Decimal, base: Decimal) -> Result<Decimal, Stop> {
    if base <= Decimal::ZERO {
        return Ok(Decimal::ZERO);
    }
    let share = margin.checked_div(base).and_then(|share| share.checked_mul(Decimal::ONE_HUNDRED));
    share.ok_or(Stop::Forward("a percentage out of range"))
}

async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("report_id")?;
    let report = one_report(&ctx, &user, id).await?;
    let lines = of_report(&ctx, id).await?;
    // cost, value, accruals, forecast cost, forecast value, budget, committed
    let mut totals = [Decimal::ZERO; 7];
    let mut warnings = Vec::new();
    for line in &lines {
        let figures = [
            amount(&line.cost_to_date)?,
            amount(&line.value_to_date)?,
            amount(&line.accruals)?,
            amount(&line.forecast_cost)?,
            amount(&line.forecast_value)?,
            amount(&line.budget_cost)?,
            amount(&line.committed_cost)?,
        ];
        for (total, figure) in totals.iter_mut().zip(figures) {
            *total = total.checked_add(figure).ok_or(Stop::Forward("a total out of range"))?;
        }
        for flag in flags(figures[0], figures[1], figures[3], figures[4]) {
            warnings.push(if line.cost_code.is_empty() {
                flag.to_owned()
            } else {
                format!("{}:{flag}", line.cost_code)
            });
        }
    }
    let [cost, value, accruals, forecast_cost, forecast_value, budget, committed] = totals;
    let (margin, forecast_margin) = (value - cost, forecast_value - forecast_cost);
    Reply::json(&Summary {
        report_id: report.id,
        project_id: report.project_id,
        period: report.period,
        status: report.status,
        currency: report.currency,
        line_count: lines.len(),
        total_cost_to_date: q2(cost),
        total_value_to_date: q2(value),
        total_accruals: q2(accruals),
        total_forecast_cost: q2(forecast_cost),
        total_forecast_value: q2(forecast_value),
        total_budget_cost: q2(budget),
        total_committed_cost: q2(committed),
        margin_to_date: q2(margin),
        forecast_margin: q2(forecast_margin),
        margin_to_date_pct: q2(percent(margin, value)?),
        forecast_margin_pct: q2(percent(forecast_margin, forecast_value)?),
        warnings,
    })
}
