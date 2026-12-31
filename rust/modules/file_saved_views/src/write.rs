//! Saved filters that are written, changed, applied, copied and removed. Python keeps no history of
//! these changes and publishes no event.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, list, record, text, whole},
    json, new_id, projects,
    stored::{Id, Record, failed},
};
use serde_json::{Map, Value};

use crate::{VIEW, View};

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for saved views");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

fn missing() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, "Saved view not found").into()
}

/// A whole number the column has room for.
fn int(value: &Value) -> Option<i64> {
    whole(i64::from(i32::MIN), i64::from(i32::MAX))(value)
}

/// A field of a column that takes no `null`, which Python then fails on in its own way.
fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Null => Err(Stop::Forward("a null for a column without one")),
        field => Ok(field.optional()),
    }
}

/// `FilterSnapshot`: its own fields first, each with its default, then whatever else was sent.
fn snapshot(value: &Value) -> Option<Record> {
    const TEXTS: [(&str, usize); 4] = [("kind", 64), ("q", 255), ("sort", 32), ("extension", 32)];
    let (sent, fields) = (record(value)?, Fields::of(value)?);
    let mut filter = Map::new();
    for (name, most) in TEXTS {
        filter.insert(name.into(), fields.get(name, text(0, most)).ok()?.optional().into());
    }
    let tags = fields.get("tag_ids", list(0, 200, text(0, usize::MAX))).ok()?.or(Vec::new()).ok()?;
    filter.insert("tag_ids".into(), tags.into());
    let range = fields.get("date_range", record).ok()?.optional();
    filter.insert("date_range".into(), range.map_or(Value::Null, Value::Object));
    let keys = fields.get("custom_keys", record).ok()?.or(Map::new()).ok()?;
    filter.insert("custom_keys".into(), Value::Object(keys));
    for (name, value) in sent {
        if !filter.contains_key(&name) {
            filter.insert(name, value);
        }
    }
    Some(filter)
}

/// Python's `==`, to which 1, 1.0 and True are one value.
fn equal(one: &Value, other: &Value) -> bool {
    let number = |value: &Value| value.as_bool().map(|flag| f64::from(u8::from(flag))).or_else(|| value.as_f64());
    match (one, other) {
        (Value::Array(one), Value::Array(other)) => {
            one.len() == other.len() && one.iter().zip(other).all(|(one, other)| equal(one, other))
        }
        (Value::Object(one), Value::Object(other)) => {
            one.len() == other.len()
                && one.iter().all(|(name, value)| other.get(name).is_some_and(|other| equal(value, other)))
        }
        _ => one == other || number(one).is_some_and(|value| number(other) == Some(value)),
    }
}

async fn stored(change: &mut Change, view: &str, user: &Principal) -> Result<View, Stop> {
    sqlx::query_as(VIEW).bind(&user.id).bind(view).fetch_one(change.db()).await.map_err(failed)
}

/// The view in the path, locked until the change is done, if it is the caller's own.
async fn own(ctx: &Ctx, change: &mut Change, user: &Principal) -> Result<String, Stop> {
    let view = ctx.id("view_id")?.to_owned();
    let mine: Option<bool> =
        sqlx::query_scalar("SELECT user_id::text = $2 FROM oe_file_saved_view WHERE id = $1 FOR UPDATE")
            .bind(&view)
            .bind(&user.id)
            .fetch_optional(change.db())
            .await?;
    if mine == Some(true) { Ok(view) } else { Err(missing()) }
}

/// The view in the path, locked, if it is the caller's own or shared in a project the caller may open.
async fn visible(ctx: &Ctx, change: &mut Change, user: &Principal) -> Result<String, Stop> {
    let view = ctx.id("view_id")?.to_owned();
    let found: Option<(Id, bool, Option<Id>)> =
        sqlx::query_as("SELECT user_id, is_shared, project_id FROM oe_file_saved_view WHERE id = $1 FOR UPDATE")
            .bind(&view)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (owner, shared, project) = found.ok_or_else(missing)?;
    if owner.0 != user.id {
        let project = project.filter(|_| shared).ok_or_else(missing)?;
        projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    }
    Ok(view)
}

pub(crate) struct NewView {
    name: String,
    project: Option<String>,
    icon: Option<String>,
    filter: Record,
    pinned: bool,
    shared: bool,
    order: i64,
}

impl Input for NewView {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let empty = snapshot(&Value::Object(Map::new())).unwrap_or_default();
        Ok(Self {
            name: fields.get("name", text(1, 128))?.required()?,
            project: fields.get("project_id", id)?.optional(),
            icon: fields.get("icon", text(0, 32))?.optional(),
            filter: fields.get("filter_json", snapshot)?.or(empty)?,
            pinned: fields.get("is_pinned", flag)?.or(false)?,
            shared: fields.get("is_shared", flag)?.or(false)?,
            order: fields.get("sort_order", int)?.or(0)?,
        })
    }
}

/// A second view of the same name stops at the unique key, and Python refuses it.
pub(crate) async fn create_saved_view(
    ctx: Ctx,
    user: Principal,
    new: NewView,
    mut change: Change,
) -> Result<Written, Stop> {
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let view = new_id();
    sqlx::query(
        "INSERT INTO oe_file_saved_view (id, created_at, updated_at, user_id, project_id, name, icon, filter_json, \
         sort_order, is_pinned, is_shared, last_used_at, use_count) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7::bigint::integer, $8, $9, NULL, 0 \
         FROM clock_timestamp() t",
    )
    .bind(&view)
    .bind(&user.id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.icon)
    .bind(json::dumps(&Value::Object(new.filter.clone())))
    .bind(new.order)
    .bind(new.pinned)
    .bind(new.shared)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&stored(&mut change, &view, &user).await?)?.ordered_as(&new.filter)?.created();
    Ok(done(change, reply))
}

pub(crate) struct ViewChange {
    name: Option<String>,
    icon: Option<Option<String>>,
    filter: Option<Record>,
    pinned: Option<bool>,
    shared: Option<bool>,
    order: Option<i64>,
}

impl Input for ViewChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", text(1, 128))?)?,
            icon: fields.get("icon", text(0, 32))?.sent(),
            filter: filled(fields.get("filter_json", snapshot)?)?,
            pinned: filled(fields.get("is_pinned", flag)?)?,
            shared: filled(fields.get("is_shared", flag)?)?,
            order: filled(fields.get("sort_order", int)?)?,
        })
    }
}

pub(crate) async fn update_saved_view(
    ctx: Ctx,
    user: Principal,
    sent: ViewChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let view = own(&ctx, &mut change, &user).await?;
    let before = stored(&mut change, &view, &user).await?;
    let mut update = Update::new("oe_file_saved_view");
    if let Some(name) = sent.name {
        update.set("name", &before.name, name);
    }
    if let Some(icon) = sent.icon {
        update.set("icon", &before.icon, icon);
    }
    if let Some(filter) = sent.filter.map(Value::Object)
        && !equal(&Value::Object(before.filter_json.0), &filter)
    {
        update.put("filter_json", json::dumps(&filter), "::text::json");
    }
    if let Some(pinned) = sent.pinned {
        update.set("is_pinned", &before.is_pinned, pinned);
    }
    if let Some(shared) = sent.shared {
        update.set("is_shared", &before.is_shared, shared);
    }
    if let Some(order) = sent.order.filter(|order| *order != i64::from(before.sort_order)) {
        update.put("sort_order", order, "::bigint::integer");
    }
    update.run(&view, change.db()).await?;
    let reply = Reply::json(&stored(&mut change, &view, &user).await?)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_saved_view(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let view = own(&ctx, &mut change, &user).await?;
    sqlx::query("DELETE FROM oe_file_saved_view WHERE id = $1").bind(view).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub(crate) async fn use_saved_view(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let view = visible(&ctx, &mut change, &user).await?;
    sqlx::query(
        "UPDATE oe_file_saved_view SET use_count = use_count + 1, last_used_at = t, updated_at = t \
         FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(&view)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&stored(&mut change, &view, &user).await?)?;
    Ok(done(change, reply))
}

/// "name (copy)", or the first of "name (copy) 2" to "name (copy) 998" that is free. Python fails on
/// a name it finds twice, which only views of no project can have.
fn free(base: &str, taken: &HashMap<String, i64>) -> Result<String, Stop> {
    let mut names = std::iter::once(base.to_owned()).chain((2..=998).map(|n| format!("{base} {n}")));
    match names.find(|name| taken.get(name).is_none_or(|&count| count > 1)) {
        Some(name) if !taken.contains_key(&name) => Ok(name),
        _ => Err(Stop::Forward("Python finds no name for the copy")),
    }
}

/// The copy belongs to the caller, neither pinned nor shared.
pub(crate) async fn duplicate_saved_view(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let view = visible(&ctx, &mut change, &user).await?;
    let original = stored(&mut change, &view, &user).await?;
    let base = format!("{} (copy)", original.name);
    let taken: Vec<(String, i64)> = sqlx::query_as(
        "SELECT name, count(*) FROM oe_file_saved_view WHERE user_id::text = $1 \
         AND project_id::text IS NOT DISTINCT FROM $2 AND starts_with(name, $3) GROUP BY name",
    )
    .bind(&user.id)
    .bind(original.project_id.as_ref().map(|project| &project.0))
    .bind(&base)
    .fetch_all(change.db())
    .await?;
    let name = free(&base, &taken.into_iter().collect())?;
    let copy = new_id();
    sqlx::query(
        "INSERT INTO oe_file_saved_view (id, created_at, updated_at, user_id, project_id, name, icon, filter_json, \
         sort_order, is_pinned, is_shared, last_used_at, use_count) \
         SELECT $1, t, t, $2, v.project_id, $3, v.icon, $4::text::json, v.sort_order, false, false, NULL, 0 \
         FROM oe_file_saved_view v CROSS JOIN clock_timestamp() t WHERE v.id = $5",
    )
    .bind(&copy)
    .bind(&user.id)
    .bind(&name)
    .bind(json::dumps(&Value::Object(original.filter_json.0)))
    .bind(&view)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&stored(&mut change, &copy, &user).await?)?.created();
    Ok(done(change, reply))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_filter_has_every_field() {
        let written = json::dumps(&Value::Object(snapshot(&json!({"z": 1, "q": "a", "tag_ids": ["b"]})).unwrap()));
        assert_eq!(
            written,
            r#"{"kind": null, "q": "a", "sort": null, "extension": null, "tag_ids": ["b"], "date_range": null, "custom_keys": {}, "z": 1}"#
        );
        for bad in [json!({"tag_ids": null}), json!({"tag_ids": [1]}), json!({"custom_keys": []}), json!([])] {
            assert!(snapshot(&bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn what_python_takes_for_equal() {
        assert!(equal(&json!({"a": 1, "b": [true]}), &json!({"b": [1.0], "a": 1.0})));
        assert!(!equal(&json!({"a": 1}), &json!({"a": "1"})) && !equal(&json!([0]), &json!([null])));
    }

    #[test]
    fn the_first_free_name() {
        let taken = |names: &[(&str, i64)]| names.iter().map(|&(name, n)| (name.to_owned(), n)).collect();
        assert_eq!(free("a", &taken(&[])).unwrap(), "a");
        assert_eq!(free("a", &taken(&[("a", 1), ("a 2", 1), ("a 4", 1)])).unwrap(), "a 3");
        assert!(free("a", &taken(&[("a", 1), ("a 2", 2)])).is_err());
    }
}
