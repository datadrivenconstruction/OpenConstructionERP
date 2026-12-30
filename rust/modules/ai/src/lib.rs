//! AI: the providers the settings page offers.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("ai")
        .shipped("list_ai_providers", "/api/v1/ai/providers/", Access::SignedIn)
        .or_anonymous()
        .shipped("list_ai_providers_bare", "/api/v1/ai/providers", Access::SignedIn)
        .or_anonymous()
}
