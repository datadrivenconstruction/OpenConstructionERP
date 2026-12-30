//! The texts Python writes in the reader's language: the locale files and the message bundles.

use std::sync::Arc;

use serde_json::{Map, Value};

use crate::{Stop, permissions::Export, registry::Registries};

/// The locale files, `app/core/i18n.py`.
const LOCALES: &str = "locales";

/// One language of one bundle, with its keys flat and sorted.
struct Language {
    /// Every key followed by its text.
    all: String,
    /// Where a key starts, where its text starts and ends. A list has no text.
    at: Vec<(u32, u32, Option<u32>)>,
}

fn flat<'a>(map: &'a Map<String, Value>, prefix: &str, out: &mut Vec<(String, Option<&'a str>)>) {
    for (name, value) in map {
        let key = if prefix.is_empty() { name.clone() } else { format!("{prefix}.{name}") };
        match value {
            Value::Object(inner) => flat(inner, &key, out),
            value => out.push((key, value.as_str())),
        }
    }
}

impl Language {
    fn read(data: &[u8]) -> Option<(Self, usize)> {
        let file: Map<String, Value> = serde_json::from_slice(data).ok()?;
        let mut entries = Vec::new();
        flat(&file, "", &mut entries);
        // Of two equal keys the later one counts, as in Python.
        entries.reverse();
        entries.sort_by(|a, b| a.0.cmp(&b.0));
        entries.dedup_by(|later, first| later.0 == first.0);
        let size = entries.iter().map(|(key, text)| key.len() + text.map_or(0, str::len)).sum();
        let mut all = String::with_capacity(size);
        let mut at = Vec::with_capacity(entries.len());
        let place = |all: &String| u32::try_from(all.len()).ok();
        for (key, text) in &entries {
            let start = place(&all)?;
            all.push_str(key);
            let middle = place(&all)?;
            all.push_str(text.unwrap_or_default());
            at.push((start, middle, if text.is_some() { Some(place(&all)?) } else { None }));
        }
        let size = all.capacity() + at.capacity() * size_of::<(u32, u32, Option<u32>)>();
        Some((Self { all, at }, size))
    }

    fn get(&self, key: &str) -> Result<Option<&str>, Stop> {
        let part = |from: u32, to: u32| &self.all[from as usize..to as usize];
        let Ok(found) = self.at.binary_search_by(|(start, middle, _)| part(*start, *middle).cmp(key)) else {
            return Ok(None);
        };
        let (_, middle, end) = self.at[found];
        end.map(|end| Some(part(middle, end))).ok_or(Stop::Forward("a text that is a list"))
    }
}

/// One bundle for one reader. A text that a language lacks reads in English.
pub struct Texts {
    own: Option<Arc<Language>>,
    english: Arc<Language>,
    locales: bool,
}

impl Texts {
    /// `bundle` is the directory of the files: `locales`, `core/validation/messages`, or
    /// `modules/<name>/messages`. `language` is a code of [`crate::language::SUPPORTED`].
    pub fn open(registries: &Registries, running: &Export, bundle: &str, language: &str) -> Result<Self, Stop> {
        let read = |language: &str| registries.load(running, format!("{bundle}/{language}.json"), Language::read);
        let english = read("en")?.ok_or(Stop::Forward("a bundle without English texts"))?;
        let own = if language == "en" { None } else { read(language)? };
        Ok(Self { own, english, locales: bundle == LOCALES })
    }

    /// The text as it is stored, if there is one: `i18n.lookup` in Python.
    pub fn find(&self, key: &str) -> Result<Option<&str>, Stop> {
        if let Some(own) = &self.own
            && let Some(text) = own.get(key)?
        {
            return Ok(Some(text));
        }
        self.english.get(key)
    }

    /// Whether the English texts have the key: `is_key_present` in Python.
    pub fn has(&self, key: &str) -> Result<bool, Stop> {
        Ok(self.english.get(key)?.is_some())
    }

    /// The text with its `{name}` marks filled: `i18n.t` for the locale files, `translate` of the
    /// bundle for the others. The values are as Python's `str()` writes them.
    pub fn say(&self, key: &str, values: &[(&str, &str)]) -> Result<String, Stop> {
        let mut text = self.find(key)?;
        if self.locales && text == Some("") {
            text = self.english.get(key)?.filter(|text| !text.is_empty());
        }
        match text {
            Some(text) => fill(text, values),
            None if self.locales => Ok(key.to_owned()),
            None => Ok(missing(key, values)),
        }
    }
}

/// `text.format(**values)`. Without values, or when one is missing, the text stays as it is.
pub fn fill(text: &str, values: &[(&str, &str)]) -> Result<String, Stop> {
    const ODD: Stop = Stop::Forward("a text with other marks than {name}");
    if values.is_empty() {
        return Ok(text.to_owned());
    }
    let mut filled = String::with_capacity(text.len() + 32);
    let mut lacks = false;
    let mut rest = text;
    while let Some(at) = rest.find(['{', '}']) {
        filled.push_str(&rest[..at]);
        rest = &rest[at..];
        if let Some(after) = rest.strip_prefix("{{").or_else(|| rest.strip_prefix("}}")) {
            filled.push_str(&rest[..1]);
            rest = after;
            continue;
        }
        let (name, after) = rest.strip_prefix('{').and_then(|mark| mark.split_once('}')).ok_or(ODD)?;
        let plain = name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
        if !plain || name.is_empty() || name.as_bytes()[0].is_ascii_digit() {
            return Err(ODD);
        }
        match values.iter().find(|(known, _)| *known == name) {
            Some((_, value)) => filled.push_str(value),
            None => lacks = true,
        }
        rest = after;
    }
    filled.push_str(rest);
    Ok(if lacks { text.to_owned() } else { filled })
}

/// What a bundle says for a key it does not know: `_render_missing` in Python.
fn missing(key: &str, values: &[(&str, &str)]) -> String {
    const STATES: [&str; 9] = ["fail", "pass", "warn", "warning", "info", "error", "ok", "message", "suggestion"];
    let parts: Vec<&str> = key.split(['/', '.']).filter(|part| !part.is_empty()).collect();
    let label = match parts.as_slice() {
        [.., before, last] if STATES.contains(&last.to_lowercase().as_str()) => before,
        [.., last] => last,
        [] => "",
    };
    let words = label.replace(['_', '-'], " ");
    let words = crate::text::py_strip(&words);
    let mut letters = words.chars();
    let said = letters
        .next()
        .map_or_else(|| "Validation issue".to_owned(), |first| first.to_uppercase().chain(letters).collect::<String>());
    if values.is_empty() {
        return said;
    }
    let mut values = values.to_vec();
    values.sort_unstable();
    let values: Vec<String> = values.iter().map(|(name, value)| format!("{name}={value}")).collect();
    format!("{said} ({})", values.join(", "))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;
    use crate::registry::tests::{Files, running};

    fn texts(bundle: &str, language: &str) -> Texts {
        let english = json!({"a": {"b": "B {n}", "c": "C", "gone": "G"}, "list": [1], "empty": ""});
        let own = json!({"a": {"b": "Bé {n}", "c": ""}, "a.b": "later {n}"});
        let files = [("en", english), ("fr", own)].map(|(code, texts)| (format!("{bundle}/{code}.json"), texts));
        let files: Vec<_> = files.iter().map(|(name, texts)| (name.as_str(), texts.clone())).collect();
        let files = Files::new(&files);
        Texts::open(&files.registries(), &running("one", &["locales", "modules/m"]), bundle, language).unwrap()
    }

    #[test]
    fn reads_in_the_language_then_in_english() {
        let french = texts("modules/m/messages", "fr");
        assert_eq!(french.say("a.b", &[("n", "5")]).unwrap(), "later 5");
        assert_eq!(french.say("a.gone", &[]).unwrap(), "G");
        assert_eq!(french.say("a.c", &[]).unwrap(), "");
        assert_eq!(french.find("a").unwrap(), None);
        assert!(french.has("a.gone").unwrap() && !french.has("a.x").unwrap());
        assert!(french.say("list", &[]).is_err());
        assert_eq!(texts("modules/m/messages", "de").say("a.b", &[]).unwrap(), "B {n}");
    }

    #[test]
    fn locale_files_never_say_nothing() {
        let french = texts("locales", "fr");
        assert_eq!(french.say("a.c", &[]).unwrap(), "C");
        assert_eq!(french.say("empty", &[]).unwrap(), "empty");
        assert_eq!(french.say("no.such.key", &[("n", "5")]).unwrap(), "no.such.key");
    }

    #[test]
    fn fills_like_python() {
        let values = [("a", "ü"), ("n", "{5}")];
        assert_eq!(fill("{a}: {n}.", &values).unwrap(), "ü: {5}.");
        assert_eq!(fill("{{a}} {a}", &values).unwrap(), "{a} ü");
        assert_eq!(fill("{a} {gone}", &values).unwrap(), "{a} {gone}");
        assert_eq!(fill("{a} {{", &[]).unwrap(), "{a} {{");
        for odd in ["{a!r}", "{a:>5}", "{0}", "{}", "a}", "{a", "{a.b}"] {
            assert!(fill(odd, &values).is_err(), "{odd}");
        }
    }

    #[test]
    fn an_unknown_key_reads_as_words() {
        for (key, said) in [
            ("din276.cost_group_required.fail", "Cost group required"),
            ("a.b-c", "B c"),
            ("fail", "Fail"),
            ("a.x/OK", "X"),
            ("a._/OK", "Validation issue"),
            ("", "Validation issue"),
        ] {
            assert_eq!(missing(key, &[]), said, "{key}");
        }
        assert_eq!(missing("a.b", &[("z", "1"), ("c", "2")]), "B (c=2, z=1)");
    }
}
