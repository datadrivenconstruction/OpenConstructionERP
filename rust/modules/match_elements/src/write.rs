//! Writing prompts, removing stored templates, looking templates up and noting that a session is in
//! use. Python keeps no history of these and publishes no event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{id, list, text},
    new_id, projects,
    stored::{Id, failed},
};
use serde_json::{Map, Value, json};

use crate::{PROMPT, Prompt, TEMPLATES_BY_SIGNATURE, Template};

/// The prompts the stages of `pipeline.py` ask for. Python words the refusal of any other.
const KEYS: [&str; 4] =
    ["schema.header_aggregation", "filter.building_classifier", "group.key_picker", "match.cost_agent"];

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("matching keeps no history here"), Events::Silent("and publishes no event"))
}

fn anything(value: &Value) -> Option<String> {
    text(0, usize::MAX)(value)
}

/// A change of a column that cannot be empty. Python lets a `null` through to the database.
fn filled(field: Field<String>) -> Result<Option<String>, Stop> {
    match field.sent() {
        Some(None) => Err(Stop::Forward("a null the column does not take")),
        sent => Ok(sent.flatten()),
    }
}

async fn prompt_row(change: &mut Change, id: &str) -> Result<Prompt, Stop> {
    sqlx::query_as(PROMPT).bind(id).fetch_one(change.db()).await.map_err(failed)
}

// Prompts.

pub struct NewPrompt {
    key: String,
    name: String,
    description: Option<String>,
    system: String,
    user: String,
    providers: Option<String>,
    forked: Option<String>,
}

impl Input for NewPrompt {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            key: fields.get("key", anything)?.required()?,
            name: fields.get("name", anything)?.required()?,
            description: fields.get("description", anything)?.optional(),
            system: fields.get("system_prompt", anything)?.or(String::new())?,
            user: fields.get("user_template", anything)?.required()?,
            providers: fields.get("allowed_providers", anything)?.optional(),
            forked: fields.get("forked_from_id", id)?.optional(),
        })
    }
}

pub async fn create_prompt_template(
    _: Ctx,
    user: Principal,
    new: NewPrompt,
    mut change: Change,
) -> Result<Written, Stop> {
    if !KEYS.contains(&new.key.as_str()) {
        return Err(Stop::Forward("a prompt key Python does not know"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_match_elements_prompt_template (id, created_at, updated_at, key, name, description, \
         system_prompt, user_template, allowed_providers, version, is_system, created_by, forked_from_id, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, \
         (SELECT COALESCE(max(version), 0) + 1 FROM oe_match_elements_prompt_template \
          WHERE key = $2 AND created_by = $8), \
         false, $8, $9, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.key)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.system)
    .bind(&new.user)
    .bind(&new.providers)
    .bind(&user.id)
    .bind(&new.forked)
    .execute(change.db())
    .await?;
    let row = prompt_row(&mut change, &id).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

/// What decides who may touch a prompt.
#[derive(sqlx::FromRow)]
struct Held {
    is_system: bool,
    created_by: Option<Id>,
    version: i32,
}

/// The prompt, locked, if there is one.
async fn held(change: &mut Change, id: &str) -> Result<Option<Held>, Stop> {
    sqlx::query_as(
        "SELECT is_system, created_by, version FROM oe_match_elements_prompt_template WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)
}

/// Whether the user wrote this prompt. Python words the refusal in the language of the request.
fn own(prompt: &Held, user: &Principal) -> Result<(), Stop> {
    let mine = prompt.created_by.as_ref().is_some_and(|by| by.0 == user.id);
    if mine { Ok(()) } else { Err(Stop::Forward("a prompt of somebody else")) }
}

pub struct PromptChange {
    name: Option<String>,
    description: Option<Option<String>>,
    system: Option<String>,
    user: Option<String>,
    providers: Option<Option<String>>,
}

impl Input for PromptChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", anything)?)?,
            description: fields.get("description", anything)?.sent(),
            system: filled(fields.get("system_prompt", anything)?)?,
            user: filled(fields.get("user_template", anything)?)?,
            providers: fields.get("allowed_providers", anything)?.sent(),
        })
    }
}

pub async fn update_prompt_template(
    ctx: Ctx,
    user: Principal,
    sent: PromptChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("template_id")?.to_owned();
    let prompt = held(&mut change, &id).await?.ok_or(Stop::Forward("no such prompt"))?;
    if prompt.is_system {
        let detail = "System prompts are read-only - fork it first";
        return Err(Refusal::new(StatusCode::FORBIDDEN, detail).into());
    }
    own(&prompt, &user)?;
    let mut update = Update::new("oe_match_elements_prompt_template");
    if let Some(value) = sent.name {
        update.put("name", value, "");
    }
    if let Some(value) = sent.description {
        update.put("description", value, "");
    }
    if let Some(value) = sent.system {
        update.put("system_prompt", value, "");
    }
    if let Some(value) = sent.user {
        update.put("user_template", value, "");
    }
    if let Some(value) = sent.providers {
        update.put("allowed_providers", value, "");
    }
    // Every change counts, also one that sends nothing.
    let version = if prompt.version == 0 { 1 } else { prompt.version };
    update.put("version", version + 1, "");
    update.run(&id, change.db()).await?;
    let row = prompt_row(&mut change, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub async fn delete_prompt_template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("template_id")?.to_owned();
    // A prompt that is not there counts as deleted.
    if let Some(prompt) = held(&mut change, &id).await? {
        if prompt.is_system {
            let detail = "System prompts cannot be deleted";
            return Err(Refusal::new(StatusCode::FORBIDDEN, detail).into());
        }
        own(&prompt, &user)?;
        sqlx::query("DELETE FROM oe_match_elements_prompt_template WHERE id = $1")
            .bind(&id)
            .execute(change.db())
            .await?;
    }
    Ok(done(change, Reply::nothing()))
}

// Templates.

pub async fn delete_template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    // Somebody else's template stays, and the answer does not tell.
    sqlx::query("DELETE FROM oe_match_elements_template WHERE id = $1 AND ($2 OR created_by = $3)")
        .bind(ctx.id("template_id")?)
        .bind(user.is_admin())
        .bind(&user.id)
        .execute(change.db())
        .await?;
    Ok(done(change, Reply::nothing()))
}

pub struct Lookup {
    signatures: Vec<String>,
}

impl Input for Lookup {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { signatures: fields.get("signatures", list(0, usize::MAX, anything))?.required()? })
    }
}

pub async fn lookup_templates(_: Ctx, user: Principal, sent: Lookup, mut change: Change) -> Result<Written, Stop> {
    let rows: Vec<Template> = sqlx::query_as(TEMPLATES_BY_SIGNATURE)
        .bind(&sent.signatures)
        .bind(user.is_admin())
        .bind(&user.id)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let mut matches = Map::new();
    for row in rows {
        let value = serde_json::to_value(&row).map_err(|_| Stop::Forward("a template that is not written out"))?;
        matches.insert(row.signature, value);
    }
    let reply = Reply::json(&json!({ "matches": matches }))?;
    Ok(done(change, reply))
}

// Sessions.

pub async fn touch_session(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("session_id")?.to_owned();
    let project: Option<Id> =
        sqlx::query_scalar("SELECT project_id FROM oe_match_elements_session WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Match session not found")))?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    sqlx::query(
        "UPDATE oe_match_elements_session SET last_active_at = t, updated_at = t \
         FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(&id)
    .execute(change.db())
    .await?;
    Ok(done(change, Reply::nothing()))
}
