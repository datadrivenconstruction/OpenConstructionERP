//! The alignment and the profile of a LandXML file, `design_io.py`.

use oe_core::{Stop, num::float_of, text::py_strip};

use crate::{
    geometry::{Alignment, Element, Point, Spiral},
    road::{Profile, Pvi},
    xml::{self, Node},
};

/// Python refuses such a file, in its own words.
const NONE: Stop = Stop::Forward("a file without an alignment");

/// What a file says beside its points, which a stake list does not use.
pub struct Design {
    pub name: String,
    pub alignment: Alignment,
    pub profile: Option<Profile>,
    pub problems: Vec<String>,
    /// The numbers of the spirals that lack a length, a radius or a direction.
    pub skipped: Vec<usize>,
}

/// `float(text)`, or nothing where Python refuses it. What is not finite is Python's.
pub fn float(text: &str) -> Result<Option<f64>, Stop> {
    let read = float_of(text)?;
    if read.is_none() && py_strip(text).parse::<f64>().is_ok() {
        return Err(Stop::Forward("a number without end"));
    }
    Ok(read)
}

/// "N E [Z]" as (E, N).
fn place(text: &str) -> Result<Option<Point>, Stop> {
    let mut values = Vec::new();
    for part in text.split_whitespace().take(3) {
        let Some(value) = float(part)? else { return Ok(None) };
        values.push(value);
    }
    Ok((values.len() >= 2).then(|| (values[1], values[0])))
}

fn point(node: &Node, name: &str) -> Result<Option<Point>, Stop> {
    node.of(name).next().map_or(Ok(None), |found| place(&found.text))
}

/// A number of an attribute. The inner nothing is `INF`.
fn attribute(node: &Node, name: &str) -> Result<Option<Option<f64>>, Stop> {
    let text = py_strip(node.get(name).unwrap_or_default());
    if text.is_empty() {
        return Ok(None);
    }
    if text.eq_ignore_ascii_case("inf") || text.eq_ignore_ascii_case("infinity") {
        return Ok(Some(None));
    }
    Ok(float(text)?.map(Some))
}

fn length(node: &Node) -> Result<f64, Stop> {
    match attribute(node, "length")? {
        Some(None) => Err(Stop::Forward("a curve without end")),
        Some(Some(length)) => Ok(length),
        None => Ok(0.0),
    }
}

/// `(value or default).lower()`
fn lower(node: &Node, name: &str, default: &str) -> String {
    node.get(name).filter(|value| !value.is_empty()).unwrap_or(default).to_lowercase()
}

pub fn read(text: &str, wanted: &str) -> Result<Design, Stop> {
    let root = xml::read(text)?;
    if root.tag != "LandXML" {
        return Err(NONE);
    }
    let mut problems = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for node in root.of("CgPoints").flat_map(|group| group.of("CgPoint")) {
        let name = [node.get("name"), node.get("oID")].into_iter().flatten().find(|name| !name.is_empty());
        let name = py_strip(name.unwrap_or_default());
        if name.is_empty() || place(&node.text)?.is_none() {
            problems.push("CgPoint without a name or coordinates".to_owned());
        } else if !seen.insert(name) {
            problems.push("point id used twice; first kept".to_owned());
        }
    }
    let (mut alignment, mut profile, mut skipped, mut called) = (None, None, Vec::new(), "");
    for node in root.of("Alignments").flat_map(|group| group.of("Alignment")) {
        let name = node.get("name").unwrap_or_default();
        if alignment.is_none() && (wanted.is_empty() || name == wanted) {
            alignment = line(node, name, &mut problems, &mut skipped)?;
            profile = levels(node, &mut problems)?;
            called = name;
        }
    }
    Ok(Design { name: called.to_owned(), alignment: alignment.ok_or(NONE)?, profile, problems, skipped })
}

fn line(
    node: &Node,
    name: &str,
    problems: &mut Vec<String>,
    skipped: &mut Vec<usize>,
) -> Result<Option<Alignment>, Stop> {
    let mut elements: Vec<Element> = Vec::new();
    let all = node.of("CoordGeom").flat_map(|geometry| &geometry.children);
    for (number, part) in (1..).zip(all) {
        let (start, end) = (point(part, "Start")?, point(part, "End")?);
        let center = if part.tag == "Curve" { point(part, "Center")? } else { None };
        match (part.tag.as_str(), start, end, center) {
            ("Line", Some(start), Some(end), _) => elements.push(Element::Line { start, end }),
            ("Curve", Some(start), Some(end), Some(center)) => {
                elements.push(Element::Arc { start, center, end, ccw: lower(part, "rot", "ccw") != "cw" });
            }
            ("Spiral", ..) => match spiral(part, start, elements.last())? {
                Some(spiral) => elements.push(Element::Spiral(spiral)),
                None => {
                    problems
                        .push(format!("SRV-071: {name} element {number}: Spiral parameter missing; element skipped"));
                    skipped.push(number);
                }
            },
            (kind, ..) => {
                problems.push(format!("alignment {name}: {kind} element skipped (lines, arcs and spirals only)"));
            }
        }
    }
    if elements.is_empty() {
        problems.push(format!("alignment {name} has no line or arc"));
        return Ok(None);
    }
    let start_chainage = float(node.get("staStart").unwrap_or_default())?.unwrap_or(0.0);
    Ok(Some(Alignment { elements, start_chainage }))
}

fn spiral(node: &Node, start: Option<Point>, before: Option<&Element>) -> Result<Option<Spiral>, Stop> {
    let length = length(node)?;
    let radii = (attribute(node, "radiusStart")?, attribute(node, "radiusEnd")?);
    let (Some(start), (Some(radius_start), Some(radius_end))) = (start, radii) else { return Ok(None) };
    if length <= 0.0 || lower(node, "spiType", "clothoid") != "clothoid" {
        return Ok(None);
    }
    if length > 100_000.0 {
        return Err(Stop::Forward("a spiral of more than a hundred kilometres"));
    }
    let azimuth_deg = match (point(node, "PI")?, before) {
        (Some(pi), _) if pi != start => (pi.0 - start.0).atan2(pi.1 - start.1).to_degrees(),
        (_, Some(before)) => before.tangent_out(),
        _ => return Ok(None),
    };
    let ccw = lower(node, "rot", "ccw") != "cw";
    Ok(Some(Spiral { start, azimuth_deg, length, radius_start, radius_end, ccw }))
}

/// The first profile of an alignment.
fn levels(node: &Node, problems: &mut Vec<String>) -> Result<Option<Profile>, Stop> {
    let Some(profile) = node.of("Profile").flat_map(|profile| profile.of("ProfAlign")).next() else { return Ok(None) };
    let label = profile.get("name").unwrap_or_default();
    let mut pvis = Vec::new();
    for part in &profile.children {
        let kind = &part.tag;
        let mut values = part.text.split_whitespace().map(float);
        // Python reads the level only where the station is a number.
        let chainage = values.next().transpose()?.flatten();
        let level = if chainage.is_some() { values.next().transpose()?.flatten() } else { None };
        let (Some(chainage), Some(level)) = (chainage, level) else {
            problems.push(format!("profile {label}: {kind} without station and level"));
            continue;
        };
        let curve_length = if kind == "ParaCurve" { length(part)? } else { 0.0 };
        if kind != "ParaCurve" && kind != "PVI" {
            problems.push(format!("profile {label}: {kind} read as a PVI without a curve"));
        }
        pvis.push(Pvi { chainage, level, curve_length });
    }
    Ok(match Profile::new(pvis) {
        Ok(profile) => Some(profile),
        Err(problem) => {
            problems.push(problem.to_owned());
            None
        }
    })
}
