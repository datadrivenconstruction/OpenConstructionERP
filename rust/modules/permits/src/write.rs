//! The status of a permit, set by hand: `transition_permit`.

use oe_core::{
    Activity, Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{one_of, stripped},
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

const TARGETS: [&str; 5] = ["suspended", "in_force", "revoked", "expired", "lapsed"];

/// What a refusal of this write becomes: Python words it in the language of the reader.
const REFUSED: Stop = Stop::Forward("a permit or a change of status Python refuses");

/// The changes `PERMIT_FSM` allows from a status, with their descriptions. A lapsed permit that
/// should be in force again needs a decision to extend it, which `permit_transition` says.
fn step(from: &str, to: &str) -> Option<&'static str> {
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
struct Permit {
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
    security_amount: Option<String>,
    security_currency: String,
    start_notified_at: Option<String>,
    paused_since: Option<String>,
    valid_until: Option<String>,
    superseded_by_id: Option<Id>,
}

const PERMIT: &str = "SELECT id, requirement_id, application_id, decision_id, permit_type_code, scope, status, \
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
