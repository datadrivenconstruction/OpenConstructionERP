//! A person's own price catalogues.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written, body::text, moment, new_id,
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
    source: &'static str,
    created_by: &'a str,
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
        created_by: &user.id,
        item_count: 0,
        created_at,
        updated_at,
    })?
    .created();
    Ok(change.done(reply, History::Silent("catalogues keep no history"), Events::Silent("a new one is not announced")))
}
