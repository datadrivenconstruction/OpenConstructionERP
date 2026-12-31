//! The checklist of a customs case: adding a document and recording what was received.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, Input, Principal, Reply, Stop, Update, Written,
    body::{one_of, stripped},
    new_id,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, json};
use sqlx::FromRow;

use crate::{
    plan::{Flag, Machine, Moves, flag, may, moves},
    planned,
    registers::{audit, catalogue, code, needed},
};

const DOCUMENT: Machine =
    &[("missing", &["received"]), ("received", &["verified", "missing"]), ("verified", &["received"])];

#[derive(Serialize)]
struct Steps {
    edit: Flag,
    transitions: Moves,
}

#[derive(Serialize, FromRow)]
pub(crate) struct Document {
    id: Id,
    customs_case_id: Id,
    kind: String,
    required: bool,
    document_ref: Option<String>,
    state: String,
    #[sqlx(skip)]
    can: Option<Steps>,
}

impl Document {
    /// What the caller may do with the document of a case in state `case`.
    pub(crate) fn allow(&mut self, write: bool, case: &str) {
        let why = crate::customs::closed_to_change(case, true);
        if why.is_some() {
            let next = DOCUMENT.iter().filter(|(target, _)| *target != self.state);
            self.can = Some(Steps {
                edit: flag(write, why, true),
                transitions: Moves(next.map(|(target, _)| (*target, flag(write, why, true))).collect()),
            });
            return;
        }
        let kept = case == "held" && self.required;
        self.can = Some(Steps {
            edit: may(write),
            transitions: moves(DOCUMENT, &self.state, write, |target| {
                (kept && target == "missing").then_some("customs_declared")
            }),
        });
    }
}

/// The state of a case that still takes documents, the case locked until the change is done.
async fn open_case(ctx: &Ctx, change: &mut Change, case: &str) -> Result<String, Stop> {
    let state: String = sqlx::query_scalar(
        "SELECT state FROM oe_site_logistics_customs_case WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(case)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?
    .ok_or_else(|| planned(StatusCode::NOT_FOUND, "customs_not_found", ctx.language))?;
    let refusal = match state.as_str() {
        "cleared" | "closed" => "customs_closed",
        "open" | "documents_complete" | "held" => return Ok(state),
        _ => "customs_declared",
    };
    Err(planned(StatusCode::CONFLICT, refusal, ctx.language))
}

pub struct Kind(String);

impl Input for Kind {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["kind"])?;
        Ok(Self(fields.get("kind", code)?.required()?))
    }
}

pub async fn add_document(ctx: Ctx, _: Principal, kind: Kind, mut change: Change) -> Result<Written, Stop> {
    let (project, case) = (ctx.project()?, ctx.id("case_id")?);
    let body = catalogue(&ctx).await?;
    let state = open_case(&ctx, &mut change, case).await?;
    let Kind(kind) = kind;
    needed(&body, "customs_document_kinds", &kind)?;
    let listed: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_site_logistics_customs_document \
          WHERE project_id = $1 AND customs_case_id = $2 AND kind = $3)",
    )
    .bind(project)
    .bind(case)
    .bind(&kind)
    .fetch_one(change.db())
    .await?;
    if listed {
        return Err(planned(StatusCode::CONFLICT, "document_exists", ctx.language));
    }
    let mut row = Document {
        id: Id(new_id()),
        customs_case_id: Id(case.to_owned()),
        kind,
        required: false,
        document_ref: None,
        state: "missing".to_owned(),
        can: None,
    };
    sqlx::query(
        "INSERT INTO oe_site_logistics_customs_document (id, created_at, updated_at, project_id, customs_case_id, \
         kind, required, state) VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, false, 'missing')",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(case)
    .bind(&row.kind)
    .execute(change.db())
    .await?;
    row.allow(true, &state);
    let metadata = Map::from_iter([("kind".to_owned(), json!(row.kind))]);
    let history = audit("logistics_customs", case, "document_added", metadata);
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, history, Events::Silent("a checklist publishes no event")))
}

pub struct Received {
    document_ref: Option<Option<String>>,
    state: Option<Option<String>>,
}

impl Input for Received {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["document_ref", "state"])?;
        Ok(Self {
            document_ref: fields.get("document_ref", stripped(0, 120))?.sent(),
            state: fields.get("state", one_of(&["missing", "received", "verified"]))?.sent(),
        })
    }
}

macro_rules! document {
    ($rest:literal) => {
        concat!(
            "SELECT id, customs_case_id, kind, required, document_ref, state \
               FROM oe_site_logistics_customs_document WHERE id = $1 AND project_id = $2",
            $rest
        )
    };
}

/// `_reopen_if_incomplete`: a complete case that lacks a required document or a line is open again.
pub(crate) async fn reopen(change: &mut Change, case: &str) -> Result<bool, Stop> {
    let incomplete: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_site_logistics_customs_document \
                         WHERE customs_case_id = $1 AND required AND state = 'missing') \
             OR NOT EXISTS (SELECT 1 FROM oe_site_logistics_customs_line WHERE customs_case_id = $1)",
    )
    .bind(case)
    .fetch_one(change.db())
    .await?;
    if incomplete {
        sqlx::query(
            "UPDATE oe_site_logistics_customs_case SET state = 'open', updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(case)
        .execute(change.db())
        .await?;
    }
    Ok(incomplete)
}

pub async fn update_document(ctx: Ctx, _: Principal, sent: Received, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("document_id")?);
    let missing = || planned(StatusCode::NOT_FOUND, "document_not_found", ctx.language);
    let found: Document = sqlx::query_as(document!(""))
        .bind(id)
        .bind(project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(missing)?;
    let case = found.customs_case_id.0;
    let mut state = open_case(&ctx, &mut change, &case).await?;
    let mut row: Document = sqlx::query_as(document!(" FOR UPDATE"))
        .bind(id)
        .bind(project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(missing)?;
    let mut update = Update::new("oe_site_logistics_customs_document");
    if let Some(value) = sent.document_ref
        && value != row.document_ref
    {
        update.put("document_ref", value.clone(), "");
        row.document_ref = value;
    }
    if let Some(target) = sent.state.flatten()
        && target != row.state
    {
        let next = DOCUMENT.iter().find(|(from, _)| *from == row.state).map_or(&[][..], |(_, to)| *to);
        if !next.contains(&target.as_str()) {
            return Err(planned(StatusCode::CONFLICT, "invalid_transition", ctx.language));
        }
        if state == "held" && target == "missing" && row.required {
            return Err(planned(StatusCode::CONFLICT, "customs_declared", ctx.language));
        }
        update.put("state", target.clone(), "");
        row.state = target;
    }
    if row.state != "missing" && row.document_ref.as_deref().is_none_or(str::is_empty) {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "document_ref_required", ctx.language));
    }
    update.run(id, change.db()).await?;
    let mut history = Vec::new();
    if state == "documents_complete" && reopen(&mut change, &case).await? {
        state = "open".to_owned();
        history.push(oe_core::History::Full(Box::new(oe_core::Entry {
            from: Some("documents_complete".to_owned()),
            to: Some("open".to_owned()),
            ..oe_core::Entry::of(oe_core::Activity {
                entity_type: "logistics_customs",
                entity_id: case.clone(),
                action: "customs_reopened",
                module: Some(crate::NAME),
                metadata: Map::new(),
            })
        })));
    }
    let metadata = Map::from_iter([("kind".to_owned(), json!(row.kind)), ("state".to_owned(), json!(row.state))]);
    history.push(audit("logistics_customs", &case, "document_updated", metadata));
    row.allow(true, &state);
    let reply = Reply::json(&row)?;
    let history = oe_core::History::Several(history);
    Ok(change.done(reply, history, Events::Silent("a checklist publishes no event")))
}
