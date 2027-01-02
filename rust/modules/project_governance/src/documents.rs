//! The writes on a frame document: adding it, attaching a container, sending it for the gate and back,
//! and asking for a change of a binding one.

use oe_core::{
    Change, Ctx, Entry, Events, Fields, History, Input, Principal, Reply, Stop, Written, approval,
    body::{id, text},
    json::dumps,
    new_id,
    stored::failed,
    write::Update,
};
use serde_json::{Value, json};

use crate::{
    common::{self, Area, CHANGE_ROUTE, Document, Rights, audit, between, event, moved, not_found, unfit},
    generated::{ChangeRequestOut, change_request_out},
    reads::{DocumentOut, add_document_refusal, change_refusal, document_refusal, open_requests, refused},
};

const NOT_PUBLISHED: &str = "Python publishes no event";

async fn reply(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let doc = common::document(ctx, change.db(), id).await?;
    let catalogue = common::of_project(ctx, change.db()).await?;
    Reply::json(&DocumentOut::named(doc, catalogue.as_deref()))
}

pub struct NewDocument {
    area: String,
    doc_type: String,
}

impl Input for NewDocument {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            area: fields.get("area_id", id)?.required()?,
            doc_type: fields.get("doc_type", text(1, 64))?.required()?,
        })
    }
}

pub async fn create_document(
    ctx: Ctx,
    user: Principal,
    sent: NewDocument,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let rights = Rights::of(&ctx, &user)?;
    let model = common::require_model(&ctx, change.db(), false).await?;
    // Locked, so that two requests do not add the same type.
    let area = common::area(change.db(), &project, &sent.area, true).await?;
    let area = area.ok_or_else(|| not_found(&ctx, "area_not_found"))?;
    if let Some(code) = add_document_refusal(&area, &rights) {
        return Err(refused(&ctx, code));
    }
    let catalogue = common::catalogue(&ctx, &model)?;
    let known = catalogue.document_types.iter().rfind(|kind| kind.area == area.code && kind.code == sent.doc_type);
    let known = known.ok_or_else(|| unfit(&ctx, "unknown_document_type"))?;
    let exists = common::documents(change.db(), &project)
        .await?
        .iter()
        .any(|doc| doc.area_id.0 == area.id.0 && doc.doc_type == sent.doc_type);
    if exists {
        return Err(common::conflict(&ctx, "document_exists"));
    }
    let new = new_id();
    sqlx::query(
        "INSERT INTO oe_governance_document (id, created_at, updated_at, project_id, area_id, doc_type, \
         required_at_gates, status, read_only) \
         SELECT $1, t, t, $2, $3, $4, $5::text::json, 'draft', false FROM clock_timestamp() t",
    )
    .bind(&new)
    .bind(&project)
    .bind(&area.id.0)
    .bind(&sent.doc_type)
    .bind(dumps(&json!(known.required_at_gates)))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row = audit("governance_document", &new, "created", json!({}));
    let reply = reply(&ctx, &mut change, &new).await?.created();
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

/// `_document_for_edit`: the document of the path, locked, that the caller may do this with.
async fn for_edit(ctx: &Ctx, user: &Principal, change: &mut Change, action: &str) -> Result<(Document, Area), Stop> {
    let rights = Rights::of(ctx, user)?;
    let doc = common::document(ctx, change.db(), ctx.id("document_id")?).await?;
    let area = common::area(change.db(), ctx.project()?, &doc.area_id.0, false).await?;
    let area = area.ok_or(Stop::Forward("a document without its area"))?;
    match document_refusal(&doc, &area, &rights, action) {
        Some(code) => Err(refused(ctx, code)),
        None => Ok((doc, area)),
    }
}

pub struct Attach {
    container: String,
}

impl Input for Attach {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { container: fields.get("container_id", id)?.required()? })
    }
}

pub async fn attach_document(ctx: Ctx, user: Principal, sent: Attach, mut change: Change) -> Result<Written, Stop> {
    let (doc, _) = for_edit(&ctx, &user, &mut change, "attach").await?;
    let ours: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_cde_container WHERE id = $1 AND project_id = $2)")
            .bind(&sent.container)
            .bind(ctx.project()?)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if !ours {
        return Err(unfit(&ctx, "container_not_in_project"));
    }
    let before = doc.container_id.as_ref().map(|id| id.0.clone());
    let mut update = Update::new("oe_governance_document");
    update.set("container_id", &before, Some(sent.container.clone()));
    update.run(&doc.id.0, change.db()).await?;
    let row = Entry {
        before: Some(json!({"container_id": before})),
        after: Some(json!({"container_id": sent.container})),
        ..audit("governance_document", &doc.id.0, "container_attached", json!({}))
    };
    let reply = reply(&ctx, &mut change, &doc.id.0).await?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

async fn turn(change: &mut Change, doc: &Document, status: &str) -> Result<(), Stop> {
    let mut update = Update::new("oe_governance_document");
    update.put("status", status.to_owned(), "");
    update.run(&doc.id.0, change.db()).await?;
    Ok(())
}

pub async fn submit_document(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let (doc, _) = for_edit(&ctx, &user, &mut change, "submit").await?;
    if common::current_revision(change.db(), doc.container_id.as_ref()).await?.is_none() {
        return Err(unfit(&ctx, "no_pending_revision"));
    }
    let row = moved(
        "governance_frame_document",
        &doc.id.0,
        ("draft", "in_review"),
        "submitted for the gate",
        &project,
        None,
        &[],
    );
    turn(&mut change, &doc, "in_review").await?;
    let changed = event(
        "project_governance.frame_document.state_changed",
        format!("governance_document:{}", doc.id.0),
        json!({"project_id": project, "document_id": doc.id.0, "status": "in_review"}),
    );
    let reply = reply(&ctx, &mut change, &doc.id.0).await?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Send(vec![changed])))
}

pub async fn return_document(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let (doc, _) = for_edit(&ctx, &user, &mut change, "return").await?;
    let row =
        moved("governance_frame_document", &doc.id.0, ("in_review", "draft"), "returned to draft", &project, None, &[]);
    turn(&mut change, &doc, "draft").await?;
    let reply = reply(&ctx, &mut change, &doc.id.0).await?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub struct ChangeAsked {
    reason: String,
    impact: String,
    revision: Option<String>,
}

impl Input for ChangeAsked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            reason: fields.get("reason", text(0, 8000))?.required()?,
            impact: fields.get("impact", text(0, 8000))?.or(String::new())?,
            revision: fields.get("proposed_revision_id", id)?.optional(),
        })
    }
}

pub async fn create_change_request(
    ctx: Ctx,
    user: Principal,
    sent: ChangeAsked,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let rights = Rights::of(&ctx, &user)?;
    let model = common::require_model(&ctx, change.db(), false).await?;
    let doc = common::document(&ctx, change.db(), ctx.id("document_id")?).await?;
    let area = common::area(change.db(), &project, &doc.area_id.0, false).await?;
    let route = common::pinned_route(change.db(), &model, CHANGE_ROUTE).await?;
    let open = open_requests(change.db(), &project).await?.contains(&doc.id.0);
    if let Some(code) = change_refusal(&model, &doc, area.as_ref(), &rights, open, route.is_some()) {
        return Err(refused(&ctx, code));
    }
    let route = route.ok_or(Stop::Forward("no route"))?;
    let reason = oe_core::text::py_strip(&sent.reason);
    if reason.is_empty() {
        return Err(unfit(&ctx, "rationale_required"));
    }
    let current = common::current_revision(change.db(), doc.container_id.as_ref()).await?;
    let bound = doc.bound_revision_id.as_ref().map(|id| id.0.clone());
    let proposed = sent.revision.or(current).filter(|proposed| bound.as_ref() != Some(proposed));
    let proposed = proposed.ok_or_else(|| unfit(&ctx, "no_pending_revision"))?;
    let revision: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT container_id, content_hash FROM oe_cde_revision WHERE id = $1")
            .bind(&proposed)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let container = doc.container_id.as_ref().map(|id| id.0.as_str());
    let Some((_, hash)) = revision.filter(|(of, _)| Some(of.as_str()) == container) else {
        return Err(unfit(&ctx, "no_pending_revision"));
    };
    let new = new_id();
    sqlx::query(
        "INSERT INTO oe_governance_change_request (id, created_at, updated_at, project_id, document_id, \
         previous_revision_id, proposed_revision_id, proposed_content_hash, reason, impact, status, requested_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, 'submitted', $9 FROM clock_timestamp() t",
    )
    .bind(&new)
    .bind(&project)
    .bind(&doc.id.0)
    .bind(bound)
    .bind(&proposed)
    .bind(hash)
    .bind(reason)
    .bind(&sent.impact)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let (started, approval, began) = approval::start(&mut change, &user, &route, CHANGE_ROUTE, &new).await?;
    let mut update = Update::new("oe_governance_change_request");
    update.put("approval_instance_id", started.id, "");
    update.run(&new, change.db()).await?;
    let row = between(audit("governance_change_request", &new, "submitted", Value::Null), "", "submitted");
    let row =
        Entry { from: None, reason: Some(sent.reason), parent: Some(("governance_document", doc.id.0.clone())), ..row };
    let out: ChangeRequestOut = sqlx::query_as(concat!(
        "SELECT ",
        change_request_out!(),
        "FROM oe_governance_change_request t WHERE t.id = $1"
    ))
    .bind(&new)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&out)?.created();
    let history = History::Several(vec![approval, History::Each(vec![row])]);
    Ok(change.done(reply, history, Events::Send(vec![began])))
}
