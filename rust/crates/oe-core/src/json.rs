//! Stored JSON, read and written as Python does. Fields keep the order they are stored in.

use serde_json::{Map, Value};

use crate::Stop;

/// Whether Python certainly writes the value the way it is written here. It may not for
/// fractions and for whole numbers beyond 64 bits, which are read as fractions.
#[must_use]
pub fn exact(value: &Value) -> bool {
    match value {
        Value::Number(number) => !number.is_f64(),
        Value::Array(items) => items.iter().all(exact),
        Value::Object(fields) => fields.values().all(exact),
        _ => true,
    }
}

/// The record in a JSON column that was selected as `column::text`, if it is [`exact`].
pub fn record(text: &str) -> Result<Map<String, Value>, Stop> {
    match serde_json::from_str(text) {
        Ok(Value::Object(fields)) if fields.values().all(exact) => Ok(fields),
        _ => Err(Stop::Forward("a stored record of another shape")),
    }
}

/// The list in a JSON column that was selected as `column::text`, empty for a stored `null`.
pub fn list(text: &str) -> Result<Vec<Value>, Stop> {
    match serde_json::from_str(text) {
        Ok(Value::Null) => Ok(Vec::new()),
        Ok(Value::Array(items)) if items.iter().all(exact) => Ok(items),
        _ => Err(Stop::Forward("a stored list of another shape")),
    }
}

/// A [`list`] of texts.
pub fn texts(text: &str) -> Result<Vec<String>, Stop> {
    let one = |item| match item {
        Value::String(text) => Ok(text),
        _ => Err(Stop::Forward("a stored list of something else than texts")),
    };
    list(text)?.into_iter().map(one).collect()
}

/// `round(value, 1)` in Python, for shares and durations that Python itself keeps as `float`.
#[must_use]
pub fn one_decimal(value: f64) -> f64 {
    let quarters = value.abs() * 4.0;
    // Only a quarter can lie exactly between two tenths, and Python then takes the even one.
    let text = if quarters < 1e15 && quarters.fract() == 0.0 && quarters % 2.0 == 1.0 {
        let tenth = if quarters % 4.0 == 1.0 { 2 } else { 8 };
        format!("{}{}.{tenth}", if value < 0.0 { "-" } else { "" }, value.abs().trunc())
    } else {
        format!("{value:.1}")
    };
    text.parse().unwrap_or(value)
}

/// `bool(value)` in Python.
#[must_use]
pub fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(value) => *value,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(fields) => !fields.is_empty(),
    }
}

/// The SQL that writes a timestamp column as Python's API does. Give the result another name
/// than the column when the query also orders by it.
#[macro_export]
macro_rules! moment {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            r#" AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), '.000000Z', 'Z')"#
        )
    };
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn records_keep_their_order() {
        let text = r#"{"z":1,"a":{"y":null,"b":[true,"x"]}}"#;
        assert_eq!(serde_json::to_string(&record(text).unwrap()).unwrap(), text);
        for other in ["[]", "null", "5", "{", r#"{"a":[1.5]}"#, r#"{"a":99999999999999999999}"#] {
            assert!(record(other).is_err(), "{other}");
        }
    }

    #[test]
    fn lists() {
        assert_eq!(list("null").unwrap(), Vec::<Value>::new());
        assert_eq!(texts(r#"["b","a"]"#).unwrap(), ["b", "a"]);
        assert!(list("{}").is_err() && list("[1.5]").is_err() && texts("[1]").is_err() && texts("[null]").is_err());
    }

    #[test]
    fn rounds_as_python_does() {
        // 1/16, 3/16 and 5/16 of a hundred, then values whose binary form is just off the middle.
        for (value, rounded) in
            [(6.25, 6.2), (18.75, 18.8), (31.25, 31.2), (0.15, 0.1), (0.35, 0.3), (0.45, 0.5), (200.0 / 3.0, 66.7)]
        {
            assert_eq!((one_decimal(value), one_decimal(-value)), (rounded, -rounded), "{value}");
        }
        assert_eq!((one_decimal(0.0), one_decimal(100.0)), (0.0, 100.0));
    }

    #[test]
    fn truth() {
        for empty in [json!(null), json!(false), json!(0), json!(0.0), json!(""), json!([]), json!({})] {
            assert!(!truthy(&empty), "{empty}");
        }
        for full in [json!(true), json!(-1), json!("0"), json!([0]), json!({"a": null})] {
            assert!(truthy(&full), "{full}");
        }
    }
}
