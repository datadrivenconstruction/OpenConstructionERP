//! The roadmap of a project and the permits it has been granted.

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop, ask,
    catalogues::Named,
    governance,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};
use time::OffsetDateTime;

use crate::{Page, With, caller, guards, or_empty};

/// `roadmap_out`
#[derive(Serialize, FromRow)]
pub(crate) struct Roadmap {
    pub id: Id,
    pub project_id: Id,
    pub catalogue_source: String,
    pub catalogue_id: String,
    pub catalogue_version: i32,
    pub jurisdiction: String,
    pub route_assessment_id: Option<Id>,
    pub delivery_model_id: Option<Id>,
    pub governance_document_id: Option<Id>,
    pub state: String,
    pub roadmap_area_code: String,
    pub conditions_area_code: String,
    pub internal_review: bool,
    pub approval_route_id: Option<Id>,
    pub escalation_days: i32,
    pub buffer_days: i32,
    #[serde(serialize_with = "or_empty")]
    pub consumed_change_request_ids: Stored<Option<Vec<Value>>>,
}

macro_rules! roadmaps {
    ($rest:literal) => {
        concat!(
            "SELECT id, project_id, catalogue_source, catalogue_id, catalogue_version, jurisdiction, \
                    route_assessment_id, delivery_model_id, governance_document_id, status AS state, \
                    roadmap_area_code, conditions_area_code, internal_review, approval_route_id, escalation_days, \
                    buffer_days, consumed_change_request_ids::text AS consumed_change_request_ids \
               FROM oe_permits_roadmap WHERE project_id = $1",
            $rest
        )
    };
}

/// The row that every structural change of a roadmap waits for.
pub(crate) async fn locked(db: &mut PgConnection, project: &str) -> Result<Option<Roadmap>, Stop> {
    sqlx::query_as(roadmaps!(" FOR UPDATE")).bind(project).fetch_optional(db).await.map_err(failed)
}

#[derive(FromRow)]
struct Frame {
    id: Id,
    status: String,
    container: bool,
    read_only: bool,
}

#[derive(Serialize)]
struct View {
    #[serde(flatten)]
    roadmap: Roadmap,
    gates_in_use: bool,
    can: guards::RoadmapCan,
}

/// Whether the frame document that hosts the roadmap is binding.
pub(crate) async fn binding(ctx: &Ctx) -> Result<bool, Stop> {
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(false) };
    let Some(host) = model.host("permits") else { return Ok(false) };
    Ok(frame(ctx, &host.code).await?.is_some_and(|document| document.status == "binding"))
}

async fn frame(ctx: &Ctx, code: &str) -> Result<Option<Frame>, Stop> {
    let found = sqlx::query_as(
        "SELECT d.id, d.status, d.container_id IS NOT NULL AS container, d.read_only \
           FROM oe_governance_document d \
           JOIN oe_governance_area a \
             ON a.id = d.area_id AND a.project_id = d.project_id AND NOT a.retired \
          WHERE d.project_id = $1 AND d.doc_type = $2 LIMIT 1",
    )
    .bind(ctx.project()?)
    .bind(code)
    .fetch_optional(&ctx.pool)
    .await?;
    Ok(found)
}

pub(crate) async fn roadmap(ctx: Ctx, user: Principal) -> Outcome {
    let caller = caller(&ctx, &user)?;
    let row: Option<Roadmap> =
        sqlx::query_as(roadmaps!("")).bind(ctx.project()?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let named = Named { module: "permits", prefix: "permits.errors" };
    let mut roadmap = row.ok_or_else(|| named.not_found(&ctx, "roadmap_missing"))?;
    let model = governance::catalogue(&ctx).await?;
    let mut document: Option<Frame> = None;
    let mut gates_in_use = false;
    if let Some(model) = &model {
        gates_in_use = !governance::gates(&ctx, model).await?.is_empty();
        if let Some(host) = model.host("permits") {
            document = frame(&ctx, &host.code).await?;
        }
    }
    let binding = document.as_ref().is_some_and(|doc| doc.status == "binding");
    roadmap.state = if binding { "agreed" } else { "draft" }.to_owned();
    let can =
        guards::roadmap(document.as_ref().map(|doc| (doc.status.as_str(), doc.container, doc.read_only)), &caller);
    if let Some(doc) = document {
        roadmap.governance_document_id = Some(doc.id);
    }
    Reply::json(&View { roadmap, gates_in_use, can })
}

#[derive(Serialize, FromRow)]
struct Permit {
    id: Id,
    requirement_id: Id,
    application_id: Id,
    decision_id: Id,
    permit_type_code: String,
    scope: String,
    state: String,
    reference: String,
    revocable: bool,
    security_amount: Option<Money>,
    security_currency: String,
    start_notified_at: Option<String>,
    paused_since: Option<String>,
    valid_until: Option<String>,
    superseded_by_id: Option<Id>,
    /// Days left before the lapse date, of a permit that can still lapse.
    #[serde(skip)]
    days: Option<i32>,
    #[serde(skip)]
    unread: Option<String>,
}

#[derive(Serialize)]
pub(crate) struct Warning {
    level: &'static str,
    days: i32,
}

/// `lapse_warning`
pub(crate) fn warning(days: i32) -> Option<Warning> {
    let level = match days {
        ..=-1 => "lapsed",
        0..=7 => "d7",
        8..=30 => "d30",
        31..=90 => "d90",
        _ => return None,
    };
    Some(Warning { level, days })
}

#[derive(Serialize)]
struct Listed<'a> {
    #[serde(flatten)]
    permit: &'a Permit,
    lapse_warning: Option<Warning>,
}

pub(crate) async fn permits(ctx: Ctx, user: Principal) -> Outcome {
    let caller = caller(&ctx, &user)?;
    let today = ask::day(&ctx, "today")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let rows: Vec<Permit> = sqlx::query_as(
        "SELECT p.id, p.requirement_id, p.application_id, p.decision_id, p.permit_type_code, p.scope, \
                p.status AS state, p.reference, p.revocable, p.security_amount, p.security_currency, \
                p.start_notified_at::text AS start_notified_at, p.paused_since::text AS paused_since, \
                p.valid_until::text AS valid_until, p.superseded_by_id, \
                CASE WHEN p.status IN ('in_force', 'lapsed') THEN p.valid_until - $2 END AS days, \
                CASE WHEN d.document_revision_id IS NULL THEN 'permit_has_no_document' \
                     WHEN coalesce(r.storage_key, '') = '' THEN 'document_unreadable' END AS unread \
           FROM oe_permits_permit p \
           LEFT JOIN oe_permits_decision d ON d.id = p.decision_id AND d.project_id = p.project_id \
           LEFT JOIN oe_cde_revision r ON r.id = d.document_revision_id \
          WHERE p.project_id = $1 ORDER BY p.created_at",
    )
    .bind(ctx.project()?)
    .bind(today)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in &rows {
        let read = guards::Permit {
            status: &row.state,
            started: row.start_notified_at.is_some(),
            paused: row.paused_since.is_some(),
        };
        let unread = match row.unread.as_deref() {
            Some("permit_has_no_document") => Some("permit_has_no_document"),
            Some(_) => Some("document_unreadable"),
            None => None,
        };
        let can = guards::permit(&read, unread, &caller)
            .ok_or(Stop::Forward("whether conditions can be proposed depends on the AI settings"))?;
        let listed = Listed { permit: row, lapse_warning: row.days.and_then(warning) };
        items.push((listed, can));
    }
    let items: Vec<_> = items.iter().map(|(row, can)| With { row, can }).collect();
    Reply::json(&Page { total: items.len(), offset: 0, limit: items.len(), items })
}
