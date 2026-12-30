//! Removal of a payroll week that was not certified.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, Rule, State, Stop, Written, projects,
    stored::failed,
};

pub fn declare(module: Module) -> Module {
    let access = Access::NoProject {
        permission: Some("certified_payroll.manage"),
        reason: "the handler checks the project of the week",
    };
    module.write(
        "delete_week",
        Method::DELETE,
        "/api/v1/certified-payroll/weeks/{week_id}",
        access,
        State::On,
        delete_week,
    )
}

/// The lines of the week go with it.
async fn delete_week(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("week_id")?;
    let query = "SELECT project_id::text, status FROM oe_certpay_week WHERE id = $1 FOR UPDATE";
    let week: Option<(String, String)> =
        sqlx::query_as(query).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    let (project, status) =
        week.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Certified payroll week not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "certified" {
        return Err(Stop::Forward("Python words the refusal of a certified week"));
    }
    sqlx::query("DELETE FROM oe_certpay_week WHERE id = $1").bind(id).execute(change.db()).await.map_err(failed)?;
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
