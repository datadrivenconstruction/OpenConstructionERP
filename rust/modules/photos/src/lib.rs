//! Photos: making an album, deleting one and taking photos out of it, and what is done with a single
//! photo. Every refusal is translated, so it is left to Python.

mod change;
mod files;
mod listing;
mod reads;
mod review;
mod walks;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{id, list, text, whole},
    moment, new_id, projects,
    text::py_strip,
};
use serde::Serialize;

const PERMISSION: Option<&str> = Some("photos.edit");
const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));

#[must_use]
pub fn module() -> Module {
    let in_project = Access::ProjectInBody { permission: PERMISSION, rule: Rule::Shared };
    let album = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the album" };
    let module = Module::new("photos")
        .write_body("create_album", Method::POST, "/api/v1/photos/albums/", in_project, State::On, create_album)
        .write("delete_album", Method::DELETE, "/api/v1/photos/albums/{album_id}/", album, State::On, delete_album)
        .write_body(
            "remove_album_items",
            Method::POST,
            "/api/v1/photos/albums/{album_id}/items/remove/",
            album,
            State::On,
            remove_album_items,
        );
    let module = walks::declare(change::declare(listing::declare(reads::declare(review::routes(module)))));
    files::declare(module)
}

struct NewAlbum {
    project: String,
    name: String,
    description: Option<String>,
    order: i32,
}

impl Input for NewAlbum {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let order = fields.get("sort_order", whole(i64::from(i32::MIN), i64::from(i32::MAX)))?.or(0)?;
        let name = fields.get("name", text(1, 200))?.required()?;
        let name = py_strip(&name).to_owned();
        if name.is_empty() {
            return Err(Stop::Forward("an album without a name"));
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name,
            description: fields.get("description", text(0, 4000))?.optional(),
            order: i32::try_from(order).map_err(|_| Stop::Forward("a large place"))?,
        })
    }
}

#[derive(Serialize)]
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

async fn create_album(_: Ctx, user: Principal, new: NewAlbum, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    let created: Option<String> = sqlx::query_scalar(concat!(
        "INSERT INTO oe_photos_album AS t \
         (id, created_at, updated_at, project_id, name, description, sort_order, created_by) \
         SELECT $1, now, now, $2, $3, $4, $5, $6 FROM clock_timestamp() now \
         ON CONFLICT (project_id, name) DO NOTHING RETURNING ",
        moment!("t.created_at")
    ))
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.description)
    .bind(new.order)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    let album = Album {
        id,
        project_id: new.project,
        name: new.name,
        description: new.description,
        cover_photo_id: None,
        sort_order: new.order,
        photo_count: 0,
        created_at: created.ok_or(Stop::Forward("a name that is taken"))?,
    };
    let reply = Reply::json(&album)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The cover of the album in the path, locked, if the user may open its project.
async fn cover(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Option<String>, Stop> {
    let row: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT project_id, cover_photo_id FROM oe_photos_album WHERE id = $1 FOR UPDATE")
            .bind(ctx.id("album_id")?)
            .fetch_optional(change.db())
            .await?;
    let (project, cover) = row.ok_or(Stop::Forward("no such album"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(cover)
}

async fn delete_album(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    cover(&ctx, &user, &mut change).await?;
    // The list of its photos goes with it, by the foreign key.
    sqlx::query("DELETE FROM oe_photos_album WHERE id = $1").bind(ctx.id("album_id")?).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

struct Items {
    photos: Vec<String>,
}

impl Input for Items {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { photos: fields.get("photo_ids", list(1, 500, id))?.required()? })
    }
}

#[derive(Serialize)]
struct Removed {
    removed: u64,
    photo_count: i64,
}

async fn remove_album_items(ctx: Ctx, user: Principal, items: Items, mut change: Change) -> Result<Written, Stop> {
    let cover = cover(&ctx, &user, &mut change).await?;
    let album = ctx.id("album_id")?;
    let done = sqlx::query("DELETE FROM oe_photos_album_item WHERE album_id = $1 AND photo_id = ANY($2)")
        .bind(album)
        .bind(&items.photos)
        .execute(change.db())
        .await?;
    if cover.is_some_and(|cover| items.photos.contains(&cover)) {
        sqlx::query(
            "UPDATE oe_photos_album SET cover_photo_id = (SELECT photo_id FROM oe_photos_album_item \
             WHERE album_id = $1 ORDER BY position LIMIT 1), updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(album)
        .execute(change.db())
        .await?;
    }
    let photo_count: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_photos_album_item WHERE album_id = $1")
        .bind(album)
        .fetch_one(change.db())
        .await?;
    let reply = Reply::json(&Removed { removed: done.rows_affected(), photo_count })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
