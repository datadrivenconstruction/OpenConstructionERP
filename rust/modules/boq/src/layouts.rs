//! The column layouts a person can see: their own and the ones somebody shared.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, stored::alike, stored::failed};
use serde::Serialize;
use serde_json::{Value, json};

#[derive(Serialize)]
struct Layout {
    id: String,
    name: String,
    description: String,
    shared: bool,
    owner_id: String,
    columns: Vec<Value>,
}

/// The offset and the limit asked for.
pub(crate) fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100);
    Ok((offset, limit))
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    const OTHER: Stop = Stop::Forward("stored columns that Python writes its own way");
    let (offset, limit) = page(&ctx)?;
    let rows: Vec<(String, String, String, bool, String, String)> = sqlx::query_as(
        "SELECT id, name, description, shared, owner_id, columns::text FROM oe_boq_layout \
         WHERE owner_id = $1 OR shared ORDER BY name",
    )
    .bind(user.id.as_str())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = rows.len();
    let items = rows
        .into_iter()
        .skip(usize::try_from(offset).unwrap_or(usize::MAX))
        .take(usize::try_from(limit).unwrap_or(0))
        .map(|(id, name, description, shared, owner_id, columns)| {
            let columns: Value = serde_json::from_str(&columns).map_err(|_| OTHER)?;
            let columns = match columns {
                Value::Null => Vec::new(),
                Value::Array(list) if list.iter().all(alike) => list,
                _ => return Err(OTHER),
            };
            Ok(Layout { id, name, description, shared, owner_id, columns })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&json!({"items": items, "total": total, "offset": offset, "limit": limit}))
}
