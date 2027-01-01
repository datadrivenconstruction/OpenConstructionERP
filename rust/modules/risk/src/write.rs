//! A risk is removed, or several are removed or moved to another status at once. Python keeps no
//! history of this; only the removal of one risk publishes an event.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, list, text},
    projects,
    write::Event,
};
use serde::Serialize;
use serde_json::json;

pub const STATUSES: [&str; 8] =
    ["identified", "assessed", "mitigating", "monitoring", "mitigated", "open", "closed", "occurred"];
const UNKNOWN_STATUS: &str = "Invalid status. Allowed: ['assessed', 'closed', 'identified', 'mitigated', \
     'mitigating', 'monitoring', 'occurred', 'open']";

pub struct Named(Vec<String>);

impl Input for Named {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("ids", list(1, 2000, id))?.required()?))
    }
}

pub struct Move {
    named: Named,
    status: String,
}

impl Input for Move {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { named: Named::read(ctx, fields)?, status: fields.get("status", text(1, 50))?.required()? })
    }
}

/// The named risks of projects the caller may open, locked.
async fn open_to(ctx: &Ctx, user: &Principal, change: &mut Change, ids: &[String]) -> Result<Vec<String>, Stop> {
    let rows: Vec<(String, String)> =
        sqlx::query_as("SELECT id, project_id FROM oe_risk_register WHERE id = ANY($1) ORDER BY id FOR UPDATE")
            .bind(ids)
            .fetch_all(change.db())
            .await?;
    let mut projects_seen: HashMap<String, bool> = HashMap::new();
    let mut allowed = Vec::with_capacity(rows.len());
    for (risk, project) in rows {
        let open = match projects_seen.get(&project) {
            Some(open) => *open,
            None => {
                let open = match projects::check(&ctx.pool, &project, user, Rule::Shared).await {
                    Ok(()) => true,
                    Err(Stop::Refuse(_)) => false,
                    Err(other) => return Err(other),
                };
                projects_seen.insert(project, open);
                open
            }
        };
        if open {
            allowed.push(risk);
        }
    }
    Ok(allowed)
}

#[derive(Serialize)]
struct Deleted {
    requested: usize,
    deleted: u64,
}

#[derive(Serialize)]
struct Updated {
    requested: usize,
    updated: u64,
    status: String,
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python writes none for this");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

pub async fn delete_many(ctx: Ctx, user: Principal, named: Named, mut change: Change) -> Result<Written, Stop> {
    let allowed = open_to(&ctx, &user, &mut change, &named.0).await?;
    let gone =
        sqlx::query("DELETE FROM oe_risk_register WHERE id = ANY($1)").bind(&allowed).execute(change.db()).await?;
    let reply = Reply::json(&Deleted { requested: named.0.len(), deleted: gone.rows_affected() })?;
    Ok(done(change, reply))
}

pub async fn set_status(ctx: Ctx, user: Principal, new: Move, mut change: Change) -> Result<Written, Stop> {
    if !STATUSES.contains(&new.status.as_str()) {
        return Err(Refusal::new(StatusCode::BAD_REQUEST, UNKNOWN_STATUS).into());
    }
    let allowed = open_to(&ctx, &user, &mut change, &new.named.0).await?;
    let moved =
        sqlx::query("UPDATE oe_risk_register SET status = $1, updated_at = clock_timestamp() WHERE id = ANY($2)")
            .bind(&new.status)
            .bind(&allowed)
            .execute(change.db())
            .await?;
    let answer = Updated { requested: new.named.0.len(), updated: moved.rows_affected(), status: new.status };
    let reply = Reply::json(&answer)?;
    Ok(done(change, reply))
}

pub async fn delete_one(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let risk_id = ctx.id("risk_id")?.to_owned();
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_risk_register WHERE id = $1 FOR UPDATE")
            .bind(&risk_id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(Stop::Forward("no such risk"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    sqlx::query("DELETE FROM oe_risk_register WHERE id = $1").bind(&risk_id).execute(change.db()).await?;
    let event = Event {
        name: "risk.risk.deleted",
        source_module: "oe_risk",
        object: format!("risk:{risk_id}"),
        data: json!({"risk_id": risk_id, "project_id": project}),
    };
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Send(vec![event])))
}
