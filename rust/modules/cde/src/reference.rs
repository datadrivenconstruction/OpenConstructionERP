//! What is the same for every project: the organisation roles and the shipped naming masks.

use std::sync::LazyLock;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop};
use serde::Serialize;
use serde_json::{Value, json};

#[derive(Serialize)]
struct RoleEntry {
    key: &'static str,
    can_manage_organisations: bool,
    states: Value,
    gates: [&'static str; 1],
}

/// `ORG_ROLE_MATRIX` of `cde/organisations.py`.
pub(crate) async fn organisation_roles(_: Ctx, _: Principal) -> Outcome {
    let entry = |key, can_manage_organisations, gate| RoleEntry {
        key,
        can_manage_organisations,
        states: json!({"wip": "own", "shared": "all", "published": "all", "archived": "all"}),
        gates: [gate],
    };
    Reply::json(&[
        entry("appointing_party", true, "acceptance"),
        entry("lead_appointed_party", true, "B"),
        entry("appointed_party", false, "A"),
    ])
}

static PRESETS: LazyLock<Option<Value>> = LazyLock::new(|| {
    let file = include_str!("../../../../backend/app/core/country_data/document_naming.json");
    serde_json::from_str::<Value>(file).ok()?.get("presets").cloned()
});

pub(crate) async fn naming_presets(_: Ctx, _: Principal) -> Outcome {
    let presets = PRESETS.as_ref().ok_or(Stop::Forward("the shipped masks cannot be read"))?;
    Reply::json(&json!({"items": presets}))
}
