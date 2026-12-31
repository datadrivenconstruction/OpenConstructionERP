//! The change flags of a bill: the list, the counts, and marking them reviewed.

use std::collections::BTreeMap;

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Stop, Written,
    body::{flag, id, one_of, text},
    moment,
    stored::{Id, Record, Stored, failed},
    text::is_id,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgPool};

use crate::access;

#[derive(FromRow, Serialize)]
struct Flag {
    id: Id,
    boq_id: Id,
    position_id: Id,
    ordinal: String,
    description: String,
    source_type: String,
    source_key: String,
    source_id: Option<String>,
    source_label: String,
    source_version: Option<String>,
    reason: String,
    details: Stored<Record>,
    detected_via: String,
    status: String,
    reviewed_by: Option<Id>,
    reviewed_at: Option<String>,
    review_note: Option<String>,
    created_at: String,
}

const FLAGS: &str = concat!(
    "SELECT f.id, f.boq_id, f.position_id, COALESCE(p.ordinal, '') AS ordinal, ",
    "COALESCE(p.description, '') AS description, f.source_type, f.source_key, f.source_id, ",
    "COALESCE(f.source_label, '') AS source_label, f.source_version, f.reason, ",
    "COALESCE(f.details::text, '{}') AS details, f.detected_via, f.status, f.reviewed_by, ",
    moment!("f.reviewed_at"),
    " AS reviewed_at, f.review_note, ",
    moment!("f.created_at"),
    " AS created_at FROM oe_boq_change_flag f JOIN oe_boq_position p ON p.id = f.position_id ",
    "WHERE f.boq_id = $1 AND ($2 = 'all' OR f.status = $2) ",
    "ORDER BY f.status, p.sort_order, p.ordinal, f.created_at DESC"
);

#[derive(Serialize)]
struct Listed<'a> {
    boq_id: &'a str,
    open_count: i64,
    reviewed_count: i64,
    flags: Vec<Flag>,
}

/// The open flags and all of them.
async fn counts(pool: &PgPool, bill: &str) -> Result<(i64, i64), Stop> {
    sqlx::query_as("SELECT count(*) FILTER (WHERE status = 'open'), count(*) FROM oe_boq_change_flag WHERE boq_id = $1")
        .bind(bill)
        .fetch_one(pool)
        .await
        .map_err(failed)
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let status = ctx.query("status").unwrap_or("all");
    if !["open", "reviewed", "all"].contains(&status) {
        return Err(Stop::Forward("a status Python refuses"));
    }
    let flags: Vec<Flag> = sqlx::query_as(FLAGS).bind(bill).bind(status).fetch_all(&ctx.pool).await.map_err(failed)?;
    // The counts describe the whole bill, whatever the list was asked for.
    let (open_count, total) = counts(&ctx.pool, bill).await?;
    Reply::json(&Listed { boq_id: bill, open_count, reviewed_count: total - open_count, flags })
}

#[derive(Serialize)]
struct Summary<'a> {
    boq_id: &'a str,
    open_count: i64,
    open_by_source: BTreeMap<String, i64>,
}

pub(crate) async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let rows: Vec<(String, i64)> = sqlx::query_as(
        "SELECT source_type, count(id) FROM oe_boq_change_flag WHERE boq_id = $1 AND status = 'open' \
         GROUP BY source_type",
    )
    .bind(bill)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let open_count = rows.iter().map(|(_, count)| count).sum();
    Reply::json(&Summary { boq_id: bill, open_count, open_by_source: rows.into_iter().collect() })
}

pub(crate) struct Review {
    flags: Vec<String>,
    all_open: bool,
    reopen: bool,
    note: Option<String>,
}

impl Input for Review {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let ids = |value: &Value| {
            value.as_array().filter(|sent| sent.len() <= 5000)?.iter().map(id).collect::<Option<Vec<_>>>()
        };
        let status = fields.get("status", one_of(&["reviewed", "open"]))?.or("reviewed".to_owned())?;
        Ok(Self {
            flags: fields.get("flag_ids", ids)?.or(Vec::new())?,
            all_open: fields.get("all_open", flag)?.or(false)?,
            reopen: status == "open",
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Reviewed<'a> {
    boq_id: &'a str,
    updated: u64,
    open_count: i64,
}

pub(crate) async fn review(ctx: Ctx, user: Principal, new: Review, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    if new.flags.is_empty() && !new.all_open {
        return Err(Stop::Forward("no flag named, which Python refuses"));
    }
    let named = (!new.all_open).then_some(new.flags);
    let done = if new.reopen {
        sqlx::query(
            "UPDATE oe_boq_change_flag SET status = 'open', reviewed_by = NULL, reviewed_at = NULL, \
             review_note = NULL, updated_at = clock_timestamp() \
             WHERE boq_id = $1 AND status = 'reviewed' AND ($2::text[] IS NULL OR id = ANY($2))",
        )
        .bind(bill)
        .bind(named)
        .execute(change.db())
        .await?
    } else {
        sqlx::query(
            "UPDATE oe_boq_change_flag SET status = 'reviewed', reviewed_by = $3, reviewed_at = clock_timestamp(), \
             review_note = $4, updated_at = clock_timestamp() \
             WHERE boq_id = $1 AND status = 'open' AND ($2::text[] IS NULL OR id = ANY($2))",
        )
        .bind(bill)
        .bind(named)
        .bind(is_id(&user.id).then(|| user.id.clone()))
        .bind(new.note.filter(|note| !note.is_empty()))
        .execute(change.db())
        .await?
    };
    let open_count: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_boq_change_flag WHERE boq_id = $1 AND status = 'open'")
            .bind(bill)
            .fetch_one(change.db())
            .await?;
    let reply = Reply::json(&Reviewed { boq_id: bill, updated: done.rows_affected(), open_count })?;
    let history = History::Silent("Python writes no history for a review of flags");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
