//! China pack: what the pack declares.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("china_pack").shipped("get_config", "/api/v1/china-pack/config/", Access::SignedIn).shipped(
        "get_tax",
        "/api/v1/china-pack/tax/",
        Access::SignedIn,
    )
}
