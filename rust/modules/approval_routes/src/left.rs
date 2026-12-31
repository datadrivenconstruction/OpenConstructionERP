//! Renaming, pausing and removing a route. New steps and every refusal stay in Python.

use oe_core::{
    Activity, Change, Ctx, Events, Field, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{flag, stripped},
    stored::failed,
};
use serde_json::{Map, Value, json};

use crate::{template, with_steps};

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");

/// `RouteUpdate` without `steps`: those rewrite the steps after checks of their modes and bands.
pub(crate) struct RoutePatch {
    name: Option<String>,
    is_active: Option<bool>,
}

impl Input for RoutePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if !matches!(fields.get("steps", |_| None::<()>)?, Field::Absent | Field::Null) {
            return Err(Stop::Forward("Python rewrites the steps of a route"));
        }
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional()?,
            is_active: fields.get("is_active", flag)?.optional()?,
        })
    }
}

/// Lock a route that may be changed: there is one, and it is no preset.
async fn locked(change: &mut Change, id: &str) -> Result<(), Stop> {
    let preset: Option<bool> =
        sqlx::query_scalar("SELECT system_key IS NOT NULL FROM oe_approval_routes_route WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if preset.ok_or(REFUSED)? {
        return Err(REFUSED);
    }
    Ok(())
}

fn logged(id: String, action: &'static str, metadata: Map<String, Value>) -> History {
    History::Rows(vec![Activity {
        entity_type: "approval_route",
        entity_id: id,
        action,
        module: Some("approval_routes"),
        metadata,
    }])
}

pub(crate) async fn update_route(
    ctx: Ctx,
    user: Principal,
    input: RoutePatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("route_id")?;
    locked(&mut change, id).await?;
    let row = template(&ctx, &user, id).await?;
    let mut row = with_steps(&ctx, vec![row]).await?.pop().ok_or(REFUSED)?;
    let mut update = Update::new("oe_approval_routes_route");
    let mut changed = Map::new();
    if let Some(name) = input.name
        && name != row.name
    {
        changed.insert("name".to_string(), json!({ "from": row.name, "to": name }));
        update.put("name", name.clone(), "");
        row.name = name;
    }
    if let Some(active) = input.is_active
        && active != row.is_active
    {
        changed.insert("is_active".to_string(), json!({ "from": row.is_active, "to": active }));
        update.put("is_active", active, "");
        row.is_active = active;
    }
    let history = if let Some(updated_at) = update.run(id, change.db()).await? {
        row.updated_at = updated_at;
        logged(id.to_string(), "updated", changed)
    } else {
        History::Silent("Python logs nothing when nothing differs")
    };
    Ok(change.done(Reply::json(&row)?, history, Events::Silent("Python publishes none")))
}

pub(crate) async fn delete_route(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("route_id")?;
    locked(&mut change, id).await?;
    template(&ctx, &user, id).await?;
    let used: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_approval_routes_instance WHERE route_id = $1)")
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if used {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_approval_routes_route WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let history = logged(id.to_string(), "deleted", Map::new());
    Ok(change.done(Reply::nothing(), history, Events::Silent("Python publishes none")))
}
