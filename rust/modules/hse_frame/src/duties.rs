//! The duties the facts of a project and the figures of its catalogue give. `None` means that they
//! do not say.

use oe_core::stored::Record;
use serde_json::{Value, json};

use crate::change::{entries, text, whole};

#[derive(Clone, Copy)]
pub(crate) struct Duties {
    pub advance_notice: Option<bool>,
    pub coordinator: Option<bool>,
    pub plan: Option<bool>,
    pub later_works_file: Option<bool>,
    pub hazardous_work: Option<bool>,
}

fn or(a: Option<bool>, b: Option<bool>) -> Option<bool> {
    match (a, b) {
        (Some(true), _) | (_, Some(true)) => Some(true),
        (Some(false), Some(false)) => Some(false),
        _ => None,
    }
}

fn and(a: Option<bool>, b: Option<bool>) -> Option<bool> {
    match (a, b) {
        (Some(false), _) | (_, Some(false)) => Some(false),
        (Some(true), Some(true)) => Some(true),
        _ => None,
    }
}

impl Duties {
    pub(crate) fn of(frame: &Record, catalogue: &Record) -> Self {
        let empty = Record::new();
        let figures = catalogue.get("thresholds").and_then(Value::as_object).unwrap_or(&empty);
        let greater = |fact, limit| Some(whole(frame, fact)? > whole(figures, limit)?);
        let long = greater("duration_working_days", "advance_notice_min_working_days");
        let big = greater("peak_workers", "advance_notice_min_workers");
        let advance_notice = or(and(long, big), greater("person_days", "advance_notice_person_days"));
        let selected = frame.get("hazardous_work_codes").and_then(Value::as_array).is_some_and(|codes| {
            codes.iter().any(|code| entries(catalogue, "hazardous_works").iter().any(|work| code == text(work, "code")))
        });
        let assessed = frame.get("hazardous_works_assessed") == Some(&Value::Bool(true));
        let hazardous_work = if selected { Some(true) } else { assessed.then_some(false) };
        let coordinator = whole(frame, "employers_count")
            .zip(whole(figures, "coordinator_min_employers"))
            .map(|(count, least)| count >= least);
        let later_works_file = match figures.get("later_works_file_with_coordinator").and_then(Value::as_bool) {
            Some(true) => coordinator,
            Some(false) => Some(false),
            None => None,
        };
        Self { advance_notice, coordinator, plan: or(advance_notice, hazardous_work), later_works_file, hazardous_work }
    }

    /// Whether what is `required_when` this trigger is required. Without one it always is.
    pub(crate) fn get(self, trigger: Option<&str>) -> Option<bool> {
        match trigger {
            None | Some("always") => Some(true),
            Some("multiple_employers") => self.coordinator,
            Some("plan_required") => self.plan,
            Some("advance_notice") => self.advance_notice,
            Some("hazardous_work") => self.hazardous_work,
            Some(_) => None,
        }
    }

    pub(crate) fn shown(self) -> Value {
        json!({
            "advance_notice": self.advance_notice,
            "coordinator": self.coordinator,
            "plan": self.plan,
            "later_works_file": self.later_works_file,
            "hazardous_work": self.hazardous_work,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(value: Value) -> Record {
        crate::change::object(value)
    }

    #[test]
    fn a_missing_fact_or_figure_is_unknown() {
        let catalogue = record(json!({"thresholds": {"advance_notice_person_days": 500}}));
        let duties = Duties::of(&record(json!({"person_days": 400})), &catalogue);
        assert_eq!(duties.advance_notice, None);
        assert_eq!(duties.coordinator, None);
        assert_eq!(duties.later_works_file, None);
        let duties = Duties::of(&record(json!({"person_days": 501})), &catalogue);
        assert_eq!(duties.advance_notice, Some(true));
        assert_eq!(duties.plan, Some(true));
        assert_eq!(duties.get(Some("always")), Some(true));
    }
}
