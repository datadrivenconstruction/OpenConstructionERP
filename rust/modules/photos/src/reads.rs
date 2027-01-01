//! Reading albums, photos by id or target, comparisons, pins and suggestions, and the three
//! plain writes beside them. Refusals are translated, so Python answers them.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, Update,
    Written, ask,
    body::{id, text, whole},
    moment, new_id, projects,
    stored::{self, Fraction, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;
use std::collections::HashMap;

const READ: Option<&str> = Some("photos.read");
const EDIT: Option<&str> = Some("photos.edit");
const ABSENT: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn declare(module: Module) -> Module {
    let listed = Access::Project { permission: READ, rule: Rule::Shared };
    let record = |permission| Access::NoProject { permission, reason: "the handler checks the project of the record" };
    let in_project = Access::ProjectInBody { permission: EDIT, rule: Rule::Shared };
    module
        .get("list_albums", "/api/v1/photos/albums/", listed, State::On, list_albums)
        .get("photos_by_target", "/api/v1/photos/by-target/", listed, State::On, photos_by_target)
        .reading(|ctx| target_asked(ctx).map(drop))
        .get("list_compares", "/api/v1/photos/compare/", listed, State::On, list_compares)
        .get("get_compare", "/api/v1/photos/compare/{compare_id}/", record(READ), State::On, get_compare)
        .get("get_photo", "/api/v1/photos/{photo_id}/", record(READ), State::On, get_photo)
        .get("list_pins", "/api/v1/photos/{photo_id}/pins/", record(READ), State::On, list_pins)
        .get("list_suggestions", "/api/v1/photos/{photo_id}/ai/", record(READ), State::On, list_suggestions)
        .write_body(
            "update_album",
            Method::PATCH,
            "/api/v1/photos/albums/{album_id}/",
            record(EDIT),
            State::On,
            update_album,
        )
        .write_body("create_compare", Method::POST, "/api/v1/photos/compare/", in_project, State::On, create_compare)
        .write("remove_link", Method::DELETE, "/api/v1/photos/{photo_id}/links/", record(EDIT), State::On, remove_link)
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn page(ctx: &Ctx, default: i64) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 500)?.unwrap_or(default)))
}

#[derive(Serialize, sqlx::FromRow)]
struct Album {
    id: String,
    project_id: String,
    name: String,
    description: Option<String>,
    cover_photo_id: Option<String>,
    sort_order: i32,
    photo_count: i64,
    created_at: String,
}

macro_rules! albums {
    ($tail:literal) => {
        concat!(
            "SELECT a.id::text AS id, a.project_id::text AS project_id, a.name, a.description, \
             a.cover_photo_id::text AS cover_photo_id, a.sort_order, \
             (SELECT count(*) FROM oe_photos_album_item i WHERE i.album_id = a.id) AS photo_count, ",
            moment!("a.created_at"),
            " AS created_at FROM oe_photos_album a WHERE ",
            $tail
        )
    };
}

async fn list_albums(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = page(&ctx, 200)?;
    let project = ctx.project()?;
    let items: Vec<Album> =
        sqlx::query_as(albums!("a.project_id = $1 ORDER BY a.sort_order, a.name, a.id LIMIT $2 OFFSET $3"))
            .bind(project)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_photos_album WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Listed { items, total, offset, limit })
}

#[derive(sqlx::FromRow)]
struct Photo {
    id: String,
    project_id: String,
    filename: String,
    caption: Option<String>,
    category: String,
    tags: Stored<Vec<String>>,
    taken_at: Option<String>,
    created_at: Option<String>,
    created_by: String,
    gps_lat: Option<Fraction>,
    gps_lon: Option<Fraction>,
    gps_accuracy_m: Option<Fraction>,
    width: Option<i32>,
    height: Option<i32>,
    sha256: Option<String>,
    source_module: String,
    source_id: Option<String>,
    metadata: Stored<Record>,
    thumb_status: String,
    location_id: Option<String>,
    zone: Option<String>,
    is_archived: bool,
    is_panorama: bool,
    projection: Option<String>,
}

const PHOTOS: &str = concat!(
    "SELECT id::text AS id, project_id::text AS project_id, filename, caption, category, tags::text AS tags, ",
    moment!("taken_at"),
    " AS taken_at, ",
    moment!("created_at"),
    " AS created_at, coalesce(created_by, '') AS created_by, gps_lat, gps_lon, gps_accuracy_m, width, height, \
     sha256, coalesce(nullif(source_module, ''), 'documents') AS source_module, source_id, \
     metadata::text AS metadata, coalesce(nullif(thumb_status, ''), 'pending') AS thumb_status, \
     location_id::text AS location_id, zone, coalesce(is_archived, false) AS is_archived, \
     coalesce(is_panorama, false) AS is_panorama, projection \
     FROM oe_documents_photo WHERE id = ANY($1)"
);

/// A metadata value that is text or nothing.
fn words(value: Option<&Value>) -> Result<Value, Stop> {
    match value {
        None | Some(Value::Null) => Ok(Value::Null),
        Some(Value::String(text)) => Ok(Value::String(text.clone())),
        Some(_) => Err(Stop::Forward("metadata of another shape")),
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Link {
    id: String,
    photo_id: String,
    target_kind: String,
    target_id: String,
    created_by: Option<String>,
    created_at: Option<String>,
}

/// The photos of these ids, in this order, as `with_links` of Python writes them.
pub(crate) async fn photos(db: &mut PgConnection, ids: &[String]) -> Result<Vec<Value>, Stop> {
    let rows: Vec<Photo> = sqlx::query_as(PHOTOS).bind(ids).fetch_all(&mut *db).await.map_err(failed)?;
    let mut rows: HashMap<String, Photo> = rows.into_iter().map(|row| (row.id.clone(), row)).collect();
    let links: Vec<Link> = sqlx::query_as(concat!(
        "SELECT id::text AS id, photo_id::text AS photo_id, target_kind, target_id, created_by, ",
        moment!("created_at"),
        " AS created_at FROM oe_photos_link l WHERE photo_id = ANY($1) ORDER BY l.created_at"
    ))
    .bind(ids)
    .fetch_all(&mut *db)
    .await?;
    // Python leaves the order of equal moments and of the albums to the database.
    if links.windows(2).any(|two| two[0].created_at == two[1].created_at) {
        return Err(Stop::Forward("links made at one moment"));
    }
    let held: Vec<(String, String)> =
        sqlx::query_as("SELECT photo_id::text, album_id::text FROM oe_photos_album_item WHERE photo_id = ANY($1)")
            .bind(ids)
            .fetch_all(&mut *db)
            .await?;
    let mut out = Vec::with_capacity(ids.len());
    for wanted in ids {
        let row = rows.remove(wanted).ok_or(ABSENT)?;
        let albums: Vec<&String> = held.iter().filter(|(photo, _)| photo == wanted).map(|(_, album)| album).collect();
        if albums.len() > 1 {
            return Err(Stop::Forward("a photo in several albums"));
        }
        let meta = &row.metadata.0;
        if meta.get("evidence").is_some_and(Value::is_object) {
            return Err(Stop::Forward("a photo with an evidence record"));
        }
        let panorama = match meta.get("panorama") {
            Some(Value::Object(fields)) => words(fields.get("source"))?,
            _ => Value::Null,
        };
        let mine: Vec<&Link> = links.iter().filter(|link| &link.photo_id == wanted).collect();
        out.push(json!({
            "id": row.id,
            "project_id": row.project_id,
            "filename": row.filename,
            "caption": row.caption,
            "category": row.category,
            "tags": row.tags.0,
            "taken_at": row.taken_at,
            "created_at": row.created_at,
            "created_by": row.created_by,
            "gps_lat": row.gps_lat,
            "gps_lon": row.gps_lon,
            "gps_accuracy_m": row.gps_accuracy_m,
            "width": row.width,
            "height": row.height,
            "sha256": row.sha256,
            "source_module": row.source_module,
            "source_id": row.source_id,
            "category_suggestion": meta.get("category_suggestion").filter(|value| value.is_object()),
            "thumb_status": row.thumb_status,
            "location_id": row.location_id,
            "zone": row.zone,
            "is_archived": row.is_archived,
            "evidence_grade": "none",
            "taken_at_source": words(meta.get("taken_at_source"))?,
            "is_panorama": row.is_panorama,
            "projection": row.projection,
            "panorama_source": panorama,
            "file_url": format!("/api/v1/photos/{wanted}/file/"),
            "thumb_url": format!("/api/v1/photos/{wanted}/thumb/"),
            "preview_url": row.is_panorama.then(|| format!("/api/v1/photos/{wanted}/preview/")),
            "links": mine,
            "album_ids": albums,
        }));
    }
    Ok(out)
}

/// The photo of the path, once the user may open its project.
async fn opened(ctx: &Ctx, user: &Principal) -> Result<String, Stop> {
    let photo = ctx.id("photo_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id::text FROM oe_documents_photo WHERE id = $1")
        .bind(photo)
        .fetch_optional(&ctx.pool)
        .await?;
    projects::check(&ctx.pool, &project.ok_or(ABSENT)?, user, Rule::Shared).await?;
    Ok(photo.to_owned())
}

async fn get_photo(ctx: Ctx, user: Principal) -> Outcome {
    let photo = opened(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    let out = photos(&mut db, &[photo]).await?;
    Reply::json(out.first().ok_or(ABSENT)?)
}

/// Kind and id of the record, offset and limit.
fn target_asked(ctx: &Ctx) -> Result<(&str, &str, i64, i64), Stop> {
    let kind = ask::required(ask::text(ctx, "kind", 1, usize::MAX)?)?;
    let target = ask::required(ask::text(ctx, "id", 1, 64)?)?;
    let (offset, limit) = page(ctx, 200)?;
    Ok((kind, target, offset, limit))
}

async fn photos_by_target(ctx: Ctx, _: Principal) -> Outcome {
    let (kind, target, offset, limit) = target_asked(&ctx)?;
    let project = ctx.project()?;
    let ids: Vec<String> = sqlx::query_scalar(
        "SELECT p.id::text FROM oe_documents_photo p WHERE p.project_id = $1 AND p.is_archived IS FALSE \
         AND p.id IN (SELECT photo_id FROM oe_photos_link WHERE target_kind = $2 AND target_id = $3) \
         ORDER BY coalesce(p.taken_at, p.created_at) DESC, p.id DESC LIMIT $4 OFFSET $5",
    )
    .bind(project)
    .bind(kind)
    .bind(target)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_documents_photo p WHERE p.project_id = $1 AND p.is_archived IS FALSE \
         AND p.id IN (SELECT photo_id FROM oe_photos_link WHERE target_kind = $2 AND target_id = $3)",
    )
    .bind(project)
    .bind(kind)
    .bind(target)
    .fetch_one(&ctx.pool)
    .await?;
    let mut db = ctx.pool.acquire().await?;
    let items = photos(&mut db, &ids).await?;
    Reply::json(&Listed { items, total, offset, limit })
}

#[derive(sqlx::FromRow)]
struct Compare {
    id: String,
    project_id: String,
    title: String,
    before_photo_id: String,
    after_photo_id: String,
    created_at: Option<String>,
}

macro_rules! compares {
    ($tail:literal) => {
        concat!(
            "SELECT c.id::text AS id, c.project_id::text AS project_id, c.title, \
             c.before_photo_id::text AS before_photo_id, c.after_photo_id::text AS after_photo_id, ",
            moment!("c.created_at"),
            " AS created_at FROM oe_photos_compare c WHERE ",
            $tail
        )
    };
}

async fn compare_out(db: &mut PgConnection, row: Compare) -> Result<Value, Stop> {
    let before = photos(db, std::slice::from_ref(&row.before_photo_id)).await?;
    let after = photos(db, std::slice::from_ref(&row.after_photo_id)).await?;
    Ok(json!({
        "id": row.id,
        "project_id": row.project_id,
        "title": row.title,
        "before": before.first().ok_or(ABSENT)?,
        "after": after.first().ok_or(ABSENT)?,
        "created_at": row.created_at,
    }))
}

async fn list_compares(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = page(&ctx, 100)?;
    let project = ctx.project()?;
    let rows: Vec<Compare> =
        sqlx::query_as(compares!("c.project_id = $1 ORDER BY c.created_at DESC, c.id LIMIT $2 OFFSET $3"))
            .bind(project)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_photos_compare WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    let mut db = ctx.pool.acquire().await?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        items.push(compare_out(&mut db, row).await?);
    }
    Reply::json(&Listed { items, total, offset, limit })
}

async fn get_compare(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Compare> = sqlx::query_as(compares!("c.id = $1"))
        .bind(ctx.id("compare_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(ABSENT)?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&compare_out(&mut db, row).await?)
}

#[derive(Serialize, sqlx::FromRow)]
struct Pin {
    id: String,
    document_id: String,
    page: i32,
    x: Fraction,
    y: Fraction,
    note: Option<String>,
    photo_ref: Option<String>,
}

async fn list_pins(ctx: Ctx, user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx, 200)?;
    let photo = opened(&ctx, &user).await?;
    let pinned = format!("photo:{photo}");
    let items: Vec<Pin> = sqlx::query_as(
        "SELECT p.id::text AS id, p.document_id::text AS document_id, p.page, p.x, p.y, p.note, p.photo_ref \
         FROM oe_plan_pin p JOIN oe_documents_photo f ON f.project_id = p.project_id \
         WHERE f.id = $1 AND p.photo_ref = $2 ORDER BY p.id LIMIT $3 OFFSET $4",
    )
    .bind(&photo)
    .bind(&pinned)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_plan_pin p JOIN oe_documents_photo f ON f.project_id = p.project_id \
         WHERE f.id = $1 AND p.photo_ref = $2",
    )
    .bind(&photo)
    .bind(&pinned)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&Listed { items, total, offset, limit })
}

#[derive(Serialize, sqlx::FromRow)]
struct Suggestion {
    id: String,
    photo_id: String,
    kind: String,
    payload: Stored<Record>,
    confidence: f64,
    provider: Option<String>,
    model: Option<String>,
    status: String,
    reviewed_by: Option<String>,
    reviewed_at: Option<String>,
    created_at: Option<String>,
}

async fn list_suggestions(ctx: Ctx, user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx, 100)?;
    let photo = opened(&ctx, &user).await?;
    let items: Vec<Suggestion> = sqlx::query_as(concat!(
        "SELECT s.id::text AS id, s.photo_id::text AS photo_id, s.kind, s.payload::text AS payload, \
         s.confidence::float8 AS confidence, s.provider, s.model, s.status, s.reviewed_by::text AS reviewed_by, ",
        moment!("s.reviewed_at"),
        " AS reviewed_at, ",
        moment!("s.created_at"),
        " AS created_at FROM oe_photos_ai_suggestion s WHERE s.photo_id = $1 \
         AND s.kind IN ('caption', 'tags', 'progress', 'hazard') ORDER BY s.created_at DESC, s.id LIMIT $2 OFFSET $3"
    ))
    .bind(&photo)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    if items.iter().any(|item| !stored::plain(item.confidence)) {
        return Err(Stop::Forward("a stored confidence Python writes its own way"));
    }
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_photos_ai_suggestion WHERE photo_id = $1 \
         AND kind IN ('caption', 'tags', 'progress', 'hazard')",
    )
    .bind(&photo)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&Listed { items, total, offset, limit })
}

struct AlbumPatch {
    name: Option<String>,
    description: Option<Option<String>>,
    cover: Option<Option<String>>,
    order: Option<i32>,
}

impl Input for AlbumPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let order = match fields.get("sort_order", whole(i64::from(i32::MIN), i64::from(i32::MAX)))?.sent() {
            None => None,
            Some(order) => {
                Some(order.and_then(|at| i32::try_from(at).ok()).ok_or(Stop::Forward("a place Python fails on"))?)
            }
        };
        let name = match fields.get("name", text(1, 200))?.sent() {
            None => None,
            Some(name) => Some(py_strip(&name.ok_or(Stop::Forward("a name Python fails on"))?).to_owned()),
        };
        Ok(Self {
            name,
            description: fields.get("description", text(0, 4000))?.sent(),
            cover: fields.get("cover_photo_id", id)?.sent(),
            order,
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    project_id: String,
    name: String,
    description: Option<String>,
    cover_photo_id: Option<String>,
    sort_order: i32,
}

async fn update_album(ctx: Ctx, user: Principal, sent: AlbumPatch, mut change: Change) -> Result<Written, Stop> {
    let album = ctx.id("album_id")?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT project_id::text AS project_id, name, description, cover_photo_id::text AS cover_photo_id, \
         sort_order FROM oe_photos_album WHERE id = $1 FOR UPDATE",
    )
    .bind(album)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(ABSENT)?;
    projects::check(&ctx.pool, &held.project_id, &user, Rule::Shared).await?;
    if let Some(name) = &sent.name {
        let taken: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_photos_album WHERE project_id = $1 AND name = $2 AND id <> $3)",
        )
        .bind(&held.project_id)
        .bind(name)
        .bind(album)
        .fetch_one(change.db())
        .await?;
        if taken {
            return Err(Stop::Forward("a name that is taken"));
        }
    }
    if let Some(Some(cover)) = &sent.cover {
        let there: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_documents_photo WHERE id = $1 AND project_id = $2)")
                .bind(cover)
                .bind(&held.project_id)
                .fetch_one(change.db())
                .await?;
        if !there {
            return Err(ABSENT);
        }
    }
    let mut update = Update::new("oe_photos_album");
    if let Some(name) = sent.name {
        update.set("name", &held.name, name);
    }
    if let Some(description) = sent.description {
        update.set("description", &held.description, description);
    }
    if let Some(cover) = sent.cover {
        update.set("cover_photo_id", &held.cover_photo_id, cover);
    }
    if let Some(order) = sent.order {
        update.set("sort_order", &held.sort_order, order);
    }
    update.run(album, change.db()).await?;
    let out: Album = sqlx::query_as(albums!("a.id = $1")).bind(album).fetch_one(change.db()).await.map_err(failed)?;
    let history = History::Silent("photos keep no history of this");
    Ok(change.done(Reply::json(&out)?, history, Events::Silent("nor do they publish an event")))
}

struct NewCompare {
    project: String,
    before: String,
    after: String,
    title: String,
}

impl Input for NewCompare {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let title = fields.get("title", text(0, 200))?.or(String::new())?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            before: fields.get("before_photo_id", id)?.required()?,
            after: fields.get("after_photo_id", id)?.required()?,
            title: py_strip(&title).to_owned(),
        })
    }
}

async fn create_compare(_: Ctx, user: Principal, new: NewCompare, mut change: Change) -> Result<Written, Stop> {
    if new.before == new.after {
        return Err(ABSENT);
    }
    let pair = [new.before.clone(), new.after.clone()];
    let found: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_documents_photo WHERE id = ANY($1) AND project_id = $2")
            .bind(&pair[..])
            .bind(&new.project)
            .fetch_one(change.db())
            .await?;
    if found != 2 {
        return Err(ABSENT);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_photos_compare \
         (id, created_at, updated_at, project_id, before_photo_id, after_photo_id, title, created_by) \
         SELECT $1, now, now, $2, $3, $4, $5, $6 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.before)
    .bind(&new.after)
    .bind(&new.title)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: Compare = sqlx::query_as(compares!("c.id = $1")).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let out = compare_out(change.db(), row).await?;
    let history = History::Silent("photos keep no history of this");
    Ok(change.done(Reply::json(&out)?.created(), history, Events::Silent("nor do they publish an event")))
}

async fn remove_link(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let kind = ask::required(ask::text(&ctx, "target_kind", 0, usize::MAX)?)?;
    let target = ask::required(ask::text(&ctx, "target_id", 0, usize::MAX)?)?;
    let photo = opened(&ctx, &user).await?;
    let removed = sqlx::query("DELETE FROM oe_photos_link WHERE photo_id = $1 AND target_kind = $2 AND target_id = $3")
        .bind(&photo)
        .bind(kind)
        .bind(target)
        .execute(change.db())
        .await?
        .rows_affected();
    if removed == 0 {
        return Err(ABSENT);
    }
    let history = History::Silent("photos keep no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor do they publish an event")))
}
