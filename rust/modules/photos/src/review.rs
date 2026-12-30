//! Turning down an AI suggestion, filling an album and pinning a photo to a sheet. A
//! record that is not there is refused in Python's translated words.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{id, list, stripped, text, whole},
    moment, new_id, projects,
    stored::{self, Record, failed},
};
use serde::Serialize;
use serde_json::json;

pub(crate) fn routes(module: Module) -> Module {
    let photo = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    module
        .write(
            "reject_suggestion",
            Method::POST,
            "/api/v1/photos/ai/{suggestion_id}/reject/",
            photo("photos.ai.review"),
            State::On,
            reject_suggestion,
        )
        .write_body(
            "add_album_items",
            Method::POST,
            "/api/v1/photos/albums/{album_id}/items/",
            photo("photos.edit"),
            State::On,
            add_album_items,
        )
        .write_body(
            "create_pin",
            Method::POST,
            "/api/v1/photos/{photo_id}/pins/",
            photo("photos.edit"),
            State::On,
            create_pin,
        )
}

const ABSENT: Stop = Stop::Forward("Python words this refusal");

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("photos keep no history of this");
    Ok(change.done(reply, history, Events::Silent("nor do they publish an event")))
}

async fn project_of_photo(photo: &str, change: &mut Change) -> Result<String, Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_documents_photo WHERE id = $1")
            .bind(photo)
            .fetch_optional(change.db())
            .await?;
    project.ok_or(ABSENT)
}

#[derive(Serialize)]
struct Suggestion {
    id: String,
    photo_id: String,
    kind: String,
    payload: Record,
    confidence: f64,
    provider: Option<String>,
    model: Option<String>,
    status: &'static str,
    reviewed_by: String,
    reviewed_at: String,
    created_at: String,
}

async fn reject_suggestion(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let suggestion = ctx.id("suggestion_id")?;
    type Row = (String, String, String, f64, Option<String>, Option<String>, String, String);
    let row: Option<Row> = sqlx::query_as(concat!(
        "SELECT photo_id::text, kind, payload::text, confidence::float8, provider, model, status, ",
        moment!("created_at"),
        " FROM oe_photos_ai_suggestion WHERE id = $1 AND kind IN ('caption', 'tags', 'progress', 'hazard') \
         FOR UPDATE"
    ))
    .bind(suggestion)
    .fetch_optional(change.db())
    .await?;
    let (photo, kind, payload, confidence, provider, model, status, created_at) = row.ok_or(ABSENT)?;
    let project = project_of_photo(&photo, &mut change).await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status != "pending" {
        return Err(ABSENT);
    }
    let payload = stored::read::<Record>(&payload)
        .filter(|_| stored::plain(confidence))
        .ok_or(Stop::Forward("a stored suggestion Python writes its own way"))?;
    let reviewed_at: String = sqlx::query_scalar(concat!(
        "UPDATE oe_photos_ai_suggestion SET status = 'rejected', reviewed_by = $2, reviewed_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE id = $1 RETURNING ",
        moment!("reviewed_at")
    ))
    .bind(suggestion)
    .bind(&user.id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&Suggestion {
        id: suggestion.to_owned(),
        photo_id: photo,
        kind,
        payload,
        confidence,
        provider,
        model,
        status: "rejected",
        reviewed_by: user.id.clone(),
        reviewed_at,
        created_at,
    })?;
    done(change, reply)
}

struct Items {
    photos: Vec<String>,
}

impl Input for Items {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut photos: Vec<String> = Vec::new();
        for photo in fields.get("photo_ids", list(1, 500, id))?.required()? {
            if !photos.contains(&photo) {
                photos.push(photo);
            }
        }
        Ok(Self { photos })
    }
}

async fn add_album_items(ctx: Ctx, user: Principal, items: Items, mut change: Change) -> Result<Written, Stop> {
    let album = ctx.id("album_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_photos_album WHERE id = $1 FOR UPDATE")
            .bind(album)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(ABSENT)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    for photo in &items.photos {
        if project_of_photo(photo, &mut change).await? != project {
            return Err(ABSENT);
        }
    }
    let added = sqlx::query(
        "INSERT INTO oe_photos_album_item (album_id, photo_id, position) \
         SELECT $1, sent.id, (SELECT count(*) FROM oe_photos_album_item WHERE album_id = $1) \
         + row_number() OVER (ORDER BY sent.at) - 1 \
         FROM unnest($2::text[]) WITH ORDINALITY sent (id, at) \
         WHERE NOT EXISTS (SELECT 1 FROM oe_photos_album_item held WHERE held.album_id = $1 AND held.photo_id = sent.id)",
    )
    .bind(album)
    .bind(&items.photos)
    .execute(change.db())
    .await?
    .rows_affected();
    sqlx::query(
        "UPDATE oe_photos_album SET cover_photo_id = $2, updated_at = clock_timestamp() \
         WHERE id = $1 AND cover_photo_id IS NULL",
    )
    .bind(album)
    .bind(items.photos.first())
    .execute(change.db())
    .await?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_photos_album_item WHERE album_id = $1")
        .bind(album)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let reply = Reply::json(&json!({ "added": added, "photo_count": count }))?;
    done(change, reply)
}

struct Pin {
    document_id: String,
    page: i64,
    x: f64,
    y: f64,
    note: Option<String>,
}

fn share(value: &serde_json::Value) -> Option<f64> {
    value.as_f64().filter(|at| (0.0..=1.0).contains(at) && stored::plain(*at))
}

impl Input for Pin {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The pin schema of the plan room strips the note after its length was checked.
        let note = |value: &serde_json::Value| text(0, 2000)(value).and_then(|_| stripped(0, 2000)(value));
        Ok(Self {
            document_id: fields.get("document_id", text(1, 255))?.required()?,
            page: fields.get("page", whole(1, i64::from(i32::MAX)))?.or(1)?,
            x: fields.get("x", share)?.required()?,
            y: fields.get("y", share)?.required()?,
            note: fields.get("note", note)?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Pinned {
    id: String,
    document_id: String,
    page: i64,
    x: f64,
    y: f64,
    note: Option<String>,
    photo_ref: String,
}

async fn create_pin(ctx: Ctx, user: Principal, pin: Pin, mut change: Change) -> Result<Written, Stop> {
    let photo = ctx.id("photo_id")?;
    let project = project_of_photo(photo, &mut change).await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let sheet: Option<(String, String)> =
        sqlx::query_as("SELECT id::text, project_id::text FROM oe_documents_document WHERE id = $1")
            .bind(&pin.document_id)
            .fetch_optional(change.db())
            .await?;
    // Another spelling of an id finds nothing here; Python reads it, and refuses a missing sheet.
    let document = sheet.filter(|(_, held)| *held == project).ok_or(ABSENT)?.0;
    let id = new_id();
    let photo_ref = format!("photo:{photo}");
    sqlx::query(
        "INSERT INTO oe_plan_pin (id, created_at, updated_at, project_id, document_id, page, x, y, note, photo_ref, \
         created_by, metadata) SELECT $1, t, t, $2, $3, $4::int8::int4, $5, $6, $7, $8, $9, '{}'::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(&document)
    .bind(pin.page)
    .bind(pin.x)
    .bind(pin.y)
    .bind(&pin.note)
    .bind(&photo_ref)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Pinned {
        id,
        document_id: document,
        page: pin.page,
        x: pin.x,
        y: pin.y,
        note: pin.note,
        photo_ref,
    })?
    .created();
    done(change, reply)
}
