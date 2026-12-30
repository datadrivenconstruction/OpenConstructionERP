//! The columns an estimator adds to a bill, and the order of its lines.

use std::collections::HashSet;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Stop, Written,
    body::{id, list, one_of, record, text, whole},
    json::dumps,
    stored,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    access,
    guard::writable,
    log::{Entry, log},
    write::done,
};

const ROLES: [&str; 6] = ["material", "labor", "equipment", "operator", "subcontractor", "other"];

pub(crate) struct Column {
    name: String,
    display_name: String,
    kind: String,
    options: Vec<String>,
    formula: String,
    decimals: i64,
    derived: Option<String>,
    roles: Option<Value>,
}

/// One role or a list of roles, kept as it is sent.
fn roles(value: &Value) -> Option<Value> {
    let known = |value: &Value| value.as_str().is_some_and(|role| ROLES.contains(&role));
    let all = value.as_array().map_or_else(|| known(value), |list| list.iter().all(known));
    all.then(|| value.clone())
}

impl Input for Column {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const NAMES: [&str; 9] = [
            "name",
            "display_name",
            "column_type",
            "options",
            "sort_order",
            "formula",
            "decimals",
            "derived",
            "resource_role",
        ];
        fields.only_known(&NAMES)?;
        let any = || text(0, usize::MAX);
        let kinds = one_of(&["text", "number", "date", "select", "calculated"]);
        // Python accepts a place and gives the column the next one.
        fields.get("sort_order", whole(i64::MIN, i64::MAX))?;
        let decimals = fields.get("decimals", whole(i64::MIN, i64::MAX))?.optional();
        Ok(Self {
            name: fields.get("name", any())?.required()?,
            display_name: fields.get("display_name", any())?.optional().unwrap_or_default(),
            kind: fields.get("column_type", kinds)?.or("text".to_owned())?,
            options: fields.get("options", list(0, usize::MAX, any()))?.or(Vec::new())?,
            formula: fields.get("formula", any())?.optional().unwrap_or_default(),
            decimals: decimals.unwrap_or(2).clamp(0, 6),
            derived: fields.get("derived", one_of(&["resource_sum", "percentage_of_unit_rate"]))?.optional(),
            roles: fields.get("resource_role", roles)?.optional(),
        })
    }
}

/// The name a column is stored under. Only ASCII: what Python makes of other letters is its own.
fn key(name: &str) -> Option<String> {
    let name = py_strip(name);
    let plain = name.is_ascii() && !name.starts_with(|c: char| c.is_ascii_digit());
    let name = name.to_ascii_lowercase().replace(' ', "_");
    let word = !name.is_empty() && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_');
    (plain && word).then_some(name)
}

/// `name.replace("_", " ").title()`
fn title(name: &str) -> String {
    let mut inside = false;
    let letters = name.chars().map(|c| {
        let c = if c == '_' { ' ' } else { c };
        let out = if inside { c.to_ascii_lowercase() } else { c.to_ascii_uppercase() };
        inside = c.is_ascii_alphabetic();
        out
    });
    letters.collect()
}

/// The metadata of an open bill and its columns. The row stays locked until the write ends.
async fn columns(change: &mut Change, bill: &str) -> Result<(Map<String, Value>, Vec<Value>), Stop> {
    const ODD: Stop = Stop::Forward("stored columns that Python may read otherwise");
    writable(change, bill).await?;
    let held: String = sqlx::query_scalar("SELECT COALESCE(metadata::text, '{}') FROM oe_boq_boq WHERE id = $1")
        .bind(bill)
        .fetch_one(change.db())
        .await?;
    let metadata = serde_json::from_str::<Value>(&held).ok().filter(stored::alike);
    let Some(Value::Object(metadata)) = metadata else { return Err(ODD) };
    let columns = match metadata.get("custom_columns") {
        None => Vec::new(),
        Some(Value::Array(columns)) if columns.iter().all(Value::is_object) => columns.clone(),
        Some(_) => return Err(ODD),
    };
    Ok((metadata, columns))
}

/// Python writes the columns even when nothing differs.
async fn keep(
    change: &mut Change,
    bill: &str,
    mut metadata: Map<String, Value>,
    columns: Vec<Value>,
) -> Result<(), Stop> {
    metadata.insert("custom_columns".to_owned(), Value::Array(columns));
    sqlx::query("UPDATE oe_boq_boq SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1")
        .bind(bill)
        .bind(dumps(&Value::Object(metadata)))
        .execute(change.db())
        .await?;
    Ok(())
}

fn refused(detail: String) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

pub(crate) async fn add(ctx: Ctx, user: Principal, new: Column, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    writable(&mut change, bill).await?;
    let name = key(&new.name).ok_or(Stop::Forward("a column name that is Python's to judge"))?;
    if ["ordinal", "description", "unit", "quantity", "unit_rate", "total", "id", "parent_id"].contains(&name.as_str())
    {
        return Err(refused(format!("Column name '{name}' is reserved")));
    }
    let (metadata, mut held) = columns(&mut change, bill).await?;
    if held.iter().any(|column| column.get("name").and_then(Value::as_str) == Some(&name)) {
        return Err(refused(format!("Column '{name}' already exists")));
    }
    let display_name = if new.display_name.is_empty() { title(&name) } else { new.display_name };
    let mut column = json!({
        "name": name,
        "display_name": display_name,
        "column_type": new.kind,
        "options": new.options,
        "sort_order": held.len(),
    });
    if new.kind == "calculated" {
        column["formula"] = Value::from(new.formula);
        column["decimals"] = Value::from(new.decimals);
    }
    if let Some(derived) = new.derived {
        column["derived"] = Value::from(derived);
    }
    if let Some(roles) = new.roles {
        column["resource_role"] = roles;
    }
    held.push(column.clone());
    keep(&mut change, bill, metadata, held).await?;
    done(change, Reply::json(&column)?.created())
}

pub(crate) async fn remove(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let name = ctx.word("column_name")?;
    let (metadata, mut held) = columns(&mut change, bill).await?;
    held.retain(|column| column.get("name").and_then(Value::as_str) != Some(name));
    keep(&mut change, bill, metadata, held).await?;
    done(change, Reply::nothing())
}

pub(crate) struct Order(Vec<String>);

impl Input for Order {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let ids = fields.get("position_ids", list(0, 50_000, id))?.or(Vec::new())?;
        let mut seen = HashSet::new();
        // Of a line named twice Python keeps the later place.
        if !ids.iter().all(|id| seen.insert(id.as_str())) {
            return Err(Stop::Forward("a line that is named twice"));
        }
        Ok(Self(ids))
    }
}

#[derive(Serialize)]
struct Done {
    ok: bool,
}

/// Ids of other bills are passed over.
pub(crate) async fn reorder(ctx: Ctx, user: Principal, new: Order, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    writable(&mut change, bill).await?;
    sqlx::query(
        "UPDATE oe_boq_position p SET sort_order = o.at - 1, updated_at = clock_timestamp() \
         FROM unnest($1::text[]) WITH ORDINALITY AS o(id, at) WHERE p.id = o.id AND p.boq_id = $2",
    )
    .bind(&new.0)
    .bind(bill)
    .execute(change.db())
    .await?;
    let entry = Entry {
        action: "position_updated",
        target_type: "boq",
        target_id: None,
        description: format!("Reordered {} positions", new.0.len()),
    };
    log(&mut change, &user, bill, entry).await?;
    done(change, Reply::json(&Done { ok: true })?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_of_columns() {
        assert_eq!(key(" Cost Group_2 ").unwrap(), "cost_group_2");
        for name in ["", " ", "2nd", "a-b", "Höhe"] {
            assert!(key(name).is_none(), "{name}");
        }
        assert_eq!(title("cost_group_2a"), "Cost Group 2A");
        assert_eq!(title("_x"), " X");
    }

    #[test]
    fn roles_of_resources() {
        for sent in [json!("labor"), json!([]), json!(["other", "operator"])] {
            assert_eq!(roles(&sent), Some(sent.clone()));
        }
        assert!(roles(&json!("boss")).is_none() && roles(&json!(["labor", 1])).is_none());
    }
}
