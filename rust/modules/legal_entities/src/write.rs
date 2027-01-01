//! A company and its sites. A body with a finding that refuses it is left to Python to word, and so
//! is everything about who belongs to a company. None of these changes keeps history or publishes.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Update, Written,
    body::{flag, record, text},
    json::dumps,
    new_id,
    stored::{Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::read::one;

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("legal entities keep no history of this"),
        Events::Silent("and this change publishes no event"),
    )
}

pub(crate) fn missing(detail: &'static str) -> Stop {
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
pub(crate) struct Branch {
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

pub(crate) const BRANCHES: &str = concat!(
    "SELECT id, legal_entity_id, code, name, country_code, subdivision_code, address::text AS address, is_active, ",
    oe_core::moment!("created_at"),
    " AS created_at, ",
    oe_core::moment!("updated_at"),
    " AS updated_at FROM oe_legal_entities_branch"
);

async fn stored(change: &mut Change, id: &str) -> Result<Branch, Stop> {
    let sql = format!("{BRANCHES} WHERE id = $1");
    sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(id).fetch_one(change.db()).await.map_err(failed)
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
        address: new.address.clone(),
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
    let reply = Reply::json(&stored(&mut change, &id).await?)?.ordered_as(&new.address)?.created();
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
    let old: Branch = sqlx::query_as(sqlx::AssertSqlSafe(format!("{BRANCHES} WHERE id = $1")))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .filter(|branch: &Branch| branch.legal_entity_id == entity)
        .ok_or_else(|| missing("Branch not found"))?;
    let sent = new.address.clone();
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
    let reply = Reply::json(&stored(&mut change, id).await?)?.ordered_as(&sent)?;
    Ok(done(change, reply))
}

// ── Companies ────────────────────────────────────────────────────────

/// The bank account as it is stored.
fn bank(value: &Value) -> Option<Value> {
    let sent = value.as_object()?;
    let mut kept = Map::new();
    for (name, most) in [("holder", 200), ("iban", 64), ("bic", 20), ("bank_name", 200)] {
        let Some(part) = sent.get(name) else { continue };
        let part = part.as_str().filter(|part| part.chars().count() <= most)?;
        let mut part = py_strip(part).to_owned();
        if name == "iban" {
            part = part.is_ascii().then(|| part.replace(' ', "").to_ascii_uppercase())?;
        }
        if !part.is_empty() {
            kept.insert(name.to_owned(), Value::from(part));
        }
    }
    Some(if kept.is_empty() { Value::Null } else { Value::Object(kept) })
}

/// `clean`: no blank rows, the first value of each scheme, trimmed.
fn tax_ids(value: &Value) -> Option<Value> {
    let sent = value.as_array().filter(|rows| rows.len() <= 10)?;
    let mut kept: Vec<Value> = Vec::new();
    let mut seen: Vec<String> = Vec::new();
    for row in sent {
        let row = row.as_object()?;
        let scheme = row.get("scheme")?.as_str().filter(|s| (1..=32).contains(&s.chars().count()))?;
        let value = match row.get("value") {
            None => "",
            Some(value) => value.as_str().filter(|v| v.chars().count() <= 100)?,
        };
        let scheme = py_strip(scheme);
        let scheme = scheme.is_ascii().then(|| scheme.to_ascii_lowercase())?;
        let value = py_strip(value);
        if !scheme.is_empty() && !value.is_empty() && !seen.contains(&scheme) {
            kept.push(serde_json::json!({"scheme": scheme, "value": value}));
            seen.push(scheme);
        }
    }
    Some(Value::Array(kept))
}

const FINDING: Stop = Stop::Forward("a company with a finding, which Python words");

/// The answer with every JSON column in the order Python holds it in.
fn as_sent(mut reply: Reply, columns: &Value) -> Result<Reply, Stop> {
    for value in columns.as_object().into_iter().flat_map(Map::values) {
        reply = reply.ordered_as(value)?;
    }
    Ok(reply)
}

fn currency(value: &str) -> bool {
    value.len() == 3 && value.bytes().all(|b| b.is_ascii_uppercase())
}

/// The fields a company shares between entering and changing it: what was sent, as it is stored.
fn details(fields: &Fields, columns: &mut Map<String, Value>) -> Result<(), Stop> {
    for (name, most) in [("registration_number", 100), ("tax_id", 100)] {
        if let Some(sent) = fields.get(name, text(0, most))?.sent() {
            columns.insert(name.to_owned(), Value::from(sent));
        }
    }
    for (name, most) in [("legal_name", 255), ("invoice_prefix", 32), ("default_signatory", 255)] {
        if let Some(sent) = fields.get(name, text(0, most))?.sent() {
            let kept = sent.as_deref().map(py_strip).filter(|value| !value.is_empty());
            columns.insert(name.to_owned(), Value::from(kept));
        }
    }
    if let Some(sent) = fields.get("address", address)?.sent() {
        columns.insert("address".to_owned(), sent.unwrap_or(Value::Null));
    }
    if let Some(sent) = fields.get("bank", bank)?.sent() {
        columns.insert("bank".to_owned(), sent.unwrap_or(Value::Null));
    }
    // A logo that is sent is an image Python checks.
    if let Some(sent) = fields.get("logo_data_url", |value| value.as_str().map(str::to_owned))?.sent() {
        if sent.is_some_and(|logo| !logo.is_empty()) {
            return Err(Stop::Forward("a logo, which Python checks"));
        }
        columns.insert("logo_data_url".to_owned(), Value::Null);
    }
    Ok(())
}

pub struct NewEntity {
    columns: Map<String, Value>,
    code: String,
    is_default: bool,
}

impl Input for NewEntity {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let entity_code = py_strip(&fields.get("code", text(1, 32))?.required()?).to_owned();
        let name = py_strip(&fields.get("name", text(1, 255))?.required()?).to_owned();
        let country_code = upper(fields.get("country_code", text(2, 2))?.required()?)?.ok_or(FINDING)?;
        let region = fields.get("subdivision_code", text(0, 6))?.optional().map(upper).transpose()?.flatten();
        let money = upper(fields.get("functional_currency", text(3, 3))?.required()?)?.ok_or(FINDING)?;
        let fine = code(&entity_code)
            && country(&country_code)
            && currency(&money)
            && region.as_deref().is_none_or(|value| subdivision(value, &country_code));
        if !fine {
            return Err(FINDING);
        }
        let is_default = fields.get("is_default", flag)?.or(false)?;
        let ids = fields.get("tax_ids", tax_ids)?.or(Value::Array(Vec::new()))?;
        let metadata = fields.get("metadata", record)?.or(Map::new())?;
        let Value::Object(mut columns) = serde_json::json!({
            "code": entity_code, "name": name, "country_code": country_code, "subdivision_code": region,
            "functional_currency": money, "tax_ids": ids, "is_active": fields.get("is_active", flag)?.or(true)?,
            "metadata": metadata,
        }) else {
            return Err(FINDING);
        };
        details(fields, &mut columns)?;
        Ok(Self { columns, code: entity_code, is_default })
    }
}

async fn taken(change: &mut Change, code: &str, but: &str) -> Result<(), Stop> {
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_legal_entities_entity WHERE code = $1 AND id::text <> $2)")
            .bind(code)
            .bind(but)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if taken { Err(Stop::Forward("a code that is taken, which Python says")) } else { Ok(()) }
}

async fn clear_default(change: &mut Change, but: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_legal_entities_entity SET is_default = false, updated_at = now() \
          WHERE is_default AND id::text <> $1",
    )
    .bind(but)
    .execute(change.db())
    .await?;
    Ok(())
}

pub async fn create_entity(_: Ctx, _: Principal, new: NewEntity, mut change: Change) -> Result<Written, Stop> {
    // Two first companies at once would both be the default.
    sqlx::query("SELECT pg_advisory_xact_lock(hashtext('oe_legal_entities_entity'))").execute(change.db()).await?;
    taken(&mut change, &new.code, "").await?;
    let first: bool = sqlx::query_scalar("SELECT NOT EXISTS (SELECT 1 FROM oe_legal_entities_entity)")
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let id = new_id();
    if new.is_default || first {
        clear_default(&mut change, &id).await?;
    }
    let mut columns = new.columns;
    columns.insert("id".to_owned(), Value::from(id.clone()));
    columns.insert("is_default".to_owned(), Value::from(new.is_default || first));
    let sent = Value::Object(columns);
    // An empty address or bank is stored as a JSON null, which is not the NULL of the column.
    sqlx::query(
        "INSERT INTO oe_legal_entities_entity (id, code, name, country_code, subdivision_code, functional_currency, \
                registration_number, tax_id, legal_name, address, tax_ids, invoice_prefix, default_signatory, bank, \
                logo_data_url, is_default, is_active, metadata, created_at, updated_at) \
         SELECT id, code, name, country_code, subdivision_code, functional_currency, registration_number, tax_id, \
                legal_name, coalesce(address, 'null'), tax_ids, invoice_prefix, default_signatory, \
                coalesce(bank, 'null'), logo_data_url, is_default, is_active, metadata, now(), now() \
           FROM json_populate_record(NULL::oe_legal_entities_entity, $1::text::json)",
    )
    .bind(dumps(&sent))
    .execute(change.db())
    .await?;
    let body = one(change.db(), &id).await?.ok_or(FINDING)?;
    Ok(done(change, as_sent(Reply::json(&body)?, &sent)?.created()))
}

pub struct ChangedEntity {
    columns: Map<String, Value>,
}

impl Input for ChangedEntity {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut columns = Map::new();
        for (name, least, most) in [("code", 1, 32), ("name", 1, 255)] {
            if let Some(sent) = fields.get(name, text(least, most))?.optional() {
                columns.insert(name.to_owned(), Value::from(sent));
            }
        }
        for (name, length) in [("country_code", 2), ("functional_currency", 3)] {
            if let Some(sent) = fields.get(name, text(length, length))?.optional().map(upper).transpose()?.flatten() {
                columns.insert(name.to_owned(), Value::from(sent));
            }
        }
        if let Some(sent) = fields.get("subdivision_code", text(0, 6))?.sent() {
            columns.insert("subdivision_code".to_owned(), Value::from(sent.map(upper).transpose()?.flatten()));
        }
        for name in ["is_default", "is_active"] {
            if let Some(sent) = fields.get(name, flag)?.optional() {
                columns.insert(name.to_owned(), Value::from(sent));
            }
        }
        if let Some(sent) = fields.get("tax_ids", tax_ids)?.optional() {
            columns.insert("tax_ids".to_owned(), sent);
        }
        if let Some(sent) = fields.get("metadata", record)?.optional() {
            columns.insert("metadata".to_owned(), Value::Object(sent));
        }
        details(fields, &mut columns)?;
        Ok(Self { columns })
    }
}

pub async fn update_entity(ctx: Ctx, _: Principal, new: ChangedEntity, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entity_id")?;
    let (old_code, old_country) = company(&mut change, id).await?;
    let (old_region, old_money, was_default): (Option<String>, String, bool) = sqlx::query_as(
        "SELECT subdivision_code, functional_currency, is_default FROM oe_legal_entities_entity WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let columns = new.columns;
    let sent = |name: &str| columns.get(name).and_then(Value::as_str);
    let new_code = sent("code").unwrap_or(&old_code);
    let new_country = sent("country_code").unwrap_or(&old_country);
    let region = match columns.get("subdivision_code") {
        Some(value) => value.as_str(),
        None => old_region.as_deref(),
    };
    let fine = code(new_code)
        && country(new_country)
        && currency(sent("functional_currency").unwrap_or(&old_money))
        && region.is_none_or(|value| subdivision(value, new_country));
    if !fine {
        return Err(FINDING);
    }
    if new_code != old_code {
        taken(&mut change, new_code, id).await?;
    }
    let default = columns.get("is_default").and_then(Value::as_bool);
    if default == Some(false) && was_default {
        let detail = "Make another company the default instead of clearing this one.";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    if default == Some(true) {
        clear_default(&mut change, id).await?;
    }
    // The time of the change moves only when something is different, as the ORM decides it.
    sqlx::query(
        "UPDATE oe_legal_entities_entity e SET (code, name, country_code, subdivision_code, functional_currency, \
                registration_number, tax_id, legal_name, address, tax_ids, invoice_prefix, default_signatory, bank, \
                logo_data_url, is_default, is_active, metadata, updated_at) = \
                (n.code, n.name, n.country_code, n.subdivision_code, n.functional_currency, n.registration_number, \
                 n.tax_id, n.legal_name, \
                 coalesce(n.address, CASE WHEN e.address IS NOT NULL THEN 'null' ELSE e.address END), n.tax_ids, \
                 n.invoice_prefix, n.default_signatory, \
                 coalesce(n.bank, CASE WHEN e.bank IS NOT NULL THEN 'null' ELSE e.bank END), \
                 n.logo_data_url, n.is_default, n.is_active, n.metadata, now()) \
           FROM (SELECT (json_populate_record(o, $2::text::json)).* FROM oe_legal_entities_entity o \
                  WHERE o.id = $1) n \
          WHERE e.id = $1 AND to_jsonb(n) IS DISTINCT FROM to_jsonb(e)",
    )
    .bind(id)
    .bind(dumps(&Value::Object(columns.clone())))
    .execute(change.db())
    .await?;
    let body = one(change.db(), id).await?.ok_or(FINDING)?;
    Ok(done(change, as_sent(Reply::json(&body)?, &Value::Object(columns))?))
}
