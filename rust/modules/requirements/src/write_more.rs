//! Adding a register, changing one and adding a deliverable. Python publishes no event for these.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{id, record, stripped},
    json::dumps,
    new_id, projects,
};
use serde_json::{Map, Value};

use crate::{one_deliverable, one_set, visible_requirement};

const VOCABULARIES: [&str; 2] = ["iso19650", "neutral"];
const SOURCES: [&str; 5] = ["manual", "pdf", "cad", "bim", "specification"];
const STATUSES: [&str; 4] = ["draft", "active", "locked", "archived"];
const KINDS: [&str; 7] = ["model", "drawing", "schedule", "report", "cobie", "pset", "other"];
const LODS: [&str; 6] = ["100", "200", "300", "350", "400", "500"];
const LOIS: [&str; 5] = ["1", "2", "3", "4", "5"];

pub fn routes(module: Module) -> Module {
    let by_row = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the row",
    };
    module
        .write_body(
            "create_set",
            Method::POST,
            "/api/v1/requirements/",
            Access::NoProject { permission: Some("requirements.create"), reason: "the project is in the body" },
            State::On,
            create_set,
        )
        .write_body(
            "update_set",
            Method::PATCH,
            "/api/v1/requirements/{set_id}",
            by_row("requirements.update"),
            State::On,
            update_set,
        )
        .write_body(
            "create_requirement_deliverable",
            Method::POST,
            "/api/v1/requirements/requirements/{requirement_id}/deliverables/",
            by_row("requirements.update"),
            State::On,
            create_deliverable,
        )
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

/// A text of at most `most` characters that has to be one of `allowed`.
fn word(value: Option<String>, allowed: &[&str]) -> Result<Option<String>, Stop> {
    match value {
        Some(word) if !allowed.contains(&word.as_str()) => Err(Stop::Forward("a word Python refuses")),
        other => Ok(other),
    }
}

struct NewSet {
    project: Option<String>,
    name: String,
    description: String,
    source_type: String,
    source_filename: String,
    vocabulary: String,
    metadata: Map<String, Value>,
}

impl Input for NewSet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |name, most, fallback: &str| fields.get(name, stripped(0, most))?.or(fallback.to_owned());
        let source_type = text("source_type", 50, "manual")?;
        let vocabulary = text("vocabulary", 20, "neutral")?;
        if !SOURCES.contains(&source_type.as_str()) || !VOCABULARIES.contains(&vocabulary.as_str()) {
            return Err(Stop::Forward("a word Python refuses"));
        }
        Ok(Self {
            project: fields.get("project_id", id)?.optional(),
            name: fields.get("name", stripped(1, 255))?.required()?,
            description: text("description", usize::MAX, "")?,
            source_filename: text("source_filename", 500, "")?,
            source_type,
            vocabulary,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_set(ctx: Ctx, user: Principal, new: NewSet, mut change: Change) -> Result<Written, Stop> {
    let project = match &new.project {
        Some(project) => project.as_str(),
        None => ctx.project()?,
    };
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let set = new_id();
    sqlx::query(
        "INSERT INTO oe_requirements_set (id, created_at, updated_at, project_id, name, description, source_type, \
         source_filename, status, vocabulary, gate_status, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, 'draft', $7, '{}'::json, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&set)
    .bind(project)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.source_type)
    .bind(&new.source_filename)
    .bind(&new.vocabulary)
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&one_set(change.db(), &set).await?)?.created();
    done(change, reply)
}

struct Patch {
    name: Option<String>,
    description: Option<String>,
    source_type: Option<String>,
    source_filename: Option<String>,
    status: Option<String>,
    metadata: Option<Map<String, Value>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The vocabulary is checked and then left as it is, as Python's service leaves it.
        word(fields.get("vocabulary", stripped(0, 20))?.optional(), &VOCABULARIES)?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            description: fields.get("description", stripped(0, usize::MAX))?.optional(),
            source_type: word(fields.get("source_type", stripped(0, 50))?.optional(), &SOURCES)?,
            source_filename: fields.get("source_filename", stripped(0, 500))?.optional(),
            status: word(fields.get("status", stripped(0, 50))?.optional(), &STATUSES)?,
            metadata: fields.get("metadata", record)?.optional(),
        })
    }
}

async fn update_set(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let set = ctx.id("set_id")?;
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT project_id::text, COALESCE(metadata::text, 'null') FROM oe_requirements_set \
         WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(set)
    .fetch_optional(change.db())
    .await?;
    let (project, stored) = found.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let mut update = Update::new("oe_requirements_set");
    for (column, value) in [
        ("name", patch.name),
        ("description", patch.description),
        ("source_type", patch.source_type),
        ("source_filename", patch.source_filename),
        ("status", patch.status),
    ] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(sent) = patch.metadata {
        let mut metadata = oe_core::json::record(&stored)?;
        metadata.extend(sent);
        update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    }
    update.run(set, change.db()).await?;
    let reply = Reply::json(&one_set(change.db(), set).await?)?;
    done(change, reply)
}

struct NewDeliverable {
    kind: String,
    lod: Option<String>,
    loi: Option<String>,
    milestone: Option<String>,
    notes: String,
}

impl Input for NewDeliverable {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        for moment in ["submitted_at", "accepted_at"] {
            if fields.get(moment, stripped(0, 64))?.optional().is_some() {
                return Err(Stop::Forward("a moment Python reads"));
            }
        }
        let kind = fields.get("deliverable_type", stripped(1, 64))?.required()?;
        if !KINDS.contains(&kind.as_str()) {
            return Err(Stop::Forward("a word Python refuses"));
        }
        Ok(Self {
            kind,
            lod: word(fields.get("lod", stripped(0, 8))?.optional(), &LODS)?,
            loi: word(fields.get("loi", stripped(0, 8))?.optional(), &LOIS)?,
            milestone: fields.get("due_milestone_id", id)?.optional(),
            notes: fields.get("notes", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

async fn create_deliverable(
    ctx: Ctx,
    user: Principal,
    new: NewDeliverable,
    mut change: Change,
) -> Result<Written, Stop> {
    let requirement = visible_requirement(&ctx, "requirement_id", &user).await?;
    let deliverable = new_id();
    sqlx::query(
        "INSERT INTO oe_requirement_deliverable (id, created_at, updated_at, requirement_id, deliverable_type, lod, \
         loi, due_milestone_id, notes) SELECT $1, t, t, $2, $3, $4, $5, $6, $7 FROM clock_timestamp() t",
    )
    .bind(&deliverable)
    .bind(requirement)
    .bind(&new.kind)
    .bind(&new.lod)
    .bind(&new.loi)
    .bind(&new.milestone)
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&one_deliverable(change.db(), &deliverable).await?)?.created();
    done(change, reply)
}
