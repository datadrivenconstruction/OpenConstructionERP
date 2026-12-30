//! What two records have in common, by the rules of `correlate.py`.

use std::collections::BTreeSet;

use oe_core::{Stop, text::py_strip};
use time::{Date, Duration, Month, OffsetDateTime, Time, UtcOffset};

/// When something happened. A moment without an offset cannot be compared with one that has it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Moment {
    at: OffsetDateTime,
    has_offset: bool,
}

impl Moment {
    /// `datetime.isoformat()`.
    pub fn written(self) -> String {
        let (day, clock) = (self.at.date(), self.at.time());
        let mut text = format!("{day}T{:02}:{:02}:{:02}", clock.hour(), clock.minute(), clock.second());
        if clock.microsecond() != 0 {
            text += &format!(".{:06}", clock.microsecond());
        }
        if self.has_offset {
            let minutes = self.at.offset().whole_minutes();
            let sign = if minutes < 0 { '-' } else { '+' };
            text += &format!("{sign}{:02}:{:02}", minutes.abs() / 60, minutes.abs() % 60);
        }
        text
    }
}

/// `datetime.fromisoformat`, with nothing for a text it certainly refuses. Python reads more ways
/// to write a moment than this, so any other is left to it.
pub fn moment(text: &str) -> Result<Option<Moment>, Stop> {
    let text = py_strip(text);
    let begins_with_a_year = text.len() >= 7 && text.bytes().take(4).all(|b| b.is_ascii_digit());
    if !begins_with_a_year || is_day(text) && date(text).is_none() {
        return Ok(None);
    }
    read(text).map(Some).ok_or(Stop::Forward("a moment written in another way"))
}

fn is_day(text: &str) -> bool {
    numbers(text, b'-', [4, 2, 2]).is_some()
}

/// `YYYY-MM-DD`, then maybe `THH:MM`, `:SS`, three or six decimals, and `Z` or `+HH:MM`.
fn read(text: &str) -> Option<Moment> {
    let (day, rest) = text.split_at_checked(10)?;
    let date = date(day)?;
    if rest.is_empty() {
        return Some(Moment { at: date.midnight().assume_utc(), has_offset: false });
    }
    let (clock, rest) = rest.strip_prefix(['T', ' '])?.split_at_checked(5)?;
    let [hour, minute] = numbers(clock, b':', [2, 2])?;
    let (second, rest) = part(rest, ':', 2)?;
    let (micros, rest) = match rest.strip_prefix('.').map(|rest| rest.bytes().take_while(u8::is_ascii_digit).count()) {
        None => (0, rest),
        Some(width @ (3 | 6)) => {
            part(rest, '.', width).map(|(n, rest)| (if width == 3 { n * 1000 } else { n }, rest))?
        }
        Some(_) => return None,
    };
    let time = Time::from_hms_micro(small(hour)?, small(minute)?, small(second)?, micros).ok()?;
    let offset = match rest {
        "" | "Z" => UtcOffset::UTC,
        _ => {
            let sign = if rest.starts_with('-') { -1 } else { 1 };
            let [hours, minutes] = numbers(rest.strip_prefix(['+', '-'])?, b':', [2, 2])?;
            (hours < 24 && minutes < 60).then_some(())?;
            UtcOffset::from_whole_seconds(sign * i32::try_from(hours * 3600 + minutes * 60).ok()?).ok()?
        }
    };
    Some(Moment { at: date.with_time(time).assume_offset(offset), has_offset: !rest.is_empty() })
}

/// The number after a mark, or zero when the mark is missing.
fn part(text: &str, mark: char, width: usize) -> Option<(u32, &str)> {
    let Some(rest) = text.strip_prefix(mark) else { return Some((0, text)) };
    let (number, rest) = rest.split_at_checked(width)?;
    Some((numbers(number, b' ', [width])?[0], rest))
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

const WINDOW: Duration = Duration::days(30);

/// One for the same moment, falling to nothing over thirty days.
fn proximity(left: Option<Moment>, right: Option<Moment>) -> f64 {
    let (Some(left), Some(right)) = (left, right) else { return 0.0 };
    let gap = (left.at - right.at).abs();
    if left.has_offset != right.has_offset || gap >= WINDOW {
        return 0.0;
    }
    1.0 - gap.whole_microseconds() as f64 / 1e6 / WINDOW.whole_seconds() as f64
}

/// What a record is compared by.
pub struct Traits {
    pub codes: BTreeSet<String>,
    pub subject: String,
    pub party: String,
    pub at: Option<Moment>,
}

/// The confidence that two records belong to one event, and what speaks for it.
pub fn score(left: &Traits, right: &Traits) -> Result<(f64, Vec<&'static str>), Stop> {
    let (mut sum, mut reasons) = (0.0_f64, Vec::new());
    if !left.codes.is_disjoint(&right.codes) {
        sum += 0.60;
        reasons.push("shared_reference");
    }
    if !left.subject.is_empty() && left.subject == right.subject {
        sum += 0.30;
        reasons.push("subject_match");
    }
    if !left.party.is_empty() && left.party == right.party {
        let proximity = proximity(left.at, right.at);
        if proximity > 0.0 {
            sum += 0.20 * proximity;
            reasons.push("party_and_date_proximity");
        }
    }
    let sum = sum.min(1.0);
    // Only such a fraction can lie exactly between two millionths.
    if (sum * 128.0).fract() == 0.0 && (sum * 128.0) % 2.0 != 0.0 {
        return Err(Stop::Forward("a confidence exactly between two decimals"));
    }
    let rounded = format!("{sum:.6}").parse().map_err(|_| Stop::Forward("a confidence that is no number"))?;
    Ok((rounded, reasons))
}

fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// The subject without reply prefixes, with single spaces and in lower case.
pub fn subject(text: &str) -> String {
    let mut rest = text;
    while let Some(shorter) = without_prefix(rest) {
        rest = shorter;
    }
    rest.split(is_space).filter(|word| !word.is_empty()).collect::<Vec<_>>().join(" ").to_lowercase()
}

fn without_prefix(text: &str) -> Option<&str> {
    let text = text.trim_start_matches(is_space);
    let rest = ["re", "fwd", "fw", "aw"].into_iter().find_map(|prefix| {
        let (start, rest) = text.split_at_checked(prefix.len())?;
        start.eq_ignore_ascii_case(prefix).then_some(rest)
    })?;
    Some(rest.trim_start_matches(is_space).strip_prefix(':')?.trim_start_matches(is_space))
}

const PREFIXES: [&str; 14] = ["RFI", "CO", "VO", "VR", "VN", "MOC", "NCR", "PCO", "CR", "EOT", "DN", "SI", "EWN", "CE"];

/// The letter a pattern without regard to case takes the character for.
fn letter(c: char) -> char {
    match c {
        'ı' | 'İ' => 'I',
        'ſ' => 'S',
        _ => c.to_ascii_uppercase(),
    }
}

/// Whether the character belongs to a word, where Python and Rust are certain to agree.
fn in_word(c: Option<char>) -> Result<bool, Stop> {
    let Some(c) = c else { return Ok(false) };
    if c.is_ascii() {
        return Ok(c.is_ascii_alphanumeric() || c == '_');
    }
    if !c.is_alphanumeric() {
        return Ok(false);
    }
    let certain = matches!(c,
        'À'..='Ö' | 'Ø'..='ö' | 'ø'..='ɏ' | 'Α'..='Ρ' | 'Σ'..='ώ' | 'Ѐ'..='ҁ' | 'Ҋ'..='ԯ' | 'א'..='ת' | 'ؠ'..='ي'
        | 'ぁ'..='ゖ' | 'ァ'..='ヺ' | '一'..='鿋' | '가'..='힣');
    if certain { Ok(true) } else { Err(Stop::Forward("a code next to an unusual letter")) }
}

/// Add the tracked codes of a text, such as `CO-14` for `co 014`.
pub fn codes(text: &str, found: &mut BTreeSet<String>) -> Result<(), Stop> {
    let mut before = None;
    let mut rest = text;
    while let Some(first) = rest.chars().next() {
        if let Some((prefix, after)) = prefixed(rest) {
            let after_mark = after.strip_prefix(['-', '_', ' ']).unwrap_or(after);
            let (digits, next) = after_mark.split_at(after_mark.bytes().take_while(u8::is_ascii_digit).count());
            let follower = next.chars().next();
            if follower.is_some_and(|c| !c.is_ascii() && c.is_numeric()) {
                return Err(Stop::Forward("a code with other digits"));
            }
            if !digits.is_empty() && !in_word(before)? && !in_word(follower)? {
                let number = digits.trim_start_matches('0');
                found.insert(format!("{prefix}-{}", if number.is_empty() { "0" } else { number }));
                before = Some('0');
                rest = next;
                continue;
            }
        }
        before = Some(first);
        rest = &rest[first.len_utf8()..];
    }
    Ok(())
}

/// The prefix of a code at the start of the text, in capitals, and what follows it.
fn prefixed(text: &str) -> Option<(String, &str)> {
    if !matches!(letter(text.chars().next()?), 'R' | 'C' | 'V' | 'M' | 'N' | 'P' | 'E' | 'D' | 'S') {
        return None;
    }
    PREFIXES.into_iter().find_map(|prefix| {
        let mut rest = text.chars();
        let mut written = String::with_capacity(4);
        for wanted in prefix.chars() {
            let c = rest.next()?;
            (letter(c) == wanted).then_some(())?;
            written.push(if c == 'İ' { c } else { wanted });
        }
        Some((written, rest.as_str()))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn found(text: &str) -> Vec<String> {
        let mut found = BTreeSet::new();
        codes(text, &mut found).unwrap();
        found.into_iter().collect()
    }

    #[test]
    fn tracked_codes() {
        assert_eq!(found("Re: co-014, CO 14 and MoC_7; RFI000"), ["CO-14", "MOC-7", "RFI-0"]);
        assert_eq!(found("PCO-3 xCO-4 _CO-5 CO-6a CO--7 CO  8 ISO 9001 CO"), ["PCO-3"]);
        assert_eq!(found("CO-1.CO-2/VO3"), ["CO-1", "CO-2", "VO-3"]);
        assert_eq!(found("rfı 07 RFİ-8 (приказ CO-9)"), ["CO-9", "RFI-7", "RFİ-8"]);
        assert_eq!(found("éCO-1 CO-2é"), Vec::<String>::new());
        assert!(codes("CO-٣", &mut BTreeSet::new()).is_err());
    }

    #[test]
    fn subjects() {
        assert_eq!(subject(" Re:Fwd : AW:  Site \u{a0} Access "), "site access");
        assert_eq!(subject("Report: re: x"), "report: re: x");
        assert_eq!(subject("fw:"), "");
    }

    #[test]
    fn moments() {
        let written = |text| moment(text).unwrap().map(Moment::written);
        for (text, expected) in [
            ("2026-05-30", "2026-05-30T00:00:00"),
            (" 2026-05-30 08:15", "2026-05-30T08:15:00"),
            ("2026-05-30T08:15:01Z", "2026-05-30T08:15:01+00:00"),
            ("2026-05-30T08:15:01.250-03:30", "2026-05-30T08:15:01.250000-03:30"),
            ("2026-05-30T08:15:01.000007+14:00", "2026-05-30T08:15:01.000007+14:00"),
        ] {
            assert_eq!(written(text).as_deref(), Some(expected));
        }
        for refused in ["", "soon", "2026-02-30", "May 2026"] {
            assert_eq!(written(refused), None, "{refused}");
        }
        for unsure in ["20260530", "2026-W22-1", "2026-05-30T24:00:00", "2026-05-30T08", "2026-05-30T08:15:01.5"] {
            assert!(moment(unsure).is_err(), "{unsure}");
        }
    }

    #[test]
    fn scores() {
        let record = |codes: &[&str], subject: &str, party: &str, at: &str| Traits {
            codes: codes.iter().map(|code| (*code).to_owned()).collect(),
            subject: subject.into(),
            party: party.into(),
            at: moment(at).unwrap(),
        };
        let first = record(&["CO-1", "CO-2"], "a", "p", "2026-05-01");
        assert_eq!(score(&first, &record(&["CO-2"], "a", "p", "2026-05-01")).unwrap().0, 1.0);
        assert_eq!(score(&first, &record(&["CO-2"], "b", "p", "2026-05-16")).unwrap().0, 0.7);
        assert_eq!(score(&first, &record(&[], "a", "p", "2026-05-01")).unwrap().0, 0.5);
        assert_eq!(score(&first, &record(&["CO-2"], "", "p", "2026-05-31")).unwrap(), (0.6, vec!["shared_reference"]));
        assert_eq!(score(&first, &record(&["CO-2"], "", "p", "2026-05-01T00:00:00Z")).unwrap().0, 0.6);
    }
}
