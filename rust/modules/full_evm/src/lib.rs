//! The words of earned value management. The baselines and forecasts stay in Python.

use std::sync::LazyLock;

use oe_core::{Access, Module, Reply, State};
use serde_json::Value;

/// `metric_glossary()` of `service.py`, written out; the comparison fails when the two drift apart.
static GLOSSARY: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("glossary.json")).expect("valid JSON"));

#[must_use]
pub fn module() -> Module {
    let reads = Module::new("full_evm").get(
        "get_metric_glossary",
        "/api/v1/full-evm/glossary/",
        Access::Permission("full_evm.read"),
        State::On,
        |_, _| async { Reply::json(&*GLOSSARY) },
    );
    write::declare(reads)
}

mod write;

#[cfg(test)]
mod tests {
    #[test]
    fn the_glossary_reads() {
        assert_eq!(super::GLOSSARY["metrics"].as_array().map(Vec::len), Some(12));
    }
}
