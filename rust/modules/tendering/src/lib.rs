//! The main contract tender: the read routes under the tenders API of bid management.
//!
//! The old `/api/v1/tendering` addresses stay with Python. An id that is not a tender package
//! here goes to Python too, which also answers to the ids of the newer records.

mod analysis;
mod packages;

use oe_core::{Access, Module, Rule, State, ask};

macro_rules! main_contract {
    ($path:literal) => {
        concat!("/api/v1/bid-management/tenders/main-contract", $path)
    };
}

#[must_use]
pub fn module() -> Module {
    let permission = Some("tendering.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the package" };
    let root = Access::NoProject { permission, reason: "the handler checks the project the query names" };
    let asking = Access::NoProject {
        permission: Some("tendering.clarification.read"),
        reason: "the handler checks the project of the package",
    };
    Module::new("tendering")
        .get("root", main_contract!("/"), root, State::On, packages::root)
        .reading(|ctx| {
            ask::id(ctx, "project_id")?;
            packages::page(ctx).map(drop)
        })
        .get("packages", main_contract!("/packages/"), of_project, State::On, packages::list)
        .reading(|ctx| packages::page(ctx).map(drop))
        .get("recipients", main_contract!("/packages/{package_id}/recipients/"), by_id, State::On, packages::recipients)
        .get("excerpts", main_contract!("/packages/{package_id}/excerpts/"), by_id, State::On, packages::excerpts)
        .get(
            "clarifications",
            main_contract!("/packages/{package_id}/clarifications/"),
            asking,
            State::On,
            packages::clarifications,
        )
        .reading(|ctx| packages::questions_page(ctx).map(drop))
        .get("bid_analysis", main_contract!("/bid-analysis/"), of_project, State::On, analysis::report)
}
