//! Deleting a set, and changing or deleting a deliverable of a requirement. Every refusal is left
//! to Python to word.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{id, stripped},
    moment, projects,
    stored::failed,
};
use serde_json::Value;

use crate::Deliverable;

const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));
const TYPES: [&str; 7] = ["model", "drawing", "schedule", "report", "cobie", "pset", "other"];

pub async fn delete_set(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let set = ctx.id("set_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_requirements_set WHERE id = $1 FOR UPDATE")
            .bind(set)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(Stop::Forward("no such set"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_requirements_set WHERE id = $1").bind(set).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// The deliverable in the path, locked, if it is of that requirement and the user may open the
/// project.
async fn deliverable<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<&'c str, Stop> {
    let requirement = ctx.id("requirement_id")?;
    let project: Option<String> = sqlx::query_scalar(
        "SELECT s.project_id FROM oe_requirements_item i \
         JOIN oe_requirements_set s ON s.id = i.requirement_set_id WHERE i.id = $1",
    )
    .bind(requirement)
    .fetch_optional(change.db())
    .await?;
    let project = project.ok_or(Stop::Forward("no such requirement"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    let id = ctx.id("deliverable_id")?;
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_requirement_deliverable WHERE id = $1 AND requirement_id = $2 FOR UPDATE")
            .bind(id)
            .bind(requirement)
            .fetch_optional(change.db())
            .await?;
    found.ok_or(Stop::Forward("no such deliverable"))?;
    Ok(id)
}

pub async fn delete_deliverable(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = deliverable(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_requirement_deliverable WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// The columns sent, each with its new value.
pub struct Patch {
    texts: Vec<(&'static str, Option<String>)>,
}

fn level(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 16)(value).filter(|text| allowed.contains(&text.as_str()))
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        if let Some(value) = fields.get("deliverable_type", level(&TYPES))?.sent() {
            texts.push(("deliverable_type", Some(value.ok_or(Stop::Forward("a type that is null"))?)));
        }
        if let Some(value) = fields.get("lod", level(&["100", "200", "300", "350", "400", "500"]))?.sent() {
            texts.push(("lod", value));
        }
        if let Some(value) = fields.get("loi", level(&["1", "2", "3", "4", "5"]))?.sent() {
            texts.push(("loi", value));
        }
        if let Some(value) = fields.get("due_milestone_id", id)?.sent() {
            texts.push(("due_milestone_id", value));
        }
        // Python reads a moment in more forms than are safe to repeat here; only clearing one is taken.
        for column in ["submitted_at", "accepted_at"] {
            if let Some(value) = fields.get(column, |_| None::<String>)?.sent() {
                texts.push((column, value));
            }
        }
        if let Some(value) = fields.get("notes", stripped(0, usize::MAX))?.sent() {
            texts.push(("notes", Some(value.ok_or(Stop::Forward("notes that are null"))?)));
        }
        Ok(Self { texts })
    }
}

pub async fn update_deliverable(ctx: Ctx, user: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let id = deliverable(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_requirement_deliverable");
    for (column, value) in new.texts {
        let cast = if column.ends_with("_at") { "::text::timestamptz" } else { "" };
        update.put(column, value, cast);
    }
    update.run(id, change.db()).await?;
    let row: Deliverable =
        sqlx::query_as(deliverables_of!("WHERE d.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row.derived())?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
