//! Central purchasing: bundles with their split and checks, the cost lines a share can point at and
//! the cost code catalogues of the markets concerned. Publishing, awarding and call-offs stay with Python.

mod bundle;
mod catalog;
mod rules;
mod split;
mod write;

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, stored::Id};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let manage = Access::Project { permission: Some("central_purchasing.manage"), rule: Rule::Shared };
    let permitted = Access::Permission("central_purchasing.manage");
    let bundled = Access::NoProject {
        permission: Some("central_purchasing.manage"),
        reason: "the handler checks the projects of the bundle",
    };
    const ROOT: &str = "/api/v1/central-purchasing/";
    const ONE: &str = "/api/v1/central-purchasing/{bundle_id}";
    const PREVIEW: &str = "/api/v1/central-purchasing/{bundle_id}/preview";
    const MEMBERS: &str = "/api/v1/central-purchasing/{bundle_id}/projects";
    const MEMBER: &str = "/api/v1/central-purchasing/{bundle_id}/projects/{bp_id}";
    const LINES: &str = "/api/v1/central-purchasing/{bundle_id}/lines";
    const LINE: &str = "/api/v1/central-purchasing/{bundle_id}/lines/{line_id}";
    Module::new("central_purchasing")
        .get("list_bundles", ROOT, permitted, State::On, list_bundles)
        .reading(|ctx| page(ctx).map(drop))
        .get("get_bundle", ONE, bundled, State::On, get_bundle)
        .write_body("create_bundle", Method::POST, ROOT, permitted, State::On, write::create)
        .write_body("update_bundle", Method::PATCH, ONE, bundled, State::On, write::update)
        .write_body("preview", Method::POST, PREVIEW, bundled, State::On, write::preview)
        .write_body("add_project", Method::POST, MEMBERS, bundled, State::On, write::add_project)
        .write_body("update_project", Method::PATCH, MEMBER, bundled, State::On, write::update_project)
        .write("remove_project", Method::DELETE, MEMBER, bundled, State::On, write::remove_project)
        .write_body("add_line", Method::POST, LINES, bundled, State::On, write::add_line)
        .write_body("update_line", Method::PATCH, LINE, bundled, State::On, write::update_line)
        .write("delete_line", Method::DELETE, LINE, bundled, State::On, write::delete_line)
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

#[derive(Serialize)]
struct Bundles {
    items: Vec<bundle::Summary>,
    total: usize,
    offset: i64,
    limit: i64,
}

async fn list_bundles(ctx: Ctx, user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let mut db = ctx.pool.acquire().await?;
    let all = bundle::summaries(&ctx, &user, &mut db).await?;
    let total = all.len();
    let skip = usize::try_from(offset).unwrap_or(usize::MAX);
    let take = usize::try_from(limit).unwrap_or(0);
    let items = all.into_iter().skip(skip).take(take).collect();
    Reply::json(&Bundles { items, total, offset, limit })
}

async fn get_bundle(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let bundle = bundle::open(&ctx, &user, &mut db, false).await?;
    Reply::json(&bundle::detail(&ctx, &mut db, &bundle, None).await?)
}
