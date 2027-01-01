//! The report of a module whose rules have their words in the code: the failures, and how many rules passed.

use serde::Serialize;
use serde_json::Value;

use crate::{Severity, Stop, Verdict};

#[derive(Serialize)]
pub struct Finding {
    pub rule_id: String,
    pub severity: Severity,
    pub category: &'static str,
    pub message: String,
    pub key: String,
    pub element_ref: Option<String>,
    pub suggestion: String,
    pub context: Value,
}

#[derive(Serialize)]
pub struct Report<'a> {
    pub target_type: &'static str,
    pub target_id: &'a str,
    pub status: &'static str,
    pub error_count: u32,
    pub warning_count: u32,
    pub info_count: u32,
    pub passed_count: usize,
    pub findings: Vec<Finding>,
    pub unsupported_rule_sets: [&'static str; 0],
}

/// What is wrong: the message, the advice and the numbers in them.
pub type Broken = Option<(String, String, Value)>;

/// What the rules of one set have found so far.
pub struct Tally {
    set: &'static str,
    /// The record the next rules look at.
    pub element: Option<String>,
    results: Vec<(Severity, bool)>,
    findings: Vec<Finding>,
}

impl Tally {
    #[must_use]
    pub const fn new(set: &'static str) -> Self {
        Self { set, element: None, results: Vec::new(), findings: Vec::new() }
    }

    pub fn tell(&mut self, rule: &str, severity: Severity, category: &'static str, broken: Broken) {
        self.results.push((severity, broken.is_none()));
        if let Some((message, suggestion, context)) = broken {
            let set = self.set;
            self.findings.push(Finding {
                rule_id: format!("{set}.{rule}"),
                severity,
                category,
                message,
                key: format!("{set}.validation.{set}.{rule}"),
                element_ref: self.element.clone(),
                suggestion,
                context,
            });
        }
    }

    pub fn report<'a>(self, target_type: &'static str, target_id: &'a str) -> Result<Report<'a>, Stop> {
        let verdict = Verdict::of(self.results.iter().copied())?;
        Ok(Report {
            target_type,
            target_id,
            status: verdict.status,
            error_count: verdict.errors,
            warning_count: verdict.warnings,
            info_count: verdict.infos,
            passed_count: self.results.len() - self.findings.len(),
            findings: self.findings,
            unsupported_rule_sets: [],
        })
    }
}
