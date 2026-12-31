//! The configuration of this regional pack.

mod rates;

use std::sync::LazyLock;

use http::Method;
use oe_core::{Access, Module, Reply, State};
use serde_json::{Value, json};

/// `PACK_CONFIG` of `config.py`, written out; the comparison fails when the two drift apart.
static CONFIG: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("../config.json")).expect("valid JSON"));

/// The municipalities come from the data file Python reads.
static RULES: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/modules/us_pr_pack/municipal_rules.json"))
        .expect("valid JSON")
});

#[must_use]
pub fn module() -> Module {
    Module::new("us_pr_pack")
        .get("get_config", "/api/v1/us-pr-pack/config/", Access::SignedIn, State::On, |_, _| async {
            Reply::json(&*CONFIG)
        })
        .get("list_municipalities", "/api/v1/us-pr-pack/municipalities/", Access::SignedIn, State::On, |_, _| async {
            Reply::json(&json!({"municipalities": RULES["municipalities"]}))
        })
        .write_body(
            "validate_rates",
            Method::POST,
            "/api/v1/us-pr-pack/rates/validate/",
            Access::SignedIn,
            State::On,
            rates::validate,
        )
}
