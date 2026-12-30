//! The checks of the rule set `transmittals`, `validators.py` of the module, for a transmittal that is
//! not being issued. Issuing stays with Python.

use std::collections::BTreeMap;

use oe_core::{Fail, Found, RuleSet};

pub struct Subject {
    pub id: String,
    /// The numbers of its items.
    pub numbers: Vec<i32>,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "transmittals",
    checks: &[
        ("transmittals.unique_item_numbers", unique_item_numbers),
        ("transmittals.item_identifies_document", on_issue),
        ("transmittals.recipient_identified", on_issue),
        ("transmittals.action_needs_deadline", on_issue),
    ],
};

fn unique_item_numbers(transmittal: &Subject) -> Found {
    // Python sorts the numbers as texts.
    let mut counted: BTreeMap<String, usize> = BTreeMap::new();
    for number in &transmittal.numbers {
        *counted.entry(number.to_string()).or_default() += 1;
    }
    let twice: Vec<String> = counted.into_iter().filter(|(_, count)| *count > 1).map(|(number, _)| number).collect();
    if twice.is_empty() {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("unique_item_numbers", &transmittal.id).with("numbers", twice.join(", "))])
}

/// A rule that lets a draft pass.
fn on_issue(_: &Subject) -> Found {
    Ok(Vec::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_two_items_share_a_number() {
        let check =
            |numbers: &[i32]| unique_item_numbers(&Subject { id: "t1".into(), numbers: numbers.to_vec() }).unwrap();
        assert_eq!(check(&[2, 2]), [Fail::new("unique_item_numbers", "t1").with("numbers", "2")]);
        assert_eq!(check(&[2, 10, 1, 10, 2]), [Fail::new("unique_item_numbers", "t1").with("numbers", "10, 2")]);
        assert_eq!(check(&[1, 2]), []);
        assert_eq!(check(&[]), []);
    }
}
