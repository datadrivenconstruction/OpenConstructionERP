//! Codes and own values given to activities, and the removal of dictionaries, values and fields
//! with what hangs on them. Python keeps no history of these and publishes no event.

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, list},
    json, new_id, projects,
    stored::failed,
    text::day,
};
use serde_json::{Map, Value, json};

use crate::{
    SILENT,
    codes::assignments_of,
    codes_write::writable,
    link_write::{refused, schedule_project},
    reads::values_of,
};

/// No list of these schemas has a bound that a request could reach.
const ANY: usize = usize::MAX;

fn unprocessable(detail: &str) -> Stop {
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into()
}

pub async fn delete_code_dictionary(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("dict_id")?;
    writable(&ctx, &user, &mut change, id).await?;
    for sql in [
        "DELETE FROM oe_schedule_code_assignment WHERE dictionary_id = $1",
        "DELETE FROM oe_schedule_code_value WHERE dictionary_id = $1",
        "DELETE FROM oe_schedule_code_dictionary WHERE id = $1",
    ] {
        sqlx::query(sql).bind(id).execute(change.db()).await?;
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// The value of `$1` and everything under it.
macro_rules! tree {
    ($tail:literal) => {
        concat!(
            "WITH RECURSIVE tree AS (SELECT id FROM oe_schedule_code_value WHERE id = $1 \
             UNION SELECT v.id FROM oe_schedule_code_value v JOIN tree t ON v.parent_id = t.id) ",
            $tail,
            " (SELECT id FROM tree)"
        )
    };
}

pub async fn delete_code_value(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("value_id")?;
    let project: Option<Option<String>> = sqlx::query_scalar(
        "SELECT d.project_id FROM oe_schedule_code_value v JOIN oe_schedule_code_dictionary d \
         ON d.id = v.dictionary_id WHERE v.id = $1 FOR UPDATE OF v",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let project = project.flatten().ok_or_else(|| refused(StatusCode::NOT_FOUND, "Code value not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query(tree!("DELETE FROM oe_schedule_code_assignment WHERE value_id IN"))
        .bind(id)
        .execute(change.db())
        .await?;
    sqlx::query(tree!("DELETE FROM oe_schedule_code_value WHERE id IN")).bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub async fn delete_udf(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("udf_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_schedule_udf WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, "UDF not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    for sql in ["DELETE FROM oe_schedule_udf_value WHERE udf_id = $1", "DELETE FROM oe_schedule_udf WHERE id = $1"] {
        sqlx::query(sql).bind(id).execute(change.db()).await?;
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// The project of the activity of the path, open to the user.
async fn activity_project(ctx: &Ctx, user: &Principal, change: &mut Change, activity: &str) -> Result<String, Stop> {
    let project: Option<String> = sqlx::query_scalar(
        "SELECT s.project_id FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         WHERE a.id = $1 FOR NO KEY UPDATE OF a",
    )
    .bind(activity)
    .fetch_optional(change.db())
    .await?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Activity not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(project)
}

/// The records of a list, each with these keys and no other.
fn items<'a>(keys: &'static [&'static str]) -> impl Fn(&'a Value) -> Option<&'a Map<String, Value>> {
    move |value| value.as_object().filter(|item| item.keys().all(|key| keys.contains(&key.as_str())))
}

pub struct Codes(Vec<(String, String)>);

impl Input for Codes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["assignments"])?;
        let pair = |value: &Value| {
            let item = items(&["dictionary_id", "value_id"])(value)?;
            Some((item.get("dictionary_id").and_then(id)?, item.get("value_id").and_then(id)?))
        };
        Ok(Self(fields.get("assignments", list(0, ANY, pair))?.or(Vec::new())?))
    }
}

async fn value_of_dictionary(change: &mut Change, value: &str, dictionary: &str) -> Result<(), Stop> {
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_schedule_code_value WHERE id = $1 AND dictionary_id = $2")
            .bind(value)
            .bind(dictionary)
            .fetch_optional(change.db())
            .await?;
    found.map(drop).ok_or_else(|| unprocessable("value does not belong to the dictionary"))
}

async fn assign(change: &mut Change, activity: &str, dictionary: &str, value: &str) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_schedule_code_assignment (id, created_at, updated_at, activity_id, dictionary_id, value_id) \
         SELECT $1, t, t, $2, $3, $4 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(activity)
    .bind(dictionary)
    .bind(value)
    .execute(change.db())
    .await?;
    Ok(())
}

pub async fn set_activity_codes(ctx: Ctx, user: Principal, asked: Codes, mut change: Change) -> Result<Written, Stop> {
    let activity = ctx.id("activity_id")?;
    let project = activity_project(&ctx, &user, &mut change, activity).await?;
    let mut seen = HashSet::new();
    for (dictionary, value) in &asked.0 {
        if !seen.insert(dictionary) {
            return Err(unprocessable("two values supplied for the same dictionary"));
        }
        let found: Option<String> =
            sqlx::query_scalar("SELECT id FROM oe_schedule_code_dictionary WHERE id = $1 AND project_id = $2")
                .bind(dictionary)
                .bind(&project)
                .fetch_optional(change.db())
                .await?;
        if found.is_none() {
            return Err(unprocessable("dictionary does not belong to this project"));
        }
        value_of_dictionary(&mut change, value, dictionary).await?;
    }
    for (dictionary, value) in &asked.0 {
        sqlx::query("DELETE FROM oe_schedule_code_assignment WHERE activity_id = $1 AND dictionary_id = $2")
            .bind(activity)
            .bind(dictionary)
            .execute(change.db())
            .await?;
        assign(&mut change, activity, dictionary, value).await?;
    }
    let reply = Reply::json(&assignments_of(change.db(), activity).await?)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct Bulk {
    dictionary: String,
    value: String,
    activities: Vec<String>,
}

impl Input for Bulk {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["dictionary_id", "value_id", "activity_ids"])?;
        Ok(Self {
            dictionary: fields.get("dictionary_id", id)?.required()?,
            value: fields.get("value_id", id)?.required()?,
            activities: fields.get("activity_ids", list(1, 20_000, id))?.required()?,
        })
    }
}

pub async fn bulk_assign_code(ctx: Ctx, user: Principal, asked: Bulk, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    let project = schedule_project(&ctx, &user, &mut change, schedule).await?;
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_schedule_code_dictionary WHERE id = $1 AND project_id = $2")
            .bind(&asked.dictionary)
            .bind(&project)
            .fetch_optional(change.db())
            .await?;
    if found.is_none() {
        return Err(refused(StatusCode::NOT_FOUND, "Code dictionary not found"));
    }
    value_of_dictionary(&mut change, &asked.value, &asked.dictionary).await?;
    let mut seen = HashSet::new();
    let unique: Vec<&str> =
        asked.activities.iter().map(String::as_str).filter(|activity| seen.insert(*activity)).collect();
    let valid: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         WHERE a.id = ANY($1) AND s.project_id = $2",
    )
    .bind(unique.as_slice())
    .bind(&project)
    .fetch_one(change.db())
    .await?;
    if usize::try_from(valid).ok() != Some(unique.len()) {
        return Err(unprocessable("some activities are not in this project"));
    }
    sqlx::query("DELETE FROM oe_schedule_code_assignment WHERE dictionary_id = $1 AND activity_id = ANY($2)")
        .bind(&asked.dictionary)
        .bind(unique.as_slice())
        .execute(change.db())
        .await?;
    let ids: Vec<String> = unique.iter().map(|_| new_id()).collect();
    sqlx::query(
        "INSERT INTO oe_schedule_code_assignment (id, created_at, updated_at, activity_id, dictionary_id, value_id) \
         SELECT n.id, t, t, n.activity, $3, $4 FROM unnest($1::text[], $2::text[]) AS n (id, activity), \
         clock_timestamp() t",
    )
    .bind(&ids)
    .bind(unique.as_slice())
    .bind(&asked.dictionary)
    .bind(&asked.value)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({"assigned": unique.len()}))?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct UdfValues(Vec<(String, Value)>);

impl Input for UdfValues {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["values"])?;
        let pair = |value: &Value| {
            let item = items(&["udf_id", "value"])(value)?;
            Some((item.get("udf_id").and_then(id)?, item.get("value").cloned().unwrap_or(Value::Null)))
        };
        Ok(Self(fields.get("values", list(0, ANY, pair))?.or(Vec::new())?))
    }
}

/// The typed columns of one value.
#[derive(Default)]
struct Typed {
    text: Option<String>,
    number: Option<String>,
    date: Option<String>,
    flag: Option<bool>,
}

/// A number the column keeps as it is sent: at most fourteen digits before the point and four
/// after it. Python answers with what was sent until the value is read again.
fn plain_number(value: &Value) -> Option<String> {
    let text = match value {
        Value::String(text) => text.clone(),
        Value::Number(number) => number.to_string(),
        _ => return None,
    };
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let bare = text.strip_prefix('-').unwrap_or(&text);
    let (whole, part) = bare.split_once('.').map_or((bare, None), |(whole, part)| (whole, Some(part)));
    let fits = digits(whole) && whole.len() <= 14 && part.is_none_or(|part| digits(part) && part.len() <= 4);
    fits.then_some(text)
}

/// `coerce_udf_value`, for the values whose outcome is certain. Python refuses or reads the others.
fn coerced(kind: &str, allowed: &[String], raw: &Value) -> Result<Typed, Stop> {
    const UNSURE: Stop = Stop::Forward("an own value that Python has to read");
    let mut typed = Typed::default();
    if raw.is_null() || raw.as_str() == Some("") {
        return Ok(typed);
    }
    let text = || raw.as_str().map(str::to_owned);
    match kind {
        "text" => typed.text = Some(text().ok_or(UNSURE)?),
        "number" => typed.number = Some(plain_number(raw).ok_or(UNSURE)?),
        "date" => typed.date = Some(text().filter(|text| day(text).is_some()).ok_or(UNSURE)?),
        "bool" => typed.flag = Some(raw.as_bool().ok_or(UNSURE)?),
        "enum" => typed.text = Some(text().filter(|text| allowed.contains(text)).ok_or(UNSURE)?),
        _ => return Err(UNSURE),
    }
    Ok(typed)
}

pub async fn set_activity_udf_values(
    ctx: Ctx,
    user: Principal,
    asked: UdfValues,
    mut change: Change,
) -> Result<Written, Stop> {
    let activity = ctx.id("activity_id")?;
    let project = activity_project(&ctx, &user, &mut change, activity).await?;
    let mut known: HashMap<&str, (String, Vec<String>)> = HashMap::new();
    for (udf, raw) in &asked.0 {
        if !known.contains_key(udf.as_str()) {
            let found: Option<(String, String)> = sqlx::query_as(
                "SELECT value_type, enum_values::text FROM oe_schedule_udf WHERE id = $1 AND project_id = $2",
            )
            .bind(udf)
            .bind(&project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
            let (kind, allowed) = found.ok_or_else(|| unprocessable("UDF does not belong to this project"))?;
            let allowed = if allowed == "null" { Vec::new() } else { json::texts(&allowed)? };
            known.insert(udf, (kind, allowed));
        }
        let (kind, allowed) = &known[udf.as_str()];
        let typed = coerced(kind, allowed, raw)?;
        sqlx::query("DELETE FROM oe_schedule_udf_value WHERE activity_id = $1 AND udf_id = $2")
            .bind(activity)
            .bind(udf)
            .execute(change.db())
            .await?;
        sqlx::query(
            "INSERT INTO oe_schedule_udf_value (id, created_at, updated_at, activity_id, udf_id, value_text, \
             value_number, value_date, value_bool) \
             SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(activity)
        .bind(udf)
        .bind(typed.text)
        .bind(typed.number)
        .bind(typed.date)
        .bind(typed.flag)
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&values_of(change.db(), activity).await?)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
