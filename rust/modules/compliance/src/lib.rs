//! Compliance rules written by users: the caller's rules, one rule, and the sentences the builder knows.

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, State, ask, moment,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::json;
use sqlx::FromRow;

const PERMISSION: &str = "compliance.rule.read";

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject { permission: Some(PERMISSION), reason: "a rule belongs to its author" };
    Module::new("compliance")
        .get("list_rules", "/api/v1/compliance/dsl/rules", Access::Permission(PERMISSION), State::On, listed)
        .get("get_rule", "/api/v1/compliance/dsl/rules/{rule_pk}", own, State::On, one)
        .get("list_nl_patterns", "/api/v1/compliance/dsl/nl-patterns", Access::SignedIn, State::On, patterns)
}

macro_rules! rules {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.rule_id, t.name, t.severity, t.standard, t.description, t.definition_yaml, ",
            "t.owner_user_id, t.is_active, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_compliance_dsl_rule t WHERE ",
            $rest
        )
    };
}

#[derive(Serialize, FromRow)]
struct Row {
    id: Id,
    rule_id: String,
    name: String,
    severity: String,
    standard: String,
    description: Option<String>,
    definition_yaml: String,
    owner_user_id: Id,
    is_active: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Rules {
    total: i64,
    items: Vec<Row>,
}

/// A token that names a tenant of its own never gets here, so the tenant is the user.
async fn listed(ctx: Ctx, user: Principal) -> Outcome {
    let active = ask::flag(&ctx, "active_only")?.unwrap_or(false);
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    let total = sqlx::query_scalar(
        "SELECT count(*) FROM oe_compliance_dsl_rule WHERE tenant_id = $1 AND (is_active OR NOT $2)",
    )
    .bind(&user.id)
    .bind(active)
    .fetch_one(&ctx.pool)
    .await?;
    let items = sqlx::query_as(rules!(
        "t.tenant_id = $1 AND (t.is_active OR NOT $2) ORDER BY t.created_at DESC LIMIT $3 OFFSET $4"
    ))
    .bind(&user.id)
    .bind(active)
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Rules { total, items })
}

async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("rule_pk")?;
    let row: Option<Row> = sqlx::query_as(rules!("t.id = $1 AND t.tenant_id = $2"))
        .bind(id)
        .bind(&user.id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let Some(row) = row else {
        let detail = json!({
            "message": format!("Compliance DSL rule {id} not found."),
            "message_key": "compliance.dsl.not_found",
            "details": {},
        });
        return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
    };
    Reply::json(&row)
}

/// The sentences in the order they are tried, with how sure a match is.
const PATTERNS: [(&str, f64); 8] = [
    ("value_at_least", 0.92),
    ("value_greater_than", 0.9),
    ("value_less_than", 0.9),
    ("value_equals", 0.88),
    ("must_not_have", 0.88),
    ("count_at_least", 0.86),
    ("count_zero", 0.85),
    ("must_have", 0.9),
];

#[derive(Serialize)]
struct Pattern {
    pattern_id: &'static str,
    name_key: String,
    confidence: f64,
}

#[derive(Serialize)]
struct Patterns {
    items: Vec<Pattern>,
}

async fn patterns(_: Ctx, _: Principal) -> Outcome {
    let named = |(pattern_id, confidence)| Pattern {
        pattern_id,
        name_key: format!("compliance.nl.pattern.{pattern_id}"),
        confidence,
    };
    Reply::json(&Patterns { items: PATTERNS.into_iter().map(named).collect() })
}
