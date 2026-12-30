//! Production norms with the materials each one consumes.

mod gated;
mod rules;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Finding, Module, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use sqlx::{PgConnection, PgExecutor};

#[must_use]
pub fn module() -> Module {
    let library = Access::NoProject { permission: None, reason: "a norm belongs to no project" };
    let permission = |name| Access::NoProject { permission: Some(name), reason: "a norm belongs to no project" };
    let (read, edit) = (permission("norm_expansion.read"), permission("norm_expansion.write"));
    let manage = permission("norm_expansion.manage");
    Module::new("norm_expansion")
        .get("list_norms", "/api/v1/norm-expansion/norms/", Access::SignedIn, State::On, list_norms)
        .get("get_norm", "/api/v1/norm-expansion/norms/{norm_id}", library, State::On, get_norm)
        .write_body("create_norm", Method::POST, "/api/v1/norm-expansion/norms/", edit, State::On, gated::create_norm)
        .write_body(
            "update_norm",
            Method::PATCH,
            "/api/v1/norm-expansion/norms/{norm_id}",
            edit,
            State::On,
            gated::update_norm,
        )
        .write(
            "delete_norm",
            Method::DELETE,
            "/api/v1/norm-expansion/norms/{norm_id}",
            manage,
            State::On,
            write::delete_norm,
        )
        .write_body(
            "add_material",
            Method::POST,
            "/api/v1/norm-expansion/norms/{norm_id}/materials/",
            edit,
            State::On,
            write::add_material,
        )
        .write(
            "delete_material",
            Method::DELETE,
            "/api/v1/norm-expansion/materials/{material_id}",
            edit,
            State::On,
            write::delete_material,
        )
        .write_body("expand_one", Method::POST, "/api/v1/norm-expansion/expand", read, State::On, write::expand_one)
        .write_body(
            "expand_batch",
            Method::POST,
            "/api/v1/norm-expansion/expand-batch",
            read,
            State::On,
            write::expand_batch,
        )
}

#[derive(sqlx::FromRow, Serialize)]
struct Material {
    id: Id,
    norm_id: Id,
    name: String,
    unit: String,
    qty_per_unit: String,
    sort_order: i32,
    created_at: String,
    updated_at: String,
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    work_key: String,
    name: String,
    unit: String,
    category: String,
    labor_hours_per_unit: String,
    machine_hours_per_unit: String,
    notes: String,
    is_active: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Norm {
    id: String,
    work_key: String,
    name: String,
    unit: String,
    category: String,
    labor_hours_per_unit: String,
    machine_hours_per_unit: String,
    notes: String,
    is_active: bool,
    materials: Vec<Material>,
    created_at: String,
    updated_at: String,
    /// Only a write fills it.
    validation_warnings: Vec<Finding>,
}

macro_rules! norm {
    ($rest:literal) => {
        concat!(
            "SELECT n.id::text AS id, n.work_key, n.name, n.unit, n.category, ",
            "n.labor_hours_per_unit::text AS labor_hours_per_unit, ",
            "n.machine_hours_per_unit::text AS machine_hours_per_unit, n.notes, n.is_active, ",
            oe_core::moment!("n.created_at"),
            " AS created_at, ",
            oe_core::moment!("n.updated_at"),
            " AS updated_at FROM oe_norm_expansion_norm n ",
            $rest
        )
    };
}

async fn with_materials(db: impl PgExecutor<'_>, rows: Vec<Row>) -> Result<Vec<Norm>, Stop> {
    let ids: Vec<&str> = rows.iter().map(|row| row.id.as_str()).collect();
    let mut materials: Vec<Material> = sqlx::query_as(concat!(
        "SELECT m.id, m.norm_id, m.name, m.unit, m.qty_per_unit::text AS qty_per_unit, m.sort_order, ",
        oe_core::moment!("m.created_at"),
        " AS created_at, ",
        oe_core::moment!("m.updated_at"),
        " AS updated_at FROM oe_norm_expansion_material m WHERE m.norm_id::text = ANY($1) ORDER BY m.sort_order"
    ))
    .bind(&ids)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    Ok(rows
        .into_iter()
        .map(|row| {
            let (own, rest) = std::mem::take(&mut materials).into_iter().partition(|m| m.norm_id.0 == row.id);
            materials = rest;
            Norm {
                id: row.id,
                work_key: row.work_key,
                name: row.name,
                unit: row.unit,
                category: row.category,
                labor_hours_per_unit: row.labor_hours_per_unit,
                machine_hours_per_unit: row.machine_hours_per_unit,
                notes: row.notes,
                is_active: row.is_active,
                materials: own,
                created_at: row.created_at,
                updated_at: row.updated_at,
                validation_warnings: Vec::new(),
            }
        })
        .collect())
}

async fn row(db: impl PgExecutor<'_>, id: &str) -> Result<Vec<Row>, Stop> {
    sqlx::query_as(norm!("WHERE n.id::text = $1")).bind(id).fetch_all(db).await.map_err(failed)
}

/// The norm inside a change.
async fn stored_norm(db: &mut PgConnection, id: &str) -> Result<Option<Norm>, Stop> {
    let rows = row(&mut *db, id).await?;
    Ok(with_materials(db, rows).await?.pop())
}

async fn list_norms(ctx: Ctx, _: Principal) -> Outcome {
    let like = ctx.query("q").filter(|q| !q.is_empty()).map(|q| format!("%{}%", py_strip(q).to_lowercase()));
    if like.as_deref().is_some_and(|like| like.contains(['\\', '\0'])) {
        return Err(Stop::Forward("a search that the database may refuse"));
    }
    let category = ctx.query("category").filter(|category| !category.is_empty());
    let active = ask::flag(&ctx, "active_only")?.unwrap_or(false);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let rows: Vec<Row> = sqlx::query_as(norm!(
        "WHERE ($1::text IS NULL OR lower(n.work_key) LIKE $1 OR lower(n.name) LIKE $1) \
         AND ($2::text IS NULL OR n.category = $2) AND (NOT $3 OR n.is_active) \
         ORDER BY n.created_at DESC OFFSET $4 LIMIT $5"
    ))
    .bind(like)
    .bind(category)
    .bind(active)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&with_materials(&ctx.pool, rows).await?)
}

async fn get_norm(ctx: Ctx, _: Principal) -> Outcome {
    let rows = row(&ctx.pool, ctx.id("norm_id")?).await?;
    let norm = with_materials(&ctx.pool, rows).await?.pop();
    Reply::json(&norm.ok_or(Stop::Forward("no such norm, which Python says"))?)
}
