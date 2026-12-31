//! Documents: the photos, the drawing sheets, the links to model elements and the shared links. Files,
//! uploads and the document register stay in Python, as does every refusal.

mod reads;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{id, list, record, stripped},
    json, moment, new_id, projects,
    stored::{Fraction, Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json as value};

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");

/// `PHOTO_CATEGORIES`.
const CATEGORIES: [&str; 7] = ["site", "progress", "defect", "delivery", "safety", "aerial", "other"];

#[must_use]
pub fn module() -> Module {
    let by_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the photo, or of the document and the element",
    };
    reads::add(Module::new("documents"))
        .write_body(
            "update_photo",
            Method::PATCH,
            "/api/v1/documents/photos/{photo_id}",
            by_record("documents.update"),
            State::On,
            update_photo,
        )
        .write_body(
            "create_bim_link",
            Method::POST,
            "/api/v1/documents/bim-links/",
            by_record("documents.create"),
            State::On,
            create_bim_link,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for this");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

async fn reachable(ctx: &Ctx, user: &Principal, project: &str) -> Result<(), Stop> {
    projects::check(&ctx.pool, project, user, Rule::Shared).await.map_err(|_| REFUSED)
}

/// `PhotoUpdate`. A place in the project's location tree is left to Python, which looks it up.
struct PhotoPatch {
    caption: Option<Option<String>>,
    tags: Option<Vec<String>>,
    category: Option<String>,
    unplaced: bool,
}

/// A field whose column takes no `null`.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Is(value) => Ok(Some(value)),
        Field::Absent => Ok(None),
        Field::Null => Err(REFUSED),
    }
}

impl Input for PhotoPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let category = |sent: &Value| stripped(0, usize::MAX)(sent).filter(|word| CATEGORIES.contains(&word.as_str()));
        Ok(Self {
            caption: fields.get("caption", stripped(0, usize::MAX))?.sent(),
            tags: kept(fields.get("tags", list(0, usize::MAX, stripped(0, usize::MAX)))?)?,
            category: kept(fields.get("category", category)?)?,
            unplaced: matches!(fields.get("location_id", |_| None::<()>)?, Field::Null),
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Photo {
    id: Id,
    project_id: Id,
    document_id: Option<String>,
    filename: String,
    file_path: String,
    caption: Option<String>,
    gps_lat: Option<Fraction>,
    gps_lon: Option<Fraction>,
    tags: Stored<Vec<String>>,
    taken_at: Option<String>,
    category: String,
    metadata: Stored<Record>,
    created_by: String,
    created_at: String,
    updated_at: String,
    has_thumbnail: bool,
    location_id: Option<Id>,
}

macro_rules! photo_columns {
    () => {
        concat!(
            "p.id, p.project_id, p.document_id, p.filename, '' AS file_path, p.caption, p.gps_lat, p.gps_lon, ",
            "p.tags::text AS tags, ",
            moment!("p.taken_at"),
            " AS taken_at, p.category, p.metadata::text AS metadata, p.created_by, ",
            moment!("p.created_at"),
            " AS created_at, ",
            moment!("p.updated_at"),
            " AS updated_at, coalesce(p.thumbnail_path, '') <> '' AS has_thumbnail, p.location_id"
        )
    };
}
pub(crate) use photo_columns;

async fn update_photo(ctx: Ctx, user: Principal, patch: PhotoPatch, mut change: Change) -> Result<Written, Stop> {
    let photo = ctx.id("photo_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_documents_photo WHERE id = $1 FOR UPDATE")
            .bind(photo)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    reachable(&ctx, &user, &project.ok_or(REFUSED)?).await?;
    let mut update = Update::new("oe_documents_photo");
    if let Some(caption) = patch.caption {
        update.put("caption", caption, "");
    }
    if let Some(tags) = patch.tags {
        update.put("tags", json::dumps(&value!(tags)), "::text::json");
    }
    if let Some(category) = patch.category {
        update.put("category", category, "");
    }
    if patch.unplaced {
        update.put("location_id", None::<String>, "");
    }
    update.run(photo, change.db()).await?;
    let row: Photo = sqlx::query_as(concat!("SELECT ", photo_columns!(), " FROM oe_documents_photo p WHERE p.id = $1"))
        .bind(photo)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    Ok(done(change, Reply::json(&row)?))
}

/// `DocumentBIMLinkCreate`.
struct NewLink {
    document: String,
    element: String,
    kind: String,
    confidence: Option<String>,
    region: Option<Map<String, Value>>,
    metadata: Map<String, Value>,
}

/// A record whose keys Python would not rewrite: it strips the spaces around them.
fn tidy(sent: &Value) -> Option<Map<String, Value>> {
    record(sent).filter(|map| map.keys().all(|key| key.trim() == key))
}

impl Input for NewLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            document: fields.get("document_id", id)?.required()?,
            element: fields.get("bim_element_id", id)?.required()?,
            kind: fields.get("link_type", stripped(0, 50))?.or("manual".to_string())?,
            confidence: fields.get("confidence", stripped(0, 10))?.optional(),
            region: fields.get("region_bbox", tidy)?.optional(),
            metadata: fields.get("metadata", tidy)?.or(Map::new())?,
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Link {
    id: Id,
    document_id: Id,
    bim_element_id: Id,
    link_type: String,
    confidence: Option<String>,
    region_bbox: Option<Stored<Record>>,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! link_columns {
    () => {
        concat!(
            "l.id, l.document_id, l.bim_element_id, l.link_type, l.confidence, ",
            "nullif(l.region_bbox::text, 'null') AS region_bbox, l.created_by, l.metadata::text AS metadata, ",
            moment!("l.created_at"),
            " AS created_at, ",
            moment!("l.updated_at"),
            " AS updated_at"
        )
    };
}
pub(crate) use link_columns;

async fn create_bim_link(ctx: Ctx, user: Principal, new: NewLink, mut change: Change) -> Result<Written, Stop> {
    let document: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_documents_document WHERE id = $1")
        .bind(&new.document)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    reachable(&ctx, &user, &document.ok_or(REFUSED)?).await?;
    let model: Option<String> = sqlx::query_scalar(
        "SELECT m.project_id FROM oe_bim_element e JOIN oe_bim_model m ON m.id = e.model_id WHERE e.id = $1",
    )
    .bind(&new.element)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    reachable(&ctx, &user, &model.ok_or(REFUSED)?).await?;
    let linked: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_documents_bim_link WHERE document_id = $1 AND bim_element_id = $2)",
    )
    .bind(&new.document)
    .bind(&new.element)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if linked {
        return Err(REFUSED);
    }
    let made = new_id();
    sqlx::query(
        "INSERT INTO oe_documents_bim_link (id, created_at, updated_at, document_id, bim_element_id, link_type, \
         confidence, region_bbox, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&made)
    .bind(&new.document)
    .bind(&new.element)
    .bind(new.kind)
    .bind(new.confidence)
    // Python stores a missing region as the JSON value null, not as NULL.
    .bind(json::dumps(&new.region.map_or(Value::Null, Value::Object)))
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row: Link =
        sqlx::query_as(concat!("SELECT ", link_columns!(), " FROM oe_documents_bim_link l WHERE l.id = $1"))
            .bind(&made)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    Ok(done(change, Reply::json(&row)?.ordered_as(&new.metadata)?.created()))
}
