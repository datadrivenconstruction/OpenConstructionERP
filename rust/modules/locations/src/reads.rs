//! The location policy of a project, the zones under a point of a sheet, and where model elements are.

use std::collections::HashMap;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, stored::failed, text::py_strip};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::{Location, tree};

/// The presets that ask for evidence of progress, as `location_presets.json` holds them.
const PRESETS: &str = include_str!("../../../../backend/app/core/country_data/location_presets.json");

#[derive(Serialize, FromRow)]
pub(crate) struct Settings {
    pub project_id: String,
    pub preset: String,
    pub require_progress_evidence: bool,
    pub auto_writeback: bool,
}

pub(crate) const SETTINGS: &str = "SELECT project_id::text, preset, require_progress_evidence, auto_writeback \
     FROM oe_locations_settings WHERE project_id = $1";

pub(crate) fn presets() -> Result<Map<String, Value>, Stop> {
    let mut presets: Map<String, Value> =
        serde_json::from_str(PRESETS).map_err(|_| Stop::Forward("presets Rust cannot read"))?;
    presets.retain(|code, _| !code.starts_with('_'));
    Ok(presets)
}

pub(crate) async fn settings(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let saved: Option<Settings> = sqlx::query_as(SETTINGS).bind(project).fetch_optional(&ctx.pool).await?;
    match saved {
        Some(saved) => Reply::json(&saved),
        None => Reply::json(&unsaved(&ctx, project).await?),
    }
}

/// What holds until somebody saves a policy: the preset of the project's country.
pub(crate) async fn unsaved(ctx: &Ctx, project: &str) -> Result<Settings, Stop> {
    let country: Option<Option<String>> =
        sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    let mut country = country.flatten().unwrap_or_default().to_uppercase();
    if country == "UK" {
        "GB".clone_into(&mut country);
    }
    let presets = presets()?;
    let preset: &str = if presets.contains_key(&country) { &country } else { "iso19650" };
    let evidence = presets.get(preset).and_then(|p| p.get("require_progress_evidence")).and_then(Value::as_bool);
    Ok(Settings {
        project_id: project.to_owned(),
        preset: preset.to_owned(),
        require_progress_evidence: evidence.unwrap_or(false),
        auto_writeback: false,
    })
}

const EPS: f64 = 1e-9;

fn on_segment((px, py): (f64, f64), (ax, ay): (f64, f64), (bx, by): (f64, f64)) -> bool {
    let cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax);
    let scale = (bx - ax).abs().max((by - ay).abs()).max(1.0);
    cross.abs() <= EPS * scale
        && ax.min(bx) - EPS <= px
        && px <= ax.max(bx) + EPS
        && ay.min(by) - EPS <= py
        && py <= ay.max(by) + EPS
}

/// Ray casting on a simple ring; the boundary counts as inside.
fn inside(point: (f64, f64), ring: &[(f64, f64)]) -> bool {
    let ring = match ring {
        [first, .., last] if first == last => &ring[..ring.len() - 1],
        _ => ring,
    };
    if ring.len() < 3 {
        return false;
    }
    let (x, y) = point;
    let mut within = false;
    let mut before = ring[ring.len() - 1];
    for &(xi, yi) in ring {
        let (xj, yj) = before;
        if on_segment(point, (xi, yi), before) {
            return true;
        }
        if (yi > y) != (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi {
            within = !within;
        }
        before = (xi, yi);
    }
    within
}

/// Absolute area by the shoelace formula.
fn area(ring: &[(f64, f64)]) -> f64 {
    if ring.len() < 3 {
        return 0.0;
    }
    let mut total = 0.0;
    for (at, &(x1, y1)) in ring.iter().enumerate() {
        let (x2, y2) = ring[(at + 1) % ring.len()];
        total += x1 * y2 - x2 * y1;
    }
    total.abs() / 2.0
}

fn ring(polygon: &[Vec<f64>]) -> Result<Vec<(f64, f64)>, Stop> {
    let point = |p: &Vec<f64>| match p[..] {
        [x, y, ..] => Ok((x, y)),
        _ => Err(Stop::Forward("a stored shape Python reads its own way")),
    };
    polygon.iter().map(point).collect()
}

/// A share of the sheet written as plain digits, 0 to 1.
fn share(ctx: &Ctx, name: &str) -> Result<f64, Stop> {
    let plain = |v: &&str| v.len() <= 32 && v.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    let value = ctx.query(name).filter(plain).and_then(|v| v.parse::<f64>().ok());
    value.filter(|v| (0.0..=1.0).contains(v)).ok_or(Stop::Forward("Python judges this coordinate"))
}

/// How many parents of the location are in the tree.
fn depth(by_id: &HashMap<&str, Option<&str>>, id: &str) -> usize {
    let mut seen = vec![id];
    let mut current = id;
    while let Some(Some(parent)) = by_id.get(current) {
        if !by_id.contains_key(parent) || seen.contains(parent) {
            break;
        }
        seen.push(parent);
        current = parent;
    }
    seen.len() - 1
}

#[derive(Serialize)]
struct AtPoint<'a> {
    location: Option<&'a Location>,
    matches: Vec<&'a Location>,
}

pub(crate) async fn at_point(ctx: Ctx, _: Principal) -> Outcome {
    let document = ask::text(&ctx, "document_id", 1, 36)?.ok_or(Stop::Forward("Python asks for the sheet"))?;
    let page = ask::whole(&ctx, "page", 1, i64::MAX)?.unwrap_or(1);
    let (x, y) = (share(&ctx, "x")?, share(&ctx, "y")?);
    let rows = tree(&ctx, ctx.project()?).await?;
    let by_id: HashMap<&str, Option<&str>> =
        rows.iter().map(|row| (row.id.0.as_str(), row.parent_id.as_ref().map(|p| p.0.as_str()))).collect();
    let mut hits = Vec::new();
    for row in &rows {
        let on_sheet = row.sheet_document_id.as_deref() == Some(document);
        let Some(polygon) = row.polygon.as_ref().filter(|p| on_sheet && !p.is_empty()) else { continue };
        if i64::from(row.sheet_page.filter(|&p| p != 0).unwrap_or(1)) != page {
            continue;
        }
        let ring = ring(polygon)?;
        if inside((x, y), &ring) {
            hits.push((depth(&by_id, &row.id.0), area(&ring), row));
        }
    }
    hits.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.total_cmp(&b.1)).then_with(|| a.2.code.cmp(&b.2.code)));
    let matches: Vec<&Location> = hits.into_iter().map(|(_, _, row)| row).collect();
    Reply::json(&AtPoint { location: matches.first().copied(), matches })
}

fn rank(kind: &str) -> u8 {
    match kind {
        "building" => 1,
        "level" => 2,
        "zone" => 3,
        "room" | "grid_area" => 4,
        _ => 0,
    }
}

fn storey_key(storey: &str) -> String {
    py_strip(storey).to_lowercase()
}

pub(crate) async fn element_map(ctx: Ctx, _: Principal) -> Outcome {
    let model = ask::id(&ctx, "model_id")?;
    let project = ctx.project()?;
    let rows = tree(&ctx, project).await?;
    let mut out = Map::new();
    if rows.is_empty() {
        return Reply::json(&out);
    }
    let wanted: Vec<&str> = rows.iter().filter_map(|row| Some(row.bim_group_id.as_ref()?.0.as_str())).collect();
    let stored: Vec<(String, Option<String>)> = sqlx::query_as(
        "SELECT id::text, element_ids::text FROM oe_bim_element_group WHERE id = ANY($1) AND project_id = $2",
    )
    .bind(&wanted)
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut groups: HashMap<String, Vec<String>> = HashMap::new();
    for (id, members) in stored {
        let members: Option<Vec<String>> = serde_json::from_str(members.as_deref().unwrap_or("null"))
            .map_err(|_| Stop::Forward("a group Python reads its own way"))?;
        groups.insert(id, members.unwrap_or_default());
    }
    let (mut by_storey, mut explicit) =
        (HashMap::<String, Vec<&Location>>::new(), HashMap::<&str, Vec<&Location>>::new());
    for row in &rows {
        if let Some(storey) = row.bim_storey.as_deref().filter(|s| !s.is_empty()) {
            by_storey.entry(storey_key(storey)).or_default().push(row);
        }
        let grouped = row.bim_group_id.as_ref().and_then(|group| groups.get(&group.0));
        for element in row.bim_element_ids.0.iter().chain(grouped.into_iter().flatten()) {
            explicit.entry(element).or_default().push(row);
        }
    }
    let elements: Vec<(String, Option<String>)> = sqlx::query_as(
        "SELECT e.id::text, e.storey FROM oe_bim_element e JOIN oe_bim_model m ON m.id = e.model_id \
         WHERE m.project_id = $1 AND ($2::text IS NULL OR e.model_id = $2)",
    )
    .bind(project)
    .bind(model)
    .fetch_all(&ctx.pool)
    .await?;
    for (element, storey) in elements {
        let mut hits = explicit.get(element.as_str()).cloned().unwrap_or_default();
        if let Some(storey) = storey.filter(|s| !s.is_empty()) {
            hits.extend(by_storey.get(&storey_key(&storey)).into_iter().flatten().copied());
        }
        let mut once: Vec<&Location> = Vec::new();
        for hit in hits {
            if once.iter().all(|kept| kept.id.0 != hit.id.0) {
                once.push(hit);
            }
        }
        if once.is_empty() {
            continue;
        }
        once.sort_by_key(|hit| std::cmp::Reverse(rank(&hit.kind)));
        out.insert(element, once.iter().map(|hit| Value::from(hit.id.0.as_str())).collect());
    }
    Reply::json(&out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_triangle_as_the_python_geometry_reads_it() {
        let shape = [(0.5, 0.25), (1.0, 0.0), (1.0, 1.0)];
        assert!(inside((0.9, 0.4), &shape));
        assert!(inside((0.5, 0.25), &shape));
        assert!(!inside((0.2, 0.2), &shape));
        assert!((area(&shape) - 0.25).abs() < 1e-12);
    }
}
