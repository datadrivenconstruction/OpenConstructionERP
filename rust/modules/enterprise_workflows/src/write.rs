//! Writing approval routes and submitting a record into one. Python keeps no history of this and
//! publishes no event. Who may decide a step is judged by Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{flag, id, list, record, stripped},
    json, new_id,
    permissions::Role,
    projects,
    stored::{Record, failed},
    text,
};
use serde_json::Value;

use crate::generated::{ApprovalRequestResponse, WorkflowResponse, approval_request_response, workflow_response};

const SILENT: (History, Events) =
    (History::Silent("approval routes have no history"), Events::Silent("and publish no event"));
const MAX_STEPS: usize = 32;
const ACTIONS: [&str; 4] = ["approve", "review", "sign_off", "notify"];

pub fn declare(module: Module) -> Module {
    let manage = Access::NoProject {
        permission: Some("enterprise_workflows.manage"),
        reason: "the handler checks the project of the route",
    };
    let submit = Access::NoProject {
        permission: Some("enterprise_workflows.submit"),
        reason: "the handler checks the projects of the route and of the record",
    };
    module
        .write_body("create_workflow", Method::POST, "/api/v1/enterprise-workflows/", manage, State::On, create)
        .write_body(
            "update_workflow",
            Method::PATCH,
            "/api/v1/enterprise-workflows/{workflow_id}",
            manage,
            State::On,
            update,
        )
        .write(
            "delete_workflow",
            Method::DELETE,
            "/api/v1/enterprise-workflows/{workflow_id}",
            manage,
            State::On,
            delete,
        )
        .write_body(
            "submit_approval_request",
            Method::POST,
            "/api/v1/enterprise-workflows/requests/",
            submit,
            State::On,
            submit_request,
        )
}

/// A `dict[str, Any]` whose keys `str_strip_whitespace` leaves as they are.
fn as_sent(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key == text::py_strip(key.trim())))
}

/// The steps as stored, or Python's to refuse.
fn steps(steps: Vec<Record>) -> Result<String, Stop> {
    let odd = Stop::Forward("Python words what is wrong with the steps");
    if steps.len() > MAX_STEPS {
        return Err(odd);
    }
    for step in &steps {
        let action = step.get("action_type").filter(|value| !value.is_null());
        let known_action = action.is_none_or(|value| value.as_str().is_some_and(|name| ACTIONS.contains(&name)));
        let role = step.get("role").filter(|value| json::truthy(value));
        let known_role = role.is_none_or(|value| value.as_str().and_then(Role::parse).is_some());
        if !known_action || !known_role {
            return Err(odd);
        }
    }
    Ok(json::dumps(&Value::Array(steps.into_iter().map(Value::Object).collect())))
}

pub struct NewWorkflow {
    project: Option<String>,
    entity_type: String,
    name: String,
    description: Option<String>,
    steps: Vec<Record>,
    active: bool,
    metadata: Record,
}

impl Input for NewWorkflow {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.optional(),
            entity_type: fields.get("entity_type", stripped(0, 100))?.required()?,
            name: fields.get("name", stripped(0, 255))?.required()?,
            description: fields.get("description", stripped(0, usize::MAX))?.optional(),
            steps: fields.get("steps", list(0, usize::MAX, as_sent))?.or(Vec::new())?,
            active: fields.get("is_active", flag)?.or(true)?,
            metadata: fields.get("metadata", as_sent)?.or(Record::new())?,
        })
    }
}

async fn stored_workflow(change: &mut Change, id: &str) -> Result<WorkflowResponse, Stop> {
    const SQL: &str = concat!("SELECT ", workflow_response!(), "FROM oe_workflows_approval t WHERE t.id = $1");
    sqlx::query_as(SQL).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn create(ctx: Ctx, user: Principal, new: NewWorkflow, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let steps = steps(new.steps.clone())?;
    let workflow = new_id();
    sqlx::query(
        "INSERT INTO oe_workflows_approval (id, created_at, updated_at, project_id, entity_type, name, description, \
         steps, is_active, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6::text::json, $7, $8::text::json FROM clock_timestamp() now",
    )
    .bind(&workflow)
    .bind(&new.project)
    .bind(&new.entity_type)
    .bind(&new.name)
    .bind(&new.description)
    .bind(steps)
    .bind(new.active)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&stored_workflow(&mut change, &workflow).await?)?
        .ordered_as(&new.metadata)?
        .ordered_as(&new.steps)?
        .created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The route of the path, locked, once its project lets the user pass.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<WorkflowResponse, Stop> {
    const SQL: &str =
        concat!("SELECT ", workflow_response!(), "FROM oe_workflows_approval t WHERE t.id = $1 FOR UPDATE");
    let found: Option<WorkflowResponse> =
        sqlx::query_as(SQL).bind(ctx.id("workflow_id")?).fetch_optional(change.db()).await.map_err(failed)?;
    let found = found.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Workflow not found")))?;
    if let Some(project) = &found.project_id {
        projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    }
    Ok(found)
}

pub struct Changes {
    entity_type: Option<String>,
    name: Option<String>,
    description: Option<Option<String>>,
    steps: Option<Vec<Record>>,
    active: Option<bool>,
    metadata: Option<Record>,
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python does not ask who may see the project a route is moved to, so a move stays there.
        if fields.get("project_id", id)?.sent().is_some() {
            return Err(Stop::Forward("a route moved to a project"));
        }
        // A `null` here meets a column that takes none.
        let refused = |sent: bool| if sent { Err(Stop::Forward("a null Python fails on")) } else { Ok(()) };
        let entity_type = fields.get("entity_type", stripped(0, 100))?.sent();
        let name = fields.get("name", stripped(0, 255))?.sent();
        let steps = fields.get("steps", list(0, usize::MAX, as_sent))?.sent();
        let active = fields.get("is_active", flag)?.sent();
        let metadata = fields.get("metadata", as_sent)?.sent();
        refused(entity_type == Some(None) || name == Some(None) || steps == Some(None))?;
        refused(active == Some(None) || metadata == Some(None))?;
        Ok(Self {
            entity_type: entity_type.flatten(),
            name: name.flatten(),
            description: fields.get("description", stripped(0, usize::MAX))?.sent(),
            steps: steps.flatten(),
            active: active.flatten(),
            metadata: metadata.flatten(),
        })
    }
}

async fn update(ctx: Ctx, user: Principal, new: Changes, mut change: Change) -> Result<Written, Stop> {
    let found = locked(&ctx, &user, &mut change).await?;
    // Every field that is sent is written, as `apply_update` does.
    let mut update = Update::new("oe_workflows_approval");
    let mut written = Vec::new();
    if let Some(entity_type) = new.entity_type {
        update.put("entity_type", entity_type, "");
    }
    if let Some(name) = new.name {
        update.put("name", name, "");
    }
    if let Some(description) = new.description {
        update.put("description", description, "");
    }
    if let Some(sent) = new.steps {
        let text = steps(sent)?;
        written.push(("steps", Some(text.clone()), "::text::json"));
        update.put("steps", text, "::text::json");
    }
    if let Some(active) = new.active {
        update.put("is_active", active, "");
    }
    if let Some(sent) = new.metadata {
        let mut merged = found.metadata.0;
        merged.extend(sent);
        let text = json::dumps(&Value::Object(merged));
        written.push(("metadata", Some(text.clone()), "::text::json"));
        update.put("metadata", text, "::text::json");
    }
    update.run(&found.id.0, change.db()).await?;
    let reply = Reply::json(&stored_workflow(&mut change, &found.id.0).await?)?.ordered_as_sent(&written)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let found = locked(&ctx, &user, &mut change).await?;
    // The requests go with it by their foreign key.
    sqlx::query("DELETE FROM oe_workflows_approval WHERE id = $1").bind(&found.id.0).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub struct Submitted {
    workflow: String,
    entity_type: String,
    entity_id: String,
    metadata: Record,
}

impl Input for Submitted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            workflow: fields.get("workflow_id", id)?.required()?,
            entity_type: fields.get("entity_type", stripped(0, 100))?.required()?,
            entity_id: fields.get("entity_id", stripped(0, 36))?.required()?,
            metadata: fields.get("metadata", as_sent)?.or(Record::new())?,
        })
    }
}

/// `APPROVABLE_ENTITIES` of `entities.py`: the query for the project of a record.
fn project_of(entity_type: &str) -> Option<&'static str> {
    macro_rules! own {
        ($table:literal) => {
            concat!("SELECT project_id FROM ", $table, " WHERE id = $1")
        };
    }
    Some(match entity_type {
        "boq" => own!("oe_boq_boq"),
        "boq_position" => {
            "SELECT b.project_id FROM oe_boq_boq b JOIN oe_boq_position p ON p.boq_id = b.id WHERE p.id = $1"
        }
        "invoice" => own!("oe_finance_invoice"),
        "change_order" => own!("oe_changeorders_order"),
        "purchase_order" => own!("oe_procurement_po"),
        "material_requisition" => own!("oe_procurement_requisition"),
        "contract" => own!("oe_contracts_contract"),
        "submittal" => own!("oe_submittals_submittal"),
        "rfi" => own!("oe_rfi_rfi"),
        "ncr" => own!("oe_ncr_ncr"),
        "document" => own!("oe_documents_document"),
        "task" => own!("oe_tasks_task"),
        _ => return None,
    })
}

async fn submit_request(ctx: Ctx, user: Principal, new: Submitted, mut change: Change) -> Result<Written, Stop> {
    const ROUTE: &str = "SELECT project_id, entity_type FROM oe_workflows_approval WHERE id = $1 FOR SHARE";
    let route: Option<(Option<String>, String)> =
        sqlx::query_as(ROUTE).bind(&new.workflow).fetch_optional(change.db()).await?;
    let missing = |what: &'static str| Stop::from(Refusal::new(StatusCode::NOT_FOUND, what));
    let (project, kind) = route.ok_or_else(|| missing("Workflow not found"))?;
    if let Some(project) = &project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let sql = project_of(&new.entity_type).filter(|_| kind == new.entity_type);
    let sql = sql.ok_or(Stop::Forward("Python words this refusal of the record type"))?;
    if !text::is_id(&new.entity_id) {
        return Err(Stop::Forward("a record id that may be none"));
    }
    let owner: Option<Option<String>> =
        sqlx::query_scalar(sql).bind(new.entity_id.to_lowercase()).fetch_optional(change.db()).await?;
    let owner = owner.flatten().ok_or_else(|| missing("Record not found"))?;
    match &project {
        Some(project) if *project != owner => return Err(missing("Record not found")),
        Some(_) => {}
        None => match projects::check(&ctx.pool, &owner, &user, Rule::Shared).await {
            Err(Stop::Refuse(_)) => return Err(missing("Record not found")),
            other => other?,
        },
    }
    let request = new_id();
    sqlx::query(
        "INSERT INTO oe_workflows_request (id, created_at, updated_at, workflow_id, entity_type, entity_id, \
         current_step, status, requested_by, metadata) \
         SELECT $1, now, now, $2, $3, $4, 1, 'pending', $5, $6::text::json FROM clock_timestamp() now",
    )
    .bind(&request)
    .bind(&new.workflow)
    .bind(&new.entity_type)
    .bind(&new.entity_id)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    const SQL: &str = concat!("SELECT ", approval_request_response!(), "FROM oe_workflows_request t WHERE t.id = $1");
    let stored: ApprovalRequestResponse =
        sqlx::query_as(SQL).bind(&request).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&stored)?.ordered_as(&new.metadata)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
