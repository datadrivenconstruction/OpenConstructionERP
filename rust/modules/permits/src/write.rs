//! The status of a permit, set by hand: `transition_permit`, and the notices of its work.

use oe_core::{
    Activity, Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{day, one_of, stripped},
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime};

use crate::types::types;

const TARGETS: [&str; 5] = ["suspended", "in_force", "revoked", "expired", "lapsed"];

/// What a refusal of this write becomes: Python words it in the language of the reader.
const REFUSED: Stop = Stop::Forward("a permit or a change of status Python refuses");

/// The changes `PERMIT_FSM` allows from a status, with their descriptions. A lapsed permit that
/// should be in force again needs a decision to extend it, which `permit_transition` says.
pub(crate) fn step(from: &str, to: &str) -> Option<&'static str> {
    Some(match (from, to) {
        ("in_force", "suspended") => "suspended by the authority",
        ("suspended", "in_force") => "suspension lifted",
        ("in_force", "lapsed") => "not started within the validity period",
        ("in_force" | "suspended", "revoked") => "revoked by the authority",
        ("in_force", "expired") => "time limit reached",
        _ => return None,
    })
}

pub struct Asked {
    target: String,
    reason: String,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target", "reason"])?;
        Ok(Self {
            target: fields.get("target", one_of(&TARGETS))?.required()?,
            reason: fields.get("reason", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

#[derive(FromRow, Serialize)]
pub(crate) struct Permit {
    id: Id,
    requirement_id: Id,
    application_id: Id,
    decision_id: Id,
    permit_type_code: String,
    scope: String,
    #[serde(rename = "state")]
    status: String,
    reference: String,
    revocable: bool,
    pub security_amount: Option<String>,
    security_currency: String,
    start_notified_at: Option<String>,
    paused_since: Option<String>,
    valid_until: Option<String>,
    superseded_by_id: Option<Id>,
}

pub(crate) const PERMIT: &str = "SELECT id, requirement_id, application_id, decision_id, permit_type_code, scope, status, \
     reference, revocable, security_amount::text AS security_amount, security_currency, \
     start_notified_at::text AS start_notified_at, paused_since::text AS paused_since, \
     valid_until::text AS valid_until, superseded_by_id FROM oe_permits_permit \
     WHERE project_id = $1 AND id = $2 FOR UPDATE";

pub async fn transition(ctx: Ctx, _: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("permit_id")?);
    let mut permit: Permit = sqlx::query_as(PERMIT)
        .bind(project)
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(REFUSED)?;
    let description = step(&permit.status, &asked.target).ok_or(REFUSED)?;
    sqlx::query("UPDATE oe_permits_permit SET status = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(&asked.target)
        .bind(id)
        .execute(change.db())
        .await?;
    let from = std::mem::replace(&mut permit.status, asked.target.clone());
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), Value::from(description));
    metadata.insert("project_id".to_owned(), Value::from(project));
    let row = Activity {
        entity_type: "authority_permit",
        entity_id: id.to_owned(),
        action: "status_changed",
        module: None,
        metadata,
    };
    let mut history = History::Moved { row, from, to: asked.target.clone() };
    if !asked.reason.is_empty() {
        history = history.because(asked.reason);
    }
    let event = |name, object: String, data| Event { name, source_module: "permits", object, data };
    let events = vec![
        event(
            "permits.permit.state_changed",
            format!("permit:{id}"),
            json!({"project_id": project, "permit_id": id, "state": asked.target}),
        ),
        event("permits.readiness.changed", format!("readiness:{project}"), json!({"project_id": project})),
    ];
    let reply = Reply::json(&permit)?;
    Ok(change.done(reply, history, Events::Send(events)))
}

/// The day of a notice. Python takes none later than tomorrow.
pub(crate) fn told(day: Option<Date>) -> Result<Option<Date>, Stop> {
    let last = OffsetDateTime::now_utc().date() + Duration::days(1);
    if day.is_some_and(|day| day > last) { Err(REFUSED) } else { Ok(day) }
}

pub struct Start(Date);

impl Input for Start {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["on_date"])?;
        Ok(Self(fields.get("on_date", day)?.required()?))
    }
}

pub struct Resumed(Option<Date>);

impl Input for Resumed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["on_date"])?;
        Ok(Self(fields.get("on_date", day)?.optional()))
    }
}

async fn in_force(ctx: &Ctx, change: &mut Change) -> Result<Permit, Stop> {
    let found: Option<Permit> = sqlx::query_as(PERMIT)
        .bind(ctx.project()?)
        .bind(ctx.id("permit_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    found.filter(|permit| permit.status == "in_force").ok_or(REFUSED)
}

fn noticed(change: Change, permit: &Permit, action: &'static str, date: &str) -> Result<Written, Stop> {
    let row = Activity {
        entity_type: "authority_permit",
        entity_id: permit.id.0.clone(),
        action,
        module: Some("permits"),
        metadata: Map::from_iter([("date".to_owned(), Value::from(date))]),
    };
    let reply = Reply::json(permit)?;
    Ok(change.done(reply, History::Rows(vec![row]), Events::Silent("Python publishes none")))
}

/// `notify_start`: a permit whose work has begun no longer lapses for not being used.
pub async fn start(ctx: Ctx, _: Principal, asked: Start, mut change: Change) -> Result<Written, Stop> {
    told(Some(asked.0))?;
    let mut permit = in_force(&ctx, &mut change).await?;
    if permit.start_notified_at.is_some() {
        return Err(REFUSED);
    }
    sqlx::query(
        "UPDATE oe_permits_permit SET start_notified_at = $1, valid_until = NULL, updated_at = clock_timestamp() \
          WHERE id = $2",
    )
    .bind(asked.0)
    .bind(&permit.id.0)
    .execute(change.db())
    .await?;
    let date = asked.0.to_string();
    permit.start_notified_at = Some(date.clone());
    permit.valid_until = None;
    noticed(change, &permit, "start_notified", &date)
}

/// `notify_interruption` of work that stops: the permit lapses after the period of the catalogue.
pub async fn interrupt(ctx: Ctx, _: Principal, asked: Resumed, mut change: Change) -> Result<Written, Stop> {
    let when = told(asked.0)?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let mut permit = in_force(&ctx, &mut change).await?;
    let date = when.to_string();
    if permit.paused_since.is_some() || permit.start_notified_at.as_ref().is_none_or(|started| date < *started) {
        return Err(REFUSED);
    }
    let types = types(&ctx).await?.ok_or(REFUSED)?;
    let validity = types.get(&permit.permit_type_code).and_then(|held| held.validity.as_ref());
    let lapse = validity.and_then(|validity| validity.lapse_if_paused.as_ref());
    let until = lapse.map(|period| period.after(when)).transpose()?;
    sqlx::query(
        "UPDATE oe_permits_permit SET paused_since = $1, valid_until = $2, updated_at = clock_timestamp() \
          WHERE id = $3",
    )
    .bind(when)
    .bind(until)
    .bind(&permit.id.0)
    .execute(change.db())
    .await?;
    permit.paused_since = Some(date.clone());
    permit.valid_until = until.map(|day| day.to_string());
    noticed(change, &permit, "work_interrupted", &date)
}

/// `notify_interruption` of work that goes on again.
pub async fn resume(ctx: Ctx, _: Principal, asked: Resumed, mut change: Change) -> Result<Written, Stop> {
    let when = told(asked.0)?.unwrap_or_else(|| OffsetDateTime::now_utc().date()).to_string();
    let mut permit = in_force(&ctx, &mut change).await?;
    // Both days are written year first, so their texts compare as days do.
    if permit.start_notified_at.is_none() || permit.paused_since.as_ref().is_none_or(|paused| when < *paused) {
        return Err(REFUSED);
    }
    sqlx::query(
        "UPDATE oe_permits_permit SET paused_since = NULL, valid_until = NULL, updated_at = clock_timestamp() \
          WHERE id = $1",
    )
    .bind(&permit.id.0)
    .execute(change.db())
    .await?;
    permit.paused_since = None;
    permit.valid_until = None;
    noticed(change, &permit, "work_resumed", &when)
}
