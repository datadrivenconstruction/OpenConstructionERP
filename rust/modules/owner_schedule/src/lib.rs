//! Owner schedule: the form of a profile.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("owner_schedule").shipped(
        "get_profile_schema",
        "/api/v1/owner-schedule/profiles/schema",
        Access::Permission("owner_schedule.read"),
    )
}
