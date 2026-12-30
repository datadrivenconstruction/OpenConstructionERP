//! Central purchasing: the cost lines a bundle share can point at and the cost code catalogues
//! of the markets concerned. The bundles themselves are split and checked by the Python server.

mod catalog;
mod write;

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, stored::Id};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let manage = Access::Project { permission: Some("central_purchasing.manage"), rule: Rule::Shared };
    Module::new("central_purchasing")
        .get("cost_lines", "/api/v1/central-purchasing/cost-lines", manage, State::On, cost_lines)
        .reading(|ctx| page(ctx).map(drop))
        .get(
            "catalogues",
            "/api/v1/central-purchasing/catalogues",
            Access::Permission("central_purchasing.manage"),
            State::On,
            catalog::catalogues,
        )
        .reading(|ctx| ask::id(ctx, "bundle_id").map(drop))
        .write(
            "delete_bundle",
            Method::DELETE,
            "/api/v1/central-purchasing/{bundle_id}",
            Access::NoProject {
                permission: Some("central_purchasing.manage"),
                reason: "the handler checks the projects of the bundle",
            },
            State::On,
            write::delete_bundle,
        )
}

#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    code: String,
    description: String,
}

#[derive(Serialize)]
struct Lines {
    items: Vec<Line>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 500)?.unwrap_or(50);
    Ok((offset, limit))
}

async fn cost_lines(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let (offset, limit) = page(&ctx)?;
    let items: Vec<Line> = sqlx::query_as(
        "SELECT t.id, t.code, left(COALESCE(t.description, ''), 200) AS description FROM oe_costmodel_cost_line t \
         WHERE t.project_id = $1 ORDER BY t.code, t.id LIMIT $2 OFFSET $3",
    )
    .bind(project)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_costmodel_cost_line t WHERE t.project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Lines { items, total, offset, limit })
}
