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
    fn truth() {
        for empty in [json!(null), json!(false), json!(0), json!(0.0), json!(""), json!([]), json!({})] {
            assert!(!truthy(&empty), "{empty}");
        }
        for full in [json!(true), json!(-1), json!("0"), json!([0]), json!({"a": null})] {
            assert!(truthy(&full), "{full}");
        }
    }
}
