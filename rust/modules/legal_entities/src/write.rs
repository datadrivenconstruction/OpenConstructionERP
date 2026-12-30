//! Removing a company, and its sites. Answers that word a validation finding stay in Python, and so
//! does everything about who belongs to a company. None of these changes keeps history or publishes.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Update, Written,
    body::{flag, text},
    json::dumps,
    new_id,
    stored::{Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("legal entities keep no history of this"),
        Events::Silent("and this change publishes no event"),
    )
}

fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// The code and country of the company, locked until the change is through.
async fn company(change: &mut Change, id: &str) -> Result<(String, String), Stop> {
    sqlx::query_as("SELECT code, country_code FROM oe_legal_entities_entity WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| missing("Legal entity not found"))
}

pub async fn delete_entity(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entity_id")?;
    let (code, _) = company(&mut change, id).await?;
    // A project that names no company counts for the default one.
    let owned: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_projects_project p WHERE p.status <> 'archived' AND (p.legal_entity_id = $1 \
         OR (p.legal_entity_id IS NULL \
         AND $1 = (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if owned > 0 {
        let detail = format!("Legal entity {code} owns {owned} project(s); deactivate it instead.");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    // Sites and members go with it by the keys of the database.
    sqlx::query("DELETE FROM oe_legal_entities_entity WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

pub async fn delete_branch(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let entity = ctx.id("entity_id")?;
    let id = ctx.id("branch_id")?;
    company(&mut change, entity).await?;
    let deleted = sqlx::query("DELETE FROM oe_legal_entities_branch WHERE id = $1 AND legal_entity_id = $2")
        .bind(id)
        .bind(entity)
        .execute(change.db())
        .await?;
    if deleted.rows_affected() == 0 {
        return Err(missing("Branch not found"));
    }
    Ok(done(change, Reply::empty()))
}

// ── What a site may be ───────────────────────────────────────────────

/// A code of the shape the rules accept. Python words the finding about any other.
fn code(value: &str) -> bool {
    (1..=32).contains(&value.len()) && value.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

fn country(value: &str) -> bool {
    value.len() == 2 && value.bytes().all(|b| b.is_ascii_uppercase())
}

fn subdivision(value: &str, country: &str) -> bool {
    value.split_once('-').is_some_and(|(head, rest)| {
        head == country
            && (1..=3).contains(&rest.len())
            && rest.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
    })
}

/// `_upper`: trimmed capitals, and nothing for a blank.
fn upper(value: String) -> Result<Option<String>, Stop> {
    if !value.is_ascii() {
        return Err(Stop::Forward("capitals that are Python's"));
    }
    let value = py_strip(&value).to_ascii_uppercase();
    Ok((!value.is_empty()).then_some(value))
}

/// An address as it is stored: the parts that are not blank, or `null`.
fn address(value: &Value) -> Option<Value> {
    let sent = value.as_object()?;
    let mut kept = Map::new();
    for (name, most) in [("line1", 200), ("line2", 200), ("postcode", 20), ("city", 100)] {
        let Some(part) = sent.get(name) else { continue };
        let part = part.as_str().filter(|part| part.chars().count() <= most)?;
        let part = py_strip(part);
        if !part.is_empty() {
            kept.insert(name.to_owned(), Value::from(part));
        }
    }
    Some(if kept.is_empty() { Value::Null } else { Value::Object(kept) })
}

/// The site as it would be stored passes every rule without a finding, a warning included.
fn flawless(site: &Site, of_company: &str) -> Result<(), Stop> {
    let fine = code(&site.code)
        && country(&site.country_code)
        && site.subdivision_code.as_deref().is_none_or(|value| subdivision(value, &site.country_code))
        && site.country_code == of_company;
    if fine { Ok(()) } else { Err(Stop::Forward("a site with a finding, which Python words")) }
}

struct Site {
    code: String,
    name: String,
    country_code: String,
    subdivision_code: Option<String>,
    address: Value,
    is_active: bool,
}

#[derive(sqlx::FromRow, Serialize)]
struct Branch {
    id: String,
    legal_entity_id: String,
    code: String,
    name: String,
    country_code: String,
    subdivision_code: Option<String>,
    address: Option<Stored<Value>>,
    is_active: bool,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    warnings: [(); 0],
}

const BRANCH: &str = concat!(
    "SELECT id, legal_entity_id, code, name, country_code, subdivision_code, address::text AS address, is_active, ",
    oe_core::moment!("created_at"),
    " AS created_at, ",
    oe_core::moment!("updated_at"),
    " AS updated_at FROM oe_legal_entities_branch WHERE id = $1"
);

async fn stored(change: &mut Change, id: &str) -> Result<Branch, Stop> {
    sqlx::query_as(BRANCH).bind(id).fetch_one(change.db()).await.map_err(failed)
}

/// Whether another site of the company has the code. Python words that refusal.
async fn free(change: &mut Change, entity: &str, code: &str) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_legal_entities_branch WHERE legal_entity_id = $1 AND code = $2)",
    )
    .bind(entity)
    .bind(code)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if taken { Err(Stop::Forward("a code that is taken, which Python says")) } else { Ok(()) }
}

pub struct NewBranch {
    code: String,
    name: String,
    country_code: Option<String>,
    subdivision_code: Option<String>,
    address: Value,
    is_active: bool,
}

impl Input for NewBranch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let country = fields.get("country_code", text(2, 2))?.optional();
        let subdivision = fields.get("subdivision_code", text(0, 6))?.optional();
        Ok(Self {
            code: fields.get("code", text(1, 32))?.required()?,
            name: fields.get("name", text(1, 255))?.required()?,
            country_code: country.map(upper).transpose()?.flatten(),
            subdivision_code: subdivision.map(upper).transpose()?.flatten(),
            address: fields.get("address", address)?.optional().unwrap_or(Value::Null),
            is_active: fields.get("is_active", flag)?.or(true)?,
        })
    }
}

pub async fn create_branch(ctx: Ctx, _: Principal, new: NewBranch, mut change: Change) -> Result<Written, Stop> {
    let entity = ctx.id("entity_id")?;
    let (_, of_company) = company(&mut change, entity).await?;
    let site = Site {
        code: new.code,
        name: new.name,
        country_code: new.country_code.unwrap_or_else(|| of_company.clone()),
        subdivision_code: new.subdivision_code,
        address: new.address,
        is_active: new.is_active,
    };
    flawless(&site, &of_company)?;
    free(&mut change, entity, &site.code).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_legal_entities_branch (id, created_at, updated_at, legal_entity_id, code, name, \
         country_code, subdivision_code, address, is_active) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7::text::json, $8 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(entity)
    .bind(&site.code)
    .bind(&site.name)
    .bind(&site.country_code)
    .bind(&site.subdivision_code)
    .bind(dumps(&site.address))
    .bind(site.is_active)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&stored(&mut change, &id).await?)?.created();
    Ok(done(change, reply))
}

/// What was sent. A `null` leaves code, name, country and the switch as they are.
pub struct BranchChange {
    code: Option<String>,
    name: Option<String>,
    country_code: Option<String>,
    subdivision_code: Option<Option<String>>,
    address: Option<Value>,
    is_active: Option<bool>,
}

impl Input for BranchChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let country = fields.get("country_code", text(2, 2))?.optional();
        let subdivision = fields.get("subdivision_code", text(0, 6))?.sent();
        Ok(Self {
            code: fields.get("code", text(1, 32))?.optional(),
            name: fields.get("name", text(1, 255))?.optional(),
            country_code: country.map(upper).transpose()?.flatten(),
            subdivision_code: subdivision.map(|sent| sent.map(upper).transpose().map(Option::flatten)).transpose()?,
            address: fields.get("address", address)?.sent().map(|sent| sent.unwrap_or(Value::Null)),
            is_active: fields.get("is_active", flag)?.optional(),
        })
    }
}

pub async fn update_branch(ctx: Ctx, _: Principal, new: BranchChange, mut change: Change) -> Result<Written, Stop> {
    let entity = ctx.id("entity_id")?;
    let id = ctx.id("branch_id")?;
    let (_, of_company) = company(&mut change, entity).await?;
    let old: Branch = sqlx::query_as(BRANCH)
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .filter(|branch: &Branch| branch.legal_entity_id == entity)
        .ok_or_else(|| missing("Branch not found"))?;
    let old_address = old.address.map_or(Value::Null, |stored| stored.0);
    let site = Site {
        code: new.code.unwrap_or_else(|| old.code.clone()),
        name: new.name.unwrap_or_else(|| old.name.clone()),
        country_code: new.country_code.unwrap_or_else(|| old.country_code.clone()),
        subdivision_code: new.subdivision_code.unwrap_or_else(|| old.subdivision_code.clone()),
        address: new.address.unwrap_or_else(|| old_address.clone()),
        is_active: new.is_active.unwrap_or(old.is_active),
    };
    flawless(&site, &of_company)?;
    if site.code != old.code {
        free(&mut change, entity, &site.code).await?;
    }
    // Only a column that changes is written, and `updated_at` moves with it.
    let mut update = Update::new("oe_legal_entities_branch");
    update.set("code", &old.code, site.code);
    update.set("name", &old.name, site.name);
    update.set("country_code", &old.country_code, site.country_code);
    update.set("subdivision_code", &old.subdivision_code, site.subdivision_code);
    update.set("is_active", &old.is_active, site.is_active);
    if site.address != old_address {
        update.put("address", dumps(&site.address), "::text::json");
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&stored(&mut change, id).await?)?;
    Ok(done(change, reply))
}
