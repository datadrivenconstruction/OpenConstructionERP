//! Changes of points, the code library of a project and computed points.

use std::collections::BTreeSet;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{self, flag, id, list, one_of, text},
    json, new_id,
    num::Num,
    projects,
    stored::{Fraction, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use super::{MISSING, NO_EVENT, NO_HISTORY, audited, number};
use crate::detail;

const KINDS: [&str; 5] = ["control", "benchmark", "topo", "stake", "asbuilt"];
const PLANE: f64 = 9_999_999_999.0;
const HEIGHT: f64 = 999_999.0;

fn refuse(status: StatusCode, detail: &'static str) -> Stop {
    Stop::Refuse(Refusal::new(status, detail).into())
}

/// `Decimal(str(value)).quantize(places=4)`
fn stored(value: f64) -> Result<String, Stop> {
    Ok(Num::of_float(value)?.round_even(4)?.to_string())
}

// One point.

pub(crate) struct PointChange {
    point_id: Option<String>,
    e: Option<f64>,
    n: Option<f64>,
    z: Option<f64>,
    clear_z: bool,
    code: Option<String>,
    kind: Option<String>,
    description: Option<String>,
    sigma: Option<f64>,
}

impl Input for PointChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            point_id: fields.get("point_id", text(1, 64))?.optional(),
            e: fields.get("e", number(-PLANE, PLANE))?.optional(),
            n: fields.get("n", number(-PLANE, PLANE))?.optional(),
            z: fields.get("z", number(-HEIGHT, HEIGHT))?.optional(),
            clear_z: fields.get("clear_z", flag)?.or(false)?,
            code: fields.get("code", text(0, 64))?.optional(),
            kind: fields.get("kind", one_of(&KINDS))?.optional(),
            description: fields.get("description", text(0, 255))?.optional(),
            sigma: fields.get("sigma", number(0.0, 9999.0))?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    project_id: String,
    point_set_id: String,
    point_id: String,
    e: Fraction,
    n: Fraction,
    z: Option<Fraction>,
    code: String,
    kind: String,
    sigma: Option<Fraction>,
    description: String,
}

/// `_point`: the point of the path, locked, if the user may open its project.
async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, Held), Stop> {
    let id = ctx.id("point_id")?.to_owned();
    let point: Option<Held> = sqlx::query_as(
        "SELECT project_id, point_set_id, point_id, e::float8 AS e, n::float8 AS n, z::float8 AS z, code, kind, \
         sigma::float8 AS sigma, description FROM oe_survey_point WHERE id = $1 FOR UPDATE",
    )
    .bind(&id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let point = point.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "Point not found"))?;
    projects::check(&ctx.pool, &point.project_id, user, Rule::Shared).await?;
    Ok((id, point))
}

pub(crate) async fn update_point(
    ctx: Ctx,
    user: Principal,
    new: PointChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, old) = held(&ctx, &user, &mut change).await?;
    if detail::used_by(&ctx, &old.point_set_id).await?.iter().any(|used| used.locked) {
        return Err(refuse(
            StatusCode::CONFLICT,
            "A confirmed result uses this point: import a corrected file instead of editing",
        ));
    }
    let mut update = Update::new("oe_survey_point");
    for (column, sent, was) in [
        ("point_id", new.point_id.as_deref().map(py_strip), old.point_id.as_str()),
        ("code", new.code.as_deref().map(py_strip), old.code.as_str()),
        ("kind", new.kind.as_deref(), old.kind.as_str()),
        ("description", new.description.as_deref(), old.description.as_str()),
    ] {
        if let Some(text) = sent.filter(|text| *text != was) {
            update.put(column, Some(text.to_owned()), "");
        }
    }
    let was = |value: &Option<Fraction>| value.as_ref().map(|value| value.0);
    let z = if new.clear_z { Some(None) } else { new.z.map(Some) };
    for (column, sent, was) in [
        ("e", new.e.map(Some), Some(old.e.0)),
        ("n", new.n.map(Some), Some(old.n.0)),
        ("z", z, was(&old.z)),
        ("sigma", new.sigma.map(Some), was(&old.sigma)),
    ] {
        let Some(value) = sent else { continue };
        let value = value.map(stored).transpose()?;
        if value.as_deref().and_then(|value| value.parse::<f64>().ok()) != was {
            update.put(column, value, "::numeric");
        }
    }
    update.run(&id, change.db()).await?;
    let mut details = Map::new();
    details.insert("project_id".into(), json!(old.project_id));
    details.insert("point".into(), json!(id));
    details.insert(
        "old".into(),
        json!({
            "point_id": old.point_id,
            "e": old.e.0,
            "n": old.n.0,
            "z": was(&old.z),
            "code": old.code,
            "kind": old.kind,
        }),
    );
    let history = audited(&mut change, &user, "update", ("survey_point", &old.project_id), details).await?;
    let answer = detail::detail(&ctx, change.db(), &id).await?;
    Ok(change.done(Reply::json(&answer)?, history, NO_EVENT))
}

// Many points.

pub(crate) struct Bulk {
    ids: Vec<String>,
    action: String,
    value: String,
    target: Option<String>,
}

impl Input for Bulk {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            ids: fields.get("ids", list(1, 5000, id))?.required()?,
            action: fields.get("action", one_of(&["set_code", "set_kind", "move_to_set", "delete"]))?.required()?,
            value: fields.get("value", text(0, 64))?.or(String::new())?,
            target: fields.get("target_set_id", id)?.optional(),
        })
    }
}

/// `RegisterService.bulk`: how many points it changed and how many a confirmed result holds.
async fn bulk(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    project: &str,
    asked: &Bulk,
) -> Result<(usize, usize, oe_core::History), Stop> {
    let points: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, point_set_id FROM oe_survey_point WHERE project_id = $1 AND id = ANY($2) \
         ORDER BY point_set_id, source_line, point_id FOR UPDATE",
    )
    .bind(project)
    .bind(&asked.ids)
    .fetch_all(change.db())
    .await?;
    let mut locked = BTreeSet::new();
    for set in points.iter().map(|point| &point.1).collect::<BTreeSet<_>>() {
        if detail::used_by(ctx, set).await?.iter().any(|used| used.locked) {
            locked.insert(set.clone());
        }
    }
    let free: Vec<&(String, String)> = points.iter().filter(|point| !locked.contains(&point.1)).collect();
    let ids: Vec<&str> = free.iter().map(|point| point.0.as_str()).collect();
    let mut touched: BTreeSet<String> = free.iter().map(|point| point.1.clone()).collect();
    let action = match asked.action.as_str() {
        "set_code" => {
            sqlx::query(
                "UPDATE oe_survey_point SET code = $1, updated_at = clock_timestamp() \
                 WHERE id = ANY($2) AND code <> $1",
            )
            .bind(py_strip(&asked.value))
            .bind(&ids)
            .execute(change.db())
            .await?;
            "bulk_set_code"
        }
        "set_kind" => {
            if !KINDS.contains(&asked.value.as_str()) {
                return Err(refuse(StatusCode::UNPROCESSABLE_ENTITY, "Unknown point kind"));
            }
            sqlx::query(
                "UPDATE oe_survey_point SET kind = $1, updated_at = clock_timestamp() \
                 WHERE id = ANY($2) AND kind <> $1",
            )
            .bind(&asked.value)
            .bind(&ids)
            .execute(change.db())
            .await?;
            "bulk_set_kind"
        }
        "move_to_set" => {
            let missing = || refuse(StatusCode::NOT_FOUND, "Point set not found");
            let target = asked.target.as_deref().ok_or_else(missing)?;
            let found: Option<String> =
                sqlx::query_scalar("SELECT id FROM oe_survey_point_set WHERE id = $1 AND project_id = $2")
                    .bind(target)
                    .bind(project)
                    .fetch_optional(change.db())
                    .await?;
            let target = found.ok_or_else(missing)?;
            if locked.contains(&target) || detail::used_by(ctx, &target).await?.iter().any(|used| used.locked) {
                return Err(refuse(StatusCode::CONFLICT, "A confirmed result uses that set"));
            }
            let sources: Vec<&str> = if touched.is_empty() {
                vec![target.as_str()]
            } else {
                touched.iter().map(String::as_str).collect()
            };
            let other: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_survey_point_set s, oe_survey_point_set t WHERE t.id = $1 \
                 AND s.id = ANY($2) AND s.stored_epsg IS DISTINCT FROM t.stored_epsg)",
            )
            .bind(&target)
            .bind(sources)
            .fetch_one(change.db())
            .await?;
            if other {
                return Err(refuse(
                    StatusCode::UNPROCESSABLE_ENTITY,
                    "The target set is in another coordinate system",
                ));
            }
            sqlx::query(
                "UPDATE oe_survey_point SET point_set_id = $1, updated_at = clock_timestamp() \
                 WHERE id = ANY($2) AND point_set_id <> $1",
            )
            .bind(&target)
            .bind(&ids)
            .execute(change.db())
            .await?;
            touched.insert(target);
            "bulk_move_to_set"
        }
        _ => {
            sqlx::query("DELETE FROM oe_survey_point WHERE id = ANY($1)").bind(&ids).execute(change.db()).await?;
            "bulk_delete"
        }
    };
    let touched: Vec<&str> = touched.iter().map(String::as_str).collect();
    sqlx::query(
        "UPDATE oe_survey_point_set s SET point_count = c.n, updated_at = clock_timestamp() \
         FROM (SELECT x.id, (SELECT count(*) FROM oe_survey_point p WHERE p.point_set_id = x.id) AS n \
         FROM unnest($1) AS x (id)) c WHERE s.id = c.id AND s.point_count <> c.n",
    )
    .bind(touched)
    .execute(change.db())
    .await?;
    let mut details = Map::new();
    details.insert("project_id".into(), json!(project));
    details.insert("count".into(), json!(free.len()));
    details.insert("value".into(), json!(asked.value));
    details.insert("target_set_id".into(), json!(asked.target.as_deref().unwrap_or("")));
    let history = audited(change, user, action, ("survey_point", project), details).await?;
    Ok((free.len(), points.len() - free.len(), history))
}

#[derive(Serialize)]
struct BulkDone {
    action: String,
    affected: usize,
    skipped_locked: usize,
}

pub(crate) async fn bulk_points(ctx: Ctx, user: Principal, asked: Bulk, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let (affected, skipped_locked, history) = bulk(&ctx, &user, &mut change, &project, &asked).await?;
    let answer = BulkDone { action: asked.action, affected, skipped_locked };
    Ok(change.done(Reply::json(&answer)?, history, NO_EVENT))
}

pub(crate) async fn delete_point(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, point) = held(&ctx, &user, &mut change).await?;
    let asked = Bulk { ids: vec![id], action: "delete".into(), value: String::new(), target: None };
    let (_, skipped, history) = bulk(&ctx, &user, &mut change, &point.project_id, &asked).await?;
    if skipped > 0 {
        return Err(refuse(StatusCode::CONFLICT, "A confirmed result uses this point"));
    }
    Ok(change.done(Reply::empty(), history, NO_EVENT))
}

// The code library.

/// `CodeEntryIn`, in the order Python stores it.
#[derive(Serialize)]
struct CodeEntry {
    code: String,
    label: String,
    symbol: String,
    line: String,
    smooth: bool,
    layer: String,
    colour: String,
}

fn code_entry(value: &Value) -> Result<CodeEntry, Stop> {
    let fields = Fields::of(value).ok_or(MISSING)?;
    let code = fields.get("code", text(1, 16))?.required()?;
    let colour = fields.get("colour", text(1, 32))?.or("topo".into())?;
    let mut letters = code.bytes();
    let named = letters.next().is_some_and(|first| first.is_ascii_alphabetic())
        && letters.all(|byte| byte.is_ascii_alphanumeric() || byte == b'_');
    let coloured = colour.bytes().all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-');
    if !named || !coloured {
        return Err(MISSING);
    }
    Ok(CodeEntry {
        code: code.to_ascii_uppercase(),
        label: fields.get("label", text(0, 120))?.or(String::new())?,
        symbol: fields.get("symbol", text(0, 32))?.or("spot".into())?,
        line: fields.get("line", one_of(&["none", "open", "closed"]))?.or("none".into())?,
        smooth: fields.get("smooth", flag)?.or(false)?,
        layer: fields.get("layer", text(0, 32))?.or("points".into())?,
        colour,
    })
}

pub(crate) struct Library {
    /// `None` takes the project's library away, which Python answers with the default of its packs.
    items: Vec<CodeEntry>,
}

impl Input for Library {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let item = |value: &Value| code_entry(value).ok();
        Ok(Self { items: fields.get("items", list(0, 500, item))?.optional().ok_or(MISSING)? })
    }
}

#[derive(Serialize)]
struct LibraryDone {
    items: Vec<CodeEntry>,
    source: &'static str,
    countries: [String; 0],
}

pub(crate) async fn put_codes(ctx: Ctx, user: Principal, new: Library, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let mut seen = BTreeSet::new();
    if !new.items.iter().all(|item| seen.insert(item.code.as_str())) {
        return Err(MISSING);
    }
    let codes = json::dumps(&serde_json::to_value(&new.items).map_err(|_| MISSING)?);
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_survey_code_library WHERE project_id = $1 FOR UPDATE")
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    if let Some(row) = found {
        sqlx::query(
            "UPDATE oe_survey_code_library SET codes = $2::text::json, updated_by = $3, \
             updated_at = clock_timestamp() WHERE id = $1 \
             AND (codes::jsonb IS DISTINCT FROM $2::text::jsonb OR updated_by IS DISTINCT FROM $3)",
        )
        .bind(row)
        .bind(&codes)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    } else {
        sqlx::query(
            "INSERT INTO oe_survey_code_library (id, created_at, updated_at, project_id, codes, updated_by) \
             SELECT $1, t, t, $2, $3::text::json, $4 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(project)
        .bind(&codes)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    }
    let answer = LibraryDone { items: new.items, source: "project", countries: [] };
    Ok(change.done(Reply::json(&answer)?, NO_HISTORY, NO_EVENT))
}

// Computed points.

struct Computed {
    point_id: String,
    at: [String; 2],
    z: Option<String>,
    code: String,
    kind: String,
    method: String,
    inputs: Map<String, Value>,
    description: String,
}

/// `_d` of the calculations rounds to eight places first. Past them the two roundings may differ.
fn kept(value: f64) -> Result<String, Stop> {
    let exact = Num::of_float(value)?;
    if exact.round_even(8)?.compare(exact)?.is_ne() {
        return Err(MISSING);
    }
    stored(value)
}

fn computed(value: &Value) -> Result<Computed, Stop> {
    let fields = Fields::of(value).ok_or(MISSING)?;
    let z = fields.get("z", number(-HEIGHT, HEIGHT))?.optional();
    Ok(Computed {
        point_id: fields.get("point_id", text(1, 64))?.required()?,
        at: [
            kept(fields.get("e", number(-PLANE, PLANE))?.required()?)?,
            kept(fields.get("n", number(-PLANE, PLANE))?.required()?)?,
        ],
        z: z.map(kept).transpose()?,
        code: fields.get("code", text(0, 64))?.or(String::new())?,
        kind: fields.get("kind", one_of(&KINDS))?.or("topo".into())?,
        method: fields.get("method", text(1, 32))?.required()?,
        inputs: fields.get("inputs", body::record)?.or(Map::new())?,
        description: fields.get("description", text(0, 255))?.or(String::new())?,
    })
}

pub(crate) struct ComputedSet {
    name: String,
    points: Vec<Computed>,
}

impl Input for ComputedSet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let item = |value: &Value| computed(value).ok();
        Ok(Self {
            name: fields.get("name", text(0, 255))?.or(String::new())?,
            points: fields.get("points", list(1, 5000, item))?.required()?,
        })
    }
}

#[derive(Serialize)]
struct Saved {
    point_set_id: String,
    saved: usize,
}

pub(crate) async fn save_computed_points(
    ctx: Ctx,
    user: Principal,
    new: ComputedSet,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let count = new.points.len();
    let set = new_id();
    sqlx::query(
        "INSERT INTO oe_survey_point_set (id, created_at, updated_at, project_id, name, file_format, source_epsg, \
         stored_epsg, point_count, rows_read, created_by) \
         SELECT $1, t, t, $2, COALESCE(NULLIF($3, ''), 'Computed ' || to_char(t AT TIME ZONE 'UTC', \
         'YYYY-MM-DD HH24:MI')), 'cogo', c.horizontal_epsg, c.horizontal_epsg, $4, $4, $5 \
         FROM clock_timestamp() t LEFT JOIN oe_survey_project_crs c ON c.project_id = $2",
    )
    .bind(&set)
    .bind(project)
    .bind(&new.name)
    .bind(i32::try_from(count).map_err(|_| MISSING)?)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    for point in &new.points {
        sqlx::query(
            "INSERT INTO oe_survey_point (id, created_at, updated_at, project_id, point_set_id, point_id, e, n, z, \
             code, kind, description, method, inputs) \
             SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, $8, $9, $10, $11, \
             $12::text::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(project)
        .bind(&set)
        .bind(&point.point_id)
        .bind(&point.at[0])
        .bind(&point.at[1])
        .bind(&point.z)
        .bind(&point.code)
        .bind(&point.kind)
        .bind(&point.description)
        .bind(&point.method)
        .bind(json::dumps(&Value::Object(point.inputs.clone())))
        .execute(change.db())
        .await?;
    }
    let methods: BTreeSet<&str> = new.points.iter().map(|point| point.method.as_str()).collect();
    let mut details = Map::new();
    details.insert("computed_points".into(), json!(new.points.iter().map(|p| &p.point_id).collect::<Vec<_>>()));
    details.insert("methods".into(), json!(methods));
    let history = audited(&mut change, &user, "create", ("survey_point_set", &set), details).await?;
    let answer = Saved { point_set_id: set, saved: count };
    Ok(change.done(Reply::json(&answer)?.created(), history, NO_EVENT))
}
