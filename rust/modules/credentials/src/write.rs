//! Removal of a register entry, and the requirements of a project.
//!
//! Personnel documents belong to the staffing file, so none is touched here. Python records no
//! history of these and publishes no event. Every refusal is left to it.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Written,
    body::{flag, id, record, stripped, whole},
    json, new_id, projects,
    stored::{Id, alike, failed},
};
use serde_json::{Map, Value};

use crate::{TYPES, generated::*};

pub(crate) const MISSING: Stop = Stop::Forward("Python words this refusal");

/// The types that only the staffing file takes.
pub(crate) const PERSONNEL: [&str; 8] = [
    "employment_contract",
    "work_permit",
    "residence_permit",
    "identity_document",
    "visa",
    "occupational_health",
    "right_to_work_check",
    "posting_certificate",
];

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python logs no activity for these"), Events::Silent("and publishes no event"))
}

/// A type that a requirement of the register may ask for.
pub(crate) fn register_type(value: &Value) -> Option<String> {
    let sent = stripped(1, 64)(value)?;
    let known = TYPES.iter().any(|row| row[0] == sent) && !PERSONNEL.contains(&sent.as_str());
    known.then_some(sent)
}

pub(crate) fn holder_kind(value: &Value) -> Option<String> {
    stripped(1, 16)(value).filter(|kind| kind == "person" || kind == "company")
}

/// The project that the record `$1` of the path is filed under, locked, if the caller can reach it.
pub(crate) async fn filed(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    record_id: &str,
) -> Result<String, Stop> {
    let found: Option<Id> =
        sqlx::query_scalar(sql).bind(record_id).fetch_optional(change.db()).await.map_err(failed)?;
    let project = found.ok_or(MISSING)?.0;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await.map_err(|_| MISSING)?;
    Ok(project)
}

pub(crate) const CREDENTIAL_PROJECT: &str = concat!(
    "SELECT t.project_id FROM oe_credentials_credential t WHERE t.id = $1 AND ",
    crate::in_register!(),
    " FOR UPDATE"
);
const REQUIREMENT_PROJECT: &str = "SELECT project_id FROM oe_credentials_requirement WHERE id = $1 FOR UPDATE";

pub(crate) async fn delete_credential(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let credential_id = ctx.id("credential_id")?.to_owned();
    filed(&ctx, &user, &mut change, CREDENTIAL_PROJECT, &credential_id).await?;
    sqlx::query("DELETE FROM oe_credentials_credential WHERE id = $1")
        .bind(&credential_id)
        .execute(change.db())
        .await?;
    Ok(done(change, Reply::nothing()))
}

pub(crate) async fn delete_requirement(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let requirement_id = ctx.id("requirement_id")?.to_owned();
    filed(&ctx, &user, &mut change, REQUIREMENT_PROJECT, &requirement_id).await?;
    sqlx::query("DELETE FROM oe_credentials_requirement WHERE id = $1")
        .bind(&requirement_id)
        .execute(change.db())
        .await?;
    Ok(done(change, Reply::nothing()))
}

async fn requirement(change: &mut Change, requirement_id: &str) -> Result<RequirementResponse, Stop> {
    sqlx::query_as(concat!("SELECT ", requirement_response!(), "FROM oe_credentials_requirement t WHERE t.id = $1"))
        .bind(requirement_id)
        .fetch_one(change.db())
        .await
        .map_err(failed)
}

/// `RequirementCreate`.
pub(crate) struct NewRequirement {
    project_id: String,
    credential_type: String,
    applies_to: String,
    holder_kind: String,
    is_blocking: bool,
    grace_days: i64,
    description: String,
    is_active: bool,
    metadata: Map<String, Value>,
}

impl Input for NewRequirement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            credential_type: fields.get("credential_type", register_type)?.required()?,
            applies_to: fields.get("applies_to", stripped(1, 64))?.or("all".to_owned())?,
            holder_kind: fields.get("holder_kind", holder_kind)?.or("person".to_owned())?,
            is_blocking: fields.get("is_blocking", flag)?.or(true)?,
            grace_days: fields.get("grace_days", whole(0, 365))?.or(0)?,
            description: fields.get("description", stripped(0, 10_000))?.or(String::new())?,
            is_active: fields.get("is_active", flag)?.or(true)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

pub(crate) async fn create_requirement(
    _: Ctx,
    user: Principal,
    new: NewRequirement,
    mut change: Change,
) -> Result<Written, Stop> {
    let requirement_id = new_id();
    // The same scope twice, at once or not, is Python's 409.
    let added = sqlx::query(
        "INSERT INTO oe_credentials_requirement (id, project_id, credential_type, applies_to, holder_kind, \
         is_blocking, grace_days, description, is_active, metadata, created_by, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7::int8::int4, $8, $9, $10::text::json, $11, t, t FROM clock_timestamp() t \
         WHERE NOT EXISTS (SELECT 1 FROM oe_credentials_requirement WHERE project_id = $2 \
         AND credential_type = $3 AND applies_to = $4 AND holder_kind = $5) ON CONFLICT DO NOTHING",
    )
    .bind(&requirement_id)
    .bind(&new.project_id)
    .bind(&new.credential_type)
    .bind(&new.applies_to)
    .bind(&new.holder_kind)
    .bind(new.is_blocking)
    .bind(new.grace_days)
    .bind(&new.description)
    .bind(new.is_active)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if added.rows_affected() == 0 {
        return Err(MISSING);
    }
    let kept = requirement(&mut change, &requirement_id).await?;
    let reply = Reply::json(&kept)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

/// A field that may be left out, and whose column takes no `null`.
fn changed<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(MISSING),
        other => Ok(other.flatten()),
    }
}

/// `RequirementUpdate`.
pub(crate) struct RequirementChange {
    credential_type: Option<String>,
    applies_to: Option<String>,
    holder_kind: Option<String>,
    is_blocking: Option<bool>,
    grace_days: Option<i64>,
    description: Option<String>,
    is_active: Option<bool>,
    metadata: Option<Map<String, Value>>,
}

impl Input for RequirementChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            credential_type: changed(fields.get("credential_type", register_type)?.sent())?,
            applies_to: changed(fields.get("applies_to", stripped(1, 64))?.sent())?,
            holder_kind: changed(fields.get("holder_kind", holder_kind)?.sent())?,
            is_blocking: changed(fields.get("is_blocking", flag)?.sent())?,
            grace_days: changed(fields.get("grace_days", whole(0, 365))?.sent())?,
            description: changed(fields.get("description", stripped(0, 10_000))?.sent())?,
            is_active: changed(fields.get("is_active", flag)?.sent())?,
            metadata: fields.get("metadata", record)?.optional(),
        })
    }
}

pub(crate) async fn update_requirement(
    ctx: Ctx,
    user: Principal,
    new: RequirementChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let requirement_id = ctx.id("requirement_id")?.to_owned();
    let project = filed(&ctx, &user, &mut change, REQUIREMENT_PROJECT, &requirement_id).await?;
    if new.credential_type.is_some() || new.applies_to.is_some() || new.holder_kind.is_some() {
        let taken: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_credentials_requirement t, oe_credentials_requirement o \
             WHERE t.id = $1 AND o.project_id = $2 AND o.id <> t.id \
             AND o.credential_type = COALESCE($3, t.credential_type) \
             AND o.applies_to = COALESCE($4, t.applies_to) AND o.holder_kind = COALESCE($5, t.holder_kind))",
        )
        .bind(&requirement_id)
        .bind(&project)
        .bind(&new.credential_type)
        .bind(&new.applies_to)
        .bind(&new.holder_kind)
        .fetch_one(change.db())
        .await?;
        if taken {
            return Err(MISSING);
        }
    }
    let (kept, now): (String, String) = sqlx::query_as(
        "SELECT metadata::text, to_char(clock_timestamp() AT TIME ZONE 'UTC', \
         'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') FROM oe_credentials_requirement WHERE id = $1",
    )
    .bind(&requirement_id)
    .fetch_one(change.db())
    .await?;
    let kept: Value = serde_json::from_str(&kept).map_err(|_| Stop::Forward("stored metadata of another shape"))?;
    let mut merged = match kept {
        Value::Object(fields) if fields.values().all(alike) => fields,
        _ => return Err(Stop::Forward("stored metadata of another shape")),
    };
    merged.extend(new.metadata.unwrap_or_default());
    merged.insert("updated_by".to_owned(), user.id.clone().into());
    merged.insert("updated_at".to_owned(), now.into());
    sqlx::query(
        "UPDATE oe_credentials_requirement SET credential_type = COALESCE($2, credential_type), \
         applies_to = COALESCE($3, applies_to), holder_kind = COALESCE($4, holder_kind), \
         is_blocking = COALESCE($5, is_blocking), grace_days = COALESCE($6::int8::int4, grace_days), \
         description = COALESCE($7, description), is_active = COALESCE($8, is_active), \
         metadata = $9::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&requirement_id)
    .bind(new.credential_type)
    .bind(new.applies_to)
    .bind(new.holder_kind)
    .bind(new.is_blocking)
    .bind(new.grace_days)
    .bind(new.description)
    .bind(new.is_active)
    .bind(json::dumps(&Value::Object(merged)))
    .execute(change.db())
    .await?;
    let response = requirement(&mut change, &requirement_id).await?;
    let reply = Reply::json(&response)?;
    Ok(done(change, reply))
}
