//! Stored JSON, read and written as Python does. Fields keep the order they are stored in.

use http::StatusCode;
use serde::Serialize;
use serde_json::{Map, Value};

use crate::{Outcome, Reply, Stop};

/// `a == b` of two values Python has read from JSON: the order of fields does not count, `1`, `1.0`
/// and `true` are the same. SQLAlchemy leaves a JSON column alone when it is given an equal value.
#[must_use]
pub fn equal(a: &Value, b: &Value) -> bool {
    fn number(value: &Value) -> Option<f64> {
        value.as_bool().map(f64::from).or_else(|| value.as_f64())
    }
    match (a, b) {
        (Value::Array(a), Value::Array(b)) => a.len() == b.len() && a.iter().zip(b).all(|(a, b)| equal(a, b)),
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len() && a.iter().all(|(name, a)| b.get(name).is_some_and(|b| equal(a, b)))
        }
        // Whole numbers beyond the reach of a float are compared as they are.
        (Value::Number(a), Value::Number(b)) if !a.is_f64() && !b.is_f64() => a == b,
        _ => a == b || number(a).zip(number(b)).is_some_and(|(a, b)| a == b),
    }
}

impl Reply {
    /// The answer with `written`, wherever it stands in it, in the order it was written in. A `jsonb`
    /// column sorts its keys, while Python answers from memory unless it refreshes the row. Nothing
    /// but the order of keys can change: only a part that is equal to what was written is replaced.
    pub fn ordered_as<T: Serialize>(mut self, written: &T) -> Outcome {
        const UNREAD: Stop = Stop::Forward("the answer could not be put in the written order");
        let written = serde_json::to_value(written).map_err(|_| UNREAD)?;
        if written.is_array() || written.is_object() {
            let mut body: Value = serde_json::from_slice(&self.body).map_err(|_| UNREAD)?;
            order(&mut body, &written);
            self.body = serde_json::to_vec(&body).map_err(|_| UNREAD)?;
        }
        Ok(self)
    }

    /// [`Reply::ordered_as`] for every JSON column of an update, given as column, text and cast.
    pub fn ordered_as_sent(mut self, sent: &[(&str, Option<String>, &str)]) -> Outcome {
        for (_, text, cast) in sent {
            if let Some(text) = text.as_deref().filter(|_| cast.contains("json")) {
                let written: Value = serde_json::from_str(text)
                    .map_err(|_| Stop::Forward("a written value that cannot be read back"))?;
                self = self.ordered_as(&written)?;
            }
        }
        Ok(self)
    }
}

fn order(part: &mut Value, written: &Value) {
    if part == written {
        part.clone_from(written);
        return;
    }
    match part {
        Value::Array(items) => items.iter_mut().for_each(|item| order(item, written)),
        Value::Object(fields) => fields.values_mut().for_each(|field| order(field, written)),
        _ => {}
    }
}

/// An answer written part by part, so that a long list never has to be held beside its text.
/// It starts as an open object.
#[derive(Debug)]
pub struct Writer(Vec<u8>);

impl Default for Writer {
    fn default() -> Self {
        Self(vec![b'{'])
    }
}

impl Writer {
    fn comma(&mut self) {
        if !matches!(self.0.last(), Some(b'{' | b'[')) {
            self.0.push(b',');
        }
    }

    fn value<T: Serialize>(&mut self, value: &T) -> Result<(), Stop> {
        serde_json::to_writer(&mut self.0, value).map_err(|_| Stop::Forward("the answer could not be written as JSON"))
    }

    /// Add the fields of a struct, of which it needs at least one, to the open object.
    pub fn fields<T: Serialize>(&mut self, fields: &T) -> Result<(), Stop> {
        self.comma();
        let start = self.0.len();
        self.value(fields)?;
        self.0.remove(start);
        self.0.pop();
        Ok(())
    }

    /// Open a list as the next field of the open object.
    pub fn open_list(&mut self, name: &str) -> Result<(), Stop> {
        self.comma();
        self.value(&name)?;
        self.0.extend_from_slice(b":[");
        Ok(())
    }

    pub fn close_list(&mut self) {
        self.0.push(b']');
    }

    /// Open an object as the next entry of the open list.
    pub fn open_entry(&mut self) {
        self.comma();
        self.0.push(b'{');
    }

    pub fn close_entry(&mut self) {
        self.0.push(b'}');
    }

    /// Add an entry to the open list.
    pub fn entry<T: Serialize>(&mut self, value: &T) -> Result<(), Stop> {
        self.comma();
        self.value(value)
    }

    /// Add an entry that is JSON already.
    pub fn written(&mut self, json: &[u8]) {
        self.comma();
        self.0.extend_from_slice(json);
    }

    /// Close the object and answer 200 with it.
    pub fn finish(mut self) -> Outcome {
        self.0.push(b'}');
        Ok(Reply { status: StatusCode::OK, body: self.0, typed: true, headers: Vec::new() })
    }
}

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

/// `merge_metadata` of `core/json_merge.py`, `{**stored, **sent}`, as the text of a JSON column.
/// `stored` was selected as `column::text`; a stored `null` counts as empty.
pub fn merged(stored: &str, sent: Map<String, Value>) -> Result<String, Stop> {
    let mut fields = match serde_json::from_str(stored) {
        Ok(Value::Null) => Map::new(),
        _ => record(stored)?,
    };
    fields.extend(sent);
    Ok(dumps(&Value::Object(fields)))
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

/// `json.dumps(value)`, the text Python stores in a JSON column. The value is `stored::alike`.
#[must_use]
pub fn dumps(value: &Value) -> String {
    let mut text = String::new();
    dump(value, &mut text);
    text
}

fn dump(value: &Value, text: &mut String) {
    match value {
        Value::Array(items) => {
            text.push('[');
            for (at, item) in items.iter().enumerate() {
                text.push_str(if at > 0 { ", " } else { "" });
                dump(item, text);
            }
            text.push(']');
        }
        Value::Object(fields) => {
            text.push('{');
            for (at, (name, item)) in fields.iter().enumerate() {
                text.push_str(if at > 0 { ", " } else { "" });
                quote(name, text);
                text.push_str(": ");
                dump(item, text);
            }
            text.push('}');
        }
        Value::String(value) => quote(value, text),
        other => text.push_str(&other.to_string()),
    }
}

/// Python writes everything beyond ASCII as UTF-16 escapes.
fn quote(value: &str, text: &mut String) {
    for char in Value::from(value).to_string().chars() {
        if char.is_ascii() && char != '\u{7f}' {
            text.push(char);
        } else {
            for unit in char.encode_utf16(&mut [0; 2]) {
                text.push_str(&format!("\\u{unit:04x}"));
            }
        }
    }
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

/// The SQL condition on cost items a caller may read: the shared ones, those of its own
/// catalogues, and all for an administrator. Takes the alias of the item and the two binds.
#[macro_export]
macro_rules! visible_costs {
    ($item:literal, $user:literal, $admin:literal) => {
        concat!(
            "(",
            $item,
            ".catalog_id IS NULL OR ",
            $admin,
            " OR ",
            $item,
            ".catalog_id IN (SELECT id FROM oe_costs_catalog WHERE created_by = ",
            $user,
            "))"
        )
    };
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_change_of_metadata_merges_one_level() {
        let sent: Map<String, Value> = serde_json::from_str(r#"{"b": {"d": 1}, "e": 2.0}"#).unwrap();
        let both = merged(r#"{"a": 1, "b": {"c": 0}}"#, sent.clone()).unwrap();
        assert_eq!(both, r#"{"a": 1, "b": {"d": 1}, "e": 2.0}"#);
        assert_eq!(merged("null", sent).unwrap(), r#"{"b": {"d": 1}, "e": 2.0}"#);
        assert!(merged("[1]", Map::new()).is_err());
    }

    #[test]
    fn equal_as_in_python() {
        for (a, b) in [
            (json!({"a": 1, "b": [true]}), json!({"b": [1.0], "a": 1.0})),
            (json!([null, "x", 0.5]), json!([null, "x", 0.5])),
            (json!(0), json!(false)),
        ] {
            assert!(equal(&a, &b), "{a} {b}");
        }
        for (a, b) in [
            (json!({"a": null}), json!({})),
            (json!({"a": null}), json!({"b": null})),
            (json!([1]), json!([1, 2])),
            (json!("1"), json!(1)),
            (json!(null), json!(0)),
            (json!(9_007_199_254_740_993_i64), json!(9_007_199_254_740_992_i64)),
        ] {
            assert!(!equal(&a, &b), "{a} {b}");
        }
    }

    #[test]
    fn written_in_parts() {
        let mut writer = Writer::default();
        writer.fields(&serde_json::json!({"a": 1, "b": {}})).unwrap();
        writer.open_list("rows").unwrap();
        writer.entry(&"x[").unwrap();
        writer.written(b"[2]");
        writer.open_entry();
        writer.open_list("none").unwrap();
        writer.close_list();
        writer.fields(&serde_json::json!({"c": null})).unwrap();
        writer.close_entry();
        writer.close_list();
        writer.fields(&serde_json::json!({"d": [3]})).unwrap();
        let body = String::from_utf8(writer.finish().unwrap().body).unwrap();
        assert_eq!(body, r#"{"a":1,"b":{},"rows":["x[",[2],{"none":[],"c":null}],"d":[3]}"#);
    }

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
    fn stored_as_python_stores_it() {
        let value = json!({"a": [1, 2.5, null, true], "ü": "😀\n\"\u{1}\u{7f}", "e": {}, "l": []});
        let text = r#"{"a": [1, 2.5, null, true], "\u00fc": "\ud83d\ude00\n\"\u0001\u007f", "e": {}, "l": []}"#;
        assert_eq!(dumps(&value), text);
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

#[cfg(test)]
mod ordered {
    use serde_json::json;

    use crate::Reply;

    #[test]
    fn only_the_order_of_what_was_written_changes() {
        let read = json!({"id": "x", "extra": {"a": 2, "zz": [{"b": 1, "aa": 2}]}, "other": {"a": 3, "zz": 1}});
        let written = json!({"zz": [{"aa": 2, "b": 1}], "a": 2});
        let reply = Reply::json(&read).and_then(|reply| reply.ordered_as(&written)).expect("an answer");
        assert_eq!(
            String::from_utf8(reply.body).expect("text"),
            r#"{"id":"x","extra":{"zz":[{"aa":2,"b":1}],"a":2},"other":{"a":3,"zz":1}}"#
        );
    }
}
