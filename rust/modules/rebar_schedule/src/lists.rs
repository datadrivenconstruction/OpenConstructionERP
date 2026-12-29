//! The imported files and their shapes.

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Rule, Stop, ask, moment, projects,
    stored::{self, Fraction, Id, Record, failed},
};
use serde::Serialize;
use sqlx::PgPool;

use crate::page;

macro_rules! import_row {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.filename, t.content_sha256, t.encoding, t.record_count, \
             t.total_weight_kg::text AS total_weight_kg, t.validation_status, t.error_count, t.warning_count, \
             t.created_by, ",
            moment!("t.created_at"),
            " AS created_at FROM oe_rebar_schedule_import t"
        )
    };
}

#[derive(Serialize, sqlx::FromRow)]
struct Import {
    id: Id,
    project_id: Id,
    filename: String,
    content_sha256: String,
    encoding: String,
    record_count: i32,
    total_weight_kg: Option<String>,
    validation_status: String,
    error_count: i32,
    warning_count: i32,
    created_by: Option<String>,
    created_at: String,
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

/// What the list of imports reads from its query, checked before the project, as in Python.
pub(crate) fn imports_page(ctx: &Ctx) -> Result<(PageQuery, Option<&str>), Stop> {
    Ok((page(ctx, 50, 200)?, ask::text(ctx, "validation_status", 0, 16)?))
}

pub(crate) async fn imports(ctx: Ctx, _: Principal) -> Outcome {
    const LISTED: &str = concat!(
        import_row!(),
        " WHERE t.project_id = $1 AND ($2::text IS NULL OR t.validation_status = $2) \
         ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4"
    );
    let project = ctx.project()?;
    let (page, status) = imports_page(&ctx)?;
    let count = "SELECT count(*) FROM oe_rebar_schedule_import \
                 WHERE project_id = $1 AND ($2::text IS NULL OR validation_status = $2)";
    let total: i64 = sqlx::query_scalar(count).bind(project).bind(status).fetch_one(&ctx.pool).await?;
    let items: Vec<Import> = sqlx::query_as(LISTED)
        .bind(project)
        .bind(status)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

/// The import of the path, after its project has been checked.
async fn found(pool: &PgPool, ctx: &Ctx, user: &Principal) -> Result<Import, Stop> {
    const ONE: &str = concat!(import_row!(), " WHERE t.id = $1");
    let row: Option<Import> =
        sqlx::query_as(ONE).bind(ctx.id("import_id")?).fetch_optional(pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such import, which Python words itself"))?;
    projects::check(pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

pub(crate) async fn import(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&found(&ctx.pool, &ctx, &user).await?)
}

#[derive(sqlx::FromRow)]
struct ShapeRow {
    id: Id,
    import_id: Id,
    project_id: Id,
    line_no: i32,
    super_group: String,
    project_ref: Option<String>,
    drawing_ref: Option<String>,
    drawing_index: Option<String>,
    position: Option<String>,
    length_mm: Option<String>,
    quantity: Option<i32>,
    weight_kg: Option<String>,
    diameter_mm: Option<String>,
    steel_grade: Option<String>,
    bending_roller_mm: Option<String>,
    mesh_type: Option<String>,
    width_mm: Option<String>,
    height_mm: Option<String>,
    layer: Option<i32>,
    stagger_group: Option<String>,
    geometry: Option<String>,
    block_layout: Option<String>,
    checksum_ok: bool,
    raw: String,
}

#[derive(Serialize)]
struct Shape {
    id: String,
    import_id: String,
    project_id: String,
    line_no: i32,
    super_group: String,
    project_ref: Option<String>,
    drawing_ref: Option<String>,
    drawing_index: Option<String>,
    position: Option<String>,
    length_mm: Option<String>,
    quantity: Option<i32>,
    weight_kg: Option<String>,
    diameter_mm: Option<String>,
    steel_grade: Option<String>,
    bending_roller_mm: Option<String>,
    mesh_type: Option<String>,
    width_mm: Option<String>,
    height_mm: Option<String>,
    layer: Option<i32>,
    stagger_group: Option<String>,
    geometry: Option<Record>,
    block_layout: Option<String>,
    checksum_ok: bool,
    raw: String,
}

fn shape(row: ShapeRow) -> Result<Shape, Stop> {
    let geometry = match row.geometry.as_deref() {
        None => None,
        Some(text) => stored::read::<Option<Record>>(text).ok_or(Stop::Forward("a geometry of another shape"))?,
    };
    Ok(Shape {
        id: row.id.0,
        import_id: row.import_id.0,
        project_id: row.project_id.0,
        line_no: row.line_no,
        super_group: row.super_group,
        project_ref: row.project_ref,
        drawing_ref: row.drawing_ref,
        drawing_index: row.drawing_index,
        position: row.position,
        length_mm: row.length_mm,
        quantity: row.quantity,
        weight_kg: row.weight_kg,
        diameter_mm: row.diameter_mm,
        steel_grade: row.steel_grade,
        bending_roller_mm: row.bending_roller_mm,
        mesh_type: row.mesh_type,
        width_mm: row.width_mm,
        height_mm: row.height_mm,
        layer: row.layer,
        stagger_group: row.stagger_group,
        geometry,
        block_layout: row.block_layout,
        checksum_ok: row.checksum_ok,
        raw: row.raw,
    })
}

const SHAPES: &str = "\
    SELECT id, import_id, project_id, line_no, super_group, project_ref, drawing_ref, drawing_index, position, \
           length_mm::text AS length_mm, quantity, weight_kg::text AS weight_kg, diameter_mm::text AS diameter_mm, \
           steel_grade, bending_roller_mm::text AS bending_roller_mm, mesh_type, width_mm::text AS width_mm, \
           height_mm::text AS height_mm, layer, stagger_group, geometry::text AS geometry, block_layout, \
           checksum_ok, raw \
      FROM oe_rebar_shape \
     WHERE import_id = $1 AND ($2::text IS NULL OR super_group = $2) \
     ORDER BY line_no, id LIMIT $3 OFFSET $4";

pub(crate) async fn shapes(ctx: Ctx, user: Principal) -> Outcome {
    let page = page(&ctx, 200, 1000)?;
    let group = ask::text(&ctx, "super_group", 0, 4)?;
    let import = found(&ctx.pool, &ctx, &user).await?;
    let count = "SELECT count(*) FROM oe_rebar_shape \
                 WHERE import_id = $1 AND ($2::text IS NULL OR super_group = $2)";
    let total: i64 = sqlx::query_scalar(count).bind(&import.id.0).bind(group).fetch_one(&ctx.pool).await?;
    let rows: Vec<ShapeRow> = sqlx::query_as(SHAPES)
        .bind(&import.id.0)
        .bind(group)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows.into_iter().map(shape).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

#[derive(Serialize, sqlx::FromRow)]
struct Cut {
    diameter_mm: String,
    bars: i64,
    weight_kg: Fraction,
}

const CUTTING: &str = "\
    SELECT diameter_mm::text AS diameter_mm, COALESCE(sum(quantity), 0)::bigint AS bars, \
           COALESCE(sum(quantity * weight_kg), 0)::float8 AS weight_kg \
      FROM oe_rebar_shape WHERE import_id = $1 AND diameter_mm IS NOT NULL \
     GROUP BY oe_rebar_shape.diameter_mm ORDER BY oe_rebar_shape.diameter_mm";

pub(crate) async fn cutting(ctx: Ctx, user: Principal) -> Outcome {
    let import = found(&ctx.pool, &ctx, &user).await?;
    let rows: Vec<Cut> = sqlx::query_as(CUTTING).bind(&import.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
