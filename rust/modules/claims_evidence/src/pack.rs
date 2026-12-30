//! The pack itself: entries once each, in order of time, in sections, under one digest.

use std::collections::HashSet;

use oe_core::text::py_strip;
use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};

const SECTIONS: [&str; 8] =
    ["notices", "correspondence", "rfis", "variations", "approvals", "delay", "timeline", "other"];

/// Looked for in the kind of a record whose module says nothing. The first hit decides.
const KINDS: [(&str, &str); 13] = [
    ("notice", "notices"),
    ("rfi", "rfis"),
    ("variation", "variations"),
    ("change_order", "variations"),
    ("changeorder", "variations"),
    ("approval", "approvals"),
    ("approved", "approvals"),
    ("delay", "delay"),
    ("eot", "delay"),
    ("letter", "correspondence"),
    ("email", "correspondence"),
    ("correspond", "correspondence"),
    ("transmittal", "correspondence"),
];

#[derive(Debug, Clone, Default, Serialize)]
pub struct Entry {
    pub ref_id: String,
    pub source_module: String,
    pub kind: String,
    pub title: String,
    pub occurred_at: String,
    pub actor_id: Option<String>,
    pub summary: String,
}

#[derive(Debug, Serialize)]
struct Section {
    name: &'static str,
    entries: Vec<Entry>,
}

#[derive(Debug, Serialize)]
pub struct Pack<'a> {
    subject_ref: &'a str,
    basis: &'a str,
    entry_count: usize,
    date_from: Option<String>,
    date_to: Option<String>,
    sections: Vec<Section>,
    content_digest: String,
    warnings: [Value; 0],
}

fn section(entry: &Entry) -> &'static str {
    match py_strip(&entry.source_module).to_lowercase().as_str() {
        "notices" | "notice" => "notices",
        "correspondence" | "letters" | "email" | "emails" | "transmittals" => "correspondence",
        "rfis" | "rfi" => "rfis",
        "variations" | "variation" | "changeorders" | "change_orders" => "variations",
        "approvals" | "approval" | "approval_routes" => "approvals",
        "delay" | "delays" | "delay_analysis" | "forensic_delay" => "delay",
        "timeline" | "activity_log" | "activitylog" => "timeline",
        _ => {
            let kind = entry.kind.to_lowercase();
            KINDS.iter().find(|(word, _)| kind.contains(word)).map_or("other", |(_, section)| section)
        }
    }
}

fn digest(entries: &[Entry]) -> String {
    let lines: Vec<String> = entries
        .iter()
        .map(|entry| format!("{}|{}|{}|{}", entry.ref_id, entry.source_module, entry.kind, entry.occurred_at))
        .collect();
    Sha256::digest(lines.join("\n")).iter().map(|byte| format!("{byte:02x}")).collect()
}

impl<'a> Pack<'a> {
    /// Every entry has a moment, and all moments are written alike, so that they sort as texts.
    pub fn new(subject_ref: &'a str, basis: &'a str, mut entries: Vec<Entry>) -> Self {
        let mut seen = HashSet::new();
        entries.retain(|entry| seen.insert((entry.source_module.clone(), entry.ref_id.clone())));
        entries.sort_by(|a, b| {
            (&a.occurred_at, &a.source_module, &a.ref_id).cmp(&(&b.occurred_at, &b.source_module, &b.ref_id))
        });
        let content_digest = digest(&entries);
        let entry_count = entries.len();
        let date_from = entries.first().map(|entry| entry.occurred_at.clone());
        let date_to = entries.last().map(|entry| entry.occurred_at.clone());
        let mut sections: Vec<Section> = SECTIONS.iter().map(|name| Section { name, entries: Vec::new() }).collect();
        for entry in entries {
            let name = section(&entry);
            if let Some(found) = sections.iter_mut().find(|section| section.name == name) {
                found.entries.push(entry);
            }
        }
        sections.retain(|section| !section.entries.is_empty());
        Self { subject_ref, basis, entry_count, date_from, date_to, sections, content_digest, warnings: [] }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(ref_id: &str, module: &str, kind: &str, at: &str) -> Entry {
        let own = str::to_owned;
        Entry {
            ref_id: own(ref_id),
            source_module: own(module),
            kind: own(kind),
            occurred_at: format!("2026-01-01T00:00:{at}+00:00"),
            ..Entry::default()
        }
    }

    #[test]
    fn an_empty_pack() {
        let pack = Pack::new("a", "b", Vec::new());
        assert_eq!(pack.content_digest, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        assert!(pack.sections.is_empty() && pack.date_from.is_none());
    }

    #[test]
    fn once_each_and_in_order_of_time() {
        let pack = Pack::new(
            "a",
            "b",
            vec![
                entry("2", "ncr", "sent_letter", "07.500000"),
                entry("1", " Notice ", "x", "07"),
                entry("3", "ncr", "eot", "06"),
                entry("2", "ncr", "again", "01"),
                entry("0", "ncr", "raised", "07"),
            ],
        );
        let names: Vec<_> = pack.sections.iter().map(|section| section.name).collect();
        assert_eq!(names, ["notices", "correspondence", "delay", "other"]);
        assert_eq!((pack.entry_count, pack.date_from.unwrap().as_str()), (4, "2026-01-01T00:00:06+00:00"));
        assert_eq!(pack.date_to.unwrap(), "2026-01-01T00:00:07.500000+00:00");
    }
}
