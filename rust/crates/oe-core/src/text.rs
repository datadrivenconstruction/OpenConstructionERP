//! Text rules that differ between Python and Rust.

use time::{Date, Month};

use crate::Stop;

fn is_python_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `str.strip()`: Python also strips the four ASCII separators that Rust keeps.
#[must_use]
pub fn py_strip(value: &str) -> &str {
    value.trim_matches(is_python_space)
}

/// `str.rstrip()`.
#[must_use]
pub fn py_strip_end(value: &str) -> &str {
    value.trim_end_matches(is_python_space)
}

/// The value of a `GUID` column as Python reads it. Such a column may hold any text; Python
/// rewrites what it can read as an id and keeps the rest.
pub fn guid(value: String) -> Result<String, Stop> {
    let bare = value.replace("urn:", "").replace("uuid:", "");
    if bare.trim_matches(['{', '}']).chars().filter(|c| *c != '-').count() != 32 || is_id(&value) {
        return Ok(value);
    }
    Err(Stop::Forward("an id in another form"))
}

/// The value of a `GUID` column whose answer has to be an id.
pub fn id(value: String) -> Result<String, Stop> {
    if is_id(&value) { Ok(value) } else { Err(Stop::Forward("an id in another form")) }
}

/// The one spelling of an id that is certain to be read alike on both sides.
#[must_use]
pub fn is_id(text: &str) -> bool {
    uuid::Uuid::parse_str(text).is_ok_and(|parsed| parsed.hyphenated().to_string() == text)
}

/// The `ILIKE` pattern for a search of at most 200 characters, or nothing for a blank one.
pub fn search(value: Option<&str>) -> Result<Option<String>, Stop> {
    let Some(value) = value else { return Ok(None) };
    if value.chars().count() > 200 || value.contains(['\\', '\0']) {
        return Err(Stop::Forward("a search that Python or the database may refuse"));
    }
    let word = py_strip(value);
    Ok((!word.is_empty()).then(|| format!("%{word}%")))
}

/// A day written `YYYY-MM-DD`, from the year 1 on.
#[must_use]
pub fn day(text: &str) -> Option<Date> {
    let shape = text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() });
    if text.len() != 10 || !shape || text.starts_with("0000") {
        return None;
    }
    let month = Month::try_from(text[5..7].parse::<u8>().ok()?).ok()?;
    Date::from_calendar_date(text[..4].parse().ok()?, month, text[8..].parse().ok()?).ok()
}

/// `repr(text)`. A text with characters Python may escape is left to it.
pub fn repr(text: &str) -> Result<String, Stop> {
    if text.chars().any(|c| !c.is_alphanumeric() && (c == '\\' || !(c == ' ' || c.is_ascii_graphic()))) {
        return Err(Stop::Forward("a text that Python may escape"));
    }
    match (text.contains('\''), text.contains('"')) {
        (false, _) => Ok(format!("'{text}'")),
        (true, false) => Ok(format!("\"{text}\"")),
        (true, true) => Ok(format!("'{}'", text.replace('\'', "\\'"))),
    }
}

/// The unit as a reader writes it, `display_unit_for` of `core/unit_conversion.py` in metric.
#[must_use]
pub fn unit_label(unit: &str) -> String {
    const METRIC: [(&str, &str); 19] = [
        ("m", "m"),
        ("m2", "m²"),
        ("m3", "m³"),
        ("m²", "m²"),
        ("m³", "m³"),
        ("kg", "kg"),
        ("km", "km"),
        ("cm", "cm"),
        ("mm", "mm"),
        ("t", "t"),
        ("lm", "l.m"),
        ("mm2", "mm²"),
        ("cm2", "cm²"),
        ("dm2", "dm²"),
        ("mm²", "mm²"),
        ("cm²", "cm²"),
        ("dm²", "dm²"),
        ("ha", "ha"),
        ("l", "l"),
    ];
    const IMPERIAL: [(&str, &str); 17] = [
        ("ft", "ft"),
        ("ft2", "sq ft"),
        ("ft3", "cu ft"),
        ("lb", "lb"),
        ("mi", "mi"),
        ("in", "in"),
        ("in2", "sq in"),
        ("ton", "ton"),
        ("ton_us", "ton"),
        ("lft", "l.ft"),
        ("ac", "ac"),
        ("gal", "gal"),
        ("cy", "cu yd"),
        ("yd3", "cu yd"),
        ("bdft", "bd ft"),
        ("yd2", "sq yd"),
        ("sq", "sq"),
    ];
    let key = py_strip(unit);
    let lower = key.to_lowercase();
    let in_table = |table: &[(&str, &'static str)], key: &str| {
        table.iter().find(|(name, _)| *name == key).map(|(_, label)| *label)
    };
    in_table(&METRIC, key)
        .or_else(|| in_table(&METRIC, &lower))
        .or_else(|| in_table(&IMPERIAL, key))
        .or_else(|| in_table(&IMPERIAL, &lower))
        .unwrap_or(key)
        .to_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_text_in_the_quotes_of_python() {
        assert_eq!(repr("tüv 1").unwrap(), "'tüv 1'");
        assert_eq!(repr("o'neil").unwrap(), "\"o'neil\"");
        assert_eq!(repr("o'neil \"x\"").unwrap(), r#"'o\'neil "x"'"#);
        assert!(repr("a\nb").is_err());
    }

    #[test]
    fn strips_what_python_strips() {
        assert_eq!(py_strip(" \u{1c}\u{a0}a b\u{1f}\n"), "a b");
    }

    #[test]
    fn ids_and_other_texts() {
        let good = "0b9d0c52-6f0b-4b38-8b1e-0d8a3f0d9a11";
        for kept in [good, "Architect", "", "crm:42"] {
            assert_eq!(guid(kept.into()).unwrap(), kept);
        }
        for unsure in [good.to_uppercase(), good.replace('-', ""), format!("{{{good}}}"), format!("urn:uuid:{good}")] {
            assert!(guid(unsure.clone()).is_err() && id(unsure).is_err());
        }
        assert!(id(good.into()).is_ok() && id("Architect".into()).is_err());
    }

    #[test]
    fn searches() {
        assert_eq!(search(None).unwrap(), None);
        assert_eq!(search(Some(" \t")).unwrap(), None);
        assert_eq!(search(Some(" Tür_ ")).unwrap().as_deref(), Some("%Tür_%"));
        assert_eq!(search(Some(&"ü".repeat(200))).unwrap().map(|text| text.chars().count()), Some(202));
        assert!(search(Some(&"x".repeat(201))).is_err() && search(Some("a\\")).is_err());
    }

    #[test]
    fn days() {
        assert_eq!(day("2028-02-29").unwrap().ordinal(), 60);
        for other in
            ["2026-02-29", "2026-2-1", "20260201", "2026-13-01", "0000-01-01", "2026-01-01T00", "２026-01-0", ""]
        {
            assert!(day(other).is_none(), "{other}");
        }
    }

    #[test]
    fn units() {
        for (unit, label) in [("m2", "m²"), (" M3 ", "m³"), ("FT2", "sq ft"), ("lm", "l.m"), ("L", "l"), ("pcs", "pcs")]
        {
            assert_eq!(unit_label(unit), label, "{unit}");
        }
    }
}
