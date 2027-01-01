//! Site walks: dated walks of a route, their capture points and the figures over them. Refusals
//! are translated, so Python answers them.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop,
    Update, Written, ask,
    body::{id, list, text, whole},
    moment, new_id, projects,
    stored::{self, Fraction, Record, failed},
    text::{day, py_strip},
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;
use std::collections::HashMap;

use crate::reads::photos;

const ABSENT: Stop = Stop::Forward("Python words this refusal");
const ODD: Stop = Stop::Forward("a value Python reads its own way");
const MOST_POINTS: usize = 500;

pub(crate) fn declare(module: Module) -> Module {
    let read = Some("photos.read");
    let (edit, remove) = (Some("photos.walks.edit"), Some("photos.walks.delete"));
    let record = |permission| Access::NoProject { permission, reason: "the handler checks the project of the walk" };
    let listed = Access::Project { permission: read, rule: Rule::Shared };
    let in_project = Access::ProjectInBody { permission: edit, rule: Rule::Shared };
    module
        .get("list_walks", "/api/v1/photos/walks/", listed, State::On, list_walks)
        .get("walk_kpis", "/api/v1/photos/walks/kpis/", listed, State::On, walk_kpis)
        .get("get_walk", "/api/v1/photos/walks/{walk_id}/", record(read), State::On, get_walk)
        .get(
            "point_history",
            "/api/v1/photos/walks/{walk_id}/points/{point_id}/history/",
            record(read),
            State::On,
            point_history,
        )
        .write_body("create_walk", Method::POST, "/api/v1/photos/walks/", in_project, State::On, create_walk)
        .write_body("patch_walk", Method::PATCH, "/api/v1/photos/walks/{walk_id}/", record(edit), State::On, patch_walk)
        .write("delete_walk", Method::DELETE, "/api/v1/photos/walks/{walk_id}/", record(remove), State::On, delete_walk)
        .write(
            "complete_walk",
            Method::POST,
            "/api/v1/photos/walks/{walk_id}/complete/",
            record(edit),
            State::On,
            complete_walk,
        )
        .write_body(
            "repeat_walk",
            Method::POST,
            "/api/v1/photos/walks/{walk_id}/repeat/",
            record(edit),
            State::On,
            repeat_walk,
        )
        .write_body(
            "add_point",
            Method::POST,
            "/api/v1/photos/walks/{walk_id}/points/",
            record(edit),
            State::On,
            add_point,
        )
        .write_body(
            "reorder_points",
            Method::POST,
            "/api/v1/photos/walks/{walk_id}/points/reorder/",
            record(edit),
            State::On,
            reorder_points,
        )
        .write_body(
            "patch_point",
            Method::PATCH,
            "/api/v1/photos/walks/{walk_id}/points/{point_id}/",
            record(edit),
            State::On,
            patch_point,
        )
        .write(
            "delete_point",
            Method::DELETE,
            "/api/v1/photos/walks/{walk_id}/points/{point_id}/",
            record(edit),
            State::On,
            delete_point,
        )
}

#[derive(sqlx::FromRow)]
struct Walk {
    id: String,
    project_id: String,
    title: String,
    route_key: String,
    walk_date: String,
    status: String,
    document_id: Option<String>,
    page: i32,
    plan_level: Option<String>,
    bim_storey: Option<String>,
    zone: Option<String>,
    wbs_ref: Option<String>,
    notes: Option<String>,
    walked_by: Option<String>,
    completed_at: Option<String>,
    created_by: Option<String>,
    created_at: Option<String>,
}

macro_rules! walks {
    ($tail:literal) => {
        concat!(
            "SELECT w.id::text AS id, w.project_id::text AS project_id, w.title, w.route_key, \
             to_char(w.walk_date, 'YYYY-MM-DD') AS walk_date, w.status, w.document_id::text AS document_id, \
             w.page, w.plan_level, w.bim_storey, w.zone, w.wbs_ref, w.notes, w.walked_by::text AS walked_by, ",
            moment!("w.completed_at"),
            " AS completed_at, w.created_by::text AS created_by, ",
            moment!("w.created_at"),
            " AS created_at FROM oe_photos_site_walk w WHERE ",
            $tail
        )
    };
}

#[derive(sqlx::FromRow)]
struct Point {
    id: String,
    walk_id: String,
    seq: i32,
    station: String,
    x: Fraction,
    y: Fraction,
    heading_deg: Option<Fraction>,
    captured_at: Option<String>,
    photo_id: Option<String>,
    note: Option<String>,
    zone: Option<String>,
    wbs_ref: Option<String>,
    bim_storey: Option<String>,
    plan_pin_id: Option<String>,
    issues: String,
}

macro_rules! points {
    ($tail:literal) => {
        concat!(
            "SELECT p.id::text AS id, p.walk_id::text AS walk_id, p.seq, p.station, p.x, p.y, p.heading_deg, ",
            moment!("p.captured_at"),
            " AS captured_at, p.photo_id::text AS photo_id, p.note, p.zone, p.wbs_ref, p.bim_storey, \
             p.plan_pin_id::text AS plan_pin_id, p.issues::text AS issues \
             FROM oe_photos_site_walk_point p ",
            $tail
        )
    };
}

async fn points_of(db: &mut PgConnection, walk: &str) -> Result<Vec<Point>, Stop> {
    sqlx::query_as(points!("WHERE p.walk_id = $1 ORDER BY p.seq, p.created_at, p.id"))
        .bind(walk)
        .fetch_all(db)
        .await
        .map_err(failed)
}

/// The photos of these points, each with neither links nor albums, as a walk shows them.
async fn pictures(db: &mut PgConnection, points: &[Point]) -> Result<HashMap<String, Value>, Stop> {
    let mut ids: Vec<String> = points.iter().filter_map(|point| point.photo_id.clone()).collect();
    ids.sort_unstable();
    ids.dedup();
    let out = photos(db, &ids).await?;
    Ok(ids
        .into_iter()
        .zip(out)
        .map(|(id, mut photo)| {
            photo["links"] = json!([]);
            photo["album_ids"] = json!([]);
            (id, photo)
        })
        .collect())
}

/// Two places of a degree, as Python rounds.
fn two(value: f64) -> Result<f64, Stop> {
    let rounded: f64 = format!("{value:.2}").parse().map_err(|_| ODD)?;
    if stored::plain(rounded) { Ok(rounded) } else { Err(ODD) }
}

/// The way to the points before and after, for the arrows in the panorama.
fn neighbours(points: &[Point], at: usize) -> Result<Vec<Value>, Stop> {
    let here = &points[at];
    let mut out = Vec::new();
    for (role, there) in [("previous", at.checked_sub(1)), ("next", Some(at + 1))] {
        let Some(other) = there.and_then(|there| points.get(there)) else { continue };
        // Clockwise from the top of the sheet, on which y grows downwards.
        let bearing = (other.x.0 - here.x.0).atan2(-(other.y.0 - here.y.0)).to_degrees().rem_euclid(360.0) + 0.0;
        let heading = here.heading_deg.map_or(0.0, |heading| heading.0);
        let yaw = (bearing - heading + 180.0).rem_euclid(360.0) - 180.0;
        out.push(json!({
            "role": role,
            "point_id": other.id,
            "station": other.station,
            "bearing_deg": two(bearing)?,
            "yaw_deg": two(yaw)?,
        }));
    }
    Ok(out)
}

fn point_json(point: &Point, photo: Option<&Value>, hotspots: Vec<Value>) -> Result<Value, Stop> {
    let issues: Option<Vec<Record>> = stored::read(&point.issues).ok_or(Stop::Forward("issues of another shape"))?;
    Ok(json!({
        "id": point.id,
        "walk_id": point.walk_id,
        "seq": point.seq,
        "station": point.station,
        "x": point.x,
        "y": point.y,
        "heading_deg": point.heading_deg,
        "captured_at": point.captured_at,
        "photo_id": point.photo_id,
        "photo": photo,
        "note": point.note,
        "zone": point.zone,
        "wbs_ref": point.wbs_ref,
        "bim_storey": point.bim_storey,
        "plan_pin_id": point.plan_pin_id,
        "issues": issues.unwrap_or_default(),
        "hotspots": hotspots,
    }))
}

async fn points_out(db: &mut PgConnection, points: &[Point]) -> Result<Vec<Value>, Stop> {
    let photos = pictures(db, points).await?;
    points
        .iter()
        .enumerate()
        .map(|(at, point)| {
            let photo = point.photo_id.as_ref().and_then(|id| photos.get(id));
            point_json(point, photo, neighbours(points, at)?)
        })
        .collect()
}

#[derive(Default, sqlx::FromRow)]
struct Figures {
    walk: String,
    points: i64,
    captured: i64,
    issues: i64,
    repeats: i64,
}

const FIGURES: &str = "SELECT w.id::text AS walk, count(p.id) AS points, count(p.photo_id) AS captured, \
     coalesce(sum(CASE WHEN json_typeof(p.issues::json) = 'array' THEN json_array_length(p.issues::json) \
     ELSE 0 END), 0)::bigint AS issues, \
     (SELECT count(*) FROM oe_photos_site_walk r WHERE r.project_id = w.project_id AND r.route_key = w.route_key) \
     AS repeats \
     FROM oe_photos_site_walk w LEFT JOIN oe_photos_site_walk_point p ON p.walk_id = w.id \
     WHERE w.id = ANY($1) GROUP BY w.id, w.project_id, w.route_key";

async fn figures(db: &mut PgConnection, ids: &[String]) -> Result<HashMap<String, Figures>, Stop> {
    let rows: Vec<Figures> = sqlx::query_as(FIGURES).bind(ids).fetch_all(db).await?;
    Ok(rows.into_iter().map(|row| (row.walk.clone(), row)).collect())
}

fn walk_json(walk: &Walk, figures: &Figures, points: Vec<Value>) -> Value {
    json!({
        "id": walk.id,
        "project_id": walk.project_id,
        "title": walk.title,
        "route_key": walk.route_key,
        "walk_date": walk.walk_date,
        "status": walk.status,
        "document_id": walk.document_id,
        "page": walk.page,
        "plan_level": walk.plan_level,
        "bim_storey": walk.bim_storey,
        "zone": walk.zone,
        "wbs_ref": walk.wbs_ref,
        "notes": walk.notes,
        "walked_by": walk.walked_by,
        "completed_at": walk.completed_at,
        "created_by": walk.created_by,
        "created_at": walk.created_at,
        "point_count": figures.points,
        "captured_count": figures.captured,
        "issue_count": figures.issues,
        "repeat_count": figures.repeats,
        "points": points,
    })
}

async fn walk_out(db: &mut PgConnection, walk: &str) -> Result<Value, Stop> {
    let row: Walk = sqlx::query_as(walks!("w.id = $1")).bind(walk).fetch_one(&mut *db).await.map_err(failed)?;
    let figures = figures(db, std::slice::from_ref(&row.id)).await?.remove(&row.id).unwrap_or_default();
    let points = points_of(db, walk).await?;
    let points = points_out(db, &points).await?;
    Ok(walk_json(&row, &figures, points))
}

/// The walk in the path, if the user may open its project.
async fn read_walk(ctx: &Ctx, user: &Principal) -> Result<Walk, Stop> {
    let walk: Option<Walk> =
        sqlx::query_as(walks!("w.id = $1")).bind(ctx.id("walk_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let walk = walk.ok_or(ABSENT)?;
    projects::check(&ctx.pool, &walk.project_id, user, Rule::Shared).await?;
    Ok(walk)
}

/// The same, locked for a change.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Walk, Stop> {
    let walk: Option<Walk> = sqlx::query_as(walks!("w.id = $1 FOR UPDATE"))
        .bind(ctx.id("walk_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let walk = walk.ok_or(ABSENT)?;
    projects::check(&ctx.pool, &walk.project_id, user, Rule::Shared).await?;
    Ok(walk)
}

fn day_of(ctx: &Ctx, name: &str) -> Result<Option<String>, Stop> {
    let Some(value) = ctx.query(name) else { return Ok(None) };
    day(value).map(|_| Some(value.to_owned())).ok_or(ODD)
}

async fn list_walks(ctx: Ctx, _: Principal) -> Outcome {
    let route = ask::text(&ctx, "route_key", 0, 32)?.filter(|key| !key.is_empty());
    let (from, to) = (day_of(&ctx, "from")?, day_of(&ctx, "to")?);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let project = ctx.project()?;
    let rows: Vec<Walk> = sqlx::query_as(walks!(
        "w.project_id = $1 AND ($2::text IS NULL OR w.route_key = $2) \
         AND ($3::text IS NULL OR w.walk_date >= $3::text::date) \
         AND ($4::text IS NULL OR w.walk_date <= $4::text::date) \
         ORDER BY w.walk_date DESC, w.created_at DESC, w.id LIMIT $5 OFFSET $6"
    ))
    .bind(project)
    .bind(route)
    .bind(&from)
    .bind(&to)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_photos_site_walk w WHERE w.project_id = $1 \
         AND ($2::text IS NULL OR w.route_key = $2) AND ($3::text IS NULL OR w.walk_date >= $3::text::date) \
         AND ($4::text IS NULL OR w.walk_date <= $4::text::date)",
    )
    .bind(project)
    .bind(route)
    .bind(&from)
    .bind(&to)
    .fetch_one(&ctx.pool)
    .await?;
    let ids: Vec<String> = rows.iter().map(|walk| walk.id.clone()).collect();
    let mut db = ctx.pool.acquire().await?;
    let mut figures = figures(&mut db, &ids).await?;
    let items: Vec<Value> =
        rows.iter().map(|walk| walk_json(walk, &figures.remove(&walk.id).unwrap_or_default(), Vec::new())).collect();
    Reply::json(&json!({ "items": items, "total": total, "offset": offset, "limit": limit }))
}

async fn walk_kpis(ctx: Ctx, _: Principal) -> Outcome {
    let weeks = ask::whole(&ctx, "weeks", 1, 52)?.unwrap_or(8);
    let project = ctx.project()?;
    // The days of the window, the last one today in UTC.
    let back = i32::try_from(weeks * 7 - 1).map_err(|_| ODD)?;
    let by_week: Vec<(String, i64)> = sqlx::query_as(
        "WITH span AS (SELECT (now() AT TIME ZONE 'UTC')::date - $2 AS first, (now() AT TIME ZONE 'UTC')::date AS last) \
         SELECT to_char(week, 'YYYY-MM-DD'), count(w.id) FROM span \
         CROSS JOIN generate_series(date_trunc('week', first::timestamp), last::timestamp, interval '7 days') week \
         LEFT JOIN oe_photos_site_walk w ON w.project_id = $1 AND w.status = 'completed' \
         AND w.walk_date BETWEEN first AND last AND date_trunc('week', w.walk_date::timestamp) = week \
         GROUP BY week ORDER BY week",
    )
    .bind(project)
    .bind(back)
    .fetch_all(&ctx.pool)
    .await?;
    let (issues, captured): (i64, i64) = sqlx::query_as(
        "SELECT coalesce(sum(CASE WHEN json_typeof(p.issues::json) = 'array' \
         THEN json_array_length(p.issues::json) ELSE 0 END), 0)::bigint, count(p.photo_id) \
         FROM oe_photos_site_walk_point p JOIN oe_photos_site_walk w ON w.id = p.walk_id \
         WHERE w.project_id = $1 AND w.walk_date BETWEEN (now() AT TIME ZONE 'UTC')::date - $2 \
         AND (now() AT TIME ZONE 'UTC')::date",
    )
    .bind(project)
    .bind(back)
    .fetch_one(&ctx.pool)
    .await?;
    let count: i64 = by_week.iter().map(|(_, walks)| walks).sum();
    let held = u32::try_from(by_week.len().max(1)).map_err(|_| ODD)?;
    let average = two(f64::from(i32::try_from(count).map_err(|_| ODD)?) / f64::from(held))?;
    let mut each = Map::new();
    for (week, walks) in by_week {
        each.insert(week, json!(walks));
    }
    Reply::json(&json!({
        "walks_per_week": average,
        "walks_in_period": count,
        "weeks": held,
        "by_week": each,
        "issues_raised": issues,
        "points_captured": captured,
    }))
}

async fn get_walk(ctx: Ctx, user: Principal) -> Outcome {
    let walk = read_walk(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&walk_out(&mut db, &walk.id).await?)
}

async fn point_history(ctx: Ctx, user: Principal) -> Outcome {
    let walk = read_walk(&ctx, &user).await?;
    let station: Option<String> =
        sqlx::query_scalar("SELECT station FROM oe_photos_site_walk_point WHERE id = $1 AND walk_id = $2")
            .bind(ctx.id("point_id")?)
            .bind(&walk.id)
            .fetch_optional(&ctx.pool)
            .await?;
    let station = station.ok_or(ABSENT)?;
    let mut db = ctx.pool.acquire().await?;
    let found: Vec<Point> = sqlx::query_as(points!(
        "JOIN oe_photos_site_walk w ON w.id = p.walk_id \
         WHERE w.project_id = $1 AND w.route_key = $2 AND p.station = $3 \
         ORDER BY w.walk_date, p.created_at, p.walk_id LIMIT 501"
    ))
    .bind(&walk.project_id)
    .bind(&walk.route_key)
    .bind(&station)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    // Python takes any five hundred of a longer history.
    if found.len() > 500 {
        return Err(Stop::Forward("a long history"));
    }
    let of: Vec<String> = found.iter().map(|point| point.walk_id.clone()).collect();
    let heads: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id::text, title, to_char(walk_date, 'YYYY-MM-DD') FROM oe_photos_site_walk WHERE id = ANY($1)",
    )
    .bind(&of)
    .fetch_all(&mut *db)
    .await?;
    let photos = pictures(&mut db, &found).await?;
    let mut items = Vec::with_capacity(found.len());
    for point in &found {
        let (_, title, date) = heads.iter().find(|(id, ..)| id == &point.walk_id).ok_or(ABSENT)?;
        let photo = point.photo_id.as_ref().and_then(|id| photos.get(id));
        items.push(json!({
            "walk_id": point.walk_id,
            "walk_title": title,
            "walk_date": date,
            "point": point_json(point, photo, Vec::new())?,
        }));
    }
    Reply::json(&json!({ "station": station, "route_key": walk.route_key, "items": items }))
}

fn done(change: Change, reply: Reply, events: Events) -> Result<Written, Stop> {
    Ok(change.done(reply, History::Silent("walks keep no history"), events))
}

fn event(name: &'static str, walk: &str, data: Value) -> Event {
    Event { name, source_module: "oe_photos", object: format!("site_walk:{walk}"), data }
}

/// A day as sent, kept as text for the database.
fn date(value: &Value) -> Option<String> {
    let sent = value.as_str()?;
    day(sent).map(|_| sent.to_owned())
}

/// A document id, or the empty text that stands for none.
fn sheet(value: &Value) -> Option<String> {
    let sent = value.as_str()?;
    if sent.is_empty() { Some(String::new()) } else { id(value) }
}

async fn check_document(project: &str, document: Option<String>, change: &mut Change) -> Result<Option<String>, Stop> {
    let Some(document) = document.filter(|document| !document.is_empty()) else { return Ok(None) };
    let there: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_documents_document WHERE id = $1 AND project_id = $2)")
            .bind(&document)
            .bind(project)
            .fetch_one(change.db())
            .await?;
    if there { Ok(Some(document)) } else { Err(ABSENT) }
}

struct NewWalk {
    project: String,
    title: String,
    date: String,
    route: Option<String>,
    document: Option<String>,
    page: i32,
    plan_level: Option<String>,
    bim_storey: Option<String>,
    zone: Option<String>,
    wbs_ref: Option<String>,
    notes: Option<String>,
}

fn route_key(value: &Value) -> Option<String> {
    let sent = value.as_str()?;
    let hex = sent.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
    (hex && (8..=32).contains(&sent.len())).then(|| sent.to_owned())
}

impl Input for NewWalk {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let page = fields.get("page", whole(1, i64::from(i32::MAX)))?.or(1)?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: py_strip(&fields.get("title", text(1, 200))?.required()?).to_owned(),
            date: fields.get("walk_date", date)?.required()?,
            route: fields.get("route_key", route_key)?.optional(),
            document: fields.get("document_id", sheet)?.optional(),
            page: i32::try_from(page).map_err(|_| ODD)?,
            plan_level: fields.get("plan_level", text(0, 128))?.optional(),
            bim_storey: fields.get("bim_storey", text(0, 128))?.optional(),
            zone: fields.get("zone", text(0, 128))?.optional(),
            wbs_ref: fields.get("wbs_ref", text(0, 64))?.optional(),
            notes: fields.get("notes", text(0, 4000))?.optional(),
        })
    }
}

/// Store a new walk and say so.
async fn insert(user: &Principal, new: NewWalk, change: &mut Change) -> Result<(String, Event), Stop> {
    let id = new_id();
    let route = new.route.unwrap_or_else(|| new_id().replace('-', ""));
    sqlx::query(
        "INSERT INTO oe_photos_site_walk (id, created_at, updated_at, project_id, title, route_key, walk_date, \
         status, document_id, page, plan_level, bim_storey, zone, wbs_ref, notes, created_by) \
         SELECT $1, now, now, $2, $3, $4, $5::text::date, 'planned', $6, $7, $8, $9, $10, $11, $12, $13 \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.title)
    .bind(&route)
    .bind(&new.date)
    .bind(&new.document)
    .bind(new.page)
    .bind(&new.plan_level)
    .bind(&new.bim_storey)
    .bind(&new.zone)
    .bind(&new.wbs_ref)
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let data = json!({
        "walk_id": id,
        "project_id": new.project,
        "route_key": route,
        "walk_date": new.date,
        "document_id": new.document,
    });
    let told = event("photos.site_walk.created", &id, data);
    Ok((id, told))
}

async fn create_walk(_: Ctx, user: Principal, mut new: NewWalk, mut change: Change) -> Result<Written, Stop> {
    if let Some(route) = &new.route {
        let known: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_photos_site_walk WHERE project_id = $1 AND route_key = $2)",
        )
        .bind(&new.project)
        .bind(route)
        .fetch_one(change.db())
        .await?;
        if !known {
            return Err(ABSENT);
        }
    }
    new.document = check_document(&new.project, new.document.take(), &mut change).await?;
    let (id, told) = insert(&user, new, &mut change).await?;
    let out = walk_out(change.db(), &id).await?;
    done(change, Reply::json(&out)?.created(), Events::Send(vec![told]))
}

struct WalkPatch {
    title: Option<String>,
    date: Option<String>,
    status: Option<String>,
    document: Option<Option<String>>,
    page: Option<i32>,
    texts: Vec<(&'static str, Option<String>)>,
}

impl Input for WalkPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A null in a column that takes none fails in Python.
        let title = match fields.get("title", text(1, 200))?.sent() {
            None => None,
            Some(title) => Some(py_strip(&title.ok_or(ODD)?).to_owned()),
        };
        let walked = match fields.get("walk_date", date)?.sent() {
            None => None,
            Some(day) => Some(day.ok_or(ODD)?),
        };
        let page = match fields.get("page", whole(1, i64::from(i32::MAX)))?.sent() {
            None => None,
            Some(page) => Some(page.and_then(|page| i32::try_from(page).ok()).ok_or(ODD)?),
        };
        let mut texts = Vec::new();
        for (name, longest) in
            [("plan_level", 128), ("bim_storey", 128), ("zone", 128), ("wbs_ref", 64), ("notes", 4000)]
        {
            if let Some(value) = fields.get(name, text(0, longest))?.sent() {
                texts.push((name, value));
            }
        }
        let status = fields.get("status", oe_core::body::one_of(&["planned", "in_progress", "completed"]))?;
        Ok(Self {
            title,
            date: walked,
            status: status.optional(),
            document: fields.get("document_id", sheet)?.sent(),
            page,
            texts,
        })
    }
}

/// Close a walk that is still open, and say so.
async fn complete(walk: &Walk, user: &Principal, change: &mut Change) -> Result<Vec<Event>, Stop> {
    if walk.status == "completed" {
        return Ok(Vec::new());
    }
    sqlx::query(
        "UPDATE oe_photos_site_walk SET status = 'completed', completed_at = clock_timestamp(), \
         walked_by = coalesce(nullif(walked_by, ''), $2), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&walk.id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let figures = figures(change.db(), std::slice::from_ref(&walk.id)).await?.remove(&walk.id).unwrap_or_default();
    let walked: String =
        sqlx::query_scalar("SELECT to_char(walk_date, 'YYYY-MM-DD') FROM oe_photos_site_walk WHERE id = $1")
            .bind(&walk.id)
            .fetch_one(change.db())
            .await?;
    let data = json!({
        "walk_id": walk.id,
        "project_id": walk.project_id,
        "route_key": walk.route_key,
        "walk_date": walked,
        "points": figures.points,
        "captured": figures.captured,
    });
    Ok(vec![event("photos.site_walk.completed", &walk.id, data)])
}

fn told(events: Vec<Event>) -> Events {
    if events.is_empty() { Events::Silent("Python publishes none here") } else { Events::Send(events) }
}

async fn patch_walk(ctx: Ctx, user: Principal, sent: WalkPatch, mut change: Change) -> Result<Written, Stop> {
    let walk = locked(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_photos_site_walk");
    if let Some(document) = sent.document {
        let document = check_document(&walk.project_id, document, &mut change).await?;
        update.set("document_id", &walk.document_id, document);
    }
    if let Some(title) = sent.title {
        update.set("title", &walk.title, title);
    }
    if let Some(day) = sent.date
        && day != walk.walk_date
    {
        update.put("walk_date", day, "::text::date");
    }
    if let Some(page) = sent.page {
        update.set("page", &walk.page, page);
    }
    for (name, value) in sent.texts {
        let old = match name {
            "plan_level" => &walk.plan_level,
            "bim_storey" => &walk.bim_storey,
            "zone" => &walk.zone,
            "wbs_ref" => &walk.wbs_ref,
            _ => &walk.notes,
        };
        update.set(name, old, value);
    }
    let closing = sent.status.as_deref() == Some("completed") && walk.status != "completed";
    if let Some(status) = sent.status.filter(|status| status != &walk.status && status != "completed") {
        update.put("status", status, "");
        update.put("completed_at", None::<String>, "::text::timestamptz");
    }
    update.run(&walk.id, change.db()).await?;
    // The event carries the day as it is after this change.
    let events = if closing { complete(&walk, &user, &mut change).await? } else { Vec::new() };
    let out = walk_out(change.db(), &walk.id).await?;
    done(change, Reply::json(&out)?, told(events))
}

async fn delete_walk(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let walk = locked(&ctx, &user, &mut change).await?;
    // Its points go with it, by the foreign key.
    sqlx::query("DELETE FROM oe_photos_site_walk WHERE id = $1").bind(&walk.id).execute(change.db()).await?;
    let data = json!({ "walk_id": walk.id, "project_id": walk.project_id });
    let gone = event("photos.site_walk.deleted", &walk.id, data);
    done(change, Reply::nothing(), Events::Send(vec![gone]))
}

async fn complete_walk(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let walk = locked(&ctx, &user, &mut change).await?;
    let events = complete(&walk, &user, &mut change).await?;
    let out = walk_out(change.db(), &walk.id).await?;
    done(change, Reply::json(&out)?, told(events))
}

struct Repeat {
    date: String,
    title: Option<String>,
}

impl Input for Repeat {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            date: fields.get("walk_date", date)?.required()?,
            title: fields.get("title", text(1, 200))?.optional(),
        })
    }
}

async fn repeat_walk(ctx: Ctx, user: Principal, sent: Repeat, mut change: Change) -> Result<Written, Stop> {
    let walk = locked(&ctx, &user, &mut change).await?;
    let document = check_document(&walk.project_id, walk.document_id.clone(), &mut change).await?;
    let new = NewWalk {
        project: walk.project_id.clone(),
        title: py_strip(sent.title.as_deref().unwrap_or(&walk.title)).to_owned(),
        date: sent.date,
        route: Some(walk.route_key.clone()),
        document,
        // Python takes a page of zero for the first one.
        page: walk.page.max(1),
        plan_level: walk.plan_level.clone(),
        bim_storey: walk.bim_storey.clone(),
        zone: walk.zone.clone(),
        wbs_ref: walk.wbs_ref.clone(),
        notes: None,
    };
    let (id, told) = insert(&user, new, &mut change).await?;
    // The stations are copied, the captures are not.
    sqlx::query(
        "INSERT INTO oe_photos_site_walk_point (id, created_at, updated_at, walk_id, project_id, seq, station, x, y, \
         heading_deg, zone, wbs_ref, bim_storey, issues, created_by) \
         SELECT gen_random_uuid()::text, now, now, $1, p.project_id, p.seq, p.station, p.x, p.y, p.heading_deg, \
         p.zone, p.wbs_ref, p.bim_storey, '[]', $3 \
         FROM oe_photos_site_walk_point p, clock_timestamp() now WHERE p.walk_id = $2",
    )
    .bind(&id)
    .bind(&walk.id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let out = walk_out(change.db(), &id).await?;
    done(change, Reply::json(&out)?.created(), Events::Send(vec![told]))
}

struct NewPoint {
    x: f64,
    y: f64,
    station: Option<String>,
    heading: Option<f64>,
    captured_at: Option<String>,
    photo: Option<String>,
    note: Option<String>,
    zone: Option<String>,
    wbs_ref: Option<String>,
    bim_storey: Option<String>,
}

fn number(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| stored::plain(*number))
}

fn station(value: &Value) -> Option<String> {
    let sent = value.as_str()?;
    let plain = sent.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b));
    (plain && (1..=32).contains(&sent.len())).then(|| sent.to_owned())
}

/// A moment in the one form that is read alike; the database refuses a false one.
fn instant(value: &Value) -> Option<String> {
    let form = b"0000-00-00T00:00:00Z";
    let sent = value.as_str()?;
    let alike = sent.len() == form.len()
        && sent.bytes().zip(form).all(|(byte, &at)| if at == b'0' { byte.is_ascii_digit() } else { byte == at })
        && !sent.starts_with("0000");
    alike.then(|| sent.to_owned())
}

impl Input for NewPoint {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            x: fields.get("x", number)?.required()?,
            y: fields.get("y", number)?.required()?,
            station: fields.get("station", station)?.optional(),
            heading: fields.get("heading_deg", number)?.optional(),
            captured_at: fields.get("captured_at", instant)?.optional(),
            photo: fields.get("photo_id", id)?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
            zone: fields.get("zone", text(0, 128))?.optional(),
            wbs_ref: fields.get("wbs_ref", text(0, 64))?.optional(),
            bim_storey: fields.get("bim_storey", text(0, 128))?.optional(),
        })
    }
}

/// `value or fallback` of Python: an empty text falls back too.
fn or_of(value: Option<String>, fallback: &Option<String>) -> Option<String> {
    value.filter(|value| !value.is_empty()).or_else(|| fallback.clone())
}

async fn add_point(ctx: Ctx, user: Principal, sent: NewPoint, mut change: Change) -> Result<Written, Stop> {
    let walk = locked(&ctx, &user, &mut change).await?;
    let existing = points_of(change.db(), &walk.id).await?;
    if existing.len() >= MOST_POINTS {
        return Err(ABSENT);
    }
    let taken = |code: &str| existing.iter().any(|point| point.station == code);
    let station = match sent.station {
        Some(code) => code,
        None => {
            let highest = existing
                .iter()
                .filter_map(|point| point.station.strip_prefix('P'))
                .filter(|digits| !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()))
                .map(|digits| digits.parse::<u64>())
                .try_fold(0_u64, |highest, next| next.map(|next| highest.max(next)))
                .map_err(|_| ODD)?;
            let mut next = highest.checked_add(1).ok_or(ODD)?;
            while taken(&format!("P{next}")) {
                next = next.checked_add(1).ok_or(ODD)?;
            }
            format!("P{next}")
        }
    };
    if taken(&station) {
        return Err(ABSENT);
    }
    let zone = or_of(sent.zone, &walk.zone);
    let mut panorama = None;
    if let Some(photo) = &sent.photo {
        let found: Option<bool> = sqlx::query_scalar(
            "SELECT coalesce(is_panorama, false) FROM oe_documents_photo WHERE id = $1 AND project_id = $2 FOR UPDATE",
        )
        .bind(photo)
        .bind(&walk.project_id)
        .fetch_optional(change.db())
        .await?;
        panorama = Some(found.ok_or(ABSENT)?);
    }
    let id = new_id();
    let seq = existing.iter().map(|point| point.seq).max().unwrap_or(0).max(0) + 1;
    let heading = sent.heading.map(|heading| heading.rem_euclid(360.0) + 0.0);
    sqlx::query(
        "INSERT INTO oe_photos_site_walk_point (id, created_at, updated_at, walk_id, project_id, seq, station, x, y, \
         heading_deg, captured_at, photo_id, note, zone, wbs_ref, bim_storey, issues, created_by) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, \
         coalesce($9::text::timestamptz, (SELECT taken_at FROM oe_documents_photo WHERE id = $10)), \
         $10, $11, $12, $13, $14, '[]', $15 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&walk.id)
    .bind(&walk.project_id)
    .bind(seq)
    .bind(&station)
    .bind(sent.x)
    .bind(sent.y)
    .bind(heading)
    .bind(&sent.captured_at)
    .bind(&sent.photo)
    .bind(&sent.note)
    .bind(&zone)
    .bind(or_of(sent.wbs_ref, &walk.wbs_ref))
    .bind(or_of(sent.bim_storey, &walk.bim_storey))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut events = Vec::new();
    if let (Some(photo), Some(panorama)) = (&sent.photo, panorama) {
        sqlx::query(
            "UPDATE oe_photos_site_walk SET status = 'in_progress', \
             walked_by = coalesce(nullif(walked_by, ''), $2), updated_at = clock_timestamp() \
             WHERE id = $1 AND status = 'planned'",
        )
        .bind(&walk.id)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        if let Some(zone) = zone.as_deref().filter(|zone| !zone.is_empty()) {
            sqlx::query(
                "UPDATE oe_documents_photo SET zone = $2, updated_at = clock_timestamp() \
                 WHERE id = $1 AND coalesce(zone, '') = ''",
            )
            .bind(photo)
            .bind(zone)
            .execute(change.db())
            .await?;
        }
        let data = json!({
            "walk_id": walk.id,
            "point_id": id,
            "project_id": walk.project_id,
            "station": station,
            "photo_id": photo,
            "is_panorama": panorama,
        });
        events.push(event("photos.site_walk.point_captured", &walk.id, data));
    }
    let all = points_of(change.db(), &walk.id).await?;
    let out = points_out(change.db(), &all).await?;
    let at = all.iter().position(|point| point.id == id).ok_or(ABSENT)?;
    done(change, Reply::json(&out[at])?.created(), told(events))
}

/// `PointPatch`: what was sent, a null clearing the column.
struct Patch {
    x: Option<f64>,
    y: Option<f64>,
    station: Option<String>,
    heading: Option<Option<f64>>,
    captured_at: Option<Option<String>>,
    /// Only ever a null here: attaching a photo moves the walk along, which Python does.
    drop_photo: bool,
    note: Option<Option<String>>,
    zone: Option<Option<String>>,
    wbs_ref: Option<Option<String>>,
    bim_storey: Option<Option<String>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let photo = fields.get("photo_id", id)?.sent();
        if matches!(photo, Some(Some(_))) {
            return Err(ODD);
        }
        Ok(Self {
            x: fields.get("x", number)?.optional(),
            y: fields.get("y", number)?.optional(),
            station: fields.get("station", station)?.optional(),
            heading: fields.get("heading_deg", number)?.sent(),
            captured_at: fields.get("captured_at", instant)?.sent(),
            drop_photo: photo.is_some(),
            note: fields.get("note", text(0, 2000))?.sent(),
            zone: fields.get("zone", text(0, 128))?.sent(),
            wbs_ref: fields.get("wbs_ref", text(0, 64))?.sent(),
            bim_storey: fields.get("bim_storey", text(0, 128))?.sent(),
        })
    }
}

/// What the columns become: a flag per column says whether it was sent.
const PATCH: &str = "WITH new AS (SELECT p.id, coalesce($2, p.x) AS x, coalesce($3, p.y) AS y, \
     coalesce($4, p.station) AS station, CASE WHEN $5 THEN $6 ELSE p.heading_deg END AS heading_deg, \
     CASE WHEN $7 THEN $8::text::timestamptz ELSE p.captured_at END AS captured_at, \
     CASE WHEN $9 THEN NULL ELSE p.photo_id END AS photo_id, CASE WHEN $10 THEN $11 ELSE p.note END AS note, \
     CASE WHEN $12 THEN $13 ELSE p.zone END AS zone, CASE WHEN $14 THEN $15 ELSE p.wbs_ref END AS wbs_ref, \
     CASE WHEN $16 THEN $17 ELSE p.bim_storey END AS bim_storey \
     FROM oe_photos_site_walk_point p WHERE p.id = $1) \
     UPDATE oe_photos_site_walk_point p SET x = n.x, y = n.y, station = n.station, heading_deg = n.heading_deg, \
     captured_at = n.captured_at, photo_id = n.photo_id, note = n.note, zone = n.zone, wbs_ref = n.wbs_ref, \
     bim_storey = n.bim_storey, updated_at = clock_timestamp() FROM new n WHERE p.id = n.id AND \
     (p.x, p.y, p.station, p.heading_deg, p.captured_at, p.photo_id, p.note, p.zone, p.wbs_ref, p.bim_storey) \
     IS DISTINCT FROM (n.x, n.y, n.station, n.heading_deg, n.captured_at, n.photo_id, n.note, n.zone, \
     n.wbs_ref, n.bim_storey)";

async fn patch_point(ctx: Ctx, user: Principal, sent: Patch, mut change: Change) -> Result<Written, Stop> {
    let walk = locked(&ctx, &user, &mut change).await?;
    let id = ctx.id("point_id")?;
    let held = points_of(change.db(), &walk.id).await?;
    if !held.iter().any(|point| point.id == id) {
        return Err(ABSENT);
    }
    // A code another point holds is refused in the reader's language, which Python does.
    if let Some(code) = &sent.station
        && held.iter().any(|point| point.id != id && &point.station == code)
    {
        return Err(ABSENT);
    }
    let heading = sent.heading.map(|heading| heading.map(|heading| heading.rem_euclid(360.0) + 0.0));
    sqlx::query(PATCH)
        .bind(id)
        .bind(sent.x)
        .bind(sent.y)
        .bind(&sent.station)
        .bind(heading.is_some())
        .bind(heading.flatten())
        .bind(sent.captured_at.is_some())
        .bind(sent.captured_at.flatten())
        .bind(sent.drop_photo)
        .bind(sent.note.is_some())
        .bind(sent.note.flatten())
        .bind(sent.zone.is_some())
        .bind(sent.zone.flatten())
        .bind(sent.wbs_ref.is_some())
        .bind(sent.wbs_ref.flatten())
        .bind(sent.bim_storey.is_some())
        .bind(sent.bim_storey.flatten())
        .execute(change.db())
        .await?;
    let all = points_of(change.db(), &walk.id).await?;
    let out = points_out(change.db(), &all).await?;
    let at = all.iter().position(|point| point.id == id).ok_or(ABSENT)?;
    done(change, Reply::json(&out[at])?, Events::Silent("Python publishes none for a point without a new photo"))
}

struct Order {
    points: Vec<String>,
}

impl Input for Order {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { points: fields.get("point_ids", list(1, 500, id))?.required()? })
    }
}

async fn reorder_points(ctx: Ctx, user: Principal, sent: Order, mut change: Change) -> Result<Written, Stop> {
    let walk = locked(&ctx, &user, &mut change).await?;
    let mut held = points_of(change.db(), &walk.id).await?;
    // Every point of the walk, each once.
    let mut ordered = Vec::with_capacity(held.len());
    for wanted in &sent.points {
        let at = held.iter().position(|point| &point.id == wanted).ok_or(ABSENT)?;
        ordered.push(held.remove(at));
    }
    if !held.is_empty() {
        return Err(ABSENT);
    }
    for (seq, point) in (1_i32..).zip(ordered.iter_mut()) {
        if point.seq != seq {
            sqlx::query("UPDATE oe_photos_site_walk_point SET seq = $2, updated_at = clock_timestamp() WHERE id = $1")
                .bind(&point.id)
                .bind(seq)
                .execute(change.db())
                .await?;
            point.seq = seq;
        }
    }
    let out = points_out(change.db(), &ordered).await?;
    done(change, Reply::json(&out)?, Events::Silent("Python publishes none for an order"))
}

async fn delete_point(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let walk = locked(&ctx, &user, &mut change).await?;
    let gone = sqlx::query("DELETE FROM oe_photos_site_walk_point WHERE id = $1 AND walk_id = $2")
        .bind(ctx.id("point_id")?)
        .bind(&walk.id)
        .execute(change.db())
        .await?
        .rows_affected();
    if gone == 0 {
        return Err(ABSENT);
    }
    done(change, Reply::nothing(), Events::Silent("Python publishes none for a point"))
}
