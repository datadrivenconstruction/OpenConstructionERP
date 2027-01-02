//! The expected sheets of a design package against what the CDE holds (`completeness.py`).
//!
//! Matching, strongest first: a pinned container, the full code, the sequence among linked
//! containers, the sequence among containers in scope. A container satisfies one sheet at most.

use std::collections::{HashMap, HashSet};

use serde::Serialize;

/// The status a sheet has to reach where nothing else says.
const DEFAULT_TARGET: &str = "S4";
/// The largest range of codes generated at once.
pub(crate) const MAX_RANGE: i64 = 999;
/// The signature of a package that was never evaluated.
pub(crate) const NO_PLAN: &str = "no_plan|0|0|||";

/// How far a revision has travelled: 0 work in progress, 1-3 shared, 4 published, -1 unknown.
pub(crate) fn rank(code: Option<&str>) -> i8 {
    match code.unwrap_or_default().to_uppercase().as_str() {
        "S0" => 0,
        "S1" | "S2" => 1,
        "S3" => 2,
        "S4" | "S6" | "S7" => 3,
        "A1" | "A2" | "A3" | "A4" | "A5" => 4,
        _ => -1,
    }
}

/// The computed state of a design schedule line from its linked drawings (rule 15). Each drawing is
/// `(cde_state, suitability, has_revision)`.
pub(crate) fn deliverable_state<'a>(
    drawings: impl IntoIterator<Item = (&'a str, Option<&'a str>, bool)>,
    planned: i64,
    target: Option<&str>,
    waived: bool,
) -> &'static str {
    if waived {
        return "waived";
    }
    let live: Vec<_> = drawings.into_iter().filter(|(state, ..)| *state != "archived").collect();
    if !live.iter().any(|(.., revision)| *revision) {
        return "not_started";
    }
    let target = rank(Some(target.filter(|code| !code.is_empty()).unwrap_or(DEFAULT_TARGET)));
    let met = i64::try_from(live.len()).is_ok_and(|count| count >= planned.max(0));
    if met && live.iter().all(|(_, code, _)| rank(*code) >= target) {
        "accepted"
    } else if met && live.iter().all(|(_, code, _)| rank(*code) >= 1) {
        "issued_for_review"
    } else {
        "in_progress"
    }
}

/// A code as compared: trimmed, upper-cased, blanks removed.
pub(crate) fn norm(code: &str) -> String {
    code.chars().filter(|c| !c.is_whitespace()).collect::<String>().to_uppercase()
}

/// A sequence as compared: `011`, `11` and `0011` are the same sheet.
pub(crate) fn seq_key(code: &str) -> String {
    let value = norm(code);
    if !value.is_empty() && value.bytes().all(|byte| byte.is_ascii_digit()) {
        let trimmed = value.trim_start_matches('0');
        return if trimmed.is_empty() { "0".to_owned() } else { trimmed.to_owned() };
    }
    value
}

fn last_segment(code: &str) -> &str {
    code.split(|c: char| c.is_whitespace() || "-_./".contains(c)).rfind(|part| !part.is_empty()).unwrap_or_default()
}

/// `001`..`012`, or `None` for a range that is reversed or too large.
pub(crate) fn code_range(start: i64, end: i64, pad: usize, prefix: &str, suffix: &str) -> Option<Vec<String>> {
    if start < 0 || end < start || end - start + 1 > MAX_RANGE {
        return None;
    }
    Some((start..=end).map(|n| format!("{prefix}{n:0pad$}{suffix}")).collect())
}

/// One expected sheet.
#[derive(Default, Clone)]
pub(crate) struct Expected {
    pub code: String,
    pub id: Option<String>,
    pub title: String,
    pub required_suitability: Option<String>,
    pub due_date: Option<String>,
    pub required: bool,
    pub container_id: Option<String>,
}

/// A CDE container that may hold an expected sheet.
#[derive(Default, Clone)]
pub(crate) struct Candidate {
    pub container_id: String,
    pub code: String,
    pub sequence: Option<String>,
    pub suitability: Option<String>,
    pub cde_state: String,
    pub has_revision: bool,
    pub linked: bool,
    pub revision_date: Option<String>,
    pub revision_id: Option<String>,
    pub title: String,
}

#[derive(Serialize)]
pub(crate) struct Sheet {
    pub code: String,
    pub title: String,
    pub required: bool,
    pub target: String,
    pub due_date: Option<String>,
    /// `ok`, `missing` or `wrong_status`.
    pub state: &'static str,
    pub late: bool,
    pub container_id: Option<String>,
    pub container_code: Option<String>,
    pub suitability: Option<String>,
    pub revision_id: Option<String>,
    pub id: Option<String>,
}

/// The cached form of a verdict: on the deliverable, in events and in lists.
#[derive(Serialize, Clone)]
pub(crate) struct Summary {
    /// `no_plan`, `complete`, `incomplete` or `waived`.
    pub state: &'static str,
    pub derived: bool,
    pub expected: i64,
    pub present: i64,
    pub ok: i64,
    pub missing: Vec<String>,
    pub wrong_status: Vec<String>,
    pub late: Vec<String>,
    pub extras: Vec<String>,
    pub signature: String,
}

pub(crate) struct Verdict {
    pub summary: Summary,
    pub sheets: Vec<Sheet>,
}

/// What a change event is about; `late` moves with the clock and is left out.
fn signed(mut summary: Summary) -> Summary {
    summary.signature = [
        summary.state.to_owned(),
        summary.expected.to_string(),
        summary.present.to_string(),
        summary.missing.join(","),
        summary.wrong_status.join(","),
        summary.extras.join(","),
    ]
    .join("|");
    summary
}

fn blank(state: &'static str) -> Summary {
    signed(Summary {
        state,
        derived: false,
        expected: 0,
        present: 0,
        ok: 0,
        missing: Vec::new(),
        wrong_status: Vec::new(),
        late: Vec::new(),
        extras: Vec::new(),
        signature: String::new(),
    })
}

fn count(items: usize) -> i64 {
    i64::try_from(items).unwrap_or(i64::MAX)
}

fn past(due: Option<&str>, on: Option<&str>) -> bool {
    matches!((due, on), (Some(due), Some(on)) if !due.is_empty() && !on.is_empty() && on > due)
}

fn seq_match(candidate: &Candidate, code: &str) -> bool {
    let wanted = seq_key(code);
    !wanted.is_empty()
        && (seq_key(candidate.sequence.as_deref().unwrap_or_default()) == wanted
            || seq_key(last_segment(&candidate.code)) == wanted)
}

/// What one package is held against.
pub(crate) struct Terms<'a> {
    pub default_target: Option<&'a str>,
    pub today: &'a str,
    /// Stands in for a list where there is none.
    pub planned_count: i64,
    pub waived: bool,
}

/// The verdict of one package.
pub(crate) fn evaluate(expected: &[Expected], candidates: &[Candidate], terms: &Terms) -> Verdict {
    if terms.waived {
        return Verdict { summary: blank("waived"), sheets: Vec::new() };
    }
    let target = terms.default_target.filter(|code| !code.is_empty()).unwrap_or(DEFAULT_TARGET);
    let live: Vec<&Candidate> = candidates.iter().filter(|c| c.cde_state != "archived").collect();
    if expected.is_empty() {
        return Verdict { summary: count_only(&live, terms.planned_count, target), sheets: Vec::new() };
    }
    let by_id: HashMap<&str, &Candidate> = live.iter().map(|c| (c.container_id.as_str(), *c)).collect();
    let mut used: HashSet<&str> = HashSet::new();
    let mut chosen: Vec<Option<&Candidate>> = vec![None; expected.len()];
    for pass in 0..4 {
        for (at, sheet) in expected.iter().enumerate() {
            if chosen[at].is_some() {
                continue;
            }
            let pool: Vec<&Candidate> = match pass {
                0 => sheet.container_id.as_deref().and_then(|id| by_id.get(id).copied()).into_iter().collect(),
                1 => live.iter().copied().filter(|c| norm(&c.code) == norm(&sheet.code)).collect(),
                2 => live.iter().copied().filter(|c| c.linked && seq_match(c, &sheet.code)).collect(),
                _ => live.iter().copied().filter(|c| seq_match(c, &sheet.code)).collect(),
            };
            // The first of the best, as `max` picks it.
            let weight = |c: &Candidate| (c.has_revision, rank(c.suitability.as_deref()), c.linked);
            let mut best: Option<&Candidate> = None;
            for candidate in pool.into_iter().filter(|c| !used.contains(c.container_id.as_str())) {
                if best.is_none_or(|held| weight(candidate) > weight(held)) {
                    best = Some(candidate);
                }
            }
            if let Some(hit) = best {
                chosen[at] = Some(hit);
                used.insert(hit.container_id.as_str());
            }
        }
    }
    let sheets: Vec<Sheet> = expected
        .iter()
        .zip(&chosen)
        .map(|(sheet, chosen)| {
            let held = *chosen;
            let wanted = sheet.required_suitability.as_deref().filter(|code| !code.is_empty()).unwrap_or(target);
            let state = match held {
                Some(c) if c.has_revision && rank(c.suitability.as_deref()) < rank(Some(wanted)) => "wrong_status",
                Some(c) if c.has_revision => "ok",
                _ => "missing",
            };
            let on = if state == "ok" { held.and_then(|c| c.revision_date.as_deref()) } else { Some(terms.today) };
            let title = if sheet.title.is_empty() { held.map_or("", |c| &c.title) } else { &sheet.title };
            Sheet {
                code: sheet.code.clone(),
                title: title.to_owned(),
                required: sheet.required,
                target: wanted.to_owned(),
                due_date: sheet.due_date.clone(),
                state,
                late: past(sheet.due_date.as_deref(), on),
                container_id: held.map(|c| c.container_id.clone()),
                container_code: held.map(|c| c.code.clone()),
                suitability: held.and_then(|c| c.suitability.clone()),
                revision_id: held.and_then(|c| c.revision_id.clone()),
                id: sheet.id.clone(),
            }
        })
        .collect();
    let codes = |state: &str| -> Vec<String> {
        sheets.iter().filter(|s| s.required && s.state == state).map(|s| s.code.clone()).collect()
    };
    let required = count(sheets.iter().filter(|s| s.required).count());
    let ok = count(sheets.iter().filter(|s| s.required && s.state == "ok").count());
    let mut extras: Vec<String> = live
        .iter()
        .filter(|c| c.linked && c.has_revision && !used.contains(c.container_id.as_str()))
        .map(|c| c.code.clone())
        .collect();
    extras.sort();
    let missing = codes("missing");
    let summary = signed(Summary {
        state: if ok == required { "complete" } else { "incomplete" },
        derived: false,
        expected: required,
        present: required - count(missing.len()),
        ok,
        missing,
        wrong_status: codes("wrong_status"),
        late: sheets.iter().filter(|s| s.late).map(|s| s.code.clone()).collect(),
        extras,
        signature: String::new(),
    });
    Verdict { summary, sheets }
}

/// No list: the planned count stands in for it; there are no codes to name.
fn count_only(live: &[&Candidate], planned: i64, target: &str) -> Summary {
    if planned <= 0 {
        return blank("no_plan");
    }
    let linked: Vec<_> = live.iter().filter(|c| c.linked && c.has_revision).collect();
    let ok = count(linked.iter().filter(|c| rank(c.suitability.as_deref()) >= rank(Some(target))).count());
    signed(Summary {
        derived: true,
        expected: planned,
        present: count(linked.len()).min(planned),
        ok: ok.min(planned),
        ..blank(if ok >= planned { "complete" } else { "incomplete" })
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn held(id: &str, code: &str, sequence: Option<&str>) -> Candidate {
        Candidate {
            container_id: id.to_owned(),
            code: code.to_owned(),
            sequence: sequence.map(str::to_owned),
            suitability: Some("S4".to_owned()),
            cde_state: "wip".to_owned(),
            has_revision: true,
            ..Candidate::default()
        }
    }

    fn sheet(code: &str) -> Expected {
        Expected { code: code.to_owned(), required: true, ..Expected::default() }
    }

    fn sheets(codes: &[&str]) -> Vec<Expected> {
        codes.iter().map(|code| sheet(code)).collect()
    }

    fn judged(expected: &[Expected], candidates: &[Candidate], target: &str) -> Verdict {
        let terms = Terms { default_target: Some(target), today: "2026-12-01", planned_count: 0, waived: false };
        evaluate(expected, candidates, &terms)
    }

    #[test]
    fn ten_of_twelve_names_the_two_missing_sheets() {
        let expected: Vec<Expected> = code_range(1, 12, 3, "", "").unwrap().iter().map(|code| sheet(code)).collect();
        let have: Vec<Candidate> = (1..=10)
            .map(|n| Candidate {
                linked: true,
                ..held(&format!("c{n}"), &format!("A-{n:03}"), Some(&format!("{n:03}")))
            })
            .collect();
        let s = judged(&expected, &have, "S4").summary;
        assert_eq!((s.state, s.expected, s.present, s.ok), ("incomplete", 12, 10, 10));
        assert_eq!(s.missing, ["011", "012"]);
    }

    #[test]
    fn matching_and_status() {
        let both = judged(&sheets(&["001", "002"]), &[held("a", "X-1", Some("1")), held("b", "X-2", None)], "S3");
        assert_eq!(both.summary.state, "complete");
        let mut expected = sheets(&["001", "002"]);
        expected[1].required_suitability = Some("A1".to_owned());
        let low = judged(&expected, &[held("a", "X-001", None), held("b", "X-002", None)], "S4").summary;
        assert!(low.missing.is_empty() && low.wrong_status == ["002"] && low.present == 2);
        let have = [held("full", "ARC-001", Some("001")), held("other", "STR-001", Some("001"))];
        let once = judged(&sheets(&["ARC-001", "001"]), &have, "S4");
        let taken: Vec<_> = once.sheets.iter().map(|s| s.container_id.as_deref()).collect();
        assert_eq!(taken, [Some("full"), Some("other")]);
        let pinned = Expected { container_id: Some("odd".to_owned()), ..sheet("007") };
        assert_eq!(judged(&[pinned], &[held("odd", "LEGACY-NAME", None)], "").summary.state, "complete");
        let padded = judged(&sheets(&["0011", "b-2"]), &[held("x", "Q-11", None), held("y", "B-2", None)], "S0");
        assert_eq!(padded.summary.state, "complete");
    }

    #[test]
    fn extras_revisions_lateness_and_optional_sheets() {
        let linked = |id: &str, code: &str| Candidate { linked: true, ..held(id, code, None) };
        let archived = Candidate { cde_state: "archived".to_owned(), ..linked("z", "A-002") };
        let have = [linked("a", "A-001"), linked("b", "A-099"), archived];
        let s = judged(&sheets(&["001", "002"]), &have, "S4").summary;
        assert!(s.extras == ["A-099"] && s.missing == ["002"]);
        let empty = Candidate { has_revision: false, ..held("a", "A-001", None) };
        assert_eq!(judged(&sheets(&["001"]), &[empty], "S0").summary.missing, ["001"]);
        let mut expected = sheets(&["001", "002", "003", "004"]);
        for (sheet, due) in expected.iter_mut().zip(["2026-11-01", "2026-11-01", "2026-11-01", "2027-01-01"]) {
            sheet.due_date = Some(due.to_owned());
        }
        let on = |id, code, date: &str| Candidate { revision_date: Some(date.to_owned()), ..held(id, code, None) };
        let have = [on("a", "A-001", "2026-10-20"), on("b", "A-002", "2026-11-15")];
        assert_eq!(judged(&expected, &have, "S4").summary.late, ["002", "003"]);
        let mut optional = sheets(&["001", "002"]);
        optional[1].required = false;
        let s = judged(&optional, &[held("a", "A-001", None)], "S4").summary;
        assert_eq!((s.state, s.expected), ("complete", 1));
    }

    #[test]
    fn a_planned_count_stands_in_for_a_list() {
        let have = [
            Candidate { linked: true, ..held("a", "A-1", None) },
            Candidate { linked: true, suitability: Some("S1".to_owned()), ..held("b", "A-2", None) },
        ];
        let mut terms = Terms { default_target: Some("S4"), today: "2026-12-01", planned_count: 3, waived: false };
        let s = evaluate(&[], &have, &terms).summary;
        assert_eq!((s.state, s.derived, s.expected, s.present, s.ok), ("incomplete", true, 3, 2, 1));
        terms.planned_count = 0;
        assert_eq!(evaluate(&[], &have, &terms).summary.signature, NO_PLAN);
        terms.waived = true;
        assert_eq!(evaluate(&sheets(&["1"]), &[], &terms).summary.state, "waived");
    }

    #[test]
    fn ranges() {
        assert_eq!(code_range(1, 3, 3, "", "").unwrap(), ["001", "002", "003"]);
        assert_eq!(code_range(101, 102, 0, "A-", "").unwrap(), ["A-101", "A-102"]);
        assert!(code_range(5, 4, 3, "", "").is_none());
        assert!(code_range(1, MAX_RANGE + 1, 3, "", "").is_none());
    }
}
