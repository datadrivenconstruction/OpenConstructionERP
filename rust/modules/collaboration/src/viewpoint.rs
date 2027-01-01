//! A place marked on a record: a camera position, a region of a page.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, one_of, record, text},
    json::dumps,
    moment, new_id, projects,
    text::is_id,
};
use serde::Serialize;
use serde_json::{Map, Value};

const KINDS: [&str; 3] = ["pdf_section", "bim_section", "general"];

pub struct New {
    entity_type: String,
    entity_id: String,
    viewpoint_type: String,
    data: Map<String, Value>,
    comment_id: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let metadata = match fields.get("metadata", record)?.sent() {
            Some(None) => return Err(Stop::Forward("a null Python refuses")),
            sent => sent.flatten().unwrap_or_default(),
        };
        Ok(Self {
            entity_type: fields.get("entity_type", text(1, 100))?.required()?,
            entity_id: fields.get("entity_id", text(1, 36))?.required()?,
            viewpoint_type: fields.get("viewpoint_type", one_of(&KINDS))?.required()?,
            data: fields.get("data", record)?.required()?,
            comment_id: fields.get("comment_id", id)?.optional(),
            metadata,
        })
    }
}

/// `_resolve_entity_project_id`: the project a record of this kind belongs to.
fn owner(kind: &str) -> Option<&'static str> {
    Some(match kind {
        "boq" => "SELECT project_id::text FROM oe_boq_boq WHERE id = $1",
        "boq_position" => {
            "SELECT b.project_id::text FROM oe_boq_boq b JOIN oe_boq_position p ON p.boq_id = b.id WHERE p.id = $1"
        }
        "document" => "SELECT project_id::text FROM oe_documents_document WHERE id = $1",
        "task" => "SELECT project_id::text FROM oe_tasks_task WHERE id = $1",
        "schedule_activity" => {
            "SELECT s.project_id::text FROM oe_schedule_schedule s \
             JOIN oe_schedule_activity a ON a.schedule_id = s.id WHERE a.id = $1"
        }
        "bim_model" => "SELECT project_id::text FROM oe_bim_model WHERE id = $1",
        "bim_element" => {
            "SELECT m.project_id::text FROM oe_bim_model m JOIN oe_bim_element e ON e.model_id = m.id WHERE e.id = $1"
        }
        "requirement" => {
            "SELECT s.project_id::text FROM oe_requirements_set s \
             JOIN oe_requirements_item i ON i.requirement_set_id = s.id WHERE i.id = $1"
        }
        "rfi" => "SELECT project_id::text FROM oe_rfi_rfi WHERE id = $1",
        "submittal" => "SELECT project_id::text FROM oe_submittals_submittal WHERE id = $1",
        "ncr" => "SELECT project_id::text FROM oe_ncr_ncr WHERE id = $1",
        "punchlist_item" => "SELECT project_id::text FROM oe_punchlist_item WHERE id = $1",
        "inspection" => "SELECT project_id::text FROM oe_inspections_inspection WHERE id = $1",
        "meeting" => "SELECT project_id::text FROM oe_meetings_meeting WHERE id = $1",
        "transmittal" => "SELECT project_id::text FROM oe_transmittals_transmittal WHERE id = $1",
        "bcf_topic" => "SELECT project_id::text FROM oe_bcf_topic WHERE id = $1",
        _ => return None,
    })
}

#[derive(Serialize)]
struct Viewpoint {
    id: String,
    entity_type: String,
    entity_id: String,
    viewpoint_type: String,
    data: Map<String, Value>,
    created_by: String,
    comment_id: Option<String>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

const INSERT: &str = concat!(
    "INSERT INTO oe_collaboration_viewpoint AS v (id, created_at, updated_at, entity_type, entity_id, ",
    "viewpoint_type, data, created_by, comment_id, metadata) ",
    "SELECT $1, t, t, $2, $3, $4, $5::text::json, $6, $7, $8::text::json FROM clock_timestamp() t RETURNING ",
    moment!("v.created_at")
);

pub async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    // A record of a built module has rights of its own, which Python reads.
    let query = match new.entity_type.as_str() {
        "project" => None,
        kind => Some(owner(kind).ok_or(Stop::Forward("a kind of record that Python judges"))?),
    };
    if !is_id(&new.entity_id) {
        return Err(Stop::Forward("an id in another spelling"));
    }
    let project = match query {
        None => new.entity_id.clone(),
        Some(query) => sqlx::query_scalar::<_, Option<String>>(query)
            .bind(&new.entity_id)
            .fetch_optional(change.db())
            .await?
            .flatten()
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Entity not found"))?,
    };
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if let Some(comment) = &new.comment_id {
        let held: Option<(String, String)> =
            sqlx::query_as("SELECT entity_type, entity_id FROM oe_collaboration_comment WHERE id = $1 FOR SHARE")
                .bind(comment)
                .fetch_optional(change.db())
                .await?;
        let (kind, record) = held.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Linked comment not found"))?;
        if kind != new.entity_type || record != new.entity_id {
            let detail = "Linked comment belongs to a different entity";
            return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
        }
    }
    let id = new_id();
    let created: String = sqlx::query_scalar(INSERT)
        .bind(&id)
        .bind(&new.entity_type)
        .bind(&new.entity_id)
        .bind(&new.viewpoint_type)
        .bind(dumps(&Value::Object(new.data.clone())))
        .bind(&user.id)
        .bind(&new.comment_id)
        .bind(dumps(&Value::Object(new.metadata.clone())))
        .fetch_one(change.db())
        .await?;
    let reply = Reply::json(&Viewpoint {
        id,
        entity_type: new.entity_type,
        entity_id: new.entity_id,
        viewpoint_type: new.viewpoint_type,
        data: new.data,
        created_by: user.id.clone(),
        comment_id: new.comment_id,
        metadata: new.metadata,
        created_at: created.clone(),
        updated_at: created,
    })?
    .created();
    let history = History::Silent("viewpoints have no history");
    Ok(change.done(reply, history, Events::Silent("and publish no event")))
}
