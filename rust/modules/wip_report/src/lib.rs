//! Work in progress: the closed periods of a project.

mod records;

use oe_core::{Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, stored::failed};
use records::{WipPeriodResponse, wip_period_response};
use serde::Serialize;

#[derive(Serialize)]
struct Periods {
    items: Vec<WipPeriodResponse>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("wip_report.read"), rule: Rule::Shared };
    Module::new("wip_report")
        .get("periods", "/api/v1/wip-report/projects/{project_id}/periods", of_project, State::On, periods)
        .reading(|ctx| page(ctx).map(drop))
}

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

async fn periods(ctx: Ctx, _: Principal) -> Outcome {
    const SQL: &str = concat!(
        "SELECT ",
        wip_period_response!(),
        "FROM oe_wip_report_period t WHERE t.project_id = $1 ORDER BY t.period DESC LIMIT $2 OFFSET $3"
    );
    let PageQuery { limit, offset } = page(&ctx)?;
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_wip_report_period WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    let items: Vec<WipPeriodResponse> =
        sqlx::query_as(SQL).bind(project).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Periods { items, total, offset, limit })
}
