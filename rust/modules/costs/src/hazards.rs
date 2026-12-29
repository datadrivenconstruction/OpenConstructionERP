//! Which hazardous materials a text mentions, by the word list of the Python module.

use std::{collections::BTreeMap, sync::LazyLock};

use serde::Deserialize;

#[derive(Deserialize)]
struct Terms {
    hazards: BTreeMap<String, Vec<String>>,
    /// Phrases that deny the hazard ("asbestos-free").
    exclude: BTreeMap<String, Vec<String>>,
}

static TERMS: LazyLock<Terms> = LazyLock::new(|| {
    let source = include_str!("../../../../backend/app/modules/costs/hazard_terms.json");
    let mut terms: Terms = serde_json::from_str(source).expect("hazard_terms.json has the known form");
    for words in terms.hazards.values_mut().chain(terms.exclude.values_mut()) {
        *words = words.iter().map(|word| fold(word).trim().to_owned()).filter(|word| !word.is_empty()).collect();
        // Longest first, so that no phrase leaves the rest of a longer one behind.
        words.sort_by_key(|word| (std::cmp::Reverse(word.chars().count()), word.clone()));
    }
    terms
});

/// Python's `casefold`, for the letters that can matter to a word of the list.
fn fold(text: &str) -> String {
    let mut folded = String::with_capacity(text.len());
    for letter in text.to_lowercase().chars() {
        match letter {
            'ß' => folded.push_str("ss"),
            'ſ' => folded.push('s'),
            'ς' => folded.push('σ'),
            'ﬀ' => folded.push_str("ff"),
            'ﬁ' => folded.push_str("fi"),
            'ﬂ' => folded.push_str("fl"),
            'ﬃ' => folded.push_str("ffi"),
            'ﬄ' => folded.push_str("ffl"),
            'ﬅ' | 'ﬆ' => folded.push_str("st"),
            other => folded.push(other),
        }
    }
    folded
}

pub fn hazards_in<'a>(texts: impl Iterator<Item = &'a str>) -> Vec<&'static str> {
    let folded: Vec<String> = texts.filter(|text| !text.is_empty()).map(fold).collect();
    let folded = folded.join(" ");
    let mentions = |hazard: &str, words: &[String]| {
        let mut left = folded.clone();
        for phrase in TERMS.exclude.get(hazard).into_iter().flatten() {
            left = left.replace(phrase, " ");
        }
        words.iter().any(|word| left.contains(word))
    };
    TERMS.hazards.iter().filter(|(id, words)| mentions(id, words)).map(|(id, _)| id.as_str()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_and_denies() {
        let of = |text: &str| hazards_in([text].into_iter());
        for named in ["ASBESTOS cement sheet", "Асбестоцементный лист", "石綿板", "asbestos-free, not asbestos"]
        {
            assert_eq!(of(named), ["asbestos"], "{named}");
        }
        for safe in ["", "Betonwand", "Asbestos-Free board"] {
            assert!(of(safe).is_empty(), "{safe}");
        }
        assert_eq!(hazards_in(["wall", "", "plaque d'amiante"].into_iter()), ["asbestos"]);
    }
}
