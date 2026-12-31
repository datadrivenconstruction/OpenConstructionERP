//! A day is closed and signed. The signature keeps a digest of what the day said.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, Input, Module, Principal, Refusal, Reply, State, Stop, Update, Written,
    body::{one_of, stripped},
    json, new_id,
    stored::{Id, Record, Stored, failed},
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::{
    DIARY_TO_CHANGE, Diary, ENTRIES_OF_DAY, Entry, NAME, PHOTOS_OF_DAY, Photo, figures, locked, missing_diary,
    parts::NO_HISTORY, records::Signature,
};

const TABLE: &str = "oe_daily_diary_diary";
const ROLES: &[&str] = &["owner", "supervisor", "inspector", "client"];

pub fn add(module: Module) -> Module {
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the diary belongs to",
    };
    module
        .write(
            "close_diary",
            Method::POST,
            "/api/v1/daily-diary/diaries/{diary_id}/close",
            of_record("daily_diary.close"),
            State::On,
            close,
        )
        .write_body(
            "sign_diary",
            Method::POST,
            "/api/v1/daily-diary/diaries/{diary_id}/sign",
            of_record("daily_diary.sign"),
            State::On,
            sign,
        )
}

async fn diary(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Diary, Stop> {
    locked(ctx, user, change, DIARY_TO_CHANGE, "diary_id", missing_diary()).await
}

fn told(name: &'static str, diary: &Diary, data: Value) -> Event {
    Event { name, source_module: NAME, object: format!("daily_diary:{}", diary.id.0), data }
}

async fn entries_of(diary: &Diary, change: &mut Change) -> Result<Vec<Entry>, Stop> {
    sqlx::query_as(ENTRIES_OF_DAY).bind(&diary.id.0).fetch_all(change.db()).await.map_err(failed)
}

/// Closes the open day and says what is to be told of it.
async fn closed(diary: &mut Diary, user: &Principal, change: &mut Change) -> Result<Vec<Event>, Stop> {
    let now = change.now().await?;
    let mut update = Update::new(TABLE);
    update.put("status", "closed", "");
    update.put("closed_at", now.clone(), "::text::timestamptz");
    update.put("closed_by", user.id.clone(), "");
    if let Some(at) = update.run(&diary.id.0, change.db()).await? {
        diary.updated_at = at;
    }
    diary.status = "closed".into();
    diary.closed_at = Some(now);
    diary.closed_by = Some(Id(user.id.clone()));
    let entries = entries_of(diary, change).await?;
    let crews = figures::crews(diary, entries.iter().map(|entry| &entry.metadata.0))?;
    let data = json!({
        "diary_id": diary.id,
        "project_id": diary.project_id,
        "diary_date": diary.diary_date,
        "closed_by": user.id,
    });
    let summary = json!({
        "diary_id": diary.id,
        "project_id": diary.project_id,
        "diary_date": diary.diary_date,
        "labour_count": crews.labour,
        "equipment_count": crews.equipment,
        "by_company": crews.by_company,
    });
    Ok(vec![told("daily_diary.closed", diary, data), told("daily_diary.workforce.summary", diary, summary)])
}

async fn close(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut diary = diary(&ctx, &user, &mut change).await?;
    match diary.status.as_str() {
        "open" => {}
        status @ ("closed" | "signed" | "archived") => {
            let detail = format!(
                "Cannot transition diary from '{status}' to 'closed' - \
                 status flow is open→closed→signed→archived and is one-way."
            );
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        }
        _ => return Err(Stop::Forward("a diary in a state nobody knows")),
    }
    let events = closed(&mut diary, &user, &mut change).await?;
    let reply = Reply::json(&diary)?;
    Ok(change.done(reply, NO_HISTORY, Events::Send(events)))
}

struct Sign {
    signer_role: String,
    signer_name: Option<String>,
    signature_data: Option<String>,
    algorithm: String,
}

impl Input for Sign {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            signer_role: fields.get("signer_role", one_of(ROLES))?.required()?,
            signer_name: fields.get("signer_name", stripped(0, 255))?.optional(),
            signature_data: fields.get("signature_data", stripped(0, 200_000))?.optional(),
            algorithm: fields.get("algorithm", stripped(0, 32))?.or("sha256".into())?,
        })
    }
}

/// A moment as `isoformat()` writes it.
fn iso(moment: &str) -> String {
    moment.replace('Z', "+00:00")
}

/// `compute_immutable_payload`
fn payload(diary: &Diary, entries: &[Entry], photos: &[Photo]) -> Value {
    let mut entries: Vec<_> = entries.iter().map(|entry| (iso(&entry.entry_time), entry)).collect();
    entries.sort_by(|a, b| (&a.0, &a.1.id.0).cmp(&(&b.0, &b.1.id.0)));
    let mut photos: Vec<_> = photos.iter().map(|photo| (iso(&photo.taken_at), photo)).collect();
    photos.sort_by(|a, b| (&a.0, &a.1.id.0).cmp(&(&b.0, &b.1.id.0)));
    let entry = |(at, entry): &(String, &Entry)| {
        json!({
            "id": entry.id,
            "entry_type": entry.entry_type,
            "entry_time": at,
            "title": entry.title,
            "description": entry.description,
            "source_module": entry.source_module,
            "source_ref": entry.source_ref,
            "author_id": entry.author_id,
            "photo_ids": entry.photo_ids.0,
        })
    };
    let photo = |(at, photo): &(String, &Photo)| {
        json!({
            "id": photo.id,
            "taken_at": at,
            "lat": photo.lat,
            "lng": photo.lng,
            "file_url": photo.file_url,
            "mime_type": photo.mime_type,
            "is_360": photo.is_360,
            "is_drone": photo.is_drone,
        })
    };
    json!({
        "schema_version": 1,
        "diary": {
            "id": diary.id,
            "project_id": diary.project_id,
            "diary_date": diary.diary_date,
            "site_supervisor_id": diary.site_supervisor_id,
            "weather_summary": diary.weather_summary.0,
            "labour_count": diary.labour_count,
            "equipment_count": diary.equipment_count,
            "notes": diary.notes,
        },
        "entries": entries.iter().map(entry).collect::<Vec<_>>(),
        "photos": photos.iter().map(photo).collect::<Vec<_>>(),
    })
}

/// `json.dumps(..., sort_keys=True)`
fn sorted(value: &Value) -> Value {
    match value {
        Value::Array(items) => Value::Array(items.iter().map(sorted).collect()),
        Value::Object(fields) => {
            let mut keys: Vec<&String> = fields.keys().collect();
            keys.sort_unstable();
            Value::Object(keys.into_iter().map(|key| (key.clone(), sorted(&fields[key]))).collect())
        }
        plain => plain.clone(),
    }
}

/// `compute_content_sha256`
fn digest(payload: &Value) -> String {
    Sha256::digest(sorted(payload).to_string()).iter().map(|byte| format!("{byte:02x}")).collect()
}

async fn sign(ctx: Ctx, user: Principal, sent: Sign, mut change: Change) -> Result<Written, Stop> {
    let mut diary = diary(&ctx, &user, &mut change).await?;
    let mut events = match diary.status.as_str() {
        "open" => closed(&mut diary, &user, &mut change).await?,
        "closed" | "signed" => Vec::new(),
        "archived" => return Err(Refusal::new(StatusCode::CONFLICT, "Cannot sign an archived diary").into()),
        _ => return Err(Stop::Forward("a diary in a state nobody knows")),
    };
    let entries = entries_of(&diary, &mut change).await?;
    let photos: Vec<Photo> =
        sqlx::query_as(PHOTOS_OF_DAY).bind(&diary.id.0).fetch_all(change.db()).await.map_err(failed)?;
    let content_sha256 = digest(&payload(&diary, &entries, &photos));
    let now = change.now().await?;
    // A day has one signature: the new one takes the place of the last.
    let last: Option<i32> =
        sqlx::query_scalar("DELETE FROM oe_daily_diary_archive_signature WHERE diary_id = $1 RETURNING revision")
            .bind(&diary.id.0)
            .fetch_optional(change.db())
            .await?;
    let revision = last.unwrap_or(0).checked_add(1).ok_or(Stop::Forward("a revision beyond the column"))?;
    let mut kept = Record::new();
    kept.insert("algorithm".into(), sent.algorithm.into());
    kept.insert("signer_role".into(), sent.signer_role.clone().into());
    kept.insert("signer_name".into(), sent.signer_name.clone().into());
    kept.insert("signature_data".into(), sent.signature_data.into());
    let signature = Signature {
        id: Id(new_id()),
        diary_id: Id(diary.id.0.clone()),
        content_sha256,
        signed_at: now.clone(),
        signed_by: Some(Id(user.id.clone())),
        signature_payload: Stored(kept),
        revision,
        created_at: now.clone(),
        updated_at: now,
    };
    sqlx::query(
        "INSERT INTO oe_daily_diary_archive_signature (id, created_at, updated_at, diary_id, content_sha256, \
         signed_at, signed_by, signature_payload, revision) \
         SELECT $1, t, t, $3, $4, t, $5, $6::text::json, $7 FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(&signature.id.0)
    .bind(&signature.created_at)
    .bind(&signature.diary_id.0)
    .bind(&signature.content_sha256)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(signature.signature_payload.0.clone())))
    .bind(revision)
    .execute(change.db())
    .await?;
    let column = if sent.signer_role == "owner" { "owner_signature_ref" } else { "supervisor_signature_ref" };
    let name = sent.signer_name.filter(|name| !name.is_empty());
    let mut update = Update::new(TABLE);
    update.put("status", "signed", "");
    update.put(column, name.unwrap_or_else(|| signature.content_sha256[..32].to_owned()), "");
    update.run(&diary.id.0, change.db()).await?;
    let data = json!({
        "diary_id": diary.id,
        "project_id": diary.project_id,
        "content_sha256": signature.content_sha256,
        "revision": revision,
        "signer_role": sent.signer_role,
    });
    events.push(told("daily_diary.signed", &diary, data));
    let reply = Reply::json(&signature)?;
    Ok(change.done(reply, NO_HISTORY, Events::Send(events)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_digest_is_the_one_of_python() {
        let said = json!({"b": [1, 2.5, null], "a": {"ü": "Öz\n\"x\"", "Z": true}});
        assert_eq!(sorted(&said).to_string(), "{\"a\":{\"Z\":true,\"ü\":\"Öz\\n\\\"x\\\"\"},\"b\":[1,2.5,null]}");
        assert_eq!(digest(&said), "c49c2ce2703f7540718bde52fdb4169f7a37f8c8907cb6fad31e50eeb1194ea5");
    }

    #[test]
    fn a_moment_without_a_fraction_comes_first() {
        assert!(iso("2026-05-01T08:00:00Z") < iso("2026-05-01T08:00:00.500000Z"));
    }
}
