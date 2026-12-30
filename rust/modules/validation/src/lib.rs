//! Stored validation reports of a project.

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const READ: &str = "validation.read";

mod write;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let by_id =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project the record belongs to" };
    let module = Module::new("validation")
        .get("list_reports", "/api/v1/validation/reports/", of_project, State::On, reports)
        .get("get_report", "/api/v1/validation/reports/{report_id}", by_id, State::On, report);
    write::routes(module)
}

#[derive(Serialize, FromRow)]
struct Report {
    id: Id,
    project_id: Id,
    target_type: String,
    target_id: String,
    rule_set: String,
    status: String,
    score: Option<String>,
    total_rules: i32,
    passed_count: i32,
    error_count: i32,
    warning_count: i32,
    results: Stored<Vec<Record>>,
    created_by: Option<Id>,
    created_at: String,
    metadata: Stored<Record>,
}

macro_rules! report_rows {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.target_type, s.target_id, s.rule_set, s.status, s.score, s.total_rules, ",
            "s.passed_count, s.error_count, s.warning_count, s.results::text AS results, s.created_by, ",
            moment!("s.created_at"),
            " AS created_at, s.metadata::text AS metadata FROM oe_validation_report s WHERE ",
            $rest
        )
    };
}

const REPORTS: &str =
    report_rows!("s.project_id = $1 AND ($2::text IS NULL OR s.target_type = $2) ORDER BY s.created_at DESC LIMIT $3");
const REPORT: &str = report_rows!("s.id = $1");

async fn reports(ctx: Ctx, _: Principal) -> Outcome {
    // The route takes no offset, so none is read from the request.
    let PageQuery { limit, .. } = PageQuery::read(ctx.query("limit"), None, 50, 200)?;
    let kind = ctx.query("target_type").filter(|kind| !kind.is_empty());
    let rows: Vec<Report> = sqlx::query_as(REPORTS)
        .bind(ctx.project()?)
        .bind(kind)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn report(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Report> =
        sqlx::query_as(REPORT).bind(ctx.id("report_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}
