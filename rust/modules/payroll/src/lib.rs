//! Payroll: the rule profiles the code brings.

use oe_core::{Access, Module};

#[must_use]
pub fn module() -> Module {
    Module::new("payroll").shipped(
        "rule_profiles",
        "/api/v1/payroll/rule-profiles/",
        Access::Permission("payroll.read"),
    )
}
