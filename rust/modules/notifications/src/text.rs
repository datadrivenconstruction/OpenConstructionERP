//! The title and body of a notification in the reader's language.

use std::{borrow::Cow, collections::HashMap, sync::LazyLock};

use oe_core::{Stop, text::py_strip};
use serde::Deserialize;
use serde_json::{Map, Value};

#[derive(Deserialize)]
struct Catalogue {
    /// Language, key, text.
    texts: HashMap<String, HashMap<String, String>>,
    icons: HashMap<String, String>,
}

static CATALOGUE: LazyLock<Option<Catalogue>> =
    LazyLock::new(|| serde_json::from_str(include_str!(concat!(env!("OUT_DIR"), "/catalogue.json"))).ok());

fn catalogue() -> Result<&'static Catalogue, Stop> {
    CATALOGUE.as_ref().ok_or(Stop::Forward("the notification texts cannot be read"))
}

/// Keys that early rows carry for the title and the body alike.
const LEGACY: [&str; 10] = [
    "notifications.rfi.assigned",
    "notifications.rfi.responded",
    "notifications.risk.assigned",
    "notifications.submittal.submitted",
    "notifications.submittal.approved",
    "notifications.submittal.rejected",
    "notifications.submittal.revise_resubmit",
    "notifications.transmittal.issued",
    "notifications.transmittal.acknowledged",
    "notifications.transmittal.responded",
];

/// The current name of a stored key. `part` is `title` or `body`.
pub fn current_key(key: String, part: &str) -> String {
    if LEGACY.contains(&key.as_str()) { format!("{key}.{part}") } else { key }
}

pub fn icon(kind: &str) -> Result<&'static str, Stop> {
    Ok(catalogue()?.icons.get(kind).map_or("info", String::as_str))
}

/// The base language of a locale such as `tr-TR`.
fn language(locale: &str) -> String {
    let locale = py_strip(locale).to_lowercase().replace('_', "-");
    locale.split('-').next().unwrap_or_default().to_owned()
}

/// `str(value)` in Python, where that is certain.
fn shown(value: &Value) -> Result<Cow<'_, str>, Stop> {
    match value {
        Value::Null => Ok("None".into()),
        Value::Bool(true) => Ok("True".into()),
        Value::Bool(false) => Ok("False".into()),
        Value::Number(number) if !number.is_f64() => Ok(number.to_string().into()),
        Value::String(text) => Ok(text.into()),
        _ => Err(Stop::Forward("a notification value of another kind")),
    }
}

/// Fill the `{name}` marks. When a value is missing the text stays as it is, as in Python.
fn fill(text: &str, values: &Map<String, Value>) -> Result<String, Stop> {
    const ODD: Stop = Stop::Forward("a notification text with other marks than {name}");
    if values.is_empty() {
        return Ok(text.to_owned());
    }
    let mut filled = String::with_capacity(text.len() + 32);
    let mut missing = false;
    let mut rest = text;
    while let Some(at) = rest.find(['{', '}']) {
        filled.push_str(&rest[..at]);
        let (name, after) = rest[at..].strip_prefix('{').and_then(|mark| mark.split_once('}')).ok_or(ODD)?;
        let plain = name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
        if !plain || name.is_empty() || name.as_bytes()[0].is_ascii_digit() {
            return Err(ODD);
        }
        match values.get(name) {
            Some(value) => filled.push_str(&shown(value)?),
            None => missing = true,
        }
        rest = after;
    }
    filled.push_str(rest);
    Ok(if missing { text.to_owned() } else { filled })
}

/// The text of `key` in the reader's language, else in English, else the key itself.
pub fn render(key: &str, values: &Map<String, Value>, locale: &str) -> Result<String, Stop> {
    let texts = &catalogue()?.texts;
    let english = texts.get("en").and_then(|texts| texts.get(key));
    let own = texts.get(&language(locale)).and_then(|texts| texts.get(key)).or(english);
    let text = own.map_or_else(|| Ok(key.to_owned()), |text| fill(text, values))?;
    match english {
        // Python falls back to English for a text that came out empty.
        Some(english) if text.is_empty() => fill(english, values),
        _ => Ok(text),
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn values(value: Value) -> Map<String, Value> {
        value.as_object().unwrap().clone()
    }

    #[test]
    fn languages() {
        for (locale, base) in [("tr-TR", "tr"), (" TR_tr ", "tr"), ("de", "de"), ("", ""), ("-x", "")] {
            assert_eq!(language(locale), base);
        }
    }

    #[test]
    fn fills_like_python() {
        let all = values(json!({"a": "ü", "n": 5, "yes": true, "none": null, "list": [1], "half": 0.5}));
        assert_eq!(fill("{a}: {n}, {yes}, {none}.", &all).unwrap(), "ü: 5, True, None.");
        assert_eq!(fill("{a} {gone}", &all).unwrap(), "{a} {gone}");
        assert_eq!(fill("{a} {{", &Map::new()).unwrap(), "{a} {{");
        for odd in ["{list}", "{half}", "{{a}}", "{a!r}", "{a:>5}", "{0}", "{}", "a}", "{a"] {
            assert!(fill(odd, &all).is_err(), "{odd}");
        }
    }

    #[test]
    fn texts_of_the_catalogue() {
        let name = values(json!({"boq_name": "Rohbau"}));
        let key = "notifications.boq.created.body";
        let english = render(key, &name, "en").unwrap();
        assert!(english.contains("'Rohbau'"));
        assert_eq!(render(key, &name, "xx").unwrap(), english);
        let turkish = render(key, &name, "tr-TR").unwrap();
        assert!(turkish.contains("Rohbau") && turkish != english);
        assert_eq!(render("nobody.knows", &name, "de").unwrap(), "nobody.knows");
        assert_eq!(render("", &name, "de").unwrap(), "");
    }

    #[test]
    fn every_text_has_only_plain_marks() {
        let some = values(json!({"nothing": 1}));
        for (language, texts) in &catalogue().unwrap().texts {
            for (key, text) in texts {
                assert_eq!(&fill(text, &some).unwrap(), text, "{language} {key}");
            }
        }
    }

    #[test]
    fn icons_and_old_keys() {
        assert_eq!(icon("task_assigned").unwrap(), "warning");
        assert_eq!(icon("submittal_approved").unwrap(), "success");
        assert_eq!(icon("made_up").unwrap(), "info");
        assert_eq!(current_key("notifications.rfi.assigned".into(), "body"), "notifications.rfi.assigned.body");
        assert_eq!(current_key("notifications.boq.created.title".into(), "title"), "notifications.boq.created.title");
    }
}
