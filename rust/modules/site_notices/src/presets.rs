//! The forms of a notice per market, from the file Python reads.

use std::sync::OnceLock;

use serde_json::{Map, Value};

type Fields = Map<String, Value>;

const FALLBACK: &str = "ISO";

fn stored() -> &'static Fields {
    static STORED: OnceLock<Fields> = OnceLock::new();
    STORED.get_or_init(|| {
        let text = include_str!("../../../../backend/app/core/country_data/site_notice_presets.json");
        match serde_json::from_str::<Value>(text) {
            Ok(Value::Object(mut file)) => match file.remove("presets") {
                Some(Value::Object(presets)) => presets,
                _ => Fields::new(),
            },
            _ => Fields::new(),
        }
    })
}

/// Lay one preset over another. A key keeps its place when its value changes.
fn overlay(base: &mut Fields, over: &Fields) {
    for (key, value) in over {
        match (base.get_mut(key), value) {
            (Some(Value::Object(under)), Value::Object(fields)) => overlay(under, fields),
            _ => {
                base.insert(key.clone(), value.clone());
            }
        }
    }
}

fn resolved(code: &str) -> Fields {
    let mut chain: Vec<(&str, &Fields)> = Vec::new();
    let mut next = Some(code);
    while let Some(name) = next
        && !chain.iter().any(|(seen, _)| *seen == name)
        && let Some(Value::Object(fields)) = stored().get(name)
    {
        chain.push((name, fields));
        next = fields.get("inherits").and_then(Value::as_str);
    }
    let mut result = Fields::new();
    for (_, fields) in chain.into_iter().rev() {
        let mut fields = fields.clone();
        fields.shift_remove("inherits");
        overlay(&mut result, &fields);
    }
    result.insert("code".to_owned(), Value::from(code));
    result
}

/// Every preset in the order of the file, with what it inherits.
pub(crate) fn all() -> Vec<Fields> {
    stored().keys().map(|code| resolved(code)).collect()
}

/// The preset of a code, or the neutral one.
pub(crate) fn one(code: &str) -> Fields {
    let wanted = oe_core::text::py_strip(code).to_uppercase();
    resolved(if stored().contains_key(&wanted) { &wanted } else { FALLBACK })
}

/// What a remark of this kind of notice cannot do without.
pub(crate) fn required(code: &str, kind: &str) -> Vec<String> {
    let preset = one(code);
    let fields = preset.get("required_fields").and_then(|kinds| kinds.get(kind)).and_then(Value::as_array);
    fields.into_iter().flatten().filter_map(Value::as_str).map(str::to_owned).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_preset_inherits() {
        let kazakhstan = one(" kz ");
        assert_eq!(kazakhstan["code"], "KZ");
        assert!(!kazakhstan.contains_key("inherits"));
        // Two steps up, by way of the preset it copies.
        let neutral = one("nowhere");
        assert_eq!(neutral["code"], "ISO");
        assert!(neutral.keys().all(|key| kazakhstan.contains_key(key)));
        assert_eq!(all().len(), stored().len());
    }

    #[test]
    fn keys_keep_their_place() {
        let fields = |text: &str| serde_json::from_str::<Fields>(text).unwrap();
        let mut base = fields(r#"{"b":{"x":1,"y":2},"a":[1]}"#);
        overlay(&mut base, &fields(r#"{"a":{"z":1},"c":0,"b":{"y":3}}"#));
        assert_eq!(serde_json::to_string(&base).unwrap(), r#"{"b":{"x":1,"y":3},"a":{"z":1},"c":0}"#);
    }
}
