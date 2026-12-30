//! An amount in a sentence: `sentence_amount` of `app/core/currency_registry.py`.

use std::{collections::HashMap, sync::Arc};

use serde::Deserialize;

use crate::{
    Stop,
    num::{Num, Plain},
    permissions::Export,
    registry::{Currencies, Registries},
    text::py_strip_end,
};

const STYLES: &str = "tables/number_styles.json";
const UNKNOWN: Stop = Stop::Forward("a language with numbers of another kind than are written here");

/// `NumberStyle` in Python.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
struct Style {
    group: String,
    decimal: String,
    indian_grouping: bool,
    digits: String,
}

impl Style {
    /// `ANGLO`: numbers as English writes them.
    fn is_english(&self) -> bool {
        (self.group.as_str(), self.decimal.as_str(), self.indian_grouping) == (",", ".", false)
    }

    /// The number with its separators. The last three digits are a group, those before them too, or
    /// pairs in the Indian way.
    fn write(&self, value: Num) -> String {
        let plain = Plain(value.abs()).to_string();
        let (whole, fraction) = plain.split_once('.').unwrap_or((plain.as_str(), ""));
        let size = if self.indian_grouping { 2 } else { 3 };
        let mut text = String::with_capacity(plain.len() * 2);
        for (at, digit) in whole.char_indices() {
            let left = whole.len() - at;
            if at > 0 && left >= 3 && (left - 3) % size == 0 {
                text.push_str(&self.group);
            }
            text.push(digit);
        }
        if !fraction.is_empty() {
            text.push_str(&self.decimal);
            text.push_str(fraction);
        }
        text
    }
}

/// How one language writes amounts.
pub struct Amounts {
    currencies: Arc<Currencies>,
    style: Style,
}

impl Amounts {
    /// `language` is a code of [`crate::language::SUPPORTED`].
    pub fn open(registries: &Registries, running: &Export, language: &str) -> Result<Self, Stop> {
        let currencies = registries.read::<Currencies>(running, Currencies::FILE)?;
        let styles = registries.read::<HashMap<String, Style>>(running, STYLES)?;
        let style = styles.get(language).filter(|style| style.digits == "latn").cloned().ok_or(UNKNOWN)?;
        Ok(Self { currencies, style })
    }

    /// `sentence_amount(value, currency, decimals)`. English rounds a half to the even digit and names
    /// the code as it is given, every other way of writing rounds it up and has the symbol.
    pub fn say(&self, value: Num, currency: &str, decimals: Option<u32>) -> Result<String, Stop> {
        let places = decimals.unwrap_or_else(|| self.currencies.minor_units(currency));
        let english = self.style.is_english();
        let rounded = if english { value.round_even(places)? } else { value.round(places)? };
        // Only English keeps the sign of an amount that rounds to zero.
        let minus = if english { Plain(rounded).to_string().starts_with('-') } else { rounded.is_negative() };
        let unit = if english { currency } else { self.currencies.symbol(currency).unwrap_or(currency) };
        let text = format!("{}{} {unit}", if minus { "-" } else { "" }, self.style.write(rounded));
        Ok(py_strip_end(&text).to_owned())
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use serde_json::Value;

    use super::*;
    use crate::{
        language::SUPPORTED,
        registry::tests::{Files, running},
    };

    /// What Python says, by language. `test_registry_export.py` holds the file equal to Python.
    fn python() -> Value {
        serde_json::from_str(include_str!("sentence_amounts.json")).unwrap()
    }

    pub fn amounts(language: &str) -> Amounts {
        let mut python = python();
        let files = Files::new(&[(Currencies::FILE, python["currencies"].take()), (STYLES, python["styles"].take())]);
        Amounts::open(&files.registries(), &running("one", &["tables"]), language).unwrap()
    }

    #[test]
    fn every_language_writes_an_amount_as_python_does() {
        let python = python();
        let asked: Vec<(String, String, Option<u32>)> = serde_json::from_value(python["asked"].clone()).unwrap();
        for language in SUPPORTED {
            let amounts = amounts(language);
            let said: Vec<String> = serde_json::from_value(python["said"][language].clone()).unwrap();
            assert_eq!(said.len(), asked.len());
            for ((value, currency, decimals), said) in asked.iter().zip(said) {
                let value = Num::read(value).unwrap().unwrap();
                assert_eq!(amounts.say(value, currency, *decimals).unwrap(), said, "{language}");
            }
        }
    }

    #[test]
    fn other_digits_are_left_to_python() {
        let mut python = python();
        python["styles"]["ar"]["digits"] = "arab".into();
        let files = Files::new(&[(Currencies::FILE, python["currencies"].take()), (STYLES, python["styles"].take())]);
        let open = |language: &str| Amounts::open(&files.registries(), &running("one", &["tables"]), language).is_err();
        assert!(open("ar") && open("xx") && !open("de"));
    }
}
