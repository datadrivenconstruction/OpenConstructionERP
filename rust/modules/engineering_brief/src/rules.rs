//! `rules.py`: what a brief is checked against, as pure functions.

use std::collections::{HashMap, HashSet};

use oe_core::{Stop, text::py_strip};
use serde::{Deserialize, Serialize};
use time::{Date, Duration};

const ERROR: &str = "error";
const WARNING: &str = "warning";

#[derive(Debug, Deserialize)]
pub struct Category {
    pub code: String,
    #[serde(default = "yes")]
    pub required: bool,
}

#[derive(Debug, Deserialize)]
pub struct Topic {
    pub code: String,
    #[serde(default = "yes")]
    pub required: bool,
    #[serde(default)]
    pub name_key: String,
}

#[derive(Debug, Deserialize)]
pub struct Template {
    pub code: String,
    pub kind: String,
    #[serde(default)]
    pub successor: Option<String>,
    #[serde(default)]
    pub lead_days: i32,
    #[serde(default)]
    pub name_key: String,
    #[serde(default)]
    pub labels: Option<HashMap<String, String>>,
}

#[derive(Debug, Deserialize)]
pub struct Kind {
    pub code: String,
    #[serde(default)]
    pub anchor: bool,
    #[serde(default)]
    pub gate: bool,
}

fn yes() -> bool {
    true
}

/// The parts of a pinned catalogue that the rules and the new rows ask about.
#[derive(Debug, Deserialize)]
pub struct Catalogue {
    pub requirement_categories: Vec<Category>,
    pub concept_topics: Vec<Topic>,
    pub programme_kinds: Vec<Kind>,
    pub milestone_kinds: Vec<Kind>,
    pub milestone_templates: Vec<Template>,
}

impl Catalogue {
    pub fn topic(&self, code: &str) -> Option<&Topic> {
        self.concept_topics.iter().find(|topic| topic.code == code)
    }

    pub fn programme_kind(&self, code: &str) -> Option<&Kind> {
        self.programme_kinds.iter().find(|kind| kind.code == code)
    }

    pub fn milestone_kind(&self, code: &str) -> Option<&Kind> {
        self.milestone_kinds.iter().find(|kind| kind.code == code)
    }

    pub fn anchor_kind(&self) -> Option<&str> {
        self.milestone_kinds.iter().find(|kind| kind.anchor).map(|kind| kind.code.as_str())
    }

    pub fn gate_kind(&self) -> Option<&str> {
        self.milestone_kinds.iter().find(|kind| kind.gate).map(|kind| kind.code.as_str())
    }
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct Finding {
    pub code: &'static str,
    #[serde(rename = "ref")]
    pub about: String,
    pub severity: &'static str,
    pub detail: String,
}

fn error(code: &'static str, about: &str) -> Finding {
    Finding { code, about: about.to_owned(), severity: ERROR, detail: String::new() }
}

fn warning(code: &'static str, about: &str) -> Finding {
    Finding { severity: WARNING, ..error(code, about) }
}

fn detailed(found: Finding, detail: impl Into<String>) -> Finding {
    Finding { detail: detail.into(), ..found }
}

pub struct Requirement {
    pub id: String,
    pub category: String,
    pub priority: String,
    pub verification_method: String,
    pub originator: String,
    pub source_ref: String,
}

pub struct Concept {
    pub id: String,
    pub topic_code: String,
    pub decision: String,
    pub requirement_ids: Vec<String>,
}

pub struct Line {
    pub id: String,
    pub kind_code: String,
    pub unit: String,
    /// A number above zero.
    pub counted: bool,
}

pub struct Milestone {
    pub id: String,
    pub code: String,
    pub kind_code: String,
    pub planned: Option<Date>,
    pub lead_days: i32,
    pub successor: Option<String>,
    pub gate_code: Option<String>,
    pub activity: Option<String>,
}

pub struct Gate {
    pub code: String,
    pub status: String,
    pub target: Option<Date>,
    pub activity: Option<String>,
}

/// Everything a submission is checked against. `gates` stand in plan order, `activities` holds the
/// first day of the schedule activities that exist.
pub struct Inputs {
    pub requirements: Vec<Requirement>,
    pub concepts: Vec<Concept>,
    pub programme: Vec<Line>,
    pub milestones: Vec<Milestone>,
    pub gates: Vec<Gate>,
    pub operation_proof: Option<Date>,
    pub activities: HashMap<String, String>,
}

fn requirement_findings(catalogue: &Catalogue, requirements: &[Requirement], out: &mut Vec<Finding>) {
    if requirements.is_empty() {
        out.push(error("no_requirements", "requirements"));
    }
    let covered: HashSet<&str> = requirements.iter().map(|one| one.category.as_str()).collect();
    for category in &catalogue.requirement_categories {
        if category.required && !covered.contains(category.code.as_str()) {
            out.push(error("category_uncovered", &category.code));
        }
    }
    for one in requirements {
        if !catalogue.requirement_categories.iter().any(|category| category.code == one.category) {
            out.push(detailed(warning("requirement_category_unknown", &one.id), one.category.clone()));
        }
        if one.priority == "must" && one.verification_method.is_empty() {
            out.push(warning("requirement_unverifiable", &one.id));
        }
        if one.originator.is_empty() && one.source_ref.is_empty() {
            out.push(warning("requirement_without_origin", &one.id));
        }
    }
}

fn concept_findings(catalogue: &Catalogue, inputs: &Inputs, out: &mut Vec<Finding>) {
    for item in &inputs.concepts {
        if catalogue.topic(&item.topic_code).is_none() {
            out.push(detailed(error("concept_topic_unknown", &item.id), item.topic_code.clone()));
        }
    }
    for topic in catalogue.concept_topics.iter().filter(|topic| topic.required) {
        let mut items = inputs.concepts.iter().filter(|item| item.topic_code == topic.code).peekable();
        if items.peek().is_none() {
            out.push(error("topic_missing", &topic.code));
        } else if !items.any(|item| !py_strip(&item.decision).is_empty()) {
            out.push(error("topic_undecided", &topic.code));
        }
    }
    let ids: HashSet<&str> = inputs.requirements.iter().map(|one| one.id.as_str()).collect();
    let mut answered: HashSet<&str> = HashSet::new();
    for item in &inputs.concepts {
        for requirement in &item.requirement_ids {
            if ids.contains(requirement.as_str()) {
                answered.insert(requirement);
            } else {
                out.push(detailed(error("concept_requirement_missing", &item.id), requirement.clone()));
            }
        }
    }
    for one in &inputs.requirements {
        if one.priority == "must" && !answered.contains(one.id.as_str()) {
            out.push(warning("requirement_unanswered", &one.id));
        }
    }
}

fn programme_findings(catalogue: &Catalogue, lines: &[Line], out: &mut Vec<Finding>) {
    if lines.is_empty() {
        out.push(error("programme_missing", "programme"));
    }
    for line in lines {
        if catalogue.programme_kind(&line.kind_code).is_none() {
            out.push(detailed(error("programme_kind_unknown", &line.id), line.kind_code.clone()));
        }
        if py_strip(&line.unit).is_empty() {
            out.push(error("programme_unit_missing", &line.id));
        }
        if !line.counted {
            out.push(error("programme_quantity_invalid", &line.id));
        }
    }
}

/// Ids of milestones whose chain of successors comes back on itself.
pub fn cycles(milestones: &[Milestone]) -> HashSet<&str> {
    let next: HashMap<&str, Option<&str>> =
        milestones.iter().map(|one| (one.id.as_str(), one.successor.as_deref())).collect();
    let loops = |start: &str| {
        let mut seen: HashSet<&str> = HashSet::new();
        let mut at = Some(start);
        while let Some((id, following)) = at.and_then(|id| next.get_key_value(id)) {
            if !seen.insert(id) {
                return true;
            }
            at = *following;
        }
        false
    };
    milestones.iter().map(|one| one.id.as_str()).filter(|id| loops(id)).collect()
}

/// A day `days` before another one.
pub fn earlier(day: Date, days: i32) -> Result<Date, Stop> {
    day.checked_sub(Duration::days(days.into())).ok_or(Stop::Forward("a day before the calendar"))
}

fn schedule_findings(catalogue: &Catalogue, inputs: &Inputs, out: &mut Vec<Finding>) -> Result<(), Stop> {
    let milestones = &inputs.milestones;
    let by_id: HashMap<&str, &Milestone> = milestones.iter().map(|one| (one.id.as_str(), one)).collect();
    let (anchor, gate) = (catalogue.anchor_kind(), catalogue.gate_kind());
    let anchors: Vec<&Milestone> = milestones.iter().filter(|one| Some(one.kind_code.as_str()) == anchor).collect();
    if inputs.operation_proof.is_none() {
        out.push(error("operation_proof_missing", "operation_proof_date"));
    }
    if anchors.is_empty() {
        out.push(error("anchor_milestone_missing", "milestones"));
    }
    for one in anchors {
        if let (Some(proof), Some(day)) = (inputs.operation_proof, one.planned)
            && day != proof
        {
            out.push(detailed(error("anchor_date_differs", &one.id), day.to_string()));
        }
    }
    let cyclic = cycles(milestones);
    for one in milestones {
        if catalogue.milestone_kind(&one.kind_code).is_none() {
            out.push(detailed(error("milestone_kind_unknown", &one.id), one.kind_code.clone()));
        }
        if one.planned.is_none() {
            out.push(error("milestone_date_missing", &one.id));
        }
        if cyclic.contains(one.id.as_str()) {
            out.push(error("successor_cycle", &one.id));
            continue;
        }
        let successor = one.successor.as_deref();
        let following = successor.and_then(|id| by_id.get(id));
        let kind = Some(one.kind_code.as_str());
        if successor.is_some() && following.is_none() {
            out.push(error("successor_unknown", &one.id));
        } else if successor.is_none() && kind != anchor && kind != gate {
            out.push(warning("milestone_unchained", &one.id));
        }
        if let (Some(day), Some(then)) = (one.planned, following.and_then(|next| next.planned)) {
            let latest = earlier(then, one.lead_days)?;
            if day > latest {
                out.push(detailed(error("milestone_too_late", &one.id), latest.to_string()));
            }
        }
        if let Some(activity) = &one.activity {
            match inputs.activities.get(activity) {
                None => out.push(warning("activity_missing", &one.id)),
                Some(start) => {
                    if one.planned.is_some_and(|day| day.to_string() != *start) {
                        out.push(detailed(warning("schedule_out_of_sync", &one.id), start.clone()));
                    }
                }
            }
        }
    }
    gate_findings(catalogue, inputs, out);
    Ok(())
}

fn gate_findings(catalogue: &Catalogue, inputs: &Inputs, out: &mut Vec<Finding>) {
    let kind = catalogue.gate_kind();
    let known: HashSet<&str> = inputs.gates.iter().map(|gate| gate.code.as_str()).collect();
    let mut bound: HashMap<&str, Vec<&Milestone>> = HashMap::new();
    for one in &inputs.milestones {
        let code = one.gate_code.as_deref().filter(|code| !code.is_empty());
        let of_gate = Some(one.kind_code.as_str()) == kind;
        if code.is_some() && !of_gate {
            out.push(error("gate_code_on_wrong_kind", &one.id));
        } else if of_gate && code.is_none() {
            out.push(error("gate_milestone_without_gate", &one.id));
        }
        if let Some(code) = code {
            if known.contains(code) {
                bound.entry(code).or_default().push(one);
            } else {
                out.push(detailed(error("gate_unknown", &one.id), code));
            }
        }
    }
    for gate in &inputs.gates {
        let rows = bound.get(gate.code.as_str()).map_or(&[][..], Vec::as_slice);
        let Some(first) = rows.first() else {
            out.push(error("gate_without_milestone", &gate.code));
            continue;
        };
        if rows.len() > 1 {
            out.push(error("gate_milestone_duplicate", &gate.code));
        }
        if let (Some(target), Some(day)) = (gate.target, first.planned)
            && day != target
            && gate.status != "decided"
        {
            out.push(detailed(warning("gate_date_differs", &first.id), target.to_string()));
        }
        if let Some(activity) = &first.activity
            && gate.status != "decided"
            && gate.activity.as_deref().unwrap_or("") != activity
        {
            out.push(detailed(warning("gate_not_bound_to_schedule", &first.id), gate.code.clone()));
        }
    }
    let mut previous: Option<Date> = None;
    for gate in &inputs.gates {
        let Some(first) = bound.get(gate.code.as_str()).and_then(|rows| rows.first()) else { continue };
        let Some(day) = first.planned else { continue };
        if previous.is_some_and(|before| day < before) {
            out.push(error("gates_out_of_order", &first.id));
        }
        previous = Some(day);
    }
}

pub fn findings(catalogue: &Catalogue, inputs: &Inputs) -> Result<Vec<Finding>, Stop> {
    let mut out = Vec::new();
    requirement_findings(catalogue, &inputs.requirements, &mut out);
    concept_findings(catalogue, inputs, &mut out);
    programme_findings(catalogue, &inputs.programme, &mut out);
    schedule_findings(catalogue, inputs, &mut out)?;
    Ok(out)
}

#[derive(Serialize)]
pub struct Move {
    pub id: String,
    pub code: String,
    pub from: Option<String>,
    pub to: String,
    pub changed: bool,
}

/// `backplan`: the dates a plan backwards from the anchor gives, and the milestones no chain reaches.
pub fn backplan(
    milestones: &[Milestone],
    anchor: Option<&str>,
    gate: Option<&str>,
) -> Result<(Vec<Move>, Vec<String>), Stop> {
    let by_id: HashMap<&str, &Milestone> = milestones.iter().map(|one| (one.id.as_str(), one)).collect();
    let fixed = |one: &Milestone| {
        let kind = Some(one.kind_code.as_str());
        kind == anchor || kind == gate || one.gate_code.as_deref().is_some_and(|code| !code.is_empty())
    };
    let cyclic = cycles(milestones);
    let date_of = |start: &str| -> Result<Option<Date>, Stop> {
        // Down the chain to a milestone that keeps its date, then back by the lead times.
        let mut at = by_id[start];
        let mut leads = Vec::new();
        let base = loop {
            if fixed(at) {
                break at.planned;
            }
            let following = at.successor.as_deref().and_then(|id| by_id.get(id));
            match following {
                Some(next) if !cyclic.contains(at.id.as_str()) && leads.len() <= by_id.len() => {
                    leads.push(at.lead_days);
                    at = next;
                }
                _ => break None,
            }
        };
        let Some(mut day) = base else { return Ok(None) };
        for lead in leads.into_iter().rev() {
            day = earlier(day, lead)?;
        }
        Ok(Some(day))
    };
    let (mut changes, mut unreached) = (Vec::new(), Vec::new());
    for one in milestones.iter().filter(|one| !fixed(one)) {
        match date_of(&one.id)? {
            None => unreached.push(one.id.clone()),
            Some(new) => changes.push(Move {
                id: one.id.clone(),
                code: one.code.clone(),
                from: one.planned.map(|day| day.to_string()),
                to: new.to_string(),
                changed: one.planned != Some(new),
            }),
        }
    }
    Ok((changes, unreached))
}

/// The state of the studies of a kind, from `(code, kind, concluded, documented)`.
pub fn study_state(kind: &str, studies: &[(String, String, bool, bool)]) -> (&'static str, String) {
    let rows: Vec<_> = studies.iter().filter(|study| study.1 == kind).collect();
    if rows.is_empty() {
        return ("not_met", "no_study".to_owned());
    }
    let mut open: Vec<&str> = rows.iter().filter(|study| !study.2).map(|study| study.0.as_str()).collect();
    open.sort_unstable();
    if !open.is_empty() {
        return ("not_met", format!("study_open:{}", open.join(",")));
    }
    let mut bare: Vec<&str> = rows.iter().filter(|study| !study.3).map(|study| study.0.as_str()).collect();
    bare.sort_unstable();
    if !bare.is_empty() {
        return ("not_met", format!("study_without_document:{}", bare.join(",")));
    }
    ("met", String::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn milestone(id: &str, kind: &str, successor: Option<&str>, planned: Option<Date>) -> Milestone {
        Milestone {
            id: id.to_owned(),
            code: id.to_owned(),
            kind_code: kind.to_owned(),
            planned,
            lead_days: 10,
            successor: successor.map(str::to_owned),
            gate_code: None,
            activity: None,
        }
    }

    #[test]
    fn a_plan_backwards_from_the_anchor() {
        let proof = Date::from_ordinal_date(2026, 100).ok();
        let rows = [
            milestone("a", "proof", None, proof),
            milestone("b", "step", Some("a"), None),
            milestone("c", "step", Some("b"), None),
            milestone("d", "step", Some("d"), None),
        ];
        let Ok((changes, unreached)) = backplan(&rows, Some("proof"), Some("gate")) else { panic!("no plan") };
        assert_eq!(changes.iter().map(|one| one.to.as_str()).collect::<Vec<_>>(), ["2026-03-31", "2026-03-21"]);
        assert_eq!(unreached, ["d"]);
        assert_eq!(cycles(&rows), HashSet::from(["d"]));
    }

    #[test]
    fn studies_of_a_kind() {
        let study = |code: &str, concluded, documented| (code.to_owned(), "a".to_owned(), concluded, documented);
        assert_eq!(study_state("b", &[]).1, "no_study");
        assert_eq!(study_state("a", &[study("2", false, true), study("1", false, true)]).1, "study_open:1,2");
        assert_eq!(study_state("a", &[study("1", true, false)]).1, "study_without_document:1");
        assert_eq!(study_state("a", &[study("1", true, true)]).0, "met");
    }
}
