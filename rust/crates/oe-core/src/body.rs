//! The JSON body of a write as pydantic reads it. Only what is certain to be accepted, and to be
//! read alike, is taken. For everything else Python answers, and it writes the 422 as well.
//!
//! ```ignore
//! impl Input for NewPin {
//!     fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
//!         Ok(Self {
//!             project: fields.get("project_id", id)?.required()?,       // project_id: UUID
//!             order: fields.get("sort_order", whole(0, 999))?.or(0)?,   // sort_order: int = 0
//!             note: fields.get("note", stripped(0, 500))?.optional(),   // note: str | None = None
//!         })
//!     }
//! }
//! ```

use serde_json::{Map, Value};
use time::Date;

use crate::{Ctx, Stop, num::Num, stored, text};

const UNSURE: Stop = Stop::Forward("a body that Python may refuse");
const NO_RECORD: Stop = Stop::Forward("the body is missing, or of another shape");

/// What a write needs from its body, read before the project is checked, as in Python.
pub trait Input: Sized + Send + 'static {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop>;
}

/// The body of a request, or none.
#[derive(Debug, Default)]
pub struct Body(Option<Value>);

impl Body {
    /// Python reads the text before it looks at the caller, so what is no record and no list is left to it.
    pub fn parse(bytes: &[u8]) -> Result<Self, Stop> {
        if bytes.is_empty() {
            return Ok(Self(None));
        }
        // PostgreSQL keeps no text with a NUL, and Python fails on it in its own way.
        if bytes.windows(6).any(|part| part == br"\u0000") {
            return Err(UNSURE);
        }
        match serde_json::from_slice(bytes) {
            Ok(sent @ (Value::Object(_) | Value::Array(_))) => Ok(Self(Some(sent))),
            _ => Err(UNSURE),
        }
    }

    /// Whether the body speaks of a project.
    #[must_use]
    pub fn asks_for_a_project(&self) -> bool {
        let asks =
            |sent: &Value| sent.as_object().is_some_and(|fields| fields.keys().any(|name| name.contains("project")));
        self.0.as_ref().is_some_and(|sent| sent.as_array().map_or_else(|| asks(sent), |rows| rows.iter().any(asks)))
    }

    /// The record in the body.
    pub fn fields(&self) -> Result<Fields<'_>, Stop> {
        self.0.as_ref().and_then(Fields::of).ok_or(NO_RECORD)
    }

    /// The records of a body that is a list.
    pub fn rows(&self) -> Result<Vec<Fields<'_>>, Stop> {
        let rows = self.0.as_ref().and_then(Value::as_array).ok_or(NO_RECORD)?;
        rows.iter().map(Fields::of).collect::<Option<_>>().ok_or(NO_RECORD)
    }
}

/// The fields of a record in the body. Those nobody asks for are ignored, as in pydantic.
#[derive(Debug, Clone, Copy)]
pub struct Fields<'a>(&'a Map<String, Value>);

impl<'a> Fields<'a> {
    /// A record inside the body.
    #[must_use]
    pub fn of(value: &'a Value) -> Option<Self> {
        value.as_object().map(Self)
    }

    /// Read a field with one of the functions of this module, or with one of the caller's own that
    /// returns `None` when it is not sure.
    pub fn get<T>(&self, name: &str, read: impl FnOnce(&'a Value) -> Option<T>) -> Result<Field<T>, Stop> {
        match self.0.get(name) {
            None => Ok(Field::Absent),
            Some(Value::Null) => Ok(Field::Null),
            Some(value) => read(value).map(Field::Is).ok_or(UNSURE),
        }
    }

    /// For a schema with `extra="forbid"`.
    pub fn only_known(&self, names: &[&str]) -> Result<(), Stop> {
        if self.0.keys().all(|name| names.contains(&name.as_str())) { Ok(()) } else { Err(UNSURE) }
    }
}

/// A field as sent. Python tells a missing one from a `null` in `exclude_unset`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Field<T> {
    Absent,
    Null,
    Is(T),
}

impl<T> Field<T> {
    /// `field: T`
    pub fn required(self) -> Result<T, Stop> {
        match self {
            Self::Is(value) => Ok(value),
            Self::Absent | Self::Null => Err(UNSURE),
        }
    }

    /// `field: T = default`, which refuses a `null`.
    pub fn or(self, default: T) -> Result<T, Stop> {
        match self {
            Self::Is(value) => Ok(value),
            Self::Absent => Ok(default),
            Self::Null => Err(UNSURE),
        }
    }

    /// `field: T | None = None`
    pub fn optional(self) -> Option<T> {
        match self {
            Self::Is(value) => Some(value),
            Self::Absent | Self::Null => None,
        }
    }

    /// `field: T | None = None` of a change that uses `exclude_unset`: nothing when it was not sent.
    pub fn sent(self) -> Option<Option<T>> {
        match self {
            Self::Is(value) => Some(Some(value)),
            Self::Null => Some(None),
            Self::Absent => None,
        }
    }
}

fn fits(text: &str, least: usize, most: usize) -> bool {
    (least..=most).contains(&text.chars().count())
}

/// `str` with `min_length` and `max_length`. Mind the length of the column where there is no maximum.
pub fn text(least: usize, most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| value.as_str().filter(|text| fits(text, least, most)).map(str::to_owned)
}

/// The same in a schema with `str_strip_whitespace`, which strips before it counts.
pub fn stripped(least: usize, most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| {
        let text = value.as_str()?.trim();
        // pydantic keeps the four separators that `str.strip` takes away. Later code may strip again.
        (text == text::py_strip(text) && fits(text, least, most)).then(|| text.to_owned())
    }
}

/// `UUID`
pub fn id(value: &Value) -> Option<String> {
    value.as_str().filter(|text| text::is_id(text)).map(str::to_owned)
}

/// `date`
pub fn day(value: &Value) -> Option<Date> {
    text::day(value.as_str()?)
}

/// A `datetime` as it was sent. Python answers with the offset it was given and stores the moment.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Moment {
    /// Without the zone, and with six digits of a second or none.
    clock: String,
    /// `Z`, an offset, or nothing where none was sent.
    zone: String,
}

impl Moment {
    /// As the answer shows it.
    #[must_use]
    pub fn shown(&self) -> String {
        format!("{}{}", self.clock, self.zone)
    }

    /// `isoformat()`, as events and stored records hold it.
    #[must_use]
    pub fn iso(&self) -> String {
        format!("{}{}", self.clock, if self.zone == "Z" { "+00:00" } else { &self.zone })
    }

    /// For a column, bound with `::text::timestamptz`. Python takes a moment without a zone for UTC.
    #[must_use]
    pub fn stored(&self) -> String {
        format!("{}{}", self.clock, if self.zone.is_empty() { "Z" } else { &self.zone })
    }

    /// `date().isoformat()`: the day where it was sent from.
    #[must_use]
    pub fn day(&self) -> &str {
        &self.clock[..10]
    }
}

/// `datetime`, written `2026-05-06T07:08:09` with or without a fraction and a zone.
pub fn moment(value: &Value) -> Option<Moment> {
    let sent = value.as_str().filter(|text| text.is_ascii() && text.len() >= 19)?;
    let two = |text: &str, below: u8| {
        text.len() == 2 && text.bytes().all(|b| b.is_ascii_digit()) && text.parse::<u8>().is_ok_and(|n| n < below)
    };
    let (clock, rest) = sent.split_at(19);
    let time = clock.as_bytes()[10] == b'T'
        && clock.as_bytes()[13] == b':'
        && clock.as_bytes()[16] == b':'
        && two(&clock[11..13], 24)
        && two(&clock[14..16], 60)
        && two(&clock[17..], 60);
    // The first and the last years do not survive a change of the zone.
    if !time || text::day(&clock[..10]).is_none_or(|day| !(1000..9999).contains(&day.year())) {
        return None;
    }
    let digits = rest.strip_prefix('.').map_or(0, |part| part.bytes().take_while(u8::is_ascii_digit).count());
    let (fraction, zone) = rest.split_at(if digits == 0 { 0 } else { digits + 1 });
    if digits > 6 {
        return None;
    }
    let zone = match zone {
        "" | "Z" => zone,
        "+00:00" => "Z",
        "-00:00" => return None,
        _ => {
            let shape = zone.len() == 6 && zone.starts_with(['+', '-']) && zone.as_bytes()[3] == b':';
            (shape && two(&zone[1..3], 15) && two(&zone[4..], 60)).then_some(zone)?
        }
    };
    let fraction =
        if fraction.bytes().all(|b| b == b'.' || b == b'0') { String::new() } else { format!("{fraction:0<7}") };
    Some(Moment { clock: format!("{clock}{fraction}"), zone: zone.to_owned() })
}

/// `bool`
pub fn flag(value: &Value) -> Option<bool> {
    value.as_bool()
}

/// `int` with `ge` and `le`
pub fn whole(least: i64, most: i64) -> impl Fn(&Value) -> Option<i64> {
    move |value| value.as_i64().filter(|number| (least..=most).contains(number))
}

/// `Literal[...]`
pub fn one_of(allowed: &[&str]) -> impl Fn(&Value) -> Option<String> {
    move |value| value.as_str().filter(|text| allowed.contains(text)).map(str::to_owned)
}

/// A bare `Decimal`, which keeps every digit it was sent with. `ge` and the like are for the caller:
/// `|value| amount(value).filter(|amount| !amount.is_negative())`.
pub fn amount(value: &Value) -> Option<Num> {
    let number = match value {
        Value::String(text) => {
            let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
            let bare = text.strip_prefix('-').unwrap_or(text);
            let (whole, part) = bare.split_once('.').unwrap_or((bare, "0"));
            (digits(whole) && digits(part)).then(|| Num::read(text).ok().flatten())??
        }
        // `Decimal(str(value))` of the float or whole number Python has read.
        Value::Number(number) if !number.is_f64() => Num::read(&number.to_string()).ok()??,
        Value::Number(number) => Num::of_float(number.as_f64().filter(|value| value.abs() < 1e15)?).ok()?,
        _ => return None,
    };
    (!loses_its_sign(number)).then_some(number)
}

/// The sign of a zero gets lost on the way to the database and back.
fn loses_its_sign(number: Num) -> bool {
    number.is_zero() && number.to_string().starts_with('-')
}

/// `finite_decimal(digits, places)` of `app/core/decimal_types.py`, such as `Decimal18_2`.
pub fn decimal(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let limit = Num::new(10u128.pow(digits - places), 0);
        let below = |number: Num| number.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_lt);
        let number = amount(value).filter(|number| below(*number))?;
        let number = if number.places() > places { number.round(places).ok()? } else { number };
        (below(number) && !loses_its_sign(number)).then_some(number)
    }
}

/// `list[...]` with `min_length` and `max_length`
pub fn list<'a, T>(
    least: usize,
    most: usize,
    item: impl Fn(&'a Value) -> Option<T>,
) -> impl Fn(&'a Value) -> Option<Vec<T>> {
    move |value| {
        let items = value.as_array().filter(|items| (least..=most).contains(&items.len()))?;
        items.iter().map(&item).collect()
    }
}

/// `dict[str, Any]`, for a JSON column. A schema that strips its texts strips these keys too, so a
/// key that stripping would change is Python's.
pub fn record(value: &Value) -> Option<Map<String, Value>> {
    let bare = |key: &String| key.trim() == key && text::py_strip(key) == key;
    value.as_object().filter(|fields| fields.keys().all(bare) && stored::alike(value)).cloned()
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_body_is_a_record() {
        assert!(Body::parse(b"").unwrap().fields().is_err());
        assert!(Body::parse(br#" {"a": "\u00fc"} "#).unwrap().fields().is_ok());
        for other in ["null", "{", "{} x", r#"{"a": NaN}"#, r#"{"a": "\u0000"}"#, r#"{"a": "\ud800"}"#, " "] {
            assert!(Body::parse(other.as_bytes()).is_err(), "{other}");
        }
        assert!(Body::parse(b"{\"a\": \"\xff\"}").is_err());
        let rows = |text: &str| Body::parse(text.as_bytes()).unwrap().rows().map(|rows| rows.len()).ok();
        assert_eq!(
            [rows("[]"), rows("[{}, {}]"), rows("[1]"), rows("{}"), rows("")],
            [Some(0), Some(2), None, None, None]
        );
        assert!(Body::parse(b"[]").unwrap().fields().is_err());
        assert!(Body::parse(br#"[{}, {"project_id": 1}]"#).unwrap().asks_for_a_project());
    }

    #[test]
    fn a_field_that_is_missing_or_null() {
        let body = Body::parse(br#"{"null": null, "is": 5, "is": 6}"#).unwrap();
        let read = |name| body.fields().unwrap().get(name, whole(0, 9)).unwrap();
        assert_eq!([read("none"), read("null"), read("is")], [Field::Absent, Field::Null, Field::Is(6)]);
        assert!(read("none").required().is_err() && read("null").required().is_err());
        assert!(read("none").or(1).unwrap() == 1 && read("null").or(1).is_err());
        assert_eq!([read("none").optional(), read("null").optional(), read("is").optional()], [None, None, Some(6)]);
        assert_eq!([read("none").sent(), read("null").sent(), read("is").sent()], [None, Some(None), Some(Some(6))]);
        let fields = body.fields().unwrap();
        assert!(fields.only_known(&["null", "is"]).is_ok() && fields.only_known(&["is"]).is_err());
    }

    #[test]
    fn texts_and_ids() {
        assert_eq!(text(1, 3)(&json!(" ü ")).as_deref(), Some(" ü "));
        assert_eq!(stripped(1, 1)(&json!(" ü\u{a0}")).as_deref(), Some("ü"));
        assert!(stripped(1, 9)(&json!("  ")).is_none() && stripped(0, 9)(&json!("a\u{1f}")).is_none());
        assert!(text(0, 2)(&json!("abc")).is_none() && text(0, 9)(&json!(5)).is_none());
        assert!(id(&json!("0b9d0c52-6f0b-4b38-8b1e-0d8a3f0d9a11")).is_some());
        assert!(id(&json!("0B9D0C52-6F0B-4B38-8B1E-0D8A3F0D9A11")).is_none());
        assert!(day(&json!("2026-02-28")).is_some() && day(&json!("2026-02-28T00:00:00")).is_none());
        assert!(one_of(&["a", "b"])(&json!("b")).is_some() && one_of(&["a"])(&json!("A")).is_none());
        let sent = [json!([1, 2]), json!([]), json!([1, 2, 3]), json!([6]), json!([null]), json!({})];
        let few = list(1, 2, whole(0, 5));
        assert_eq!(few(&sent[0]), Some(vec![1, 2]));
        for other in &sent[1..] {
            assert!(few(other).is_none(), "{other}");
        }
    }

    #[test]
    fn moments() {
        for (sent, shown, iso, stored) in [
            ("2026-05-06T07:08:09Z", "2026-05-06T07:08:09Z", "2026-05-06T07:08:09+00:00", "2026-05-06T07:08:09Z"),
            ("2026-05-06T07:08:09.000", "2026-05-06T07:08:09", "2026-05-06T07:08:09", "2026-05-06T07:08:09Z"),
            (
                "2026-05-06T23:08:09.12-03:30",
                "2026-05-06T23:08:09.120000-03:30",
                "2026-05-06T23:08:09.120000-03:30",
                "2026-05-06T23:08:09.120000-03:30",
            ),
            ("2026-05-06T07:08:09+00:00", "2026-05-06T07:08:09Z", "2026-05-06T07:08:09+00:00", "2026-05-06T07:08:09Z"),
        ] {
            let read = moment(&json!(sent)).unwrap();
            assert_eq!([read.shown(), read.iso(), read.stored()], [shown, iso, stored], "{sent}");
            assert_eq!(read.day(), "2026-05-06");
        }
        for other in [
            json!("2026-05-06"),
            json!("2026-05-06 07:08:09"),
            json!("2026-05-06T07:08"),
            json!("2026-02-30T07:08:09Z"),
            json!("2026-05-06T24:00:00Z"),
            json!("2026-05-06T07:08:60Z"),
            json!("2026-05-06T07:08:09.Z"),
            json!("2026-05-06T07:08:09.1234567Z"),
            json!("2026-05-06T07:08:09z"),
            json!("2026-05-06T07:08:09-00:00"),
            json!("2026-05-06T07:08:09+0200"),
            json!("2026-05-06T07:08:09+15:00"),
            json!("0001-01-01T00:00:00+02:00"),
            json!(1_778_051_289),
        ] {
            assert!(moment(&other).is_none(), "{other}");
        }
    }

    #[test]
    fn numbers_and_flags() {
        assert_eq!(whole(-5, 5)(&json!(-5)), Some(-5));
        for other in [json!(6), json!(1.0), json!("1"), json!(true)] {
            assert!(whole(-5, 5)(&other).is_none(), "{other}");
        }
        assert!(flag(&json!(false)) == Some(false) && flag(&json!(0)).is_none() && flag(&json!("true")).is_none());
    }

    #[test]
    fn amounts() {
        let shown = |text: &str| amount(&serde_json::from_str(text).unwrap()).map(|number| number.to_string());
        for (sent, kept) in [
            (r#""1.50""#, "1.50"),
            (r#""-0.10""#, "-0.10"),
            (r#""007""#, "7"),
            (r#""0.0000001""#, "1E-7"),
            ("1.50", "1.5"),
            ("12", "12"),
            ("3.0", "3.0"),
            ("0.1", "0.1"),
            ("1e-7", "1E-7"),
            ("1e3", "1000.0"),
        ] {
            assert_eq!(shown(sent).as_deref(), Some(kept), "{sent}");
        }
        for other in [
            r#""""#,
            r#"" 1""#,
            r#""+1""#,
            r#""1e3""#,
            r#""1_0""#,
            r#""5.""#,
            r#"".5""#,
            r#""-0.0""#,
            "-0.0",
            "true",
            "99999999999999999999",
            r#""NaN""#,
        ] {
            assert_eq!(shown(other), None, "{other}");
        }
    }

    #[test]
    fn amounts_of_a_column() {
        let shown = |text: &str| decimal(5, 2)(&json!(text)).map(|number| number.to_string());
        for (sent, kept) in
            [("1.125", "1.13"), ("-1.125", "-1.13"), ("999.99", "999.99"), ("1", "1"), ("0.001", "0.00")]
        {
            assert_eq!(shown(sent).as_deref(), Some(kept), "{sent}");
        }
        for other in ["1000", "999.995", "-1000.00", "-0.001"] {
            assert_eq!(shown(other), None, "{other}");
        }
    }
}
