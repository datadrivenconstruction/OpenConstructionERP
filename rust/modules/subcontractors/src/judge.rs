//! What the rules say of a subcontract, a change or a pay application: one row for every check that
//! passes and one for every finding (`_SubcontractRule` in `core/validation/rules`).

use std::{collections::HashMap, sync::Arc};

use oe_core::{Amounts, Ctx, Severity, Stop, Texts, num::Num, stored::failed};
use serde::{Deserialize, Serialize};
use sqlx::FromRow;
use time::{Date, OffsetDateTime};

const OTHERS: Stop = Stop::Forward("a rule set with other rules than are written here");

#[derive(Deserialize)]
struct Rule {
    rule_id: String,
    name: String,
    severity: Severity,
    enabled: bool,
    category: Option<String>,
}

#[derive(Serialize)]
pub(crate) struct Row {
    pub rule_id: String,
    rule_name: String,
    pub severity: Severity,
    category: String,
    pub passed: bool,
    pub message: String,
    pub element_ref: Option<String>,
    pub suggestion: Option<String>,
}

/// A finding: what it is about and the values in its text.
pub(crate) struct Fail {
    pub element: String,
    pub values: Vec<(&'static str, String)>,
}

/// Judges by the rules of one set, which are asked in their order.
pub(crate) struct Judge {
    rules: Arc<HashMap<String, Vec<Rule>>>,
    set: &'static str,
    asked: usize,
    texts: Texts,
    amounts: Amounts,
    currency: String,
    rows: Vec<Row>,
}

impl Judge {
    /// `currency` is the one of the amounts in the texts.
    pub fn new(ctx: &Ctx, set: &'static str, currency: &str) -> Result<Self, Stop> {
        ctx.state.runs_as_shipped(set)?;
        Ok(Self {
            rules: ctx.registry("tables/validation_rules.json")?,
            set,
            asked: 0,
            texts: ctx.texts("core/validation/messages")?,
            amounts: ctx.amounts()?,
            currency: oe_core::text::py_strip(currency).to_owned(),
            rows: Vec::new(),
        })
    }

    pub fn amount(&self, value: Num) -> Result<String, Stop> {
        self.amounts.say(value, &self.currency, None)
    }

    pub fn check(&mut self, rule: &str, fails: Vec<Fail>) -> Result<(), Stop> {
        self.ask(rule, None, None, fails)
    }

    /// The same for a rule that shares its suggestion with others.
    pub fn check_as(&mut self, rule: &str, suggestion: &str, fails: Vec<Fail>) -> Result<(), Stop> {
        self.ask(rule, None, Some(suggestion), fails)
    }

    fn ask(
        &mut self,
        id: &str,
        severity: Option<Severity>,
        suggestion: Option<&str>,
        fails: Vec<Fail>,
    ) -> Result<(), Stop> {
        let rule = self.rules.get(self.set).and_then(|rules| rules.get(self.asked));
        let rule = rule.filter(|rule| rule.rule_id == id && rule.enabled).ok_or(OTHERS)?;
        self.asked += 1;
        let row = |message: String, element_ref: Option<String>, suggestion: Option<String>| Row {
            rule_id: rule.rule_id.clone(),
            rule_name: rule.name.clone(),
            severity: severity.unwrap_or(rule.severity),
            category: rule.category.clone().unwrap_or_default(),
            passed: element_ref.is_none(),
            message,
            element_ref,
            suggestion,
        };
        if fails.is_empty() {
            self.rows.push(row(self.texts.say("common.ok", &[])?, None, None));
            return Ok(());
        }
        let advice = suggestion.map_or_else(|| format!("{id}.suggestion"), str::to_owned);
        let advice = self.texts.say(&advice, &[])?;
        for fail in fails {
            let values: Vec<(&str, &str)> = fail.values.iter().map(|(name, value)| (*name, value.as_str())).collect();
            let message = self.texts.say(&format!("{id}.fail"), &values)?;
            self.rows.push(row(message, Some(fail.element), Some(advice.clone())));
        }
        Ok(())
    }

    /// Which documents are missing, unsigned or expired. Without a list of them there is no row.
    pub fn documents(&mut self, asked: &Asked, held: &[Held], element: &str) -> Result<(), Stop> {
        const RULE: &str = "subcontract.required_documents";
        if asked.required.is_empty() {
            self.asked += 1;
            return Ok(());
        }
        let mut fails = Vec::new();
        for (role, state) in gaps(asked, held) {
            let key = format!("subcontract.document_roles.{role}");
            let document = if self.texts.has(&key)? { self.texts.say(&key, &[])? } else { role.replace('_', " ") };
            let state = self.texts.say(&format!("{RULE}.states.{state}"), &[])?;
            fails.push(Fail { element: element.to_owned(), values: vec![("document", document), ("state", state)] });
        }
        let severity = if asked.blocks { Severity::Error } else { Severity::Warning };
        self.ask(RULE, Some(severity), None, fails)
    }

    pub fn done(self) -> Result<Vec<Row>, Stop> {
        let all = self.rules.get(self.set).is_some_and(|rules| rules.len() == self.asked);
        if all { Ok(self.rows) } else { Err(OTHERS) }
    }
}

/// The documents every subcontract needs on file, and whether one that lacks refuses what is done.
pub(crate) struct Asked {
    pub required: Vec<crate::RequiredDocument>,
    pub blocks: bool,
}

#[derive(FromRow)]
pub(crate) struct Held {
    role: String,
    signed: bool,
    until: Option<Date>,
}

pub(crate) async fn held(ctx: &Ctx, agreement: &str) -> Result<Vec<Held>, Stop> {
    sqlx::query_as(
        "SELECT doc_role AS role, signed_date IS NOT NULL AS signed, valid_until AS until \
           FROM oe_subcontractors_agreement_document WHERE agreement_id = $1",
    )
    .bind(agreement)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

/// `check_required_documents`: a role that is asked for twice is judged once, as first asked.
pub(crate) fn gaps<'a>(asked: &'a Asked, held: &[Held]) -> Vec<(&'a str, &'static str)> {
    let today = OffsetDateTime::now_utc().date();
    let mut found: Vec<(&str, &str)> = Vec::new();
    for (at, wanted) in asked.required.iter().enumerate() {
        let role = wanted.role.as_str();
        if asked.required[..at].iter().any(|before| before.role == role) {
            continue;
        }
        let of_role: Vec<&Held> = held.iter().filter(|document| document.role == role).collect();
        let signed: Vec<_> = of_role.iter().filter(|document| !wanted.signed || document.signed).collect();
        let state = match () {
            () if of_role.is_empty() => "missing",
            () if signed.is_empty() => "unsigned",
            () if signed.iter().all(|document| document.until.is_some_and(|until| until < today)) => "expired",
            () => continue,
        };
        found.push((role, state));
    }
    found
}

/// `package_label`: the number of the line and its name, cut to forty characters.
pub(crate) fn label(at: usize, name: &str) -> String {
    let name = oe_core::text::py_strip(name);
    match name.chars().count() {
        0 => format!("{}", at + 1),
        1..=40 => format!("{} ({name})", at + 1),
        _ => format!("{} ({}...)", at + 1, name.chars().take(37).collect::<String>()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_long_name_is_cut() {
        assert_eq!(label(0, "  "), "1");
        assert_eq!(label(1, " Roof "), "2 (Roof)");
        assert_eq!(label(2, &"a".repeat(41)), format!("3 ({}...)", "a".repeat(37)));
    }

    #[test]
    fn a_renewed_document_counts() {
        let role = |signed| crate::RequiredDocument { role: "insurance".into(), signed };
        let of = |signed, until| Held { role: "insurance".into(), signed, until };
        let (past, asked) = (Some(Date::MIN), |signed| Asked { required: vec![role(signed)], blocks: false });
        assert_eq!(gaps(&asked(false), &[]), [("insurance", "missing")]);
        assert_eq!(gaps(&asked(true), &[of(false, None)]), [("insurance", "unsigned")]);
        assert_eq!(gaps(&asked(true), &[of(true, past), of(false, None)]), [("insurance", "expired")]);
        assert!(gaps(&asked(true), &[of(true, past), of(true, None)]).is_empty());
    }
}
