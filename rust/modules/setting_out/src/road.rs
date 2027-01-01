//! The levels of a profile, the stake list of a road and the rules of both, `road_geometry.py`,
//! `road_router.py` and `road_validators.py`.

use std::collections::HashMap;

use oe_core::{
    Change, Ctx, Events, Fail, Fields, Found, History, Input, Principal, Reply, RuleSet, Severity, Stop, Written,
    body::{list, one_of, text},
    num::sure,
};
use serde::Serialize;
use serde_json::Value;

use crate::{
    geometry::{Alignment, fixed, general, round},
    landxml,
};

const TOL: f64 = 1e-6;
/// More than this many points are left to Python.
pub const MANY: f64 = 200_000.0;

/// Two numbers that belong together, such as where a stretch begins and ends.
type Stretch = (f64, f64);

/// A change of grade at a station, rounded over a length.
#[derive(Debug, Clone, Copy)]
pub struct Pvi {
    pub chainage: f64,
    pub level: f64,
    pub curve_length: f64,
}

#[derive(Debug)]
pub struct Profile(Vec<Pvi>);

impl Profile {
    /// The refusals are words of Python.
    pub fn new(pvis: Vec<Pvi>) -> Result<Self, &'static str> {
        if pvis.len() < 2 {
            return Err("A profile needs at least two PVIs");
        }
        if pvis.windows(2).any(|pair| pair[1].chainage <= pair[0].chainage) {
            return Err("PVI chainages must increase");
        }
        Ok(Self(pvis))
    }

    fn level_at(&self, chainage: f64) -> Option<f64> {
        let pvis = &self.0;
        let (first, last) = (pvis.first()?, pvis.last()?);
        if chainage < first.chainage - TOL || chainage > last.chainage + TOL {
            return None;
        }
        let grade = |from: &Pvi, to: &Pvi| (to.level - from.level) / (to.chainage - from.chainage);
        for three in pvis.windows(3) {
            let (pvi, length) = (three[1], three[1].curve_length);
            let (begin, end) = (pvi.chainage - length / 2.0, pvi.chainage + length / 2.0);
            if length > 0.0 && begin - TOL <= chainage && chainage <= end + TOL {
                let (g1, g2) = (grade(&three[0], &pvi), grade(&pvi, &three[2]));
                let x = chainage - begin;
                return Some((pvi.level - g1 * length / 2.0) + g1 * x + (g2 - g1) / (2.0 * length) * x * x);
            }
        }
        let pair = pvis.windows(2).find(|pair| chainage <= pair[1].chainage + TOL)?;
        Some(pair[0].level + grade(&pair[0], &pair[1]) * (chainage - pair[0].chainage))
    }
}

/// What the rule set `setting_out_road` looks at: a stake list or a design.
#[derive(Default)]
pub struct Checked {
    pub uncovered: Vec<(f64, f64)>,
    pub skipped: Vec<usize>,
    /// The name of a curve, its radius, and the least radius with the speed it is for.
    pub curves: Vec<(String, f64, Option<Stretch>)>,
    pub overlaps: Vec<Overlap>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Overlap {
    pub a: String,
    pub b: String,
    pub need: f64,
    pub have: f64,
}

pub static RULES: RuleSet<Checked> = RuleSet {
    name: "setting_out_road",
    checks: &[
        ("SRV-070", profile_covers),
        ("SRV-071", spirals_read),
        ("SRV-072", radius_is_enough),
        ("SRV-073", curves_fit),
    ],
};

fn profile_covers(checked: &Checked) -> Found {
    let told = |(from, to): &(f64, f64)| {
        let (from, to) = (fixed(*from, 3), fixed(*to, 3));
        Fail::new("profile_uncovered", "profile").with("c", if from == to { from } else { format!("{from}..{to}") })
    };
    Ok(checked.uncovered.iter().map(told).collect())
}

fn spirals_read(checked: &Checked) -> Found {
    Ok(checked.skipped.iter().map(|number| Fail::new("spiral_skipped", "alignment").with("n", number)).collect())
}

fn radius_is_enough(checked: &Checked) -> Found {
    let mut found = Vec::new();
    for (name, radius, least) in &checked.curves {
        let Some((least, speed)) = least else { continue };
        if *radius > 0.0 && *radius < least - 1e-9 {
            let fail = Fail::new("radius_below_min", name).with("ip", name).with("r", general(*radius)?);
            found.push(fail.with("rmin", general(*least)?).with("v", general(*speed)?));
        }
    }
    Ok(found)
}

fn curves_fit(checked: &Checked) -> Found {
    let told = |Overlap { a, b, need, have }: &Overlap| {
        let fail = Fail::new("curves_overlap", &format!("{a}/{b}")).with("a", a).with("b", b);
        fail.with("need", fixed(*need, 2)).with("have", fixed(*have, 2))
    };
    Ok(checked.overlaps.iter().map(told).collect())
}

/// A broken rule as this module answers it.
#[derive(Serialize)]
pub struct Told {
    pub rule_id: String,
    severity: Severity,
    message: String,
    suggestion: Option<String>,
    element_ref: String,
}

pub fn findings(ctx: &Ctx, checked: &Checked) -> Result<Vec<Told>, Stop> {
    let found = RULES.report(ctx, ctx.query("locale").unwrap_or("en"), checked)?;
    Ok(found
        .into_iter()
        .map(|finding| Told {
            rule_id: finding.rule_id,
            severity: finding.severity,
            message: finding.message,
            suggestion: finding.suggestion,
            element_ref: finding.element_ref,
        })
        .collect())
}

/// A `float` field that both sides write alike.
pub fn number(value: &Value) -> Option<f64> {
    value.as_f64().and_then(|number| sure(number).ok())
}

pub struct Asked {
    landxml: String,
    alignment_name: String,
    interval: f64,
    offsets: Vec<f64>,
    start: Option<f64>,
    end: Option<f64>,
    crossfall_pct: f64,
    /// Chainage, offset and level.
    measured: Vec<(f64, f64, f64)>,
    as_built: bool,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let level = |value: &Value| {
            let fields = Fields::of(value)?;
            let chainage = fields.get("chainage", number).ok()?.required().ok()?;
            let offset = fields.get("offset", number).ok()?.or(0.0).ok()?;
            Some((chainage, offset, fields.get("z", number).ok()?.required().ok()?))
        };
        let falls = |value: &Value| number(value).filter(|fall| (-20.0..=20.0).contains(fall));
        Ok(Self {
            landxml: fields.get("landxml", text(1, 20_000_000))?.required()?,
            alignment_name: fields.get("alignment_name", text(0, 255))?.or(String::new())?,
            interval: fields
                .get("interval", |value: &Value| number(value).filter(|step| *step > 0.0 && *step <= 10_000.0))?
                .or(20.0)?,
            offsets: fields.get("offsets", list(1, 20, number))?.or(vec![0.0])?,
            start: fields.get("start", number)?.optional(),
            end: fields.get("end", number)?.optional(),
            crossfall_pct: fields.get("crossfall_pct", falls)?.or(0.0)?,
            measured: fields.get("measured", list(0, 20_000, level))?.or(Vec::new())?,
            as_built: fields.get("mode", one_of(&["stake", "as_built"]))?.or("stake".to_owned())? == "as_built",
        })
    }
}

#[derive(Serialize)]
struct Row {
    chainage: f64,
    offset: f64,
    e: f64,
    n: f64,
    design_z: Option<f64>,
    measured_z: Option<f64>,
    dz_mm: Option<f64>,
    cut_fill: &'static str,
}

#[derive(Serialize)]
struct StakeList {
    alignment_length: f64,
    start_chainage: f64,
    has_profile: bool,
    rows: Vec<Row>,
    problems: Vec<String>,
    findings: Vec<Told>,
}

/// The round multiples of `interval` from `start` on. The caller stops at `end`.
pub fn multiples(start: f64, end: f64, interval: f64) -> Result<impl Iterator<Item = f64>, Stop> {
    // Each is the one before and the interval, as Python counts them.
    if (end - start) / interval > MANY {
        return Err(Stop::Forward("a list of very many chainages"));
    }
    // A zero of Python's whole numbers has no sign.
    let first = (start / interval - 1e-9).ceil() * interval + 0.0;
    Ok(std::iter::successors(Some(first), move |last| Some(last + interval)))
}

fn chainages(alignment: &Alignment, asked: &Asked) -> Result<Vec<f64>, Stop> {
    let start = asked.start.unwrap_or(alignment.start_chainage);
    let end = asked.end.unwrap_or(alignment.start_chainage + alignment.length());
    if end < start {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let mut all = vec![round(start, 6), round(end, 6)];
    let between = multiples(start, end, asked.interval)?.take_while(|chainage| *chainage < end - 1e-9);
    all.extend(between.map(|chainage| round(chainage, 6)));
    let mut joint = alignment.start_chainage;
    for element in alignment.elements.split_last().map_or(&[][..], |(_, before)| before) {
        joint += element.length();
        if start - 1e-9 <= joint && joint <= end + 1e-9 {
            all.push(round(joint, 6));
        }
    }
    all.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    all.dedup_by(|later, earlier| later == earlier);
    Ok(all)
}

/// Chainages without a level, those next to each other as one stretch.
fn stretches(chainages: &[f64], interval: f64) -> Vec<(f64, f64)> {
    let mut found: Vec<(f64, f64)> = Vec::new();
    for &chainage in chainages {
        match found.last_mut() {
            Some(last) if chainage - last.1 <= interval + TOL => last.1 = chainage,
            _ => found.push((chainage, chainage)),
        }
    }
    found
}

fn stakes(alignment: &Alignment, profile: Option<&Profile>, asked: &Asked) -> Result<(Vec<Row>, Vec<Stretch>), Stop> {
    let key = |chainage: f64, offset: f64| ((chainage + 0.0).to_bits(), (offset + 0.0).to_bits());
    let measured: HashMap<(u64, u64), f64> = asked
        .measured
        .iter()
        .map(|(chainage, offset, level)| (key(round(*chainage, 3), round(*offset, 3)), *level))
        .collect();
    let chainages = chainages(alignment, asked)?;
    #[allow(clippy::cast_precision_loss)]
    let work = (chainages.len() * asked.offsets.len() * alignment.elements.len()) as f64;
    if work > 20.0 * MANY {
        return Err(Stop::Forward("a very long stake list"));
    }
    let (mut rows, mut uncovered) = (Vec::new(), Vec::new());
    for chainage in chainages {
        let centre = profile.and_then(|profile| profile.level_at(chainage));
        if profile.is_some() && centre.is_none() {
            uncovered.push(chainage);
        }
        for &offset in &asked.offsets {
            let Some((e, n)) = alignment.point_at(chainage, offset) else { continue };
            let design = centre.map(|centre| centre - offset.abs() * asked.crossfall_pct / 100.0);
            let shown = round(chainage, 3);
            let level = measured.get(&key(shown, round(offset, 3))).copied();
            let off = level.zip(design).map(|(level, design)| round((level - design) * 1000.0, 1));
            rows.push(Row {
                chainage: sure(shown)?,
                offset,
                e: sure(e)?,
                n: sure(n)?,
                design_z: design.map(sure).transpose()?,
                measured_z: level,
                dz_mm: off.map(sure).transpose()?,
                cut_fill: match off {
                    None => "",
                    Some(off) if off.abs() < 0.5 => "on_grade",
                    Some(off) if (off > 0.0) == asked.as_built => "fill",
                    Some(_) => "cut",
                },
            });
        }
    }
    Ok((rows, stretches(&uncovered, asked.interval)))
}

pub async fn stake_list(ctx: Ctx, _: Principal, asked: Asked, change: Change) -> Result<Written, Stop> {
    let design = landxml::read(&asked.landxml, &asked.alignment_name)?;
    let (rows, uncovered) = stakes(&design.alignment, design.profile.as_ref(), &asked)?;
    let checked = Checked { uncovered, skipped: design.skipped, ..Checked::default() };
    let reply = Reply::json(&StakeList {
        alignment_length: sure(round(design.alignment.length(), 4))?,
        start_chainage: sure(design.alignment.start_chainage)?,
        has_profile: design.profile.is_some(),
        rows,
        problems: design.problems,
        findings: findings(&ctx, &checked)?,
    })?;
    Ok(change.done(reply, History::Silent("nothing is saved"), Events::Silent("nothing is saved")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn follows_the_grades_and_the_curve() {
        let pvi = |chainage, level, curve_length| Pvi { chainage, level, curve_length };
        let profile = Profile::new(vec![pvi(0.0, 10.0, 0.0), pvi(100.0, 12.0, 40.0), pvi(200.0, 11.0, 0.0)]).unwrap();
        assert_eq!(profile.level_at(50.0), Some(11.0));
        assert_eq!(profile.level_at(100.0).map(|level| round(level, 4)), Some(11.85));
        assert_eq!(profile.level_at(201.0), None);
        assert!(Profile::new(vec![pvi(0.0, 1.0, 0.0)]).is_err());
    }

    #[test]
    fn joins_what_lies_together() {
        assert_eq!(stretches(&[0.0, 20.0, 40.0, 100.0], 20.0), [(0.0, 40.0), (100.0, 100.0)]);
    }
}
