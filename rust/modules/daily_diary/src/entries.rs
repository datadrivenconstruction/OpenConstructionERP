//! What happened on a day. The entries of a sealed day stay as they are.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update, Written,
    body::{self, Moment, id, list, one_of, record, stripped, whole},
    json, new_id, projects,
    stored::{Id, Record, Stored, failed},
    version,
};
use serde_json::Value;

use crate::{
    DIARY_TO_CHANGE, Diary, ENTRY_TO_CHANGE, Entry, checked, locked, missing_diary, op_id,
    parts::{NO_HISTORY, Sent, changed, deleted, json_text, put_id, put_moment, put_text, unless_null, unsealed},
    stamped,
};

pub const TABLE: &str = "oe_daily_diary_entry";
const KINDS: &[&str] =
    &["visitor", "event", "delivery", "completion", "incident_summary", "inspection_summary", "photo_note", "general"];
/// The most entries of one request.
const MOST: usize = 500;
const NO_EVENT: Events = Events::Silent("entries are not announced");

pub fn add(module: Module) -> Module {
    const ENTRY: &str = "/api/v1/daily-diary/diary-entries/{entry_id}";
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the diary",
    };
    let create = of_record("daily_diary.create");
    module
        .write_body("create_entry", Method::POST, "/api/v1/daily-diary/diary-entries/", create, State::On, create_entry)
        .write_rows(
            "bulk_create_entries",
            Method::POST,
            "/api/v1/daily-diary/diaries/{diary_id}/entries/bulk",
            create,
            State::On,
            create_entries,
        )
        .write_body("update_entry", Method::PATCH, ENTRY, of_record("daily_diary.update"), State::On, update_entry)
        .write("delete_entry", Method::DELETE, ENTRY, of_record("daily_diary.delete"), State::On, delete_entry)
}

/// An entry whose diary is still missing.
struct Row(Entry, Moment);

impl Input for Row {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let at = fields.get("entry_time", body::moment)?.required()?;
        let entry = Entry {
            version: 1,
            id: Id(new_id()),
            diary_id: Id::default(),
            entry_type: fields.get("entry_type", one_of(KINDS))?.required()?,
            entry_time: at.shown(),
            title: fields.get("title", stripped(0, 500))?.or(String::new())?,
            description: fields.get("description", stripped(0, 20_000))?.optional(),
            source_module: fields.get("source_module", stripped(0, 64))?.optional(),
            source_ref: fields.get("source_ref", id)?.optional().map(Id),
            author_id: fields.get("author_id", id)?.optional().map(Id),
            photo_ids: Stored(fields.get("photo_ids", list(0, 10_000, id))?.or(Vec::new())?),
            metadata: Stored(fields.get("metadata", record)?.or(Record::new())?),
            created_at: String::new(),
            updated_at: String::new(),
        };
        Ok(Self(entry, at))
    }
}

impl Row {
    async fn insert(self, change: &mut Change, diary: &str, now: &str) -> Result<Entry, Stop> {
        let Self(mut entry, at) = self;
        entry.diary_id = Id(diary.to_owned());
        (entry.created_at, entry.updated_at) = (now.to_owned(), now.to_owned());
        sqlx::query(
            "INSERT INTO oe_daily_diary_entry (id, created_at, updated_at, version, diary_id, entry_type, entry_time, \
             title, description, source_module, source_ref, author_id, photo_ids, metadata) \
             SELECT $1, t, t, 1, $3, $4, $5::text::timestamptz, $6, $7, $8, $9, $10, $11::text::json, \
             $12::text::json FROM (SELECT $2::text::timestamptz AS t) now",
        )
        .bind(&entry.id.0)
        .bind(now)
        .bind(diary)
        .bind(&entry.entry_type)
        .bind(at.stored())
        .bind(&entry.title)
        .bind(&entry.description)
        .bind(&entry.source_module)
        .bind(entry.source_ref.as_ref().map(|of| &of.0))
        .bind(entry.author_id.as_ref().map(|who| &who.0))
        .bind(json_text(&entry.photo_ids))
        .bind(json::dumps(&Value::Object(entry.metadata.0.clone())))
        .execute(change.db())
        .await?;
        Ok(entry)
    }
}

struct New {
    diary: String,
    op: Option<String>,
    row: Row,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            diary: fields.get("diary_id", id)?.required()?,
            op: fields.get("client_op_id", op_id)?.optional(),
            row: Row::read(ctx, fields)?,
        })
    }
}

async fn create_entry(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let New { diary, op, mut row } = new;
    // The lock lets a request that is sent twice at once find the entry of the first.
    let found: Option<Diary> =
        sqlx::query_as(DIARY_TO_CHANGE).bind(&diary).fetch_optional(change.db()).await.map_err(failed)?;
    let found = found.ok_or_else(missing_diary)?;
    projects::check(&ctx.pool, &found.project_id.0, &user, Rule::Shared).await?;
    if let Some(op) = op {
        let mut earlier: Vec<Entry> = sqlx::query_as(crate::ENTRIES_OF_OP)
            .bind(&diary)
            .bind(json::dumps(&Value::from(op.clone())))
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
        if earlier.len() > 1 {
            return Err(Stop::Forward("two entries of one request"));
        }
        if let Some(entry) = earlier.pop() {
            let reply = Reply::json(&checked(entry)?)?;
            return Ok(change.done(reply, NO_HISTORY, NO_EVENT));
        }
        stamped(&mut row.0.metadata.0, op);
    }
    unsealed(&found.status, &diary)?;
    let now = change.now().await?;
    let entry = row.insert(&mut change, &diary, &now).await?;
    let reply = Reply::json(&entry)?.created();
    Ok(change.done(reply, NO_HISTORY, NO_EVENT))
}

async fn create_entries(ctx: Ctx, user: Principal, rows: Vec<Row>, mut change: Change) -> Result<Written, Stop> {
    if rows.len() > MOST {
        return Err(Stop::Forward("more entries than Python takes"));
    }
    let diary: Diary = locked(&ctx, &user, &mut change, DIARY_TO_CHANGE, "diary_id", missing_diary()).await?;
    unsealed(&diary.status, &diary.id.0)?;
    let now = change.now().await?;
    let mut entries = Vec::with_capacity(rows.len());
    for row in rows {
        entries.push(row.insert(&mut change, &diary.id.0, &now).await?);
    }
    let reply = Reply::json(&entries)?.created();
    Ok(change.done(reply, NO_HISTORY, NO_EVENT))
}

struct Patch {
    version: Option<i64>,
    entry_type: Option<String>,
    entry_time: Option<Moment>,
    title: Option<String>,
    description: Sent<String>,
    source_module: Sent<String>,
    source_ref: Sent<String>,
    author_id: Sent<String>,
    no_photos: bool,
    metadata: Option<Record>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let photos = fields.get("photo_ids", list(0, 0, id));
        Ok(Self {
            version: fields.get("version", whole(1, i64::MAX))?.optional(),
            entry_type: unless_null(fields.get("entry_type", one_of(KINDS))?)?,
            entry_time: unless_null(fields.get("entry_time", body::moment)?)?,
            title: unless_null(fields.get("title", stripped(0, 500))?)?,
            description: fields.get("description", stripped(0, 20_000))?.sent(),
            source_module: fields.get("source_module", stripped(0, 64))?.sent(),
            source_ref: fields.get("source_ref", id)?.sent(),
            author_id: fields.get("author_id", id)?.sent(),
            // Python cannot store a list that has photos in it.
            no_photos: unless_null(photos?)?.is_some(),
            metadata: unless_null(fields.get("metadata", record)?)?,
        })
    }
}

/// An entry with the state and the project of its diary.
pub struct Found {
    pub entry: Entry,
    pub project: String,
    status: String,
}

/// The entry in the path, locked after its diary as everywhere else. `first` sees the state and the id of the
/// diary before anybody asks about the project.
pub async fn stored(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    first: fn(&str, &str) -> Result<(), Stop>,
) -> Result<Found, Stop> {
    let missing = || Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Diary entry not found"));
    let entry = ctx.id("entry_id")?;
    let diary: Option<(String, String, String)> = sqlx::query_as(
        "SELECT d.id, d.project_id, d.status FROM oe_daily_diary_diary d \
         WHERE d.id = (SELECT e.diary_id FROM oe_daily_diary_entry e WHERE e.id = $1) FOR SHARE",
    )
    .bind(entry)
    .fetch_optional(change.db())
    .await?;
    let (diary, project, status) = diary.ok_or_else(missing)?;
    first(&status, &diary)?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    let entry: Option<Entry> =
        sqlx::query_as(ENTRY_TO_CHANGE).bind(entry).fetch_optional(change.db()).await.map_err(failed)?;
    Ok(Found { entry: checked(entry.ok_or_else(missing)?)?, project, status })
}

async fn update_entry(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let Found { mut entry, status, .. } = stored(&ctx, &user, &mut change, |_, _| Ok(())).await?;
    version::check(entry.version, patch.version, &entry)?;
    unsealed(&status, &entry.diary_id.0)?;
    let mut update = Update::new(TABLE);
    for (column, old, new) in
        [("entry_type", &mut entry.entry_type, patch.entry_type), ("title", &mut entry.title, patch.title)]
    {
        if let Some(new) = new {
            update.put(column, new.clone(), "");
            *old = new;
        }
    }
    put_moment(&mut update, "entry_time", &mut entry.entry_time, patch.entry_time.as_ref());
    put_text(&mut update, "description", &mut entry.description, patch.description);
    put_text(&mut update, "source_module", &mut entry.source_module, patch.source_module);
    put_id(&mut update, "source_ref", &mut entry.source_ref, patch.source_ref);
    put_id(&mut update, "author_id", &mut entry.author_id, patch.author_id);
    if patch.no_photos {
        update.put("photo_ids", "[]", "::text::json");
        entry.photo_ids.0.clear();
    }
    if let Some(metadata) = patch.metadata {
        update.put("metadata", json::dumps(&Value::Object(metadata.clone())), "::text::json");
        entry.metadata.0 = metadata;
    }
    // Python counts a change without a field, too.
    entry.version = version::next(entry.version);
    update.put("version", entry.version, "");
    let id = entry.id.0.clone();
    changed(change, update, &id, entry, |entry, at| entry.updated_at = at).await
}

async fn delete_entry(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let Found { entry, status, .. } = stored(&ctx, &user, &mut change, |_, _| Ok(())).await?;
    unsealed(&status, &entry.diary_id.0)?;
    deleted(change, "DELETE FROM oe_daily_diary_entry WHERE id = $1", &entry.id.0).await
}

#[cfg(test)]
mod tests {
    use oe_core::Field;
    use serde_json::json;

    use super::*;

    #[test]
    fn photos_in_a_change() {
        let sent = |body: Value| Fields::of(&body).unwrap().get("photo_ids", list(0, 0, id)).ok();
        assert_eq!(sent(json!({"photo_ids": []})), Some(Field::Is(Vec::new())));
        assert_eq!(sent(json!({})), Some(Field::Absent));
        assert!(sent(json!({"photo_ids": ["7c2e0000-0000-4000-8006-000000000009"]})).is_none());
    }
}
