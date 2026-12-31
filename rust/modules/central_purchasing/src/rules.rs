//! The checks of the rule set `bundle`, `validators.py` of the module.

use std::cmp::Ordering;

use oe_core::{Fail, Found, RuleSet, Stop, num::Num};

use crate::split::budget_check;

pub struct Share {
    pub project: String,
    pub quantity: Option<Num>,
    pub cost_line: bool,
}

pub struct Line {
    pub code: String,
    pub quantity: Num,
    pub shares: Vec<Share>,
}

pub struct Project {
    pub name: String,
    pub has_entity: bool,
    pub net: Option<Num>,
    pub budget: Option<Num>,
}

/// What the rules of a bundle look at. The call-off parts stay with Python.
#[derive(Default)]
pub struct Subject {
    pub currency: String,
    pub entities_exist: bool,
    pub tolerance_pct: Num,
    pub lines: Vec<Line>,
    pub projects: Vec<Project>,
    /// The awarded total and the sum of its shares.
    pub award: Option<(Num, Num)>,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "bundle",
    checks: &[
        ("bundle.project_share_missing", share_missing),
        ("bundle.share_sum_mismatch", sum_mismatch),
        ("bundle.share_cost_line_missing", cost_line_missing),
        ("bundle.entity_missing", entity_missing),
        ("bundle.project_over_budget", over_budget),
        ("bundle.award_split_unreconciled", unreconciled),
        ("bundle.calloff_project_not_in_bundle", no_call_off),
        ("bundle.calloff_over_share", no_call_off),
    ],
};

fn element(kind: &str, name: &str) -> String {
    format!("{kind}:{name}")
}

/// `f"{value.normalize():,f}"`
fn grouped(value: Num) -> String {
    let text = value.abs().to_string();
    let text = if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.') } else { &text };
    let (whole, fraction) = text.split_once('.').map_or((text, ""), |(whole, fraction)| (whole, fraction));
    let mut out = String::from(if value.is_negative() { "-" } else { "" });
    for (at, digit) in whole.chars().enumerate() {
        if at > 0 && (whole.len() - at) % 3 == 0 {
            out.push(',');
        }
        out.push(digit);
    }
    if !fraction.is_empty() {
        out.push('.');
        out.push_str(fraction);
    }
    out
}

fn share_missing(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for line in &subject.lines {
        for share in line.shares.iter().filter(|share| share.quantity.is_none()) {
            let fail = Fail::new("project_share_missing", &element("line", &line.code));
            found.push(fail.with("code", &line.code).with("project", &share.project));
        }
    }
    Ok(found)
}

fn sum_mismatch(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for line in &subject.lines {
        let total = line.shares.iter().filter_map(|share| share.quantity).try_fold(Num::ZERO, Num::plus)?;
        if total.compare(line.quantity)? != Ordering::Equal {
            let fail = Fail::new("share_sum_mismatch", &element("line", &line.code)).with("code", &line.code);
            found.push(fail.with("sum", grouped(total)).with("qty", grouped(line.quantity)));
        }
    }
    Ok(found)
}

fn cost_line_missing(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for line in &subject.lines {
        for share in &line.shares {
            if share.quantity.is_some_and(|quantity| !quantity.is_zero()) && !share.cost_line {
                let fail = Fail::new("share_cost_line_missing", &element("line", &line.code));
                found.push(fail.with("code", &line.code).with("project", &share.project));
            }
        }
    }
    Ok(found)
}

fn entity_missing(subject: &Subject) -> Found {
    let without = subject.projects.iter().filter(|project| subject.entities_exist && !project.has_entity);
    let fail = |project: &Project| {
        Fail::new("entity_missing", &element("project", &project.name)).with("project", &project.name)
    };
    Ok(without.map(fail).collect())
}

fn over_budget(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for project in &subject.projects {
        let Some(net) = project.net else { continue };
        let (over, delta) = budget_check(net, project.budget, subject.tolerance_pct)?;
        if over {
            let budget = project.budget.ok_or(Stop::Forward("over a budget that is not there"))?;
            let fail = Fail::new("project_over_budget", &element("project", &project.name));
            let fail = fail.with("project", &project.name).with_amount("net", net, &subject.currency);
            found.push(fail.with_amount("budget", budget, &subject.currency).with_amount(
                "delta",
                delta,
                &subject.currency,
            ));
        }
    }
    Ok(found)
}

fn unreconciled(subject: &Subject) -> Found {
    let Some((total, shared)) = subject.award else { return Ok(Vec::new()) };
    if total.compare(shared)? == Ordering::Equal {
        return Ok(Vec::new());
    }
    let fail = Fail::new("award_split_unreconciled", "award").with_amount("sum", shared, &subject.currency);
    Ok(vec![fail.with_amount("total", total, &subject.currency)])
}

/// No answer built here holds a call-off.
fn no_call_off(_: &Subject) -> Found {
    Ok(Vec::new())
}

#[cfg(test)]
mod tests {
    use super::{Num, grouped};

    #[test]
    fn quantities_are_grouped_without_zeros_at_the_end() {
        let shown = |text: &str| grouped(Num::read(text).ok().flatten().unwrap_or_default());
        assert_eq!(["1234567.5000", "0.0000", "100.0000", "12"].map(shown), ["1,234,567.5", "0", "100", "12"]);
    }
}
