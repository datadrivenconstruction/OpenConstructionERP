//! Deleting incidents and observations, and editing an observation. No history is kept of them. The one
//! event is that of an observation whose risk becomes critical. Also what a sensor exceedance becomes.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{one_of, record, stripped, whole},
    json::{self, dumps},
    projects,
    stored::{Record, failed},
};
use serde_json::{Value, json};

use super::{OBSERVATION, Observation};

/// The highest risk score that is not critical yet.
const TOLERABLE: i32 = 15;

const NO_HISTORY: &str = "incidents and observations keep no history";

fn done(change: Change, reply: Reply, events: Events) -> Written {
    change.done(reply, History::Silent(NO_HISTORY), events)
}

fn silent() -> Events {
    Events::Silent("Python publishes no event for this change")
}

fn not_found(detail: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// A null where Python writes none into the column.
fn some<T>(value: Option<T>) -> Result<T, Stop> {
    value.ok_or(Stop::Forward("a null Python refuses"))
}

/// The record of the path, locked until the change is done, if the user may open its project.
async fn locked(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    query: &'static str,
    id: &str,
    missing: &str,
) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(query).bind(id).fetch_optional(change.db()).await?;
    let project = project.ok_or_else(|| not_found(missing))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await
}

pub async fn delete_incident(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("incident_id")?;
    let query = "SELECT project_id FROM oe_safety_incident WHERE id = $1 FOR UPDATE";
    locked(&ctx, &user, &mut change, query, id, "Safety incident not found").await?;
    sqlx::query("DELETE FROM oe_safety_incident WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing(), silent()))
}

pub async fn delete_observation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("observation_id")?;
    let query = "SELECT project_id FROM oe_safety_observation WHERE id = $1 FOR UPDATE";
    locked(&ctx, &user, &mut change, query, id, "Safety observation not found").await?;
    sqlx::query("DELETE FROM oe_safety_observation WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing(), silent()))
}

/// The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct ObservationFields {
    observation_type: Option<Option<String>>,
    description: Option<Option<String>>,
    location: Option<Option<String>>,
    severity: Option<Option<i64>>,
    likelihood: Option<Option<i64>>,
    immediate_action: Option<Option<String>>,
    corrective_action: Option<Option<String>>,
    status: Option<Option<String>>,
    metadata: Option<Option<Record>>,
}

fn choice(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 40)(value).filter(|text| allowed.contains(&text.as_str()))
}

impl Input for ObservationFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const TYPES: &[&str] = &["positive", "unsafe_act", "unsafe_condition", "near_miss"];
        Ok(Self {
            observation_type: fields.get("observation_type", choice(TYPES))?.sent(),
            description: fields.get("description", stripped(1, 10_000))?.sent(),
            location: fields.get("location", stripped(0, 500))?.sent(),
            severity: fields.get("severity", whole(1, 5))?.sent(),
            likelihood: fields.get("likelihood", whole(1, 5))?.sent(),
            immediate_action: fields.get("immediate_action", stripped(0, 5000))?.sent(),
            corrective_action: fields.get("corrective_action", stripped(0, 5000))?.sent(),
            status: fields.get("status", choice(&["open", "in_progress", "closed"]))?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

fn score(sent: Option<Option<i64>>) -> Result<Option<i32>, Stop> {
    sent.map(|value| i32::try_from(some(value)?).map_err(|_| Stop::Forward("a score out of range"))).transpose()
}

pub async fn update_observation(
    ctx: Ctx,
    user: Principal,
    fields: ObservationFields,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("observation_id")?;
    let query = "SELECT project_id FROM oe_safety_observation WHERE id = $1 FOR UPDATE";
    locked(&ctx, &user, &mut change, query, id, "Safety observation not found").await?;
    let mut current: Observation = sqlx::query_as(OBSERVATION).bind(id).fetch_one(change.db()).await.map_err(failed)?;

    // Python writes every field that was sent, also with the value it had.
    let mut update = Update::new("oe_safety_observation");
    for (column, value) in
        [("observation_type", fields.observation_type), ("description", fields.description), ("status", fields.status)]
    {
        if let Some(value) = value {
            update.put(column, some(value)?, "");
        }
    }
    for (column, value) in [
        ("location", fields.location),
        ("immediate_action", fields.immediate_action),
        ("corrective_action", fields.corrective_action),
    ] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    let severity = score(fields.severity)?;
    let likelihood = score(fields.likelihood)?;
    for (column, value) in [("severity", severity), ("likelihood", likelihood)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    let prior = current.risk_score;
    let mut risk = prior;
    if severity.is_some() || likelihood.is_some() {
        risk = severity.unwrap_or(current.severity) * likelihood.unwrap_or(current.likelihood);
        update.put("risk_score", risk, "");
    }
    if let Some(patch) = fields.metadata {
        current.metadata.0.extend(some(patch)?);
        update.put("metadata", dumps(&Value::Object(current.metadata.0.clone())), "::text::json");
    }

    let mut events = silent();
    if update.changes() {
        update.run(id, change.db()).await?;
        current = sqlx::query_as(OBSERVATION).bind(id).fetch_one(change.db()).await.map_err(failed)?;
        if prior <= TOLERABLE && risk > TOLERABLE {
            let description: String = current.description.chars().take(200).collect();
            events = Events::Send(vec![Event {
                name: "safety.observation.high_risk",
                source_module: "safety",
                object: format!("safety_observation:{id}"),
                data: json!({
                    "project_id": current.project_id.0,
                    "observation_id": id,
                    "observation_number": current.observation_number,
                    "risk_score": risk,
                    "description": description,
                    "notify_user_ids": [],
                }),
            }]);
        }
    }
    let reply = Reply::json(&current)?;
    Ok(done(change, reply, events))
}

const SENSOR_KEY: &str = "hse_sensor_exceedance";

pub(crate) struct Choice(String);

impl Input for Choice {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The body is a record of texts: anything more in it is for Python to judge.
        fields.only_known(&["mode"])?;
        Ok(Self(fields.get("mode", one_of(&["off", "observation", "incident"]))?.required()?))
    }
}

pub(crate) async fn put_sensor_exceedance_setting(
    ctx: Ctx,
    _: Principal,
    Choice(mode): Choice,
    mut change: Change,
) -> Result<Written, Stop> {
    const HELD: &str = "SELECT metadata::text FROM oe_projects_project WHERE id = $1 FOR UPDATE";
    const STORE: &str =
        "UPDATE oe_projects_project SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1";
    let project = ctx.project()?;
    let stored: Option<Option<String>> = sqlx::query_scalar(HELD).bind(project).fetch_optional(change.db()).await?;
    let stored = stored.ok_or(Stop::Forward("no such project"))?;
    let mut settings = match stored.as_deref() {
        None | Some("null") => serde_json::Map::new(),
        Some(text) => json::record(text)?,
    };
    // A record that comes out as it was is no change to Python.
    if settings.get(SENSOR_KEY).and_then(Value::as_str) != Some(mode.as_str()) {
        settings.insert(SENSOR_KEY.to_owned(), Value::from(mode.as_str()));
        sqlx::query(STORE).bind(project).bind(dumps(&Value::Object(settings))).execute(change.db()).await?;
    }
    let reply = Reply::json(&json!({ "mode": mode }))?;
    Ok(done(change, reply, silent()))
}
