//! Search: the collections a search can be kept to. The search itself needs the vector store.

use std::sync::LazyLock;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State};
use serde_json::Value;

/// A copy of what Python names in its code; a unit test compares them.
static TYPES: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("../types.json")).expect("valid JSON"));

#[must_use]
pub fn module() -> Module {
    Module::new("search").get("list_search_types", "/api/v1/search/types/", Access::SignedIn, State::On, types)
}

async fn types(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&*TYPES)
}
