//! A new stamp template, and a workflow taken back by its submitter or a colleague. Python keeps no
//! history of either and publishes no event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{flag, id, stripped},
    moment, new_id, projects,
    stored::{Id, failed},
};
use serde::Serialize;

use crate::Template;

const SILENT: (History, Events) =
    (History::Silent("file approvals have no history here"), Events::Silent("and publish no event"));

pub struct NewTemplate {
    project: Option<String>,
    name: String,
    text: String,
    color: String,
    svg: String,
    active: bool,
}

fn color(value: &serde_json::Value) -> Option<String> {
    let color = stripped(7, 7)(value)?;
    let hex = color.strip_prefix('#')?.bytes().all(|b| b.is_ascii_hexdigit());
    hex.then_some(color)
}

impl Input for NewTemplate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.optional(),
            name: fields.get("name", stripped(1, 128))?.required()?,
            text: fields.get("text", stripped(1, 255))?.required()?,
            color: fields.get("color", color)?.or("#16a34a".to_owned())?,
            svg: fields.get("svg_template", stripped(1, usize::MAX))?.required()?,
            active: fields.get("is_active", flag)?.or(true)?,
        })
    }
}

pub async fn create_template(
    ctx: Ctx,
    user: Principal,
    new: NewTemplate,
    mut change: Change,
) -> Result<Written, Stop> {
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let template: Template = sqlx::query_as(concat!(
        "INSERT INTO oe_file_stamp_template \
         (id, created_at, updated_at, project_id, name, text, color, svg_template, is_active) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7 FROM clock_timestamp() now \
         RETURNING id, project_id, name, text, color, svg_template, is_active, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at"
    ))
    .bind(new_id())
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.text)
    .bind(&new.color)
    .bind(&new.svg)
    .bind(new.active)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&template)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[derive(Serialize, sqlx::FromRow)]
struct Step {
    id: Id,
    workflow_id: Id,
    sort_order: i32,
    approver_id: Id,
    role_label: Option<String>,
    decision: String,
    decision_at: Option<String>,
    decision_note: Option<String>,
}

#[derive(Serialize, sqlx::FromRow)]
struct Workflow {
    id: Id,
    project_id: Id,
    file_kind: String,
    file_id: String,
    file_version_snapshot: Option<String>,
    submitted_by_id: Option<Id>,
    submitted_at: String,
    status: String,
    final_decision_at: Option<String>,
    final_decision_by_id: Option<Id>,
    stamp_template_id: Option<Id>,
    stamped_artifact_path: Option<String>,
    notes: Option<String>,
    #[sqlx(skip)]
    steps: Vec<Step>,
    created_at: String,
    updated_at: String,
}

const WORKFLOW: &str = concat!(
    "SELECT w.id, w.project_id, w.file_kind, w.file_id, w.file_version_snapshot, w.submitted_by_id, ",
    moment!("w.submitted_at"),
    " AS submitted_at, w.status, ",
    moment!("w.final_decision_at"),
    " AS final_decision_at, w.final_decision_by_id, w.stamp_template_id, w.stamped_artifact_path, w.notes, ",
    moment!("w.created_at"),
    " AS created_at, ",
    moment!("w.updated_at"),
    " AS updated_at FROM oe_file_approval_workflow w WHERE w.id = $1"
);
const STEPS: &str = concat!(
    "SELECT s.id, s.workflow_id, s.sort_order, s.approver_id, s.role_label, s.decision, ",
    moment!("s.decision_at"),
    " AS decision_at, s.decision_note FROM oe_file_approval_step s WHERE s.workflow_id = $1 ORDER BY s.sort_order"
);

pub async fn withdraw(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("workflow_id")?;
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT project_id::text, status FROM oe_file_approval_workflow WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let Some((project, status)) = found else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, format!("Workflow {id} not found")).into());
    };
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if !matches!(status.as_str(), "approved" | "rejected" | "withdrawn") {
        sqlx::query(
            "UPDATE oe_file_approval_workflow SET status = 'withdrawn', final_decision_at = clock_timestamp(), \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(id)
        .execute(change.db())
        .await?;
    }
    let mut workflow: Workflow =
        sqlx::query_as(WORKFLOW).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    workflow.steps = sqlx::query_as(STEPS).bind(id).fetch_all(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&workflow)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
