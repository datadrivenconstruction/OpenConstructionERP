//! Deadlines and answers of a request, which are stored as text.

use oe_core::{Stop, text::py_strip};
use time::{Date, Month, OffsetDateTime, Time, UtcOffset};

/// Whether the deadline has passed. A day is over when the next one starts, in UTC.
pub fn is_past_due(text: &str, now: OffsetDateTime) -> Result<bool, Stop> {
    let text = py_strip(text);
    let Some(due) = moment(text)? else { return Ok(false) };
    Ok(if text.len() == 10 { now.date() > due.date() } else { now > due })
}

/// `datetime.fromisoformat`, with UTC where the text names no offset. Nothing for a text without
/// digits; Python reads more ways to write a moment than this, so any other is left to it.
pub fn moment(text: &str) -> Result<Option<OffsetDateTime>, Stop> {
    if !text.bytes().any(|b| b.is_ascii_digit()) {
        return Ok(None);
    }
    read(text).map(Some).ok_or(Stop::Forward("a moment written in another way"))
}

/// `YYYY-MM-DD`, then maybe `THH:MM:SS`, `.ffffff`, and `Z` or `+HH:MM`.
fn read(text: &str) -> Option<OffsetDateTime> {
    if !text.is_ascii() {
        return None;
    }
    let (day, rest) = text.split_at_checked(10)?;
    let date = date(day)?;
    if rest.is_empty() {
        return Some(date.midnight().assume_utc());
    }
    let (clock, rest) = rest.strip_prefix(['T', ' '])?.split_at_checked(8)?;
    let [hour, minute, second] = numbers(clock, b':', [2, 2, 2])?;
    let (micros, rest) = match rest.strip_prefix('.') {
        Some(rest) => {
            let (micros, rest) = rest.split_at_checked(6)?;
            (numbers(micros, b' ', [6])?[0], rest)
        }
        None => (0, rest),
    };
    let time = Time::from_hms_micro(small(hour)?, small(minute)?, small(second)?, micros).ok()?;
    let offset = match rest {
        "" | "Z" => UtcOffset::UTC,
        _ => {
            let sign = if rest.starts_with('-') { -1 } else { 1 };
            let [hours, minutes] = numbers(rest.strip_prefix(['+', '-'])?, b':', [2, 2])?;
            if minutes > 59 {
                return None;
            }
            let part = |n| i8::try_from(n).ok().map(|n| n * sign);
            UtcOffset::from_hms(part(hours)?, part(minutes)?, 0).ok()?
        }
    };
    Some(date.with_time(time).assume_offset(offset))
}

fn date(text: &str) -> Option<Date> {
    let [year, month, day] = numbers(text, b'-', [4, 2, 2])?;
    let month = Month::try_from(small(month)?).ok()?;
    if year == 0 { None } else { Date::from_calendar_date(i32::try_from(year).ok()?, month, small(day)?).ok() }
}

fn small(number: u32) -> Option<u8> {
    u8::try_from(number).ok()
}

/// Whole numbers of a fixed width with one separator between them, and nothing else.
fn numbers<const N: usize>(text: &str, separator: u8, widths: [usize; N]) -> Option<[u32; N]> {
    let bytes = text.as_bytes();
    let mut found = [0; N];
    let mut at = 0;
    for (i, width) in widths.into_iter().enumerate() {
        if i > 0 {
            (bytes.get(at) == Some(&separator)).then_some(())?;
            at += 1;
        }
        for byte in bytes.get(at..at + width)? {
            found[i] = found[i] * 10 + u32::from(byte.is_ascii_digit().then(|| byte - b'0')?);
        }
        at += width;
    }
    (at == bytes.len()).then_some(found)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn moments() {
        let unix = |text| read(text).map(OffsetDateTime::unix_timestamp);
        assert_eq!(unix("1970-01-02"), Some(86400));
        for same in ["1970-01-01T01:00:00", "1970-01-01 01:00:00Z", "1970-01-01T03:30:00.000000+02:30"] {
            assert_eq!(unix(same), Some(3600), "{same}");
        }
        assert_eq!(unix("1970-01-01T00:30:00-00:30"), Some(3600));
        assert_eq!(read("1970-01-01T00:00:00.000250").unwrap().microsecond(), 250);
        for other in ["19700101", "1970-02-30", "1970-01-01T01:00", "1970-01-01T01:00:00.5", "1970-01-01T24:00:00", "0"]
        {
            assert!(moment(other).is_err(), "{other}");
        }
        assert!(moment("").unwrap().is_none() && moment("soon").unwrap().is_none());
    }

    #[test]
    fn deadlines() {
        let now = read("2026-05-06T12:00:00Z").unwrap();
        let late = |text| is_past_due(text, now).unwrap();
        assert!(
            late("2026-05-05")
                && late(" 2026-05-05 ")
                && late("2026-05-06T11:59:59")
                && late("2026-05-06T13:00:00+02:00")
        );
        assert!(!late("2026-05-06") && !late("2026-05-06T12:00:00") && !late("next week") && !late(""));
    }
}
