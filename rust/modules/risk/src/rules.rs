//! The rule set `risk`, as `risk/validators.py` has it.

use oe_core::{
    Stop,
    num::Num,
    rules::{Fail, Found, RuleSet},
    text::py_strip,
};

/// The entry as it will be after the write, or as it is stored.
#[derive(Clone)]
pub struct Subject {
    pub id: String,
    pub previous: String,
    pub status: String,
    pub severity: String,
    pub impact: Option<Num>,
    pub response: Option<Num>,
    pub mitigation: String,
    pub has_actions: bool,
    pub owner_name: String,
    pub owner: Option<String>,
    /// Whether the write touches the status or the mitigation.
    pub touches_mitigation: bool,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "risk",
    checks: &[
        ("risk.mitigation_defined", mitigation_defined),
        ("risk.owner_named", owner_named),
        ("risk.response_within_exposure", response_within_exposure),
        ("risk.closed_with_cause", closed_with_cause),
    ],
};

/// A stored amount as the rules read it.
pub fn stated(text: &str) -> Result<Option<Num>, Stop> {
    Num::read(text)
}

fn severe(severity: &str) -> bool {
    ["high", "critical", "major", "catastrophic"].contains(&severity)
}

fn mitigation_defined(risk: &Subject) -> Found {
    let told = !py_strip(&risk.mitigation).is_empty() || risk.has_actions;
    if !risk.touches_mitigation || !["mitigating", "mitigated"].contains(&risk.status.as_str()) || told {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("mitigation_missing", &risk.id).with("status", &risk.status)])
}

fn owner_named(risk: &Subject) -> Found {
    let assessed = ["assessed", "mitigating", "monitoring", "mitigated"].contains(&risk.status.as_str());
    let owned = !py_strip(&risk.owner_name).is_empty() || risk.owner.is_some();
    if !assessed || !severe(&risk.severity) || owned {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("owner_missing", &risk.id)])
}

fn response_within_exposure(risk: &Subject) -> Found {
    let (Some(impact), Some(response)) = (risk.impact, risk.response) else { return Ok(Vec::new()) };
    if !impact.is_positive() || !response.compare(impact)?.is_gt() {
        return Ok(Vec::new());
    }
    let fail = Fail::new("response_exceeds_exposure", &risk.id).with("response", response).with("impact", impact);
    Ok(vec![fail])
}

fn closed_with_cause(risk: &Subject) -> Found {
    let unexamined = ["identified", "assessed", "open"].contains(&risk.previous.as_str());
    if risk.status != "closed" || !unexamined || !severe(&risk.severity) {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("closed_unaddressed", &risk.id).with("level", &risk.severity)])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn risk() -> Subject {
        Subject {
            id: "r".to_owned(),
            previous: "identified".to_owned(),
            status: "mitigating".to_owned(),
            severity: "high".to_owned(),
            impact: Some(Num::new(100, 0)),
            response: Some(Num::new(10001, 2)),
            mitigation: " ".to_owned(),
            has_actions: false,
            owner_name: String::new(),
            owner: None,
            touches_mitigation: true,
        }
    }

    #[test]
    fn the_rules_find_what_python_finds() {
        let bad = risk();
        assert_eq!(mitigation_defined(&bad).unwrap().len(), 1);
        assert_eq!(owner_named(&bad).unwrap().len(), 1);
        assert_eq!(response_within_exposure(&bad).unwrap().len(), 1);
        assert!(closed_with_cause(&bad).unwrap().is_empty());
        assert_eq!(closed_with_cause(&Subject { status: "closed".to_owned(), ..risk() }).unwrap().len(), 1);

        let good = Subject { has_actions: true, owner_name: "Ada".to_owned(), response: Some(Num::ONE), ..risk() };
        assert!(mitigation_defined(&good).unwrap().is_empty());
        assert!(owner_named(&good).unwrap().is_empty());
        assert!(response_within_exposure(&good).unwrap().is_empty());
        assert!(mitigation_defined(&Subject { touches_mitigation: false, ..risk() }).unwrap().is_empty());
    }
}
