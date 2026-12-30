//! Removing saved views. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, State, Stop, Written};

use crate::TENANT;

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("list_views.create"),
        reason: "a view belongs to the person who saved it",
    };
    module.write("delete_view", Method::DELETE, "/api/v1/list-views/{view_id}", of, State::On, delete)
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let removed =
        sqlx::query("DELETE FROM oe_list_views_view WHERE id::text = $1 AND tenant_id = $2 AND user_id::text = $3")
            .bind(ctx.id("view_id")?)
            .bind(TENANT)
            .bind(&user.id)
            .execute(change.db())
            .await?;
    if removed.rows_affected() == 0 {
        return Err(REFUSED);
    }
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
