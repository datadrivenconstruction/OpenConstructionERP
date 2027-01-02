//! Cost codes of the bill that read like the text of a line. Nothing is applied.

use std::{
    collections::{HashMap, hash_map::Entry},
    ops::Range,
};

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{stripped, whole},
    stored::failed,
    text::py_strip,
};
use serde::Serialize;

pub(crate) struct Wanted {
    text: String,
    limit: i64,
}

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            text: fields.get("text", stripped(1, 2000))?.required()?,
            limit: fields.get("limit", whole(1, 25))?.or(5)?,
        })
    }
}

#[derive(Serialize)]
struct Suggestion {
    code: String,
    label: String,
    confidence: f64,
}

#[derive(Serialize)]
struct Answer {
    suggestions: Vec<Suggestion>,
    applied: bool,
}

/// `" ".join(text.lower().split())`, where Python also splits at the four separators.
fn normal(text: &str) -> Vec<char> {
    let lower = text.to_lowercase();
    let words: Vec<&str> = lower
        .split(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
        .filter(|word| !word.is_empty())
        .collect();
    words.join(" ").chars().collect()
}

/// `difflib.SequenceMatcher(None, a, b)`.
struct Matcher<'a> {
    a: &'a [char],
    b: &'a [char],
    /// Where each letter stands in `b`, without the letters that are too common in a long text.
    places: HashMap<char, Vec<usize>>,
}

impl<'a> Matcher<'a> {
    fn new(a: &'a [char], b: &'a [char]) -> Self {
        let mut places: HashMap<char, Vec<usize>> = HashMap::new();
        for (at, letter) in b.iter().enumerate() {
            places.entry(*letter).or_default().push(at);
        }
        if b.len() >= 200 {
            let most = b.len() / 100 + 1;
            places.retain(|_, at| at.len() <= most);
        }
        Self { a, b, places }
    }

    /// `find_longest_match`: where it starts in `a` and in `b`, and how long it is.
    fn longest(&self, a: &Range<usize>, b: &Range<usize>) -> (usize, usize, usize) {
        let (mut i, mut j, mut size) = (a.start, b.start, 0);
        let mut lengths: HashMap<usize, usize> = HashMap::new();
        for at in a.clone() {
            let mut grown = HashMap::new();
            for &place in self.places.get(&self.a[at]).map(Vec::as_slice).unwrap_or_default() {
                if place < b.start {
                    continue;
                }
                if place >= b.end {
                    break;
                }
                let length = place.checked_sub(1).and_then(|before| lengths.get(&before)).copied().unwrap_or(0) + 1;
                grown.insert(place, length);
                if length > size {
                    (i, j, size) = (at + 1 - length, place + 1 - length, length);
                }
            }
            lengths = grown;
        }
        // Letters that are too common still lengthen a match.
        while i > a.start && j > b.start && self.a[i - 1] == self.b[j - 1] {
            (i, j, size) = (i - 1, j - 1, size + 1);
        }
        while i + size < a.end && j + size < b.end && self.a[i + size] == self.b[j + size] {
            size += 1;
        }
        (i, j, size)
    }

    fn ratio(&self) -> f64 {
        let (mut open, mut matched) = (vec![(0..self.a.len(), 0..self.b.len())], 0);
        while let Some((a, b)) = open.pop() {
            let (i, j, size) = self.longest(&a, &b);
            if size == 0 {
                continue;
            }
            matched += size;
            if a.start < i && b.start < j {
                open.push((a.start..i, b.start..j));
            }
            if i + size < a.end && j + size < b.end {
                open.push((i + size..a.end, j + size..b.end));
            }
        }
        let letters = self.a.len() + self.b.len();
        if letters == 0 { 1.0 } else { 2.0 * matched as f64 / letters as f64 }
    }
}

/// `round(value, 4)`
fn rounded(value: f64) -> f64 {
    format!("{value:.4}").parse().unwrap_or(value)
}

const CODES: &str = "SELECT p.reference_code, p.ordinal, p.description FROM oe_boq_position p \
     JOIN oe_boq_boq b ON p.boq_id = b.id WHERE b.project_id = $1";

pub(crate) async fn cost_codes(ctx: Ctx, _: Principal, wanted: Wanted, change: Change) -> Result<Written, Stop> {
    let rows: Vec<(Option<String>, Option<String>, Option<String>)> =
        sqlx::query_as(CODES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut labels: HashMap<String, String> = HashMap::new();
    for (reference, ordinal, description) in rows {
        let code = reference.filter(|code| !code.is_empty()).or(ordinal).unwrap_or_default();
        let code = py_strip(&code).to_owned();
        if code.is_empty() {
            continue;
        }
        let label = py_strip(description.as_deref().unwrap_or_default()).to_owned();
        match labels.entry(code) {
            Entry::Vacant(free) => {
                free.insert(label);
            }
            Entry::Occupied(known) if *known.get() == label => {}
            Entry::Occupied(_) => {
                return Err(Stop::Forward("a code with two labels: the one the database tells first counts"));
            }
        }
    }
    let needle = normal(&wanted.text);
    let mut suggestions: Vec<Suggestion> = labels
        .into_iter()
        .map(|(code, label)| {
            let hay = normal(&format!("{code} {label}"));
            let confidence = rounded(Matcher::new(&needle, &hay).ratio());
            Suggestion { code, label, confidence }
        })
        .collect();
    suggestions.sort_by(|a, b| b.confidence.total_cmp(&a.confidence).then_with(|| a.code.cmp(&b.code)));
    suggestions.truncate(usize::try_from(wanted.limit).unwrap_or_default());
    let reply = Reply::json(&Answer { suggestions, applied: false })?;
    Ok(change.done(reply, History::Silent("nothing is written"), Events::Silent("nothing is written")))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ratio(a: &str, b: &str) -> f64 {
        rounded(Matcher::new(&normal(a), &normal(b)).ratio())
    }

    #[test]
    fn as_difflib_does() {
        assert_eq!(ratio("abcd", "bcde"), 0.75);
        assert_eq!(ratio("Concrete  Wall", "03.1 Concrete wall, C30/37"), 0.6667);
        assert_eq!(ratio("x", "abc"), 0.0);
        assert_eq!(ratio("private Thread currentThread", "private volatile Thread currentThread"), 0.8615);
        let long = "wall C30/37 concrete slab formwork formwork wall concrete concrete concrete formwork of the C30/37 steel steel concrete wall of the of the C30/37 C30/37 steel wall steel concrete C30/37 wall concrete steel slab steel C30/37 steel C30/37 wall wall C30/37 C30/37 slab steel";
        assert_eq!(ratio("steel formwork of the slab in concrete wall", long), 0.1401);
        assert_eq!(ratio("Mauerwerk außen", "02 MAUERWERK AUSSEN"), 0.8235);
    }
}
