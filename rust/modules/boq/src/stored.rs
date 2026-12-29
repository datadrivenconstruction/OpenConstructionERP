//! Stored JSON and text, read and written as Python does.

use std::borrow::Cow;

use oe_core::{
    Stop,
    json::truthy,
    num::{Num, float_of, sure},
    stored::alike,
};
use serde::Deserialize;
use serde_json::{Map, Value};

pub type Fields = Map<String, Value>;

const ODD: Stop = Stop::Forward("a stored record of another shape");

fn parse(text: &str) -> Result<Value, Stop> {
    let value = serde_json::from_str(text).map_err(|_| ODD)?;
    if alike(&value) { Ok(value) } else { Err(ODD) }
}

/// A JSON column that has to hold an object.
pub fn object(text: Option<&str>) -> Result<Fields, Stop> {
    match parse(text.ok_or(ODD)?)? {
        Value::Object(fields) => Ok(fields),
        _ => Err(ODD),
    }
}

/// The entries of an object that decide what a line costs. The rest is not kept.
pub fn costing(text: Option<&str>) -> Result<Fields, Stop> {
    #[derive(Deserialize)]
    struct Costing {
        gaeb_provis: Option<Value>,
        resources: Option<Value>,
        currency: Option<Value>,
        position_currency: Option<Value>,
        project_currency: Option<Value>,
        tax_inclusive: Option<Value>,
    }
    let text = text.filter(|text| text.trim_start().starts_with('{')).ok_or(ODD)?;
    let found: Costing = serde_json::from_str(text).map_err(|_| ODD)?;
    let entries = [
        ("gaeb_provis", found.gaeb_provis),
        ("resources", found.resources),
        ("currency", found.currency),
        ("position_currency", found.position_currency),
        ("project_currency", found.project_currency),
        ("tax_inclusive", found.tax_inclusive),
    ];
    Ok(entries.into_iter().filter_map(|(name, value)| Some((name.to_owned(), value?))).collect())
}

/// A JSON column that has to hold a list of texts.
pub fn texts(text: Option<&str>) -> Result<Vec<String>, Stop> {
    serde_json::from_str(text.ok_or(ODD)?).map_err(|_| ODD)
}

/// The value itself when it is a list of objects.
pub fn objects(value: &Value) -> Result<&Value, Stop> {
    let list = value.as_array().is_some_and(|items| items.iter().all(Value::is_object));
    if list && alike(value) { Ok(value) } else { Err(ODD) }
}

/// `str(value)` in Python, where that is certain.
pub fn shown(value: &Value) -> Result<Cow<'_, str>, Stop> {
    match value {
        Value::String(text) => Ok(text.into()),
        Value::Bool(true) => Ok("True".into()),
        Value::Bool(false) => Ok("False".into()),
        Value::Null => Ok("None".into()),
        Value::Number(number) => match number.as_f64().filter(|_| number.is_f64()) {
            Some(value) => Ok(format!("{:?}", sure(value)?).into()),
            None => Ok(number.to_string().into()),
        },
        Value::Array(_) | Value::Object(_) => Err(Stop::Forward("a stored list or record in the place of a text")),
    }
}

/// `str(fields.get(name) or "")`.
pub fn text_of<'a>(fields: &'a Fields, name: &str) -> Result<Cow<'a, str>, Stop> {
    match fields.get(name) {
        Some(value) if truthy(value) => shown(value),
        _ => Ok("".into()),
    }
}

/// The amount in a stored value; what is no number counts as zero.
pub fn amount_of(value: Option<&Value>) -> Result<Num, Stop> {
    match value {
        Some(Value::Number(number)) => match number.as_f64().filter(|_| number.is_f64()) {
            Some(value) => Num::of_float(value),
            None => Ok(Num::read(&number.to_string())?.unwrap_or(Num::ZERO)),
        },
        Some(Value::String(text)) => Ok(Num::read(text)?.unwrap_or(Num::ZERO)),
        _ => Ok(Num::ZERO),
    }
}

/// `float(value)`; what is no finite number counts as zero.
pub fn float_or_zero(value: Option<&Value>) -> Result<f64, Stop> {
    match value {
        Some(Value::Number(number)) => Ok(number.as_f64().unwrap_or_default()),
        Some(Value::String(text)) => Ok(float_of(text)?.unwrap_or_default()),
        Some(Value::Bool(true)) => Ok(1.0),
        _ => Ok(0.0),
    }
}

/// The same for a place where Python also calculates with `NaN` and `Infinity`.
pub fn finite_amount_of(value: Option<&Value>) -> Result<Num, Stop> {
    if let Some(Value::String(text)) = value {
        let text = text.to_lowercase();
        if text.contains("nan") || text.contains("inf") {
            return Err(Stop::Forward("a stored number without an end"));
        }
    }
    amount_of(value)
}

/// `uuid.UUID(str(value))` of a stored reference; `None` when it is no id.
pub fn reference(value: Option<&Value>) -> Result<Option<String>, Stop> {
    let text = match value {
        Some(value) if truthy(value) => shown(value)?,
        _ => return Ok(None),
    };
    let bare = text.replace("urn:", "").replace("uuid:", "");
    let bare: String = bare.trim_matches(['{', '}']).chars().filter(|c| *c != '-').collect();
    if bare.chars().count() != 32 {
        return Ok(None);
    }
    if !bare.bytes().all(|b| b.is_ascii_hexdigit()) {
        // Python reads some other spellings of a number here, too.
        let odd = |c: char| !c.is_ascii() || matches!(c, '_' | '+' | 'x' | 'X') || c.is_whitespace();
        return if bare.contains(odd) { Err(Stop::Forward("an id in another spelling")) } else { Ok(None) };
    }
    let bare = bare.to_ascii_lowercase();
    Ok(Some(format!("{}-{}-{}-{}-{}", &bare[..8], &bare[8..12], &bare[12..16], &bare[16..20], &bare[20..])))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn keeps_fractions_to_the_last_digit() {
        let text = r#"{"b":0.1234567890123456,"a":[1.0,-3,18446744073709551615],"ü":null}"#;
        assert_eq!(serde_json::to_string(&object(Some(text)).unwrap()).unwrap(), text);
        for odd in ["[]", "null", "{", r#"{"a":1e-7}"#, r#"{"a":[1e16]}"#, r#"{"a":18446744073709551616}"#] {
            assert!(object(Some(odd)).is_err(), "{odd}");
        }
        assert!(object(None).is_err());
        let kept = costing(Some(r#"{"a":1e-7,"currency":"EUR","resources":[1],"tax_inclusive":null}"#)).unwrap();
        assert_eq!(serde_json::to_string(&kept).unwrap(), r#"{"resources":[1],"currency":"EUR"}"#);
        assert!(costing(Some("[]")).is_err() && costing(None).is_err());
        assert!(texts(Some(r#"["a",1]"#)).is_err() && texts(Some("[]")).unwrap().is_empty());
        assert!(objects(&json!([{}])).is_ok() && objects(&json!([1])).is_err() && objects(&json!(null)).is_err());
    }

    #[test]
    fn texts_and_amounts() {
        let fields = json!({"t": "x", "n": 5, "f": 2.50, "yes": true, "zero": 0, "none": null, "list": [1]});
        let fields = fields.as_object().unwrap();
        for (name, text) in
            [("t", "x"), ("n", "5"), ("f", "2.5"), ("yes", "True"), ("zero", ""), ("none", ""), ("-", "")]
        {
            assert_eq!(text_of(fields, name).unwrap(), text, "{name}");
        }
        assert!(text_of(fields, "list").is_err());
        assert_eq!(amount_of(fields.get("f")).unwrap().to_string(), "2.5");
        assert_eq!(amount_of(Some(&json!(" 7.10 "))).unwrap().to_string(), "7.10");
        assert_eq!(amount_of(Some(&json!(true))).unwrap().to_string(), "0");
        assert_eq!(float_or_zero(Some(&json!("1,5"))).unwrap(), 0.0);
        assert_eq!(float_or_zero(Some(&json!(true))).unwrap(), 1.0);
    }

    #[test]
    fn references() {
        let id = "0b9d0c52-6f0b-4b38-8b1e-0d8a3f0d9a11";
        for text in
            [id.to_owned(), id.to_uppercase(), id.replace('-', ""), format!("{{{id}}}"), format!("urn:uuid:{id}")]
        {
            assert_eq!(reference(Some(&json!(text))).unwrap().as_deref(), Some(id), "{text}");
        }
        for value in [json!(null), json!(""), json!("cwicr-1"), json!(5), json!("z".repeat(32))] {
            assert_eq!(reference(Some(&value)).unwrap(), None, "{value}");
        }
        assert!(reference(Some(&json!([1]))).is_err() && reference(Some(&json!("ü".repeat(32)))).is_err());
    }
}
