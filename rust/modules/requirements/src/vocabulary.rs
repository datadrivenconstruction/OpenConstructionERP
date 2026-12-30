//! The words of the requirements cycle in one language.

use std::sync::LazyLock;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, text::py_strip};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

/// The tables of `lifecycle.py` and `intl.py`, written out; the comparison fails when they drift apart.
static WORDS: LazyLock<Words> =
    LazyLock::new(|| serde_json::from_str(include_str!("vocabulary.json")).expect("valid JSON"));

/// A label by language.
type Labels = Map<String, Value>;

#[derive(Deserialize)]
struct Words {
    default: String,
    terms: Vec<String>,
    vocabularies: Map<String, Value>,
    phases: Vec<Phase>,
    verification_methods: Vec<Word>,
    originator_roles: Vec<Word>,
    priorities: Vec<Word>,
    questions: Vec<String>,
}

#[derive(Deserialize)]
struct Word {
    key: String,
    labels: Labels,
}

#[derive(Deserialize)]
struct Phase {
    key: String,
    labels: Labels,
    systems: Map<String, Value>,
}

#[derive(Serialize)]
struct Term {
    key: &'static str,
    label: &'static str,
}

#[derive(Serialize)]
struct PhaseOption {
    key: &'static str,
    label: &'static str,
    rank: usize,
    systems: &'static Map<String, Value>,
}

#[derive(Serialize)]
struct Vocabulary<'a> {
    vocabulary: &'a str,
    language: &'a str,
    terms: Vec<Term>,
    phases: Vec<PhaseOption>,
    verification_methods: Vec<Term>,
    originator_roles: Vec<Term>,
    priorities: Vec<Term>,
    questions: &'static [String],
}

fn known(labels: &'static Labels, language: &str) -> Option<&'static str> {
    labels.get(language).and_then(Value::as_str).filter(|label| !label.is_empty())
}

/// `es-CL` and `es_CL` are both `es`.
fn base(language: &str) -> String {
    language.split(['-', '_']).next().unwrap_or_default().to_ascii_lowercase()
}

/// The language as it is asked for, then without its region, then English.
fn label(labels: &'static Labels, language: &str) -> &'static str {
    known(labels, language).or_else(|| known(labels, &base(language))).or_else(|| known(labels, "en")).unwrap_or("")
}

fn terms(words: &'static [Word], language: &str) -> Vec<Term> {
    words.iter().map(|word| Term { key: &word.key, label: label(&word.labels, language) }).collect()
}

pub async fn read(ctx: Ctx, _: Principal) -> Outcome {
    let words = &*WORDS;
    let language = ctx.query("lang").unwrap_or("en");
    if !language.is_ascii() {
        return Err(Stop::Forward("a language in another script"));
    }
    let asked = ctx.query("vocabulary").filter(|name| words.vocabularies.contains_key(*name));
    let vocabulary = asked.unwrap_or(&words.default);
    let catalogue = words.vocabularies.get(vocabulary);
    let term = |key: &'static String| {
        let labels = catalogue.and_then(|terms| terms.get(key)).and_then(Value::as_object);
        Term { key: key.as_str(), label: labels.map_or(key.as_str(), |labels| label(labels, language)) }
    };
    Reply::json(&Vocabulary {
        vocabulary,
        language,
        terms: words.terms.iter().map(term).collect(),
        phases: words
            .phases
            .iter()
            .enumerate()
            .map(|(rank, phase)| PhaseOption {
                key: &phase.key,
                label: label(&phase.labels, language),
                rank,
                systems: &phase.systems,
            })
            .collect(),
        verification_methods: terms(&words.verification_methods, language),
        originator_roles: terms(&words.originator_roles, language),
        // The priorities look at the base language only, after a strip.
        priorities: terms(&words.priorities, &base(py_strip(language))),
        questions: &words.questions,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn languages_fall_back() {
        let strategy = &WORDS.phases[0].labels;
        assert_eq!(label(strategy, "de_AT"), label(strategy, "de"));
        assert_eq!(label(strategy, "xx"), label(strategy, "en"));
        assert_ne!(label(strategy, "de"), label(strategy, "en"));
        assert_eq!(WORDS.phases.len(), 11);
    }
}
