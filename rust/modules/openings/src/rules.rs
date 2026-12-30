//! The checks of the rule set `openings`, `validators.py` of the module.

use std::cmp::Ordering;

use oe_core::{Fail, Found, RuleSet, Stop, num::Num, text::py_strip};
use time::Date;

/// The opening as the rules see it, `rule_state` in Python.
#[derive(Clone)]
pub struct Subject {
    pub id: String,
    pub status: String,
    pub round: bool,
    pub width: Option<Num>,
    pub height: Option<Num>,
    pub diameter: Option<Num>,
    pub clearance: Option<Num>,
    pub thickness: Option<Num>,
    pub host_type: Option<String>,
    pub host_rating: Option<String>,
    pub rating: Option<String>,
    pub firestop: bool,
    pub decision_note: Option<String>,
    pub due: Option<Date>,
    pub today: Date,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "openings",
    checks: &[
        ("openings.size_required", size_required),
        ("openings.size_plausible", size_plausible),
        ("openings.fire_rating_on_rated_host", fire_rating_on_rated_host),
        ("openings.decision_documented", decision_documented),
        ("openings.not_overdue", not_overdue),
    ],
};

/// The least and the most of one dimension and of a host, in millimetres.
const OPENING: (Num, Num) = (Num::new(10, 0), Num::new(6000, 0));
const HOST: (Num, Num) = (Num::new(40, 0), Num::new(3000, 0));
/// A hole through more than this share of a beam needs a structural check.
const OF_THE_BEAM: Num = Num::new(4, 1);

fn blank(text: Option<&String>) -> bool {
    text.is_none_or(|text| py_strip(text).is_empty())
}

fn submitted(opening: &Subject) -> bool {
    const PAST_THE_DRAFT: [&str; 6] =
        ["submitted", "under_review", "approved", "approved_with_changes", "built", "verified"];
    PAST_THE_DRAFT.contains(&opening.status.as_str())
}

fn dimensions(opening: &Subject) -> Vec<Num> {
    let sides = if opening.round { [opening.diameter, None] } else { [opening.width, opening.height] };
    sides.into_iter().flatten().collect()
}

fn outside(value: Num, (least, most): (Num, Num)) -> Result<bool, Stop> {
    Ok(value.compare(least)? == Ordering::Less || value.compare(most)? == Ordering::Greater)
}

fn size_required(opening: &Subject) -> Found {
    let need = if opening.round { 1 } else { 2 };
    let given = dimensions(opening).iter().filter(|size| size.is_positive()).count();
    if !submitted(opening) || given >= need {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("size_missing", &opening.id).with("shape", if opening.round { "round" } else { "rect" })])
}

/// The cut across the depth of the host: the largest dimension and the clearance on both sides.
fn gross(opening: &Subject) -> Result<Option<Num>, Stop> {
    let mut largest: Option<Num> = None;
    for size in dimensions(opening) {
        if largest.map_or(Ok(true), |other| size.compare(other).map(Ordering::is_gt))? {
            largest = Some(size);
        }
    }
    let Some(largest) = largest else { return Ok(None) };
    let clearance = opening.clearance.unwrap_or_default();
    Ok(Some(largest.plus(clearance.plus(clearance)?)?))
}

fn size_plausible(opening: &Subject) -> Found {
    let mut found = Vec::new();
    for size in dimensions(opening) {
        if outside(size, OPENING)? {
            found.push(Fail::new("size_implausible", &opening.id).with("value", size).with("unit", "mm"));
            break;
        }
    }
    let Some(depth) = opening.thickness else { return Ok(found) };
    if outside(depth, HOST)? {
        found.push(Fail::new("host_thickness_implausible", &opening.id).with("value", depth).with("unit", "mm"));
    }
    let beam = opening.host_type.as_ref().is_some_and(|host| host.to_lowercase().contains("beam"));
    if let Some(size) = gross(opening)?.filter(|_| beam && depth.is_positive()) {
        if size.compare(depth.times(OF_THE_BEAM)?)? == Ordering::Greater {
            let fail = Fail::new("beam_depth_ratio", &opening.id).with("size", size).with("depth", depth);
            found.push(fail.with("ratio", 40));
        }
    }
    Ok(found)
}

fn fire_rating_on_rated_host(opening: &Subject) -> Found {
    let Some(host) = opening.host_rating.as_ref().filter(|host| !blank(Some(host))) else { return Ok(Vec::new()) };
    if blank(opening.rating.as_ref()) {
        let fail = Fail::new("fire_rating_missing", &opening.id).with("rating", host);
        return Ok(vec![if submitted(opening) { fail } else { fail.warning() }]);
    }
    if !opening.firestop {
        return Ok(vec![Fail::new("firestop_missing", &opening.id).warning().with("rating", host)]);
    }
    Ok(Vec::new())
}

fn decision_documented(opening: &Subject) -> Found {
    let explained = !matches!(opening.status.as_str(), "rejected" | "approved_with_changes");
    if explained || !blank(opening.decision_note.as_ref()) {
        return Ok(Vec::new());
    }
    let fail = Fail::new("field_required_for_state", &opening.id);
    Ok(vec![fail.with("state", &opening.status).with("field", "decision_note")])
}

fn not_overdue(opening: &Subject) -> Found {
    let waiting = matches!(opening.status.as_str(), "submitted" | "under_review");
    let Some(due) = opening.due.filter(|due| waiting && *due < opening.today) else { return Ok(Vec::new()) };
    Ok(vec![Fail::new("overdue", &opening.id).with("status", &opening.status).with("date", due)])
}

#[cfg(test)]
mod tests {
    use time::Month;

    use super::*;

    fn day(month: Month, day: u8) -> Date {
        Date::from_calendar_date(2026, month, day).unwrap()
    }

    fn mm(size: u128) -> Option<Num> {
        Some(Num::new(size, 0))
    }

    fn opening() -> Subject {
        Subject {
            id: "o1".into(),
            status: "submitted".into(),
            round: false,
            width: mm(400),
            height: mm(300),
            diameter: None,
            clearance: mm(25),
            thickness: mm(200),
            host_type: Some("IfcWall".into()),
            host_rating: Some("EI 90".into()),
            rating: Some("EI 90".into()),
            firestop: true,
            decision_note: None,
            due: Some(day(Month::December, 10)),
            today: day(Month::December, 1),
        }
    }

    #[test]
    fn what_python_passes_passes() {
        for (_, check) in RULES.checks {
            assert_eq!(check(&opening()).unwrap(), []);
        }
    }

    #[test]
    fn a_submitted_opening_states_its_size() {
        let missing = |shape: &str| [Fail::new("size_missing", "o1").with("shape", shape)];
        assert_eq!(size_required(&Subject { height: None, ..opening() }).unwrap(), missing("rect"));
        assert_eq!(size_required(&Subject { height: mm(0), ..opening() }).unwrap(), missing("rect"));
        assert_eq!(size_required(&Subject { round: true, ..opening() }).unwrap(), missing("round"));
        let round = Subject { round: true, width: None, height: None, diameter: mm(110), ..opening() };
        assert_eq!(size_required(&round).unwrap(), []);
        let draft = Subject { status: "draft".into(), width: None, height: None, ..opening() };
        assert_eq!(size_required(&draft).unwrap(), []);
    }

    #[test]
    fn a_size_is_plausible_for_its_host() {
        let wide = Fail::new("size_implausible", "o1").with("value", 9000).with("unit", "mm");
        assert_eq!(size_plausible(&Subject { width: mm(9000), height: mm(1), ..opening() }).unwrap(), [wide]);
        let thin = Fail::new("host_thickness_implausible", "o1").with("value", 30).with("unit", "mm");
        assert_eq!(size_plausible(&Subject { thickness: mm(30), ..opening() }).unwrap(), [thin]);
        let beam = Subject { host_type: Some("IfcBeam".into()), thickness: mm(500), ..opening() };
        let deep = Fail::new("beam_depth_ratio", "o1").with("size", 450).with("depth", 500).with("ratio", 40);
        assert_eq!(size_plausible(&beam).unwrap(), [deep]);
        assert_eq!(size_plausible(&Subject { width: mm(100), height: mm(100), clearance: mm(0), ..beam }).unwrap(), []);
    }

    #[test]
    fn a_missing_rating_blocks_once_submitted() {
        let missing = || Fail::new("fire_rating_missing", "o1").with("rating", "EI 90");
        let bare = Subject { rating: Some(" ".into()), ..opening() };
        assert_eq!(fire_rating_on_rated_host(&bare).unwrap(), [missing()]);
        let draft = Subject { status: "draft".into(), ..bare.clone() };
        assert_eq!(fire_rating_on_rated_host(&draft).unwrap(), [missing().warning()]);
        assert_eq!(fire_rating_on_rated_host(&Subject { host_rating: None, ..bare }).unwrap(), []);
        let open = Fail::new("firestop_missing", "o1").warning().with("rating", "EI 90");
        assert_eq!(fire_rating_on_rated_host(&Subject { firestop: false, ..opening() }).unwrap(), [open]);
    }

    #[test]
    fn decisions_are_explained_and_in_time() {
        let rejected = Subject { status: "rejected".into(), ..opening() };
        let fail = Fail::new("field_required_for_state", "o1").with("state", "rejected").with("field", "decision_note");
        assert_eq!(decision_documented(&rejected).unwrap(), [fail]);
        let noted = Subject { decision_note: Some("Beam zone".into()), ..rejected };
        assert_eq!(decision_documented(&noted).unwrap(), []);
        let late = Subject { due: Some(day(Month::November, 1)), ..opening() };
        let fail = Fail::new("overdue", "o1").with("status", "submitted").with("date", "2026-11-01");
        assert_eq!(not_overdue(&late).unwrap(), [fail]);
        assert_eq!(not_overdue(&Subject { status: "draft".into(), ..late }).unwrap(), []);
    }
}
