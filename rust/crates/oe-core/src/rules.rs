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

use crate::{Amounts, Ctx, Refusal, Stop, Texts, language::SUPPORTED, num::Num};

const TABLE: &str = "tables/validation_rules.json";
const TEXTS: &str = "core/validation/messages";
/// The section of the texts that rules of several modules share.
const SHARED: &str = "money";
const WORDED: Stop = Stop::Forward("a broken rule that Python words");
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
    text: Text,
    element: String,
    severity: Option<Severity>,
    params: Vec<(&'static str, Param)>,
}

#[derive(Debug)]
enum Param {
    Told(Value),
    /// An amount and its currency, which every language writes in its own way.
    Amount(Num, String),
}

/// Equal when Python would write the same.
impl PartialEq for Param {
    fn eq(&self, other: &Self) -> bool {
        match (self, other) {
            (Self::Told(a), Self::Told(b)) => a == b,
            (Self::Amount(a, unit), Self::Amount(b, other)) => (a.to_string(), unit) == (b.to_string(), other),
            _ => false,
        }
    }
}

impl Eq for Param {}

#[derive(Debug, PartialEq, Eq)]
enum Text {
    Key(&'static str),
    /// Words that Python has in its code, for a rule without texts of its own.
    Said(String),
}

/// What a check returns: nothing when the record passes.
pub type Found = Result<Vec<Fail>, Stop>;

impl Fail {
    /// `key` is the part of the text key between the section and `.fail`; `element` the `ref` of the rule.
    #[must_use]
    pub fn new(key: &'static str, element: &str) -> Self {
        Self { text: Text::Key(key), element: element.to_owned(), severity: None, params: Vec::new() }
    }

    /// A finding of a rule that is no `MoneyRule`: its message is in the code, in English, and it has no suggestion.
    #[must_use]
    pub fn said(message: String, element: &str) -> Self {
        Self { text: Text::Said(message), element: element.to_owned(), severity: None, params: Vec::new() }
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
        self.params.push((name, Param::Told(Value::String(value.to_string()))));
        self
    }

    /// An amount as `sentence_amount(value, currency)` writes it.
    #[must_use]
    pub fn with_amount(mut self, name: &'static str, value: Num, currency: &str) -> Self {
        self.params.push((name, Param::Amount(value, currency.to_owned())));
        self
    }

    /// `MoneyRule.total_mismatch`: a total that is more than a cent away from the sum of its parts.
    pub fn total(element: &str, label: &str, stated: Num, expected: Num, currency: &str) -> Result<Option<Self>, Stop> {
        Self::total_within(Num::new(1, 2), element, label, stated, expected, currency)
    }

    /// The same for a set that allows another difference.
    pub fn total_within(
        slack: Num,
        element: &str,
        label: &str,
        stated: Num,
        expected: Num,
        currency: &str,
    ) -> Result<Option<Self>, Stop> {
        if !stated.minus(expected)?.abs().compare(slack)?.is_gt() {
            return Ok(None);
        }
        let fail = Self::new("total_matches_lines", element).with("label", label);
        Ok(Some(fail.with_amount("stated", stated, currency).with_amount("expected", expected, currency)))
    }

    /// A detail that is a list. No text shows it.
    #[must_use]
    pub fn with_list(mut self, name: &'static str, values: &[String]) -> Self {
        self.params.push((name, Param::Told(json!(values))));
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
    /// The section its texts are in. None where the words are in the code.
    messages: Option<String>,
    /// The keys that are in this section. Empty when all are.
    own_messages: Vec<String>,
    /// The one suggestion of all its findings, where they have none of their own.
    suggestion: Option<String>,
    #[serde(default)]
    category: Option<String>,
}

/// The language of the answer.
struct Voice {
    texts: Texts,
    amounts: Amounts,
}

impl About {
    fn finding(&self, fail: Fail, voice: &Voice) -> Result<Finding, Stop> {
        let texts = &voice.texts;
        let told = |(name, param): (&'static str, Param)| -> Result<(&'static str, Value), Stop> {
            let value = match param {
                Param::Told(value) => value,
                Param::Amount(value, currency) => Value::String(voice.amounts.say(value, &currency, None)?),
            };
            Ok((name, value))
        };
        let params = fail.params.into_iter().map(told).collect::<Result<Vec<_>, _>>()?;
        let (message, suggestion) = match (fail.text, &self.messages) {
            (Text::Said(message), None) => (message, None),
            (Text::Key(key), Some(section)) => {
                let own = self.own_messages.is_empty() || self.own_messages.iter().any(|name| name == key);
                let text = format!("{}.{key}", if own { section.as_str() } else { SHARED });
                let values: Vec<(&str, &str)> =
                    params.iter().filter_map(|(name, value)| Some((*name, value.as_str()?))).collect();
                let suggestion = match &self.suggestion {
                    Some(key) => texts.say(key, &[])?,
                    None => texts.say(&format!("{text}.suggestion"), &[])?,
                };
                (texts.say(&format!("{text}.fail"), &values)?, Some(suggestion))
            }
            _ => return Err(UNKNOWN),
        };
        Ok(Finding {
            rule_id: self.rule_id.clone(),
            code: self.rule_id.clone(),
            rule_name: self.name.clone(),
            severity: fail.severity.unwrap_or(self.severity),
            message,
            params: params.into_iter().map(|(name, value)| (name.to_owned(), value)).collect(),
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
    pub element_ref: String,
    pub suggestion: Option<String>,
}

type Rules = HashMap<String, Vec<About>>;

/// One row of a report that also tells what passed, `RuleResult` in Python.
#[derive(Debug, Serialize)]
pub struct Row {
    pub rule_id: String,
    rule_name: String,
    pub severity: Severity,
    category: String,
    pub passed: bool,
    pub message: String,
    pub element_ref: String,
    pub suggestion: Option<String>,
}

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
        let (blocking, warnings) = self.split(ctx, new, stored, same_words)?;
        self.pass(&Words { error: "validation_failed", ..Words::default() }, &blocking, warnings)
    }

    /// `enforce_money_rules`: the same with the name of the money rules, and with the `operation` of
    /// the Python call in the refusal. A set that is not registered, a 503, is Python's to answer.
    pub fn gate_money(&self, ctx: &Ctx, operation: &str, new: &S, stored: Option<&S>) -> Result<Vec<Finding>, Stop> {
        let (blocking, warnings) = self.split(ctx, new, stored, same_words)?;
        let words = Words { error: "money_rules_failed", operation: Some(operation), ..Words::default() };
        self.pass(&words, &blocking, warnings)
    }

    /// `enforce_rule_set`, where `error` is the `error_code` of the Python call.
    pub fn gate_as(&self, ctx: &Ctx, error: &str, new: &S) -> Result<Vec<Finding>, Stop> {
        let (blocking, warnings) = self.split(ctx, new, None, same_words)?;
        self.pass(&Words { error, ..Words::default() }, &blocking, warnings)
    }

    /// For a write that only asks whether any rule refuses it: Python answers when one does. The rules
    /// that only warn need no check here.
    pub fn passes(&self, ctx: &Ctx, record: &S) -> Result<(), Stop> {
        ctx.state.runs_as_shipped(self.name)?;
        self.none_refuses(&*ctx.registry::<Rules>(TABLE)?, record)
    }

    fn none_refuses(&self, rules: &Rules, record: &S) -> Result<(), Stop> {
        for rule in rules.get(self.name).ok_or(UNKNOWN)? {
            if rule.enabled && rule.severity == Severity::Error {
                let (_, check) = self.checks.iter().find(|(id, _)| *id == rule.rule_id).ok_or(UNKNOWN)?;
                if !check(record)?.is_empty() {
                    return Err(WORDED);
                }
            }
        }
        Ok(())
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
        let words = Words { error: "quality_rules_failed", message: Some(message), ..Words::default() };
        self.pass(&words, &blocking, warnings)
    }

    /// Every finding in `language`, for a route that shows findings and takes its own `locale`. A
    /// language that is not one of the interface is left to Python.
    pub fn report(&self, ctx: &Ctx, language: &str, record: &S) -> Result<Vec<Finding>, Stop> {
        if !SUPPORTED.contains(&language) {
            return Err(Stop::Forward("findings in a language that is not of the interface"));
        }
        ctx.state.runs_as_shipped(self.name)?;
        let rules = ctx.registry::<Rules>(TABLE)?;
        let texts = Texts::open(&ctx.settings.registries, &ctx.state, TEXTS, language)?;
        let amounts = Amounts::open(&ctx.settings.registries, &ctx.state, language)?;
        self.judge(&rules, &Voice { texts, amounts }, record)
    }

    /// `validation_engine.validate` for a read: every broken rule of the set, with its texts in
    /// `language`, a code of [`crate::language::SUPPORTED`].
    pub fn findings(&self, ctx: &Ctx, record: &S, language: &str) -> Result<Vec<Finding>, Stop> {
        self.report(ctx, language, record)
    }

    /// The whole report of a set whose texts are under the rule ids: a passing rule is a row of its
    /// own. A [`Fail`] with a key names the text of its message; an empty one is `{rule_id}.fail`.
    pub fn rows(&self, ctx: &Ctx, record: &S, element: &str) -> Result<Vec<Row>, Stop> {
        ctx.state.runs_as_shipped(self.name)?;
        let rules = ctx.registry::<Rules>(TABLE)?;
        let rules = rules.get(self.name).filter(|rules| rules.len() == self.checks.len()).ok_or(UNKNOWN)?;
        let (texts, amounts) = (ctx.texts(TEXTS)?, ctx.amounts()?);
        let mut rows = Vec::new();
        for rule in rules.iter().filter(|rule| rule.enabled) {
            let (_, check) = self.checks.iter().find(|(id, _)| *id == rule.rule_id).ok_or(UNKNOWN)?;
            let row = |passed, message, element_ref, suggestion| {
                Ok::<_, Stop>(Row {
                    rule_id: rule.rule_id.clone(),
                    rule_name: rule.name.clone(),
                    severity: rule.severity,
                    category: rule.category.clone().ok_or(UNKNOWN)?,
                    passed,
                    message,
                    element_ref,
                    suggestion,
                })
            };
            let fails = check(record)?;
            if fails.is_empty() {
                rows.push(row(true, texts.say("common.ok", &[])?, element.to_owned(), None)?);
            }
            for fail in fails {
                let key = match fail.text {
                    Text::Key("") => format!("{}.fail", rule.rule_id),
                    Text::Key(key) => key.to_owned(),
                    Text::Said(_) => return Err(UNKNOWN),
                };
                let mut params = Vec::new();
                for (name, param) in fail.params {
                    params.push((
                        name,
                        match param {
                            Param::Told(Value::String(value)) => value,
                            Param::Told(_) => return Err(UNKNOWN),
                            Param::Amount(value, currency) => amounts.say(value, &currency, None)?,
                        },
                    ));
                }
                let values: Vec<(&str, &str)> = params.iter().map(|(name, value)| (*name, value.as_str())).collect();
                let message = texts.say(&key, &values)?;
                let suggestion = texts.say(&format!("{}.suggestion", rule.rule_id), &[])?;
                rows.push(row(false, message, fail.element, Some(suggestion))?);
            }
        }
        Ok(rows)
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
        let voice = Voice { texts: ctx.texts(TEXTS)?, amounts: ctx.amounts()? };
        self.compare(&rules, &voice, new, stored, equal)
    }

    fn compare(
        &self,
        rules: &Rules,
        voice: &Voice,
        new: &S,
        stored: Option<&S>,
        equal: impl Fn(&Finding, &Finding) -> bool,
    ) -> Result<(Vec<Finding>, Vec<Finding>), Stop> {
        let found = self.judge(rules, voice, new)?;
        let of = |severity: Severity| found.iter().filter(move |finding| finding.severity == severity).cloned();
        let mut blocking: Vec<Finding> = of(Severity::Error).collect();
        if let Some(stored) = stored.filter(|_| !blocking.is_empty()) {
            let before = self.judge(rules, voice, stored)?;
            let had = |error: &Finding| before.iter().any(|old| old.severity == Severity::Error && equal(old, error));
            blocking.retain(|error| !had(error));
        }
        Ok((blocking, of(Severity::Warning).collect()))
    }

    /// Every finding, in the order of the rules in Python.
    fn judge(&self, rules: &Rules, voice: &Voice, record: &S) -> Result<Vec<Finding>, Stop> {
        let rules = rules.get(self.name).filter(|rules| rules.len() == self.checks.len()).ok_or(UNKNOWN)?;
        let mut found = Vec::new();
        for rule in rules {
            let (_, check) = self.checks.iter().find(|(id, _)| *id == rule.rule_id).ok_or(UNKNOWN)?;
            if rule.enabled {
                for fail in check(record)? {
                    found.push(rule.finding(fail, voice)?);
                }
            }
        }
        Ok(found)
    }

    /// Refuse with the one body all gates of Python have, or let the write pass.
    fn pass(&self, words: &Words, blocking: &[Finding], warnings: Vec<Finding>) -> Result<Vec<Finding>, Stop> {
        let Some(first) = blocking.first() else { return Ok(warnings) };
        let results: Vec<&Finding> = blocking.iter().chain(&warnings).collect();
        let mut detail = json!({
            "error": words.error,
            "code": first.rule_id,
            "message": words.message.clone().unwrap_or_else(|| heads(blocking)),
            "rule_set": self.name,
            "rule_sets": [self.name],
            "status": "errors",
            "results": results,
            "errors": blocking,
            "warnings": warnings,
        });
        if let Some(operation) = words.operation {
            detail["operation"] = operation.into();
        }
        Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into())
    }
}

/// What the gates say each in its own way.
#[derive(Default)]
struct Words<'a> {
    error: &'a str,
    /// In place of the first messages.
    message: Option<String>,
    operation: Option<&'a str>,
}

/// When an error is one the stored record had, for all gates but the one of the quality rules.
fn same_words(a: &Finding, b: &Finding) -> bool {
    (&a.rule_id, &a.message) == (&b.rule_id, &b.message)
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

    fn setting(rules: Value) -> (Rules, Voice) {
        let english = json!({
            "wood": {"too_short": {"fail": "{length} is below {least}"}, "help": "Buy planks"},
            "money": {
                "too_long": {"fail": "{length} is long", "suggestion": "Saw {length}"},
                "total_matches_lines": {"fail": "{label}: {stated}, not {expected}", "suggestion": "Add up"},
            },
        });
        let files = Files::new(&[
            ("core/validation/messages/en.json", english),
            ("core/validation/messages/de.json", json!({"wood": {"too_short": {"fail": "{length} statt {least}"}}})),
        ]);
        let texts = Texts::open(&files.registries(), &running("one", &["core/validation"]), TEXTS, "de").unwrap();
        let voice = Voice { texts, amounts: crate::amounts::tests::amounts("de") };
        (serde_json::from_value(json!({ "planks": rules })).unwrap(), voice)
    }

    fn shipped() -> (Rules, Voice) {
        setting(json!([
            rule("planks.short", true, &[], Some("wood.help")),
            rule("planks.long", true, &["other"], None),
        ]))
    }

    fn split(new: &[i32], stored: Option<&[i32]>) -> (Vec<Finding>, Vec<Finding>) {
        let (rules, voice) = shipped();
        let stored = stored.map(|lengths| Planks(lengths.to_vec()));
        let equal = |a: &Finding, b: &Finding| a.message == b.message;
        PLANKS.compare(&rules, &voice, &Planks(new.to_vec()), stored.as_ref(), equal).unwrap()
    }

    fn words() -> Words<'static> {
        Words { error: "validation_failed", ..Words::default() }
    }

    #[test]
    fn a_refusal_reads_as_in_python() {
        let (blocking, warnings) = split(&[12, -1, -2, -3, -4], None);
        let Err(Stop::Refuse(refusal)) = PLANKS.pass(&words(), &blocking, warnings) else { panic!("the write passed") };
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
    fn python_words_what_is_refused() {
        let (rules, _) = shipped();
        assert!(PLANKS.none_refuses(&rules, &Planks(vec![1])).is_ok());
        assert!(PLANKS.none_refuses(&rules, &Planks(vec![-1])).is_err());
        let (unknown, _) = setting(json!([rule("planks.wide", true, &[], None)]));
        assert!(PLANKS.none_refuses(&unknown, &Planks(vec![1])).is_err());
    }

    #[test]
    fn an_edit_answers_for_what_it_breaks() {
        assert!(split(&[-1], Some(&[-1])).0.is_empty());
        assert_eq!(split(&[-1, -2], Some(&[-1])).0.len(), 1);
        assert_eq!(split(&[-1], Some(&[1])).0.len(), 1);
        let (blocking, warnings) = split(&[12], Some(&[12]));
        assert_eq!((blocking.len(), warnings.len()), (0, 1));
        assert_eq!(PLANKS.pass(&words(), &blocking, warnings).unwrap().len(), 1);
    }

    #[test]
    fn the_money_rules_name_the_operation() {
        let (blocking, warnings) = split(&[-1], None);
        let words = Words { error: "money_rules_failed", operation: Some("create"), ..Words::default() };
        let Err(Stop::Refuse(refusal)) = PLANKS.pass(&words, &blocking, warnings) else { panic!("the write passed") };
        let last = refusal.detail.as_object().unwrap().iter().next_back().unwrap();
        assert_eq!((last.0.as_str(), last.1), ("operation", &json!("create")));
        assert_eq!(refusal.detail["error"], "money_rules_failed");
    }

    #[test]
    fn a_rule_without_texts_says_its_own() {
        let mut about = rule("planks.short", true, &[], None);
        about["messages"] = Value::Null;
        let about: About = serde_json::from_value(about).unwrap();
        let (_, voice) = shipped();
        let fail = Fail::said("Plank a is short".to_owned(), "a").with_list("planks", &["a".to_owned()]);
        let finding = serde_json::to_value(about.finding(fail, &voice).unwrap()).unwrap();
        assert_eq!(finding["message"], "Plank a is short");
        assert_eq!(finding["params"], json!({"planks": ["a"]}));
        assert_eq!(finding["suggestion"], Value::Null);
        assert!(about.finding(Fail::new("too_short", "a"), &voice).is_err());
    }

    #[test]
    fn a_total_names_both_amounts_as_the_language_writes_them() {
        let total = |stated: u128| Fail::total("t", "lines", Num::new(stated, 2), Num::new(123_450, 2), "EUR").unwrap();
        assert_eq!([123_451, 123_449, 123_450].map(total), [None, None, None]);
        let about: About = serde_json::from_value(rule("planks.total", true, &["other"], None)).unwrap();
        let finding = about.finding(total(123_452).unwrap(), &shipped().1).unwrap();
        assert_eq!(finding.message, "lines: 1.234,52 €, not 1.234,50 €");
        assert_eq!(
            Value::Object(finding.params),
            json!({"label": "lines", "stated": "1.234,52 €", "expected": "1.234,50 €"})
        );
    }

    #[test]
    fn other_rules_are_left_to_python() {
        let planks = Planks(vec![-1]);
        let judge = |rules: Value| {
            let (rules, voice) = setting(rules);
            PLANKS.judge(&rules, &voice, &planks).map(|found| found.len())
        };
        let long = || rule("planks.long", true, &[], None);
        assert_eq!(judge(json!([rule("planks.short", true, &[], None), long()])).unwrap(), 1);
        assert_eq!(judge(json!([rule("planks.short", false, &[], None), long()])).unwrap(), 0);
        assert!(judge(json!([rule("planks.short", true, &[], None)])).is_err());
        assert!(judge(json!([rule("planks.new", true, &[], None), long()])).is_err());
    }
}
