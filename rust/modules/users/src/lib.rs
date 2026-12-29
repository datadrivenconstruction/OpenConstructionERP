//! Users: the caller's own preferences.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, text::py_strip};
use serde::Serialize;
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    Module::new("users").get(
        "sidebar_preferences",
        "/api/v1/users/me/sidebar-preferences/",
        Access::SignedIn,
        State::On,
        sidebar_preferences,
    )
}

#[derive(Debug, Serialize, PartialEq, Eq)]
struct SidebarPreferences<'a> {
    hidden_modules: Vec<&'a str>,
}

impl<'a> SidebarPreferences<'a> {
    fn read(metadata: &'a Value) -> Self {
        let stored = metadata.get("sidebar_hidden_modules").and_then(Value::as_array);
        let names = stored.into_iter().flatten().filter_map(Value::as_str);
        Self { hidden_modules: names.filter(|name| !py_strip(name).is_empty()).collect() }
    }
}

async fn sidebar_preferences(_: Ctx, user: Principal) -> Outcome {
    Reply::json(&SidebarPreferences::read(&user.metadata))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn keeps_only_names() {
        let read =
            |stored: Value| serde_json::to_value(SidebarPreferences::read(&stored)).unwrap()["hidden_modules"].clone();
        assert_eq!(read(json!({"sidebar_hidden_modules": ["boq", " ", 5, null, " x "]})), json!(["boq", " x "]));
        for nothing in
            [json!(null), json!({}), json!({"sidebar_hidden_modules": null}), json!({"sidebar_hidden_modules": "boq"})]
        {
            assert_eq!(read(nothing), json!([]));
        }
    }
}
