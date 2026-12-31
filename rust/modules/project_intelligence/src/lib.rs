//! The live forecast of a project: earned value, schedule slip and the risk of an overrun.
//!
//! A forecast on which a rule of the module would fire is left to Python, which words the finding.

mod forecast;

use oe_core::{Access, Module, Rule, State};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("project_intelligence.read"), rule: Rule::Shared };
    Module::new("project_intelligence").get(
        "get_project_forecast",
        "/api/v1/project_intelligence/{project_id}/forecast",
        of_project,
        State::On,
        forecast::project_forecast,
    )
}
