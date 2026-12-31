//! The checks of the rule set `mine_survey`, `validators.py` of the module.

use oe_core::{Fail, Found, RuleSet};

use crate::depth::Hole;

/// What one period entry is judged on.
pub struct Subject {
    pub unit: String,
    pub compliance_pct: Option<f64>,
    pub band_lo: Option<f64>,
    pub band_hi: Option<f64>,
    pub truck_factor_pct: Option<f64>,
    pub truck_tolerance_pct: Option<f64>,
    pub material_coverage_pct: Option<f64>,
    /// Only a drive or a stope has one.
    pub drive: Option<Drive>,
}

pub struct Drive {
    pub tolerance_pct: Option<f64>,
    pub overbreak_pct: Option<f64>,
    pub under_count: usize,
    /// The chainages of the profiles outside the design.
    pub outside: Vec<f64>,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "mine_survey",
    checks: &[
        ("MIN-001", compliance),
        ("MIN-002", trucks),
        ("SRV-090", coverage),
        ("SRV-091", overbreak),
        ("SRV-092", chainage),
    ],
};

/// `_FULL_COVERAGE_PCT`
const FULL_COVERAGE: f64 = 99.5;

/// `f"{value:.2f}"` without the zeros at its end.
fn short(value: f64) -> String {
    let text = format!("{value:.2}");
    text.trim_end_matches('0').trim_end_matches('.').to_owned()
}

fn one(fail: Option<Fail>) -> Found {
    Ok(fail.into_iter().collect())
}

fn compliance(subject: &Subject) -> Found {
    let (Some(percent), Some(low), Some(high)) = (subject.compliance_pct, subject.band_lo, subject.band_hi) else {
        return one(None);
    };
    one((!(low <= percent && percent <= high)).then(|| {
        Fail::new("compliance_outside", &subject.unit)
            .with("c", short(percent))
            .with("lo", short(low))
            .with("hi", short(high))
    }))
}

fn trucks(subject: &Subject) -> Found {
    let (Some(percent), Some(tolerance)) = (subject.truck_factor_pct, subject.truck_tolerance_pct) else {
        return one(None);
    };
    one((percent.abs() > tolerance)
        .then(|| Fail::new("truck_differs", &subject.unit).with("v", short(percent)).with("t", short(tolerance))))
}

fn coverage(subject: &Subject) -> Found {
    let part = subject.material_coverage_pct.filter(|percent| *percent < FULL_COVERAGE);
    one(part.map(|percent| Fail::new("material_unassigned", &subject.unit).with("p", short(percent))))
}

fn overbreak(subject: &Subject) -> Found {
    let Some(drive) = &subject.drive else { return one(None) };
    let (Some(tolerance), Some(over)) = (drive.tolerance_pct, drive.overbreak_pct) else { return one(None) };
    one((over > tolerance || drive.under_count != 0).then(|| {
        Fail::new("overbreak", &subject.unit)
            .with("o", short(over.max(0.0)))
            .with("n", drive.under_count.to_string())
            .with("t", short(tolerance))
    }))
}

fn chainage(subject: &Subject) -> Found {
    let outside = subject.drive.iter().flat_map(|drive| &drive.outside);
    Ok(outside.map(|at| Fail::new("profile_outside", &subject.unit).with("c", short(*at))).collect())
}

/// The holes of one blast pattern and its tolerances as stored.
pub struct Blast {
    pub(crate) holes: Vec<Hole>,
    pub(crate) collar_tol: Option<String>,
    pub(crate) depth_tol: Option<String>,
}

pub static BLAST: RuleSet<Blast> = RuleSet { name: "mine_blast", checks: &[("SRV-093", holes_in_place)] };

fn holes_in_place(blast: &Blast) -> Found {
    let mut found = Vec::new();
    for hole in &blast.holes {
        let fail = |key, value: String, tolerance: &Option<String>| {
            Fail::new(key, &hole.hole_id)
                .with("id", hole.hole_id.clone())
                .with("v", value)
                .with("t", tolerance.clone().unwrap_or_default())
        };
        if hole.collar_ok == Some(false) {
            let away = hole.collar_offset_m.map(|away| format!("{away:.3}")).unwrap_or_default();
            found.push(fail("hole_collar", away, &blast.collar_tol));
        }
        if hole.depth_ok == Some(false) {
            let deeper = hole.depth_diff_m.map(|deeper| format!("{deeper:+.3}")).unwrap_or_default();
            found.push(fail("hole_depth", deeper, &blast.depth_tol));
        }
    }
    Ok(found)
}
