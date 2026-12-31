//! What follows from the dates and the reviews of a submittal, as of one day.

use oe_core::{Stop, stored::Record, text::py_strip};
use serde::Serialize;
use serde_json::Value;
use time::{Date, Duration, Month};

/// The decisions of a reviewer, each with the letter of its usual stamp.
pub const STAMPS: [(&str, &str); 4] =
    [("approved", "A"), ("approved_as_noted", "B"), ("revise_and_resubmit", "C"), ("rejected", "D")];
pub const OUTCOMES: [&str; 4] = [STAMPS[0].0, STAMPS[1].0, STAMPS[2].0, STAMPS[3].0];

/// The stored values that count.
#[derive(Default)]
pub struct Facts<'a> {
    pub status: &'a str,
    pub outcome: Option<&'a str>,
    pub code: Option<&'a str>,
    pub submitted: Option<&'a str>,
    pub returned: Option<&'a str>,
    /// Days for a review.
    pub period: Option<i32>,
    pub on_site: Option<&'a str>,
    /// Lead time in weeks.
    pub weeks: Option<i32>,
    pub revision: i32,
    pub history: &'a [Value],
}

/// `None` says that the stored values do not tell.
#[derive(Debug, Default, PartialEq, Serialize)]
pub struct Tracking {
    review_outcome: Option<String>,
    review_code: Option<String>,
    may_proceed: bool,
    resubmit_for_record: bool,
    days_in_review: Option<i64>,
    review_due_date: Option<String>,
    review_overdue_days: Option<i64>,
    approval_needed_by: Option<String>,
    approval_late_days: Option<i64>,
    submit_by_date: Option<String>,
}

impl Tracking {
    pub fn of(facts: &Facts, today: Date) -> Result<Self, Stop> {
        let outcome = outcome(facts);
        let may_proceed = matches!(outcome, Some("approved" | "approved_as_noted"));
        let code = outcome.and_then(|outcome| {
            let stored = py_strip(facts.code.unwrap_or_default());
            if stored.is_empty() {
                STAMPS.iter().find(|stamp| stamp.0 == outcome).map(|stamp| stamp.1)
            } else {
                Some(stored)
            }
        });
        let reviewed = matches!(facts.status, "submitted" | "under_review");
        let submitted = day(facts.submitted)?;
        let returned = day(facts.returned)?;
        let period = facts.period.filter(|days| *days >= 0).map(i64::from);
        let weeks = facts.weeks.filter(|weeks| *weeks >= 0).map(i64::from);
        let due = later(submitted, period)?;
        let needed_by = later(day(facts.on_site)?, weeks.map(|weeks| -7 * weeks))?;
        let pursued =
            matches!(facts.status, "draft" | "submitted" | "under_review" | "revise_and_resubmit" | "rejected")
                && !may_proceed;
        let since = |day: Date| (today - day).whole_days().max(0);
        let end = returned.or(reviewed.then_some(today));
        Ok(Self {
            review_outcome: outcome.map(str::to_owned),
            review_code: code.map(str::to_owned),
            may_proceed,
            resubmit_for_record: outcome == Some("approved_as_noted") && owes_a_copy(facts)?,
            days_in_review: submitted.zip(end).map(|(from, to)| (to - from).whole_days()).filter(|days| *days >= 0),
            review_due_date: due.map(written),
            review_overdue_days: due.filter(|_| reviewed).map(since),
            approval_needed_by: needed_by.map(written),
            approval_late_days: needed_by.filter(|_| pursued).map(since),
            submit_by_date: later(needed_by, period.map(|days| -days))?.map(written),
        })
    }

    pub fn review_overdue(&self) -> bool {
        self.review_overdue_days.is_some_and(|days| days > 0)
    }

    pub fn approval_late(&self) -> bool {
        self.approval_late_days.is_some_and(|days| days > 0)
    }

    pub fn outcome(&self) -> Option<&str> {
        self.review_outcome.as_deref()
    }

    pub fn may_proceed(&self) -> bool {
        self.may_proceed
    }

    /// Whether a review period and a day of submission are there to say when it is due.
    pub fn review_due_known(&self) -> bool {
        self.review_overdue_days.is_some()
    }

    /// The days past the date an approval was needed by, with that date; nothing while it is not late.
    pub fn late_by(&self) -> Option<(i64, &str)> {
        self.approval_late_days.filter(|days| *days > 0).zip(self.approval_needed_by.as_deref())
    }

    pub fn needed_by_known(&self) -> bool {
        self.approval_needed_by.is_some()
    }
}

/// An older row has no stored decision; then a status that is one counts.
fn outcome<'a>(facts: &Facts<'a>) -> Option<&'a str> {
    let stored = py_strip(facts.outcome.unwrap_or_default());
    if stored.is_empty() {
        Some(py_strip(facts.status)).filter(|status| OUTCOMES.contains(status))
    } else {
        Some(stored)
    }
}

/// Whether the last review of this revision asks for a corrected copy.
fn owes_a_copy(facts: &Facts) -> Result<bool, Stop> {
    const UNSURE: Stop = Stop::Forward("a review entry of another shape");
    let revision = |entry: &Record| match entry.get("revision") {
        None | Some(Value::Null | Value::Bool(_)) => Ok(None),
        Some(value) => value.as_i64().map(|number| Some(number).filter(|number| *number >= 0)).ok_or(UNSURE),
    };
    let wanted = Some(i64::from(facts.revision)).filter(|number| *number >= 0);
    let mut last = None;
    for entry in facts.history.iter().filter_map(Value::as_object) {
        if revision(entry)? == wanted {
            last = Some(entry);
        }
    }
    match last.and_then(|entry| entry.get("resubmit_for_record")) {
        None | Some(Value::Null) => Ok(false),
        Some(value) => value.as_bool().ok_or(UNSURE),
    }
}

/// The day a stored text begins with. Python also reads week dates and
/// dates without dashes, whatever follows them.
pub(crate) fn day(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let text = py_strip(text.unwrap_or_default());
    let Some(text) = text.get(..10).filter(|text| text.is_ascii()) else { return Ok(None) };
    let start = text.as_bytes();
    if start[..4].iter().all(u8::is_ascii_digit) && (start[4].is_ascii_alphanumeric() || start[5] == b'W') {
        return Err(Stop::Forward("a date in another form"));
    }
    let shape = text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() });
    if !shape || text.starts_with("0000") {
        return Ok(None);
    }
    let month = text[5..7].parse::<u8>().ok().and_then(|month| Month::try_from(month).ok());
    let parts = text[..4].parse().ok().zip(month).zip(text[8..].parse().ok());
    Ok(parts.and_then(|((year, month), day)| Date::from_calendar_date(year, month, day).ok()))
}

/// Python fails outside the years 1 to 9999.
fn later(day: Option<Date>, days: Option<i64>) -> Result<Option<Date>, Stop> {
    let Some((day, days)) = day.zip(days) else { return Ok(None) };
    let moved = day.checked_add(Duration::days(days)).filter(|day| day.year() >= 1);
    moved.map(Some).ok_or(Stop::Forward("a date outside the calendar"))
}

pub(crate) fn written(day: Date) -> String {
    format!("{:04}-{:02}-{:02}", day.year(), u8::from(day.month()), day.day())
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn on(day_text: &str) -> Date {
        day(Some(day_text)).unwrap().unwrap()
    }

    #[test]
    fn days() {
        assert_eq!(written(on(" 2028-02-29T10:00")), "2028-02-29");
        for none in ["", "2026-02-29", "2026-2-1", "soon, maybe", "0000-01-01", "2026-01-0é"] {
            assert_eq!(day(Some(none)).ok(), Some(None), "{none}");
        }
        for other in ["2026-W01-1", "20260501 noon", "2026W011 x"] {
            assert!(day(Some(other)).is_err(), "{other}");
        }
        assert!(later(Some(on("9999-12-30")), Some(2)).is_err());
        assert!(later(Some(on("0001-01-02")), Some(-2)).is_err());
    }

    #[test]
    fn overdue_and_late() {
        let facts = Facts {
            status: "submitted",
            submitted: Some("2026-05-01"),
            period: Some(14),
            on_site: Some("2026-06-30"),
            weeks: Some(6),
            ..Facts::default()
        };
        let at = |today: &str| Tracking::of(&facts, on(today)).unwrap();
        let tracking = at("2026-05-20");
        assert_eq!(tracking.review_due_date.as_deref(), Some("2026-05-15"));
        assert_eq!(tracking.approval_needed_by.as_deref(), Some("2026-05-19"));
        assert_eq!(tracking.submit_by_date.as_deref(), Some("2026-05-05"));
        assert_eq!((tracking.days_in_review, tracking.review_overdue_days), (Some(19), Some(5)));
        assert!(tracking.review_overdue() && tracking.approval_late());
        assert!(!at("2026-05-15").review_overdue() && !at("2026-05-19").approval_late());
        assert_eq!(at("2026-04-30").days_in_review, None);
    }

    #[test]
    fn decisions() {
        let history = [
            json!({"revision": 1, "resubmit_for_record": false}),
            json!({"revision": 2, "resubmit_for_record": true}),
            json!({"revision": null}),
        ];
        let mut facts = Facts { status: "approved_as_noted", revision: 2, history: &history, ..Facts::default() };
        let track = |facts: &Facts| Tracking::of(facts, on("2026-05-20")).unwrap();
        let noted = track(&facts);
        assert_eq!(
            (noted.review_code.as_deref(), noted.may_proceed, noted.resubmit_for_record),
            (Some("B"), true, true)
        );
        facts.revision = 1;
        assert!(!track(&facts).resubmit_for_record);
        facts.outcome = Some(" rejected ");
        facts.code = Some(" 4 ");
        let rejected = track(&facts);
        assert_eq!(
            (rejected.review_outcome.as_deref(), rejected.review_code.as_deref()),
            (Some("rejected"), Some("4"))
        );
        facts.outcome = Some("approved_as_noted");
        let odd = [json!({"revision": "1"})];
        facts.history = &odd;
        assert!(Tracking::of(&facts, on("2026-05-20")).is_err());
    }
}
