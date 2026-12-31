//! The checks of the rule set `stockpiles`, `validators.py` of the module.

use oe_core::{Fail, Found, RuleSet, text::py_strip};

/// One survey with the code and the tolerance of its pile.
pub struct Subject {
    pub code: String,
    pub density_source: String,
    pub variance_pct: Option<f64>,
    pub tolerance_pct: Option<f64>,
}

pub static RULES: RuleSet<Subject> =
    RuleSet { name: "stockpiles", checks: &[("STK-001", density), ("STK-002", book_variance)] };

/// `calc.DEFAULT_TOLERANCE_PCT`
const TOLERANCE: f64 = 3.0;

/// `f"{value:.2f}"` without the zeros at its end.
fn short(value: f64) -> String {
    let text = format!("{value:.2}");
    text.trim_end_matches('0').trim_end_matches('.').to_owned()
}

fn density(subject: &Subject) -> Found {
    let assumed = py_strip(&subject.density_source).to_lowercase() == "assumed";
    Ok(assumed.then(|| Fail::new("density_assumed", &subject.code)).into_iter().collect())
}

fn book_variance(subject: &Subject) -> Found {
    let tolerance = subject.tolerance_pct.unwrap_or(TOLERANCE);
    let beyond = subject.variance_pct.filter(|percent| percent.abs() > tolerance);
    let fail =
        |percent| Fail::new("variance_high", &subject.code).with("v", short(percent)).with("t", short(tolerance));
    Ok(beyond.map(fail).into_iter().collect())
}

#[cfg(test)]
mod tests {
    use super::short;

    #[test]
    fn zeros_at_the_end_go() {
        assert_eq!([10.0, 2.5, -0.05, 0.0].map(short), ["10", "2.5", "-0.05", "0"]);
    }
}
