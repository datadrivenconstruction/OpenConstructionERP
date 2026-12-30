//! The prompts of the clash triage.

use std::sync::LazyLock;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State};
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("clash_triage.read");
    let path = "/api/v1/clash-ai-triage/prompts/current";
    Module::new("clash_ai_triage").get("get_current_prompts", path, read, State::On, get_current_prompts)
}

/// The prompts of the Python module. The comparison holds the answer equal.
static PROMPTS: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("prompts.json")).expect("prompts.json is checked by a test"));

async fn get_current_prompts(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&*PROMPTS)
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_prompts_are_read() {
        assert!(super::PROMPTS["system_prompt"].is_string());
    }
}
