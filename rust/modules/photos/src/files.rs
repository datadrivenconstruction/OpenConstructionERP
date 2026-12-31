//! The picture of a photo, its thumbnail and its panorama preview. A file that is not where its row says is
//! looked for by Python, which also words the refusals.

use http::header;
use oe_core::{
    Access, Ctx, Download, Module, Principal, Rule, State, Stop, files, projects, stored::failed, text::py_strip,
};
use sqlx::FromRow;

const ABSENT: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn declare(module: Module) -> Module {
    let read =
        Access::NoProject { permission: Some("photos.read"), reason: "the handler checks the project of the photo" };
    module
        .download("photo_file", "/api/v1/photos/{photo_id}/file/", read, State::On, picture)
        .download("photo_thumb", "/api/v1/photos/{photo_id}/thumb/", read, State::On, thumbnail)
        .download("photo_preview", "/api/v1/photos/{photo_id}/preview/", read, State::On, preview)
}

#[derive(FromRow)]
struct Paths {
    project_id: String,
    file_path: String,
    thumbnail_path: Option<String>,
    preview_path: Option<String>,
}

/// The paths of the photo in the path, once the user may open its project.
async fn paths(ctx: &Ctx, user: &Principal) -> Result<Paths, Stop> {
    let row: Option<Paths> = sqlx::query_as(
        "SELECT project_id::text, file_path, thumbnail_path, preview_path FROM oe_documents_photo WHERE id = $1",
    )
    .bind(ctx.id("photo_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(ABSENT)?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    Ok(row)
}

/// `resolve_photo_file`: a gallery photo names an absolute path, another module's a relative one.
fn original(ctx: &Ctx, row: &Paths) -> Result<Download, Stop> {
    let raw = py_strip(&row.file_path);
    if raw.is_empty() || ["http://", "https://", "/api/"].iter().any(|start| raw.starts_with(start)) {
        return Err(ABSENT);
    }
    let storage = files::storage(ctx)?;
    let path = if std::path::Path::new(raw).is_absolute() {
        storage.as_stored(raw, &row.project_id)?
    } else {
        storage.of_project(raw, &row.project_id)?
    };
    let name = path.file_name().and_then(|name| name.to_str()).ok_or(Stop::Forward("an unusual file name"))?;
    let kind = files::media_type(name).ok_or(Stop::Forward("a file type that systems name differently"))?;
    Download::file(path, kind).header(header::CACHE_CONTROL, "private")
}

/// The small copy, or the original when none was made.
fn small(ctx: &Ctx, row: &Paths, stored: Option<&str>) -> Result<Download, Stop> {
    let Some(stored) = stored.filter(|stored| !stored.is_empty()) else { return original(ctx, row) };
    let path = files::storage(ctx)?.as_stored(stored, &row.project_id)?;
    Download::file(path, "image/jpeg").header(header::CACHE_CONTROL, "private, max-age=86400")
}

async fn picture(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let row = paths(&ctx, &user).await?;
    original(&ctx, &row)
}

async fn thumbnail(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let row = paths(&ctx, &user).await?;
    small(&ctx, &row, row.thumbnail_path.as_deref())
}

async fn preview(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let row = paths(&ctx, &user).await?;
    small(&ctx, &row, row.preview_path.as_deref())
}
