//! A company as `LegalEntityResponse` shows it: its sites, its counts and the findings on its tax ids.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    stored::{Record, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{
    TAX_IDS,
    write::{BRANCHES, Branch, missing},
};

const ODD: Stop = Stop::Forward("a company Rust does not read as Python does");

/// The row, then what the router counts for it.
const ENTITY: &str = concat!(
    "SELECT json_build_object('id', e.id, 'code', e.code, 'name', e.name, 'country_code', e.country_code, \
     'subdivision_code', e.subdivision_code, 'functional_currency', e.functional_currency, \
     'registration_number', e.registration_number, 'tax_id', e.tax_id, 'legal_name', e.legal_name, \
     'address', e.address, 'tax_ids', e.tax_ids, 'invoice_prefix', e.invoice_prefix, \
     'default_signatory', e.default_signatory, 'bank', e.bank, 'logo_data_url', e.logo_data_url, \
     'is_default', e.is_default, 'is_active', e.is_active, 'metadata_', e.metadata, 'branches', NULL, \
     'created_at', ",
    oe_core::moment!("e.created_at"),
    ", 'updated_at', ",
    oe_core::moment!("e.updated_at"),
    ")::text AS body, \
     (SELECT count(*) FROM oe_projects_project p WHERE p.status <> 'archived' AND (p.legal_entity_id = e.id \
       OR (p.legal_entity_id IS NULL \
           AND e.id = (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))) AS projects, \
     (SELECT count(*) FROM oe_legal_entities_member m WHERE m.legal_entity_id = e.id) AS members, \
     EXISTS (SELECT 1 FROM oe_finance_einvoice_settings s WHERE s.scope = 'entity:' || e.id::text) AS settings \
     FROM oe_legal_entities_entity e"
);

#[derive(sqlx::FromRow)]
struct Entity {
    body: String,
    projects: i64,
    members: i64,
    settings: bool,
}

/// `str(row.get("value") or "").strip()` of the first row under the scheme.
fn value_of<'a>(rows: &'a [Value], scheme: &str) -> Result<&'a str, Stop> {
    let held = rows.iter().find(|row| row.get("scheme").and_then(Value::as_str) == Some(scheme));
    match held.and_then(|row| row.get("value")) {
        None | Some(Value::Null) => Ok(""),
        Some(Value::String(text)) => Ok(py_strip(text)),
        Some(_) => Err(ODD),
    }
}

/// The value of the first row `clean` would keep.
fn first_clean(rows: &[Value]) -> Result<Option<&str>, Stop> {
    for row in rows.iter().filter(|row| row.is_object()) {
        let part = |name: &str| match row.get(name) {
            None | Some(Value::Null) => Ok(""),
            Some(Value::String(text)) => Ok(py_strip(text)),
            Some(_) => Err(ODD),
        };
        let (scheme, value) = (part("scheme")?, part("value")?);
        if !scheme.is_empty() && !value.is_empty() {
            return Ok(Some(value));
        }
    }
    Ok(None)
}

/// The primary identifier and the warnings of the schemes the country data names.
async fn tax(db: &mut PgConnection, body: &Record) -> Result<(String, Vec<Value>), Stop> {
    let country = body.get("country_code").and_then(Value::as_str).ok_or(ODD)?;
    if !country.is_ascii() {
        return Err(ODD);
    }
    let country_code = country.to_ascii_uppercase();
    let rows = body.get("tax_ids").and_then(Value::as_array).map_or(&[][..], Vec::as_slice);
    let schemes = TAX_IDS["countries"][&country_code]["schemes"].as_array().filter(|rows| !rows.is_empty());
    let named: Vec<(&str, Option<&str>, &str)> = match schemes {
        Some(schemes) => schemes
            .iter()
            .map(|s| (s["scheme"].as_str().unwrap_or(""), s["pattern"].as_str(), s["example"].as_str().unwrap_or("")))
            .collect(),
        None => vec![("other", None, "")],
    };
    let mut primary = None;
    let mut warnings = Vec::new();
    for (scheme, pattern, example) in named {
        let value = value_of(rows, scheme)?;
        if value.is_empty() {
            continue;
        }
        primary.get_or_insert(value);
        let Some(pattern) = pattern.filter(|pattern| !pattern.is_empty()) else { continue };
        if !value.is_ascii() {
            return Err(Stop::Forward("a tax id whose capitals and digits are Python's"));
        }
        let plain: String = value
            .chars()
            .filter(|c| !c.is_ascii_whitespace() && *c != '\u{b}')
            .collect::<String>()
            .to_ascii_uppercase();
        let fits: bool =
            sqlx::query_scalar("SELECT $1::text ~ $2::text").bind(&plain).bind(pattern).fetch_one(&mut *db).await?;
        if !fits {
            let hint = if example.is_empty() { String::new() } else { format!(" Expected like {example}.") };
            warnings.push(json!({
                "rule_id": "entity.tax_id_format",
                "severity": "warning",
                "field": format!("tax_ids.{scheme}"),
                "message": format!("{plain} does not match the {scheme} format for {country}.{hint}"),
            }));
        }
    }
    let primary = match primary {
        Some(found) => found.to_owned(),
        None => match first_clean(rows)? {
            Some(found) => found.to_owned(),
            None => py_strip(body.get("tax_id").and_then(Value::as_str).unwrap_or("")).to_owned(),
        },
    };
    Ok((primary, warnings))
}

async fn shown(db: &mut PgConnection, row: Entity) -> Result<Record, Stop> {
    let mut body: Record = serde_json::from_str(&row.body).map_err(|_| ODD)?;
    let id = body.get("id").and_then(Value::as_str).ok_or(ODD)?.to_owned();
    let sql = format!("{BRANCHES} WHERE legal_entity_id = $1 ORDER BY code");
    let branches: Vec<Branch> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(&id).fetch_all(&mut *db).await.map_err(failed)?;
    body.insert("branches".to_owned(), serde_json::to_value(branches).map_err(|_| ODD)?);
    if body.get("tax_ids").is_none_or(|ids| !crate::truthy(ids)) {
        body.insert("tax_ids".to_owned(), json!([]));
    }
    if body.get("metadata_").is_none_or(|held| !held.is_object()) {
        return Err(ODD);
    }
    let (primary, warnings) = tax(db, &body).await?;
    body.insert("primary_tax_id".to_owned(), json!(primary));
    body.insert("project_count".to_owned(), json!(row.projects));
    body.insert("member_count".to_owned(), json!(row.members));
    body.insert("has_own_einvoice_settings".to_owned(), json!(row.settings));
    body.insert("warnings".to_owned(), Value::Array(warnings));
    Ok(body)
}

pub(crate) async fn one(db: &mut PgConnection, id: &str) -> Result<Option<Record>, Stop> {
    let sql = format!("{ENTITY} WHERE e.id = $1");
    let row: Option<Entity> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(id).fetch_optional(&mut *db).await.map_err(failed)?;
    match row {
        Some(row) => shown(db, row).await.map(Some),
        None => Ok(None),
    }
}

#[derive(Serialize)]
struct Entities {
    items: Vec<Record>,
    total: usize,
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ctx.query("include_inactive").unwrap_or_default();
    let all = matches!(py_strip(asked).to_ascii_lowercase().as_str(), "1" | "true" | "yes" | "on" | "t" | "y");
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let sql = format!("{ENTITY} WHERE $1 OR e.is_active ORDER BY e.code");
    let rows: Vec<Entity> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(all).fetch_all(&mut *db).await.map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        items.push(shown(&mut db, row).await?);
    }
    let total = items.len();
    Reply::json(&Entities { items, total })
}

pub(crate) async fn default_entity(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let id: Option<String> =
        sqlx::query_scalar("SELECT id::text FROM oe_legal_entities_entity WHERE is_default LIMIT 1")
            .fetch_optional(&mut *db)
            .await?;
    let found = match id {
        Some(id) => one(&mut db, &id).await?,
        None => None,
    };
    Reply::json(&found)
}

pub(crate) async fn get(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("entity_id")?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    Reply::json(&one(&mut db, id).await?.ok_or_else(|| missing("Legal entity not found"))?)
}
