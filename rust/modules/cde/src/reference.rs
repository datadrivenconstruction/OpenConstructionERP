//! What is the same for every project: codes, roles and the shipped naming masks.

use std::sync::LazyLock;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop};
use serde::Serialize;
use serde_json::{Value, json};

/// `cde/suitability.py`: state, code, label.
const SUITABILITY: [(&str, &[(&str, &str)]); 4] = [
    ("wip", &[("S0", "Initial status or WIP")]),
    (
        "shared",
        &[
            ("S1", "Suitable for coordination"),
            ("S2", "Suitable for information"),
            ("S3", "Suitable for internal review and comment"),
            ("S4", "Suitable for stage approval"),
            ("S6", "Suitable for PIM authorisation"),
            ("S7", "Suitable for AIM authorisation"),
        ],
    ),
    (
        "published",
        &[
            ("A1", "Approved for construction"),
            ("A2", "Approved for manufacture"),
            ("A3", "Approved for use"),
            ("A4", "Approved for regulatory submission"),
            ("A5", "Approved for delivery"),
        ],
    ),
    ("archived", &[("AR", "Archived / superseded")]),
];

pub(crate) async fn suitability(_: Ctx, _: Principal) -> Outcome {
    let entry = |state: &str, (code, label): &(&str, &str)| json!({"code": code, "label": label, "state": state});
    let codes: Vec<Value> =
        SUITABILITY.iter().flat_map(|(state, codes)| codes.iter().map(move |code| entry(state, code))).collect();
    let by_state: serde_json::Map<String, Value> = SUITABILITY
        .iter()
        .map(|(state, codes)| ((*state).to_owned(), codes.iter().map(|code| entry(state, code)).collect()))
        .collect();
    Reply::json(&json!({"codes": codes, "by_state": by_state}))
}

/// `cde/roles.py`.
pub(crate) async fn roles(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&json!({
        "roles": [
            {"key": "author", "name": "Author", "cde_role": "editor", "gate": null, "acts_on": ["wip"],
             "permissions": ["cde.create", "cde.update"],
             "summary": "Creates and develops information in the work-in-progress area, then submits it for review. Owns the content until it is fit to share."},
            {"key": "reviewer", "name": "Reviewer", "cde_role": "task_team_manager", "gate": "A",
             "acts_on": ["wip", "shared"], "permissions": ["cde.read", "cde.transition"],
             "summary": "Checks work for coordination and quality, returns comments, and promotes accepted information into the shared area (Gate A)."},
            {"key": "approver", "name": "Approver", "cde_role": "lead_ap", "gate": "B",
             "acts_on": ["shared", "published"], "permissions": ["cde.read", "cde.transition"],
             "summary": "Authorises information for publication - the accountable sign-off before it leaves the shared area for use (Gate B)."},
            {"key": "viewer", "name": "Viewer", "cde_role": "viewer", "gate": null,
             "acts_on": ["shared", "published", "archived"], "permissions": ["cde.read"],
             "summary": "Reads shared and published information - clients, stakeholders and downstream teams who consume documents without changing them."},
        ],
        "states": ["wip", "shared", "published", "archived"],
        "matrix": {
            "wip": {"author": "Create and edit", "reviewer": "Check and promote", "approver": "-", "viewer": "-"},
            "shared": {"author": "Revise on comment", "reviewer": "Review and return", "approver": "Authorise",
                       "viewer": "Read"},
            "published": {"author": "-", "reviewer": "-", "approver": "Owns the release", "viewer": "Read"},
            "archived": {"author": "-", "reviewer": "-", "approver": "-", "viewer": "Read (superseded)"},
        },
    }))
}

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
