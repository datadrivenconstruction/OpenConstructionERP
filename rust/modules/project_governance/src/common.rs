//! What the routes of one project share: the errors of the module, its rows and the pinned model.

use std::sync::Arc;

use http::StatusCode;
use oe_core::{
    Activity, Ctx, Entry, Event, Principal, Refusal, Stop,
    catalogues::{self, Named, Pin},
    governance::Label,
    moment,
    stored::{Id, Record, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

pub const MODULE: &str = "project_governance";
pub const GATE_ROUTE: &str = "phase_gate";
pub const CHANGE_ROUTE: &str = "frame_change";
const NAMED: Named = Named { module: MODULE, prefix: "governance.errors" };
pub const UNDECIDED: [&str; 4] = ["not_started", "in_preparation", "in_review", "on_hold"];
pub const FROZEN: [&str; 3] = ["approved_at_gate", "binding", "superseded"];

/// `GovernanceError` as the router answers it, with `extra` fields of the detail.
pub fn refuse_with(ctx: &Ctx, status: StatusCode, code: &str, extra: &[(&str, Value)]) -> Stop {
    let key = format!("{}.{code}", NAMED.prefix);
    let said = ctx.texts(&format!("modules/{MODULE}/messages")).and_then(|texts| texts.say(&key, &[]));
    match said {
        Ok(message) => {
            let mut detail = Map::new();
            detail.insert("code".into(), code.into());
            detail.insert("message_key".into(), key.into());
            detail.insert("message".into(), json!(message));
            detail.extend(extra.iter().map(|(name, value)| ((*name).to_owned(), value.clone())));
            Refusal::new(status, Value::Object(detail)).into()
        }
        Err(stop) => stop,
    }
}

pub fn not_found(ctx: &Ctx, code: &str) -> Stop {
    refuse_with(ctx, StatusCode::NOT_FOUND, code, &[])
}

pub fn conflict(ctx: &Ctx, code: &str) -> Stop {
    refuse_with(ctx, StatusCode::CONFLICT, code, &[])
}

pub fn forbidden(ctx: &Ctx, code: &str) -> Stop {
    refuse_with(ctx, StatusCode::FORBIDDEN, code, &[])
}

pub fn unfit(ctx: &Ctx, code: &str) -> Stop {
    refuse_with(ctx, StatusCode::UNPROCESSABLE_ENTITY, code, &[])
}

// ── the phase model ──

#[derive(Deserialize)]
pub struct Phase {
    pub code: String,
    pub order: i64,
    pub spine_keys: Vec<String>,
    pub name_key: Option<String>,
    pub labels: Option<Record>,
}

#[derive(Deserialize)]
pub struct Titled {
    pub code: String,
    pub name_key: Option<String>,
    pub labels: Option<Record>,
}

#[derive(Deserialize)]
pub struct DocumentType {
    pub code: String,
    pub area: String,
    pub name_key: Option<String>,
    pub labels: Option<Record>,
    #[serde(default)]
    pub required_at_gates: Vec<String>,
}

#[derive(Deserialize)]
pub struct Criterion {
    pub code: String,
    pub gate: String,
    pub area: String,
}

#[derive(Deserialize)]
pub struct Catalogue {
    pub phases: Vec<Phase>,
    pub gates: Vec<Titled>,
    pub areas: Vec<Titled>,
    pub document_types: Vec<DocumentType>,
    #[serde(default)]
    pub readiness_criteria: Vec<Criterion>,
}

/// `label_of`
pub fn label(name_key: Option<&String>, labels: Option<&Record>) -> Label {
    Label {
        key: name_key.filter(|key| !key.is_empty()).cloned(),
        text: labels.filter(|labels| !labels.is_empty()).cloned(),
    }
}

pub const NO_LABEL: Label = Label { key: None, text: None };

impl Catalogue {
    pub fn area_label(&self, code: &str) -> Label {
        let found = self.areas.iter().find(|item| item.code == code);
        found.map_or(NO_LABEL, |item| label(item.name_key.as_ref(), item.labels.as_ref()))
    }

    pub fn gate_label(&self, code: &str) -> Label {
        let found = self.gates.iter().find(|item| item.code == code);
        found.map_or(NO_LABEL, |item| label(item.name_key.as_ref(), item.labels.as_ref()))
    }

    pub fn document_label(&self, code: &str) -> Label {
        let found = self.document_types.iter().find(|item| item.code == code);
        found.map_or(NO_LABEL, |item| label(item.name_key.as_ref(), item.labels.as_ref()))
    }
}

// ── rows ──

#[derive(FromRow, Clone)]
pub struct Model {
    pub id: Id,
    pub project_id: Id,
    pub catalogue_source: String,
    pub catalogue_id: String,
    pub catalogue_version: i32,
    pub current_phase: Option<String>,
    pub four_eyes: bool,
    pub decision_route_id: Option<Id>,
    pub change_route_id: Option<Id>,
    pub stopped: bool,
    pub stopped_at: Option<String>,
}

const MODEL: &str = concat!(
    "SELECT id, project_id, catalogue_source, catalogue_id, catalogue_version, current_phase, four_eyes, \
     decision_route_id, change_route_id, stopped, ",
    moment!("stopped_at"),
    " AS stopped_at FROM oe_governance_model WHERE project_id = $1"
);

pub async fn model(db: &mut PgConnection, project: &str, lock: bool) -> Result<Option<Model>, Stop> {
    let sql = format!("{MODEL}{}", if lock { " FOR UPDATE" } else { "" });
    sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).fetch_optional(db).await.map_err(failed)
}

pub async fn require_model(ctx: &Ctx, db: &mut PgConnection, lock: bool) -> Result<Model, Stop> {
    model(db, ctx.project()?, lock).await?.ok_or_else(|| not_found(ctx, "model_missing"))
}

/// `catalogue_for`: only a model that comes with the code is read here.
pub fn catalogue(ctx: &Ctx, model: &Model) -> Result<Arc<Catalogue>, Stop> {
    let pin = Pin {
        catalogue_source: model.catalogue_source.clone(),
        catalogue_id: model.catalogue_id.clone(),
        catalogue_version: model.catalogue_version,
    };
    catalogues::pinned(ctx, "phase_model", &pin, NAMED)?;
    ctx.registry(format!("tables/catalogues/phase_model/{}.json", model.catalogue_id))
}

/// The catalogue of the project, or none before a model is set.
pub async fn of_project(ctx: &Ctx, db: &mut PgConnection) -> Result<Option<Arc<Catalogue>>, Stop> {
    model(db, ctx.project()?, false).await?.map(|model| catalogue(ctx, &model)).transpose()
}

#[derive(Serialize, FromRow, Clone)]
pub struct Area {
    pub id: Id,
    pub code: String,
    pub name_override: String,
    pub sort_order: i32,
    pub owner_user_id: Option<Id>,
    pub deputy_user_id: Option<Id>,
    pub applicable: bool,
    pub na_rationale: String,
    pub retired: bool,
}

impl Area {
    pub fn held_by(&self, user: &str) -> bool {
        [&self.owner_user_id, &self.deputy_user_id].iter().any(|id| id.as_ref().is_some_and(|id| id.0 == user))
    }
}

const AREA: &str = "SELECT id, code, name_override, sort_order, owner_user_id, deputy_user_id, applicable, \
     na_rationale, retired FROM oe_governance_area WHERE project_id = $1";

pub async fn areas(db: &mut PgConnection, project: &str, retired: bool) -> Result<Vec<Area>, Stop> {
    let only = if retired { "" } else { " AND NOT retired" };
    let sql = format!("{AREA}{only} ORDER BY sort_order, code");
    sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).fetch_all(db).await.map_err(failed)
}

pub async fn area(db: &mut PgConnection, project: &str, id: &str, lock: bool) -> Result<Option<Area>, Stop> {
    let sql = format!("{AREA} AND id = $2{}", if lock { " FOR UPDATE" } else { "" });
    sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).bind(id).fetch_optional(db).await.map_err(failed)
}

#[derive(FromRow, Clone)]
pub struct Gate {
    pub id: Id,
    pub code: String,
    pub catalogue_id: String,
    pub from_phase: String,
    pub to_phase: String,
    pub sort_order: i32,
    pub status: String,
    pub attempt_no: i32,
    pub target_date: String,
    pub schedule_activity_id: Option<Id>,
    pub approval_instance_id: Option<Id>,
    pub hold_resume_date: String,
    pub last_outcome: String,
    pub historic: bool,
    pub version: i32,
}

const GATE: &str = "SELECT id, code, catalogue_id, from_phase, to_phase, sort_order, status, attempt_no, target_date, \
     schedule_activity_id, approval_instance_id, hold_resume_date, last_outcome, historic, version \
     FROM oe_governance_gate WHERE project_id = $1";

pub async fn gates(db: &mut PgConnection, project: &str, historic: bool) -> Result<Vec<Gate>, Stop> {
    let only = if historic { "" } else { " AND NOT historic" };
    let sql = format!("{GATE}{only} ORDER BY historic, sort_order");
    sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).fetch_all(db).await.map_err(failed)
}

pub async fn gate(ctx: &Ctx, db: &mut PgConnection, id: &str, lock: bool) -> Result<Gate, Stop> {
    let sql = format!("{GATE} AND id = $2{}", if lock { " FOR UPDATE" } else { "" });
    let found = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(ctx.project()?)
        .bind(id)
        .fetch_optional(db)
        .await
        .map_err(failed)?;
    found.ok_or_else(|| not_found(ctx, "gate_not_found"))
}

#[derive(Serialize)]
pub struct GateOut {
    id: Id,
    pub code: String,
    catalogue_id: String,
    from_phase: String,
    to_phase: String,
    pub sort_order: i32,
    pub status: String,
    attempt_no: i32,
    pub target_date: String,
    schedule_activity_id: Option<Id>,
    approval_instance_id: Option<Id>,
    hold_resume_date: String,
    last_outcome: String,
    pub historic: bool,
    version: i32,
    name: Label,
}

/// `_gates_out`: a linked gate shows the day the schedule has for it.
pub async fn gates_out(
    db: &mut PgConnection,
    rows: Vec<Gate>,
    catalogue: Option<&Catalogue>,
) -> Result<Vec<GateOut>, Stop> {
    let mut out = Vec::new();
    for row in rows {
        let target_date = match &row.schedule_activity_id {
            Some(activity) => {
                let day: Option<String> = sqlx::query_scalar(
                    "SELECT left(COALESCE(NULLIF(end_date, ''), start_date, ''), 10) FROM oe_schedule_activity \
                      WHERE id = $1",
                )
                .bind(&activity.0)
                .fetch_optional(&mut *db)
                .await
                .map_err(failed)?;
                day.unwrap_or_default()
            }
            None => row.target_date,
        };
        out.push(GateOut {
            name: catalogue.map_or(NO_LABEL, |catalogue| catalogue.gate_label(&row.code)),
            target_date,
            id: row.id,
            code: row.code,
            catalogue_id: row.catalogue_id,
            from_phase: row.from_phase,
            to_phase: row.to_phase,
            sort_order: row.sort_order,
            status: row.status,
            attempt_no: row.attempt_no,
            schedule_activity_id: row.schedule_activity_id,
            approval_instance_id: row.approval_instance_id,
            hold_resume_date: row.hold_resume_date,
            last_outcome: row.last_outcome,
            historic: row.historic,
            version: row.version,
        });
    }
    Ok(out)
}

#[derive(FromRow, Clone)]
pub struct Document {
    pub id: Id,
    pub area_id: Id,
    pub doc_type: String,
    pub required_at_gates: Stored<Vec<String>>,
    pub status: String,
    pub container_id: Option<Id>,
    pub bound_revision_id: Option<Id>,
    pub bound_content_hash: Option<String>,
    pub approved_gate_id: Option<Id>,
    pub read_only: bool,
}

const DOCUMENT: &str = "SELECT id, area_id, doc_type, required_at_gates::text AS required_at_gates, status, \
     container_id, bound_revision_id, bound_content_hash, approved_gate_id, read_only \
     FROM oe_governance_document WHERE project_id = $1";

pub async fn documents(db: &mut PgConnection, project: &str) -> Result<Vec<Document>, Stop> {
    let sql = format!("{DOCUMENT} ORDER BY doc_type");
    sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).fetch_all(db).await.map_err(failed)
}

pub async fn document(ctx: &Ctx, db: &mut PgConnection, id: &str) -> Result<Document, Stop> {
    let sql = format!("{DOCUMENT} AND id = $2 FOR UPDATE");
    let found = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(ctx.project()?)
        .bind(id)
        .fetch_optional(db)
        .await
        .map_err(failed)?;
    found.ok_or_else(|| not_found(ctx, "document_not_found"))
}

/// The revision a container holds now.
pub async fn current_revision(db: &mut PgConnection, container: Option<&Id>) -> Result<Option<String>, Stop> {
    let Some(container) = container else { return Ok(None) };
    let found: Option<Option<String>> =
        sqlx::query_scalar("SELECT current_revision_id FROM oe_cde_container WHERE id = $1")
            .bind(&container.0)
            .fetch_optional(db)
            .await
            .map_err(failed)?;
    Ok(found.flatten())
}

/// `_pinnable_route`: an active route of this project for records of `kind`.
pub async fn pinnable(db: &mut PgConnection, project: &str, kind: &str, route: &str) -> Result<bool, Stop> {
    sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_approval_routes_route \
          WHERE id = $1 AND is_active AND target_kind = $2 AND project_id = $3)",
    )
    .bind(route)
    .bind(kind)
    .bind(project)
    .fetch_one(db)
    .await
    .map_err(failed)
}

/// `_resolve_route`
pub async fn pinned_route(db: &mut PgConnection, model: &Model, kind: &str) -> Result<Option<String>, Stop> {
    let pinned = if kind == GATE_ROUTE { &model.decision_route_id } else { &model.change_route_id };
    let Some(route) = pinned else { return Ok(None) };
    Ok(pinnable(db, &model.project_id.0, kind, &route.0).await?.then(|| route.0.clone()))
}

/// `_route_entitled`. Who the final step of a route names is the approval engine's to say, with its
/// delegations, so a route with steps goes to Python.
pub async fn route_entitled(db: &mut PgConnection, model: &Model) -> Result<bool, Stop> {
    let Some(route) = pinned_route(db, model, GATE_ROUTE).await? else { return Ok(false) };
    let steps: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_approval_routes_step WHERE route_id = $1)")
        .bind(route)
        .fetch_one(db)
        .await
        .map_err(failed)?;
    if steps { Err(Stop::Forward("the approval engine says who may decide")) } else { Ok(false) }
}

/// `user_can_access_project`
pub async fn can_open(db: &mut PgConnection, project: &str, user: &str) -> Result<bool, Stop> {
    let found: Option<(bool, Option<String>)> = sqlx::query_as(
        "SELECT p.owner_id = $2 \
           OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                       WHERE t.project_id = p.id AND m.user_id = $2) \
           OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = $2 \
                       AND c.legal_entity_id = COALESCE(p.legal_entity_id, \
                           (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1))), \
           (SELECT role FROM oe_users_user WHERE id = $2) \
          FROM oe_projects_project p WHERE p.id = $1",
    )
    .bind(project)
    .bind(user)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    Ok(found.is_some_and(|(near, role)| near || role.is_some_and(|role| oe_core::permissions::meets(&role, "admin"))))
}

// ── history and events ──

/// One `_audit` of the service.
pub fn audit(kind: &'static str, id: &str, action: &'static str, metadata: Value) -> Entry {
    let metadata = match metadata {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    Entry::of(Activity { entity_type: kind, entity_id: id.to_owned(), action, module: Some(MODULE), metadata })
}

pub fn between(entry: Entry, from: &str, to: &str) -> Entry {
    Entry { from: Some(from.to_owned()), to: Some(to.to_owned()), ..entry }
}

/// The row a state machine writes. `kind` is its name.
#[allow(clippy::too_many_arguments)]
pub fn moved(
    kind: &'static str,
    id: &str,
    (from, to): (&str, &str),
    description: &str,
    project: &str,
    reason: Option<&str>,
    extra: &[(&str, Value)],
) -> Entry {
    let mut metadata = Map::new();
    metadata.insert("transition_description".into(), description.into());
    metadata.insert("project_id".into(), project.into());
    metadata.extend(extra.iter().map(|(name, value)| ((*name).to_owned(), value.clone())));
    let row =
        Activity { entity_type: kind, entity_id: id.to_owned(), action: "status_changed", module: None, metadata };
    Entry { reason: reason.map(str::to_owned), ..between(Entry::of(row), from, to) }
}

pub fn event(name: &'static str, object: String, data: Value) -> Event {
    Event { name, source_module: MODULE, object, data }
}

/// Whether the caller holds a permission, for the parts of an answer that say what they may do.
pub struct Rights {
    pub user: String,
    pub edit: bool,
    pub decide: bool,
    pub manage: bool,
}

impl Rights {
    pub fn of(ctx: &Ctx, user: &Principal) -> Result<Self, Stop> {
        Ok(Self {
            user: user.id.clone(),
            edit: ctx.holds(user, "governance.edit")?,
            decide: ctx.holds(user, "governance.decide")?,
            manage: ctx.holds(user, "governance.manage")?,
        })
    }
}
