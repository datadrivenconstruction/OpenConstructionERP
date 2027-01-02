//! What a release may carry and who gets it (`release_content_errors`, `distribution_plan`).

use std::collections::HashSet;

use serde::Serialize;

use crate::completeness::rank;

/// One current revision, with what the matrix looks at.
#[derive(Default, Clone)]
pub(crate) struct Revision {
    pub id: String,
    pub suitability: Option<String>,
    pub discipline: Option<String>,
    pub form: Option<String>,
    pub phase: Option<String>,
    pub node: Option<String>,
}

/// A row of the distribution matrix. An empty list matches everything.
#[derive(Default)]
pub(crate) struct Rule {
    pub recipient: String,
    pub disciplines: Vec<String>,
    pub forms: Vec<String>,
    pub phases: Vec<String>,
    pub nodes: Vec<String>,
    pub minimum: Option<String>,
    pub purpose: String,
}

#[derive(Serialize)]
pub(crate) struct Excluded {
    pub revision_id: String,
    pub reason: &'static str,
}

#[derive(Serialize)]
pub(crate) struct Plan {
    pub recipient_key: String,
    pub purpose: String,
    pub revision_ids: Vec<String>,
    pub excluded: Vec<Excluded>,
    pub duplicates: Vec<String>,
}

/// No work in progress; `for_construction` needs published codes. The refusals, in order.
pub(crate) fn content_errors(revisions: &[Revision], purpose: &str) -> Vec<(String, &'static str)> {
    revisions
        .iter()
        .filter_map(|r| {
            let rank = rank(r.suitability.as_deref());
            if rank <= 0 {
                Some((r.id.clone(), "release_contains_wip"))
            } else if purpose == "for_construction" && rank != 4 {
                Some((r.id.clone(), "release_needs_published"))
            } else {
                None
            }
        })
        .collect()
}

fn admits(list: &[String], value: Option<&str>) -> bool {
    list.is_empty() || list.iter().any(|entry| entry == value.unwrap_or_default())
}

fn matches(rule: &Rule, r: &Revision) -> bool {
    admits(&rule.disciplines, r.discipline.as_deref())
        && admits(&rule.forms, r.form.as_deref())
        && admits(&rule.phases, r.phase.as_deref())
        && (rule.nodes.is_empty() || r.node.as_ref().is_some_and(|node| rule.nodes.contains(node)))
}

/// One plan per matching recipient. A revision it already received stays in, and is named.
pub(crate) fn plan(
    rules: &[Rule],
    revisions: &[Revision],
    purpose: &str,
    issued: &HashSet<(String, String)>,
) -> Vec<Plan> {
    let mut plans: Vec<Plan> = Vec::new();
    for rule in rules.iter().filter(|rule| rule.purpose.is_empty() || rule.purpose == purpose) {
        for r in revisions.iter().filter(|r| matches(rule, r)) {
            let at = plans.iter().position(|p| p.recipient_key == rule.recipient).unwrap_or_else(|| {
                plans.push(Plan {
                    recipient_key: rule.recipient.clone(),
                    purpose: purpose.to_owned(),
                    revision_ids: Vec::new(),
                    excluded: Vec::new(),
                    duplicates: Vec::new(),
                });
                plans.len() - 1
            });
            let plan = &mut plans[at];
            let held = plan.revision_ids.contains(&r.id);
            let minimum = rule.minimum.as_deref().filter(|code| !code.is_empty());
            if minimum.is_some_and(|code| rank(r.suitability.as_deref()) < rank(Some(code))) {
                if !held && plan.excluded.iter().all(|e| e.revision_id != r.id) {
                    plan.excluded.push(Excluded { revision_id: r.id.clone(), reason: "below_min_suitability" });
                }
                continue;
            }
            if held {
                continue;
            }
            plan.excluded.retain(|e| e.revision_id != r.id);
            plan.revision_ids.push(r.id.clone());
            if issued.contains(&(rule.recipient.clone(), r.id.clone())) {
                plan.duplicates.push(r.id.clone());
            }
        }
    }
    plans.retain(|p| !p.revision_ids.is_empty() || !p.excluded.is_empty());
    plans
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rev(id: &str, code: &str, discipline: &str) -> Revision {
        Revision {
            id: id.to_owned(),
            suitability: Some(code.to_owned()),
            discipline: Some(discipline.to_owned()),
            form: Some("DR".to_owned()),
            phase: Some("lph5".to_owned()),
            node: None,
        }
    }

    fn rule(recipient: &str, discipline: &[&str]) -> Rule {
        Rule {
            recipient: recipient.to_owned(),
            disciplines: discipline.iter().map(|&d| d.to_owned()).collect(),
            ..Rule::default()
        }
    }

    #[test]
    fn refuses_work_in_progress_and_construction_without_published() {
        let (wip, shared, published) = (rev("w", "S0", "A"), rev("s", "S2", "A"), rev("p", "A1", "A"));
        let all = [wip, shared.clone(), published.clone()];
        assert_eq!(content_errors(&all, "for_information"), [("w".to_owned(), "release_contains_wip")]);
        let two = [shared, published];
        assert_eq!(content_errors(&two, "for_construction"), [("s".to_owned(), "release_needs_published")]);
    }

    #[test]
    fn one_plan_per_recipient_with_exclusions_and_duplicates() {
        let revisions = [rev("a1", "A1", "A"), rev("s2", "S2", "A"), rev("st", "A1", "S")];
        let architects = Rule { minimum: Some("A1".to_owned()), ..rule("list:arch", &["A"]) };
        let rules = [architects, rule("role:owner", &[]), rule("list:arch", &["S"])];
        let issued = HashSet::from([("role:owner".to_owned(), "a1".to_owned())]);
        let plans = plan(&rules, &revisions, "for_review", &issued);
        assert_eq!(plans.len(), 2);
        assert_eq!(plans[0].revision_ids, ["a1", "st"]);
        assert_eq!((plans[0].excluded.len(), plans[0].excluded[0].revision_id.as_str()), (1, "s2"));
        assert_eq!(plans[1].revision_ids, ["a1", "s2", "st"]);
        assert_eq!(plans[1].duplicates, ["a1"]);
        assert!(plan(&[rule("list:mep", &["M"])], &revisions, "for_information", &HashSet::new()).is_empty());
    }

    #[test]
    fn a_rule_purpose_only_narrows() {
        let revisions = [rev("r", "S2", "A")];
        let site = Rule { purpose: "for_construction".to_owned(), ..rule("role:site", &[]) };
        let rules = [site, rule("role:owner", &[])];
        assert_eq!(plan(&rules, &revisions, "for_information", &HashSet::new()).len(), 1);
        let both = plan(&rules, &revisions, "for_construction", &HashSet::new());
        assert!(both.len() == 2 && both.iter().all(|p| p.purpose == "for_construction"));
    }
}
