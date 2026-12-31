//! Safety: the incidents and observations of a project, and what a sensor exceedance becomes.

mod figures;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, moment, projects,
    stored::{Fraction, Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    let permission = Some("safety.read");
    let writing = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let setting = Access::Project { permission: Some("safety.update"), rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the record belongs to" };
    Module::new("safety")
        .write_body(
            "put_sensor_exceedance_setting",
            Method::PUT,
            "/api/v1/safety/sensor-exceedance-setting/",
            setting,
            State::On,
            write::put_sensor_exceedance_setting,
        )
        .write_body(
            "create_incident",
            Method::POST,
            "/api/v1/safety/incidents/",
            Access::ProjectInBody { permission: Some("safety.create"), rule: Rule::Shared },
            State::On,
            create::create_incident,
        )
        .write_body(
            "create_observation",
            Method::POST,
            "/api/v1/safety/observations/",
            Access::ProjectInBody { permission: Some("safety.create"), rule: Rule::Shared },
            State::On,
            create::create_observation,
        )
        .write(
            "delete_incident",
            Method::DELETE,
            "/api/v1/safety/incidents/{incident_id}",
            writing("safety.delete"),
            State::On,
            write::delete_incident,
        )
        .write_body(
            "update_incident",
            Method::PATCH,
            "/api/v1/safety/incidents/{incident_id}",
            writing("safety.update"),
            State::On,
            write::update_incident,
        )
        .write(
            "delete_observation",
            Method::DELETE,
            "/api/v1/safety/observations/{observation_id}",
            writing("safety.delete"),
            State::On,
            write::delete_observation,
        )
        .write_body(
            "update_observation",
            Method::PATCH,
            "/api/v1/safety/observations/{observation_id}",
            writing("safety.update"),
            State::On,
            write::update_observation,
        )
        .get("incidents", "/api/v1/safety/incidents/", of_project, State::On, incidents)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("incident", "/api/v1/safety/incidents/{incident_id}", by_id, State::On, incident)
        .get("observations", "/api/v1/safety/observations/", of_project, State::On, observations)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("observation", "/api/v1/safety/observations/{observation_id}", by_id, State::On, observation)
        .get("sensor_setting", "/api/v1/safety/sensor-exceedance-setting/", of_project, State::On, sensor_setting)
        .get("safety_stats", "/api/v1/safety/stats/", of_project, State::On, figures::stats)
        .get("safety_trends", "/api/v1/safety/trends/", of_project, State::On, figures::trends)
        .reading(|ctx| figures::weekly(ctx).map(drop))
        .get(
            "safety_trends_extended",
            "/api/v1/safety/trends/extended/",
            of_project,
            State::On,
            figures::trends_extended,
        )
        .reading(|ctx| figures::weekly(ctx).map(drop))
        .get("safety_indicators", "/api/v1/safety/indicators/", of_project, State::On, figures::indicators)
        .reading(|ctx| figures::period(ctx).map(drop))
}

#[derive(Serialize, sqlx::FromRow)]
struct Incident {
    id: Id,
    project_id: Id,
    incident_number: String,
    title: String,
    incident_date: String,
    location: Option<String>,
    incident_type: String,
    severity: String,
    description: String,
    injured_person_details: Option<Stored<Option<Record>>>,
    treatment_type: Option<String>,
    days_lost: i32,
    root_cause: Option<String>,
    corrective_actions: Stored<Vec<Record>>,
    reported_to_regulator: bool,
    status: String,
    geo_lat: Option<Fraction>,
    geo_lon: Option<Fraction>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    osha_recordable: bool,
    osha_case_number: Option<String>,
    days_away: Option<i32>,
    days_restricted: Option<i32>,
    root_cause_method: Option<String>,
    root_cause_tags: Stored<Vec<String>>,
    created_at: String,
    updated_at: String,
}

macro_rules! incident_rows {
    ($rest:expr) => {
        concat!(
            "SELECT s.id, s.project_id, s.incident_number, s.title, s.incident_date, s.location, s.incident_type, ",
            "s.severity, s.description, s.injured_person_details::text AS injured_person_details, ",
            "s.treatment_type, s.days_lost, s.root_cause, ",
            "COALESCE(NULLIF(s.corrective_actions::text, 'null'), '[]') AS corrective_actions, ",
            "s.reported_to_regulator, s.status, s.geo_lat, s.geo_lon, s.created_by, s.metadata::text AS metadata, ",
            "s.osha_recordable, s.osha_case_number, s.days_away, s.days_restricted, s.root_cause_method, ",
            "COALESCE(NULLIF(s.root_cause_tags::text, 'null'), '[]') AS root_cause_tags, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_safety_incident s WHERE ",
            $rest
        )
    };
}

#[derive(Serialize, sqlx::FromRow)]
struct Observation {
    id: Id,
    project_id: Id,
    observation_number: String,
    observation_type: String,
    description: String,
    location: Option<String>,
    severity: i32,
    likelihood: i32,
    risk_score: i32,
    risk_tier: String,
    immediate_action: Option<String>,
    corrective_action: Option<String>,
    status: String,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! observation_rows {
    ($rest:expr) => {
        concat!(
            "SELECT s.id, s.project_id, s.observation_number, s.observation_type, s.description, s.location, ",
            "s.severity, s.likelihood, s.risk_score, CASE WHEN s.risk_score >= 16 THEN 'critical' ",
            "WHEN s.risk_score >= 11 THEN 'high' WHEN s.risk_score >= 6 THEN 'medium' ELSE 'low' END AS risk_tier, ",
            "s.immediate_action, s.corrective_action, s.status, s.created_by, s.metadata::text AS metadata, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_safety_observation s WHERE ",
            $rest
        )
    };
}

macro_rules! of_type {
    ($column:literal) => {
        concat!(
            "s.project_id = $1 AND ($2::text IS NULL OR s.",
            $column,
            " = $2) AND ($3::text IS NULL OR s.status = $3)"
        )
    };
}

macro_rules! page {
    () => {
        " ORDER BY s.created_at DESC LIMIT $4 OFFSET $5"
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_safety_incident s WHERE ", of_type!("incident_type"));
const INCIDENTS: &str = incident_rows!(concat!(of_type!("incident_type"), page!()));
const INCIDENT: &str = incident_rows!("s.id = $1");
const OBSERVATIONS: &str = observation_rows!(concat!(of_type!("observation_type"), page!()));
const OBSERVATION: &str = observation_rows!("s.id = $1");
const SETTINGS: &str = "SELECT metadata::text FROM oe_projects_project WHERE id = $1";

mod create;
mod write;

struct Filter<'a> {
    page: PageQuery,
    kind: Option<&'a str>,
    status: Option<&'a str>,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            kind: ctx.query("type"),
            status: ctx.query("status"),
        })
    }
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page {
    items: Vec<Incident>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn incidents(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let Filter { page, kind, status } = Filter::read(&ctx)?;
    let total = sqlx::query_scalar(COUNT).bind(project).bind(kind).bind(status).fetch_one(&ctx.pool).await?;
    let items = sqlx::query_as(INCIDENTS)
        .bind(project)
        .bind(kind)
        .bind(status)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

async fn incident(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("incident_id")?;
    let row: Option<Incident> = sqlx::query_as(INCIDENT).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Safety incident not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

/// A plain list: Python does not say how many there are.
async fn observations(ctx: Ctx, _: Principal) -> Outcome {
    let Filter { page, kind, status } = Filter::read(&ctx)?;
    let rows: Vec<Observation> = sqlx::query_as(OBSERVATIONS)
        .bind(ctx.project()?)
        .bind(kind)
        .bind(status)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn observation(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("observation_id")?;
    let row: Option<Observation> =
        sqlx::query_as(OBSERVATION).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Safety observation not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

#[derive(Serialize)]
struct Setting {
    mode: &'static str,
}

async fn sensor_setting(ctx: Ctx, _: Principal) -> Outcome {
    let stored: Option<String> =
        sqlx::query_scalar(SETTINGS).bind(ctx.project()?).fetch_optional(&ctx.pool).await?.flatten();
    Reply::json(&Setting { mode: mode(stored.as_deref())? })
}

/// Anything but one of the three choices is the default.
fn mode(stored: Option<&str>) -> Result<&'static str, Stop> {
    let settings = match stored.map(serde_json::from_str).transpose() {
        Ok(None | Some(Value::Null)) => return Ok("observation"),
        Ok(Some(Value::Object(settings))) => settings,
        _ => return Err(Stop::Forward("project settings of another shape")),
    };
    let chosen = settings.get("hse_sensor_exceedance").and_then(Value::as_str);
    Ok(["off", "incident"].into_iter().find(|mode| chosen == Some(*mode)).unwrap_or("observation"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn modes() {
        for (stored, wanted) in [
            (None, "observation"),
            (Some("null"), "observation"),
            (Some("{}"), "observation"),
            (Some(r#"{"hse_sensor_exceedance":"off"}"#), "off"),
            (Some(r#"{"hse_sensor_exceedance":"incident"}"#), "incident"),
            (Some(r#"{"hse_sensor_exceedance":"OFF"}"#), "observation"),
            (Some(r#"{"hse_sensor_exceedance":["off"]}"#), "observation"),
        ] {
            assert_eq!(mode(stored).unwrap(), wanted, "{stored:?}");
        }
        assert!(mode(Some("[]")).is_err());
    }
}
