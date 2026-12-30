//! Project handbook: the chapter catalogues a project can pin.

use oe_core::{Access, Ctx, Module, Outcome, Principal, State, catalogues};

#[must_use]
pub fn module() -> Module {
    Module::new("project_handbook").get(
        "list_catalogues",
        "/api/v1/project-handbook/catalogues",
        Access::Permission("project_handbook.read"),
        State::On,
        list_catalogues,
    )
}

async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::page(&catalogues::available(&ctx, &user, "handbook_model", None).await?)
}
