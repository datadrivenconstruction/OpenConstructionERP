//! South Africa pack: what the pack declares.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("sa_pack")
        .shipped("cidb_grades", "/api/v1/sa-pack/cidb/grades/", Access::SignedIn)
        .shipped("get_config", "/api/v1/sa-pack/config/", Access::SignedIn)
        .shipped("list_provinces", "/api/v1/sa-pack/provinces/", Access::SignedIn)
        .shipped("pppfa_reference", "/api/v1/sa-pack/procurement/pppfa/", Access::SignedIn)
}
