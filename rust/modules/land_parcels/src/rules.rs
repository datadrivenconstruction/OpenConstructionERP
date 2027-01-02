//! The checks of the rule set `land_parcels`: `validators.py` and SRV-101 of `calc_validators.py`.

use oe_core::{Fail, Found, RuleSet, num::Num};

use crate::geometry::{Pt, boundary_gap, boxes_apart, intersection_area, open_ring, self_intersects};

/// Overlaps below this are rounding noise of coordinates stored to 0.1 mm.
const MIN_OVERLAP_M2: f64 = 0.01;

/// A live parcel as the rules see it.
#[derive(Debug, Clone)]
pub struct Parcel {
    pub id: String,
    pub reference: String,
    pub status: String,
    pub legal_area: Option<Num>,
    pub computed_area: Option<Num>,
    pub closed: bool,
    pub ring: Vec<Pt>,
    /// The allowed difference of the areas and how it is told.
    pub tolerance: Option<(Num, String)>,
    /// `None` without a number format of a country.
    pub id_valid: Option<bool>,
    pub id_label: String,
    pub id_example: String,
}

/// A corner that has a precision class and a stated precision.
#[derive(Debug, Clone)]
pub struct Corner {
    pub parcel: String,
    pub label: String,
    pub accuracy_m: f64,
    pub limit_m: f64,
}

#[derive(Debug, Default)]
pub struct Subject {
    pub parcels: Vec<Parcel>,
    /// The rings of the work zones.
    pub zones: Vec<Vec<Pt>>,
    pub corners: Vec<Corner>,
    pub gap_tolerance_m: f64,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "land_parcels",
    checks: &[
        ("PAR-001", area_matches),
        ("PAR-002", ring_valid),
        ("PAR-003", zone_acquired),
        ("PAR-004", no_overlap),
        ("PAR-005", no_sliver),
        ("PAR-006", id_format),
        ("SRV-101", corner_precision),
    ],
};

impl Parcel {
    fn valid(&self) -> bool {
        self.closed && open_ring(&self.ring).len() >= 3 && !self_intersects(&self.ring)
    }
}

/// `f"{value:,.2f}"`.
pub fn square_metres(value: f64) -> String {
    let sign = if value < 0.0 { "-" } else { "" };
    let text = format!("{:.2}", value.abs());
    let (whole, fraction) = text.split_once('.').unwrap_or((text.as_str(), "00"));
    let mut out = String::new();
    for (i, digit) in whole.chars().enumerate() {
        if i > 0 && (whole.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    format!("{sign}{out}.{fraction}")
}

fn area_matches(subject: &Subject) -> Found {
    let mut out = Vec::new();
    for p in &subject.parcels {
        let (Some(legal), Some(computed), Some((tolerance, told))) = (p.legal_area, p.computed_area, &p.tolerance)
        else {
            continue;
        };
        if computed.minus(legal)?.abs().compare(*tolerance)?.is_gt() {
            out.push(
                Fail::new("area_mismatch", &p.id)
                    .with("id", &p.reference)
                    .with("a", square_metres(computed.float()?))
                    .with("l", square_metres(legal.float()?))
                    .with("t", told),
            );
        }
    }
    Ok(out)
}

fn ring_valid(subject: &Subject) -> Found {
    let broken = subject.parcels.iter().filter(|p| !p.valid());
    Ok(broken.map(|p| Fail::new("ring_invalid", &p.id).with("id", &p.reference)).collect())
}

fn zone_acquired(subject: &Subject) -> Found {
    let zones: Vec<&Vec<Pt>> = subject.zones.iter().filter(|ring| open_ring(ring).len() >= 3).collect();
    let mut out = Vec::new();
    for p in subject.parcels.iter().filter(|p| p.status != "acquired" && p.valid()) {
        let overlap: f64 = zones.iter().map(|zone| intersection_area(zone, &p.ring)).sum();
        if overlap >= MIN_OVERLAP_M2 {
            let fail = Fail::new("zone_not_acquired", &p.id).with("id", &p.reference);
            out.push(fail.with("area", square_metres(overlap)));
        }
    }
    Ok(out)
}

/// Every two valid rings whose boxes are no further apart than `margin`.
fn pairs(subject: &Subject, margin: f64) -> Vec<(&Parcel, &Parcel)> {
    let parcels: Vec<&Parcel> = subject.parcels.iter().filter(|p| p.valid()).collect();
    let mut out = Vec::new();
    for (i, a) in parcels.iter().enumerate() {
        let near = parcels[i + 1..].iter().filter(|b| !boxes_apart(&a.ring, &b.ring, margin));
        out.extend(near.map(|b| (*a, *b)));
    }
    out
}

fn no_overlap(subject: &Subject) -> Found {
    let mut out = Vec::new();
    for (a, b) in pairs(subject, 0.0) {
        let area = intersection_area(&a.ring, &b.ring);
        if area >= MIN_OVERLAP_M2 {
            let fail = Fail::new("overlap", &a.id).with("a", &a.reference).with("b", &b.reference);
            out.push(fail.with("area", square_metres(area)).with("other", &b.id));
        }
    }
    Ok(out)
}

fn no_sliver(subject: &Subject) -> Found {
    let tolerance = subject.gap_tolerance_m;
    let mut out = Vec::new();
    if tolerance <= 0.0 {
        return Ok(out);
    }
    for (a, b) in pairs(subject, tolerance) {
        let gap = boundary_gap(&a.ring, &b.ring);
        if gap > 0.0 && gap <= tolerance && intersection_area(&a.ring, &b.ring) < MIN_OVERLAP_M2 {
            let fail = Fail::new("gap", &a.id).with("a", &a.reference).with("b", &b.reference);
            out.push(fail.with("gap", format!("{gap:.3}")).with("other", &b.id));
        }
    }
    Ok(out)
}

fn id_format(subject: &Subject) -> Found {
    let wrong = subject.parcels.iter().filter(|p| p.id_valid == Some(false));
    Ok(wrong
        .map(|p| {
            let fail = Fail::new("id_format", &p.id).with("id", &p.reference);
            fail.with("label", &p.id_label).with("example", &p.id_example)
        })
        .collect())
}

fn corner_precision(subject: &Subject) -> Found {
    corners_over(&subject.corners)
}

/// SRV-101, which both rule sets of this module carry.
pub fn corners_over(corners: &[Corner]) -> Found {
    let over = corners.iter().filter(|c| c.accuracy_m > c.limit_m + 1e-9);
    Ok(over
        .map(|c| {
            let fail = Fail::new("corner_rpp", &c.parcel).with("id", &c.label);
            fail.with("r", format!("{:.3}", c.accuracy_m)).with("limit", format!("{:.3}", c.limit_m))
        })
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn n(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn parcel(id: &str, x: f64) -> Parcel {
        Parcel {
            id: id.to_owned(),
            reference: id.to_uppercase(),
            status: "needed".to_owned(),
            legal_area: None,
            computed_area: None,
            closed: true,
            ring: vec![(x, 0.0), (x + 10.0, 0.0), (x + 10.0, 10.0), (x, 10.0)],
            tolerance: None,
            id_valid: None,
            id_label: "Parcel ID".to_owned(),
            id_example: String::new(),
        }
    }

    fn found(check: fn(&Subject) -> Found, subject: &Subject) -> usize {
        check(subject).map(|all| all.len()).unwrap_or(usize::MAX)
    }

    #[test]
    fn overlaps_gaps_and_zones_are_found_between_valid_rings() {
        let mut subject = Subject { gap_tolerance_m: 0.05, ..Subject::default() };
        subject.parcels = vec![parcel("a", 0.0), parcel("b", 10.0)];
        assert_eq!((found(no_overlap, &subject), found(no_sliver, &subject), found(ring_valid, &subject)), (0, 0, 0));
        subject.parcels[1] = parcel("b", 10.03);
        assert_eq!((found(no_overlap, &subject), found(no_sliver, &subject)), (0, 1));
        subject.parcels[1] = parcel("b", 5.0);
        assert_eq!((found(no_overlap, &subject), found(no_sliver, &subject)), (1, 0));
        subject.zones = vec![parcel("zone", 0.0).ring];
        assert_eq!(found(zone_acquired, &subject), 2);
        subject.parcels[0].status = "acquired".to_owned();
        assert_eq!(found(zone_acquired, &subject), 1);
        subject.parcels[1].closed = false;
        assert_eq!((found(ring_valid, &subject), found(zone_acquired, &subject)), (1, 0));
    }

    #[test]
    fn an_area_outside_its_tolerance_is_told() {
        let mut one = parcel("a", 0.0);
        one.legal_area = Some(n("100.0000"));
        one.computed_area = Some(n("101.00"));
        one.tolerance = Some((n("1.00"), "1% config".to_owned()));
        let mut subject = Subject { parcels: vec![one], ..Subject::default() };
        assert_eq!(found(area_matches, &subject), 0);
        subject.parcels[0].computed_area = Some(n("101.01"));
        assert_eq!(found(area_matches, &subject), 1);
        assert_eq!(square_metres(1_234_567.5), "1,234,567.50");
        assert_eq!(square_metres(999.0), "999.00");
    }
}
