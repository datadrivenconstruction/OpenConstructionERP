//! Connectors: the folder sources of a project.

use oe_core::{Ctx, Module, Outcome, Principal, Reply, Rule, Stop, projects, stored::failed};

mod generated;

use generated::{ConnectorSourceOut, connector_source_out};

#[must_use]
pub fn module() -> Module {
    generated::declare(Module::new("connectors"))
}

const SOURCES: &str = concat!(
    "SELECT ",
    connector_source_out!(),
    "FROM oe_connectors_source t WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id"
);
const SOURCE: &str = concat!("SELECT ", connector_source_out!(), "FROM oe_connectors_source t WHERE t.id = $1");

async fn list_sources(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<ConnectorSourceOut> =
        sqlx::query_as(SOURCES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn get_source(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<ConnectorSourceOut> =
        sqlx::query_as(SOURCE).bind(ctx.id("source_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such source"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    Reply::json(&row)
}
