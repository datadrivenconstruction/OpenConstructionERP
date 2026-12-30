//! Record publishing: the kinds of records.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("record_publishing")
        .shipped("list_kinds", "/api/v1/record-publishing/kinds/", Access::SignedIn)
        .or_anonymous()
}
