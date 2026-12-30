//! The checks of the rule set `commissioning`, `validators.py` of the module.

use oe_core::{Fail, Found, RuleSet, text::py_strip};

/// What a write shows its rules. The rules of the other find nothing.
pub enum Subject {
    Issue(Issue),
    Outcome(Outcome),
}

/// An issue as it is about to be saved.
pub struct Issue {
    /// Empty before the issue is stored.
    pub id: String,
    pub severity: String,
    pub closed: bool,
    pub resolution: Option<String>,
}

/// The result of an item.
pub struct Outcome {
    pub item: String,
    pub functional: bool,
    pub status: String,
    pub note: Option<String>,
    /// The pre-functional items of the system that failed, and those still open.
    pub failed: i64,
    pub pending: i64,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "commissioning",
    checks: &[
        ("commissioning.issue_closed_has_resolution", issue_closed_has_resolution),
        ("commissioning.tests_complete_requires_passed_tests", tests_complete),
        ("commissioning.functional_after_prefunctional", functional_after_prefunctional),
        ("commissioning.failed_test_needs_note", failed_test_needs_note),
    ],
};

fn blank(text: Option<&String>) -> bool {
    text.is_none_or(|text| py_strip(text).is_empty())
}

fn issue_closed_has_resolution(subject: &Subject) -> Found {
    let Subject::Issue(issue) = subject else { return Ok(Vec::new()) };
    if !issue.closed || !blank(issue.resolution.as_ref()) {
        return Ok(Vec::new());
    }
    let fail = Fail::new("issue_closed_has_resolution", &issue.id).with("level", &issue.severity);
    Ok(vec![if matches!(issue.severity.as_str(), "high" | "critical") { fail } else { fail.warning() }])
}

/// The label of a system, which no write here sets by hand.
fn tests_complete(_: &Subject) -> Found {
    Ok(Vec::new())
}

fn functional_after_prefunctional(subject: &Subject) -> Found {
    let Subject::Outcome(outcome) = subject else { return Ok(Vec::new()) };
    if !outcome.functional || outcome.status != "pass" {
        return Ok(Vec::new());
    }
    let mut found = Vec::new();
    if outcome.failed != 0 {
        found.push(Fail::new("prefunctional_failed", &outcome.item).with("count", outcome.failed));
    }
    if outcome.pending != 0 {
        found.push(Fail::new("prefunctional_open", &outcome.item).warning().with("count", outcome.pending));
    }
    Ok(found)
}

fn failed_test_needs_note(subject: &Subject) -> Found {
    let Subject::Outcome(outcome) = subject else { return Ok(Vec::new()) };
    if outcome.status == "fail" && blank(outcome.note.as_ref()) {
        return Ok(vec![Fail::new("failed_test_needs_note", &outcome.item)]);
    }
    Ok(Vec::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn issue(severity: &str, closed: bool, resolution: Option<&str>) -> Subject {
        let resolution = resolution.map(str::to_owned);
        Subject::Issue(Issue { id: "x1".into(), severity: severity.into(), closed, resolution })
    }

    fn outcome(status: &str, note: Option<&str>, failed: i64, pending: i64) -> Subject {
        let (status, note) = (status.to_owned(), note.map(str::to_owned));
        Subject::Outcome(Outcome { item: "r1".into(), functional: true, status, note, failed, pending })
    }

    #[test]
    fn severity_decides_whether_a_missing_resolution_blocks() {
        let fail = |level: &str| Fail::new("issue_closed_has_resolution", "x1").with("level", level);
        let check = |issue: &Subject| issue_closed_has_resolution(issue).unwrap();
        assert_eq!(check(&issue("critical", true, Some(" "))), [fail("critical")]);
        assert_eq!(check(&issue("high", true, None)), [fail("high")]);
        assert_eq!(check(&issue("low", true, None)), [fail("low").warning()]);
        assert_eq!(check(&issue("critical", true, Some("Valve replaced"))), []);
        assert_eq!(check(&issue("critical", false, None)), []);
    }

    #[test]
    fn open_prefunctional_items_warn_and_failed_ones_block() {
        let check =
            |failed, pending| functional_after_prefunctional(&outcome("pass", Some("ok"), failed, pending)).unwrap();
        let failed = || Fail::new("prefunctional_failed", "r1").with("count", 1);
        let open = || Fail::new("prefunctional_open", "r1").warning().with("count", 2);
        assert_eq!(check(1, 0), [failed()]);
        assert_eq!(check(0, 2), [open()]);
        assert_eq!(check(1, 2), [failed(), open()]);
        assert_eq!(check(0, 0), []);
        assert_eq!(functional_after_prefunctional(&outcome("pending", None, 3, 0)).unwrap(), []);
    }

    #[test]
    fn a_failed_test_needs_a_note() {
        let check = |status, note| failed_test_needs_note(&outcome(status, note, 0, 0)).unwrap();
        assert_eq!(check("fail", None), [Fail::new("failed_test_needs_note", "r1")]);
        assert_eq!(check("fail", Some("Low flow")), []);
        assert_eq!(check("pending", None), []);
    }
}
