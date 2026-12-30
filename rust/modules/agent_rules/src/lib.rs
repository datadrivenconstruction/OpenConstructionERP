//! The agent rules of the caller, their saved versions and their runs. A rule is its owner's alone.
//! The routes of one rule stay off: the role cases of the comparison expect every role to get an
//! answer, which a record of one owner cannot give.

use std::sync::LazyLock;

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, State, Stop, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, postgres::PgRow};

const READ: &str = "agent_rules.read";

/// What a rule can be built from, a copy of what Python names in its code; a unit test compares them.
static CATALOG: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("../catalog.json")).expect("valid JSON"));

async fn catalog(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&*CATALOG)
}

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject { permission: Some(READ), reason: "the handler answers only the owner of the rule" };
    Module::new("agent_rules")
        .get("list_rules", "/api/v1/agent-rules/", Access::Permission(READ), State::On, rules)
        .get("catalog", "/api/v1/agent-rules/catalog", Access::Permission(READ), State::On, catalog)
        .get("get_rule", "/api/v1/agent-rules/{rule_id}", own, State::Off, rule)
        .get("versions", "/api/v1/agent-rules/{rule_id}/versions", own, State::Off, versions)
        .get("runs", "/api/v1/agent-rules/{rule_id}/runs", own, State::Off, runs)
        .get("run_detail", "/api/v1/agent-rules/{rule_id}/runs/{run_id}", own, State::Off, run_detail)
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[derive(Serialize, FromRow)]
struct Rule {
    id: Id,
    project_id: Id,
    name: String,
    description: String,
    template_key: Option<String>,
    enabled: bool,
    version: i32,
    definition: Stored<Record>,
    trigger_type: String,
    trigger_event: Option<String>,
    next_run_at: Option<String>,
    last_run_at: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! rule_rows {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.name, s.description, s.template_key, s.enabled, s.version, ",
            "s.definition::text AS definition, s.trigger_type, s.trigger_event, ",
            moment!("s.next_run_at"),
            " AS next_run_at, ",
            moment!("s.last_run_at"),
            " AS last_run_at, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_agent_rules_rule s WHERE ",
            $rest
        )
    };
}

const RULES: &str = rule_rows!("s.owner_id = $1 ORDER BY s.created_at DESC LIMIT $2 OFFSET $3");
const RULE_COUNT: &str = "SELECT count(*) FROM oe_agent_rules_rule WHERE owner_id = $1";
const RULE: &str = rule_rows!("s.id = $1 AND s.owner_id = $2");

#[derive(Serialize, FromRow)]
struct Version {
    version: i32,
    name: String,
    definition: Stored<Record>,
    note: String,
    saved_by: Id,
    created_at: String,
}

const VERSIONS: &str = concat!(
    "SELECT s.version, s.name, s.definition::text AS definition, s.note, s.saved_by, ",
    moment!("s.created_at"),
    " AS created_at FROM oe_agent_rules_version s WHERE s.rule_id = $1 ORDER BY s.version DESC LIMIT $2 OFFSET $3"
);
const VERSION_COUNT: &str = "SELECT count(*) FROM oe_agent_rules_version WHERE rule_id = $1";

#[derive(Serialize, FromRow)]
struct Run {
    id: Id,
    rule_id: Id,
    version: i32,
    mode: String,
    trigger: String,
    status: String,
    window_days: Option<i32>,
    scanned: i32,
    matched: i32,
    proposed: i32,
    skipped: i32,
    results: Stored<Vec<Record>>,
    error: Option<Stored<Record>>,
    created_at: String,
    finished_at: Option<String>,
    #[sqlx(skip)]
    actions: Vec<Action>,
}

macro_rules! run_rows {
    ($results:literal, $rest:literal) => {
        concat!(
            "SELECT s.id, s.rule_id, s.version, s.mode, s.trigger, s.status, s.window_days, s.scanned, ",
            "s.matched, s.proposed, s.skipped, ",
            $results,
            " AS results, NULLIF(s.error::text, 'null') AS error, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.finished_at"),
            " AS finished_at FROM oe_agent_rules_run s WHERE ",
            $rest
        )
    };
}

// The list leaves the results out.
const RUNS: &str = run_rows!("'[]'", "s.rule_id = $1 ORDER BY s.created_at DESC LIMIT $2 OFFSET $3");
const RUN_COUNT: &str = "SELECT count(*) FROM oe_agent_rules_run WHERE rule_id = $1";
const RUN: &str = run_rows!("s.results::text", "s.id = $1 AND s.rule_id = $2");

#[derive(Serialize, FromRow)]
struct Action {
    id: Id,
    status: String,
    title: String,
    summary: Option<String>,
    action_type: String,
    target_entity_id: Option<String>,
}

const ACTIONS: &str = "SELECT id, status, title, summary, action_type, target_entity_id FROM oe_erp_chat_action \
    WHERE batch_id = 'rule-run:' || $1 ORDER BY created_at";

fn paging(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 200)
}

/// The rule of the path, when it is the caller's. Anything else is Python's to refuse.
async fn owned(ctx: &Ctx, user: &Principal) -> Result<Rule, Stop> {
    let row: Option<Rule> =
        sqlx::query_as(RULE).bind(ctx.id("rule_id")?).bind(&user.id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("Python words this refusal"))
}

async fn page<T>(ctx: &Ctx, key: &str, count: &'static str, sql: &'static str) -> Result<Listed<T>, Stop>
where
    T: Send + Unpin + for<'r> FromRow<'r, PgRow>,
{
    let PageQuery { limit, offset } = paging(ctx)?;
    let total: i64 = sqlx::query_scalar(count).bind(key).fetch_one(&ctx.pool).await?;
    let items = sqlx::query_as(sql).bind(key).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Ok(Listed { items, total, offset, limit })
}

async fn rules(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&page::<Rule>(&ctx, &user.id, RULE_COUNT, RULES).await?)
}

async fn rule(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&owned(&ctx, &user).await?)
}

async fn versions(ctx: Ctx, user: Principal) -> Outcome {
    let rule = owned(&ctx, &user).await?;
    Reply::json(&page::<Version>(&ctx, &rule.id.0, VERSION_COUNT, VERSIONS).await?)
}

async fn runs(ctx: Ctx, user: Principal) -> Outcome {
    let rule = owned(&ctx, &user).await?;
    Reply::json(&page::<Run>(&ctx, &rule.id.0, RUN_COUNT, RUNS).await?)
}

async fn run_detail(ctx: Ctx, user: Principal) -> Outcome {
    let rule = owned(&ctx, &user).await?;
    let row: Option<Run> =
        sqlx::query_as(RUN).bind(ctx.id("run_id")?).bind(&rule.id.0).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    row.actions = sqlx::query_as(ACTIONS).bind(&row.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row)
}
