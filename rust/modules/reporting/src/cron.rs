//! The next run of a schedule (`reporting/cron.py`): five fields, in UTC.

use time::{Date, Duration};

/// Python looks this far ahead.
const MOST_DAYS: i64 = 5 * 366;

struct Schedule {
    minutes: Vec<u8>,
    hours: Vec<u8>,
    days: Vec<u8>,
    months: Vec<u8>,
    weekdays: Vec<u8>,
    /// With both days restricted, either of them is enough.
    either_day: bool,
}

fn number(text: &str) -> Option<u8> {
    text.parse().ok().filter(|_| text.bytes().all(|byte| byte.is_ascii_digit()))
}

fn field(raw: &str, low: u8, high: u8) -> Option<Vec<u8>> {
    if raw == "*" {
        return Some((low..=high).collect());
    }
    let within = |value: &u8| (low..=high).contains(value);
    let mut found = Vec::new();
    for part in raw.split(',') {
        if let Some(step) = part.strip_prefix("*/") {
            let step = number(step).filter(|step| *step > 0)?;
            found.extend((low..=high).step_by(step.into()));
        } else if let Some((left, right)) = part.split_once('-') {
            let (left, right) = (number(left).filter(within)?, number(right).filter(within)?);
            if left > right {
                return None;
            }
            found.extend(left..=right);
        } else {
            found.push(number(part).filter(within)?);
        }
    }
    Some(found)
}

impl Schedule {
    fn read(text: &str) -> Option<Self> {
        let fields: Vec<&str> = text.split_whitespace().collect();
        let [minute, hour, day, month, weekday] = fields[..] else { return None };
        Some(Self {
            minutes: field(minute, 0, 59)?,
            hours: field(hour, 0, 23)?,
            days: field(day, 1, 31)?,
            months: field(month, 1, 12)?,
            weekdays: field(weekday, 0, 6)?,
            either_day: day != "*" && weekday != "*",
        })
    }

    fn runs_on(&self, date: Date) -> bool {
        let day = self.days.contains(&date.day());
        let weekday = self.weekdays.contains(&date.weekday().number_days_from_sunday());
        let fits = if self.either_day { day || weekday } else { day && weekday };
        fits && self.months.contains(&u8::from(date.month()))
    }

    /// The first time of a day that is not before `from`.
    fn time(&self, from: (u8, u8)) -> Option<(u8, u8)> {
        let times = self.hours.iter().flat_map(|hour| self.minutes.iter().map(|minute| (*hour, *minute)));
        times.filter(|time| *time >= from).min()
    }
}

/// The first run after `now`, both as `YYYY-MM-DDTHH:MM:SSZ`. Nothing where Python refuses the
/// expression or may read it another way.
pub fn next_run(text: &str, now: &str) -> Option<String> {
    let schedule = Schedule::read(text)?;
    let today = oe_core::text::day(now.get(..10)?)?;
    let (hour, minute): (u8, u8) = (now.get(11..13)?.parse().ok()?, now.get(14..16)?.parse().ok()?);
    // The minute under way is over, which at the end of a day leaves nothing of it.
    let start = (hour, minute + 1);
    for ahead in 0..=MOST_DAYS {
        let date = today.checked_add(Duration::days(ahead))?;
        if !schedule.runs_on(date) {
            continue;
        }
        if let Some((hour, minute)) = schedule.time(if ahead == 0 { start } else { (0, 0) }) {
            let (year, month, day) = (date.year(), u8::from(date.month()), date.day());
            return Some(format!("{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:00Z"));
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    const NOW: &str = "2026-03-04T08:59:30.000001Z";

    fn next(text: &str) -> String {
        next_run(text, NOW).unwrap_or_default()
    }

    #[test]
    fn runs_of_usual_schedules() {
        // The day is a Wednesday.
        assert_eq!(next("0 9 * * *"), "2026-03-04T09:00:00Z");
        assert_eq!(next("59 8 * * *"), "2026-03-05T08:59:00Z");
        assert_eq!(next("0 9 * * 1"), "2026-03-09T09:00:00Z");
        assert_eq!(next("*/15 * * * *"), "2026-03-04T09:00:00Z");
        assert_eq!(next("5,10 7-8 1 * *"), "2026-04-01T07:05:00Z");
        assert_eq!(next("0 0 29 2 *"), "2028-02-29T00:00:00Z");
        assert_eq!(next("0 0 1 * 0"), "2026-03-08T00:00:00Z");
        assert_eq!(next("0 0 1-31 * 0"), "2026-03-05T00:00:00Z");
        assert_eq!(next_run("* * * * *", "2026-12-31T23:59:00Z").unwrap(), "2027-01-01T00:00:00Z");
    }

    #[test]
    fn what_is_none() {
        for odd in ["", "* * * *", "60 * * * *", "5-1 * * * *", "*/0 * * * *", "1,,2 * * * *", "+5 * * * *"] {
            assert!(next_run(odd, NOW).is_none(), "{odd}");
        }
        assert!(next_run("0 0 30 2 *", NOW).is_none() && next_run("0 9 * * MON", NOW).is_none());
    }
}
