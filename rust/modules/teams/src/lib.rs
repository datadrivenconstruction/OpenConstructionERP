//! Teams: the vocabularies of the roster and of restricted records.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("teams")
        .shipped("get_roster_vocabulary", "/api/v1/teams/roster/vocabulary/", Access::SignedIn)
        .shipped("get_roster_vocabulary_bare", "/api/v1/teams/roster/vocabulary", Access::SignedIn)
        .shipped("list_entity_types", "/api/v1/teams/entity-types/", Access::SignedIn)
        .shipped("list_entity_types_bare", "/api/v1/teams/entity-types", Access::SignedIn)
}
