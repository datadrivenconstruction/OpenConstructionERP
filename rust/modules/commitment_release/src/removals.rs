//! Taking a link or a precondition off an item.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Entry, Events, History, Principal, Refusal, Reply, Stop, Written,
    stored::{Id, failed},
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::NAMED;

const ENDED: [&str; 2] = ["aborted", "transferred"];
/// Statuses that follow the linked documents: taking one away is judged by their amounts.
const RECOMPUTED: [&str; 5] = ["released", "partially_released", "committed", "closed", "re_release_required"];

fn refuse(ctx: &Ctx, status: StatusCode, code: &str) -> Stop {
    let key = format!("{}.{code}", NAMED.prefix);
    let said = ctx.texts("modules/commitment_release/messages").and_then(|texts| texts.say(&key, &[]));
    match said {
        Ok(message) => Refusal::new(status, json!({"code": code, "message_key": key, "message": message})).into(),
        Err(stop) => stop,
    }
}

#[derive(FromRow)]
struct Item {
    id: Id,
    status: String,
    owner_user_id: Option<Id>,
    created_by: Option<Id>,
}

/// The item of the path, locked for this change.
async fn item(ctx: &Ctx, change: &mut Change) -> Result<Item, Stop> {
    let found: Option<Item> = sqlx::query_as(
        "SELECT id, status, owner_user_id, created_by FROM oe_commitment_item \
          WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(ctx.id("item_id")?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    found.ok_or_else(|| NAMED.not_found(ctx, "item_not_found"))
}

fn removed(change: Change, item: &Item, action: &'static str, metadata: Value) -> Written {
    let metadata = match metadata {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    let row = Entry::of(Activity {
        entity_type: "commitment_item",
        entity_id: item.id.0.clone(),
        action,
        module: Some("commitment_release"),
        metadata,
    });
    change.done(Reply::empty(), History::Each(vec![row]), Events::Silent("Python publishes none here"))
}

pub async fn remove_link(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let item = item(&ctx, &mut change).await?;
    let theirs = [&item.owner_user_id, &item.created_by].iter().any(|id| id.as_ref().is_some_and(|id| id.0 == user.id));
    if !theirs && !ctx.holds(&user, "commitment.manage")? {
        return Err(refuse(&ctx, StatusCode::FORBIDDEN, "not_item_owner"));
    }
    if ENDED.contains(&item.status.as_str()) {
        return Err(refuse(&ctx, StatusCode::CONFLICT, "item_closed"));
    }
    let link: Option<(String, String, Id)> = sqlx::query_as(
        "SELECT id, kind, target_id FROM oe_commitment_link WHERE project_id = $1 AND item_id = $2 AND id = $3",
    )
    .bind(ctx.project()?)
    .bind(&item.id.0)
    .bind(ctx.id("link_id")?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (link, kind, target) = link.ok_or_else(|| NAMED.not_found(&ctx, "link_not_found"))?;
    if RECOMPUTED.contains(&item.status.as_str()) {
        return Err(Stop::Forward("Python recomputes the item from its documents"));
    }
    sqlx::query("DELETE FROM oe_commitment_link WHERE id = $1")
        .bind(&link)
        .execute(change.db())
        .await
        .map_err(failed)?;
    Ok(removed(change, &item, "link_removed", json!({"kind": kind, "document_id": target})))
}

#[derive(FromRow)]
struct Precondition {
    id: String,
    kind: String,
    ref_id: Option<String>,
    text: String,
    state: String,
}

pub async fn remove_precondition(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let reason = ctx.query("reason").unwrap_or_default();
    if reason.chars().count() > 2000 {
        return Err(Stop::Forward("a reason that is too long"));
    }
    let reason = reason.trim().to_owned();
    let item = item(&ctx, &mut change).await?;
    if ENDED.contains(&item.status.as_str()) {
        return Err(refuse(&ctx, StatusCode::CONFLICT, "item_closed"));
    }
    if item.status == "release_requested" {
        return Err(refuse(&ctx, StatusCode::CONFLICT, "release_pending"));
    }
    if reason.is_empty() {
        return Err(refuse(&ctx, StatusCode::UNPROCESSABLE_ENTITY, "rationale_required"));
    }
    let row: Option<Precondition> = sqlx::query_as(
        "SELECT id, kind, ref_id, text, state FROM oe_commitment_precondition \
          WHERE project_id = $1 AND item_id = $2 AND id = $3",
    )
    .bind(ctx.project()?)
    .bind(&item.id.0)
    .bind(ctx.id("precondition_id")?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let row = row.ok_or_else(|| NAMED.not_found(&ctx, "precondition_not_found"))?;
    sqlx::query("DELETE FROM oe_commitment_precondition WHERE id = $1")
        .bind(&row.id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let metadata = json!({"kind": row.kind, "ref": row.ref_id, "text": row.text, "state": row.state, "reason": reason});
    Ok(removed(change, &item, "precondition_removed", metadata))
}
