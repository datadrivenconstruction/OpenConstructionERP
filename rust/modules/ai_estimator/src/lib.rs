//! AI estimator: what its wizard offers.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("ai_estimator")
        .shipped("get_meta", "/api/v1/ai-estimator/meta", Access::Permission("ai_estimator.read"))
        .shipped("list_catalogues", "/api/v1/ai-estimator/catalogues", Access::Permission("ai_estimator.read"))
        .shipped("list_project_types", "/api/v1/ai-estimator/project-types", Access::Permission("ai_estimator.read"))
}
