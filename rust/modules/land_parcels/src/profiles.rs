//! What a country adds to parcels: `profiles.py`, `cadastre.py` and the corner classes of
//! `survey_core/closure_classes.py`, all read from the data files Python ships.

use std::sync::LazyLock;

use oe_core::{Stop, markets, num::Num, text::py_strip};
use serde_json::Value;

static CADASTRE: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/cadastre.json"))
        .expect("cadastre.json is checked by a test")
});

static SURVEY: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/survey_tolerances.json"))
        .expect("survey_tolerances.json is checked by a test")
});

#[derive(Debug, PartialEq, Eq, serde::Serialize)]
pub struct Mark {
    pub key: String,
    pub monumented: bool,
}

#[derive(Debug)]
pub struct Profile {
    pub country: String,
    pub id_label_key: String,
    pub id_label_default: String,
    pub id_pattern: String,
    pub id_example: String,
    /// `k` and `Mt` of the tolerance `k * Mt * sqrt(P)`.
    tolerance: Option<(Num, Num)>,
    pub tolerance_source: String,
    pub marks: Vec<Mark>,
}

/// Every country entry has this many decimals of an area.
pub const AREA_DECIMALS: u32 = 2;

fn text<'a>(entry: &'a Value, key: &str) -> &'a str {
    entry[key].as_str().unwrap_or_default()
}

fn marks(rows: &Value) -> Vec<Mark> {
    let mark = |row: &Value| Mark { key: text(row, "key").to_owned(), monumented: row["monumented"] == true };
    rows.as_array().into_iter().flatten().map(mark).collect()
}

fn entry(code: &str) -> Option<&'static Value> {
    CADASTRE.get(code).filter(|found| !code.starts_with('_') && found.is_object())
}

fn profile(country: &str, found: &Value) -> Result<Profile, Stop> {
    let or = |key: &str, neutral: &str| {
        let own = text(found, key);
        if own.is_empty() { neutral.to_owned() } else { own.to_owned() }
    };
    let number = |key: &str| -> Result<Num, Stop> {
        Num::read(text(&found["area_tolerance"], key))?.ok_or(Stop::Forward("a tolerance that is no number"))
    };
    let tolerance = match text(&found["area_tolerance"], "formula") {
        "k_mt_sqrt_area" => Some((number("k")?, number("mt")?)),
        _ => None,
    };
    let mut marks_of = marks(&found["marks"]);
    if marks_of.is_empty() {
        marks_of = marks(&CADASTRE["_neutral_marks"]);
    }
    Ok(Profile {
        country: country.to_owned(),
        id_label_key: or("id_label_key", "survey.parcels.col.parcel_id"),
        id_label_default: or("id_label_default", "Parcel ID"),
        id_pattern: text(found, "id_pattern").to_owned(),
        id_example: text(found, "id_example").to_owned(),
        tolerance,
        tolerance_source: text(found, "area_tolerance_source").to_owned(),
        marks: marks_of,
    })
}

/// The neutral profile lists the marks written in the code, which the data file repeats.
fn neutral() -> Profile {
    Profile {
        country: String::new(),
        id_label_key: "survey.parcels.col.parcel_id".to_owned(),
        id_label_default: "Parcel ID".to_owned(),
        id_pattern: String::new(),
        id_example: String::new(),
        tolerance: None,
        tolerance_source: String::new(),
        marks: marks(&CADASTRE["_neutral_marks"]),
    }
}

/// The profile of an active market, the country of the project first.
pub fn profile_for(markets: &[String], project_country: Option<&str>) -> Result<Profile, Stop> {
    let wanted: Vec<String> = markets.iter().map(|m| py_strip(m).to_uppercase()).collect();
    if wanted.iter().any(|m| m == markets::ALL) {
        return Ok(neutral());
    }
    let own = py_strip(project_country.unwrap_or_default()).to_uppercase();
    let first = wanted.iter().find(|code| **code == own).into_iter().chain(&wanted);
    for code in first {
        if let Some(found) = entry(code) {
            return profile(code, found);
        }
    }
    Ok(neutral())
}

impl Profile {
    /// The allowed difference by the formula of the country, to two decimals and half to even.
    pub fn tolerance(&self, legal: Num) -> Result<Option<Num>, Stop> {
        let Some((k, mt)) = self.tolerance else { return Ok(None) };
        sqrt_cents(k.times(mt)?, legal).map(Some)
    }

    /// Whether a parcel id has the form of the country.
    pub fn id_valid(&self, reference: &str) -> Result<bool, Stop> {
        let reference = py_strip(reference);
        // `\d` also takes the digits of other scripts.
        if !reference.is_ascii() {
            return Err(Stop::Forward("a parcel id that is not ASCII"));
        }
        let pattern: Vec<char> = self.id_pattern.chars().collect();
        Ok(pattern.is_empty() || matches(&parse(&pattern)?, reference.as_bytes(), &|rest| rest.is_empty()))
    }
}

/// `factor * sqrt(area)` to two decimals: a guess in doubles, settled by exact squares.
fn sqrt_cents(factor: Num, area: Num) -> Result<Num, Stop> {
    let scaled = factor.times(Num::HUNDRED)?;
    let square = scaled.times(scaled)?.times(area)?;
    let guess = square.float()?.sqrt().floor();
    if !(0.0..1e12).contains(&guess) {
        return Err(Stop::Forward("a tolerance out of range"));
    }
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss, reason = "checked to be a small whole number")]
    let mut cents = guess as u128;
    let squared = |n: u128| Num::new(n, 0).times(Num::new(n, 0));
    while cents > 0 && squared(cents)?.compare(square)?.is_gt() {
        cents -= 1;
    }
    while !squared(cents + 1)?.compare(square)?.is_gt() {
        cents += 1;
    }
    // Half way between `cents` and the next one: (cents + 0.5)^2 against the square.
    let half = Num::new(cents * 10 + 5, 1);
    Ok(match half.times(half)?.compare(square)? {
        std::cmp::Ordering::Less => Num::new(cents + 1, 2),
        std::cmp::Ordering::Equal => Num::new(cents + cents % 2, 2),
        std::cmp::Ordering::Greater => Num::new(cents, 2),
    })
}

/// One piece of the patterns of the data file, with how often it may stand.
enum Piece {
    Digit(usize, usize),
    Char(char),
    Maybe(Vec<Piece>),
}

/// The few constructs the patterns use: `\d`, `\.`, plain characters, `{n}`, `{n,m}`, `{n,}`, `+` and `(..)?`.
fn parse(pattern: &[char]) -> Result<Vec<Piece>, Stop> {
    const UNKNOWN: Stop = Stop::Forward("a parcel id pattern that only Python reads");
    let mut out = Vec::new();
    let mut at = 0;
    while at < pattern.len() {
        match pattern[at] {
            '\\' if pattern.get(at + 1) == Some(&'d') => {
                at += 2;
                let (mut low, mut high) = (1, 1);
                if pattern.get(at) == Some(&'+') {
                    (high, at) = (usize::MAX, at + 1);
                } else if pattern.get(at) == Some(&'{') {
                    let end = at + pattern[at..].iter().position(|c| *c == '}').ok_or(UNKNOWN)?;
                    let inner: String = pattern[at + 1..end].iter().collect();
                    let number = |text: &str| text.parse::<usize>().map_err(|_| UNKNOWN);
                    (low, high) = match inner.split_once(',') {
                        None => (number(&inner)?, number(&inner)?),
                        Some((low, "")) => (number(low)?, usize::MAX),
                        Some((low, high)) => (number(low)?, number(high)?),
                    };
                    at = end + 1;
                }
                out.push(Piece::Digit(low, high));
            }
            '\\' => {
                out.push(Piece::Char(*pattern.get(at + 1).filter(|c| !c.is_alphanumeric()).ok_or(UNKNOWN)?));
                at += 2;
            }
            '(' => {
                let end = at + pattern[at..].iter().position(|c| *c == ')').ok_or(UNKNOWN)?;
                if pattern.get(end + 1) != Some(&'?') {
                    return Err(UNKNOWN);
                }
                out.push(Piece::Maybe(parse(&pattern[at + 1..end])?));
                at = end + 2;
            }
            c if c.is_ascii_alphanumeric() || "_:/- ".contains(c) => {
                out.push(Piece::Char(c));
                at += 1;
            }
            _ => return Err(UNKNOWN),
        }
    }
    Ok(out)
}

/// Whether the pieces and then `then` take the whole text.
fn matches(pieces: &[Piece], text: &[u8], then: &dyn Fn(&[u8]) -> bool) -> bool {
    let Some((first, rest)) = pieces.split_first() else { return then(text) };
    let on = |left: &[u8]| matches(rest, left, then);
    match first {
        Piece::Char(c) => text.first().is_some_and(|b| char::from(*b) == *c) && on(&text[1..]),
        Piece::Digit(low, high) => {
            let run = text.iter().take(*high).take_while(|b| b.is_ascii_digit()).count();
            (*low..=run).rev().any(|taken| on(&text[taken..]))
        }
        Piece::Maybe(inner) => matches(inner, text, &on) || on(text),
    }
}

/// `corner_classes`: the precision classes of the active markets, by country and in file order.
pub fn corner_classes(markets: &[String]) -> Vec<&'static Value> {
    let mut countries: Vec<&'static String> =
        SURVEY.as_object().into_iter().flat_map(|all| all.keys()).filter(|k| !k.starts_with('_')).collect();
    countries.sort();
    countries
        .into_iter()
        .filter(|country| markets::pack_active(markets, &[country.as_str()]))
        .flat_map(|country| SURVEY[country.as_str()]["corner_classes"].as_array().into_iter().flatten())
        .collect()
}

/// `base + ppm * side` of the corner class `key` in the active markets, in metres.
pub fn corner_limit(key: &str, markets: &[String], shorter_side: f64) -> Option<f64> {
    if key.is_empty() {
        return None;
    }
    let class = corner_classes(markets).into_iter().find(|row| text(row, "key") == key)?;
    let base = class["base_m"].as_f64()?;
    let ppm = class["ppm"].as_f64().unwrap_or(0.0);
    Some(base + ppm * 1e-6 * shorter_side)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn of(markets: &[&str], country: Option<&str>) -> Profile {
        let markets: Vec<String> = markets.iter().map(|m| (*m).to_owned()).collect();
        profile_for(&markets, country).unwrap()
    }

    #[test]
    fn the_country_of_the_project_wins_when_it_is_an_active_market() {
        assert_eq!(of(&["KZ", "PL"], Some("pl")).country, "PL");
        assert_eq!(of(&["KZ", "PL"], Some("RU")).country, "KZ");
        assert_eq!(of(&["*"], Some("PL")).country, "");
        assert_eq!(of(&["XX"], None).country, "");
        assert!(!of(&["*"], None).marks.is_empty());
    }

    #[test]
    fn parcel_ids_are_checked_in_the_form_of_the_country() {
        let valid = |country: &str, id: &str| of(&[country], None).id_valid(id).unwrap();
        assert!(valid("RU", " 77:01:0001001:1234 "));
        assert!(!valid("RU", "77:01:00010:1"));
        assert!(valid("KZ", "20:321:045:123"));
        assert!(!valid("KZ", "20:321:045:12345"));
        assert!(valid("PL", "146501_8.0101.123/4"));
        assert!(valid("PL", "146501_8.0101.123"));
        assert!(!valid("PL", "146501_8.0101.123/"));
        for code in CADASTRE.as_object().unwrap().keys().filter(|code| !code.starts_with('_')) {
            of(&[code], None).id_valid("1").unwrap();
        }
    }

    #[test]
    fn the_formula_tolerance_rounds_as_the_decimals_of_python_do() {
        let n = |text: &str| Num::read(text).unwrap().unwrap();
        let tolerance = |area: &str| of(&["RU"], None).tolerance(n(area)).unwrap().unwrap().to_string();
        assert_eq!(tolerance("100"), "3.50");
        assert_eq!(tolerance("600.0000"), "8.57");
        // 0.35 * 0.1 is exactly half way, and half goes to the even cent.
        assert_eq!(tolerance("0.01"), "0.04");
        assert_eq!(tolerance("0"), "0.00");
    }
}
