//! The rule engine at a write: `app/core/validation`.
//!
//! A module writes the checks of its rule set as functions over the record it is about to save. All
//! else comes from Python: which rules there are and in what order, their names, severities and
//! texts. A set that a country pack or an own rule has changed is not known here, and Python runs it.
//!
//! ```ignore
//! pub static RULES: RuleSet<Pin> = RuleSet { name: "pins", checks: &[("pins.has_a_note", has_a_note)] };
//!
//! fn has_a_note(pin: &Pin) -> Found {
//!     Ok(if pin.note.is_empty() { vec![Fail::new("note_missing", &pin.id)] } else { Vec::new() })
//! }
//!
//! let warnings = RULES.gate(&ctx, &pin, Some(&stored))?;
//! ```

use std::{collections::HashMap, fmt::Display};

use http::StatusCode;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

use crate::{Ctx, Refusal, Stop, Texts};

const TABLE: &str = "tables/validation_rules.json";
const TEXTS: &str = "core/validation/messages";
/// The section of the texts that rules of several modules share.
const SHARED: &str = "money";
const UNKNOWN: Stop = Stop::Forward("a rule set with other rules than are written here");

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Severity {
    /// Refuses the write.
    Error,
    /// Is told and lets the write pass.
    Warning,
    Info,
}

/// What a check found: the key of the text and the values in it.
#[derive(Debug, PartialEq, Eq)]
pub struct Fail {
    key: &'static str,
    element: String,
    severity: Option<Severity>,
    params: Vec<(&'static str, String)>,
}

/// What a check returns: nothing when the record passes.
pub type Found = Result<Vec<Fail>, Stop>;

impl Fail {
    /// `key` is the part of the text key between the section and `.fail`; `element` the `ref` of the rule.
    #[must_use]
    pub fn new(key: &'static str, element: &str) -> Self {
        Self { key, element: element.to_owned(), severity: None, params: Vec::new() }
    }

    /// A finding that only warns, in a rule that else refuses.
    #[must_use]
    pub fn warning(mut self) -> Self {
        self.severity = Some(Severity::Warning);
        self
    }

    /// A value of the text, in the order of the Python call. It is written as `str(value)` writes it.
    #[must_use]
    pub fn with(mut self, name: &'static str, value: impl Display) -> Self {
        self.params.push((name, value.to_string()));
        self
    }
}

/// A rule as Python exports it, see `app/core/validation/front_rules.py`.
#[derive(Debug, Deserialize)]
struct About {
    rule_id: String,
    name: String,
    severity: Severity,
    enabled: bool,
    /// The section its texts are in.
    messages: String,
    /// The keys that are in this section. Empty when all are.
    own_messages: Vec<String>,
    /// The one suggestion of all its findings, where they have none of their own.
    suggestion: Option<String>,
}

impl About {
    fn finding(&self, fail: Fail, texts: &Texts) -> Result<Finding, Stop> {
        let own = self.own_messages.is_empty() || self.own_messages.iter().any(|key| key == fail.key);
        let text = format!("{}.{}", if own { &self.messages } else { SHARED }, fail.key);
        let values: Vec<(&str, &str)> = fail.params.iter().map(|(name, value)| (*name, value.as_str())).collect();
        let message = texts.say(&format!("{text}.fail"), &values)?;
        let suggestion = match &self.suggestion {
            Some(key) => texts.say(key, &[])?,
            None => texts.say(&format!("{text}.suggestion"), &[])?,
        };
        Ok(Finding {
            rule_id: self.rule_id.clone(),
            code: self.rule_id.clone(),
            rule_name: self.name.clone(),
            severity: fail.severity.unwrap_or(self.severity),
            message,
            params: fail.params.into_iter().map(|(name, value)| (name.to_owned(), Value::String(value))).collect(),
            element_ref: fail.element,
            suggestion,
        })
    }
}

/// A broken rule as the API tells it, `finding` in Python.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Finding {
    pub rule_id: String,
    code: String,
    rule_name: String,
    pub severity: Severity,
    pub message: String,
    params: Map<String, Value>,
    element_ref: String,
    suggestion: String,
}

type Rules = HashMap<String, Vec<About>>;

/// A rule id and the function that looks for what breaks the rule.
pub type Check<S> = (&'static str, fn(&S) -> Found);

/// The rules of one set over the records `S`. `checks` holds one function per rule id, in any order.
pub struct RuleSet<S: 'static> {
    pub name: &'static str,
    pub checks: &'static [Check<S>],
}

impl<S: 'static> RuleSet<S> {
    /// `run_gate`: refuse the write when `new` breaks a rule. With `stored`, the record before an
    /// edit, only what the edit breaks counts. Returns the warnings.
    pub fn gate(&self, ctx: &Ctx, new: &S, stored: Option<&S>) -> Result<Vec<Finding>, Stop> {
        let errors_are_equal = |a: &Finding, b: &Finding| (&a.rule_id, &a.message) == (&b.rule_id, &b.message);
        let (blocking, warnings) = self.split(ctx, new, stored, errors_are_equal)?;
        self.pass("validation_failed", None, &blocking, warnings)
    }

    /// `gate_rule_set`: the same with the words of the quality rules, where `operation` and
    /// `subject` are those of the Python call.
    pub fn gate_quality(
        &self,
        ctx: &Ctx,
        (operation, subject): (&str, &str),
        new: &S,
        stored: Option<&S>,
    ) -> Result<Vec<Finding>, Stop> {
        let errors_are_equal = |a: &Finding, b: &Finding| {
            (&a.rule_id, &a.message, &a.element_ref) == (&b.rule_id, &b.message, &b.element_ref)
        };
        let (blocking, warnings) = self.split(ctx, new, stored, errors_are_equal)?;
        let message =
            format!("This {subject} cannot be saved ({operation}) until the errors listed below are corrected.");
        self.pass("quality_rules_failed", Some(message), &blocking, warnings)
    }

    /// The errors that block and the warnings.
    fn split(
        &self,
        ctx: &Ctx,
        new: &S,
        stored: Option<&S>,
        equal: impl Fn(&Finding, &Finding) -> bool,
    ) -> Result<(Vec<Finding>, Vec<Finding>), Stop> {
        ctx.state.runs_as_shipped(self.name)?;
        let rules = ctx.registry::<Rules>(TABLE)?;
        let texts = ctx.texts(TEXTS)?;
        self.compare(&rules, &texts, new, stored, equal)
    }

    fn compare(
        &self,
        rules: &Rules,
        texts: &Texts,
        new: &S,
        stored: Option<&S>,
        equal: impl Fn(&Finding, &Finding) -> bool,
    ) -> Result<(Vec<Finding>, Vec<Finding>), Stop> {
        let found = self.judge(rules, texts, new)?;
        let of = |severity: Severity| found.iter().filter(move |finding| finding.severity == severity).cloned();
        let mut blocking: Vec<Finding> = of(Severity::Error).collect();
        if let Some(stored) = stored.filter(|_| !blocking.is_empty()) {
            let before = self.judge(rules, texts, stored)?;
            let had = |error: &Finding| before.iter().any(|old| old.severity == Severity::Error && equal(old, error));
            blocking.retain(|error| !had(error));
        }
        Ok((blocking, of(Severity::Warning).collect()))
    }

    /// Every finding, in the order of the rules in Python.
    fn judge(&self, rules: &Rules, texts: &Texts, record: &S) -> Result<Vec<Finding>, Stop> {
        let rules = rules.get(self.name).filter(|rules| rules.len() == self.checks.len()).ok_or(UNKNOWN)?;
        let mut found = Vec::new();
        for rule in rules {
            let (_, check) = self.checks.iter().find(|(id, _)| *id == rule.rule_id).ok_or(UNKNOWN)?;
            if rule.enabled {
                for fail in check(record)? {
                    found.push(rule.finding(fail, texts)?);
                }
            }
        }
        Ok(found)
    }

    /// Refuse with the one body all gates of Python have, or let the write pass.
    fn pass(
        &self,
        error: &str,
        message: Option<String>,
        blocking: &[Finding],
        warnings: Vec<Finding>,
    ) -> Result<Vec<Finding>, Stop> {
        let Some(first) = blocking.first() else { return Ok(warnings) };
        let results: Vec<&Finding> = blocking.iter().chain(&warnings).collect();
        let detail = json!({
            "error": error,
            "code": first.rule_id,
            "message": message.unwrap_or_else(|| heads(blocking)),
            "rule_set": self.name,
            "rule_sets": [self.name],
            "status": "errors",
            "results": results,
            "errors": blocking,
            "warnings": warnings,
        });
        Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into())
    }
}

/// The first messages, as Python joins them.
fn heads(errors: &[Finding]) -> String {
    const SHOWN: usize = 3;
    let shown: Vec<&str> = errors.iter().take(SHOWN).map(|error| error.message.as_str()).collect();
    let more = errors.len().saturating_sub(SHOWN);
    let rest = if more > 0 { format!(" (+{more})") } else { String::new() };
    format!("{}{rest}", shown.join("; "))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::registry::tests::{Files, running};

    /// The lengths of some planks.
    struct Planks(Vec<i32>);

    fn long_enough(planks: &Planks) -> Found {
        let short = planks.0.iter().filter(|length| **length < 0);
        Ok(short.map(|length| Fail::new("too_short", "p").with("length", length).with("least", 0)).collect())
    }

    fn not_too_long(planks: &Planks) -> Found {
        let long = planks.0.iter().filter(|length| **length > 9);
        Ok(long.map(|length| Fail::new("too_long", "p").warning().with("length", length)).collect())
    }

    static PLANKS: RuleSet<Planks> =
        RuleSet { name: "planks", checks: &[("planks.long", not_too_long), ("planks.short", long_enough)] };

    fn rule(id: &str, enabled: bool, own: &[&str], suggestion: Option<&str>) -> Value {
        json!({
            "rule_id": id, "name": id.to_uppercase(), "severity": "error", "enabled": enabled,
            "messages": "wood", "own_messages": own, "suggestion": suggestion,
        })
    }

    fn setting(rules: Value) -> (Rules, Texts) {
        let english = json!({
            "wood": {"too_short": {"fail": "{length} is below {least}"}, "help": "Buy planks"},
            "money": {"too_long": {"fail": "{length} is long", "suggestion": "Saw {length}"}},
        });
        let files = Files::new(&[
            ("core/validation/messages/en.json", english),
            ("core/validation/messages/de.json", json!({"wood": {"too_short": {"fail": "{length} statt {least}"}}})),
        ]);
        let texts = Texts::open(&files.registries(), &running("one", &["core/validation"]), TEXTS, "de").unwrap();
        (serde_json::from_value(json!({ "planks": rules })).unwrap(), texts)
    }

    fn shipped() -> (Rules, Texts) {
        setting(json!([
            rule("planks.short", true, &[], Some("wood.help")),
            rule("planks.long", true, &["other"], None),
        ]))
    }

    fn split(new: &[i32], stored: Option<&[i32]>) -> (Vec<Finding>, Vec<Finding>) {
        let (rules, texts) = shipped();
        let stored = stored.map(|lengths| Planks(lengths.to_vec()));
        let equal = |a: &Finding, b: &Finding| a.message == b.message;
        PLANKS.compare(&rules, &texts, &Planks(new.to_vec()), stored.as_ref(), equal).unwrap()
    }

    #[test]
    fn a_refusal_reads_as_in_python() {
        let (blocking, warnings) = split(&[12, -1, -2, -3, -4], None);
        let Err(Stop::Refuse(refusal)) = PLANKS.pass("validation_failed", None, &blocking, warnings) else {
            panic!("the write passed")
        };
        assert_eq!(refusal.status, StatusCode::UNPROCESSABLE_ENTITY);
        let detail = refusal.detail;
        let names: Vec<&String> = detail.as_object().unwrap().keys().collect();
        assert_eq!(
            names,
            ["error", "code", "message", "rule_set", "rule_sets", "status", "results", "errors", "warnings"]
        );
        assert_eq!(detail["code"], "planks.short");
        assert_eq!(detail["message"], "-1 statt 0; -2 statt 0; -3 statt 0 (+1)");
        assert_eq!(detail["results"].as_array().unwrap().len(), 5);
        assert_eq!(
            detail["errors"][0].to_string(),
            r#"{"rule_id":"planks.short","code":"planks.short","rule_name":"PLANKS.SHORT","severity":"error","message":"-1 statt 0","params":{"length":"-1","least":"0"},"element_ref":"p","suggestion":"Buy planks"}"#
        );
        // A key the section does not have is read from the shared one, and a suggestion gets no values.
        assert_eq!(detail["warnings"][0]["message"], "12 is long");
        assert_eq!(detail["warnings"][0]["suggestion"], "Saw {length}");
        assert_eq!(detail["warnings"][0]["severity"], "warning");
    }

    #[test]
    fn an_edit_answers_for_what_it_breaks() {
        assert!(split(&[-1], Some(&[-1])).0.is_empty());
        assert_eq!(split(&[-1, -2], Some(&[-1])).0.len(), 1);
        assert_eq!(split(&[-1], Some(&[1])).0.len(), 1);
        let (blocking, warnings) = split(&[12], Some(&[12]));
        assert_eq!((blocking.len(), warnings.len()), (0, 1));
        assert_eq!(PLANKS.pass("validation_failed", None, &blocking, warnings).unwrap().len(), 1);
    }

    #[test]
    fn other_rules_are_left_to_python() {
        let planks = Planks(vec![-1]);
        let judge = |rules: Value| {
            let (rules, texts) = setting(rules);
            PLANKS.judge(&rules, &texts, &planks).map(|found| found.len())
        };
        let long = || rule("planks.long", true, &[], None);
        assert_eq!(judge(json!([rule("planks.short", true, &[], None), long()])).unwrap(), 1);
        assert_eq!(judge(json!([rule("planks.short", false, &[], None), long()])).unwrap(), 0);
        assert!(judge(json!([rule("planks.short", true, &[], None)])).is_err());
        assert!(judge(json!([rule("planks.new", true, &[], None), long()])).is_err());
    }
}
