//! The checks of the rule set `inspections`, `validators.py` of the module.

use oe_core::{
    Fail, Found, RuleSet, Stop,
    stored::Record,
    text::{day, py_strip},
};
use time::{Date, OffsetDateTime};

use crate::write::contradicts;

/// What the rules look at. A new inspection has no id yet.
#[derive(Clone)]
pub struct Subject {
    pub id: String,
    pub status: String,
    pub result: Option<String>,
    pub inspector_id: Option<String>,
    pub inspection_date: Option<String>,
    pub checklist: Vec<Record>,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "inspections",
    checks: &[
        ("inspections.result_matches_checklist", result_matches_checklist),
        ("inspections.completed_has_inspector", completed_has_inspector),
        ("inspections.completed_has_result", completed_has_result),
        ("inspections.not_overdue", not_overdue),
    ],
};

fn result_matches_checklist(one: &Subject) -> Found {
    let count = one.checklist.iter().filter(|item| item.get("response").is_some_and(contradicts)).count();
    if one.result.as_deref() != Some("pass") || count == 0 {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("result_contradicts_checklist", &one.id).with("result", "pass").with("count", count)])
}

fn named_when_completed(one: &Subject, field: &str, value: Option<&str>) -> Found {
    if one.status != "completed" || value.is_some_and(|value| !py_strip(value).is_empty()) {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("field_required_for_state", &one.id).with("state", "completed").with("field", field)])
}

fn completed_has_inspector(one: &Subject) -> Found {
    named_when_completed(one, "inspector_id", one.inspector_id.as_deref())
}

fn completed_has_result(one: &Subject) -> Found {
    named_when_completed(one, "result", one.result.as_deref())
}

/// `parse_day` for what the column holds: a day, or a day that is none. Python reads other forms too.
fn planned(text: &str) -> Result<Option<Date>, Stop> {
    let text = py_strip(text);
    let shape = text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() });
    if text.is_empty() || (text.len() == 10 && shape) {
        return Ok(day(text));
    }
    Err(Stop::Forward("an inspection date in another form"))
}

fn not_overdue(one: &Subject) -> Found {
    if one.status != "scheduled" {
        return Ok(Vec::new());
    }
    let late = one.inspection_date.as_deref().map(planned).transpose()?.flatten();
    let late = late.filter(|day| *day < OffsetDateTime::now_utc().date());
    Ok(late
        .map(|day| Fail::new("overdue", &one.id).with("status", "scheduled").with("date", day))
        .into_iter()
        .collect())
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn subject(status: &str, result: Option<&str>) -> Subject {
        Subject {
            id: "i".into(),
            status: status.into(),
            result: result.map(Into::into),
            inspector_id: Some(" ".into()),
            inspection_date: None,
            checklist: Vec::new(),
        }
    }

    #[test]
    fn a_pass_over_failed_checks() {
        let mut one = subject("in_progress", Some("pass"));
        assert!(result_matches_checklist(&one).unwrap().is_empty());
        for response in [json!("No"), json!("yes"), json!(false), json!(null)] {
            one.checklist.push(Record::from_iter([("response".to_owned(), response)]));
        }
        let fail = Fail::new("result_contradicts_checklist", "i").with("result", "pass").with("count", 2);
        assert_eq!(result_matches_checklist(&one).unwrap(), [fail]);
    }

    #[test]
    fn a_completed_one_is_signed() {
        let done = subject("completed", None);
        assert_eq!((completed_has_inspector(&done).unwrap().len(), completed_has_result(&done).unwrap().len()), (1, 1));
        let open = subject("scheduled", None);
        assert!(completed_has_inspector(&open).unwrap().is_empty() && completed_has_result(&open).unwrap().is_empty());
    }

    #[test]
    fn days_that_passed() {
        let mut one = subject("scheduled", None);
        for (date, count) in [("2001-02-03", 1), ("2999-01-01", 0), ("2026-13-45", 0), ("", 0)] {
            one.inspection_date = Some(date.into());
            assert_eq!(not_overdue(&one).unwrap().len(), count, "{date}");
        }
        one.inspection_date = Some("2026-W01-1".into());
        assert!(not_overdue(&one).is_err());
    }
}
