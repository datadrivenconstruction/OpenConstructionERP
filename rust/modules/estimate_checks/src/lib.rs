//! Estimate checks: how a user wants the findings shown.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, stored::failed};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    Module::new("estimate_checks").get(
        "get_preference",
        "/api/v1/estimate-checks/preference",
        Access::Permission("estimate_checks.read"),
        State::On,
        get_preference,
    )
}

#[derive(Serialize)]
struct Preference {
    display_mode: String,
}

async fn get_preference(ctx: Ctx, user: Principal) -> Outcome {
    let mode: Option<String> = sqlx::query_scalar("SELECT display_mode FROM oe_estchk_user_pref WHERE user_id = $1")
        .bind(&user.id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Preference { display_mode: mode.unwrap_or_else(|| "badge".to_owned()) })
}
