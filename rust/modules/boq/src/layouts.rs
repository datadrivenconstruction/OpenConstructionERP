//! The column layouts a person can see: their own and the ones somebody shared.

use oe_core::{
    Change, Ctx, Fields, Input, Outcome, Principal, Reply, Stop, Written, ask,
    body::{flag, id, stripped},
    new_id,
    stored::alike,
    stored::failed,
    text,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{access, write::done};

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

/// What a layout keeps of a column, in this order.
const KEPT: [&str; 8] =
    ["name", "display_name", "column_type", "options", "formula", "decimals", "derived", "resource_role"];
const TYPES: [&str; 5] = ["text", "number", "date", "select", "calculated"];
/// The names of the grid's own fields.
const RESERVED: [&str; 9] =
    ["ordinal", "description", "unit", "quantity", "unit_rate", "total", "id", "parent_id", "classification"];
/// Also what Python answers when it has findings about the columns.
const REFUSED: Stop = Stop::Forward("columns that Python judges");

pub(crate) struct Save {
    name: String,
    bill: String,
    description: String,
    shared: bool,
}

impl Input for Save {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 120))?.required()?,
            bill: fields.get("boq_id", id)?.required()?,
            description: fields.get("description", stripped(0, 2000))?.or(String::new())?,
            shared: fields.get("shared", flag)?.or(false)?,
        })
    }
}

/// `clean_columns` and `check_layout`: the columns to keep, or Python's refusal.
fn cleaned(columns: &[Value]) -> Result<Vec<Value>, Stop> {
    let mut out: Vec<Value> = Vec::new();
    let mut names: Vec<String> = Vec::new();
    for column in columns.iter().filter_map(Value::as_object) {
        let mut kept = Map::new();
        for key in KEPT {
            if let Some(value) = column.get(key).filter(|value| !value.is_null()) {
                if !alike(value) {
                    return Err(REFUSED);
                }
                kept.insert(key.to_owned(), value.clone());
            }
        }
        let name = kept.get("name").and_then(Value::as_str).map(text::py_strip).ok_or(REFUSED)?.to_owned();
        kept.insert("name".to_owned(), json!(name));
        let kind = kept.entry("column_type").or_insert_with(|| json!("text")).as_str().ok_or(REFUSED)?.to_owned();
        kept.insert("sort_order".to_owned(), json!(out.len()));
        let formula = kept.get("formula").and_then(Value::as_str).map(text::py_strip);
        if name.is_empty()
            || names.contains(&name)
            || RESERVED.contains(&name.to_lowercase().as_str())
            || !TYPES.contains(&kind.as_str())
            || (kind == "calculated" && formula.is_none_or(str::is_empty))
        {
            return Err(REFUSED);
        }
        names.push(name);
        out.push(Value::Object(kept));
    }
    if out.is_empty() { Err(REFUSED) } else { Ok(out) }
}

/// Save the columns of a bill under a name; the caller's layout of that name is replaced.
pub(crate) async fn save(ctx: Ctx, user: Principal, new: Save, mut change: Change) -> Result<Written, Stop> {
    access::named_bill(&ctx, &user, &new.bill).await?;
    let metadata: Option<String> = sqlx::query_scalar("SELECT metadata::text FROM oe_boq_boq WHERE id = $1")
        .bind(new.bill.as_str())
        .fetch_one(change.db())
        .await?;
    let meta: Value = metadata.as_deref().map_or(Ok(Value::Null), serde_json::from_str).map_err(|_| REFUSED)?;
    let columns = cleaned(meta.get("custom_columns").and_then(Value::as_array).ok_or(REFUSED)?)?;
    let stored = Value::Array(columns.clone()).to_string();
    // Python takes no lock and can leave two layouts of one name.
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))")
        .bind(format!("oe_boq_layout:{}", user.id))
        .execute(change.db())
        .await?;
    let existing: Vec<String> =
        sqlx::query_scalar("SELECT id FROM oe_boq_layout WHERE owner_id = $1 AND name = $2 FOR UPDATE")
            .bind(&user.id)
            .bind(new.name.as_str())
            .fetch_all(change.db())
            .await?;
    let id = match existing.as_slice() {
        [] => {
            let id = new_id();
            sqlx::query(
                "INSERT INTO oe_boq_layout (id, created_at, updated_at, owner_id, name, description, shared, columns) \
                 SELECT $1, t, t, $2, $3, $4, $5, $6::json FROM clock_timestamp() t",
            )
            .bind(id.as_str())
            .bind(&user.id)
            .bind(new.name.as_str())
            .bind(new.description.as_str())
            .bind(new.shared)
            .bind(stored.as_str())
            .execute(change.db())
            .await?;
            id
        }
        [id] => {
            sqlx::query(
                "UPDATE oe_boq_layout SET columns = $2::json, description = $3, shared = $4, \
                 updated_at = clock_timestamp() WHERE id = $1 AND (columns::jsonb IS DISTINCT FROM $2::jsonb \
                 OR description IS DISTINCT FROM $3 OR shared IS DISTINCT FROM $4)",
            )
            .bind(id.as_str())
            .bind(stored.as_str())
            .bind(new.description.as_str())
            .bind(new.shared)
            .execute(change.db())
            .await?;
            id.clone()
        }
        _ => return Err(Stop::Forward("two layouts of one name")),
    };
    let layout = Layout {
        id,
        name: new.name,
        description: new.description,
        shared: new.shared,
        owner_id: user.id.clone(),
        columns,
    };
    done(change, Reply::json(&layout)?.created())
}
