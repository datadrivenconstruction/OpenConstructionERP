//! Activity code dictionaries, user-defined fields and weighted progress steps.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, json, projects,
    stored::{Id, failed},
};
use serde::Serialize;

use super::opened;

#[derive(Serialize, sqlx::FromRow)]
struct Dictionary {
    id: Id,
    project_id: Option<Id>,
    is_library: bool,
    name: String,
    description: String,
    color_band: bool,
    sort_order: i32,
}

macro_rules! dictionaries {
    ($rest:literal) => {
        concat!(
            "SELECT d.id, d.project_id, d.is_library, d.name, d.description, d.color_band, d.sort_order \
             FROM oe_schedule_code_dictionary d ",
            $rest
        )
    };
}

async fn open_project<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let project = ctx.id("project_id")?;
    projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    Ok(project)
}

pub async fn list_code_dictionaries(ctx: Ctx, user: Principal) -> Outcome {
    let project = open_project(&ctx, &user).await?;
    let rows: Vec<Dictionary> =
        sqlx::query_as(dictionaries!("WHERE d.project_id = $1 ORDER BY d.sort_order, d.name, d.id"))
            .bind(project)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&rows)
}

pub async fn list_library_dictionaries(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Dictionary> = sqlx::query_as(dictionaries!("WHERE d.is_library IS TRUE ORDER BY d.name, d.id"))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
struct CodeValue {
    id: Id,
    dictionary_id: Id,
    parent_id: Option<Id>,
    code: String,
    label: String,
    color: String,
    depth: i32,
    sort_order: i32,
}

pub async fn list_code_values(ctx: Ctx, user: Principal) -> Outcome {
    let dictionary = ctx.id("dict_id")?;
    let project: Option<Option<String>> =
        sqlx::query_scalar("SELECT project_id FROM oe_schedule_code_dictionary WHERE id = $1")
            .bind(dictionary)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let project = project.flatten().ok_or(Stop::Forward("no such dictionary of a project, which Python says"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let rows: Vec<CodeValue> = sqlx::query_as(
        "SELECT v.id, v.dictionary_id, v.parent_id, v.code, v.label, v.color, v.depth, v.sort_order \
         FROM oe_schedule_code_value v WHERE v.dictionary_id = $1 ORDER BY v.depth, v.sort_order, v.code, v.id",
    )
    .bind(dictionary)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

/// Let the user pass if the activity is there and the project of its schedule is open to them.
async fn open_activity<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let activity = ctx.id("activity_id")?;
    let schedule: Option<String> = sqlx::query_scalar("SELECT schedule_id FROM oe_schedule_activity WHERE id = $1")
        .bind(activity)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    opened(ctx, user, &schedule.ok_or(Stop::Forward("no such activity, which Python says"))?).await?;
    Ok(activity)
}

#[derive(Serialize, sqlx::FromRow)]
struct Assignment {
    dictionary_id: Id,
    value_id: Id,
    code: String,
    label: String,
}

pub async fn list_activity_codes(ctx: Ctx, user: Principal) -> Outcome {
    let activity = open_activity(&ctx, &user).await?;
    // Python names no order, so none is named here either.
    let rows: Vec<Assignment> = sqlx::query_as(
        "SELECT a.dictionary_id, a.value_id, COALESCE(v.code, '') AS code, COALESCE(v.label, '') AS label \
         FROM oe_schedule_code_assignment a LEFT JOIN oe_schedule_code_value v ON v.id = a.value_id \
         WHERE a.activity_id = $1",
    )
    .bind(activity)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(sqlx::FromRow)]
struct UdfRow {
    id: Id,
    project_id: Id,
    key: String,
    label: String,
    value_type: String,
    enum_values: String,
    sort_order: i32,
}

#[derive(Serialize)]
struct Udf {
    id: Id,
    project_id: Id,
    key: String,
    label: String,
    value_type: String,
    enum_values: Vec<String>,
    sort_order: i32,
}

pub async fn list_udfs(ctx: Ctx, user: Principal) -> Outcome {
    let project = open_project(&ctx, &user).await?;
    let rows: Vec<UdfRow> = sqlx::query_as(
        "SELECT u.id, u.project_id, u.key, u.label, u.value_type, u.enum_values::text AS enum_values, u.sort_order \
         FROM oe_schedule_udf u WHERE u.project_id = $1 ORDER BY u.sort_order, u.key, u.id",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let fields = rows.into_iter().map(|row| {
        if row.enum_values == "null" {
            return Err(Stop::Forward("a stored null for a list"));
        }
        Ok(Udf {
            enum_values: json::texts(&row.enum_values)?,
            id: row.id,
            project_id: row.project_id,
            key: row.key,
            label: row.label,
            value_type: row.value_type,
            sort_order: row.sort_order,
        })
    });
    Reply::json(&fields.collect::<Result<Vec<_>, _>>()?)
}

/// Weight and share are no money: Python answers them as `float`.
#[derive(Serialize, sqlx::FromRow)]
struct Step {
    id: Id,
    activity_id: Id,
    name: String,
    weight: f64,
    percent_complete: f64,
    sort_order: i32,
    is_milestone: bool,
}

pub async fn list_steps(ctx: Ctx, user: Principal) -> Outcome {
    let activity = open_activity(&ctx, &user).await?;
    let rows: Vec<Step> = sqlx::query_as(
        "SELECT s.id, s.activity_id, s.name, s.weight::float8 AS weight, \
         s.percent_complete::float8 AS percent_complete, s.sort_order, s.is_milestone \
         FROM oe_schedule_activity_step s WHERE s.activity_id = $1 ORDER BY s.sort_order, s.created_at, s.id",
    )
    .bind(activity)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}
