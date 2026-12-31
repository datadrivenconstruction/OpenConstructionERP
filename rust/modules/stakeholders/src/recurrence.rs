//! The days on which something in the communication plan falls due: `recurrence.py`, which keeps
//! the rules of iCalendar and lets `dateutil` count them.

use time::{Date, Month};

const LIMIT: usize = 5000;

#[derive(Debug, Clone, Copy, PartialEq)]
enum Every {
    Day,
    Week,
    Month,
    Year,
}

#[derive(Debug)]
struct Rule {
    every: Every,
    interval: i64,
    count: Option<usize>,
    until: Option<Date>,
    /// Weekdays counted from Monday, and which one of the month or year.
    days: Vec<(u8, Option<i16>)>,
    month_days: Vec<i16>,
    months: Vec<u8>,
}

fn numbers<T: std::str::FromStr + Copy>(value: &str) -> Option<Vec<T>> {
    let plain = |text: &str| {
        let digits = text.strip_prefix('-').unwrap_or(text);
        (1..=4).contains(&digits.len()) && digits.bytes().all(|b| b.is_ascii_digit())
    };
    value.split(',').map(|text| text.parse().ok().filter(|_| plain(text))).collect()
}

/// A rule as `normalise` stores it. `None` for anything else.
fn read(frequency: &str) -> Option<Rule> {
    let mut rule = Rule {
        every: Every::Day,
        interval: 1,
        count: None,
        until: None,
        days: Vec::new(),
        month_days: Vec::new(),
        months: Vec::new(),
    };
    let mut parts = frequency.split(';');
    rule.every = match parts.next()? {
        "FREQ=DAILY" => Every::Day,
        "FREQ=WEEKLY" => Every::Week,
        "FREQ=MONTHLY" => Every::Month,
        "FREQ=YEARLY" => Every::Year,
        _ => return None,
    };
    let mut seen = vec![];
    for part in parts {
        let (name, value) = part.split_once('=')?;
        if seen.contains(&name) {
            return None;
        }
        seen.push(name);
        match name {
            "INTERVAL" => rule.interval = value.parse().ok().filter(|n| (1..=1000).contains(n))?,
            "COUNT" => rule.count = Some(value.parse().ok().filter(|n| (1..=LIMIT).contains(n))?),
            "UNTIL" => {
                let number: u32 = value.parse().ok().filter(|_| value.len() == 8)?;
                let month = Month::try_from(u8::try_from(number / 100 % 100).ok()?).ok()?;
                let (year, day) = (i32::try_from(number / 10000).ok()?, u8::try_from(number % 100).ok()?);
                rule.until = Some(Date::from_calendar_date(year, month, day).ok()?);
            }
            "BYDAY" => {
                for day in value.split(',') {
                    let (which, name) = day.split_at_checked(day.len().checked_sub(2)?)?;
                    let name = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"].iter().position(|known| *known == name)?;
                    let which = if which.is_empty() { None } else { Some(which.parse::<i16>().ok()?) };
                    if which.is_some_and(|n| !(1..=5).contains(&n.abs()))
                        || which.is_some() && matches!(rule.every, Every::Day | Every::Week)
                    {
                        return None;
                    }
                    rule.days.push((u8::try_from(name).ok()?, which));
                }
            }
            "BYMONTHDAY" => {
                rule.month_days = numbers::<i16>(value)?;
                if rule.month_days.iter().any(|day| !(1..=31).contains(&day.abs())) {
                    return None;
                }
            }
            "BYMONTH" => {
                rule.months = numbers::<u8>(value)?;
                if rule.months.iter().any(|month| !(1..=12).contains(month)) {
                    return None;
                }
            }
            _ => return None,
        }
    }
    (rule.count.is_none() || rule.until.is_none()).then_some(rule)
}

fn months(day: Date) -> i64 {
    i64::from(day.year()) * 12 + i64::from(u8::from(day.month()))
}

/// The Monday of the week, as a day number.
fn week(day: Date) -> i64 {
    i64::from(day.to_julian_day()) - i64::from(day.weekday().number_days_from_monday())
}

impl Rule {
    /// What a rule leaves out comes from its first day.
    fn complete(&mut self, start: Date) {
        if !self.days.is_empty() || !self.month_days.is_empty() {
            return;
        }
        match self.every {
            Every::Day => {}
            Every::Week => self.days.push((start.weekday().number_days_from_monday(), None)),
            Every::Month => self.month_days.push(start.day().into()),
            Every::Year => {
                if self.months.is_empty() {
                    self.months.push(start.month().into());
                }
                self.month_days.push(start.day().into());
            }
        }
    }

    /// Whether the day is the `which`-th of its weekday in the month, or in the year of a yearly
    /// rule that names no months. Counted from the end when negative.
    fn nth(&self, day: Date, which: i16) -> bool {
        let (at, last) = if self.every == Every::Year && self.months.is_empty() {
            (day.ordinal(), time::util::days_in_year(day.year()))
        } else {
            (day.day().into(), day.month().length(day.year()).into())
        };
        let place = if which > 0 { (at - 1) / 7 + 1 } else { (last - at) / 7 + 1 };
        place == which.unsigned_abs()
    }

    fn falls_on(&self, day: Date, start: Date) -> bool {
        let steps = match self.every {
            Every::Day => i64::from(day.to_julian_day()) - i64::from(start.to_julian_day()),
            Every::Week => (week(day) - week(start)) / 7,
            Every::Month => months(day) - months(start),
            Every::Year => i64::from(day.year()) - i64::from(start.year()),
        };
        if steps % self.interval != 0 || !self.months.is_empty() && !self.months.contains(&day.month().into()) {
            return false;
        }
        let (at, last) = (i16::from(day.day()), i16::from(day.month().length(day.year())));
        if !self.month_days.is_empty() && !self.month_days.iter().any(|n| *n == at || *n == at - last - 1) {
            return false;
        }
        let name = day.weekday().number_days_from_monday();
        let mut plain = self.days.iter().filter(|(_, which)| which.is_none()).peekable();
        let mut counted = self.days.iter().filter_map(|(day, which)| Some((*day, (*which)?))).peekable();
        // Named and counted weekdays in one rule both have to agree.
        (plain.peek().is_none() || plain.any(|(day, _)| *day == name))
            && (counted.peek().is_none() || counted.any(|(of, which)| of == name && self.nth(day, which)))
    }
}

/// `occurrences_between`. `None` when the stored rule is not one `normalise` writes.
pub(crate) fn between(frequency: &str, starts_on: Date, start: Date, end: Date) -> Option<Vec<Date>> {
    if frequency == "once" {
        return Some(if start <= starts_on && starts_on <= end { vec![starts_on] } else { Vec::new() });
    }
    let mut rule = read(frequency)?;
    rule.complete(starts_on);
    // Only a rule with a count has to be followed from its first day on.
    let mut day = if rule.count.is_some() { starts_on } else { starts_on.max(start) };
    let end = rule.until.map_or(end, |until| until.min(end));
    let mut left = rule.count.unwrap_or(usize::MAX);
    let mut out = Vec::new();
    while day <= end && left > 0 && out.len() < LIMIT {
        if rule.falls_on(day, starts_on) {
            left -= 1;
            if day >= start {
                out.push(day);
            }
        }
        let Some(next) = day.next_day() else { break };
        day = next;
    }
    Some(out)
}

/// Whether `value` is a rule as `normalise` stores it, the way it was written. `None` where Python
/// would write it another way or refuse it.
pub(crate) fn normalised(value: &str) -> Option<String> {
    if value.is_empty() || value.eq_ignore_ascii_case("once") {
        return Some("once".to_owned());
    }
    const PARTS: [&str; 7] = ["FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH"];
    let rule = read(value)?;
    let mut last = 0;
    for part in value.split(';') {
        let at = PARTS.iter().position(|name| part.split_once('=').is_some_and(|(key, _)| key == *name))?;
        if at < last {
            return None;
        }
        last = at;
    }
    // A day of the month that no named month has: February is given its leap day.
    let longest = |month: u8| match month {
        2 => 29,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    };
    let months: Vec<u8> = if rule.months.is_empty() { (1..=12).collect() } else { rule.months.clone() };
    let occurs = rule.month_days.is_empty()
        || rule.month_days.iter().any(|day| months.iter().any(|month| day.unsigned_abs() <= longest(*month)));
    occurs.then(|| value.to_owned())
}

/// `next_occurrence`: the first day after `after`, or the first of all, up to `ends_on`. The outer
/// `None` where this cannot say.
pub(crate) fn next(
    frequency: &str,
    starts_on: Date,
    after: Option<Date>,
    ends_on: Option<Date>,
) -> Option<Option<Date>> {
    let within = |day: Date| ends_on.is_none_or(|last| day <= last);
    if frequency == "once" {
        let due = after.is_none_or(|after| starts_on > after).then_some(starts_on);
        return Some(due.filter(|day| within(*day)));
    }
    let from = match after {
        Some(after) => after.next_day()?.max(starts_on),
        None => starts_on,
    };
    let end = match ends_on {
        Some(end) => end,
        None => from.checked_add(time::Duration::days(3660))?,
    };
    match between(frequency, starts_on, from, end)?.first() {
        Some(day) => Some(Some(*day)),
        // Nothing within an end is nothing; without one the rule may only be a rare one.
        None => ends_on.map(|_| None),
    }
}

/// `rrule.before(day, inc=True)`: the last day of the rule up to `day`, if it has one.
pub(crate) fn last(frequency: &str, starts_on: Date, day: Date) -> Option<Option<Date>> {
    let all = between(frequency, starts_on, starts_on, day)?;
    (all.len() < LIMIT).then(|| all.last().copied())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn on(day: &str) -> Date {
        oe_core::text::day(day).unwrap()
    }

    fn days(rule: &str, first: Date, start: Date, end: Date) -> Vec<String> {
        between(rule, first, start, end).unwrap().iter().map(ToString::to_string).collect()
    }

    /// The expected days are those of `dateutil`.
    #[test]
    fn days_of_a_rule() {
        let (first, start, end) = (on("2026-01-31"), on("2026-03-01"), on("2026-07-31"));
        assert_eq!(days("FREQ=MONTHLY", first, start, end), ["2026-03-31", "2026-05-31", "2026-07-31"]);
        assert_eq!(
            days("FREQ=MONTHLY;INTERVAL=2;BYMONTHDAY=-1", first, start, end),
            ["2026-03-31", "2026-05-31", "2026-07-31"]
        );
        assert_eq!(days("FREQ=MONTHLY;COUNT=3;BYDAY=1MO", first, start, end), ["2026-03-02", "2026-04-06"]);
        assert_eq!(days("FREQ=YEARLY;BYDAY=-1FR;BYMONTH=6", first, start, end), ["2026-06-26"]);
        // Saturday 31 January starts the week of 26 January.
        assert_eq!(
            days("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,SA", first, start, on("2026-03-28")),
            ["2026-03-09", "2026-03-14", "2026-03-23", "2026-03-28"]
        );
        assert_eq!(days("FREQ=DAILY;INTERVAL=20;UNTIL=20260401", first, start, end), ["2026-03-12", "2026-04-01"]);
        assert_eq!(days("once", first, start, end), Vec::<String>::new());
    }

    #[test]
    fn the_day_after_and_the_day_before() {
        let first = on("2026-01-31");
        assert_eq!(next("FREQ=MONTHLY", first, None, None), Some(Some(first)));
        assert_eq!(next("FREQ=MONTHLY", first, Some(first), None), Some(Some(on("2026-03-31"))));
        assert_eq!(next("FREQ=MONTHLY", first, Some(first), Some(on("2026-03-01"))), Some(None));
        assert_eq!(next("once", first, Some(first), None), Some(None));
        assert_eq!(last("FREQ=MONTHLY", first, on("2026-05-30")), Some(Some(on("2026-03-31"))));
        assert_eq!(normalised("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO").as_deref(), Some("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO"));
        assert_eq!(normalised("ONCE").as_deref(), Some("once"));
        assert_eq!(normalised("FREQ=WEEKLY;BYDAY=MO;INTERVAL=2"), None);
        assert_eq!(normalised("FREQ=YEARLY;BYMONTHDAY=30;BYMONTH=2"), None);
    }

    #[test]
    fn what_python_would_not_have_stored() {
        for odd in [
            "",
            "ONCE",
            "FREQ=HOURLY",
            "INTERVAL=2;FREQ=DAILY",
            "FREQ=DAILY;COUNT=1;UNTIL=20260101",
            "FREQ=WEEKLY;BYDAY=2MO",
            "FREQ=MONTHLY;BYMONTHDAY=+3",
            "FREQ=DAILY;UNTIL=20260230",
            "FREQ=DAILY;BYHOUR=1",
        ] {
            assert!(between(odd, on("2026-01-01"), on("2026-01-01"), on("2026-02-01")).is_none(), "{odd}");
        }
    }
}
