//! Voice: what a recording can become.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("voice").shipped("list_targets", "/api/v1/voice/targets", Access::SignedIn).or_anonymous()
}
