//! Removing reports. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects,
};
use serde_json::json;

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("validation.delete"),
        reason: "the handler checks the project of the record",
    };
    module.write("delete_report", Method::DELETE, "/api/v1/validation/reports/{report_id}", of, State::On, delete)
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("report_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_validation_report WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or(REFUSED)?, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_validation_report WHERE id = $1").bind(id).execute(change.db()).await?;
    let events = Events::Send(vec![Event {
        name: "validation.report.deleted",
        source_module: "oe_validation",
        object: format!("validation_report:{id}"),
        data: json!({"report_id": id}),
    }]);
    Ok(change.done(Reply::nothing(), History::Silent("Python keeps no history of this"), events))
}
