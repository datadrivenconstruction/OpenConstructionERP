//! The checks of the rule set `transmittals`, `validators.py` of the module.

use std::collections::BTreeMap;

use oe_core::{Fail, Found, RuleSet};

pub struct Subject {
    pub id: String,
    /// The numbers of its items.
    pub numbers: Vec<i32>,
    /// Only while it is being issued. A draft may be incomplete.
    pub sending: Option<Sending>,
}

pub struct Sending {
    /// The numbers of the items that name neither a document nor a revision nor say what they are.
    pub bare: Vec<i32>,
    /// How many recipients nobody could reach, and how many are asked to act.
    pub unnamed: usize,
    pub asked: usize,
    /// Whether there is a day to answer by.
    pub due: bool,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "transmittals",
    checks: &[
        ("transmittals.unique_item_numbers", unique_item_numbers),
        ("transmittals.item_identifies_document", item_identifies_document),
        ("transmittals.recipient_identified", recipient_identified),
        ("transmittals.action_needs_deadline", action_needs_deadline),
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

fn item_identifies_document(transmittal: &Subject) -> Found {
    let Some(sending) = transmittal.sending.as_ref().filter(|sending| !sending.bare.is_empty()) else {
        return Ok(Vec::new());
    };
    let numbers: Vec<String> = sending.bare.iter().map(i32::to_string).collect();
    Ok(vec![Fail::new("item_identifies_document", &transmittal.id).with("numbers", numbers.join(", "))])
}

fn recipient_identified(transmittal: &Subject) -> Found {
    let Some(sending) = transmittal.sending.as_ref().filter(|sending| sending.unnamed > 0) else {
        return Ok(Vec::new());
    };
    Ok(vec![Fail::new("recipient_identified", &transmittal.id).with("count", sending.unnamed)])
}

fn action_needs_deadline(transmittal: &Subject) -> Found {
    let Some(sending) = transmittal.sending.as_ref().filter(|sending| !sending.due && sending.asked > 0) else {
        return Ok(Vec::new());
    };
    Ok(vec![Fail::new("action_needs_deadline", &transmittal.id).warning().with("count", sending.asked)])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_two_items_share_a_number() {
        let check = |numbers: &[i32]| {
            unique_item_numbers(&Subject { id: "t1".into(), numbers: numbers.to_vec(), sending: None }).unwrap()
        };
        assert_eq!(check(&[2, 2]), [Fail::new("unique_item_numbers", "t1").with("numbers", "2")]);
        assert_eq!(check(&[2, 10, 1, 10, 2]), [Fail::new("unique_item_numbers", "t1").with("numbers", "10, 2")]);
        assert_eq!(check(&[1, 2]), []);
        assert_eq!(check(&[]), []);
    }

    #[test]
    fn what_is_sent_is_complete() {
        let of = |sending: Option<Sending>| Subject { id: "t1".into(), numbers: Vec::new(), sending };
        let bad = of(Some(Sending { bare: vec![3, 1], unnamed: 2, asked: 1, due: false }));
        let bare = Fail::new("item_identifies_document", "t1").with("numbers", "3, 1");
        assert_eq!(item_identifies_document(&bad).unwrap(), [bare]);
        assert_eq!(recipient_identified(&bad).unwrap(), [Fail::new("recipient_identified", "t1").with("count", 2)]);
        let late = Fail::new("action_needs_deadline", "t1").warning().with("count", 1);
        assert_eq!(action_needs_deadline(&bad).unwrap(), [late]);
        for good in [of(None), of(Some(Sending { bare: Vec::new(), unnamed: 0, asked: 2, due: true }))] {
            for check in [item_identifies_document, recipient_identified, action_needs_deadline] {
                assert_eq!(check(&good).unwrap(), []);
            }
        }
    }
}
