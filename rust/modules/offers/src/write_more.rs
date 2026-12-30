//! The role of a bill position in offers and the payment schedule a project starts its offers with.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{flag, id, one_of, text},
    json::dumps,
    projects,
    stored::failed,
};
use serde_json::{Map, Value, json};

const ROLES: [&str; 6] = ["base", "optional", "alternative", "provisional_sum", "lump_sum", "daywork_rate"];
const ALTERNATIVE: &str = "offer_alternative_of";
const SCHEDULE: &str = "offer_default_schedule";

pub fn declare(module: Module) -> Module {
    let access = |reason| Access::NoProject { permission: Some("boq.update"), reason };
    module
        .write_body(
            "set_position_role",
            Method::PATCH,
            "/api/v1/offers/positions/{position_id}/role",
            access("the handler checks the project of the bill"),
            State::On,
            set_role,
        )
        .write_body(
            "set_project_schedule",
            Method::PUT,
            "/api/v1/offers/project-schedule",
            access("the handler checks the project named in the body"),
            State::On,
            set_schedule,
        )
}

fn done(change: Change, body: &Value) -> Result<Written, Stop> {
    let reply = Reply::json(body)?;
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

/// The object a JSON column holds; a column with nothing in it is an empty one.
fn object(stored: Option<String>) -> Result<Map<String, Value>, Stop> {
    match stored.as_deref().map(serde_json::from_str) {
        None | Some(Ok(Value::Null)) => Ok(Map::new()),
        Some(Ok(Value::Object(object))) => Ok(object),
        _ => Err(Stop::Forward("stored metadata that is no object")),
    }
}

/// The row is written only when the metadata came to differ.
async fn keep(
    change: &mut Change,
    table: &'static str,
    id: &str,
    old: &Map<String, Value>,
    new: Map<String, Value>,
) -> Result<(), Stop> {
    let mut update = Update::new(table);
    if *old != new {
        update.put("metadata", dumps(&Value::Object(new)), "::text::json");
    }
    update.run(id, change.db()).await?;
    Ok(())
}

struct Role {
    role: String,
    alternative_of: Option<String>,
    by_others: Option<bool>,
}

impl Input for Role {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            role: fields.get("role", one_of(&ROLES))?.required()?,
            alternative_of: fields.get("alternative_of", text(0, 50))?.optional(),
            by_others: fields.get("by_others", flag)?.optional(),
        })
    }
}

const POSITION: &str = "SELECT b.project_id::text, p.metadata::text FROM oe_boq_position p \
                        JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = $1 FOR NO KEY UPDATE OF p";

async fn set_role(ctx: Ctx, user: Principal, new: Role, mut change: Change) -> Result<Written, Stop> {
    let position = ctx.id("position_id")?;
    let found: Option<(String, Option<String>)> =
        sqlx::query_as(POSITION).bind(position).fetch_optional(change.db()).await.map_err(failed)?;
    let (project, stored) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Position not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let old = object(stored)?;
    let mut meta = old.clone();
    meta.insert("offer_role".into(), json!(new.role));
    if new.role == "alternative" {
        meta.insert(ALTERNATIVE.into(), json!(new.alternative_of.unwrap_or_default()));
    } else {
        meta.shift_remove(ALTERNATIVE);
    }
    if let Some(by_others) = new.by_others {
        meta.insert("offer_by_others".into(), json!(by_others));
    }
    keep(&mut change, "oe_boq_position", position, &old, meta).await?;
    done(change, &json!({ "id": position, "role": new.role }))
}

struct Schedule {
    project: String,
    name: String,
}

impl Input for Schedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", text(0, 40))?.or(String::new())?,
        })
    }
}

const TEMPLATES: &str = "SELECT schedule_templates::text FROM oe_offers_settings WHERE key = 'default'";
const PROJECT: &str = "SELECT metadata::text FROM oe_projects_project WHERE id = $1 FOR NO KEY UPDATE";

/// Whether the company has a payment schedule of that name.
fn named(templates: Option<&str>, name: &str) -> bool {
    let list: Vec<Value> = templates.and_then(|text| serde_json::from_str(text).ok()).unwrap_or_default();
    list.iter().any(|template| template.get("name").and_then(Value::as_str) == Some(name))
}

async fn set_schedule(ctx: Ctx, user: Principal, new: Schedule, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    let stored: Option<String> = sqlx::query_scalar(PROJECT)
        .bind(&new.project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("Python words the refusal of an unknown project"))?;
    let settings: Option<Option<String>> =
        sqlx::query_scalar(TEMPLATES).fetch_optional(change.db()).await.map_err(failed)?;
    let templates = settings.ok_or(Stop::Forward("Python creates the company settings on first use"))?;
    if !new.name.is_empty() && !named(templates.as_deref(), &new.name) {
        return Err(Stop::Forward("Python words the refusal of a schedule in the caller's language"));
    }
    let old = object(stored)?;
    let mut meta = old.clone();
    meta.insert(SCHEDULE.into(), json!(new.name));
    keep(&mut change, "oe_projects_project", &new.project, &old, meta).await?;
    done(change, &json!({ "project_id": new.project, "name": new.name }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_schedule_is_found_by_its_whole_name() {
        let stored = Some(r#"[{"name": "Standard"}]"#);
        assert!(named(stored, "Standard") && !named(stored, "standard") && !named(None, "Standard"));
    }
}
