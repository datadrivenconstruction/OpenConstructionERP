//! Reality-capture scans of a project: the register, one scan and how far they are from a model.

mod deviation;
mod records;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects, stored::failed};
use records::{ScanDatasetRead, scan_dataset_read};
use serde::Serialize;

#[derive(Serialize)]
struct Scans {
    items: Vec<ScanDatasetRead>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[must_use]
pub fn module() -> Module {
    let permission = Some("pointcloud.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the scan" };
    Module::new("pointcloud")
        .get("scans", "/api/v1/pointcloud/scans", of_project, State::On, scans)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get("scan", "/api/v1/pointcloud/scans/{scan_id}", by_id, State::On, scan)
        .get("get_model_deviation", "/api/v1/pointcloud/deviation", of_project, State::On, deviation::read)
        .reading(|ctx| deviation::asked(ctx).map(drop))
}

struct Asked<'a> {
    status: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            // An empty status filters nothing.
            status: ask::text(ctx, "scan_status", 0, usize::MAX)?.filter(|status| !status.is_empty()),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

/// The scans of a project whose tenant is the owner of the project.
macro_rules! of_the_tenant {
    () => {
        "FROM oe_pointcloud_scan_dataset t JOIN oe_projects_project p ON p.id = t.project_id \
         AND p.owner_id = t.tenant_id "
    };
}

async fn scans(ctx: Ctx, _: Principal) -> Outcome {
    const COUNT: &str = concat!(
        "SELECT count(*) ",
        of_the_tenant!(),
        "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2)"
    );
    const PAGE: &str = concat!(
        "SELECT ",
        scan_dataset_read!(),
        of_the_tenant!(),
        "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) \
         ORDER BY t.created_at DESC LIMIT $3 OFFSET $4"
    );
    let Asked { status, offset, limit } = Asked::read(&ctx)?;
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar(COUNT).bind(project).bind(status).fetch_one(&ctx.pool).await?;
    let items: Vec<ScanDatasetRead> = sqlx::query_as(PAGE)
        .bind(project)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Scans { items, total, offset, limit })
}

async fn scan(ctx: Ctx, user: Principal) -> Outcome {
    const SQL: &str = concat!("SELECT ", scan_dataset_read!(), of_the_tenant!(), "WHERE t.id = $1");
    let found: Option<ScanDatasetRead> =
        sqlx::query_as(SQL).bind(ctx.id("scan_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let found = found.ok_or(Stop::Forward("no such scan, which Python says"))?;
    // Python words the refusal of a scan differently from that of a project.
    projects::check(&ctx.pool, &found.project_id.0, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    Reply::json(&found)
}
