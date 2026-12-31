//! Sending a record through an approval route, as far as other modules start one:
//! `ApprovalRouteService.start_instance` for a record without an amount.

use serde::Serialize;
use serde_json::{Map, json};

use crate::{Activity, Change, Entry, Event, History, Principal, Stop, moment, new_id};

/// The answer about an approval that has just begun, so no step is skipped or decided.
#[derive(Debug, Serialize)]
pub struct Started {
    pub id: String,
    route_id: String,
    target_kind: &'static str,
    target_id: String,
    current_step_ordinal: i32,
    status: &'static str,
    started_at: String,
    completed_at: (),
    started_by: String,
    current_assignee_user_id: (),
    amount: (),
    amount_currency: (),
    skipped_step_ordinals: [(); 0],
    created_at: String,
    updated_at: String,
    step_states: [(); 0],
}

/// Start it. What Python would refuse is left to it: an unknown or retired route, one for records of
/// another kind or without steps, and a record with an approval that still runs.
pub async fn start(
    change: &mut Change,
    user: &Principal,
    route: &str,
    kind: &'static str,
    target: &str,
) -> Result<(Started, History, Event), Stop> {
    let fits: Option<bool> =
        sqlx::query_scalar("SELECT is_active AND target_kind = $2 FROM oe_approval_routes_route WHERE id = $1")
            .bind(route)
            .bind(kind)
            .fetch_optional(change.db())
            .await?;
    if fits != Some(true) {
        return Err(Stop::Forward("a route that Python refuses"));
    }
    let steps: Vec<i32> =
        sqlx::query_scalar("SELECT ordinal FROM oe_approval_routes_step WHERE route_id = $1 ORDER BY ordinal")
            .bind(route)
            .fetch_all(change.db())
            .await?;
    let first = *steps.first().ok_or(Stop::Forward("a route without steps"))?;
    let runs: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_approval_routes_instance \
         WHERE target_kind = $1 AND target_id = $2 AND status = 'pending')",
    )
    .bind(kind)
    .bind(target)
    .fetch_one(change.db())
    .await?;
    if runs {
        return Err(Stop::Forward("an approval still runs, which Python says"));
    }
    let id = new_id();
    let now: String = sqlx::query_scalar(concat!(
        "INSERT INTO oe_approval_routes_instance (id, created_at, updated_at, route_id, target_kind, target_id, \
         current_step_ordinal, status, started_at, started_by) \
         SELECT $1, t, t, $2, $3, $4, $5, 'pending', t, $6 FROM clock_timestamp() t RETURNING ",
        moment!("created_at")
    ))
    .bind(&id)
    .bind(route)
    .bind(kind)
    .bind(target)
    .bind(first)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;

    let mut metadata = Map::new();
    metadata.insert("route_id".into(), route.into());
    metadata.insert("target_kind".into(), kind.into());
    metadata.insert("target_id".into(), target.into());
    metadata.insert("step_count".into(), steps.len().into());
    metadata.insert("amount".into(), json!(null));
    metadata.insert("amount_currency".into(), json!(null));
    metadata.insert("amount_source".into(), "none".into());
    metadata.insert("applicable_step_ordinals".into(), json!(steps));
    metadata.insert("skipped_step_ordinals".into(), json!([]));
    let row = Activity {
        entity_type: "approval_instance",
        entity_id: id.clone(),
        action: "started",
        module: Some("approval_routes"),
        metadata,
    };
    let history = History::Full(Box::new(Entry { to: Some("pending".into()), ..Entry::of(row) }));
    let event = Event {
        name: "approval_routes.instance.started",
        source_module: "approval_routes",
        object: format!("approval_instance:{id}"),
        data: json!({
            "instance_id": id,
            "route_id": route,
            "target_kind": kind,
            "target_id": target,
            "step_count": steps.len(),
            "status": "pending",
        }),
    };
    let started = Started {
        id,
        route_id: route.into(),
        target_kind: kind,
        target_id: target.into(),
        current_step_ordinal: first,
        status: "pending",
        started_at: now.clone(),
        completed_at: (),
        started_by: user.id.clone(),
        current_assignee_user_id: (),
        amount: (),
        amount_currency: (),
        skipped_step_ordinals: [],
        created_at: now.clone(),
        updated_at: now,
        step_states: [],
    };
    Ok((started, history, event))
}
