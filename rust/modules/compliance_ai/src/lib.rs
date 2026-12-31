//! Rules written in plain language. What asks a language model stays with Python.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("compliance_ai")
        .shipped("module_health", "/api/v1/compliance-ai/_health", Access::SignedIn)
        .or_anonymous()
}
