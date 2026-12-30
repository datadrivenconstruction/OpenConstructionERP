//! The checks of the rule set `correspondence`, `validators.py` of the module.

use oe_core::{
    Fail, Found, RuleSet, Stop,
    text::{day, py_strip},
};
use time::Date;

/// An entry as its rules see it.
#[derive(Clone)]
pub struct Subject {
    /// Empty before the entry is stored.
    pub id: String,
    pub direction: String,
    pub kind: String,
    pub sent: Option<String>,
    pub received: Option<String>,
    pub due: Option<String>,
    pub clause: Option<String>,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "correspondence",
    checks: &[
        ("correspondence.received_not_before_sent", received_not_before_sent),
        ("correspondence.response_deadline_after_notice", response_deadline_after_notice),
        ("correspondence.notice_cites_clause", notice_cites_clause),
    ],
};

/// The day a text starts with. Python also reads the week in `2026-W01-1`.
fn day_of(text: Option<&String>) -> Result<Option<Date>, Stop> {
    let start: String = text.map_or("", |text| py_strip(text)).chars().take(10).collect();
    if start.contains('W') {
        return Err(Stop::Forward("a day written as a week"));
    }
    Ok(day(&start))
}

fn received_not_before_sent(entry: &Subject) -> Found {
    let (sent, received) = (day_of(entry.sent.as_ref())?, day_of(entry.received.as_ref())?);
    Ok(match (sent, received) {
        (Some(sent), Some(received)) if received < sent => {
            vec![Fail::new("received_not_before_sent", &entry.id).with("sent", sent).with("received", received)]
        }
        _ => Vec::new(),
    })
}

fn response_deadline_after_notice(entry: &Subject) -> Found {
    let (sent, received) = (day_of(entry.sent.as_ref())?, day_of(entry.received.as_ref())?);
    let start = if entry.direction == "incoming" { received.or(sent) } else { sent.or(received) };
    Ok(match (day_of(entry.due.as_ref())?, start) {
        (Some(due), Some(start)) if due < start => {
            vec![Fail::new("response_deadline_after_notice", &entry.id).with("due", due).with("start", start)]
        }
        _ => Vec::new(),
    })
}

fn notice_cites_clause(entry: &Subject) -> Found {
    let uncited = entry.clause.as_ref().is_none_or(|clause| py_strip(clause).is_empty());
    if entry.kind == "notice" && uncited {
        return Ok(vec![Fail::new("notice_cites_clause", &entry.id)]);
    }
    Ok(Vec::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn letter() -> Subject {
        Subject {
            id: "c1".into(),
            direction: "incoming".into(),
            kind: "letter".into(),
            sent: Some("2026-03-01".into()),
            received: Some("2026-03-03".into()),
            due: Some("2026-03-17".into()),
            clause: None,
        }
    }

    #[test]
    fn a_letter_is_not_received_before_it_was_sent() {
        let early = Subject { received: Some("2026-02-27".into()), ..letter() };
        let expected =
            Fail::new("received_not_before_sent", "c1").with("sent", "2026-03-01").with("received", "2026-02-27");
        assert_eq!(received_not_before_sent(&early).unwrap(), [expected]);
        assert_eq!(received_not_before_sent(&letter()).unwrap(), []);
        assert_eq!(received_not_before_sent(&Subject { received: None, ..letter() }).unwrap(), []);
    }

    #[test]
    fn the_deadline_counts_from_the_day_the_letter_arrived_or_left() {
        let late = |due: &str, start: &str| {
            Fail::new("response_deadline_after_notice", "c1").with("due", due).with("start", start)
        };
        let due = |due: &str| Some(due.to_owned());
        let incoming = Subject { due: due("2026-03-02"), ..letter() };
        assert_eq!(response_deadline_after_notice(&incoming).unwrap(), [late("2026-03-02", "2026-03-03")]);
        let outgoing = Subject {
            direction: "outgoing".into(),
            sent: due("2026-03-10"),
            received: None,
            due: due("2026-03-09"),
            ..letter()
        };
        assert_eq!(response_deadline_after_notice(&outgoing).unwrap(), [late("2026-03-09", "2026-03-10")]);
        assert_eq!(response_deadline_after_notice(&letter()).unwrap(), []);
        assert_eq!(response_deadline_after_notice(&Subject { due: due("soon"), ..incoming }).unwrap(), []);
        assert!(response_deadline_after_notice(&Subject { due: due("2026-W01-1"), ..letter() }).is_err());
    }

    #[test]
    fn a_notice_names_its_clause() {
        let notice = Subject { kind: "notice".into(), ..letter() };
        assert_eq!(notice_cites_clause(&notice).unwrap(), [Fail::new("notice_cites_clause", "c1")]);
        assert_eq!(notice_cites_clause(&Subject { clause: Some("20.2.1".into()), ..notice }).unwrap(), []);
        assert_eq!(notice_cites_clause(&letter()).unwrap(), []);
    }
}
