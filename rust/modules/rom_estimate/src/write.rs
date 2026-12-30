//! Removing estimates. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::Project { permission: Some("rom_estimate.write"), rule: Rule::Shared };
    module.write(
        "delete_estimate",
        Method::DELETE,
        "/api/v1/rom-estimate/projects/{project_id}/estimates/{estimate_id}",
        of,
        State::On,
        delete,
    )
}

async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let removed = sqlx::query("DELETE FROM oe_rom_estimate_estimate WHERE id = $1 AND project_id = $2")
        .bind(ctx.id("estimate_id")?)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(REFUSED);
    }
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
