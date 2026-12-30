//! Renaming, closing and deleting a match run. Every refusal is left to Python to word.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written, body::stripped, moment,
    projects, stored::failed,
};

use crate::Run;

const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));

pub struct Patch {
    name: Option<String>,
    source_label: Option<String>,
    status: Option<String>,
    notes: Option<Option<String>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A `null` for a column that takes none is skipped, as in Python.
        let status = fields.get("status", stripped(0, 255))?.optional();
        if status.as_deref().is_some_and(|status| status != "matched" && status != "closed") {
            return Err(Stop::Forward("a status Python refuses"));
        }
        Ok(Self {
            name: fields.get("name", stripped(0, 255))?.optional(),
            source_label: fields.get("source_label", stripped(0, 255))?.optional(),
            status,
            notes: fields.get("notes", stripped(0, usize::MAX))?.sent(),
        })
    }
}

struct Current {
    name: String,
    source_label: String,
    status: String,
    notes: Option<String>,
}

/// The run in the path, locked, if the user may open its project.
async fn current(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Current, Stop> {
    let row: Option<(String, String, String, String, Option<String>)> = sqlx::query_as(
        "SELECT project_id, name, source_label, status, notes FROM oe_cost_match_run WHERE id = $1 FOR UPDATE",
    )
    .bind(ctx.id("run_id")?)
    .fetch_optional(change.db())
    .await?;
    let (project, name, source_label, status, notes) = row.ok_or(Stop::Forward("no such run"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(Current { name, source_label, status, notes })
}

pub async fn update_run(ctx: Ctx, user: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let old = current(&ctx, &user, &mut change).await?;
    let id = ctx.id("run_id")?;
    let mut update = Update::new("oe_cost_match_run");
    if let Some(name) = new.name {
        update.set("name", &old.name, name);
    }
    if let Some(label) = new.source_label {
        update.set("source_label", &old.source_label, label);
    }
    if let Some(status) = new.status {
        update.set("status", &old.status, status);
    }
    if let Some(notes) = new.notes {
        update.set("notes", &old.notes, notes);
    }
    update.run(id, change.db()).await?;
    let run: Run = sqlx::query_as(runs!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&run)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_run(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    current(&ctx, &user, &mut change).await?;
    // Its lines and decisions go with it, by their foreign keys.
    sqlx::query("DELETE FROM oe_cost_match_run WHERE id = $1").bind(ctx.id("run_id")?).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
