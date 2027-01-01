//! The writes that start no agent: the user's own agents, outcomes, feedback and draft reviews.
//!
//! Python keeps no history of these and publishes no event. Every refusal is left to Python, which
//! words it in the user's language.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, list, one_of, record as object, stripped, text},
    json, moment, new_id, projects,
    stored::{Id, Record, failed, read},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

use crate::{custom, runs};

const MISSING: Stop = Stop::Forward("Python translates this refusal");

/// The choices of `schemas.CUSTOM_AGENT_CATEGORIES`.
const CATEGORIES: [&str; 6] = ["estimating", "quality", "documents", "analytics", "planning", "general"];

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python logs no activity for these"), Events::Silent("and publishes no event"))
}

// The user's own agents. An id of somebody else's agent is an unknown one.

/// `CustomAgentCreateRequest`, which is also the body of a change.
pub(crate) struct Wanted {
    display_name: String,
    tagline: String,
    description: String,
    category: String,
    icon: String,
    example_prompts: Vec<String>,
    system_prompt: String,
}

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The prompt compiled from a guided specification is a text of Python's.
        if fields.get("guided", Some)?.optional().is_some() {
            return Err(Stop::Forward("a guided specification"));
        }
        let display_name = fields.get("display_name", stripped(2, 120))?.required()?;
        let tagline = fields.get("tagline", stripped(0, 280))?.or(String::new())?;
        let description = fields.get("description", stripped(0, 2000))?.or(String::new())?;
        let category = fields.get("category", stripped(0, 40))?.or(String::new())?.to_lowercase();
        let category = if CATEGORIES.contains(&category.as_str()) { category } else { "general".to_owned() };
        let icon = fields.get("icon", stripped(0, 40))?.or(String::new())?;
        let icon = if icon.is_empty() { "sparkles".to_owned() } else { icon };
        let mut example_prompts = fields.get("example_prompts", list(0, 6, stripped(0, usize::MAX)))?.or(Vec::new())?;
        example_prompts.retain(|prompt| !prompt.is_empty());
        let system_prompt = fields.get("system_prompt", stripped(0, 8000))?.or(String::new())?;
        if system_prompt.is_empty() {
            return Err(MISSING);
        }
        Ok(Self { display_name, tagline, description, category, icon, example_prompts, system_prompt })
    }
}

fn prompts(items: &[String]) -> Value {
    Value::from(items.to_vec())
}

/// The caller's agent, as the change leaves it.
async fn shown(change: &mut Change, user: &Principal, agent_id: &str) -> Result<custom::Agent, Stop> {
    let sql = format!("{} AND a.id = $2", custom::ROWS);
    let row: custom::Row = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(&user.id)
        .bind(agent_id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    custom::agent(row)
}

/// The id in the path and the caller's agent with it, locked.
async fn mine(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, custom::Row), Stop> {
    let agent_id = ctx.id("agent_id")?.to_owned();
    let sql = format!("{} AND a.id = $2 FOR UPDATE", custom::ROWS);
    let row: Option<custom::Row> = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(&user.id)
        .bind(&agent_id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    Ok((agent_id, row.ok_or(MISSING)?))
}

pub(crate) async fn create_custom_agent(
    _: Ctx,
    user: Principal,
    new: Wanted,
    mut change: Change,
) -> Result<Written, Stop> {
    let agent_id = new_id();
    sqlx::query(
        "INSERT INTO oe_ai_agents_custom (id, user_id, display_name, tagline, description, system_prompt, \
         category, icon, example_prompts, guided, automation, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9::text::json, 'null'::json, '{}'::json, t, t \
         FROM clock_timestamp() t",
    )
    .bind(&agent_id)
    .bind(&user.id)
    .bind(&new.display_name)
    .bind(&new.tagline)
    .bind(&new.description)
    .bind(&new.system_prompt)
    .bind(&new.category)
    .bind(&new.icon)
    .bind(json::dumps(&prompts(&new.example_prompts)))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&shown(&mut change, &user, &agent_id).await?)?.created();
    Ok(done(change, reply))
}

pub(crate) async fn update_custom_agent(
    ctx: Ctx,
    user: Principal,
    new: Wanted,
    mut change: Change,
) -> Result<Written, Stop> {
    let (agent_id, row) = mine(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_ai_agents_custom");
    update.set("display_name", &row.display_name, new.display_name);
    update.set("tagline", &row.tagline, new.tagline);
    update.set("description", &row.description, new.description);
    update.set("category", &row.category, new.category);
    update.set("icon", &row.icon, new.icon);
    update.set("system_prompt", &row.system_prompt, new.system_prompt);
    if json::texts(&row.example_prompts)? != new.example_prompts {
        update.put("example_prompts", json::dumps(&prompts(&new.example_prompts)), "::text::json");
    }
    if row.guided.as_deref().is_some_and(|guided| guided.trim() != "null") {
        update.put("guided", "null", "::text::json");
    }
    update.run(&agent_id, change.db()).await?;
    let reply = Reply::json(&shown(&mut change, &user, &agent_id).await?)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_custom_agent(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let removed = sqlx::query("DELETE FROM oe_ai_agents_custom WHERE id = $1 AND user_id = $2")
        .bind(ctx.id("agent_id")?)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(MISSING);
    }
    Ok(done(change, Reply::nothing()))
}

/// A JSON column that Python reads as a record, or as an empty one when it holds something else.
fn envelope(stored: Option<&str>) -> Result<Record, Stop> {
    match stored.map(str::trim) {
        Some(text) if text.starts_with('{') => read(text).ok_or(Stop::Forward("a stored record of another shape")),
        _ => Ok(Record::new()),
    }
}

pub(crate) async fn delete_schedule_endpoint(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (agent_id, row) = mine(&ctx, &user, &mut change).await?;
    let mut automation = envelope(Some(&row.automation))?;
    for name in ["cron", "next_run_at", "schedule_enabled", "schedule_input"] {
        automation.shift_remove(name);
    }
    let mut update = Update::new("oe_ai_agents_custom");
    update.put("automation", json::dumps(&Value::Object(automation)), "::text::json");
    update.run(&agent_id, change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Whether an AI output was right.

/// `RecordOutcomeIn`.
pub(crate) struct Verdict {
    correct: bool,
    note: Option<String>,
}

impl Input for Verdict {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            correct: fields.get("correct", flag)?.required()?,
            note: fields.get("note", text(0, usize::MAX))?.optional(),
        })
    }
}

/// `datetime.now(UTC).isoformat()`.
const NOW: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
    'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')";

#[derive(Serialize)]
struct Recorded {
    run_id: Id,
    agent_name: String,
    actual_outcome: bool,
}

pub(crate) async fn record_agent_run_outcome(
    ctx: Ctx,
    user: Principal,
    new: Verdict,
    mut change: Change,
) -> Result<Written, Stop> {
    let run_id = ctx.id("run_id")?.to_owned();
    let row: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT agent_name, trust::text FROM oe_ai_agents_run WHERE id = $1 AND user_id = $2 FOR UPDATE",
    )
    .bind(&run_id)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (agent_name, trust) = row.ok_or(MISSING)?;
    let mut trust = envelope(trust.as_deref())?;
    let at: String = sqlx::query_scalar(NOW).fetch_one(change.db()).await?;
    trust.insert("actual_outcome".to_owned(), Value::from(new.correct));
    trust.insert("outcome_recorded_at".to_owned(), Value::from(at));
    trust.insert("outcome_recorded_by".to_owned(), Value::from(user.id.clone()));
    if let Some(note) = new.note.filter(|note| !note.is_empty()) {
        trust.insert("outcome_note".to_owned(), Value::from(note));
    }
    let mut update = Update::new("oe_ai_agents_run");
    update.put("trust", json::dumps(&Value::Object(trust)), "::text::json");
    update.run(&run_id, change.db()).await?;
    let reply = Reply::json(&Recorded { run_id: Id(run_id), agent_name, actual_outcome: new.correct })?;
    Ok(done(change, reply))
}

/// `AIFeedbackIn`.
pub(crate) struct Opinion {
    surface: String,
    correct: bool,
    project_id: Option<String>,
    reference: Option<String>,
    note: Option<String>,
}

impl Input for Opinion {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            surface: fields.get("surface", text(1, 40))?.required()?,
            correct: fields.get("correct", flag)?.required()?,
            project_id: fields.get("project_id", id)?.optional(),
            reference: fields.get("ref", text(0, 200))?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

fn kept(text: Option<String>) -> Option<String> {
    text.map(|text| py_strip(&text).to_owned()).filter(|text| !text.is_empty())
}

#[derive(Serialize)]
struct Given {
    id: Id,
    surface: String,
    correct: bool,
}

pub(crate) async fn submit_ai_feedback(
    ctx: Ctx,
    user: Principal,
    new: Opinion,
    mut change: Change,
) -> Result<Written, Stop> {
    if let Some(project) = &new.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let feedback_id = new_id();
    let surface = py_strip(&new.surface).to_owned();
    sqlx::query(
        "INSERT INTO oe_ai_feedback (id, user_id, project_id, surface, ref, correct, note, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, t, t FROM clock_timestamp() t",
    )
    .bind(&feedback_id)
    .bind(&user.id)
    .bind(&new.project_id)
    .bind(&surface)
    .bind(kept(new.reference))
    .bind(new.correct)
    .bind(kept(new.note))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Given { id: Id(feedback_id), surface, correct: new.correct })?.created();
    Ok(done(change, reply))
}

// Reviewing a draft.

/// `ReviewIn`.
pub(crate) struct Decision {
    decision: String,
    note: Option<String>,
    apply: bool,
    edits: Option<Record>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            decision: fields.get("decision", one_of(&["accepted", "rejected"]))?.required()?,
            note: fields.get("note", text(0, 4000))?.optional(),
            apply: fields.get("apply", flag)?.or(false)?,
            edits: fields.get("edits", object)?.optional(),
        })
    }
}

pub(crate) async fn review_draft(
    ctx: Ctx,
    user: Principal,
    new: Decision,
    mut change: Change,
) -> Result<Written, Stop> {
    // Accepting with `apply` creates a record through the module that owns the kind of draft.
    if new.apply && new.decision == "accepted" {
        return Err(Stop::Forward("a draft to be applied"));
    }
    let project = ctx.project()?.to_owned();
    let draft_id = ctx.id("draft_id")?.to_owned();
    let row: Option<(String, String)> = sqlx::query_as(
        "SELECT status, payload::text FROM oe_ai_agents_draft WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(&draft_id)
    .bind(&project)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (status, payload) = row.ok_or(MISSING)?;
    if status != "pending" {
        return Err(MISSING);
    }
    let mut update = Update::new("oe_ai_agents_draft");
    let mut edited = Value::Null;
    if let Some(edits) = new.edits.filter(|edits| !edits.is_empty()) {
        let mut payload = envelope(Some(&payload))?;
        payload.extend(edits);
        payload.insert("edited_by_reviewer".to_owned(), Value::from(true));
        edited = Value::Object(payload);
        update.put("payload", json::dumps(&edited), "::text::json");
    }
    let at: String = sqlx::query_scalar(NOW).fetch_one(change.db()).await?;
    update.put("status", new.decision, "");
    update.put("reviewed_by", &user.id, "");
    update.put("reviewed_at", at, "");
    update.put("review_note", new.note, "");
    update.run(&draft_id, change.db()).await?;
    let sql = concat!(
        "SELECT d.id, d.project_id, d.run_id, d.agent_name, d.draft_kind, d.title, d.payload::text AS payload, \
         d.confidence::float8 AS confidence, d.sources::text AS sources, d.status, d.created_by, d.reviewed_by, \
         d.reviewed_at, d.review_note, d.applied_record_id, ",
        moment!("d.created_at"),
        " AS created_at FROM oe_ai_agents_draft d WHERE d.id = $1"
    );
    let draft: runs::Draft = sqlx::query_as(sql).bind(&draft_id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&draft)?.ordered_as(&edited)?;
    Ok(done(change, reply))
}
