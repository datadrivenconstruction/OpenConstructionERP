//! The attachments of an entry: one is downloaded, one is filed.

use http::{StatusCode, header};
use oe_core::{
    Change, Ctx, Download, Events, History, Principal, Refusal, Reply, Rule, Stop, Upload, Written, files, json,
    new_id, projects, upload,
};
use serde_json::json;
use time::OffsetDateTime;

use crate::{Entry, ONE, ONE_LOCKED, Row};

pub const MOST: u64 = 500 * 1024 * 1024;
const FOLDER: [&str; 2] = ["correspondence", "attachments"];
const ALLOWED: &[&str] = &["pdf", "png", "jpeg", "gif", "webp", "zip", "ole"];

fn missing() -> Refusal {
    Refusal::new(StatusCode::NOT_FOUND, "Correspondence not found")
}

pub async fn download(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let id = ctx.id("correspondence_id")?;
    let index = ctx.word("index")?;
    let row: Option<Row> = sqlx::query_as(ONE).bind(id).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(missing)?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    // Python reads more spellings of a number, and has its own answer to a negative one.
    let index: usize = index.parse().map_err(|_| Stop::Forward("an unusual index"))?;
    let entry = Entry::new(row, OffsetDateTime::now_utc().date())?;
    let stored =
        entry.attachments.get(index).ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Attachment not found"))?;
    let path = files::storage(&ctx)?.upload(stored)?;
    let name = path.file_name().and_then(|name| name.to_str()).ok_or(Stop::Forward("an unusual file name"))?;
    let kind = media_type(name);
    let disposition = files::disposition(download_name(name), false);
    Download::file(path, kind).header(header::CONTENT_DISPOSITION, &disposition)
}

fn media_type(name: &str) -> &'static str {
    let ending = name.rsplit_once('.').filter(|(stem, _)| !stem.is_empty()).map(|(_, ending)| ending);
    match ending.unwrap_or_default().to_ascii_lowercase().as_str() {
        "pdf" => "application/pdf",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "zip" => "application/zip",
        _ => "application/octet-stream",
    }
}

/// `attachment_download_name`: the name behind `{id}_{hex8}__`.
fn download_name(stored: &str) -> &str {
    let lower_hex = |b: &u8| b.is_ascii_digit() || (b'a'..=b'f').contains(b);
    let bytes = stored.as_bytes();
    let prefixed = bytes.len() > 47
        && bytes[..36].iter().all(|b| b.is_ascii_hexdigit() || *b == b'-')
        && bytes[36] == b'_'
        && bytes[37..45].iter().all(lower_hex)
        && &bytes[45..47] == b"__";
    if prefixed { &stored[47..] } else { stored }
}

/// `_original_name`: the client's name made safe to store.
fn original_name(filename: &str) -> String {
    let base = filename.rsplit(['/', '\\']).next().unwrap_or_default();
    let base: String =
        base.chars().map(|c| if c < ' ' || c == '\u{7f}' || r#"<>:"/\|?*"#.contains(c) { '_' } else { c }).collect();
    let base = base.trim_matches([' ', '.']);
    if base.is_empty() {
        return "attachment.bin".into();
    }
    if base.chars().count() <= 120 {
        return base.into();
    }
    let (stem, ending) = base.rsplit_once('.').unwrap_or((base, ""));
    let ending: String = ending.chars().take(16).collect();
    let dot = if ending.is_empty() { "" } else { "." };
    let stem: String = stem.chars().take(120 - ending.chars().count() - dot.len()).collect();
    format!("{}{dot}{ending}", stem.trim_end_matches([' ', '.']))
}

pub async fn upload(ctx: Ctx, user: Principal, file: Upload, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("correspondence_id")?;
    let row: Option<Row> = sqlx::query_as(ONE_LOCKED).bind(id).fetch_optional(change.db()).await?;
    let row = row.ok_or_else(missing)?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    let storage = files::storage(&ctx)?;
    // Python words the refusals of a size and of a content.
    if file.size == 0 || file.size > MOST {
        return Err(Stop::Forward("a size that Python refuses"));
    }
    if !upload::signature(&file.head).is_some_and(|kind| ALLOWED.contains(&kind)) {
        return Err(Stop::Forward("a content that Python refuses"));
    }
    let unique = new_id();
    let name = format!("{id}_{}__{}", &unique[..8], original_name(&file.filename));
    let [module, kind] = FOLDER;
    let placed = file.place(&storage.uploads().join(module).join(kind), &name).await?;
    let mut entry = Entry::new(row, OffsetDateTime::now_utc().date())?;
    entry.attachments.push(format!("{module}/{kind}/{name}"));
    sqlx::query(
        "UPDATE oe_correspondence_correspondence SET attachments = $2::text::json, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(id)
    .bind(json::dumps(&json!(entry.attachments)))
    .execute(change.db())
    .await?;
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;
    let reply = Reply::json(&Entry::new(row, OffsetDateTime::now_utc().date())?)?;
    let history = History::Silent("Python writes no history of the register");
    let written = change.done(reply, history, Events::Silent("Python publishes none for an attachment"));
    Ok(written.keeping(placed))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names() {
        for (sent, stored) in [("a/b/Plan Süd.pdf", "Plan Süd.pdf"), (" .x?.pdf. ", "x_.pdf"), ("..", "attachment.bin")]
        {
            assert_eq!(original_name(sent), stored, "{sent}");
        }
        let long = original_name(&format!("{}.{}", "a".repeat(200), "b".repeat(30)));
        assert_eq!(long, format!("{}.{}", "a".repeat(103), "b".repeat(16)));
        assert_eq!(original_name(&"c".repeat(200)), "c".repeat(120));
        let id = "8d3f0000-0000-4000-8000-000000000001";
        assert_eq!(download_name(&format!("{id}_0a1b2c3d__x.pdf")), "x.pdf");
        assert_eq!(download_name(&format!("{id}_0A1B2C3D__x.pdf")), format!("{id}_0A1B2C3D__x.pdf"));
        assert_eq!(media_type(".pdf"), "application/octet-stream");
    }
}
