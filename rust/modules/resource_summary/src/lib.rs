//! Resource statements: those a project has saved.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("resource_summary.read"), rule: Rule::Shared };
    let path = "/api/v1/resource-summary/projects/{project_id}/snapshots";
    Module::new("resource_summary").get("list_resource_snapshots", path, of_project, State::On, list_snapshots)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    generated: String,
    currency: String,
    total_cost: String,
    line_count: i32,
}

#[derive(Serialize)]
struct Snapshot {
    id: Id,
    generated_at: String,
    currency: String,
    total_cost: String,
    line_count: i32,
}

impl Row {
    fn shown(self) -> Result<Snapshot, Stop> {
        let total = Num::read(&self.total_cost)?.ok_or(Stop::Forward("a stored total that is no number"))?;
        Ok(Snapshot {
            id: self.id,
            generated_at: self.generated,
            currency: self.currency,
            total_cost: total.round(2)?.to_string(),
            line_count: self.line_count,
        })
    }
}

const LIST: &str = concat!(
    "SELECT t.id, t.currency, t.total_cost, t.line_count, ",
    moment!("t.generated_at"),
    " AS generated FROM oe_resource_summary_snapshot t WHERE t.project_id = $1 \
     ORDER BY t.generated_at DESC, t.id LIMIT 50"
);

async fn list_snapshots(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Row> = sqlx::query_as(LIST).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let shown: Vec<Snapshot> = rows.into_iter().map(Row::shown).collect::<Result<_, _>>()?;
    Reply::json(&shown)
}
