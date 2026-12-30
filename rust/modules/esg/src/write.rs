//! Correcting a reading. Recording and deleting one publish an event before the commit, which stays
//! in Python. Every refusal is left to Python to word.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{amount, record, stripped},
    json,
    num::Num,
    projects,
    stored::{self, Record, failed},
};
use serde_json::Value;

use crate::{ENTRY, Entry};

/// The metrics Python measures in percent.
const PERCENT: [&str; 4] =
    ["waste_recycled_pct", "local_labour_pct", "audits_passed_pct", "subcontractor_prequalified_pct"];

pub struct Changes {
    value: Option<Num>,
    target: Option<Option<Num>>,
    note: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let value = match fields.get("value", amount)?.sent() {
            Some(None) => return Err(Stop::Forward("a reading that is null")),
            sent => sent.flatten(),
        };
        let metadata = match fields.get("metadata", record)?.sent() {
            Some(None) => return Err(Stop::Forward("metadata that is null")),
            sent => sent.flatten(),
        };
        if metadata.as_ref().is_some_and(|map| map.keys().any(|key| key.trim() != key)) {
            return Err(Stop::Forward("a key Python may strip"));
        }
        Ok(Self {
            value,
            target: fields.get("target", amount)?.sent(),
            note: fields.get("note", stripped(0, 2000))?.sent(),
            metadata,
        })
    }
}

/// Python words the refusal of a value below zero or of more than 100 percent.
fn in_range(number: Num, metric: &str) -> Result<(), Stop> {
    let over = PERCENT.contains(&metric) && number.compare(Num::new(100, 0))?.is_gt();
    if number.is_negative() || over { Err(Stop::Forward("a reading out of range")) } else { Ok(()) }
}

pub async fn update_entry(ctx: Ctx, user: Principal, new: Changes, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let row: Option<(String, String, Option<String>)> =
        sqlx::query_as("SELECT project_id, metric_key, metadata::text FROM oe_esg_entry WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, metric, stored_metadata) = row.ok_or(Stop::Forward("no such reading"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let mut update = Update::new("oe_esg_entry");
    if let Some(value) = new.value {
        in_range(value, &metric)?;
        update.put("value", value.to_string(), "::text::numeric");
    }
    if let Some(target) = new.target {
        if let Some(target) = target {
            in_range(target, &metric)?;
        }
        update.put("target", target.map(|number| number.to_string()), "::text::numeric");
    }
    if let Some(note) = new.note {
        update.put("note", note, "");
    }
    if let Some(incoming) = new.metadata {
        let mut merged: Record = stored_metadata
            .as_deref()
            .and_then(stored::read)
            .ok_or(Stop::Forward("stored metadata of another shape"))?;
        merged.extend(incoming);
        update.put("metadata", json::dumps(&Value::Object(merged)), "::text::json");
    }
    update.run(id, change.db()).await?;
    let entry: Entry = sqlx::query_as(ENTRY).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&entry)?;
    Ok(change.done(reply, History::Silent("Python keeps none"), Events::Silent("a correction publishes no event")))
}
