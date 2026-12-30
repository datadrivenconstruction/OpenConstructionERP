//! Staffing: the staffing models a project can pin.

use oe_core::{Access, Ctx, Module, Outcome, Principal, State, catalogues};

#[must_use]
pub fn module() -> Module {
    Module::new("staffing").get(
        "list_catalogues",
        "/api/v1/staffing/catalogues",
        Access::Permission("staffing.read"),
        State::On,
        list_catalogues,
    )
}

async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::page(&catalogues::available(&ctx, &user, "staffing_model", None).await?)
}
