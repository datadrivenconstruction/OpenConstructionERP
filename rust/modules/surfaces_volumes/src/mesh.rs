//! The points and triangles of a surface, for the plan.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, projects,
    stored::{Fraction, Id, failed, plain},
};
use serde::Serialize;

/// More triangles than this the plan does not draw, and Python refuses.
const MOST: usize = 120_000;
const SHAPE: Stop = Stop::Forward("a stored mesh of another shape");

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    project_id: String,
    vertices: String,
    faces: String,
    z_min: Option<Fraction>,
    z_max: Option<Fraction>,
}

#[derive(Serialize)]
struct Mesh {
    surface_id: Id,
    vertices: Vec<[f64; 3]>,
    faces: Vec<[i64; 3]>,
    z_min: Option<Fraction>,
    z_max: Option<Fraction>,
}

pub async fn mesh(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(
        "SELECT id, project_id, vertices::text AS vertices, faces::text AS faces, \
         z_min::float8 AS z_min, z_max::float8 AS z_max FROM oe_survey_surface WHERE id = $1",
    )
    .bind(ctx.id("surface_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    let faces: Option<Vec<[i64; 3]>> = serde_json::from_str(&row.faces).map_err(|_| SHAPE)?;
    let faces = faces.unwrap_or_default();
    if faces.len() > MOST {
        return Err(Stop::Forward("more triangles than the plan draws"));
    }
    let vertices: Option<Vec<[f64; 3]>> = serde_json::from_str(&row.vertices).map_err(|_| SHAPE)?;
    let vertices = vertices.unwrap_or_default();
    if !vertices.iter().flatten().copied().all(plain) {
        return Err(SHAPE);
    }
    Reply::json(&Mesh { surface_id: row.id, vertices, faces, z_min: row.z_min, z_max: row.z_max })
}
