//! The caller's own hand-offs: made and revoked.
//!
//! No event is published. Every refusal is left to Python. Routes and their steps stay there too.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Written,
    body::{day, id, stripped},
    moment, new_id, projects,
    stored::{Id, failed},
};
use serde_json::{Map, Value, json};

use crate::Delegation;

const MISSING: Stop = Stop::Forward("Python words this refusal");

fn done(change: Change, reply: Reply, delegation: &str, action: &'static str, metadata: Value) -> Written {
    let row = Activity {
        entity_type: "approval_delegation",
        entity_id: delegation.to_owned(),
        action,
        module: Some("approval_routes"),
        metadata: match metadata {
            Value::Object(fields) => fields,
            _ => Map::new(),
        },
    };
    change.done(reply, History::Rows(vec![row]), Events::Silent("Python publishes no event"))
}

/// A moment in UTC, the one spelling that Python answers as it was sent. Six decimals always, so
/// that two of them compare as text.
fn utc(value: &Value) -> Option<String> {
    let sent = value.as_str().filter(|sent| sent.is_ascii())?;
    let local = sent.strip_suffix('Z').or_else(|| sent.strip_suffix("+00:00"))?;
    let (clock, fraction) = match local.split_once('.') {
        Some((clock, fraction)) if (1..=6).contains(&fraction.len()) => (clock, fraction),
        Some(_) => return None,
        None => (local, "0"),
    };
    let number = |at: std::ops::Range<usize>, limit: u8| {
        let part = clock.get(at).filter(|part| part.bytes().all(|byte| byte.is_ascii_digit()))?;
        part.parse::<u8>().ok().filter(|number| *number < limit)
    };
    let marks = clock.len() == 19 && clock.get(10..11) == Some("T") && clock.get(13..14) == Some(":");
    let whole = marks && clock.get(16..17) == Some(":") && fraction.bytes().all(|byte| byte.is_ascii_digit());
    day(&Value::from(clock.get(..10)?))?;
    number(11..13, 24)?;
    number(14..16, 60)?;
    number(17..19, 60)?;
    whole.then(|| format!("{clock}.{fraction:0<6}+00:00"))
}

/// `DelegationCreate`.
pub(crate) struct NewDelegation {
    delegate: String,
    project: Option<String>,
    starts_at: Option<String>,
    ends_at: Option<String>,
    reason: Option<String>,
}

impl Input for NewDelegation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            delegate: fields.get("delegate_user_id", id)?.required()?,
            project: fields.get("project_id", id)?.optional(),
            starts_at: fields.get("starts_at", utc)?.optional(),
            ends_at: fields.get("ends_at", utc)?.optional(),
            reason: fields.get("reason", stripped(0, 500))?.optional(),
        };
        match (&new.starts_at, &new.ends_at) {
            (Some(start), Some(end)) if end < start => Err(MISSING),
            _ => Ok(new),
        }
    }
}

const ADD: &str = concat!(
    "INSERT INTO oe_approval_routes_delegation AS d (id, delegator_user_id, delegate_user_id, project_id, \
     starts_at, ends_at, is_active, reason, created_by, created_at, updated_at) \
     SELECT $1, $2, $3, $4, $5::text::timestamptz, $6::text::timestamptz, true, $7, $2, t, t \
     FROM clock_timestamp() t RETURNING d.id, d.delegator_user_id, d.delegate_user_id, d.project_id, ",
    moment!("d.starts_at"),
    " AS starts_at, ",
    moment!("d.ends_at"),
    " AS ends_at, d.is_active, d.reason, d.created_by, ",
    moment!("d.created_at"),
    " AS created_at, ",
    moment!("d.updated_at"),
    " AS updated_at"
);

pub(crate) async fn create_delegation(
    ctx: Ctx,
    user: Principal,
    new: NewDelegation,
    mut change: Change,
) -> Result<Written, Stop> {
    if new.delegate == user.id {
        return Err(MISSING);
    }
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await.map_err(|_| MISSING)?;
    }
    let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_users_user WHERE id = $1)")
        .bind(&new.delegate)
        .fetch_one(change.db())
        .await?;
    if !known {
        return Err(MISSING);
    }
    let delegation: Delegation = sqlx::query_as(ADD)
        .bind(new_id())
        .bind(&user.id)
        .bind(&new.delegate)
        .bind(&new.project)
        .bind(&new.starts_at)
        .bind(&new.ends_at)
        .bind(&new.reason)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let metadata = json!({
        "delegator_user_id": user.id,
        "delegate_user_id": new.delegate,
        "project_id": new.project,
    });
    let reply = Reply::json(&delegation)?.created();
    Ok(done(change, reply, &delegation.id.0, "created", metadata))
}

pub(crate) async fn revoke_delegation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let delegation_id = ctx.id("delegation_id")?.to_owned();
    let found: Option<(Id, bool)> = sqlx::query_as(
        "SELECT delegator_user_id, is_active FROM oe_approval_routes_delegation WHERE id = $1 FOR UPDATE",
    )
    .bind(&delegation_id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (delegator, is_active) = found.ok_or(MISSING)?;
    if delegator.0 != user.id {
        return Err(MISSING);
    }
    if !is_active {
        return Ok(change.done(
            Reply::nothing(),
            History::Silent("revoked already"),
            Events::Silent("Python publishes no event"),
        ));
    }
    sqlx::query(
        "UPDATE oe_approval_routes_delegation SET is_active = false, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&delegation_id)
    .execute(change.db())
    .await?;
    Ok(done(change, Reply::nothing(), &delegation_id, "revoked", Value::Object(Map::new())))
}
