//! A bill is started, renamed, or removed, and a section is added to it. Each publishes an event.

use http::StatusCode;
use oe_core::{
    Audit, Change, Ctx, Event, Events, Fields as Sent, History, Input, Principal, Refusal, Reply, Stop, Update,
    Written,
    body::{flag, id, one_of, record, stripped},
    json::dumps,
    new_id,
};
use serde_json::{Map, Value, json};

use crate::{access, bills, log, positions, stored::object};

const UNRECORDED: &str = "Python writes no row of the platform history for this change";

pub(crate) fn event(name: &'static str, bill: &str, data: Value) -> Event {
    Event { name, source_module: "oe_boq", object: format!("boq:{bill}"), data }
}

/// A name or a description that `strip_dangerous_html` leaves as it is.
fn plain(text: String) -> Result<String, Stop> {
    if text.contains(['<', '=']) {
        return Err(Stop::Forward("a text that Python may clean"));
    }
    Ok(text)
}

/// A `tax_date` in one of the shapes Python reads, for days every month has. A blank one is none.
fn tax_day(text: &str) -> Result<Option<&str>, Stop> {
    if text.is_empty() {
        return Ok(None);
    }
    let digits = |part: &str, length: usize| part.len() == length && part.bytes().all(|b| b.is_ascii_digit());
    let within = |part: &str, most: u32| digits(part, 2) && part.parse::<u32>().is_ok_and(|n| (1..=most).contains(&n));
    let parts: Vec<&str> = text.split('-').collect();
    let year = |part: &str| digits(part, 4) && part.starts_with(['1', '2']);
    let readable = match parts.as_slice() {
        [y] => year(y),
        [y, part] => year(y) && (within(part, 12) || matches!(*part, "Q1" | "Q2" | "Q3" | "Q4")),
        [y, month, day] => year(y) && within(month, 12) && within(day, 28),
        _ => false,
    };
    if readable { Ok(Some(text)) } else { Err(Stop::Forward("a tax date Python judges")) }
}

pub(crate) struct NewBill {
    project: String,
    name: String,
    description: String,
    estimate_type: Option<String>,
    base_date: Option<String>,
    tax_date: Option<String>,
}

impl Input for NewBill {
    fn read(_: &Ctx, fields: &Sent) -> Result<Self, Stop> {
        if fields.get("tax_rate", |value| Some(value.clone()))?.optional().is_some() {
            return Err(Stop::Forward("a tax rate, which a bill does not store"));
        }
        let tax_date = fields.get("tax_date", stripped(0, 20))?.optional();
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: plain(fields.get("name", stripped(1, 255))?.required()?)?,
            description: plain(fields.get("description", stripped(0, 5000))?.or(String::new())?)?,
            estimate_type: fields.get("estimate_type", stripped(0, 50))?.optional(),
            base_date: fields.get("base_date", stripped(0, 20))?.optional(),
            tax_date: tax_date.as_deref().map(tax_day).transpose()?.flatten().map(str::to_owned),
        })
    }
}

/// Python names who started a bill in a step of its own, after the bill is there.
pub(crate) async fn started_by(change: &mut Change, bill: &str, user: &Principal) -> Result<(), Stop> {
    sqlx::query("UPDATE oe_boq_boq SET created_by = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(&user.id)
        .bind(bill)
        .execute(change.db())
        .await?;
    Ok(())
}

pub(crate) async fn create(_: Ctx, user: Principal, new: NewBill, mut change: Change) -> Result<Written, Stop> {
    let bill = new_id();
    sqlx::query(
        "INSERT INTO oe_boq_boq (id, created_at, updated_at, project_id, name, description, status, estimate_type, \
         is_locked, base_date, tax_date, metadata) \
         SELECT $1, t, t, $2, $3, $4, 'draft', $5, false, $6, $7, \
         '{\"display_columns\": [\"ordinal\", \"description\", \"unit\", \"quantity\", \"unit_rate\", \"total\"]}'::json \
         FROM clock_timestamp() t",
    )
    .bind(&bill)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.estimate_type)
    .bind(&new.base_date)
    .bind(&new.tax_date)
    .execute(change.db())
    .await?;
    started_by(&mut change, &bill, &user).await?;
    let details = Map::from_iter([
        ("name".to_owned(), Value::from(new.name.clone())),
        ("project_id".to_owned(), Value::from(new.project.clone())),
    ]);
    change
        .audit(&Audit {
            action: "create",
            entity_type: "boq",
            entity_id: Some(bill.clone()),
            details,
            ..Audit::default()
        })
        .await?;
    let entry = log::Entry {
        action: "boq_created",
        target_type: "boq",
        target_id: Some(bill.clone()),
        description: format!("Created BOQ '{}'", new.name),
    };
    log::log(&mut change, &user, &bill, entry).await?;
    let reply = bills::told(change.db(), &bill).await?.created();
    let created = event("boq.boq.created", &bill, json!({"boq_id": bill, "project_id": new.project}));
    Ok(change.done(reply, History::Silent(UNRECORDED), Events::Send(vec![created])))
}

pub(crate) struct Changes {
    name: Option<String>,
    description: Option<String>,
    status: Option<String>,
    metadata: Option<Map<String, Value>>,
    tax_included: Option<bool>,
    estimate_type: Option<Option<String>>,
    base_date: Option<Option<String>>,
    tax_date: Option<Option<String>>,
}

/// A field of a column that takes no null, which Python would fail on in its own way.
fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Sent) -> Result<Self, Stop> {
        if fields.get("tax_rate", |value| Some(value.clone()))?.optional().is_some() {
            return Err(Stop::Forward("a tax rate, which a bill does not store"));
        }
        let status = one_of(&["draft", "final", "archived"]);
        let tax_date = match fields.get("tax_date", stripped(0, 20))?.sent() {
            Some(Some(text)) => Some(tax_day(&text)?.map(str::to_owned)),
            sent => sent,
        };
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?.sent())?.map(plain).transpose()?,
            description: filled(fields.get("description", stripped(0, 5000))?.sent())?.map(plain).transpose()?,
            status: filled(fields.get("status", status)?.sent())?,
            metadata: filled(fields.get("metadata", record)?.sent())?,
            tax_included: fields.get("tax_included_in_prices", flag)?.optional(),
            estimate_type: fields.get("estimate_type", stripped(0, 50))?.sent(),
            base_date: fields.get("base_date", stripped(0, 20))?.sent(),
            tax_date,
        })
    }
}

#[derive(sqlx::FromRow)]
struct Kept {
    status: String,
    is_locked: bool,
    metadata: Option<String>,
}

pub(crate) async fn update(ctx: Ctx, user: Principal, new: Changes, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let kept: Option<Kept> =
        sqlx::query_as("SELECT status, is_locked, metadata::text AS metadata FROM oe_boq_boq WHERE id = $1 FOR UPDATE")
            .bind(bill)
            .fetch_optional(change.db())
            .await?;
    let kept = kept.ok_or(Stop::Forward("the bill is gone"))?;
    if kept.is_locked && new.status.as_ref().is_some_and(|status| *status != kept.status) {
        return Err(Stop::Forward("Python translates this refusal"));
    }

    let mut update = Update::new("oe_boq_boq");
    let mut fields: Vec<&str> = Vec::new();
    for (column, value) in [("name", new.name), ("description", new.description), ("status", new.status)] {
        if let Some(value) = value {
            update.put(column, value, "");
            fields.push(column);
        }
    }
    let dates = [("estimate_type", new.estimate_type), ("base_date", new.base_date), ("tax_date", new.tax_date)];
    for (column, value) in dates {
        if let Some(value) = value {
            update.put(column, value, "");
            fields.push(column);
        }
    }
    let mut metadata = None;
    if new.metadata.is_some() || new.tax_included.is_some() {
        // The kept keys keep their places and the new ones follow, which is the order Python answers.
        let mut merged = object(kept.metadata.as_deref())?;
        merged.extend(new.metadata.unwrap_or_default());
        if let Some(included) = new.tax_included {
            merged.insert("tax_included_in_prices".to_owned(), Value::Bool(included));
        }
        let merged_value = Value::Object(merged.clone());
        if !oe_core::stored::alike(&merged_value) {
            return Err(Stop::Forward("a number Python writes another way"));
        }
        update.put("metadata", dumps(&merged_value), "::text::json");
        fields.push("metadata_");
        metadata = Some(merged);
    }
    update.run(bill, change.db()).await?;
    let reply = bills::told_with(change.db(), bill, metadata).await?;
    let events = if fields.is_empty() {
        Vec::new()
    } else {
        vec![event("boq.boq.updated", bill, json!({"boq_id": bill, "fields": fields}))]
    };
    Ok(change.done(reply, History::Silent(UNRECORDED), Events::Send(events)))
}

/// Whether removing the bill also has to change budgets or schedule activities, which Python does.
const TIED: &str = "SELECT \
     EXISTS (SELECT 1 FROM oe_finance_budget f WHERE f.project_id = b.project_id AND f.metadata->>'boq_id' = b.id) \
     OR EXISTS (SELECT 1 FROM oe_costmodel_budget_line l JOIN oe_boq_position p ON p.id = l.boq_position_id \
                 WHERE p.boq_id = b.id) \
     OR EXISTS (SELECT 1 FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id, \
                 oe_boq_position p WHERE s.project_id = b.project_id AND p.boq_id = b.id \
                 AND strpos(a.boq_position_ids::text, p.id) > 0) \
     FROM oe_boq_boq b WHERE b.id = $1";

/// A role without `boq.delete` may still remove its own bill. Which other roles hold the right is
/// left to Python.
pub(crate) async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let kept: Option<(Option<String>, bool, String)> =
        sqlx::query_as("SELECT created_by, is_locked, project_id FROM oe_boq_boq WHERE id = $1 FOR UPDATE")
            .bind(bill)
            .fetch_optional(change.db())
            .await?;
    let (author, locked, project) = kept.ok_or(Stop::Forward("the bill is gone"))?;
    if !(user.is_admin() || author.as_deref() == Some(user.id.as_str())) {
        return Err(Stop::Forward("the right to remove another's bill"));
    }
    if locked {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    let tied: bool = sqlx::query_scalar(TIED).bind(bill).fetch_one(change.db()).await?;
    if tied {
        return Err(Stop::Forward("budgets or activities that follow the bill"));
    }
    sqlx::query("DELETE FROM oe_boq_boq WHERE id = $1").bind(bill).execute(change.db()).await?;
    let deleted = event("boq.boq.deleted", bill, json!({"boq_id": bill, "project_id": project}));
    Ok(change.done(Reply::nothing(), History::Silent(UNRECORDED), Events::Send(vec![deleted])))
}

pub(crate) struct NewSection {
    ordinal: String,
    description: String,
    parent: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewSection {
    fn read(_: &Ctx, fields: &Sent) -> Result<Self, Stop> {
        Ok(Self {
            ordinal: fields.get("ordinal", stripped(1, 50))?.required()?,
            description: fields.get("description", stripped(0, 5000))?.or(String::new())?,
            parent: fields.get("parent_id", id)?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

/// The tiers from a line up to the top, itself included.
const TIERS: &str = "WITH RECURSIVE up (parent_id, tier) AS (\
     SELECT parent_id, 1 FROM oe_boq_position WHERE id = $1 AND boq_id = $2 \
     UNION ALL SELECT p.parent_id, up.tier + 1 FROM oe_boq_position p JOIN up ON p.id = up.parent_id \
     WHERE up.tier < 10) SELECT max(tier) FROM up";

pub(crate) async fn section(ctx: Ctx, user: Principal, new: NewSection, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let locked: Option<bool> = sqlx::query_scalar("SELECT is_locked FROM oe_boq_boq WHERE id = $1 FOR UPDATE")
        .bind(bill)
        .fetch_optional(change.db())
        .await?;
    if locked != Some(false) {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_boq_position WHERE boq_id = $1 AND ordinal = $2)")
            .bind(bill)
            .bind(&new.ordinal)
            .fetch_one(change.db())
            .await?;
    if taken {
        let detail = format!("Section with ordinal '{}' already exists in this BOQ", new.ordinal);
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    if let Some(parent) = &new.parent {
        let tiers: Option<i32> = sqlx::query_scalar(TIERS).bind(parent).bind(bill).fetch_one(change.db()).await?;
        // Python words both refusals, of a parent elsewhere and of a tree too deep.
        if tiers.is_none_or(|tiers| tiers >= 7) {
            return Err(Stop::Forward("a parent Python judges"));
        }
    }
    let section = new_id();
    sqlx::query(
        "INSERT INTO oe_boq_position (id, created_at, updated_at, boq_id, parent_id, ordinal, description, unit, \
         quantity, unit_rate, total, classification, source, cad_element_ids, validation_status, metadata, \
         sort_order, version) \
         SELECT $1, t, t, $2, $3, $4, $5, 'section', '0', '0', '0', '{}'::json, 'manual', '[]'::json, 'pending', \
         $6::text::json, (SELECT COALESCE(max(sort_order), -1) + 1 FROM oe_boq_position WHERE boq_id = $2), 0 \
         FROM clock_timestamp() t",
    )
    .bind(&section)
    .bind(bill)
    .bind(&new.parent)
    .bind(&new.ordinal)
    .bind(&new.description)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    let line = positions::read(change.db(), &section).await?;
    let reply = Reply::json(&line.shown()?)?.created();
    let created =
        event("boq.section.created", bill, json!({"section_id": section, "boq_id": bill, "ordinal": new.ordinal}));
    Ok(change.done(reply, History::Silent(UNRECORDED), Events::Send(vec![created])))
}
