//! An incident and an observation are filed. The project owner is told of every incident and of a
//! high-risk observation.

use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{flag, id, record, stripped, whole},
    json::dumps,
    new_id,
    notice::{Notice, tell},
    stored::{Record, failed},
    text::day,
};
use serde_json::{Map, Value, json};

use super::{INCIDENT, Incident, OBSERVATION, Observation};

const HISTORY: History = History::Silent("incidents and observations keep no history");

fn choice(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 40)(value).filter(|text| allowed.contains(&text.as_str()))
}

async fn owner(change: &mut Change, project: &str) -> Result<Option<String>, Stop> {
    let owner: Option<Option<String>> =
        sqlx::query_scalar("SELECT owner_id::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    Ok(owner.flatten())
}

fn first(text: &str) -> String {
    text.chars().take(200).collect()
}

fn words(entries: [(&str, Value); 3]) -> Map<String, Value> {
    entries.into_iter().map(|(key, value)| (key.to_owned(), value)).collect()
}

pub(crate) struct NewIncident {
    project: String,
    title: String,
    date: String,
    location: Option<String>,
    kind: String,
    severity: String,
    description: String,
    injured: Option<Record>,
    treatment: Option<String>,
    days_lost: i64,
    root_cause: Option<String>,
    reported: bool,
    status: String,
    metadata: Record,
}

impl Input for NewIncident {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const TYPES: &[&str] = &["injury", "near_miss", "property_damage", "environmental", "fire"];
        const SEVERITY: &[&str] = &["minor", "moderate", "major", "severe", "critical"];
        const TREATMENT: &[&str] = &["first_aid", "medical", "hospital", "fatality"];
        const STATUS: &[&str] = &["reported", "investigating", "corrective_action", "closed"];
        // Corrective actions and the position stay Python's.
        fields.only_known(&[
            "project_id",
            "title",
            "incident_date",
            "location",
            "incident_type",
            "severity",
            "description",
            "injured_person_details",
            "treatment_type",
            "days_lost",
            "root_cause",
            "reported_to_regulator",
            "status",
            "metadata",
        ])?;
        let date = |value: &Value| stripped(10, 10)(value).filter(|text| day(text).is_some());
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: fields.get("title", stripped(0, 500))?.or(String::new())?,
            date: fields.get("incident_date", date)?.required()?,
            location: fields.get("location", stripped(0, 500))?.optional(),
            kind: fields.get("incident_type", choice(TYPES))?.required()?,
            severity: fields.get("severity", choice(SEVERITY))?.or("minor".to_owned())?,
            description: fields.get("description", stripped(1, 10_000))?.required()?,
            injured: fields.get("injured_person_details", record)?.optional(),
            treatment: fields.get("treatment_type", choice(TREATMENT))?.optional(),
            days_lost: fields.get("days_lost", whole(0, 36_500))?.or(0)?,
            root_cause: fields.get("root_cause", stripped(0, 5000))?.optional(),
            reported: fields.get("reported_to_regulator", flag)?.or(false)?,
            status: fields.get("status", choice(STATUS))?.or("reported".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

/// The next `PREFIX-NNN` of a project: one more than the highest number ever given out.
macro_rules! next {
    ($column:literal, $table:literal) => {
        concat!(
            "SELECT COALESCE(MAX(substring(",
            $column,
            " from '[0-9]+$')::bigint) FILTER (WHERE ",
            $column,
            " ~ '(^|-)[0-9]+$'), 0) + 1 FROM ",
            $table,
            " WHERE project_id = $1"
        )
    };
}

async fn number(change: &mut Change, sql: &'static str, project: &str, prefix: &str) -> Result<String, Stop> {
    let next: i64 = sqlx::query_scalar(sql).bind(project).fetch_one(change.db()).await.map_err(failed)?;
    Ok(format!("{prefix}-{next:03}"))
}

/// Another request took the number first, and Python draws the next one.
const TAKEN: Stop = Stop::Forward("a number that was just taken");

pub(crate) async fn create_incident(
    _: Ctx,
    user: Principal,
    new: NewIncident,
    mut change: Change,
) -> Result<Written, Stop> {
    let next = next!("incident_number", "oe_safety_incident");
    let number = number(&mut change, next, &new.project, "INC").await?;
    let id_made = new_id();
    let injured = new.injured.clone().map_or_else(|| "null".to_owned(), |map| dumps(&Value::Object(map)));
    let added = sqlx::query(
        "INSERT INTO oe_safety_incident (id, created_at, updated_at, project_id, incident_number, title, \
         incident_date, location, incident_type, severity, description, injured_person_details, treatment_type, \
         days_lost, root_cause, reported_to_regulator, status, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json, $11, $12::int8::int4, $13, $14, $15, \
         $16, $17::text::json FROM clock_timestamp() t ON CONFLICT DO NOTHING",
    )
    .bind(&id_made)
    .bind(&new.project)
    .bind(&number)
    .bind(&new.title)
    .bind(&new.date)
    .bind(&new.location)
    .bind(&new.kind)
    .bind(&new.severity)
    .bind(&new.description)
    .bind(&injured)
    .bind(&new.treatment)
    .bind(new.days_lost)
    .bind(&new.root_cause)
    .bind(new.reported)
    .bind(&new.status)
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    if added.rows_affected() == 0 {
        return Err(TAKEN);
    }
    // The errors of the site rules; their warnings only reach the log.
    let refused: bool = sqlx::query_scalar(
        "SELECT COALESCE(incident_date::date > CURRENT_DATE, false) \
            OR COALESCE(treatment_type = 'fatality' AND severity IN ('minor', 'moderate'), false) \
            OR (days_lost > 0 AND incident_type IN ('near_miss', 'property_damage', 'environmental')) \
           FROM oe_safety_incident WHERE id = $1",
    )
    .bind(&id_made)
    .fetch_one(change.db())
    .await?;
    if refused {
        return Err(Stop::Forward("an incident a site rule refuses"));
    }
    let description = first(&new.description);
    let mut events = Vec::new();
    if let Some(owner) = owner(&mut change, &new.project).await? {
        let notice = Notice {
            kind: "warning",
            about: ("safety_incident", &id_made),
            title: "notifications.safety.incident_created",
            body: "notifications.safety.incident_created_body",
            words: words([
                ("incident_number", json!(number)),
                ("severity", json!(new.severity)),
                ("description", json!(description)),
            ]),
            link: Some(format!("/projects/{}/safety?incident={id_made}", new.project)),
        };
        events.push(tell(change.db(), &owner, notice).await?);
    }
    events.push(Event {
        name: "safety.incident.created",
        source_module: "safety",
        object: format!("safety_incident:{id_made}"),
        data: json!({
            "project_id": new.project,
            "incident_id": id_made,
            "incident_number": number,
            "incident_type": new.kind,
            "severity": new.severity,
            "description": description,
        }),
    });
    let row: Incident = sqlx::query_as(INCIDENT).bind(&id_made).fetch_one(change.db()).await.map_err(failed)?;
    let mut reply = Reply::json(&row)?.ordered_as(&new.metadata)?;
    if let Some(injured) = &new.injured {
        reply = reply.ordered_as(injured)?;
    }
    Ok(change.done(reply.created(), HISTORY, Events::Send(events)))
}

pub(crate) struct NewObservation {
    project: String,
    kind: String,
    description: String,
    location: Option<String>,
    severity: i64,
    likelihood: i64,
    immediate: Option<String>,
    corrective: Option<String>,
    status: String,
    metadata: Record,
}

impl Input for NewObservation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const TYPES: &[&str] = &["positive", "unsafe_act", "unsafe_condition", "near_miss"];
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            kind: fields.get("observation_type", choice(TYPES))?.required()?,
            description: fields.get("description", stripped(1, 10_000))?.required()?,
            location: fields.get("location", stripped(0, 500))?.optional(),
            severity: fields.get("severity", whole(1, 5))?.or(1)?,
            likelihood: fields.get("likelihood", whole(1, 5))?.or(1)?,
            immediate: fields.get("immediate_action", stripped(0, 5000))?.optional(),
            corrective: fields.get("corrective_action", stripped(0, 5000))?.optional(),
            status: fields.get("status", choice(&["open", "in_progress", "closed"]))?.or("open".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

pub(crate) async fn create_observation(
    _: Ctx,
    user: Principal,
    new: NewObservation,
    mut change: Change,
) -> Result<Written, Stop> {
    let next = next!("observation_number", "oe_safety_observation");
    let number = number(&mut change, next, &new.project, "OBS").await?;
    let id_made = new_id();
    let risk = new.severity * new.likelihood;
    let added = sqlx::query(
        "INSERT INTO oe_safety_observation (id, created_at, updated_at, project_id, observation_number, \
         observation_type, description, location, severity, likelihood, risk_score, immediate_action, \
         corrective_action, status, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::int8::int4, $8::int8::int4, $9::int8::int4, $10, $11, $12, $13, \
         $14::text::json FROM clock_timestamp() t ON CONFLICT DO NOTHING",
    )
    .bind(&id_made)
    .bind(&new.project)
    .bind(&number)
    .bind(&new.kind)
    .bind(&new.description)
    .bind(&new.location)
    .bind(new.severity)
    .bind(new.likelihood)
    .bind(risk)
    .bind(&new.immediate)
    .bind(&new.corrective)
    .bind(&new.status)
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    if added.rows_affected() == 0 {
        return Err(TAKEN);
    }
    let mut events = Vec::new();
    if risk > 15 {
        let description = first(&new.description);
        if let Some(owner) = owner(&mut change, &new.project).await? {
            let notice = Notice {
                kind: "warning",
                about: ("safety_observation", &id_made),
                title: "notifications.safety.high_risk_observation",
                body: "notifications.safety.high_risk_body",
                words: words([
                    ("observation_number", json!(number)),
                    ("risk_score", json!(risk)),
                    ("description", json!(description)),
                ]),
                link: Some(format!("/projects/{}/safety?observation={id_made}", new.project)),
            };
            events.push(tell(change.db(), &owner, notice).await?);
        }
        events.push(Event {
            name: "safety.observation.high_risk",
            source_module: "safety",
            object: format!("safety_observation:{id_made}"),
            data: json!({
                "project_id": new.project,
                "observation_id": id_made,
                "observation_number": number,
                "risk_score": risk,
                "description": description,
                "notify_user_ids": [],
            }),
        });
    }
    let events = if events.is_empty() {
        Events::Silent("Python publishes nothing below a high risk")
    } else {
        Events::Send(events)
    };
    let row: Observation = sqlx::query_as(OBSERVATION).bind(&id_made).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(change.done(reply, HISTORY, events))
}
