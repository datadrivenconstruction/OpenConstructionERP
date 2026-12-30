//! The sentences that explain a match, in the languages of `cost_match/messages`.

use std::{collections::HashMap, sync::LazyLock};

use oe_core::{Stop, text::py_strip};

type Sentences = HashMap<String, String>;

macro_rules! messages {
    ($($code:literal),* $(,)?) => {
        [$(($code, include_str!(concat!("../../../../backend/app/modules/cost_match/messages/", $code, ".json")))),*]
    };
}

static MESSAGES: LazyLock<HashMap<&str, Sentences>> = LazyLock::new(|| {
    messages![
        "ar", "bg", "bn", "cs", "da", "de", "el", "en", "es", "et", "fa", "fi", "fil", "fr", "he", "hi",
        "hr", "hu", "id", "it", "ja", "kk", "ko", "ky", "nl", "no", "pl", "pt", "ro", "ru", "sv", "th",
        "tr", "uk", "ur", "uz", "vi", "zh",
    ]
    .into_iter()
    .map(|(code, text)| (code, serde_json::from_str(text).unwrap_or_default()))
    .collect()
});

/// One language over English.
pub struct Words {
    wanted: Option<&'static Sentences>,
    english: Option<&'static Sentences>,
}

impl Words {
    /// A regional code falls back to its language, except that nobody who reads traditional Chinese
    /// is given the simplified one.
    pub fn of(locale: &str) -> Result<Self, Stop> {
        if !locale.is_ascii() {
            return Err(Stop::Forward("a language code Python lowers in its own way"));
        }
        let code = py_strip(locale).to_ascii_lowercase().replace('_', "-");
        let mut parts = code.split('-');
        let language = parts.next().unwrap_or_default();
        let rest: Vec<&str> = parts.collect();
        let traditional = language == "zh"
            && (rest.contains(&"hant")
                || !rest.contains(&"hans") && rest.iter().any(|part| matches!(*part, "hk" | "mo" | "tw")));
        let wanted = if traditional { None } else { MESSAGES.get(language) };
        Ok(Self { wanted, english: MESSAGES.get("en") })
    }

    /// Python makes a phrase out of a code that has no sentence.
    pub fn say(&self, prefix: &str, code: &str) -> Result<&'static str, Stop> {
        let key = format!("{prefix}{code}");
        let find = |sentences: Option<&'static Sentences>| sentences.and_then(|sentences| sentences.get(&key));
        find(self.wanted).or_else(|| find(self.english)).map(String::as_str).ok_or(Stop::Forward("an unknown code"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn languages() {
        let say = |locale: &str| Words::of(locale).unwrap().say("match.reason.", "unit_match").unwrap();
        let english = say("en");
        assert!(MESSAGES.values().all(|sentences| sentences.len() == MESSAGES["en"].len()));
        assert_ne!(say("de"), english);
        assert_eq!(say(" DE_at"), say("de"));
        assert_eq!(say("zh-Hans-TW"), say("zh"));
        for locale in ["", "xx", "zh-TW", "zh_Hant"] {
            assert_eq!(say(locale), english, "{locale}");
        }
        assert!(Words::of("de").unwrap().say("match.hint.", "odd").is_err());
    }
}
