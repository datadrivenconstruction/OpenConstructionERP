//! A claim approved, rejected or marked paid. Submitting and certifying run the claim rules, the
//! retention engine and the hakedis, so they stay in Python, as does every refusal.

use oe_core::{Change, Ctx, Event, Events, History, Principal, Reply, Stop, Update, Written, stored::failed};
use serde_json::json;

use crate::{
    records::Claim,
    write::{MISSING, locked, put, stored},
};

const CLAIMS: &str = "oe_contracts_progress_claim";

/// `datetime.now(UTC).isoformat()`
const NOW: &str = "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')";

async fn now(change: &mut Change) -> Result<String, Stop> {
    sqlx::query_scalar(NOW).fetch_one(change.db()).await.map_err(failed)
}

/// The claim of the path, locked, if it stands in one of `from`. Python words the refusal.
async fn standing(ctx: &Ctx, user: &Principal, change: &mut Change, from: &[&str]) -> Result<String, Stop> {
    let id = locked(ctx, user, change, CLAIMS, "claim_id").await?;
    let status: String = sqlx::query_scalar("SELECT status FROM oe_contracts_progress_claim WHERE id = $1")
        .bind(&id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if from.contains(&status.as_str()) { Ok(id) } else { Err(MISSING) }
}

/// Write the new status and answer the claim, telling `name` to who listens for it.
async fn moved(
    mut change: Change,
    user: &Principal,
    id: &str,
    status: &'static str,
    stamp: Option<&'static str>,
    name: Option<&'static str>,
) -> Result<Written, Stop> {
    let mut update = Update::new(CLAIMS);
    put(&mut update, "status", Some(status), "");
    if let Some(column) = stamp {
        let at = now(&mut change).await?;
        put(&mut update, column, Some(at), "");
    }
    update.run(id, change.db()).await?;
    let row: Claim = stored(&mut change, crate::CLAIM, id).await?;
    let reply = Reply::json(&row)?;
    let history = History::Silent("Python logs no activity for these records");
    let Some(name) = name else {
        return Ok(change.done(reply, history, Events::Silent("and publishes no event")));
    };
    let net_due: String = sqlx::query_scalar("SELECT net_due::text FROM oe_contracts_progress_claim WHERE id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let event = Event {
        name,
        source_module: "contracts",
        object: format!("progress_claim:{id}"),
        data: json!({"claim_id": id, "contract_id": row.contract_id.0, "net_due": net_due, "actor": user.id}),
    };
    Ok(change.done(reply, history, Events::Send(vec![event])))
}

pub async fn approve(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = standing(&ctx, &user, &mut change, &["submitted"]).await?;
    moved(change, &user, &id, "approved", Some("approved_at"), Some("contracts.claim.approved")).await
}

/// A draft also freezes which claims it counted, so Python rejects that one.
pub async fn reject(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = standing(&ctx, &user, &mut change, &["submitted", "approved"]).await?;
    moved(change, &user, &id, "rejected", None, None).await
}

pub async fn mark_paid(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = standing(&ctx, &user, &mut change, &["certified"]).await?;
    let releases: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_contracts_retention_release \
         WHERE progress_claim_id = $1 AND status = 'billed')",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if releases {
        return Err(Stop::Forward("a paid claim that releases retention"));
    }
    // The instalment this claim bills follows it, only on the claim's own contract and never back.
    sqlx::query(
        "UPDATE oe_contracts_milestone m SET status = 'paid', updated_at = clock_timestamp(), \
         reached_at = coalesce(nullif(m.reached_at, ''), $2) \
         FROM oe_contracts_progress_claim c \
         WHERE c.id = $1 AND m.id = c.milestone_id AND m.contract_id = c.contract_id AND m.status != 'paid'",
    )
    .bind(&id)
    .bind(now(&mut change).await?)
    .execute(change.db())
    .await?;
    moved(change, &user, &id, "paid", Some("paid_at"), Some("contracts.claim.paid")).await
}
