//! The checks of the rule set `surfaces_volumes`, `validators.py` of the module.

use oe_core::{Fail, Found, RuleSet, text::py_strip};

/// What one calculation is judged on.
pub struct Subject {
    pub code: String,
    pub coverage_pct: f64,
    pub coverage_min_pct: Option<f64>,
    pub accuracy_tier: Option<String>,
    pub override_reason: String,
    /// The kind of quantity last sent to a bill, empty before.
    pub last_sent: String,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "surfaces_volumes",
    checks: &[("VOL-001", overlap), ("VOL-002", coverage), ("VOL-003", coarse), ("VOL-004", bank)],
};

/// `MIN_OVERLAP_PCT` and `DEFAULT_COVERAGE_MIN_PCT`
const MIN_OVERLAP: f64 = 1.0;
const DEFAULT_COVERAGE: f64 = 90.0;

/// `f"{value:.1f}"` without the zeros at its end.
fn short(value: f64) -> String {
    let text = format!("{value:.1}");
    text.trim_end_matches('0').trim_end_matches('.').to_owned()
}

fn one(fail: Option<Fail>) -> Found {
    Ok(fail.into_iter().collect())
}

fn overlap(subject: &Subject) -> Found {
    one((subject.coverage_pct < MIN_OVERLAP)
        .then(|| Fail::new("no_overlap", &subject.code).with("p", short(subject.coverage_pct))))
}

fn coverage(subject: &Subject) -> Found {
    let floor = subject.coverage_min_pct.unwrap_or(DEFAULT_COVERAGE);
    let part = subject.coverage_pct;
    one((part >= MIN_OVERLAP && part < floor)
        .then(|| Fail::new("low_coverage", &subject.code).with("c", short(part)).with("min", short(floor))))
}

fn coarse(subject: &Subject) -> Found {
    let tier = py_strip(subject.accuracy_tier.as_deref().unwrap_or("")).to_lowercase();
    let coarse = (tier == "coarse" || tier == "loa10") && py_strip(&subject.override_reason).is_empty();
    one(coarse.then(|| Fail::new("coarse_scan", &subject.code)))
}

fn bank(subject: &Subject) -> Found {
    one((subject.last_sent != "loose_cut").then(|| Fail::new("bank_volume", &subject.code)))
}
