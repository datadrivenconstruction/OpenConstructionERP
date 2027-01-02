//! Changes of the concept items and the studies, and removals from the brief. None publishes an event.
//!
//! Every refusal is left to Python, which words it in the language of the request. So is a change
//! that opens a revision of the brief, and one that names another topic of the pinned catalogue.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{day, id, list, one_of, stripped},
    json::dumps,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;
use time::Date;

use super::Concept;

const NAME: &str = "engineering_brief";
const CONCEPT_ENTITY: &str = "engineering_brief_concept";
pub(crate) const STUDY_KINDS: [&str; 2] = ["site_analysis", "suitability"];
pub(crate) const CONCLUSIONS: [&str; 4] = ["open", "suitable", "conditional", "unsuitable"];
const CONCEPT_STATES: [&str; 2] = ["open", "agreed"];

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("engineering_brief.edit"), rule: Rule::Shared };
    let concept = "/api/v1/engineering-brief/projects/{project_id}/concept/{concept_id}";
    let status = "/api/v1/engineering-brief/projects/{project_id}/concept/{concept_id}/status";
    let milestone = "/api/v1/engineering-brief/projects/{project_id}/milestones/{milestone_id}";
    let study = "/api/v1/engineering-brief/projects/{project_id}/studies/{study_id}";
    module
        .write_body("update_concept", Method::PATCH, concept, edit, State::On, update_concept)
        .write_body("set_concept_status", Method::POST, status, edit, State::On, set_status)
        .write("delete_concept", Method::DELETE, concept, edit, State::On, delete_concept)
        .write("delete_milestone", Method::DELETE, milestone, edit, State::On, delete_milestone)
        .write_body("update_study", Method::PATCH, study, edit, State::On, update_study)
        .write("delete_study", Method::DELETE, study, edit, State::On, delete_study)
}

pub(crate) fn audit(entity_type: &'static str, entity_id: &str, action: &'static str) -> History {
    History::Rows(vec![Activity {
        entity_type,
        entity_id: entity_id.to_owned(),
        action,
        module: Some(NAME),
        metadata: Map::new(),
    }])
}

pub(crate) fn done(change: Change, reply: Reply, history: History) -> Result<Written, Stop> {
    Ok(change.done(reply, history, Events::Silent("Python publishes none for this change")))
}

/// `_open_for_edit` as far as it changes nothing: the brief, locked, and the set of its requirements.
pub(crate) async fn open(ctx: &Ctx, change: &mut Change) -> Result<Option<String>, Stop> {
    let brief: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT status, requirement_set_id FROM oe_engbrief_brief WHERE project_id = $1 FOR UPDATE")
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    match brief {
        Some((status, set)) if status == "draft" || status == "revising" => Ok(set),
        _ => Err(Stop::Forward("no brief, one in review, or one whose revision opens")),
    }
}

const CONCEPT: &str = "SELECT id, code, topic_code, title, description, decision, status, \
    COALESCE(requirement_ids::text, '[]') AS requirement_ids \
    FROM oe_engbrief_concept WHERE project_id = $1 AND id = $2 FOR UPDATE";

async fn concept(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Concept, Stop> {
    let row: Option<Concept> =
        sqlx::query_as(CONCEPT).bind(ctx.project()?).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(Stop::Forward("no such concept item"))
}

struct ConceptPatch {
    title: Option<String>,
    description: Option<String>,
    decision: Option<String>,
    requirements: Option<Vec<String>>,
}

/// A field that may be left out and may not be `null`.
pub(crate) fn kept<'a, T>(
    fields: &Fields<'a>,
    name: &str,
    read: impl FnOnce(&'a Value) -> Option<T>,
) -> Result<Option<T>, Stop> {
    match fields.get(name, read)?.sent() {
        Some(None) => Err(Stop::Forward("a null that Python refuses")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for ConceptPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["topic_code", "title", "description", "decision", "requirement_ids"])?;
        if fields.get("topic_code", stripped(1, 64))?.sent().is_some() {
            return Err(Stop::Forward("a topic of the pinned catalogue"));
        }
        Ok(Self {
            title: kept(fields, "title", stripped(1, 255))?,
            description: kept(fields, "description", stripped(0, 20_000))?,
            decision: kept(fields, "decision", stripped(0, 20_000))?,
            requirements: kept(fields, "requirement_ids", list(0, 500, id))?,
        })
    }
}

async fn update_concept(ctx: Ctx, _: Principal, new: ConceptPatch, mut change: Change) -> Result<Written, Stop> {
    let set = open(&ctx, &mut change).await?;
    let row_id = ctx.id("concept_id")?;
    let row = concept(&ctx, &mut change, row_id).await?;
    let mut update = Update::new("oe_engbrief_concept");
    if let Some(sent) = new.requirements {
        let mut wanted: Vec<String> = Vec::with_capacity(sent.len());
        for requirement in sent {
            if !wanted.contains(&requirement) {
                wanted.push(requirement);
            }
        }
        let known: i64 = sqlx::query_scalar(
            "SELECT count(*) FROM oe_requirements_item WHERE requirement_set_id = $1 AND id = ANY($2)",
        )
        .bind(&set)
        .bind(&wanted)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        if usize::try_from(known).ok() != Some(wanted.len()) {
            return Err(Stop::Forward("a requirement that is not of the brief"));
        }
        if row.requirement_ids.0 != wanted {
            let wanted = Value::Array(wanted.into_iter().map(Value::from).collect());
            update.put("requirement_ids", dumps(&wanted), "::text::json");
        }
    }
    if let Some(title) = new.title {
        update.set("title", &row.title, title);
    }
    if let Some(description) = new.description {
        update.set("description", &row.description, description);
    }
    if let Some(decision) = new.decision {
        // An item without a decision is not agreed on.
        if decision.trim().is_empty() && row.status == "agreed" {
            update.put("status", "open", "");
        }
        update.set("decision", &row.decision, decision);
    }
    update.run(row_id, change.db()).await?;
    let reply = Reply::json(&concept(&ctx, &mut change, row_id).await?)?;
    done(change, reply, audit(CONCEPT_ENTITY, row_id, "concept_updated"))
}

struct Status(&'static str);

impl Input for Status {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["status"])?;
        let sent = fields.get("status", one_of(&CONCEPT_STATES))?.required()?;
        Ok(Self(if sent == "agreed" { "agreed" } else { "open" }))
    }
}

async fn set_status(ctx: Ctx, _: Principal, new: Status, mut change: Change) -> Result<Written, Stop> {
    open(&ctx, &mut change).await?;
    let row_id = ctx.id("concept_id")?;
    let row = concept(&ctx, &mut change, row_id).await?;
    let to = new.0;
    if row.status == to || (to == "agreed" && row.decision.trim().is_empty()) {
        return Err(Stop::Forward("a state it is in, or an agreement without a decision"));
    }
    let description = match (row.status.as_str(), to) {
        ("open", "agreed") => "decision agreed",
        ("agreed", "open") => "decision reopened",
        _ => return Err(Stop::Forward("a move the lifecycle does not have")),
    };
    let mut update = Update::new("oe_engbrief_concept");
    update.put("status", to, "");
    update.run(row_id, change.db()).await?;
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), Value::from(description));
    metadata.insert("project_id".to_owned(), Value::from(ctx.project()?));
    let history = History::Moved {
        row: Activity {
            entity_type: CONCEPT_ENTITY,
            entity_id: row_id.to_owned(),
            action: "status_changed",
            module: None,
            metadata,
        },
        from: row.status,
        to: to.to_owned(),
    };
    let reply = Reply::json(&concept(&ctx, &mut change, row_id).await?)?;
    done(change, reply, history)
}

/// Remove a row of this project; one of another is told to be none.
pub(crate) async fn remove(ctx: &Ctx, change: &mut Change, sql: &'static str, id: &str) -> Result<(), Stop> {
    let gone = sqlx::query(sql).bind(ctx.project()?).bind(id).execute(change.db()).await.map_err(failed)?;
    if gone.rows_affected() == 0 {
        return Err(Stop::Forward("no such record"));
    }
    Ok(())
}

async fn delete_concept(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    open(&ctx, &mut change).await?;
    let row_id = ctx.id("concept_id")?;
    let sql = "DELETE FROM oe_engbrief_concept WHERE project_id = $1 AND id = $2";
    remove(&ctx, &mut change, sql, row_id).await?;
    done(change, Reply::empty(), audit(CONCEPT_ENTITY, row_id, "concept_deleted"))
}

/// The milestones that led to this one lose their successor by the foreign key.
async fn delete_milestone(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    open(&ctx, &mut change).await?;
    let row_id = ctx.id("milestone_id")?;
    let sql = "DELETE FROM oe_engbrief_milestone WHERE project_id = $1 AND id = $2";
    remove(&ctx, &mut change, sql, row_id).await?;
    done(change, Reply::empty(), audit("engineering_brief_milestone", row_id, "milestone_deleted"))
}

/// A study is changed and removed whatever state the brief is in.
async fn delete_study(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row_id = ctx.id("study_id")?;
    let sql = "DELETE FROM oe_engbrief_study WHERE project_id = $1 AND id = $2";
    remove(&ctx, &mut change, sql, row_id).await?;
    done(change, Reply::empty(), audit("engineering_brief_study", row_id, "study_deleted"))
}

struct StudyPatch {
    kind: Option<String>,
    title: Option<String>,
    scope: Option<String>,
    author: Option<String>,
    date: Option<Option<Date>>,
    result: Option<String>,
    conclusion: Option<String>,
    document: Option<Option<String>>,
}

impl Input for StudyPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "kind",
            "title",
            "scope",
            "author",
            "study_date",
            "result",
            "conclusion",
            "document_id",
        ])?;
        Ok(Self {
            kind: kept(fields, "kind", one_of(&STUDY_KINDS))?,
            title: kept(fields, "title", stripped(1, 255))?,
            scope: kept(fields, "scope", stripped(0, 20_000))?,
            author: kept(fields, "author", stripped(0, 255))?,
            date: fields.get("study_date", day)?.sent(),
            result: kept(fields, "result", stripped(0, 20_000))?,
            conclusion: kept(fields, "conclusion", one_of(&CONCLUSIONS))?,
            document: fields.get("document_id", id)?.sent(),
        })
    }
}

#[derive(Serialize, FromRow)]
pub(crate) struct Study {
    pub(crate) id: Id,
    pub(crate) code: String,
    pub(crate) kind: String,
    pub(crate) title: String,
    pub(crate) scope: String,
    pub(crate) author: String,
    pub(crate) study_date: Option<String>,
    pub(crate) result: String,
    pub(crate) conclusion: String,
    pub(crate) document_id: Option<Id>,
}

const STUDY: &str = "SELECT id, code, kind, title, scope, author, study_date::text AS study_date, result, conclusion, \
    document_id FROM oe_engbrief_study WHERE project_id = $1 AND id = $2 FOR UPDATE";

async fn study(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Study, Stop> {
    let row: Option<Study> =
        sqlx::query_as(STUDY).bind(ctx.project()?).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(Stop::Forward("no such study"))
}

async fn update_study(ctx: Ctx, _: Principal, new: StudyPatch, mut change: Change) -> Result<Written, Stop> {
    let row_id = ctx.id("study_id")?;
    let row = study(&ctx, &mut change, row_id).await?;
    if let Some(Some(document)) = &new.document {
        let there: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_documents_document WHERE id = $1 AND project_id = $2)")
                .bind(document)
                .bind(ctx.project()?)
                .fetch_one(change.db())
                .await
                .map_err(failed)?;
        if !there {
            return Err(Stop::Forward("a document that is not of the project"));
        }
    }
    let mut update = Update::new("oe_engbrief_study");
    if let Some(kind) = new.kind {
        update.set("kind", &row.kind, kind);
    }
    if let Some(title) = new.title {
        update.set("title", &row.title, title);
    }
    if let Some(scope) = new.scope {
        update.set("scope", &row.scope, scope);
    }
    if let Some(author) = new.author {
        update.set("author", &row.author, author);
    }
    if let Some(date) = new.date
        && row.study_date != date.map(|date| date.to_string())
    {
        update.put("study_date", date, "");
    }
    if let Some(result) = new.result {
        update.set("result", &row.result, result);
    }
    if let Some(conclusion) = new.conclusion {
        update.set("conclusion", &row.conclusion, conclusion);
    }
    if let Some(document) = new.document
        && row.document_id.as_ref().map(|id| id.0.as_str()) != document.as_deref()
    {
        update.put("document_id", document, "");
    }
    update.run(row_id, change.db()).await?;
    let reply = Reply::json(&study(&ctx, &mut change, row_id).await?)?;
    done(change, reply, audit("engineering_brief_study", row_id, "study_updated"))
}
