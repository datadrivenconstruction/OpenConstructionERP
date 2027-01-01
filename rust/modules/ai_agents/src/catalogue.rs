//! The agents a project can switch on, with its settings, and the drafts nobody has looked at in time.

use oe_core::{
    Ctx, Fail, Found, Outcome, Principal, Reply, RuleSet, Severity, Stop, Texts, ask,
    json::truthy,
    stored::{Record, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

const TABLE: &str = "tables/agent_catalogue.json";
const TEXTS: &str = "core/validation/messages";
const TOKENS: i32 = 8_000;

/// What the checks need of `CatalogueSpec.to_dict`.
#[derive(Deserialize)]
struct Agent {
    name: String,
    default_config: Record,
}

/// The names of all agents of the catalogue.
pub(crate) fn names(ctx: &Ctx) -> Result<Vec<String>, Stop> {
    Ok(ctx.registry::<Vec<Agent>>(TABLE)?.iter().map(|agent| agent.name.clone()).collect())
}

#[derive(sqlx::FromRow)]
struct Setting {
    agent_name: String,
    enabled: bool,
    config: Stored<Value>,
    max_tokens_per_run: i32,
}

async fn settings(ctx: &Ctx, project: &str) -> Result<Vec<Setting>, Stop> {
    sqlx::query_as(
        "SELECT agent_name, enabled, config::text AS config, max_tokens_per_run FROM oe_ai_agents_project_setting \
         WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

/// `{**default_config, **config}`.
fn merged(default: &Record, setting: Option<&Setting>) -> Result<Record, Stop> {
    let mut config = default.clone();
    match setting.map(|setting| &setting.config.0) {
        Some(Value::Object(own)) => config.extend(own.clone()),
        Some(other) if truthy(other) => return Err(Stop::Forward("a configuration of another shape")),
        _ => {}
    }
    Ok(config)
}

#[derive(Serialize)]
struct Catalogue<'a> {
    project_id: &'a str,
    halted: bool,
    halt_reason: String,
    agents: Vec<Record>,
}

pub(crate) async fn of_project(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let settings = settings(&ctx, project).await?;
    let guard: Option<(bool, String)> =
        sqlx::query_as("SELECT halted, reason FROM oe_ai_agents_project_guard WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (halted, halt_reason) = guard.unwrap_or_default();
    let mut agents = Vec::new();
    // The rows as they are exported, so that every field keeps its place.
    for spec in ctx.registry::<Vec<Record>>(TABLE)?.iter() {
        let name = spec.get("name").and_then(Value::as_str);
        let setting = settings.iter().find(|setting| Some(setting.agent_name.as_str()) == name);
        let default = spec.get("default_config").and_then(Value::as_object);
        let config = merged(default.ok_or(Stop::Forward("an agent without a configuration"))?, setting)?;
        let mut agent = spec.clone();
        agent.insert("enabled".into(), setting.is_some_and(|setting| setting.enabled).into());
        agent.insert("config".into(), Value::Object(config));
        agent.insert("max_tokens_per_run".into(), setting.map_or(TOKENS, |setting| setting.max_tokens_per_run).into());
        agents.push(agent);
    }
    Reply::json(&Catalogue { project_id: project, halted, halt_reason, agents })
}

struct Waiting {
    id: String,
    title: String,
    age: i64,
    limit: i64,
}

struct Pending {
    drafts: Vec<Waiting>,
    texts: Texts,
}

static RULES: RuleSet<Pending> =
    RuleSet { name: "ai_agent_drafts", checks: &[("ai_agent_drafts.review_overdue", review_overdue)] };

fn review_overdue(pending: &Pending) -> Found {
    let mut found = Vec::new();
    for draft in pending.drafts.iter().filter(|draft| draft.age >= draft.limit) {
        let (days, limit) = (draft.age.to_string(), draft.limit.to_string());
        let values = [("title", draft.title.as_str()), ("days", &days), ("limit", &limit)];
        let message = pending.texts.say("ai_agent_drafts.review_overdue.fail", &values)?;
        found.push(Fail::said(message, &draft.id));
    }
    Ok(found)
}

/// How many days a draft may wait: `int(config["review_after_days"] or 7)`.
fn patience(config: &Record) -> Result<i64, Stop> {
    const ODD: Stop = Stop::Forward("a number of days in another spelling");
    match config.get("review_after_days") {
        None => Ok(7),
        Some(value) if !truthy(value) => Ok(7),
        Some(Value::String(text)) if text.bytes().all(|b| b.is_ascii_digit()) => text.parse().map_err(|_| ODD),
        Some(value) => value.as_i64().ok_or(ODD),
    }
}

#[derive(Serialize)]
struct Told {
    rule_id: String,
    severity: Severity,
    message: String,
    draft_id: String,
}

#[derive(Serialize)]
struct Checked {
    checked: usize,
    findings: Vec<Told>,
}

pub(crate) async fn validate_drafts(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let locale = ask::text(&ctx, "locale", 0, 12)?.unwrap_or("en");
    let settings = settings(&ctx, project).await?;
    let agents = ctx.registry::<Vec<Agent>>(TABLE)?;
    let rows: Vec<(String, String, String, i64)> = sqlx::query_as(
        "SELECT id, title, agent_name, floor(extract(epoch FROM clock_timestamp() - created_at) / 86400)::int8 \
         FROM oe_ai_agents_draft WHERE project_id = $1 AND status = 'pending' ORDER BY created_at DESC LIMIT 100",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut drafts = Vec::new();
    for (id, title, name, age) in rows {
        let Some(agent) = agents.iter().find(|agent| agent.name == name) else { continue };
        let setting = settings.iter().find(|setting| setting.agent_name == name);
        let limit = patience(&merged(&agent.default_config, setting)?)?;
        drafts.push(Waiting { id, title, age, limit });
    }
    let checked = drafts.len();
    let texts = Texts::open(&ctx.settings.registries, &ctx.state, TEXTS, locale)?;
    let findings = RULES.report(&ctx, locale, &Pending { drafts, texts })?.into_iter().map(|finding| Told {
        rule_id: finding.rule_id,
        severity: finding.severity,
        message: finding.message,
        draft_id: finding.element_ref,
    });
    let findings: Vec<Told> = findings.collect();
    Reply::json(&Checked { checked, findings })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn record(value: Value) -> Record {
        serde_json::from_value(value).unwrap()
    }

    fn setting(config: Value) -> Setting {
        Setting { agent_name: "a".into(), enabled: true, config: Stored(config), max_tokens_per_run: 1 }
    }

    #[test]
    fn the_project_overrides_the_default() {
        let default = record(json!({"b": 1, "a": 2}));
        let own = merged(&default, Some(&setting(json!({"c": 3, "b": null})))).unwrap();
        assert_eq!(serde_json::to_string(&own).unwrap(), r#"{"b":null,"a":2,"c":3}"#);
        assert_eq!(merged(&default, Some(&setting(json!(null)))).unwrap(), default);
        assert_eq!(merged(&default, None).unwrap(), default);
        assert!(merged(&default, Some(&setting(json!("x")))).is_err());
    }

    #[test]
    fn how_long_a_draft_may_wait() {
        for (config, days) in [
            (json!({}), 7),
            (json!({"review_after_days": 0}), 7),
            (json!({"review_after_days": 2}), 2),
            (json!({"review_after_days": "3"}), 3),
        ] {
            assert_eq!(patience(&record(config)).unwrap(), days);
        }
        assert!(patience(&record(json!({"review_after_days": "3 days"}))).is_err());
    }
}
