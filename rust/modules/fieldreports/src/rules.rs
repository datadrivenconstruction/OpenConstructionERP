//! The checks of the rule set `fieldreports`, `validators.py` of the module.
//!
//! For a line of a log only the line counts. What is wrong with the report or with another line was wrong
//! before the write too, and the gate does not charge that to it; what warns in a draft is told in a
//! refusal. A report that leaves draft is judged with all its lines, and what warned is an error then.

use std::cmp::Ordering;

use oe_core::{
    Fail, Found, RuleSet, Stop,
    num::{Num, float_of},
    text::py_strip,
};
use time::{Date, Duration};

const DAY: Num = Num::new(24, 0);

pub struct Subject {
    pub report: Report,
    pub lines: Vec<Line>,
}

#[derive(Clone)]
pub struct Report {
    pub id: String,
    pub draft: bool,
    /// Only for a report that is judged as a whole after it left draft.
    pub left: Option<Left>,
    pub date: Date,
    pub delays: Option<String>,
    pub delay_hours: f64,
    pub today: Date,
}

#[derive(Clone)]
pub struct Left {
    pub state: String,
    /// Whether it says nothing of the day: no work, no delay, no note and no crew.
    pub silent: bool,
}

/// A line of one of the logs, where a new one has no id yet, or a free one of the crew in the report.
pub enum Line {
    Planned { item: String, hours: Num },
    Crew { id: String, item: String, count: i32, regular: String, overtime: String },
    Machine { id: String, item: String, hours: [String; 3] },
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "fieldreports",
    checks: &[
        ("fieldreports.content_recorded", content_recorded),
        ("fieldreports.delay_explained", delay_explained),
        ("fieldreports.date_not_future", date_not_future),
        ("fieldreports.workforce_hours_plausible", workforce_hours_plausible),
        ("fieldreports.equipment_hours_plausible", equipment_hours_plausible),
    ],
};

impl Report {
    /// How bad a gap of the report is, or nothing where a line is judged and the gap is an old one.
    fn gap(&self, fail: Fail) -> Vec<Fail> {
        match (self.draft, &self.left) {
            (true, _) => vec![fail.warning()],
            (false, Some(_)) => vec![fail],
            (false, None) => Vec::new(),
        }
    }
}

fn content_recorded(Subject { report, .. }: &Subject) -> Found {
    let silent = report.left.as_ref().filter(|left| left.silent);
    Ok(silent.map(|left| Fail::new("nothing_recorded", &report.id).with("state", &left.state)).into_iter().collect())
}

fn delay_explained(Subject { report, .. }: &Subject) -> Found {
    let explained = report.delays.as_deref().is_some_and(|text| !py_strip(text).is_empty());
    if report.delay_hours <= 0.0 || explained {
        return Ok(Vec::new());
    }
    let hours = Num::of_float(report.delay_hours)?;
    Ok(report.gap(Fail::new("delay_unexplained", &report.id).with("hours", hours)))
}

fn date_not_future(Subject { report, .. }: &Subject) -> Found {
    if report.date - report.today <= Duration::days(1) {
        return Ok(Vec::new());
    }
    Ok(report.gap(Fail::new("date_in_future", &report.id).with("date", report.date)))
}

/// `log_hours`: a text that is no number counts as zero.
pub fn float(text: &str) -> Result<f64, Stop> {
    if py_strip(text).parse().is_ok_and(|value: f64| !value.is_finite()) {
        return Err(Stop::Forward("hours without an end"));
    }
    Ok(float_of(text)?.unwrap_or(0.0))
}

fn too_long(id: &str, item: &str, hours: Num) -> Result<Option<Fail>, Stop> {
    if hours.compare(DAY)? != Ordering::Greater {
        return Ok(None);
    }
    let item = if item.is_empty() { "-" } else { item };
    Ok(Some(Fail::new("hours_exceed_day", id).with("item", item).with("hours", hours.round_even(1)?)))
}

fn workforce_hours_plausible(subject: &Subject) -> Found {
    let mut fails = Vec::new();
    for line in &subject.lines {
        match line {
            Line::Planned { item, hours } => fails.extend(too_long(&subject.report.id, item, *hours)?),
            Line::Crew { id, item, count, regular, overtime } => {
                let total = Num::of_float(float(regular)? + float(overtime)?)?;
                let count = Num::of_float(f64::from(*count))?;
                if !count.is_zero() {
                    fails.extend(too_long(id, item, total.over(count)?)?);
                }
            }
            Line::Machine { .. } => {}
        }
    }
    Ok(fails)
}

fn equipment_hours_plausible(subject: &Subject) -> Found {
    let mut fails = Vec::new();
    for line in &subject.lines {
        let Line::Machine { id, item, hours } = line else { continue };
        let mut total = Num::ZERO;
        for part in hours {
            total = total.plus(Num::read(part)?.unwrap_or_default())?;
        }
        fails.extend(too_long(id, item, total)?);
    }
    Ok(fails)
}

#[cfg(test)]
mod tests {
    use time::Month;

    use super::*;

    fn on(line: Line) -> Subject {
        let day = Date::from_calendar_date(2026, Month::May, 6).unwrap();
        let report =
            Report { id: "r1".into(), draft: true, left: None, date: day, delays: None, delay_hours: 0.0, today: day };
        Subject { report, lines: vec![line] }
    }

    fn crew(count: i32, regular: &str, overtime: &str) -> Found {
        let (regular, overtime) = (regular.to_owned(), overtime.to_owned());
        workforce_hours_plausible(&on(Line::Crew { id: "w1".into(), item: "mason".into(), count, regular, overtime }))
    }

    fn machine(hours: [&str; 3]) -> Found {
        let hours = hours.map(str::to_owned);
        equipment_hours_plausible(&on(Line::Machine { id: "e1".into(), item: "crane".into(), hours }))
    }

    #[test]
    fn hours_of_a_crew_are_counted_per_person() {
        let fail = |hours: &str| [Fail::new("hours_exceed_day", "w1").with("item", "mason").with("hours", hours)];
        assert_eq!(crew(1, "30", "0").unwrap(), fail("30.0"));
        assert_eq!(crew(2, "48", "0.5").unwrap(), fail("24.2"));
        assert_eq!(crew(4, "32", "4").unwrap(), []);
        assert_eq!(crew(2, "48", "0").unwrap(), []);
        assert_eq!(crew(0, "99", "0").unwrap(), []);
        assert_eq!(crew(1, "1,5", " 8 ").unwrap(), []);
        assert!(crew(1, "nan", "8").is_err());
    }

    #[test]
    fn hours_of_a_machine_fit_in_a_day() {
        let fail = Fail::new("hours_exceed_day", "e1").with("item", "crane").with("hours", "26.0");
        assert_eq!(machine(["20", "4", "2"]).unwrap(), [fail]);
        assert_eq!(machine(["20", "4", "0"]).unwrap(), []);
        assert_eq!(machine(["20", "x", ""]).unwrap(), []);
    }

    #[test]
    fn a_draft_warns_of_its_day_and_its_delay() {
        let mut subject = on(Line::Machine { id: String::new(), item: String::new(), hours: Default::default() });
        subject.report.delay_hours = 2.5;
        subject.report.date += Duration::days(2);
        let delay = Fail::new("delay_unexplained", "r1").warning().with("hours", "2.5");
        assert_eq!(delay_explained(&subject).unwrap(), [delay]);
        let date = Fail::new("date_in_future", "r1").warning().with("date", "2026-05-08");
        assert_eq!(date_not_future(&subject).unwrap(), [date]);
        subject.report.delays = Some("Rain".into());
        subject.report.date -= Duration::days(1);
        assert_eq!(delay_explained(&subject).unwrap(), []);
        assert_eq!(date_not_future(&subject).unwrap(), []);
    }

    #[test]
    fn a_report_that_is_sent_says_something() {
        let mut subject = on(Line::Planned { item: "mason".into(), hours: Num::new(255, 1) });
        let long = Fail::new("hours_exceed_day", "r1").with("item", "mason").with("hours", "25.5");
        assert_eq!(workforce_hours_plausible(&subject).unwrap(), [long]);
        assert_eq!(content_recorded(&subject).unwrap(), []);
        subject.report.draft = false;
        subject.report.delay_hours = 2.0;
        assert_eq!(delay_explained(&subject).unwrap(), []);
        subject.report.left = Some(Left { state: "submitted".into(), silent: true });
        let delay = Fail::new("delay_unexplained", "r1").with("hours", "2.0");
        assert_eq!(delay_explained(&subject).unwrap(), [delay]);
        let silent = Fail::new("nothing_recorded", "r1").with("state", "submitted");
        assert_eq!(content_recorded(&subject).unwrap(), [silent]);
    }
}
