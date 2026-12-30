//! The past table imports of a project's takeoff, one line per batch.

use oe_core::{Ctx, Outcome, Principal, Reply, stored::failed};
use serde::Serialize;
use sqlx::FromRow;

#[derive(Serialize, FromRow)]
struct Batch {
    batch_id: String,
    file_name: String,
    file_sha256: String,
    created_at: String,
    rows: i64,
    groups: Vec<String>,
    linked: i64,
}

/// `table_import` is `IMPORT_SOURCE` of `io_import_service.py`.
const BATCHES: &str = "SELECT m.metadata -> 'import' ->> 'batch_id' AS batch_id, \
    COALESCE(max(m.metadata -> 'import' ->> 'file_name'), '') AS file_name, \
    COALESCE(max(m.metadata -> 'import' ->> 'file_sha256'), '') AS file_sha256, \
    COALESCE(max(m.metadata -> 'import' ->> 'imported_at'), '') AS created_at, \
    count(*) AS \"rows\", \
    array_agg(DISTINCT m.group_name::text COLLATE \"C\") AS groups, \
    count(m.linked_boq_position_id) AS linked \
    FROM oe_takeoff_measurement m WHERE m.project_id = $1 AND m.source = 'table_import' \
    AND m.metadata -> 'import' ->> 'batch_id' IS NOT NULL GROUP BY 1";

#[derive(Serialize)]
struct Batches {
    items: Vec<Batch>,
    total: usize,
}

pub async fn import_batches(ctx: Ctx, _: Principal) -> Outcome {
    let mut items: Vec<Batch> =
        sqlx::query_as(BATCHES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    // Newest first; Python leaves two imports of the same instant in no particular order.
    items.sort_by(|a, b| b.created_at.cmp(&a.created_at));
    let total = items.len();
    Reply::json(&Batches { items, total })
}
