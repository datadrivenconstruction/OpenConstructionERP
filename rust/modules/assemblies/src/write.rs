//! Putting the components of an assembly in a new order. What Python refuses is left to Python.

use std::collections::HashSet;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Written,
    body::{id, list},
};
use serde_json::json;

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("assemblies.update"),
        reason: "the handler lets the owner of the assembly and an admin change it",
    };
    let path = "/api/v1/assemblies/{assembly_id}/reorder-components/";
    module.write_body("reorder_components", Method::POST, path, of, State::On, reorder)
}

struct Order(Vec<String>);

impl Input for Order {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("component_ids", list(1, 2000, id))?.required()?))
    }
}

async fn reorder(ctx: Ctx, user: Principal, new: Order, mut change: Change) -> Result<Written, Stop> {
    let assembly = ctx.id("assembly_id")?;
    let owner: Option<Option<String>> =
        sqlx::query_scalar("SELECT owner_id::text FROM oe_assemblies_assembly WHERE id = $1 FOR UPDATE")
            .bind(assembly)
            .fetch_optional(change.db())
            .await?;
    let owner = owner.ok_or(REFUSED)?;
    if user.role != "admin" && owner.as_deref() != Some(user.id.as_str()) {
        return Err(REFUSED);
    }
    let held: Vec<String> =
        sqlx::query_scalar("SELECT id FROM oe_assemblies_component WHERE assembly_id = $1 FOR UPDATE")
            .bind(assembly)
            .fetch_all(change.db())
            .await?;
    if held.iter().collect::<HashSet<_>>() != new.0.iter().collect::<HashSet<_>>() {
        return Err(REFUSED);
    }
    // One statement; the last place of an id that was sent twice wins, as in Python's loop.
    sqlx::query(
        "UPDATE oe_assemblies_component c SET sort_order = o.place, updated_at = clock_timestamp() \
         FROM (SELECT id, (max(at) - 1)::int AS place FROM unnest($1::text[]) WITH ORDINALITY AS u(id, at) \
         GROUP BY id) o WHERE c.id = o.id",
    )
    .bind(&new.0)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({"status": "ok", "assembly_id": assembly}))?;
    let history = History::Silent("Python keeps no history of the order");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
