//! The saved column and filter sets of the list screens.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

/// `WORKSPACE_TENANT` of the router; the tokens of the platform name no tenant.
const TENANT: &str = "workspace";

mod write;

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("list_views.read");
    let module = Module::new("list_views").get("list_views", "/api/v1/list-views/", read, State::On, list_views);
    write::routes(module)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    scope_key: String,
    name: String,
    state: Stored<Record>,
    is_shared: bool,
    is_default: bool,
    is_own: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct View {
    id: Id,
    scope_key: String,
    name: String,
    state: Kept,
    is_shared: bool,
    is_default: bool,
    is_own: bool,
    created_at: String,
    updated_at: String,
}

/// `ListViewState`, its fields in the order Python writes them.
#[derive(Serialize)]
struct Kept {
    filters: Value,
    columns: Value,
    widths: Value,
    sort: Value,
    query: Value,
}

fn short(value: &Value, longest: usize) -> bool {
    value.as_str().is_some_and(|text| text.chars().count() <= longest)
}

/// A stored state the Python model would give back unchanged; any other one is left to Python.
fn kept(mut state: Map<String, Value>) -> Option<Kept> {
    let filters = state.remove("filters").unwrap_or_else(|| json!({}));
    let columns = state.remove("columns").unwrap_or_else(|| json!([]));
    let widths = state.remove("widths").unwrap_or_else(|| json!({}));
    let sort = state.remove("sort").unwrap_or(Value::Null);
    let query = state.remove("query").unwrap_or_else(|| json!({}));
    let named = |name: &String| name.chars().count() <= 120;
    let plain = |value: &Value| !value.is_object() && !value.is_array();
    let sure = state.is_empty()
        && filters.as_object()?.len() <= 50
        && filters.as_object()?.iter().all(|(name, text)| named(name) && short(text, 500))
        && columns.as_array()?.len() <= 200
        && columns.as_array()?.iter().all(|column| short(column, 120))
        && widths.as_object()?.len() <= 200
        && widths
            .as_object()?
            .iter()
            .all(|(name, width)| named(name) && width.as_i64().is_some_and(|width| (24..=2000).contains(&width)))
        && query.as_object()?.values().all(|value| match value {
            Value::Array(items) => items.iter().all(Value::is_string),
            other => plain(other) && !other.is_f64(),
        });
    let sort = match sort {
        Value::Null => Value::Null,
        Value::Object(mut sort) => {
            let key = sort.remove("key")?;
            let dir = sort.remove("dir").unwrap_or_else(|| json!("asc"));
            let fine = sort.is_empty()
                && short(&key, 120)
                && !key.as_str()?.is_empty()
                && ["asc", "desc"].contains(&dir.as_str()?);
            if !fine {
                return None;
            }
            json!({"key": key, "dir": dir})
        }
        _ => return None,
    };
    sure.then_some(Kept { filters, columns, widths, sort, query })
}

async fn list_views(ctx: Ctx, user: Principal) -> Outcome {
    let scope = ask::required(ctx.query("scope_key"))?;
    let plain = |byte: u8| byte.is_ascii_alphanumeric() || b"_./:-".contains(&byte);
    if !(1..=200).contains(&scope.len()) || !scope.bytes().all(plain) {
        return Err(Stop::Forward("a scope key Python refuses"));
    }
    let rows: Vec<Row> = sqlx::query_as(concat!(
        "SELECT v.id, v.scope_key, v.name, v.state::text AS state, v.is_shared, ",
        "v.is_default AND v.user_id::text = $3 AS is_default, v.user_id::text = $3 AS is_own, ",
        oe_core::moment!("v.created_at"),
        " AS created_at, ",
        oe_core::moment!("v.updated_at"),
        " AS updated_at FROM oe_list_views_view v WHERE v.tenant_id = $1 AND v.scope_key = $2 ",
        "AND (v.user_id::text = $3 OR v.is_shared) ORDER BY v.name"
    ))
    .bind(TENANT)
    .bind(scope)
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let views: Option<Vec<View>> = rows
        .into_iter()
        .map(|row| {
            Some(View {
                id: row.id,
                scope_key: row.scope_key,
                name: row.name,
                state: kept(row.state.0)?,
                is_shared: row.is_shared,
                is_default: row.is_default,
                is_own: row.is_own,
                created_at: row.created_at,
                updated_at: row.updated_at,
            })
        })
        .collect();
    Reply::json(&views.ok_or(Stop::Forward("a stored view that Python reshapes"))?)
}
