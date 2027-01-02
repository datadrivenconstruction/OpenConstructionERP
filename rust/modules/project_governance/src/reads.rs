//! What the screens of a project read: its model, areas, gates and documents.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    governance::Label,
    stored::{Id, Record},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::common::{self, Area, CHANGE_ROUTE, Catalogue, Document, FROZEN, Model, NO_LABEL, Rights, label, not_found};

#[derive(Serialize)]
struct PhaseOut {
    code: String,
    order: i64,
    spine_key: String,
    name: Label,
}

#[derive(Serialize)]
pub struct ModelOut {
    id: Id,
    project_id: Id,
    catalogue_source: String,
    catalogue_id: String,
    catalogue_version: i32,
    current_phase: Option<String>,
    four_eyes: bool,
    decision_route_id: Option<Id>,
    change_route_id: Option<Id>,
    stopped: bool,
    stopped_at: Option<String>,
    phases: Vec<PhaseOut>,
    can: Value,
}

/// `_model_out`
pub fn model_out(ctx: &Ctx, model: Model, manage: bool) -> Result<ModelOut, Stop> {
    let catalogue = common::catalogue(ctx, &model)?;
    let phases = catalogue
        .phases
        .iter()
        .map(|phase| {
            let spine_key = phase.spine_keys.first().cloned().ok_or(Stop::Forward("a phase outside the spine"))?;
            let name = label(phase.name_key.as_ref(), phase.labels.as_ref());
            Ok(PhaseOut { code: phase.code.clone(), order: phase.order, spine_key, name })
        })
        .collect::<Result<_, Stop>>()?;
    Ok(ModelOut {
        id: model.id,
        project_id: model.project_id,
        catalogue_source: model.catalogue_source,
        catalogue_id: model.catalogue_id,
        catalogue_version: model.catalogue_version,
        current_phase: model.current_phase,
        four_eyes: model.four_eyes,
        decision_route_id: model.decision_route_id,
        change_route_id: model.change_route_id,
        stopped: model.stopped,
        stopped_at: model.stopped_at,
        phases,
        can: json!({"manage": manage}),
    })
}

pub async fn get_model(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let manage = ctx.holds(&user, "governance.manage")?;
    let Some(model) = common::model(&mut db, ctx.project()?, false).await? else {
        let can = json!({"manage": manage});
        return Err(common::refuse_with(&ctx, http::StatusCode::NOT_FOUND, "model_missing", &[("can", can)]));
    };
    Reply::json(&model_out(&ctx, model, manage)?)
}

#[derive(Serialize)]
pub struct AreaType {
    code: String,
    name: Label,
    required_at_gates: Vec<String>,
    tracked: bool,
}

#[derive(Serialize)]
pub struct AreaOut {
    #[serde(flatten)]
    pub area: Area,
    pub name: Label,
    pub document_types: Vec<AreaType>,
    pub can: Record,
}

impl AreaOut {
    pub fn named(area: Area, catalogue: Option<&Catalogue>) -> Self {
        let name = catalogue.map_or(NO_LABEL, |catalogue| catalogue.area_label(&area.code));
        Self { area, name, document_types: Vec::new(), can: Record::new() }
    }
}

/// `_add_document_refusal`
pub fn add_document_refusal(area: &Area, rights: &Rights) -> Option<&'static str> {
    if area.retired {
        Some("area_retired")
    } else if !rights.manage && !area.held_by(&rights.user) {
        Some("not_area_owner")
    } else {
        None
    }
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

pub fn page<T: Serialize>(items: Vec<T>) -> Outcome {
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}

pub async fn list_areas(ctx: Ctx, user: Principal) -> Outcome {
    let retired = ask::flag(&ctx, "include_retired")?.unwrap_or(false);
    let rights = Rights::of(&ctx, &user)?;
    let mut db = ctx.pool.acquire().await?;
    let project = ctx.project()?;
    let rows = common::areas(&mut db, project, retired).await?;
    let catalogue = common::of_project(&ctx, &mut db).await?;
    let documents = common::documents(&mut db, project).await?;
    let items = rows
        .into_iter()
        .map(|area| {
            let reason = if rights.edit { add_document_refusal(&area, &rights) } else { Some("missing_permission") };
            let can = json!({"add_document": reason.is_none(), "add_document_reason": reason});
            let types = catalogue.iter().flat_map(|catalogue| &catalogue.document_types);
            let document_types = types
                .filter(|kind| kind.area == area.code)
                .map(|kind| AreaType {
                    code: kind.code.clone(),
                    name: label(kind.name_key.as_ref(), kind.labels.as_ref()),
                    required_at_gates: kind.required_at_gates.clone(),
                    tracked: documents.iter().any(|doc| doc.area_id.0 == area.id.0 && doc.doc_type == kind.code),
                })
                .collect();
            let mut out = AreaOut::named(area, catalogue.as_deref());
            out.document_types = document_types;
            out.can = can.as_object().cloned().unwrap_or_default();
            out
        })
        .collect();
    page(items)
}

pub async fn list_gates(ctx: Ctx, _: Principal) -> Outcome {
    let historic = ask::flag(&ctx, "include_historic")?.unwrap_or(false);
    let mut db = ctx.pool.acquire().await?;
    let rows = common::gates(&mut db, ctx.project()?, historic).await?;
    let catalogue = common::of_project(&ctx, &mut db).await?;
    page(common::gates_out(&mut db, rows, catalogue.as_deref()).await?)
}

#[derive(Serialize)]
pub struct DocumentOut {
    id: Id,
    area_id: Id,
    doc_type: String,
    required_at_gates: Vec<String>,
    status: String,
    container_id: Option<Id>,
    bound_revision_id: Option<Id>,
    bound_content_hash: Option<String>,
    approved_gate_id: Option<Id>,
    read_only: bool,
    name: Label,
    can: Record,
}

impl DocumentOut {
    pub fn named(doc: Document, catalogue: Option<&Catalogue>) -> Self {
        Self {
            name: catalogue.map_or(NO_LABEL, |catalogue| catalogue.document_label(&doc.doc_type)),
            id: doc.id,
            area_id: doc.area_id,
            doc_type: doc.doc_type,
            required_at_gates: doc.required_at_gates.0,
            status: doc.status,
            container_id: doc.container_id,
            bound_revision_id: doc.bound_revision_id,
            bound_content_hash: doc.bound_content_hash,
            approved_gate_id: doc.approved_gate_id,
            read_only: doc.read_only,
            can: Record::new(),
        }
    }
}

/// `_document_refusal` of `attach`, `submit` or `return`.
pub fn document_refusal(doc: &Document, area: &Area, rights: &Rights, action: &str) -> Option<&'static str> {
    if !rights.manage && !area.held_by(&rights.user) {
        return Some("not_area_owner");
    }
    if doc.read_only {
        return Some("document_read_only");
    }
    if FROZEN.contains(&doc.status.as_str()) {
        return Some("binding_requires_change_request");
    }
    let allowed = match action {
        "submit" => doc.status == "draft",
        "return" => doc.status == "in_review",
        _ => true,
    };
    (!allowed).then_some("invalid_transition")
}

/// `_change_request_refusal`
pub fn change_refusal(
    model: &Model,
    doc: &Document,
    area: Option<&Area>,
    rights: &Rights,
    has_open: bool,
    has_route: bool,
) -> Option<&'static str> {
    if !rights.manage && area.is_some_and(|area| !area.held_by(&rights.user)) {
        Some("not_area_owner")
    } else if model.stopped {
        Some("project_stopped")
    } else if doc.read_only {
        Some("document_read_only")
    } else if doc.status != "binding" {
        Some("document_not_binding")
    } else if has_open {
        Some("change_request_not_open")
    } else if !has_route {
        Some("no_change_route")
    } else {
        None
    }
}

/// The documents that have a change asked for which nobody has decided.
pub async fn open_requests(db: &mut PgConnection, project: &str) -> Result<Vec<String>, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT document_id FROM oe_governance_change_request WHERE project_id = $1 AND status = 'submitted'",
    )
    .bind(project)
    .fetch_all(db)
    .await?)
}

pub async fn list_documents(ctx: Ctx, user: Principal) -> Outcome {
    let rights = Rights::of(&ctx, &user)?;
    let mut db = ctx.pool.acquire().await?;
    let project = ctx.project()?;
    let rows = common::documents(&mut db, project).await?;
    let catalogue = common::of_project(&ctx, &mut db).await?;
    let areas = common::areas(&mut db, project, true).await?;
    let model = common::model(&mut db, project, false).await?;
    let open = open_requests(&mut db, project).await?;
    let has_route = match &model {
        Some(model) => common::pinned_route(&mut db, model, CHANGE_ROUTE).await?.is_some(),
        None => false,
    };
    let items = rows
        .into_iter()
        .map(|doc| {
            let area = areas.iter().find(|area| area.id.0 == doc.area_id.0);
            let mut can = Record::new();
            let mut say = |name: &str, code: Option<&str>| {
                can.insert(name.to_owned(), code.is_none().into());
                can.insert(format!("{name}_reason"), json!(code));
            };
            let change = match &model {
                _ if !rights.edit => Some("missing_permission"),
                None => Some("model_missing"),
                Some(model) => change_refusal(model, &doc, area, &rights, open.contains(&doc.id.0), has_route),
            };
            say("change_request", change);
            for action in ["attach", "submit", "return"] {
                let code = match area {
                    _ if !rights.edit => Some("missing_permission"),
                    None => Some("area_not_found"),
                    Some(area) => document_refusal(&doc, area, &rights, action).or_else(|| {
                        (action == "submit" && doc.container_id.is_none()).then_some("no_pending_revision")
                    }),
                };
                say(action, code);
            }
            let mut out = DocumentOut::named(doc, catalogue.as_deref());
            out.can = can;
            out
        })
        .collect();
    page(items)
}

/// The refusal of a reason code of a document or a change request.
pub fn refused(ctx: &Ctx, code: &str) -> Stop {
    match code {
        "not_area_owner" => common::forbidden(ctx, code),
        "no_change_route" => common::unfit(ctx, code),
        "model_missing" => not_found(ctx, code),
        _ => common::conflict(ctx, code),
    }
}
