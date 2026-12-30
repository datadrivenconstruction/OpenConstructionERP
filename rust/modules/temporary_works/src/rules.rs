//! The checks of the rule set `temporary_works`, `validators.py` of the module.

use oe_core::{Fail, Found, RuleSet, Stop, text::py_strip};
use time::Date;

/// What a write shows its rules: an item or a permit. The rules of the other find nothing.
pub enum Subject {
    Item(Item),
    Permit(Permit),
}

#[derive(Clone)]
pub struct Item {
    /// Empty before the item is stored.
    pub id: String,
    pub status: String,
    pub category: Option<String>,
    pub designer: Option<String>,
    pub checker: Option<String>,
    pub coordinator: Option<String>,
    pub coordinator_id: Option<String>,
    pub load: Option<Date>,
    pub strike: Option<Date>,
    pub due: Option<Date>,
}

#[derive(Clone)]
pub struct Permit {
    pub id: String,
    pub kind: String,
    pub status: String,
    pub issued: Option<Date>,
    pub start: Option<Date>,
    pub end: Option<Date>,
    pub closed: Option<Date>,
    pub design_accepted: bool,
    pub inspection_passed: bool,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "temporary_works",
    checks: &[
        ("temporary_works.independent_check", independent_check),
        ("temporary_works.coordinator_assigned", coordinator_assigned),
        ("temporary_works.dates_in_order", dates_in_order),
        ("temporary_works.permit_validity_window", permit_validity_window),
        ("temporary_works.permit_to_load_prerequisites", permit_to_load_prerequisites),
    ],
};

/// From approval to load onward a coordinator answers for the works.
fn coordinated(status: &str) -> bool {
    matches!(status, "approved_to_load" | "loaded" | "in_use" | "approved_to_strike")
}

fn name(of: Option<&String>) -> &str {
    of.map_or("", |name| py_strip(name))
}

/// Whether the two names are equal after `casefold()`, which is only done here for ASCII.
fn same_name(a: &str, b: &str) -> Result<bool, Stop> {
    if a == b {
        return Ok(true);
    }
    if a.is_ascii() && b.is_ascii() {
        return Ok(a.eq_ignore_ascii_case(b));
    }
    Err(Stop::Forward("names whose case Python folds"))
}

fn independent_check(subject: &Subject) -> Found {
    let Subject::Item(item) = subject else { return Ok(Vec::new()) };
    let Some(category) = item.category.as_deref().filter(|category| matches!(*category, "2" | "3")) else {
        return Ok(Vec::new());
    };
    if item.status != "design_checked" && !coordinated(&item.status) {
        return Ok(Vec::new());
    }
    let checker = name(item.checker.as_ref());
    if checker.is_empty() {
        return Ok(vec![Fail::new("checker_missing", &item.id).with("category", category)]);
    }
    if same_name(checker, name(item.designer.as_ref()))? {
        let shown = item.checker.as_deref().unwrap_or_default();
        return Ok(vec![Fail::new("checker_is_designer", &item.id).with("name", shown)]);
    }
    Ok(Vec::new())
}

fn coordinator_assigned(subject: &Subject) -> Found {
    let Subject::Item(item) = subject else { return Ok(Vec::new()) };
    let nobody = name(item.coordinator.as_ref()).is_empty() && name(item.coordinator_id.as_ref()).is_empty();
    if coordinated(&item.status) && nobody {
        return Ok(vec![Fail::new("coordinator_assigned", &item.id)]);
    }
    Ok(Vec::new())
}

fn dates_in_order(subject: &Subject) -> Found {
    let Subject::Item(item) = subject else { return Ok(Vec::new()) };
    let Some(load) = item.load else { return Ok(Vec::new()) };
    let mut found = Vec::new();
    if let Some(strike) = item.strike.filter(|strike| *strike < load) {
        found.push(Fail::new("strike_before_load", &item.id).with("load", load).with("strike", strike));
    }
    if let Some(due) = item.due.filter(|due| *due > load) {
        found.push(Fail::new("design_due_after_load", &item.id).warning().with("due", due).with("load", load));
    }
    Ok(found)
}

fn permit_validity_window(subject: &Subject) -> Found {
    let Subject::Permit(permit) = subject else { return Ok(Vec::new()) };
    let mut found = Vec::new();
    if let (Some(start), Some(end)) = (permit.start, permit.end)
        && end < start
    {
        found.push(Fail::new("valid_to_before_from", &permit.id).with("start", start).with("end", end));
    }
    if let (Some(issued), Some(closed)) = (permit.issued, permit.closed)
        && closed < issued
    {
        found.push(Fail::new("closed_before_issued", &permit.id).with("issued", issued).with("closed", closed));
    }
    Ok(found)
}

fn permit_to_load_prerequisites(subject: &Subject) -> Found {
    let Subject::Permit(permit) = subject else { return Ok(Vec::new()) };
    if permit.kind != "permit_to_load" || !matches!(permit.status.as_str(), "issued" | "active") {
        return Ok(Vec::new());
    }
    let asked =
        [("design_check_not_accepted", permit.design_accepted), ("inspection_not_passed", permit.inspection_passed)];
    Ok(asked.into_iter().filter(|(_, given)| !given).map(|(key, _)| Fail::new(key, &permit.id)).collect())
}

/// The examples of `test_validators.py`.
#[cfg(test)]
mod tests {
    use oe_core::text::day;

    use super::*;

    fn item(change: impl FnOnce(&mut Item)) -> Subject {
        let mut item = Item {
            id: "i1".into(),
            status: "approved_to_load".into(),
            category: Some("2".into()),
            designer: Some("A. Designer".into()),
            checker: Some("B. Checker".into()),
            coordinator: Some("C. Coordinator".into()),
            coordinator_id: None,
            load: day("2026-05-01"),
            strike: day("2026-06-01"),
            due: day("2026-04-01"),
        };
        change(&mut item);
        Subject::Item(item)
    }

    fn permit(change: impl FnOnce(&mut Permit)) -> Subject {
        let mut permit = Permit {
            id: "p1".into(),
            kind: "permit_to_load".into(),
            status: "issued".into(),
            issued: day("2026-04-28"),
            start: day("2026-05-01"),
            end: day("2026-06-01"),
            closed: None,
            design_accepted: true,
            inspection_passed: true,
        };
        change(&mut permit);
        Subject::Permit(permit)
    }

    /// What every rule of the set finds, in their order.
    fn all(subject: &Subject) -> Vec<Fail> {
        RULES.checks.iter().flat_map(|(_, check)| check(subject).unwrap()).collect()
    }

    #[test]
    fn each_rule_on_an_item_fires() {
        let missing = Fail::new("checker_missing", "i1").with("category", "2");
        assert_eq!(all(&item(|item| item.checker = None)), [missing]);
        let designer = Fail::new("checker_is_designer", "i1").with("name", "a. designer");
        assert_eq!(all(&item(|item| item.checker = Some("a. designer".into()))), [designer]);
        let nobody = Fail::new("coordinator_assigned", "i1");
        assert_eq!(all(&item(|item| item.coordinator = Some(" ".into()))), [nobody]);
        let strike = Fail::new("strike_before_load", "i1").with("load", "2026-05-01").with("strike", "2026-04-15");
        assert_eq!(all(&item(|item| item.strike = day("2026-04-15"))), [strike]);
        let due = Fail::new("design_due_after_load", "i1").warning();
        let due = due.with("due", "2026-05-20").with("load", "2026-05-01");
        assert_eq!(all(&item(|item| item.due = day("2026-05-20"))), [due]);
    }

    #[test]
    fn each_rule_on_a_permit_fires() {
        let window = Fail::new("valid_to_before_from", "p1").with("start", "2026-05-01").with("end", "2026-04-01");
        assert_eq!(all(&permit(|permit| permit.end = day("2026-04-01"))), [window]);
        let closed = Fail::new("closed_before_issued", "p1").with("issued", "2026-04-28").with("closed", "2026-04-01");
        assert_eq!(all(&permit(|permit| permit.closed = day("2026-04-01"))), [closed]);
        let design = Fail::new("design_check_not_accepted", "p1");
        assert_eq!(all(&permit(|permit| permit.design_accepted = false)), [design]);
        let inspection = Fail::new("inspection_not_passed", "p1");
        assert_eq!(all(&permit(|permit| permit.inspection_passed = false)), [inspection]);
    }

    #[test]
    fn a_valid_record_passes() {
        assert_eq!(all(&item(|_| ())), []);
        assert_eq!(all(&permit(|_| ())), []);
    }

    #[test]
    fn an_early_stage_is_not_flagged() {
        let early = item(|item| {
            item.status = "identified".into();
            item.checker = None;
            item.coordinator = None;
            item.load = None;
        });
        assert_eq!(all(&early), []);
        let draft = permit(|permit| {
            permit.status = "draft".into();
            permit.design_accepted = false;
            permit.inspection_passed = false;
        });
        assert_eq!(all(&draft), []);
    }

    #[test]
    fn category_one_needs_no_checker() {
        let simple = item(|item| {
            item.category = Some("1".into());
            item.checker = None;
        });
        assert_eq!(all(&simple), []);
    }

    #[test]
    fn names_beyond_ascii_are_left_to_python() {
        assert!(same_name("Müller", "Müller").unwrap());
        assert!(same_name("MÜLLER", "Müller").is_err());
    }
}
