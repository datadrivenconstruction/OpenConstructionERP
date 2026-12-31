//! A day is opened, changed and deleted. A sealed one goes to the archive, or is opened again.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written, ask,
    body::{self, id, record, stripped, whole},
    json, new_id,
    stored::{Id, Record, Stored, failed},
    version,
};
use serde_json::{Value, json};

use crate::{
    DIARIES_OF_OP, DIARY_TO_CHANGE, Diary, NAME, locked, missing_diary, op_id,
    parts::{NO_HISTORY, Sent, count, deleted, put_id, put_text, unless_null},
    stamped,
};

pub const TABLE: &str = "oe_daily_diary_diary";
const MOST_PEOPLE: i64 = 10_000;
const MOST_MACHINES: i64 = 5_000;

pub fn add(module: Module) -> Module {
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the diary belongs to",
    };
    const DIARY: &str = "/api/v1/daily-diary/diaries/{diary_id}";
    let of_body = Access::ProjectInBody { permission: Some("daily_diary.create"), rule: Rule::Shared };
    module
        .write_body("create_diary", Method::POST, "/api/v1/daily-diary/diaries/", of_body, State::On, create)
        .write_body("update_diary", Method::PATCH, DIARY, of_record("daily_diary.update"), State::On, update)
        .write("delete_diary", Method::DELETE, DIARY, of_record("daily_diary.delete"), State::On, delete)
        .write(
            "archive_diary",
            Method::POST,
            "/api/v1/daily-diary/diaries/{diary_id}/archive",
            of_record("daily_diary.archive"),
            State::On,
            archive,
        )
        .write(
            "unlock_diary",
            Method::POST,
            "/api/v1/daily-diary/diaries/{diary_id}/unlock",
            of_record("daily_diary.unlock"),
            State::On,
            unlock,
        )
        .reading(|ctx| reason(ctx).map(drop))
}

fn reason(ctx: &Ctx) -> Result<Option<&str>, Stop> {
    ask::text(ctx, "reason", 0, 2000)
}

pub async fn diary(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Diary, Stop> {
    locked(ctx, user, change, DIARY_TO_CHANGE, "diary_id", missing_diary()).await
}

struct New(Diary, Option<String>);

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let day = |value: &Value| body::day(value).and(value.as_str().map(str::to_owned));
        let diary = Diary {
            version: 1,
            id: Id(new_id()),
            project_id: Id(fields.get("project_id", id)?.required()?),
            diary_date: fields.get("diary_date", day)?.required()?,
            site_supervisor_id: fields.get("site_supervisor_id", id)?.optional().map(Id),
            weather_summary: Stored(fields.get("weather_summary", record)?.or(Record::new())?),
            labour_count: fields.get("labour_count", count(MOST_PEOPLE))?.or(0)?,
            equipment_count: fields.get("equipment_count", count(MOST_MACHINES))?.or(0)?,
            status: "open".into(),
            notes: fields.get("notes", stripped(0, 20_000))?.optional(),
            closed_at: None,
            closed_by: None,
            owner_signature_ref: None,
            supervisor_signature_ref: None,
            pdf_export_ref: None,
            metadata: Stored(fields.get("metadata", record)?.or(Record::new())?),
            created_at: String::new(),
            updated_at: String::new(),
        };
        Ok(Self(diary, fields.get("client_op_id", op_id)?.optional()))
    }
}

fn text_of(record: &Record) -> String {
    json::dumps(&Value::Object(record.clone()))
}

async fn create(_: Ctx, _: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let New(mut diary, op) = new;
    if let Some(op) = &op {
        stamped(&mut diary.metadata.0, op.clone());
    }
    // Who loses the race for a day looks again and finds the diary of the other.
    for _ in 0..2 {
        if let Some(reply) = there_already(&diary, op.as_deref(), &mut change).await? {
            return Ok(change.done(reply, NO_HISTORY, Events::Silent("the diary was there already")));
        }
        if insert(&mut diary, &mut change).await? {
            let reply = Reply::json(&diary)?.created();
            return Ok(change.done(reply, NO_HISTORY, Events::Silent("a new day is not announced")));
        }
    }
    Err(Stop::Forward("a day that is taken and free again"))
}

/// The answer with the diary the device has sent before. Refuses a day that is taken.
async fn there_already(diary: &Diary, op: Option<&str>, change: &mut Change) -> Result<Option<Reply>, Stop> {
    if let Some(op) = op {
        let mut earlier: Vec<Diary> = sqlx::query_as(DIARIES_OF_OP)
            .bind(&diary.project_id.0)
            .bind(json::dumps(&Value::from(op)))
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
        if earlier.len() > 1 {
            return Err(Stop::Forward("two diaries of one request"));
        }
        if let Some(diary) = earlier.pop() {
            return Ok(Some(Reply::json(&diary)?));
        }
    }
    let (ahead, taken): (bool, bool) = sqlx::query_as(
        "SELECT $2 > to_char((clock_timestamp() + interval '1 day') AT TIME ZONE 'UTC', 'YYYY-MM-DD'), \
         EXISTS (SELECT 1 FROM oe_daily_diary_diary WHERE project_id = $1 AND diary_date = $2)",
    )
    .bind(&diary.project_id.0)
    .bind(&diary.diary_date)
    .fetch_one(change.db())
    .await?;
    if ahead {
        return Err(Stop::Forward("a day in the future"));
    }
    if taken {
        let detail = format!("Daily diary for project {} on {} already exists", diary.project_id.0, diary.diary_date);
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    Ok(None)
}

/// Whether the day was still free.
async fn insert(diary: &mut Diary, change: &mut Change) -> Result<bool, Stop> {
    let now = change.now().await?;
    let new = sqlx::query(
        "INSERT INTO oe_daily_diary_diary (id, created_at, updated_at, version, project_id, diary_date, \
         site_supervisor_id, weather_summary, labour_count, equipment_count, status, notes, metadata) \
         SELECT $1, t, t, 1, $3, $4, $5, $6::text::json, $7, $8, 'open', $9, $10::text::json \
         FROM (SELECT $2::text::timestamptz AS t) now ON CONFLICT DO NOTHING",
    )
    .bind(&diary.id.0)
    .bind(&now)
    .bind(&diary.project_id.0)
    .bind(&diary.diary_date)
    .bind(diary.site_supervisor_id.as_ref().map(|who| &who.0))
    .bind(text_of(&diary.weather_summary.0))
    .bind(diary.labour_count)
    .bind(diary.equipment_count)
    .bind(&diary.notes)
    .bind(text_of(&diary.metadata.0))
    .execute(change.db())
    .await?;
    (diary.created_at, diary.updated_at) = (now.clone(), now);
    Ok(new.rows_affected() > 0)
}

/// `_diary_signed_immutable_detail`
pub fn unsealed(diary: &Diary) -> Result<(), Stop> {
    let (id, status) = (&diary.id.0, &diary.status);
    if status != "signed" && status != "archived" {
        return Ok(());
    }
    // Python writes these braces as they are.
    let message = format!("Diary {id} is {status}; the signed snapshot is ")
        + "immutable. Use POST /diaries/{diary_id}/unlock (manager+) to re-open before editing.";
    let detail = json!({"code": "diary_signed_immutable", "message": message, "diary_id": id, "status": status});
    Err(Refusal::new(StatusCode::CONFLICT, detail).into())
}

struct Patch {
    version: Option<i64>,
    site_supervisor_id: Sent<String>,
    weather_summary: Option<Record>,
    labour_count: Option<i32>,
    equipment_count: Option<i32>,
    notes: Sent<String>,
    metadata: Option<Record>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            version: fields.get("version", whole(1, i64::MAX))?.optional(),
            site_supervisor_id: fields.get("site_supervisor_id", id)?.sent(),
            weather_summary: unless_null(fields.get("weather_summary", record)?)?,
            labour_count: unless_null(fields.get("labour_count", count(MOST_PEOPLE))?)?,
            equipment_count: unless_null(fields.get("equipment_count", count(MOST_MACHINES))?)?,
            notes: fields.get("notes", stripped(0, 20_000))?.sent(),
            metadata: unless_null(fields.get("metadata", record)?)?,
        })
    }
}

async fn update(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let mut diary = diary(&ctx, &user, &mut change).await?;
    version::check(diary.version, patch.version, &diary)?;
    unsealed(&diary)?;
    let mut update = Update::new(TABLE);
    put_id(&mut update, "site_supervisor_id", &mut diary.site_supervisor_id, patch.site_supervisor_id);
    put_text(&mut update, "notes", &mut diary.notes, patch.notes);
    for (column, old, new) in [
        ("labour_count", &mut diary.labour_count, patch.labour_count),
        ("equipment_count", &mut diary.equipment_count, patch.equipment_count),
    ] {
        if let Some(new) = new {
            update.put(column, new, "");
            *old = new;
        }
    }
    for (column, old, new) in [
        ("weather_summary", &mut diary.weather_summary, patch.weather_summary),
        ("metadata", &mut diary.metadata, patch.metadata),
    ] {
        if let Some(new) = new {
            update.put(column, text_of(&new), "::text::json");
            old.0 = new;
        }
    }
    // Python counts a change without a field, too.
    diary.version = version::next(diary.version);
    update.put("version", diary.version, "");
    update.run(&diary.id.0, change.db()).await?;
    let reply = Reply::json(&again(&diary, &mut change).await?)?;
    Ok(change.done(reply, NO_HISTORY, Events::Silent("only new records are announced")))
}

/// The diary as PostgreSQL keeps it: `jsonb` has an order of its own, and Python answers with that.
async fn again(diary: &Diary, change: &mut Change) -> Result<Diary, Stop> {
    sqlx::query_as(DIARY_TO_CHANGE).bind(&diary.id.0).fetch_one(change.db()).await.map_err(failed)
}

/// PostgreSQL deletes the entries of the day and lets its photos and videos go.
async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let diary = diary(&ctx, &user, &mut change).await?;
    unsealed(&diary)?;
    deleted(change, "DELETE FROM oe_daily_diary_diary WHERE id = $1", &diary.id.0).await
}

fn told(name: &'static str, diary: &Diary, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: NAME, object: format!("daily_diary:{}", diary.id.0), data }])
}

async fn archive(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut diary = diary(&ctx, &user, &mut change).await?;
    let refused = match diary.status.as_str() {
        "signed" => None,
        "archived" => Some(
            "Cannot transition diary from 'archived' to 'archived' - \
             status flow is open→closed→signed→archived and is one-way."
                .to_owned(),
        ),
        status @ ("open" | "closed") => Some(format!(
            "Cannot archive a '{status}' diary - it must be signed first so the archive carries a sealed snapshot."
        )),
        _ => return Err(Stop::Forward("a diary in a state nobody knows")),
    };
    if let Some(detail) = refused {
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let mut update = Update::new(TABLE);
    update.put("status", "archived", "");
    if let Some(at) = update.run(&diary.id.0, change.db()).await? {
        diary.updated_at = at;
    }
    diary.status = "archived".into();
    let data = json!({"diary_id": diary.id, "project_id": diary.project_id, "archived_by": user.id});
    let events = told("daily_diary.archived", &diary, data);
    let reply = Reply::json(&diary)?;
    Ok(change.done(reply, NO_HISTORY, events))
}

/// The list Python makes of `unlock_history`, where every empty value counts as no history.
fn history(stored: Option<&Value>) -> Result<Vec<Value>, Stop> {
    match stored {
        None | Some(Value::Null | Value::Bool(false)) => Ok(Vec::new()),
        Some(Value::Array(rows)) => Ok(rows.clone()),
        Some(_) => Err(Stop::Forward("a history of another shape")),
    }
}

async fn unlock(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut diary = diary(&ctx, &user, &mut change).await?;
    if diary.status == "open" {
        let reply = Reply::json(&diary)?;
        return Ok(change.done(reply, NO_HISTORY, Events::Silent("the diary was open already")));
    }
    if diary.status == "archived" {
        let detail = json!({
            "code": "diary_archived_cannot_unlock",
            "message": "Cannot unlock an archived diary - archive is terminal. Open a new diary instead.",
            "diary_id": diary.id,
            "status": "archived",
        });
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let reason = reason(&ctx)?;
    let now = change.now().await?;
    let mut rows = history(diary.metadata.0.get("unlock_history"))?;
    rows.push(json!({
        "unlocked_by": user.id,
        "unlocked_at": now.replace('Z', "+00:00"),
        "previous_status": diary.status,
        "reason": reason,
    }));
    diary.metadata.0.insert("unlock_history".into(), rows.into());
    let mut update = Update::new(TABLE);
    update.put("status", "open", "");
    update.put("metadata", json::dumps(&Value::Object(diary.metadata.0.clone())), "::text::json");
    update.run(&diary.id.0, change.db()).await?;
    let diary = again(&diary, &mut change).await?;
    let data = json!({"diary_id": diary.id, "project_id": diary.project_id, "unlocked_by": user.id, "reason": reason});
    let events = told("daily_diary.unlocked", &diary, data);
    let reply = Reply::json(&diary)?;
    Ok(change.done(reply, NO_HISTORY, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_history_that_is_none() {
        assert!(history(None).unwrap().is_empty() && history(Some(&Value::Null)).unwrap().is_empty());
        assert_eq!(history(Some(&json!([1]))).unwrap(), [json!(1)]);
        assert!(history(Some(&json!({"a": 1}))).is_err() && history(Some(&json!("a"))).is_err());
    }
}
