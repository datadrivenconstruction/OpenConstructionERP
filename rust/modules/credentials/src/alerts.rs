//! A credential is registered, changed, or brought up to date. Each announces one that has moved
//! into "running out" or "run out". Python keeps no history, and words every refusal.

use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Written,
    body::{day, id, record, stripped, whole},
    json, new_id, projects,
    stored::{alike, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    CredentialResponse,
    write::{CREDENTIAL_PROJECT, MISSING, PERSONNEL, filed, holder_kind, register_type},
};

const HISTORY: History = History::Silent("Python logs no activity for these");

/// `date`, as it is written.
fn date(value: &Value) -> Option<String> {
    day(value).map(|day| day.to_string())
}

fn manual(value: &Value) -> Option<String> {
    stripped(1, 16)(value).filter(|status| ["active", "suspended", "revoked"].contains(&status.as_str()))
}

fn before(valid: &Option<String>, issued: &Option<String>) -> bool {
    // Both are `YYYY-MM-DD`.
    matches!((valid, issued), (Some(valid), Some(issued)) if valid < issued)
}

async fn answer(change: &mut Change, record_id: &str) -> Result<CredentialResponse, Stop> {
    sqlx::query_as(concat!(credential!(), "WHERE t.id = $1"))
        .bind(record_id)
        .fetch_one(change.db())
        .await
        .map_err(failed)
}

#[derive(FromRow)]
struct Told {
    project_id: String,
    credential_type: String,
    holder_name: String,
    holder_user_id: Option<String>,
    authority: Option<String>,
    status: String,
    valid_until: Option<String>,
    days: i32,
    notify_days_before: i32,
}

/// `_publish_expiry_alert`: only a move into an alerting status is announced.
async fn alert(change: &mut Change, record_id: &str, previous: Option<&str>) -> Result<Option<Event>, Stop> {
    let told: Told = sqlx::query_as(
        "SELECT project_id, credential_type, holder_name, holder_user_id, authority, status, \
         valid_until::text AS valid_until, \
         COALESCE(valid_until - (now() AT TIME ZONE 'UTC')::date, 0) AS days, notify_days_before \
         FROM oe_credentials_credential WHERE id = $1",
    )
    .bind(record_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if !["expiring_soon", "expired"].contains(&told.status.as_str()) || previous == Some(told.status.as_str()) {
        return Ok(None);
    }
    // A personnel document's alert names nobody.
    let personnel = PERSONNEL.contains(&told.credential_type.as_str());
    Ok(Some(Event {
        name: "credentials.expiry.alert",
        source_module: "credentials",
        object: format!("credential:{record_id}"),
        data: json!({
            "credential_id": record_id,
            "project_id": told.project_id,
            "credential_type": told.credential_type,
            "holder_name": (!personnel).then_some(told.holder_name),
            "holder_user_id": told.holder_user_id.filter(|_| !personnel),
            "authority": told.authority,
            "status": told.status,
            "valid_until": told.valid_until,
            "days_until_expiry": told.days,
            "notify_days_before": told.notify_days_before,
            "previous_status": previous,
        }),
    }))
}

fn told(events: Vec<Event>) -> Events {
    if events.is_empty() { Events::Silent("no status moved into an alerting one") } else { Events::Send(events) }
}

/// `CredentialCreate`.
pub(crate) struct NewCredential {
    project_id: String,
    holder_name: String,
    holder_kind: String,
    holder_user_id: Option<String>,
    credential_type: String,
    discipline: Option<String>,
    authority: Option<String>,
    identifier: Option<String>,
    jurisdiction: Option<String>,
    issued_at: Option<String>,
    valid_until: Option<String>,
    notify: i64,
    obligation: Option<i64>,
    trigger: Option<String>,
    status: Option<String>,
    notes: String,
    metadata: Map<String, Value>,
}

impl Input for NewCredential {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            project_id: fields.get("project_id", id)?.required()?,
            holder_name: fields.get("holder_name", stripped(1, 255))?.required()?,
            holder_kind: fields.get("holder_kind", holder_kind)?.or("person".to_owned())?,
            holder_user_id: fields.get("holder_user_id", id)?.optional(),
            credential_type: fields.get("credential_type", register_type)?.required()?,
            discipline: fields.get("discipline", stripped(0, 64))?.optional(),
            authority: fields.get("authority", stripped(0, 255))?.optional(),
            identifier: fields.get("identifier", stripped(0, 120))?.optional(),
            jurisdiction: fields.get("jurisdiction", stripped(0, 64))?.optional(),
            issued_at: fields.get("issued_at", date)?.optional(),
            valid_until: fields.get("valid_until", date)?.optional(),
            notify: fields.get("notify_days_before", whole(0, 365))?.or(30)?,
            obligation: fields.get("notification_obligation_days", whole(0, 365))?.optional(),
            trigger: fields.get("notification_trigger", stripped(0, 64))?.optional(),
            status: fields.get("status", manual)?.optional(),
            notes: fields.get("notes", stripped(0, 10_000))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        };
        if before(&new.valid_until, &new.issued_at) {
            return Err(MISSING);
        }
        Ok(new)
    }
}

pub(crate) async fn create_credential(
    _: Ctx,
    user: Principal,
    new: NewCredential,
    mut change: Change,
) -> Result<Written, Stop> {
    let record_id = new_id();
    sqlx::query(
        "INSERT INTO oe_credentials_credential (id, project_id, holder_name, holder_kind, holder_user_id, \
         credential_type, discipline, authority, identifier, jurisdiction, issued_at, valid_until, \
         notify_days_before, notification_obligation_days, notification_trigger, status, notes, metadata, \
         created_by, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::date, $12::text::date, $13::int8::int4, \
         $14::int8::int4, $15, COALESCE($16, CASE WHEN $12::text IS NULL THEN 'active' \
         WHEN $12::text::date < (t AT TIME ZONE 'UTC')::date THEN 'expired' \
         WHEN $12::text::date - (t AT TIME ZONE 'UTC')::date <= $13::int8::int4 THEN 'expiring_soon' \
         ELSE 'active' END), $17, $18::text::json, $19, t, t FROM clock_timestamp() t",
    )
    .bind(&record_id)
    .bind(&new.project_id)
    .bind(&new.holder_name)
    .bind(&new.holder_kind)
    .bind(&new.holder_user_id)
    .bind(&new.credential_type)
    .bind(&new.discipline)
    .bind(&new.authority)
    .bind(&new.identifier)
    .bind(&new.jurisdiction)
    .bind(&new.issued_at)
    .bind(&new.valid_until)
    .bind(new.notify)
    .bind(new.obligation)
    .bind(&new.trigger)
    .bind(&new.status)
    .bind(&new.notes)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let events = alert(&mut change, &record_id, None).await?.into_iter().collect();
    let kept = answer(&mut change, &record_id).await?;
    let reply = Reply::json(&kept)?.ordered_as(&new.metadata)?.created();
    Ok(change.done(reply, HISTORY, told(events)))
}

/// The columns a change may write, as they are stored.
#[derive(FromRow)]
struct Held {
    holder_name: String,
    holder_kind: String,
    holder_user_id: Option<String>,
    credential_type: String,
    discipline: Option<String>,
    authority: Option<String>,
    identifier: Option<String>,
    jurisdiction: Option<String>,
    issued_at: Option<String>,
    valid_until: Option<String>,
    notify_days_before: i32,
    notification_obligation_days: Option<i32>,
    notification_trigger: Option<String>,
    status: String,
    notes: String,
    metadata: Option<String>,
    now: String,
    today: String,
}

/// `CredentialUpdate`.
pub(crate) struct CredentialChange {
    holder_name: Option<String>,
    holder_kind: Option<String>,
    holder_user_id: Option<Option<String>>,
    credential_type: Option<String>,
    discipline: Option<Option<String>>,
    authority: Option<Option<String>>,
    identifier: Option<Option<String>>,
    jurisdiction: Option<Option<String>>,
    issued_at: Option<Option<String>>,
    valid_until: Option<Option<String>>,
    notify: Option<i64>,
    obligation: Option<Option<i64>>,
    trigger: Option<Option<String>>,
    status: Option<String>,
    notes: Option<String>,
    metadata: Option<Map<String, Value>>,
}

/// A field whose column takes no `null`.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(MISSING),
        other => Ok(other.flatten()),
    }
}

impl Input for CredentialChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            holder_name: kept(fields.get("holder_name", stripped(1, 255))?.sent())?,
            holder_kind: kept(fields.get("holder_kind", holder_kind)?.sent())?,
            holder_user_id: fields.get("holder_user_id", id)?.sent(),
            credential_type: kept(fields.get("credential_type", register_type)?.sent())?,
            discipline: fields.get("discipline", stripped(0, 64))?.sent(),
            authority: fields.get("authority", stripped(0, 255))?.sent(),
            identifier: fields.get("identifier", stripped(0, 120))?.sent(),
            jurisdiction: fields.get("jurisdiction", stripped(0, 64))?.sent(),
            issued_at: fields.get("issued_at", date)?.sent(),
            valid_until: fields.get("valid_until", date)?.sent(),
            notify: kept(fields.get("notify_days_before", whole(0, 365))?.sent())?,
            obligation: fields.get("notification_obligation_days", whole(0, 365))?.sent(),
            trigger: fields.get("notification_trigger", stripped(0, 64))?.sent(),
            status: fields.get("status", manual)?.optional(),
            notes: kept(fields.get("notes", stripped(0, 10_000))?.sent())?,
            metadata: fields.get("metadata", record)?.optional(),
        })
    }
}

pub(crate) async fn update_credential(
    ctx: Ctx,
    user: Principal,
    new: CredentialChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let record_id = ctx.id("credential_id")?.to_owned();
    filed(&ctx, &user, &mut change, CREDENTIAL_PROJECT, &record_id).await?;
    let mut held: Held = sqlx::query_as(
        "SELECT holder_name, holder_kind, holder_user_id, credential_type, discipline, authority, identifier, \
         jurisdiction, issued_at::text AS issued_at, valid_until::text AS valid_until, notify_days_before, \
         notification_obligation_days, notification_trigger, status, notes, metadata::text AS metadata, \
         to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') AS now, \
         (now() AT TIME ZONE 'UTC')::date::text AS today FROM oe_credentials_credential WHERE id = $1",
    )
    .bind(&record_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let previous = held.status.clone();
    if previous == "revoked" && new.status.as_deref().is_some_and(|status| status != "revoked") {
        return Err(MISSING);
    }
    let stored = held.metadata.as_deref().and_then(|text| serde_json::from_str::<Value>(text).ok());
    let mut metadata = match stored {
        Some(Value::Object(map)) if map.values().all(alike) => map,
        None => Map::new(),
        _ => return Err(Stop::Forward("stored metadata of another shape")),
    };
    metadata.extend(new.metadata.unwrap_or_default());
    metadata.insert("updated_by".to_owned(), user.id.clone().into());
    metadata.insert("updated_at".to_owned(), held.now.clone().into());
    macro_rules! take {
        ($($field:ident = $value:expr),*) => {$(
            if let Some(value) = $value {
                held.$field = value;
            }
        )*};
    }
    take!(
        holder_name = new.holder_name,
        holder_kind = new.holder_kind,
        holder_user_id = new.holder_user_id,
        credential_type = new.credential_type,
        discipline = new.discipline,
        authority = new.authority,
        identifier = new.identifier,
        jurisdiction = new.jurisdiction,
        issued_at = new.issued_at,
        valid_until = new.valid_until,
        notification_obligation_days = new.obligation.map(|days| days.map(|d| d as i32)),
        notify_days_before = new.notify.map(|days| days as i32),
        notification_trigger = new.trigger,
        notes = new.notes
    );
    if before(&held.valid_until, &held.issued_at) {
        return Err(MISSING);
    }
    held.status = match new.status {
        Some(status) => status,
        None if previous == "suspended" || previous == "revoked" => previous.clone(),
        None => sqlx::query_scalar(
            "SELECT CASE WHEN $1::text IS NULL THEN 'active' WHEN $1::text::date < $2::text::date THEN 'expired' \
             WHEN $1::text::date - $2::text::date <= GREATEST($3, 0) THEN 'expiring_soon' ELSE 'active' END",
        )
        .bind(&held.valid_until)
        .bind(&held.today)
        .bind(held.notify_days_before)
        .fetch_one(change.db())
        .await
        .map_err(failed)?,
    };
    sqlx::query(
        "UPDATE oe_credentials_credential SET holder_name = $2, holder_kind = $3, holder_user_id = $4, \
         credential_type = $5, discipline = $6, authority = $7, identifier = $8, jurisdiction = $9, \
         issued_at = $10::text::date, valid_until = $11::text::date, notify_days_before = $12, \
         notification_obligation_days = $13, notification_trigger = $14, status = $15, notes = $16, \
         metadata = $17::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&record_id)
    .bind(&held.holder_name)
    .bind(&held.holder_kind)
    .bind(&held.holder_user_id)
    .bind(&held.credential_type)
    .bind(&held.discipline)
    .bind(&held.authority)
    .bind(&held.identifier)
    .bind(&held.jurisdiction)
    .bind(&held.issued_at)
    .bind(&held.valid_until)
    .bind(held.notify_days_before)
    .bind(held.notification_obligation_days)
    .bind(&held.notification_trigger)
    .bind(&held.status)
    .bind(&held.notes)
    .bind(json::dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let events = alert(&mut change, &record_id, Some(&previous)).await?.into_iter().collect();
    let kept = answer(&mut change, &record_id).await?;
    Ok(change.done(Reply::json(&kept)?, HISTORY, told(events)))
}

#[derive(Serialize)]
struct Refreshed {
    project_id: String,
    as_of: String,
    examined: usize,
    updated: usize,
}

pub(crate) async fn refresh_statuses(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.query("project_id").and_then(|sent| id(&Value::from(sent)));
    let project = project.ok_or(Stop::Forward("Python words this refusal"))?;
    // Every row whose stored status has drifted, personnel documents included.
    let drifted: Vec<(String, String)> = sqlx::query_as(concat!(
        "SELECT t.id, t.status FROM oe_credentials_credential t WHERE t.project_id = $1 AND ",
        derived!(),
        " <> t.status FOR UPDATE"
    ))
    .bind(&project)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let mut events = Vec::new();
    for (record_id, previous) in &drifted {
        sqlx::query(concat!(
            "UPDATE oe_credentials_credential AS t SET status = ",
            derived!(),
            ", updated_at = clock_timestamp() WHERE t.id = $1"
        ))
        .bind(record_id)
        .execute(change.db())
        .await
        .map_err(failed)?;
        events.extend(alert(&mut change, record_id, Some(previous)).await?);
    }
    let as_of: String = sqlx::query_scalar("SELECT (now() AT TIME ZONE 'UTC')::date::text")
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let body = Refreshed { project_id: project.clone(), as_of, examined: drifted.len(), updated: drifted.len() };
    Ok(change.done(Reply::json(&body)?, HISTORY, told(events)))
}
