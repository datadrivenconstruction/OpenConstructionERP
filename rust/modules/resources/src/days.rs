//! Working days as `app/core/calendar.py` counts them, and windows that come back every week.

use std::collections::HashMap;

use oe_core::Stop;
use serde::Deserialize;
use time::{Date, Duration};

/// `tables/working_days.json` of the export.
#[derive(Deserialize)]
pub(crate) struct Calendars {
    /// The year of the first list of holidays.
    from: i32,
    /// The weekdays a country works, Monday as 0.
    weeks: HashMap<String, Vec<u8>>,
    /// The holidays of every year as `MMDD` in order, or nothing for a year Python could not work out.
    holidays: HashMap<String, Vec<Option<Vec<String>>>>,
}

impl Calendars {
    pub(crate) const FILE: &str = "tables/working_days.json";

    /// `default_is_working` for a country, a part of one such as `CA-ON`, or none.
    pub(crate) fn of(&self, country: Option<&str>) -> Working<'_> {
        let code = oe_core::text::py_strip(country.unwrap_or_default()).to_uppercase();
        let whole = code.split('-').next().unwrap_or_default();
        Working {
            from: self.from,
            week: self.weeks.get(whole).map(Vec::as_slice),
            holidays: self.holidays.get(&code).or_else(|| self.holidays.get(whole)).map(Vec::as_slice),
        }
    }
}

#[derive(Clone, Copy)]
pub(crate) struct Working<'a> {
    from: i32,
    week: Option<&'a [u8]>,
    holidays: Option<&'a [Option<Vec<String>>]>,
}

impl Working<'_> {
    pub(crate) fn works(&self, day: Date) -> Result<bool, Stop> {
        let weekday = day.weekday().number_days_from_monday();
        if !self.week.map_or(weekday < 5, |week| week.contains(&weekday)) {
            return Ok(false);
        }
        let Some(years) = self.holidays else { return Ok(true) };
        let year = usize::try_from(day.year() - self.from).ok().and_then(|at| years.get(at));
        let year = year.ok_or(Stop::Forward("holidays of a year that is not exported"))?;
        // Where the holidays failed, Python counts Monday to Friday.
        let Some(holidays) = year else { return Ok(weekday < 5) };
        let shown = format!("{:02}{:02}", u8::from(day.month()), day.day());
        Ok(holidays.binary_search(&shown).is_err())
    }
}

const RULE: Stop = Stop::Forward("a repeating window with a rule that only Python's library reads");
/// The occurrences Python looks at, counted from sixty days before the range.
const MOST: usize = 800;

/// The days on which a window that first begins on `first` begins again, up to `until`.
/// Rules with an end, a count or more than weekdays are left to Python.
pub(crate) fn repeats(rule: &str, first: Date, from: Date, until: Date) -> Result<Vec<Date>, Stop> {
    let (mut weekly, mut interval, mut weekdays) = (None, 1_i64, None);
    for part in rule.split(';') {
        match part.split_once('=').ok_or(RULE)? {
            ("FREQ", "DAILY") if weekly.is_none() => weekly = Some(false),
            ("FREQ", "WEEKLY") if weekly.is_none() => weekly = Some(true),
            ("INTERVAL", every) => interval = every.parse().ok().filter(|n| (1..1000).contains(n)).ok_or(RULE)?,
            ("BYDAY", days) => {
                let names = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"];
                let day = |name: &str| names.iter().position(|known| *known == name).ok_or(RULE);
                weekdays = Some(days.split(',').map(day).collect::<Result<Vec<_>, _>>()?);
            }
            _ => return Err(RULE),
        }
    }
    let weekly = weekly.ok_or(RULE)?;
    let weekday = |day: Date| i64::from(day.weekday().number_days_from_monday());
    if weekly && weekdays.is_none() {
        weekdays = usize::try_from(weekday(first)).ok().map(|day| vec![day]);
    }
    let begin = from.checked_sub(Duration::days(60)).ok_or(RULE)?;
    let mut day = first.max(begin);
    let mut found = Vec::new();
    while day <= until && found.len() < MOST {
        let since = (day - first).whole_days();
        // Weeks count from Monday.
        let turn = if weekly { (since + weekday(first)) / 7 } else { since };
        let named = |days: &Vec<usize>| days.iter().any(|one| i64::try_from(*one) == Ok(weekday(day)));
        if turn % interval == 0 && weekdays.as_ref().is_none_or(named) {
            found.push(day);
        }
        day = day.next_day().ok_or(RULE)?;
    }
    Ok(found)
}

#[cfg(test)]
pub(crate) mod tests {
    use serde_json::json;

    use super::*;

    pub(crate) fn day(text: &str) -> Date {
        oe_core::text::day(text).unwrap()
    }

    pub(crate) fn calendars() -> Calendars {
        serde_json::from_value(json!({
            "from": 2026,
            "weeks": {"DE": [0, 1, 2, 3, 4], "AE": [0, 1, 2, 3, 4], "EG": [0, 1, 2, 3, 6], "CA": [0, 1, 2, 3, 4]},
            "holidays": {"DE": [["0101", "0501", "1225"]], "EG": [null], "CA": [["0701"]], "CA-ON": [["0216"]]},
        }))
        .unwrap()
    }

    #[test]
    fn a_week_and_its_holidays() {
        let known = calendars();
        let works = |country: Option<&str>, text: &str| known.of(country).works(day(text)).ok();
        assert_eq!(works(Some(" de "), "2026-05-01"), Some(false));
        assert_eq!(works(Some("DE"), "2026-05-04"), Some(true));
        assert_eq!(works(None, "2026-05-01"), Some(true));
        assert_eq!(works(Some("ZZ"), "2026-05-02"), Some(false));
        assert_eq!(works(Some("DE"), "2027-05-04"), None);
        // Friday is off in Egypt. Its failed year counts Sunday as off too.
        assert_eq!(works(Some("EG"), "2026-05-01"), Some(false));
        assert_eq!(works(Some("EG"), "2026-05-03"), Some(false));
        // A province has its own list, another one that of the country.
        assert_eq!(works(Some("CA-ON"), "2026-07-01"), Some(true));
        assert_eq!(works(Some("CA-NS"), "2026-07-01"), Some(false));
    }

    #[test]
    fn windows_that_come_back() {
        let (from, until) = (day("2026-05-01"), day("2026-05-20"));
        let days = |rule: &str, first: &str| {
            let found = repeats(rule, day(first), from, until).ok()?;
            Some(found.into_iter().filter(|day| *day >= from).map(Date::day).collect::<Vec<_>>())
        };
        assert_eq!(days("FREQ=WEEKLY", "2026-04-28"), Some(vec![5, 12, 19]));
        assert_eq!(days("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,FR", "2026-05-06"), Some(vec![8, 18]));
        assert_eq!(days("FREQ=DAILY;INTERVAL=7", "2026-05-02"), Some(vec![2, 9, 16]));
        assert_eq!(days("FREQ=WEEKLY", "2026-06-01"), Some(vec![]));
        for other in ["FREQ=MONTHLY", "FREQ=WEEKLY;COUNT=3", "RRULE:FREQ=DAILY", "x", "FREQ=WEEKLY;BYDAY=1MO"] {
            assert_eq!(days(other, "2026-05-01"), None, "{other}");
        }
    }
}
