//! The companies, their sites and members, and the company picker state. A change that a validation
//! rule refuses is worded by Python.

mod project;
mod read;
mod write;

use std::sync::LazyLock;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};

/// The file `tax_ids.py` reads.
static TAX_IDS: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/entity_tax_ids.json"))
        .expect("valid JSON")
});

#[must_use]
pub fn module() -> Module {
    let company = Access::NoProject { permission: None, reason: "a company belongs to no project" };
    let country = Access::NoProject { permission: None, reason: "country data belongs to no project" };
    let permission = Some("legal_entities.manage");
    let manage = Access::NoProject { permission, reason: "a company belongs to no project" };
    Module::new("legal_entities")
        .get("list_entities", "/api/v1/legal-entities/entities/", Access::SignedIn, State::On, read::list)
        .get(
            "get_default_entity",
            "/api/v1/legal-entities/entities/default",
            Access::SignedIn,
            State::On,
            read::default_entity,
        )
        .get("get_entity", "/api/v1/legal-entities/entities/{entity_id}", company, State::On, read::get)
        .get(
            "get_project_entity",
            "/api/v1/legal-entities/projects/{project_id}/entity",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            project::get,
        )
        .write_body(
            "assign_project_entity",
            Method::PUT,
            "/api/v1/legal-entities/projects/{project_id}/entity",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            project::assign,
        )
        .write_body(
            "create_entity",
            Method::POST,
            "/api/v1/legal-entities/entities/",
            Access::Permission("legal_entities.manage"),
            State::On,
            write::create_entity,
        )
        .write_body(
            "update_entity",
            Method::PATCH,
            "/api/v1/legal-entities/entities/{entity_id}",
            manage,
            State::On,
            write::update_entity,
        )
        .get("ui_state", "/api/v1/legal-entities/ui-state", Access::SignedIn, State::On, ui_state)
        .get("list_members", "/api/v1/legal-entities/entities/{entity_id}/members/", company, State::On, list_members)
        .get("tax_schemes", "/api/v1/legal-entities/tax-schemes/{country_code}", country, State::On, tax_schemes)
        .write(
            "delete_entity",
            Method::DELETE,
            "/api/v1/legal-entities/entities/{entity_id}",
            manage,
            State::On,
            write::delete_entity,
        )
        .write_body(
            "create_branch",
            Method::POST,
            "/api/v1/legal-entities/entities/{entity_id}/branches/",
            manage,
            State::On,
            write::create_branch,
        )
        .write_body(
            "update_branch",
            Method::PATCH,
            "/api/v1/legal-entities/entities/{entity_id}/branches/{branch_id}",
            manage,
            State::On,
            write::update_branch,
        )
        .write(
            "delete_branch",
            Method::DELETE,
            "/api/v1/legal-entities/entities/{entity_id}/branches/{branch_id}",
            manage,
            State::On,
            write::delete_branch,
        )
}

#[derive(Serialize)]
struct UiState {
    active_entity_count: i64,
    multi_company: bool,
    my_entity_ids: Vec<Id>,
    default_entity_id: Option<Id>,
}

async fn ui_state(ctx: Ctx, user: Principal) -> Outcome {
    let active: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_legal_entities_entity WHERE is_active")
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let default: Option<(Id,)> = sqlx::query_as("SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1")
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let mine: Vec<(Id,)> =
        sqlx::query_as("SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id::text = $1")
            .bind(&user.id)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&UiState {
        active_entity_count: active,
        multi_company: active >= 2,
        my_entity_ids: mine.into_iter().map(|(id,)| id).collect(),
        default_entity_id: default.map(|(id,)| id),
    })
}

#[derive(sqlx::FromRow, Serialize)]
struct Member {
    id: Id,
    legal_entity_id: Id,
    user_id: Id,
    role: String,
    email: String,
    full_name: String,
}

#[derive(Serialize)]
struct Members {
    items: Vec<Member>,
    any_members: bool,
}

async fn list_members(ctx: Ctx, _: Principal) -> Outcome {
    let entity = ctx.id("entity_id")?;
    let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_legal_entities_entity WHERE id::text = $1)")
        .bind(entity)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    if !known {
        return Err(Stop::Forward("no such company, which Python says"));
    }
    let items: Vec<Member> = sqlx::query_as(
        "SELECT m.id, m.legal_entity_id, m.user_id, m.role, COALESCE(u.email, '') AS email, \
         COALESCE(u.full_name, '') AS full_name FROM oe_legal_entities_member m \
         JOIN oe_users_user u ON u.id = m.user_id WHERE m.legal_entity_id::text = $1 ORDER BY u.full_name, u.email",
    )
    .bind(entity)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let any_members: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_legal_entities_member)")
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Members { items, any_members })
}

#[derive(Serialize)]
struct Scheme<'a> {
    scheme: &'a str,
    pattern: Option<&'a str>,
    example: &'a str,
    mandatory_on_invoice: bool,
    legal_reference: &'a str,
}

#[derive(Serialize)]
struct Schemes<'a> {
    country_code: &'a str,
    schemes: Vec<Scheme<'a>>,
}

async fn tax_schemes(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ctx.word("country_code")?;
    if !asked.is_ascii() {
        return Err(Stop::Forward("a country code whose capitals are Python's"));
    }
    let code: String = py_strip(asked).to_ascii_uppercase().chars().take(2).collect();
    let rows = TAX_IDS["countries"][&code]["schemes"].as_array().filter(|rows| !rows.is_empty());
    let other = json!({"scheme": "other", "mandatory_on_invoice": false});
    let rows: Vec<&Value> = rows.map_or_else(|| vec![&other], |rows| rows.iter().collect());
    let schemes = rows
        .into_iter()
        .map(|row| Scheme {
            scheme: row["scheme"].as_str().unwrap_or(""),
            pattern: row["pattern"].as_str(),
            example: row["example"].as_str().unwrap_or(""),
            mandatory_on_invoice: row["mandatory_on_invoice"].as_bool().unwrap_or(false),
            legal_reference: row["legal_reference"].as_str().unwrap_or(""),
        })
        .collect();
    Reply::json(&Schemes { country_code: &code, schemes })
}

/// Python's truth of a JSON value.
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(fields) => !fields.is_empty(),
    }
}
