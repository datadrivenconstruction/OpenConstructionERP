//! Work in progress: the closed periods of a project.

mod live;
mod records;

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, stored::failed};
use records::{WipPeriodResponse, wip_period_response};
use serde::Serialize;
use time::{Date, OffsetDateTime};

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
        .get("live", "/api/v1/wip-report/projects/{project_id}/live", of_project, State::Off, live_row)
        .reading(|ctx| ask::day(ctx, "as_of").map(drop))
        .get("forecast", "/api/v1/wip-report/projects/{project_id}/forecast", of_project, State::On, forecast)
        .get(
            "portfolio",
            "/api/v1/wip-report/portfolio",
            Access::NoProject {
                permission: Some("wip_report.read"),
                reason: "the report holds only the projects of the user",
            },
            State::Off,
            portfolio,
        )
        .reading(|ctx| ask::day(ctx, "as_of").map(drop))
        .write_body(
            "set_forecast",
            Method::PUT,
            "/api/v1/wip-report/projects/{project_id}/forecast",
            writing(),
            State::On,
            write::set_forecast,
        )
        .write(
            "reopen_period",
            Method::DELETE,
            "/api/v1/wip-report/projects/{project_id}/periods/{period}",
            writing(),
            State::On,
            write::reopen_period,
        )
}

fn writing() -> Access {
    Access::Project { permission: Some("wip_report.write"), rule: Rule::Shared }
}

fn asked_day(ctx: &Ctx) -> Result<Date, Stop> {
    Ok(ask::day(ctx, "as_of")?.unwrap_or_else(|| OffsetDateTime::now_utc().date()))
}

async fn live_row(ctx: Ctx, _: Principal) -> Outcome {
    let day = asked_day(&ctx)?;
    Reply::json(&live::row(&ctx.pool, ctx.project()?, day).await?)
}

async fn forecast(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&live::forecast(&ctx.pool, ctx.project()?).await?.unwrap_or_default())
}

async fn portfolio(ctx: Ctx, user: Principal) -> Outcome {
    let day = asked_day(&ctx)?;
    Reply::json(&live::portfolio(&ctx.pool, &user, day).await?)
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

// Last, so that the macros above are in scope.
mod write;
