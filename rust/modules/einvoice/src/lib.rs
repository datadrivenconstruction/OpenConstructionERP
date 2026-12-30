//! The registry of e-invoice country profiles.

use std::sync::LazyLock;

use oe_core::{Access, Module, Reply, State};
use serde_json::Value;

/// `PROFILES` of `profiles.py`, written out; `test_rust_pack_configs.py` fails when the two drift apart.
static PROFILES: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("../profiles.json")).expect("valid JSON"));

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("finance.read");
    Module::new("einvoice")
        .get("list_profiles", "/api/v1/einvoice/profiles", read, State::On, |_, _| async { Reply::json(&*PROFILES) })
}
