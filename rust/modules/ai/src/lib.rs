//! What is kept about the AI features: the workspace settings, the assistant settings and the
//! estimate jobs of the signed-in user, listed and one by one.
//!
//! Which provider a request would reach is decided from stored keys and server settings, so those
//! reads stay with Python, as does everything that calls a model.

mod job;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    num::Num,
    projects,
    stored::{self, Fraction, Id, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

const SETTINGS: &str = "ai.settings.read";

/// The providers a workspace key can be given to: every one that is not run on own hardware.
const PROVIDERS: [&str; 19] = [
    "anthropic",
    "openai",
    "gemini",
    "kimi",
    "openrouter",
    "mistral",
    "groq",
    "deepseek",
    "together",
    "fireworks",
    "perplexity",
    "cohere",
    "ai21",
    "xai",
    "zhipu",
    "baidu",
    "yandex",
    "gigachat",
    "azure_openai",
];

#[must_use]
pub fn module() -> Module {
    let settings = Access::Permission(SETTINGS);
    // The estimates are the caller's own; a named project is checked by the handler.
    let estimate = Access::NoProject { permission: Some("ai.estimate"), reason: "only the caller's own jobs are read" };
    Module::new("ai")
        .shipped("list_ai_providers", "/api/v1/ai/providers/", Access::SignedIn)
        .or_anonymous()
        .shipped("list_ai_providers_bare", "/api/v1/ai/providers", Access::SignedIn)
        .or_anonymous()
        .get("get_tenant_settings", "/api/v1/ai/tenant-settings/", settings, State::On, tenant)
        .get("get_assistant_settings", "/api/v1/ai/assistant-settings/", settings, State::On, assistant)
        .get("list_estimate_jobs", "/api/v1/ai/estimates/", estimate, State::On, estimates)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get("get_estimate_job", "/api/v1/ai/estimate/{job_id}", estimate, State::On, job::job)
}

#[derive(FromRow)]
struct TenantRow {
    provider: String,
    model: String,
    azure_endpoint: String,
    azure_api_version: Option<String>,
    cost_cap_usd: Option<Fraction>,
    api_key_set: bool,
}

#[derive(Serialize)]
struct Tenant {
    provider: String,
    model: String,
    azure_endpoint: String,
    azure_api_version: String,
    cost_cap_usd: Option<Fraction>,
    api_key_set: bool,
    configured: bool,
    providers: [&'static str; 19],
}

async fn tenant(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<TenantRow> = sqlx::query_as(concat!(
        "SELECT provider, model, azure_endpoint, azure_api_version, cost_cap_usd::float8 AS cost_cap_usd, ",
        "COALESCE(api_key, '') <> '' AS api_key_set FROM oe_ai_tenant_settings WHERE scope = 'default'"
    ))
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.unwrap_or(TenantRow {
        provider: String::new(),
        model: String::new(),
        azure_endpoint: String::new(),
        azure_api_version: None,
        cost_cap_usd: None,
        api_key_set: false,
    });
    Reply::json(&Tenant {
        configured: !row.provider.is_empty() && row.api_key_set,
        provider: row.provider,
        model: row.model,
        azure_endpoint: row.azure_endpoint,
        azure_api_version: row.azure_api_version.filter(|v| !v.is_empty()).unwrap_or_else(|| "2024-10-21".into()),
        cost_cap_usd: row.cost_cap_usd,
        api_key_set: row.api_key_set,
        providers: PROVIDERS,
    })
}

/// The defaults with whatever the stored settings name instead.
fn normalised(stored: Option<&Value>) -> Value {
    let mut out = json!({
        "document_chat": {"model": "", "temperature": 0.2, "instructions": "", "allowed_actions": "all"},
        "ai_takeoff": {
            "model": "", "temperature": 0.0, "min_confidence": 0.7, "instructions": "", "default_profile_key": "",
            "label_tolerance_pct": 2.0, "require_calibration": true, "use_printed_scale": true,
            "page_scope": "current",
        },
    });
    for (block, fields) in out.as_object_mut().into_iter().flatten() {
        let Some(source) = stored.and_then(|raw| raw.get(block)) else { continue };
        for (key, value) in fields.as_object_mut().into_iter().flatten() {
            if let Some(given) = source.get(key).filter(|given| !given.is_null()) {
                value.clone_from(given);
            }
        }
    }
    out
}

async fn assistant(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<(Option<String>, Option<String>, String)> = sqlx::query_as(concat!(
        "SELECT config::text, history::text, updated_by FROM oe_ai_assistant_settings ",
        "WHERE scope = 'default'"
    ))
    .fetch_optional(&ctx.pool)
    .await?;
    let (config, history, updated_by) = row.unwrap_or_default();
    let read = |text: Option<String>| match text {
        None => Ok(None),
        Some(text) => stored::read::<Value>(&text).map(Some).ok_or(Stop::Forward("a stored value of another shape")),
    };
    let mut view = normalised(read(config)?.as_ref());
    let kept = match read(history)? {
        None | Some(Value::Null) => false,
        Some(Value::Array(items)) => !items.is_empty(),
        Some(_) => return Err(Stop::Forward("a stored history of another shape")),
    };
    view["can_undo"] = kept.into();
    view["updated_by"] = updated_by.into();
    view["action_levels"] = json!(["read_only", "measure", "measure_and_boq", "all"]);
    view["page_scopes"] = json!(["all", "selected", "current"]);
    Reply::json(&view)
}

struct Asked<'a> {
    project: Option<&'a str>,
    status: Option<&'a str>,
    limit: i64,
    offset: i64,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            // An empty value counts as none, as in Python.
            project: match ctx.query("project_id") {
                Some("") | None => None,
                _ => ask::id(ctx, "project_id")?,
            },
            status: ask::text(ctx, "status_filter", 0, 200)?.filter(|text| !text.is_empty()),
            limit: ask::whole(ctx, "limit", 0, 1_000_000)?.unwrap_or(20).clamp(1, 100),
            offset: ask::whole(ctx, "offset", 0, 1_000_000_000)?.unwrap_or(0),
        })
    }
}

#[derive(FromRow)]
struct JobRow {
    id: Id,
    project_id: Option<Id>,
    input_type: String,
    input_text: Option<String>,
    input_filename: Option<String>,
    status: String,
    result: Option<String>,
    model_used: Option<String>,
    tokens_used: i32,
    cost: Option<f64>,
    duration_ms: i32,
    error_message: Option<String>,
    created_at: String,
}

#[derive(Serialize)]
struct Job {
    id: Id,
    project_id: Option<Id>,
    input_type: String,
    input_text: Option<String>,
    input_filename: Option<String>,
    status: String,
    items_count: usize,
    currency: String,
    grand_total: Num,
    model_used: Option<String>,
    tokens_used: i32,
    cost_usd_estimate: Num,
    duration_ms: i32,
    error_message: Option<String>,
    created_at: String,
}

const JOBS: &str = concat!(
    "SELECT s.id, s.project_id, s.input_type, s.input_text, s.input_filename, s.status, s.result::text AS result, ",
    "s.model_used, s.tokens_used, s.cost_usd_estimate::float8 AS cost, s.duration_ms, s.error_message, ",
    moment!("s.created_at"),
    " AS created_at FROM oe_ai_estimate_job s WHERE s.user_id = $1 AND ($2::text IS NULL OR s.project_id = $2) ",
    "AND ($3::text IS NULL OR s.status = $3) ORDER BY s.created_at DESC, s.id DESC LIMIT $4 OFFSET $5"
);

/// Items, total and currency of a job, from the lines its result keeps.
fn summed(result: Option<&str>) -> Result<(usize, Num, String), Stop> {
    let (mut count, mut total, mut currency) = (0, Num::ZERO, String::new());
    let lines = match result {
        None => Value::Null,
        Some(text) => stored::read::<Value>(text).ok_or(Stop::Forward("a stored value of another shape"))?,
    };
    for line in lines.as_array().into_iter().flatten().filter_map(Value::as_object) {
        count += 1;
        let amount = match line.get("total") {
            Some(Value::Number(number)) => Num::read(&number.to_string())?,
            Some(Value::String(text)) if text.is_ascii() && !text.contains('_') => Num::read(text)?,
            Some(Value::String(_)) => return Err(Stop::Forward("digits only Python reads")),
            _ => None,
        };
        if let Some(amount) = amount {
            total = total.plus(amount)?;
        }
        if currency.is_empty()
            && let Some(Value::String(text)) = line.get("currency")
        {
            text.trim().clone_into(&mut currency);
        }
    }
    Ok((count, total.round_even(2)?, currency))
}

#[derive(Serialize)]
struct Jobs {
    items: Vec<Job>,
    total: i64,
    limit: i64,
    offset: i64,
}

async fn estimates(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    if let Some(project) = asked.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let total: i64 = sqlx::query_scalar(concat!(
        "SELECT count(*) FROM oe_ai_estimate_job WHERE user_id = $1 AND ($2::text IS NULL OR project_id = $2) ",
        "AND ($3::text IS NULL OR status = $3)"
    ))
    .bind(&user.id)
    .bind(asked.project)
    .bind(asked.status)
    .fetch_one(&ctx.pool)
    .await?;
    let rows: Vec<JobRow> = sqlx::query_as(JOBS)
        .bind(&user.id)
        .bind(asked.project)
        .bind(asked.status)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        let (items_count, grand_total, currency) = summed(row.result.as_deref())?;
        items.push(Job {
            id: row.id,
            project_id: row.project_id,
            input_type: row.input_type,
            input_text: row.input_text,
            input_filename: row.input_filename,
            status: row.status,
            items_count,
            currency,
            grand_total,
            model_used: row.model_used,
            tokens_used: row.tokens_used,
            cost_usd_estimate: Num::of_float(row.cost.unwrap_or(0.0))?,
            duration_ms: row.duration_ms,
            error_message: row.error_message,
            created_at: row.created_at,
        });
    }
    Reply::json(&Jobs { items, total, limit: asked.limit, offset: asked.offset })
}
