//! One point with where it came from and what uses it, and what a survey record is linked to.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, moment, projects,
    stored::{Fraction, Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgConnection;

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct UsedBy {
    kind: String,
    code: String,
    name: String,
    pub(crate) locked: bool,
}

#[derive(sqlx::FromRow)]
struct Row {
    project_id: String,
    id: Id,
    point_set_id: Id,
    point_id: String,
    e: Fraction,
    n: Fraction,
    z: Option<Fraction>,
    code: String,
    kind: String,
    sigma: Option<Fraction>,
    description: String,
    source_line: Option<i32>,
    set_name: String,
    source_filename: String,
    survey_date: Option<String>,
    stored_epsg: Option<i32>,
    created_at: String,
    updated_at: String,
}

/// `PointDetail`.
#[derive(Serialize)]
pub(crate) struct Detail {
    id: Id,
    point_set_id: Id,
    point_id: String,
    e: Fraction,
    n: Fraction,
    z: Option<Fraction>,
    code: String,
    kind: String,
    sigma: Option<Fraction>,
    description: String,
    /// Always empty: `RegisterService.detail` does not pass the stored method on.
    method: &'static str,
    set_name: String,
    source_filename: String,
    source_line: Option<i32>,
    survey_date: Option<String>,
    stored_epsg: Option<i32>,
    created_at: String,
    updated_at: String,
    used_by: Vec<UsedBy>,
    locked: bool,
}

/// A surface or volume that is confirmed or sent locks its points.
const SURFACES: &str = "SELECT s.id, s.code, s.name, v.code, v.name, v.status IN ('confirmed', 'sent') \
    FROM oe_survey_surface s \
    LEFT JOIN oe_survey_volume v ON v.base_surface_id = s.id OR v.compare_surface_id = s.id \
    WHERE s.point_set_id = $1";

pub(crate) async fn used_by(ctx: &Ctx, point_set: &str) -> Result<Vec<UsedBy>, Stop> {
    type Found = (String, String, String, Option<String>, Option<String>, Option<bool>);
    let rows: Vec<Found> = sqlx::query_as(SURFACES).bind(point_set).fetch_all(&ctx.pool).await?;
    let mut surfaces: Vec<&str> = Vec::new();
    for row in &rows {
        if !surfaces.contains(&row.0.as_str()) {
            surfaces.push(&row.0);
        }
    }
    let mut used = Vec::new();
    for id in surfaces {
        let of_surface: Vec<&Found> = rows.iter().filter(|row| row.0 == id).collect();
        let locked = of_surface.iter().any(|row| row.5 == Some(true));
        used.push(UsedBy {
            kind: "surface".into(),
            code: of_surface[0].1.clone(),
            name: of_surface[0].2.clone(),
            locked,
        });
        for row in of_surface {
            if let (Some(code), Some(name)) = (&row.3, &row.4) {
                let locked = row.5 == Some(true);
                used.push(UsedBy { kind: "volume".into(), code: code.clone(), name: name.clone(), locked });
            }
        }
    }
    Ok(used)
}

pub(crate) async fn point(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let row = read(&mut db, ctx.id("point_id")?).await?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    Reply::json(&of_row(&ctx, row).await?)
}

/// The point as the change sees it, which the user has already been let into.
pub(crate) async fn detail(ctx: &Ctx, db: &mut PgConnection, id: &str) -> Result<Detail, Stop> {
    let row = read(db, id).await?;
    of_row(ctx, row).await
}

async fn read(db: &mut PgConnection, id: &str) -> Result<Row, Stop> {
    let sql = concat!(
        "SELECT p.project_id, p.id, p.point_set_id, p.point_id, p.e::float8 AS e, p.n::float8 AS n, \
         p.z::float8 AS z, p.code, p.kind, p.sigma::float8 AS sigma, p.description, p.source_line, \
         s.name AS set_name, s.source_filename, to_char(s.survey_date, 'YYYY-MM-DD') AS survey_date, \
         s.stored_epsg, ",
        moment!("p.created_at"),
        " AS created_at, ",
        moment!("p.updated_at"),
        " AS updated_at FROM oe_survey_point p JOIN oe_survey_point_set s ON s.id = p.point_set_id WHERE p.id = $1"
    );
    let row: Option<Row> = sqlx::query_as(sql).bind(id).fetch_optional(db).await.map_err(failed)?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

async fn of_row(ctx: &Ctx, row: Row) -> Result<Detail, Stop> {
    let used_by = used_by(ctx, &row.point_set_id.0).await?;
    let locked = used_by.iter().any(|used| used.locked);
    Ok(Detail {
        id: row.id,
        point_set_id: row.point_set_id,
        point_id: row.point_id,
        e: row.e,
        n: row.n,
        z: row.z,
        code: row.code,
        kind: row.kind,
        sigma: row.sigma,
        description: row.description,
        method: "",
        set_name: row.set_name,
        source_filename: row.source_filename,
        source_line: row.source_line,
        survey_date: row.survey_date,
        stored_epsg: row.stored_epsg,
        created_at: row.created_at,
        updated_at: row.updated_at,
        used_by,
        locked,
    })
}

#[derive(Serialize)]
struct Entry {
    entry_id: String,
    diary_id: String,
    diary_date: String,
    title: String,
    crew: String,
    instrument: String,
    weather: String,
}

#[derive(Serialize)]
struct Document {
    reference_id: String,
    file_kind: String,
    file_id: String,
    label: String,
}

#[derive(Serialize)]
struct Links {
    kind: &'static str,
    target_id: String,
    diary: Vec<Entry>,
    documents: Vec<Document>,
}

/// `str(meta.get(name) or "")`, for the texts that the diary link stores there.
fn said(meta: Option<&Record>, name: &str) -> Result<String, Stop> {
    match meta.and_then(|meta| meta.get(name)) {
        Some(Value::String(text)) => Ok(text.clone()),
        Some(value) if oe_core::json::truthy(value) => Err(Stop::Forward("a stored value of another shape")),
        _ => Ok(String::new()),
    }
}

pub(crate) async fn traverse_links(ctx: Ctx, _: Principal) -> Outcome {
    links(ctx, "traverse", "oe_survey_traverse", "survey_traverse").await
}

pub(crate) async fn point_set_links(ctx: Ctx, _: Principal) -> Outcome {
    links(ctx, "point_set", "oe_survey_point_set", "survey_point_set").await
}

async fn links(ctx: Ctx, kind: &'static str, table: &str, target_type: &str) -> Outcome {
    let project = ctx.project()?;
    let target = ctx.id("target_id")?;
    let sql = format!("SELECT EXISTS (SELECT 1 FROM {table} WHERE id = $1 AND project_id = $2)");
    let found: bool =
        sqlx::query_scalar(sqlx::AssertSqlSafe(sql)).bind(target).bind(project).fetch_one(&ctx.pool).await?;
    if !found {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    type Said = (String, String, String, String, Option<Stored<Option<Record>>>);
    let entries: Vec<Said> = sqlx::query_as(
        "SELECT e.id, e.diary_id, d.diary_date, e.title, e.metadata::text FROM oe_daily_diary_entry e \
         JOIN oe_daily_diary_diary d ON d.id = e.diary_id \
         WHERE d.project_id = $1 AND e.source_module = 'survey_core' AND e.source_ref = $2 ORDER BY d.diary_date",
    )
    .bind(project)
    .bind(target)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut diary = Vec::with_capacity(entries.len());
    for (entry_id, diary_id, diary_date, title, meta) in entries {
        let meta = meta.and_then(|stored| stored.0);
        diary.push(Entry {
            entry_id,
            diary_id,
            diary_date,
            title,
            crew: said(meta.as_ref(), "crew")?,
            instrument: said(meta.as_ref(), "instrument")?,
            weather: said(meta.as_ref(), "weather")?,
        });
    }
    let references: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id, file_kind, file_id FROM oe_file_reference \
         WHERE project_id = $1 AND target_type = $2 AND target_id = $3 ORDER BY created_at",
    )
    .bind(project)
    .bind(target_type)
    .bind(target)
    .fetch_all(&ctx.pool)
    .await?;
    let of_kind =
        |kind: &str| -> Vec<String> { references.iter().filter(|r| r.1 == kind).map(|r| r.2.clone()).collect() };
    let mut names: HashMap<String, String> =
        sqlx::query_as::<_, (String, String)>("SELECT id, name FROM oe_documents_document WHERE id = ANY($1)")
            .bind(of_kind("document"))
            .fetch_all(&ctx.pool)
            .await?
            .into_iter()
            .collect();
    let photos = sqlx::query_as::<_, (String, String)>(
        "SELECT id, COALESCE(NULLIF(caption, ''), filename) FROM oe_documents_photo WHERE id = ANY($1)",
    )
    .bind(of_kind("photo"))
    .fetch_all(&ctx.pool)
    .await?;
    names.extend(photos);
    let documents = references
        .into_iter()
        .map(|(reference_id, file_kind, file_id)| {
            let label = names.get(&file_id).cloned().unwrap_or_default();
            Document { reference_id, file_kind, file_id, label }
        })
        .collect();
    Reply::json(&Links { kind, target_id: target.to_owned(), diary, documents })
}
