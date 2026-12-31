//! Writes of a project rate: typing one, editing, deciding on moved source prices and removing.
//!
//! The rules run over the whole catalogue. A catalogue with any finding is left to Python, which
//! words it.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{amount, id, list, one_of, text},
    new_id,
    num::Num,
    projects,
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

use crate::{ITEMS, Item, Row, amount as stored_amount, deviation, fold, item, same};

const TYPES: [&str; 5] = ["work", "labor", "material", "equipment", "other"];
const UNSURE: Stop = Stop::Forward("Python judges this catalogue");

pub fn declare(module: Module) -> Module {
    let of_project = Access::Project { permission: Some("project_catalogue.write"), rule: Rule::Shared };
    let of_item = Access::NoProject {
        permission: Some("project_catalogue.write"),
        reason: "the handler checks the project of the rate",
    };
    let module = module
        .write_body(
            "create_item",
            Method::POST,
            "/api/v1/project-catalogue/projects/{project_id}/items",
            of_project,
            State::On,
            create_item,
        )
        .write_body(
            "sync_items",
            Method::POST,
            "/api/v1/project-catalogue/projects/{project_id}/items/sync",
            of_project,
            State::On,
            sync_items,
        )
        .write_body(
            "update_item",
            Method::PATCH,
            "/api/v1/project-catalogue/items/{item_id}",
            of_item,
            State::On,
            update_item,
        );
    module.write(
        "delete_item",
        Method::DELETE,
        "/api/v1/project-catalogue/items/{item_id}",
        of_item,
        State::On,
        delete_item,
    )
}

async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("item_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_project_catalogue_item WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_project_catalogue_item WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("a removed rate has no history");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}

/// A rate the column holds as it was sent.
fn rate(value: &Value) -> Option<Num> {
    let limit = Num::new(10_u128.pow(22), 0);
    let fits = |number: &Num| number.places() <= 4 && number.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_lt);
    amount(value).filter(fits)
}

struct New {
    code: String,
    description: String,
    unit: String,
    item_type: String,
    rate: Num,
    currency: String,
    note: String,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(1, 100))?.required()?,
            description: fields.get("description", text(1, 5000))?.required()?,
            unit: fields.get("unit", text(0, 20))?.or(String::new())?,
            item_type: fields.get("item_type", one_of(&TYPES))?.or("work".to_owned())?,
            rate: fields.get("rate", rate)?.or(Num::ZERO)?,
            currency: fields.get("currency", text(0, 10))?.or(String::new())?,
            note: fields.get("note", text(0, 2000))?.or(String::new())?,
        })
    }
}

struct Edit {
    code: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    item_type: Option<String>,
    rate: Option<Num>,
    currency: Option<String>,
    note: Option<String>,
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(1, 100))?.optional(),
            description: fields.get("description", text(1, 5000))?.optional(),
            unit: fields.get("unit", text(0, 20))?.optional(),
            item_type: fields.get("item_type", one_of(&TYPES))?.optional(),
            rate: fields.get("rate", rate)?.optional(),
            currency: fields.get("currency", text(0, 10))?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

fn code_of_money(sent: &str) -> Result<String, Stop> {
    let sent = py_strip(sent);
    if sent.is_ascii() { Ok(sent.to_ascii_uppercase()) } else { Err(UNSURE) }
}

async fn rows(change: &mut Change, user: &Principal, project: &str) -> Result<Vec<Row>, Stop> {
    let query = sqlx::query_as(ITEMS).bind(project).bind(&user.id).bind(user.is_admin());
    query.fetch_all(change.db()).await.map_err(failed)
}

/// The rate `id` as the list shows it, once no rule of the catalogue has anything to say.
async fn judged(change: &mut Change, user: &Principal, project: &str, id: &str) -> Result<Item, Stop> {
    let currency: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let currency = code_of_money(currency.as_deref().unwrap_or_default())?;
    let most = Num::new(10_u128.pow(12), 0);
    let fifty = Num::new(50, 0);
    let mut codes = HashSet::new();
    let mut wanted = None;
    for row in rows(change, user, project).await? {
        let read = |text: &str| Num::read(text)?.ok_or(UNSURE);
        let rate = read(&row.rate)?;
        let taken = row.source_rate.as_deref().map(read).transpose()?;
        let money = code_of_money(&row.currency)?;
        let code = fold(py_strip(&row.code))?;
        let far = deviation(rate, taken)?.is_some_and(|share| share.0.abs().compare(fifty).is_ok_and(|o| o.is_gt()));
        if rate.is_negative()
            || rate.compare(most)?.is_gt()
            || py_strip(&row.unit).is_empty()
            || money.is_empty() && rate.is_positive()
            || !code.is_empty() && !codes.insert(code)
            || !currency.is_empty() && !money.is_empty() && money != currency
            || far
        {
            return Err(UNSURE);
        }
        if row.id.0 == id {
            wanted = Some(row);
        }
    }
    item(wanted.ok_or(UNSURE)?, &HashMap::new())
}

fn silent(change: Change, reply: Reply) -> Written {
    let history = History::Silent("a project rate has no history");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

async fn create_item(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_project_catalogue_item (id, created_at, updated_at, project_id, code, description, unit, \
         item_type, rate, currency, note, source_type, source_label, source_code, source_currency, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8, $9, 'manual', '', '', '', $10 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(py_strip(&new.code))
    .bind(py_strip(&new.description))
    .bind(py_strip(&new.unit))
    .bind(&new.item_type)
    .bind(new.rate.to_string())
    .bind(code_of_money(&new.currency)?)
    .bind(&new.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let made = judged(&mut change, &user, project, &id).await?;
    let reply = Reply::json(&made)?.created();
    Ok(silent(change, reply))
}

/// The project of the rate in the path, if the user may open it. The rate is locked.
async fn owned<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<(&'a str, String), Stop> {
    let id = ctx.id("item_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_project_catalogue_item WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok((id, project))
}

#[derive(sqlx::FromRow)]
struct Stored {
    code: String,
    description: String,
    unit: String,
    item_type: String,
    rate: String,
    currency: String,
    note: String,
}

async fn update_item(ctx: Ctx, user: Principal, new: Edit, mut change: Change) -> Result<Written, Stop> {
    let (id, project) = owned(&ctx, &user, &mut change).await?;
    let old: Stored = sqlx::query_as(
        "SELECT code, description, unit, item_type, rate::text AS rate, currency, note \
         FROM oe_project_catalogue_item WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let currency = new.currency.as_deref().map(code_of_money).transpose()?;
    let mut update = Update::new("oe_project_catalogue_item");
    for (column, old, new) in [
        ("code", old.code, new.code),
        ("description", old.description, new.description),
        ("unit", old.unit, new.unit),
        ("item_type", old.item_type, new.item_type),
        ("note", old.note, new.note),
    ] {
        if let Some(new) = new.map(|new| py_strip(&new).to_owned()).filter(|new| *new != old) {
            update.put(column, new, "");
        }
    }
    if let Some(currency) = currency.filter(|currency| *currency != old.currency) {
        update.put("currency", currency, "");
    }
    if let Some(rate) = new.rate
        && !same(rate, stored_amount(Some(&old.rate))?)?
    {
        update.put("rate", rate.to_string(), "::text::numeric");
    }
    update.run(id, change.db()).await?;
    let kept = judged(&mut change, &user, &project, id).await?;
    // The lines that already carry this rate count towards the answer.
    let linked: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
         WHERE b.project_id = $1 AND p.metadata::json ->> 'project_catalogue_item_id' = $2)",
    )
    .bind(&project)
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if linked {
        return Err(Stop::Forward("a rate that prices bill lines"));
    }
    let reply = Reply::json(&kept)?;
    Ok(silent(change, reply))
}

struct Decision {
    take_source: bool,
    item_ids: Option<Vec<String>>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let action = fields.get("action", one_of(&["take_source", "keep_local"]))?.required()?;
        let item_ids = fields.get("item_ids", list(0, 2000, id))?.optional();
        Ok(Self { take_source: action == "take_source", item_ids })
    }
}

#[derive(Serialize)]
struct Synced {
    updated: usize,
    skipped: usize,
}

#[derive(sqlx::FromRow)]
struct Taken {
    id: String,
    rate: String,
    source_rate: Option<String>,
    current_rate: Option<String>,
    current_currency: String,
    found: bool,
}

/// Every rate of the project against its source row. A cost item the caller may not read is missing.
const AGAINST: &str = concat!(
    "SELECT t.id, t.rate::text AS rate, t.source_rate::text AS source_rate, \
     coalesce(c.rate, r.base_price) AS current_rate, coalesce(c.currency, r.currency, '') AS current_currency, \
     coalesce(c.is_active, r.is_active, false) AS found FROM oe_project_catalogue_item t \
     LEFT JOIN oe_costs_item c ON t.source_type = 'cost_item' AND c.id = t.source_id AND ",
    oe_core::visible_costs!("c", "$2", "$3"),
    " LEFT JOIN oe_catalog_resource r ON t.source_type = 'catalog_resource' AND r.id = t.source_id \
     WHERE t.project_id = $1 ORDER BY t.id FOR UPDATE OF t"
);

async fn sync_items(ctx: Ctx, user: Principal, sent: Decision, mut change: Change) -> Result<Written, Stop> {
    let rows: Vec<Taken> = sqlx::query_as(AGAINST)
        .bind(ctx.project()?)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let wanted: Option<HashSet<&str>> = sent.item_ids.as_ref().map(|ids| ids.iter().map(String::as_str).collect());
    let mut answer = Synced { updated: 0, skipped: 0 };
    for row in rows {
        if wanted.as_ref().is_some_and(|wanted| !wanted.contains(row.id.as_str())) {
            continue;
        }
        if !row.found {
            answer.skipped += 1;
            continue;
        }
        let current = stored_amount(row.current_rate.as_deref())?;
        let taken = row.source_rate.as_deref().map(|text| Num::read(text)?.ok_or(UNSURE)).transpose()?;
        let rate = Num::read(&row.rate)?.ok_or(UNSURE)?;
        // Nothing to decide: the source stands where it was taken, and the rate is kept or equals it.
        if let Some(taken) = taken
            && same(taken, current)?
            && (same(rate, taken)? || !sent.take_source)
        {
            answer.skipped += 1;
            continue;
        }
        let mut update = Update::new("oe_project_catalogue_item");
        if sent.take_source {
            update.put("rate", current.to_string(), "::text::numeric");
            update.put("currency", row.current_currency.clone(), "");
        }
        update.put("source_rate", current.to_string(), "::text::numeric");
        update.put("source_currency", row.current_currency, "");
        update.put("source_synced_at", "now".to_owned(), "::text::timestamptz");
        update.run(&row.id, change.db()).await?;
        answer.updated += 1;
    }
    let reply = Reply::json(&answer)?;
    Ok(silent(change, reply))
}
