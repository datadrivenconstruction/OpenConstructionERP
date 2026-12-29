//! The fixed German words of a cost base in the language of the reader, from the word lists of the
//! Python module. The translation stands beside the original, under a name with `_localized`.

use std::{collections::HashMap, sync::LazyLock};

use oe_core::{Ctx, Stop, text::py_strip};
use serde_json::{Map, Value};

const SOURCES: &[(&str, &str)] = &[
    ("de", include_str!("../../../../backend/app/modules/costs/translations/de.json")),
    ("en", include_str!("../../../../backend/app/modules/costs/translations/en.json")),
    ("ro", include_str!("../../../../backend/app/modules/costs/translations/ro.json")),
    ("bg", include_str!("../../../../backend/app/modules/costs/translations/bg.json")),
    ("sv", include_str!("../../../../backend/app/modules/costs/translations/sv.json")),
    ("it", include_str!("../../../../backend/app/modules/costs/translations/it.json")),
    ("nl", include_str!("../../../../backend/app/modules/costs/translations/nl.json")),
    ("pl", include_str!("../../../../backend/app/modules/costs/translations/pl.json")),
    ("cs", include_str!("../../../../backend/app/modules/costs/translations/cs.json")),
    ("hr", include_str!("../../../../backend/app/modules/costs/translations/hr.json")),
    ("tr", include_str!("../../../../backend/app/modules/costs/translations/tr.json")),
    ("id", include_str!("../../../../backend/app/modules/costs/translations/id.json")),
    ("ja", include_str!("../../../../backend/app/modules/costs/translations/ja.json")),
    ("ko", include_str!("../../../../backend/app/modules/costs/translations/ko.json")),
    ("th", include_str!("../../../../backend/app/modules/costs/translations/th.json")),
    ("vi", include_str!("../../../../backend/app/modules/costs/translations/vi.json")),
];

type Words = HashMap<String, String>;

static LISTS: LazyLock<HashMap<&str, Words>> = LazyLock::new(|| {
    let read = |source| serde_json::from_str(source).expect("a word list maps text to text");
    SOURCES.iter().map(|&(language, source)| (language, read(source))).collect()
});

fn first_part(tag: &str) -> String {
    let tag = py_strip(tag).to_lowercase();
    tag.split('-').next().unwrap_or_default().to_owned()
}

/// `?locale=`, then the first known language of the header in the order it is written, then
/// English. The cost bases know fewer languages than the interface.
fn choose(locale: Option<&str>, header: Option<&str>) -> &'static Words {
    let header = header.into_iter().flat_map(|header| header.split(','));
    let tags = header.map(|tag| tag.split(';').next().unwrap_or_default());
    let found = locale.into_iter().chain(tags).find_map(|tag| LISTS.get(first_part(tag).as_str()));
    found.unwrap_or(&LISTS["en"])
}

pub fn of(ctx: &Ctx) -> Result<&'static Words, Stop> {
    let locale = ctx.query("locale");
    if locale.is_some_and(|locale| locale.chars().count() > 10) {
        return Err(Stop::Forward("a language name that is too long"));
    }
    Ok(choose(locale, ctx.accept_language.as_deref()))
}

fn one<'a>(words: &'a Words, word: &'a str) -> &'a str {
    words.get(word).map_or(word, String::as_str)
}

fn each(list: &str, translate: impl Fn(&str) -> String) -> String {
    let parts: Vec<String> = list.split(", ").map(py_strip).filter(|part| !part.is_empty()).map(translate).collect();
    parts.join(", ")
}

/// `"100 Stück, kg"`.
fn units(words: &Words, list: &str) -> String {
    each(list, |unit| one(words, unit).to_owned())
}

/// `"m²=Geonetze, Stück=Geotextilien"`.
fn groups(words: &Words, list: &str) -> String {
    each(list, |part| match part.split_once('=') {
        Some((key, value)) => format!("{}={}", one(words, py_strip(key)), one(words, py_strip(value))),
        None => one(words, part).to_owned(),
    })
}

/// Adds `name` in translation when the record holds it as a text.
fn add(record: &mut Map<String, Value>, name: &str, translate: impl Fn(&str) -> String) {
    let text = record.get(name).and_then(Value::as_str).filter(|text| !text.is_empty());
    if let Some(translated) = text.map(translate) {
        record.insert(format!("{name}_localized"), Value::String(translated));
    }
}

pub fn localize(
    words: &Words,
    classification: &mut Map<String, Value>,
    metadata: &mut Map<String, Value>,
    components: &mut [Map<String, Value>],
) {
    let word = |text: &str| one(words, text).to_owned();
    add(classification, "category", word);
    if let Some(Value::Object(stats)) = metadata.get_mut("variant_stats") {
        add(stats, "unit", |list| units(words, list));
        add(stats, "group", |list| groups(words, list));
    }
    for component in components {
        add(component, "unit", word);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chooses_a_language() {
        let is = |locale, header, language: &str| std::ptr::eq(choose(locale, header), &raw const LISTS[language]);
        assert!(is(None, None, "en"));
        assert!(is(Some("ro-RO"), Some("de"), "ro"));
        assert!(is(Some("fr"), Some("ru, sv-SE;q=0.1, de"), "sv"));
        assert!(is(Some(""), Some("*"), "en"));
    }

    #[test]
    fn knows_the_languages_of_python() {
        let source = include_str!("../../../../backend/app/modules/costs/translations/__init__.py").replace('\r', "");
        let list = source.split_once("SUPPORTED_LOCALES = (\n").unwrap().1.split_once("\n)").unwrap().0;
        let python: Vec<&str> = list.lines().map(|line| line.trim().trim_matches(['"', ','])).collect();
        assert_eq!(python, SOURCES.iter().map(|(language, _)| *language).collect::<Vec<_>>());
    }

    #[test]
    fn translates_lists() {
        let words: Words = [("Stück", "buc"), ("Netze", "Plase")].map(|(a, b)| (a.into(), b.into())).into();
        assert_eq!(units(&words, "Stück, kg, , Stück "), "buc, kg, buc");
        assert_eq!(groups(&words, "m² = Netze, Stück=a=b, Netze"), "m²=Plase, buc=a=b, Plase");
    }
}
