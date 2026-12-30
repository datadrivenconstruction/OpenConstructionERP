//! The explainable readiness figure of one system, as `commissioning/validators.py` computes it.

use serde::Serialize;

const FORMULA: &str = "functional_passed / (functional_total - functional_na) * 100";

#[derive(Serialize)]
pub(crate) struct Readiness {
    functional_total: i64,
    functional_passed: i64,
    functional_failed: i64,
    functional_pending: i64,
    functional_na: i64,
    applicable: i64,
    open_functional_items: i64,
    open_critical_issues: i64,
    readiness_pct: f64,
    defined: bool,
    can_commission: bool,
    readiness_level: &'static str,
    blocking_reasons: Vec<String>,
    formula: &'static str,
}

/// Python's `round(value, 2)`: the exact binary value, half to even.
fn two_places(value: f64) -> f64 {
    format!("{value:.2}").parse().unwrap_or(0.0)
}

/// The rounded mean, added up with the compensation `sum()` applies to floats.
pub(crate) fn percent_sum(percents: &[f64]) -> f64 {
    if percents.is_empty() {
        return 0.0;
    }
    let (mut total, mut lost) = (0.0_f64, 0.0_f64);
    for &value in percents {
        let next = total + value;
        lost += if total.abs() >= value.abs() { (total - next) + value } else { (value - next) + total };
        total = next;
    }
    #[expect(clippy::cast_precision_loss, reason = "at most ten thousand systems")]
    let count = percents.len() as f64;
    two_places((total + lost) / count)
}

impl Readiness {
    pub(crate) fn percent(&self) -> f64 {
        self.readiness_pct
    }

    pub(crate) fn can_commission(&self) -> bool {
        self.can_commission
    }

    /// From the functional item statuses as `(status, count)`; an unknown status is not done.
    pub(crate) fn of(counted: &[(String, i64)], critical: i64) -> Self {
        let (mut passed, mut failed, mut na, mut pending) = (0, 0, 0, 0);
        for (status, count) in counted {
            match status.trim().to_lowercase().as_str() {
                "pass" => passed += count,
                "fail" => failed += count,
                "na" => na += count,
                _ => pending += count,
            }
        }
        let total = passed + failed + na + pending;
        let applicable = total - na;
        let open = failed + pending;
        let critical = critical.max(0);
        let defined = applicable > 0;
        #[expect(clippy::cast_precision_loss, reason = "item counts are small")]
        let readiness_pct = if defined { two_places(passed as f64 / applicable as f64 * 100.0) } else { 0.0 };
        let can_commission = defined && open == 0 && critical == 0;
        let mut blocking_reasons = Vec::new();
        if total == 0 {
            blocking_reasons.push("This system has no functional checklist items to test.".to_owned());
        } else if applicable == 0 {
            blocking_reasons
                .push("Every functional checklist item is marked not applicable; at least one must pass.".to_owned());
        } else if open > 0 {
            blocking_reasons.push(format!("{open} functional checklist item(s) are not passed yet."));
        }
        if critical > 0 {
            blocking_reasons.push(format!("{critical} critical issue(s) are still open."));
        }
        let readiness_level = if critical > 0 || failed > 0 || !defined {
            "red"
        } else if can_commission {
            "green"
        } else {
            "amber"
        };
        Self {
            functional_total: total,
            functional_passed: passed,
            functional_failed: failed,
            functional_pending: pending,
            functional_na: na,
            applicable,
            open_functional_items: open,
            open_critical_issues: critical,
            readiness_pct,
            defined,
            can_commission,
            readiness_level,
            blocking_reasons,
            formula: FORMULA,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn counted(rows: &[(&str, i64)]) -> Vec<(String, i64)> {
        rows.iter().map(|(status, count)| ((*status).to_owned(), *count)).collect()
    }

    #[test]
    fn thirds_round_and_stay_amber() {
        let ready = Readiness::of(&counted(&[("pass", 2), ("pending", 1), ("na", 4)]), 0);
        assert_eq!(ready.readiness_pct.to_bits(), 66.67_f64.to_bits());
        assert_eq!(ready.readiness_level, "amber");
        assert_eq!(ready.blocking_reasons, ["1 functional checklist item(s) are not passed yet."]);
    }

    #[test]
    fn nothing_to_test_is_red_and_undefined() {
        let ready = Readiness::of(&[], 0);
        assert!(!ready.defined && !ready.can_commission);
        assert_eq!(ready.readiness_level, "red");
        assert_eq!(Readiness::of(&counted(&[("na", 1)]), 0).blocking_reasons.len(), 1);
    }

    #[test]
    fn a_critical_issue_holds_a_passed_system() {
        let ready = Readiness::of(&counted(&[(" PASS ", 3)]), 2);
        assert!(!ready.can_commission);
        assert_eq!(ready.readiness_level, "red");
        assert_eq!(ready.blocking_reasons, ["2 critical issue(s) are still open."]);
    }

    #[test]
    fn the_mean_is_rounded_once() {
        assert_eq!(percent_sum(&[66.67, 33.33, 0.0]).to_bits(), 33.33_f64.to_bits());
        assert_eq!(percent_sum(&[]).to_bits(), 0.0_f64.to_bits());
    }
}
