//! A person's own price catalogues.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written, body::text, moment, new_id,
    text::py_strip,
};
use serde::Serialize;

pub struct NewCatalog {
    name: String,
    description: Option<String>,
    currency: String,
}

impl Input for NewCatalog {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let code =
            |value: &serde_json::Value| text(3, 3)(value).filter(|code| code.bytes().all(|b| b.is_ascii_alphabetic()));
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            description: fields.get("description", text(0, usize::MAX))?.optional(),
            currency: fields.get("currency", code)?.required()?.to_ascii_uppercase(),
        })
    }
}

#[derive(Serialize)]
struct Catalog<'a> {
    id: &'a str,
    name: &'a str,
    description: Option<&'a str>,
    currency: &'a str,
    source: &'a str,
    created_by: Option<&'a str>,
    item_count: i64,
    created_at: String,
    updated_at: String,
}

pub async fn create(_: Ctx, user: Principal, new: NewCatalog, mut change: Change) -> Result<Written, Stop> {
    let name = py_strip(&new.name);
    let lower = name.to_lowercase();
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))")
        .bind(format!("oe_costs_catalog:{lower}"))
        .execute(change.db())
        .await?;
    let taken: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_costs_catalog WHERE lower(name) = $1 LIMIT 1")
        .bind(&lower)
        .fetch_optional(change.db())
        .await?;
    if taken.is_some() {
        return Err(Stop::Forward("a name in use is refused in the reader's language"));
    }
    let row = new_id();
    let (created_at, updated_at): (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_costs_catalog ",
        "(id, created_at, updated_at, name, description, currency, source, created_by) ",
        "SELECT $1, t, t, $2, $3, $4, 'manual', $5 FROM clock_timestamp() t RETURNING ",
        moment!("created_at"),
        ", ",
        moment!("updated_at")
    ))
    .bind(&row)
    .bind(name)
    .bind(&new.description)
    .bind(&new.currency)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&Catalog {
        id: &row,
        name,
        description: new.description.as_deref(),
        currency: &new.currency,
        source: "manual",
        created_by: Some(&user.id),
        item_count: 0,
        created_at,
        updated_at,
    })?
    .created();
    Ok(change.done(reply, History::Silent("catalogues keep no history"), Events::Silent("a new one is not announced")))
}

pub struct ChangedCatalog {
    name: Option<String>,
    description: Option<Option<String>>,
    currency: Option<String>,
}

impl Input for ChangedCatalog {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let code =
            |value: &serde_json::Value| text(3, 3)(value).filter(|code| code.bytes().all(|b| b.is_ascii_alphabetic()));
        // Python stores a name or currency of `null` into a column that takes none, and fails.
        let given = |field: Option<Option<String>>| match field {
            Some(None) => Err(Stop::Forward("Python fails on a null")),
            other => Ok(other.flatten()),
        };
        Ok(Self {
            name: given(fields.get("name", text(1, 255))?.sent())?,
            description: fields.get("description", text(0, usize::MAX))?.sent(),
            currency: given(fields.get("currency", code)?.sent())?.map(|code| code.to_ascii_uppercase()),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    name: String,
    description: Option<String>,
    currency: String,
    source: String,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
}

pub async fn update(ctx: Ctx, user: Principal, new: ChangedCatalog, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("catalog_id")?;
    // The name lock comes first, as in `create`, so that two writers meet in one order.
    let name = new.name.as_deref().map(py_strip);
    if let Some(name) = name {
        if name.is_empty() {
            return Err(Stop::Forward("a blank name is stored as Python stores it"));
        }
        sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))")
            .bind(format!("oe_costs_catalog:{}", name.to_lowercase()))
            .execute(change.db())
            .await?;
    }
    let held: Option<Held> = sqlx::query_as(concat!(
        "SELECT name, description, currency, source, created_by::text AS created_by, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_costs_catalog WHERE id = $1 FOR UPDATE"
    ))
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let held = held
        .filter(|held| user.is_admin() || held.created_by.as_deref() == Some(user.id.as_str()))
        .ok_or(Stop::Forward("Python says there is no such catalogue"))?;
    if let Some(name) = name {
        let taken: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM oe_costs_catalog WHERE lower(name) = $1 AND id <> $2 LIMIT 1")
                .bind(name.to_lowercase())
                .bind(id)
                .fetch_optional(change.db())
                .await?;
        if taken.is_some() {
            return Err(Stop::Forward("a name in use is refused in the reader's language"));
        }
    }
    if new.currency.as_ref().is_some_and(|currency| *currency != held.currency) {
        let priced: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_costs_item WHERE catalog_id = $1)")
            .bind(id)
            .fetch_one(change.db())
            .await?;
        if priced {
            return Err(Stop::Forward("Python refuses to relabel priced items"));
        }
    }
    let mut update = Update::new("oe_costs_catalog");
    let name = name.map_or_else(|| held.name.clone(), str::to_owned);
    update.set("name", &held.name, name.clone());
    let description = new.description.unwrap_or_else(|| held.description.clone());
    update.set("description", &held.description, description.clone());
    let currency = new.currency.unwrap_or_else(|| held.currency.clone());
    update.set("currency", &held.currency, currency.clone());
    let updated_at = update.run(id, change.db()).await?.unwrap_or(held.updated_at);
    let item_count: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_costs_item WHERE catalog_id = $1 AND is_active")
            .bind(id)
            .fetch_one(change.db())
            .await?;
    let reply = Reply::json(&Catalog {
        id,
        name: &name,
        description: description.as_deref(),
        currency: &currency,
        source: &held.source,
        created_by: held.created_by.as_deref(),
        item_count,
        created_at: held.created_at,
        updated_at,
    })?;
    Ok(change.done(reply, History::Silent("catalogues keep no history"), Events::Silent("a change is not announced")))
}
