//! The agents a user built, visible to that user alone.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::{self, record},
    moment,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

#[derive(sqlx::FromRow)]
pub(crate) struct Row {
    id: Id,
    user_id: Id,
    pub(crate) display_name: String,
    pub(crate) tagline: String,
    pub(crate) description: String,
    pub(crate) category: String,
    pub(crate) icon: String,
    pub(crate) example_prompts: String,
    pub(crate) system_prompt: String,
    pub(crate) guided: Option<String>,
    pub(crate) automation: String,
    created_at: String,
    updated_at: String,
}

pub(crate) const ROWS: &str = concat!(
    "SELECT a.id, a.user_id, a.display_name, a.tagline, a.description, a.category, a.icon, \
     a.example_prompts::text AS example_prompts, a.system_prompt, a.guided::text AS guided, \
     a.automation::text AS automation, ",
    moment!("a.created_at"),
    " AS created_at, ",
    moment!("a.updated_at"),
    " AS updated_at FROM oe_ai_agents_custom a WHERE a.user_id = $1"
);

/// `GuidedAgentSpec`, which strips its texts and checks their length again on the way out.
#[derive(Serialize)]
struct Guided {
    role: String,
    goal: String,
    audience: String,
    output_format: String,
    extra_guidance: String,
}

fn guided(stored: Option<&str>) -> Result<Option<Guided>, Stop> {
    let value: Value = match stored {
        None => return Ok(None),
        Some(text) => serde_json::from_str(text).map_err(|_| Stop::Forward("a stored value of another shape"))?,
    };
    let Value::Object(fields) = value else { return Ok(None) };
    if fields.is_empty() {
        return Ok(None);
    }
    let text = |name: &str, shortest: usize, longest: usize| {
        let text = match fields.get(name) {
            None => Some(""),
            Some(value) => value.as_str().map(py_strip),
        };
        text.filter(|t| (shortest..=longest).contains(&t.chars().count()))
            .map(str::to_owned)
            .ok_or(Stop::Forward("Python refuses this stored specification"))
    };
    Ok(Some(Guided {
        role: text("role", 0, 200)?,
        goal: text("goal", 3, 2000)?,
        audience: text("audience", 0, 200)?,
        output_format: text("output_format", 0, 400)?,
        extra_guidance: text("extra_guidance", 0, 2000)?,
    }))
}

/// `CustomAgentResponse`.
#[derive(Serialize)]
pub(crate) struct Agent {
    id: Id,
    user_id: Id,
    display_name: String,
    tagline: String,
    description: String,
    category: String,
    icon: String,
    example_prompts: Vec<String>,
    system_prompt: String,
    guided: Option<Guided>,
    created_at: String,
    updated_at: String,
}

fn or(text: String, other: &str) -> String {
    if text.is_empty() { other.to_owned() } else { text }
}

pub(crate) fn agent(row: Row) -> Result<Agent, Stop> {
    Ok(Agent {
        id: row.id,
        user_id: row.user_id,
        display_name: row.display_name,
        tagline: row.tagline,
        description: row.description,
        category: or(row.category, "general"),
        icon: or(row.icon, "sparkles"),
        example_prompts: json::texts(&row.example_prompts)?,
        system_prompt: row.system_prompt,
        guided: guided(row.guided.as_deref())?,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

async fn found(ctx: &Ctx, user: &Principal) -> Result<Row, Stop> {
    let sql = format!("{ROWS} AND a.id = $2");
    let row: Option<Row> = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(&user.id)
        .bind(ctx.id("agent_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let sql = format!("{ROWS} ORDER BY a.created_at DESC, a.id");
    let rows: Vec<Row> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(agent).collect::<Result<Vec<_>, _>>()?)
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&agent(found(&ctx, &user).await?)?)
}

/// `AgentMetadataResponse`.
#[derive(Serialize)]
struct Schedule {
    cron: Option<String>,
    schedule_enabled: bool,
    next_run_at: Option<String>,
    schedule_input: String,
    triggers: Vec<String>,
    allowed_tools: Vec<String>,
}

fn texts(automation: &Map<String, Value>, name: &str) -> Result<Vec<String>, Stop> {
    let Some(value) = automation.get(name) else { return Ok(Vec::new()) };
    let items = value.as_array().ok_or(Stop::Forward("a stored list of another shape"))?;
    let text = |item: &Value| item.as_str().map(str::to_owned);
    items.iter().map(text).collect::<Option<_>>().ok_or(Stop::Forward("a stored list of something else than texts"))
}

pub(crate) async fn schedule(ctx: Ctx, user: Principal) -> Outcome {
    let row = found(&ctx, &user).await?;
    let automation = record(&row.automation)?;
    let text = |name: &str| automation.get(name).and_then(Value::as_str).map(str::to_owned);
    Reply::json(&Schedule {
        cron: text("cron").filter(|cron| !py_strip(cron).is_empty()),
        schedule_enabled: automation.get("schedule_enabled").is_none_or(json::truthy),
        next_run_at: text("next_run_at"),
        schedule_input: text("schedule_input").unwrap_or_default(),
        triggers: texts(&automation, "triggers")?,
        allowed_tools: texts(&automation, "allowed_tools")?,
    })
}
