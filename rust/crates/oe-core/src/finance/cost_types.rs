//! `app/core/cost_types.py`: the words of a cost type and the spellings that name one.

use std::{collections::HashMap, sync::LazyLock};

use serde_json::{Map, Value};

use crate::text::py_strip;

pub const COST_TYPES: [&str; 5] = ["labor", "material", "equipment", "subcontractor", "other"];

const SYNONYMS: &str = include_str!("../../../../../backend/app/core/country_data/cost_type_synonyms.json");

/// `_ALIASES`: the neutral spellings and those of `cost_type_synonyms.json`.
static ALIASES: LazyLock<HashMap<String, &'static str>> = LazyLock::new(|| {
    const NEUTRAL: [&str; 5] = [
        "labor labour work worker workers crew operator operators",
        "material materials mat",
        "equipment machinery machine machines mechanism mechanisms plant tool tools",
        "subcontractor subcontractors subcontract sub",
        "other electricity misc miscellaneous",
    ];
    let mut found: HashMap<String, &'static str> = HashMap::new();
    for (cost_type, words) in COST_TYPES.into_iter().zip(NEUTRAL) {
        found.extend(words.split(' ').map(|word| (word.to_owned(), cost_type)));
    }
    let languages: Map<String, Value> = serde_json::from_str(SYNONYMS).unwrap_or_default();
    for (_, rows) in languages.iter().filter(|(language, _)| !language.starts_with('_')) {
        for (name, spellings) in rows.as_object().into_iter().flatten() {
            let Some(cost_type) = COST_TYPES.into_iter().find(|known| known == name) else { continue };
            let spellings = spellings.as_array().into_iter().flatten().filter_map(Value::as_str);
            found.extend(spellings.map(|spelling| (py_strip(spelling).to_lowercase(), cost_type)));
        }
    }
    found
});

/// The cost type a spelling names, if it names one.
pub fn cost_type(raw: &str) -> Option<&'static str> {
    ALIASES.get(&py_strip(raw).to_lowercase().replace(['-', ' '], "_")).copied()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_spelling_names_its_cost_type() {
        assert!(serde_json::from_str::<Map<String, Value>>(SYNONYMS).is_ok());
        assert_eq!(cost_type(" Machinery "), Some("equipment"));
        assert_eq!(cost_type("overhead"), None);
    }
}
