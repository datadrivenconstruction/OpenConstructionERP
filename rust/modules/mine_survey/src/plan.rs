//! The mine plan: the outline of every blast block and the reconciliation of one period.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

pub(crate) fn routes(module: Module) -> Module {
    let shared = Access::Project { permission: Some("survey.read"), rule: Rule::Shared };
    module.get("mine_plan", "/api/v1/mine-survey/projects/{project_id}/plan", shared, State::On, plan)
}

type Pt = (f64, f64);

// ── Outline ──────────────────────────────────────────────────────────────────

/// `plan.convex_hull`: counter-clockwise, monotone chain.
fn convex_hull(points: &[Pt]) -> Vec<Pt> {
    let mut sorted = points.to_vec();
    sorted.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.total_cmp(&b.1)));
    sorted.dedup();
    if sorted.len() < 3 {
        return sorted;
    }
    let cross = |o: Pt, a: Pt, b: Pt| (a.0 - o.0) * (b.1 - o.1) - (a.1 - o.1) * (b.0 - o.0);
    let half = |points: &mut dyn Iterator<Item = &Pt>| {
        let mut chain: Vec<Pt> = Vec::new();
        for &p in points {
            while chain.len() >= 2 && cross(chain[chain.len() - 2], chain[chain.len() - 1], p) <= 0.0 {
                chain.pop();
            }
            chain.push(p);
        }
        chain.pop();
        chain
    };
    let mut hull = half(&mut sorted.iter());
    hull.extend(half(&mut sorted.iter().rev()));
    hull
}

/// `plan.hole_spacing`: the median distance to the nearest neighbour.
fn hole_spacing(points: &[Pt]) -> f64 {
    if points.len() < 2 {
        return 0.0;
    }
    let mut nearest: Vec<f64> = points
        .iter()
        .enumerate()
        .map(|(at, (x, y))| {
            let others = points.iter().enumerate().filter(|(other, _)| *other != at);
            others.map(|(_, (a, b))| (x - a).hypot(y - b)).fold(f64::INFINITY, f64::min)
        })
        .collect();
    nearest.sort_by(f64::total_cmp);
    let middle = nearest.len() / 2;
    if nearest.len() % 2 == 1 { nearest[middle] } else { (nearest[middle - 1] + nearest[middle]) / 2.0 }
}

/// `pad.mitre_directions`.
fn mitre_directions(points: &[Pt]) -> Vec<Pt> {
    let n = points.len();
    let normal = |a: Pt, b: Pt| {
        let (dx, dy) = (b.0 - a.0, b.1 - a.1);
        let length = dx.hypot(dy);
        let length = if length == 0.0 { 1.0 } else { length };
        (dy / length, -dx / length)
    };
    (0..n)
        .map(|i| {
            let (p0, p1, p2) = (points[(i + n - 1) % n], points[i], points[(i + 1) % n]);
            let (first, second) = (normal(p0, p1), normal(p1, p2));
            let sum = (first.0 + second.0, first.1 + second.1);
            let dot = sum.0 * first.0 + sum.1 * first.1;
            if dot < 1e-6 { second } else { (sum.0 / dot, sum.1 / dot) }
        })
        .collect()
}

/// `round(value, places)`. Next to a half the last digit of a distance may differ, so Python answers.
fn rounded(value: f64, places: usize) -> Result<f64, Stop> {
    let scaled = value * if places == 3 { 1e3 } else { 1e4 };
    if ((scaled - scaled.floor()) - 0.5).abs() < 1e-4 {
        return Err(Stop::Forward("a length next to a half"));
    }
    format!("{value:.places$}").parse().map_err(|_| Stop::Forward("a length that is no number"))
}

/// `plan.block_outline`, with the spacing rounded as the answer has it.
fn block_outline(collars: &[Pt]) -> Result<(Vec<Pt>, f64), Stop> {
    let hull = convex_hull(collars);
    let spacing = hole_spacing(collars);
    if hull.len() < 3 {
        return Ok((hull, rounded(spacing, 3)?));
    }
    let half = spacing / 2.0;
    let ring = hull
        .iter()
        .zip(mitre_directions(&hull))
        .map(|((x, y), (dx, dy))| Ok((rounded(x + dx * half, 4)?, rounded(y + dy * half, 4)?)))
        .collect::<Result<_, Stop>>()?;
    Ok((ring, rounded(spacing, 3)?))
}

// ── The answer ───────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct Block {
    pattern_id: Id,
    code: String,
    name: String,
    unit_id: Option<Id>,
    ring: Vec<Pt>,
    holes: Vec<Pt>,
    hole_spacing_m: f64,
}

#[derive(FromRow, Serialize)]
struct Period {
    id: Id,
    label: String,
    period_end: String,
}

#[derive(FromRow, Serialize)]
struct Row {
    entry_id: Id,
    unit_id: Id,
    unit_code: String,
    unit_name: String,
    unit_type: String,
    plan_m3: String,
    volume_id: Option<Id>,
    volume_code: String,
    base_surface_id: Option<Id>,
    compare_surface_id: Option<Id>,
    cut_m3: Option<String>,
    fill_m3: Option<String>,
    net_m3: Option<String>,
}

const ROWS: &str = "SELECT e.id AS entry_id, u.id AS unit_id, u.code AS unit_code, u.name AS unit_name, u.unit_type, \
     e.plan_m3::text AS plan_m3, v.id AS volume_id, COALESCE(v.code, '') AS volume_code, v.base_surface_id, \
     v.compare_surface_id, v.cut_m3::text AS cut_m3, v.fill_m3::text AS fill_m3, v.net_m3::text AS net_m3 \
     FROM oe_mine_period_entry e JOIN oe_mine_unit u ON u.id = e.unit_id AND u.project_id::text = $2 \
     LEFT JOIN oe_survey_volume v ON v.id = e.actual_volume_id WHERE e.period_id::text = $1 ORDER BY e.created_at";

async fn blocks(ctx: &Ctx, project: &str) -> Result<Vec<Block>, Stop> {
    let patterns: Vec<(String, String, String, Option<String>)> = sqlx::query_as(
        "SELECT id::text, code, name, unit_id::text FROM oe_mine_blast_pattern WHERE project_id::text = $1 \
         ORDER BY code",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut blocks = Vec::with_capacity(patterns.len());
    for (id, code, name, unit) in patterns {
        let holes: Vec<Pt> = sqlx::query_as(
            "SELECT design_e::float8, design_n::float8 FROM oe_mine_blast_hole WHERE pattern_id::text = $1 \
             ORDER BY hole_id",
        )
        .bind(&id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        let (ring, hole_spacing_m) = block_outline(&holes)?;
        blocks.push(Block { pattern_id: Id(id), code, name, unit_id: unit.map(Id), ring, holes, hole_spacing_m });
    }
    Ok(blocks)
}

async fn plan(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.id("project_id")?;
    let asked = ask::id(&ctx, "period_id")?;
    let periods: Vec<Period> = sqlx::query_as(
        "SELECT id, label, to_char(period_end, 'YYYY-MM-DD') AS period_end FROM oe_mine_period \
         WHERE project_id::text = $1 ORDER BY period_start DESC",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let period = match asked {
        Some(asked) => Some(
            periods
                .iter()
                .find(|period| period.id.0 == asked)
                .ok_or(Stop::Forward("no such period, which Python says in its own words"))?,
        ),
        None => periods.first(),
    };
    let period_id = period.map(|period| period.id.0.clone());
    let reconciliation: Vec<Row> = match &period_id {
        Some(period) => sqlx::query_as(ROWS).bind(period).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?,
        None => Vec::new(),
    };
    let pit = reconciliation.iter().rev().find_map(|row| row.compare_surface_id.as_ref().map(|id| id.0.clone()));
    #[derive(Serialize)]
    struct Plan {
        periods: Vec<Period>,
        period_id: Option<String>,
        blast_blocks: Vec<Block>,
        reconciliation: Vec<Row>,
        pit_surface_id: Option<String>,
    }
    let blast_blocks = blocks(&ctx, project).await?;
    Reply::json(&Plan { periods, period_id, blast_blocks, reconciliation, pit_surface_id: pit })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `plan.block_outline` of a square of 4 m with a hole in its middle: spacing 2.83, the
    /// nearest neighbour of every corner being the middle.
    #[test]
    fn outlines_a_block() {
        let holes = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0), (2.0, 2.0)];
        let (ring, spacing) = block_outline(&holes).ok().unwrap_or_default();
        assert_eq!(spacing, 2.828);
        assert_eq!(
            format!("{ring:?}"),
            "[(-1.4142, -1.4142), (5.4142, -1.4142), (5.4142, 5.4142), (-1.4142, 5.4142)]"
        );
    }
}
