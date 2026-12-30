//! The construction rules of California that come with the platform, whole and by topic.

use std::sync::LazyLock;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, stored::Record};
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    let of_topic = Access::NoProject { permission: None, reason: "rules that are the same for everybody" };
    Module::new("us_ca_pack")
        .get("get_config", "/api/v1/us-ca-pack/config/", Access::SignedIn, State::On, get_config)
        .get("get_rules", "/api/v1/us-ca-pack/rules/", Access::SignedIn, State::On, get_rules)
        .get("get_rules_for_topic", "/api/v1/us-ca-pack/rules/{topic}/", of_topic, State::On, get_rules_for_topic)
}

/// The data of the Python module. The comparison holds the answers equal.
#[derive(Deserialize)]
struct Pack {
    config: Value,
    rules: Record,
}

static PACK: LazyLock<Pack> =
    LazyLock::new(|| serde_json::from_str(include_str!("pack.json")).expect("pack.json is checked by a test"));

async fn get_config(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&PACK.config)
}

#[derive(Serialize)]
struct Rules {
    topics: Vec<&'static String>,
    rules: &'static Record,
}

async fn get_rules(_: Ctx, _: Principal) -> Outcome {
    let mut topics: Vec<_> = PACK.rules.keys().collect();
    topics.sort();
    Reply::json(&Rules { topics, rules: &PACK.rules })
}

#[derive(Serialize)]
struct Topic {
    topic: &'static str,
    rules: &'static Value,
}

async fn get_rules_for_topic(ctx: Ctx, _: Principal) -> Outcome {
    let (topic, rules) = PACK.rules.get_key_value(ctx.word("topic")?).ok_or(Stop::Forward("no such topic"))?;
    Reply::json(&Topic { topic, rules })
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_data_is_read() {
        assert!(!super::PACK.rules.is_empty());
    }
}
