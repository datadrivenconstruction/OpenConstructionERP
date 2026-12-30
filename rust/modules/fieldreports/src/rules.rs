//! The checks of the rule set `fieldreports`, `validators.py` of the module, for a line of a log.
//!
//! Only the line counts here. What is wrong with the report or with another line was wrong before the
//! write too, and the gate does not charge that to it; what warns in a draft is told in a refusal.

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
    pub line: Line,
}

#[derive(Clone)]
pub struct Report {
    pub id: String,
    pub draft: bool,
    pub date: Date,
    pub delays: Option<String>,
    pub delay_hours: f64,
    pub today: Date,
}

/// A line of one of the logs. A new one has no id yet.
pub enum Line {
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

/// A line never makes a report say less than before.
fn content_recorded(_: &Subject) -> Found {
    Ok(Vec::new())
}

fn delay_explained(Subject { report, .. }: &Subject) -> Found {
    let explained = report.delays.as_deref().is_some_and(|text| !py_strip(text).is_empty());
    if !report.draft || report.delay_hours <= 0.0 || explained {
        return Ok(Vec::new());
    }
    let hours = Num::of_float(report.delay_hours)?;
    Ok(vec![Fail::new("delay_unexplained", &report.id).warning().with("hours", hours)])
}

fn date_not_future(Subject { report, .. }: &Subject) -> Found {
    if !report.draft || report.date - report.today <= Duration::days(1) {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("date_in_future", &report.id).warning().with("date", report.date)])
}

/// `log_hours`: a text that is no number counts as zero.
fn float(text: &str) -> Result<f64, Stop> {
    if py_strip(text).parse().is_ok_and(|value: f64| !value.is_finite()) {
        return Err(Stop::Forward("hours without an end"));
    }
    Ok(float_of(text)?.unwrap_or(0.0))
}

fn too_long(id: &str, item: &str, hours: Num) -> Found {
    if hours.compare(DAY)? != Ordering::Greater {
        return Ok(Vec::new());
    }
    let item = if item.is_empty() { "-" } else { item };
    Ok(vec![Fail::new("hours_exceed_day", id).with("item", item).with("hours", hours.round_even(1)?)])
}

fn workforce_hours_plausible(subject: &Subject) -> Found {
    let Line::Crew { id, item, count, regular, overtime } = &subject.line else { return Ok(Vec::new()) };
    let total = Num::of_float(float(regular)? + float(overtime)?)?;
    let count = Num::of_float(f64::from(*count))?;
    if count.is_zero() { Ok(Vec::new()) } else { too_long(id, item, total.over(count)?) }
}

fn equipment_hours_plausible(subject: &Subject) -> Found {
    let Line::Machine { id, item, hours } = &subject.line else { return Ok(Vec::new()) };
    let mut total = Num::ZERO;
    for part in hours {
        total = total.plus(Num::read(part)?.unwrap_or_default())?;
    }
    too_long(id, item, total)
}

#[cfg(test)]
mod tests {
    use time::Month;

    use super::*;

    fn on(line: Line) -> Subject {
        let day = Date::from_calendar_date(2026, Month::May, 6).unwrap();
        let report = Report { id: "r1".into(), draft: true, date: day, delays: None, delay_hours: 0.0, today: day };
        Subject { report, line }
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
}
