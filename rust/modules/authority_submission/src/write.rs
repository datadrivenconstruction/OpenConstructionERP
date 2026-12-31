//! Creating, changing, checking, rendering to XML, submitting and removing a submission. A request
//! Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{id, one_of, record, stripped},
    json::{dumps, truthy},
    new_id, projects,
    stored::{alike, failed},
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::generated::{SubmissionResponse, submission_response};

const SETTABLE: [&str; 4] = ["signed_pending", "accepted", "rejected", "draft"];
const REFUSED: Stop = Stop::Forward("Python words this refusal");
const OTHER: Stop = Stop::Forward("a stored value of another shape");
const NOW_ISO: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
     'YYYY-MM-DD\"T\"HH24:MI:SS.US+00:00'), '.000000+', '+')";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let new = Access::NoProject {
        permission: Some("authority_submission.create"),
        reason: "the handler checks the project the body names",
    };
    let one = "/api/v1/authority-submission/submissions/{submission_id}/";
    module
        .write_body(
            "create_submission",
            Method::POST,
            "/api/v1/authority-submission/submissions/",
            new,
            State::On,
            create,
        )
        .write_body("update_submission", Method::PATCH, one, of("authority_submission.update"), State::On, update)
        .write("delete_submission", Method::DELETE, one, of("authority_submission.delete"), State::On, delete)
        .write(
            "validate_submission",
            Method::POST,
            "/api/v1/authority-submission/submissions/{submission_id}/validate",
            of("authority_submission.update"),
            State::On,
            validate,
        )
        .write(
            "generate_xml",
            Method::POST,
            "/api/v1/authority-submission/submissions/{submission_id}/generate-xml",
            of("authority_submission.update"),
            State::On,
            generate_xml,
        )
        .write(
            "submit_submission",
            Method::POST,
            "/api/v1/authority-submission/submissions/{submission_id}/submit",
            of("authority_submission.submit"),
            State::On,
            submit,
        )
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("authority submissions keep no history of this");
    Ok(change.done(reply, history, Events::Silent("nor do they publish an event")))
}

fn parsed(text: Option<&str>) -> Result<Value, Stop> {
    let Some(text) = text else { return Ok(Value::Null) };
    serde_json::from_str(text).ok().filter(alike).ok_or(OTHER)
}

/// `==` in Python between two JSON values: `1`, `1.0` and `True` are one value.
fn same(a: &Value, b: &Value) -> bool {
    let number = |value: &Value| match value {
        Value::Bool(value) => Some(f64::from(u8::from(*value))),
        value => value.as_f64(),
    };
    match (a, b) {
        (Value::Array(a), Value::Array(b)) => a.len() == b.len() && a.iter().zip(b).all(|(a, b)| same(a, b)),
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len() && a.iter().all(|(key, a)| b.get(key).is_some_and(|b| same(a, b)))
        }
        _ => number(a).map_or_else(|| a == b, |a| number(b) == Some(a)),
    }
}

/// `dict[str, Any]` in a schema that strips strings, which strips the keys too.
fn dict(value: &Value) -> Option<Map<String, Value>> {
    record(value).filter(|map| map.keys().all(|key| py_strip(key) == key))
}

async fn shown(id: &str, change: &mut Change) -> Result<Reply, Stop> {
    let row: SubmissionResponse = sqlx::query_as(concat!(
        "SELECT ",
        submission_response!(),
        "FROM oe_authority_submission_submission t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    Reply::json(&row)
}

struct New {
    project: String,
    profile: String,
    title: String,
    payload: Map<String, Value>,
    metadata: Map<String, Value>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            profile: fields.get("profile_id", id)?.required()?,
            title: fields.get("title", stripped(1, 255))?.required()?,
            payload: fields.get("payload", dict)?.or(Map::new())?,
            metadata: fields.get("metadata", dict)?.or(Map::new())?,
        })
    }
}

async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_authority_submission_profile WHERE id = $1)")
        .bind(&new.profile)
        .fetch_one(change.db())
        .await?;
    if !known {
        return Err(REFUSED);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_authority_submission_submission (id, created_at, updated_at, project_id, profile_id, title, \
         payload, status, metadata, created_by) SELECT $1, t, t, $2, $3, $4, $5::text::json, 'draft', \
         $6::text::json, $7 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.profile)
    .bind(&new.title)
    .bind(dumps(&Value::Object(new.payload.clone())))
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = shown(&id, &mut change).await?;
    done(change, reply.ordered_as(&new.metadata)?.ordered_as(&new.payload)?.created())
}

#[derive(sqlx::FromRow)]
struct Held {
    id: String,
    profile_id: String,
    title: String,
    status: String,
    payload: String,
    generated_xml: Option<String>,
    validation_report: Option<String>,
    metadata: String,
}

/// The submission of the path, locked, if the user may open its project.
async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Held, Stop> {
    let id = ctx.id("submission_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_authority_submission_submission WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or(REFUSED)?, user, Rule::Shared).await?;
    Ok(sqlx::query_as(
        "SELECT id, profile_id, title, status, payload::text AS payload, generated_xml, \
         validation_report::text AS validation_report, metadata::text AS metadata \
         FROM oe_authority_submission_submission WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?)
}

struct Changed {
    title: Option<String>,
    payload: Option<Map<String, Value>>,
    status: Option<String>,
    /// Sent, and then maybe `null`, which only keeps what is there.
    metadata: Option<Option<Map<String, Value>>>,
}

/// A field whose `null` Python does not take well.
fn valued<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null that Python answers itself")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for Changed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: valued(fields.get("title", stripped(1, 255))?.sent())?,
            payload: valued(fields.get("payload", dict)?.sent())?,
            status: fields.get("status", one_of(&SETTABLE))?.optional(),
            metadata: fields.get("metadata", dict)?.sent(),
        })
    }
}

/// `_ALLOWED_TRANSITIONS`, as far as a body can ask for one.
fn allowed(current: &str, target: &str) -> bool {
    matches!(
        (current, target),
        ("validated" | "signed_pending" | "rejected", "draft")
            | ("validated", "signed_pending")
            | ("submitted", "accepted" | "rejected")
    )
}

async fn update(ctx: Ctx, user: Principal, new: Changed, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_authority_submission_submission");
    let mut status = held.status.clone();
    if let Some(payload) = new.payload {
        let payload = Value::Object(payload);
        if !same(&payload, &parsed(Some(&held.payload))?) {
            update.put("payload", dumps(&payload), "::text::json");
            if held.generated_xml.is_some() {
                update.put("generated_xml", None::<String>, "");
            }
            if !parsed(held.validation_report.as_deref())?.is_null() {
                update.put("validation_report", "null".to_owned(), "::text::json");
            }
            "draft".clone_into(&mut status);
        }
    }
    if let Some(title) = new.title {
        update.set("title", &held.title, title);
    }
    let mut metadata = match parsed(Some(&held.metadata))? {
        Value::Object(map) => map,
        Value::Null => Map::new(),
        _ => return Err(OTHER),
    };
    if let Some(Some(incoming)) = new.metadata {
        for (key, value) in incoming {
            metadata.insert(key, value);
        }
    }
    if let Some(target) = new.status
        && target != status
    {
        if !allowed(&status, &target) {
            return Err(REFUSED);
        }
        status = target;
    }
    update.set("status", &held.status, status);
    let now: String = sqlx::query_scalar(NOW_ISO).fetch_one(change.db()).await?;
    metadata.insert("updated_by".to_owned(), Value::from(user.id.clone()));
    metadata.insert("updated_at".to_owned(), Value::from(now));
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.run(&held.id, change.db()).await?;
    let reply = shown(&held.id, &mut change).await?;
    done(change, reply)
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_authority_submission_submission WHERE id = $1")
        .bind(&held.id)
        .execute(change.db())
        .await?;
    done(change, Reply::nothing())
}

async fn submit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    let report = parsed(held.validation_report.as_deref())?;
    let submittable = matches!(held.status.as_str(), "validated" | "signed_pending");
    if !submittable || report.get("status").and_then(Value::as_str) != Some("passed") {
        return Err(REFUSED);
    }
    sqlx::query(
        "UPDATE oe_authority_submission_submission SET status = 'submitted', submitted_at = t, updated_at = t \
         FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(&held.id)
    .execute(change.db())
    .await?;
    let reply = shown(&held.id, &mut change).await?;
    done(change, reply)
}

// ── The profile ──────────────────────────────────────────────────────────────

/// `spec.get(key)` of a text, `""` when it is not there or falsy.
fn word<'a>(spec: &'a Map<String, Value>, key: &str) -> Result<&'a str, Stop> {
    match spec.get(key) {
        Some(Value::String(word)) => Ok(word),
        Some(value) if truthy(value) => Err(OTHER),
        _ => Ok(""),
    }
}

/// `str(spec.get(key, fallback))`, for the texts a profile holds.
fn named<'a>(spec: &'a Map<String, Value>, key: &str, fallback: &'a str) -> Result<&'a str, Stop> {
    match spec.get(key) {
        None => Ok(fallback),
        Some(Value::String(word)) => Ok(word),
        Some(_) => Err(OTHER),
    }
}

fn specs(value: &Value) -> Result<Vec<&Map<String, Value>>, Stop> {
    value.as_array().ok_or(OTHER)?.iter().map(|spec| spec.as_object().ok_or(OTHER)).collect()
}

/// The nested fields of a spec, none when there are none.
fn nested(spec: &Map<String, Value>) -> Result<Vec<&Map<String, Value>>, Stop> {
    match spec.get("fields") {
        Some(fields) if truthy(fields) => specs(fields),
        _ => Ok(Vec::new()),
    }
}

struct Profile {
    fields: Value,
    root: String,
    version: String,
    format: String,
}

async fn profile_of(held: &Held, change: &mut Change) -> Result<Profile, Stop> {
    let row: Option<(String, String, String, String)> = sqlx::query_as(
        "SELECT field_spec::text, root_element, schema_version, format_key \
         FROM oe_authority_submission_profile WHERE id = $1",
    )
    .bind(&held.profile_id)
    .fetch_optional(change.db())
    .await?;
    let (fields, root, version, format) = row.ok_or(REFUSED)?;
    Ok(Profile { fields: parsed(Some(&fields))?, root, version, format })
}

// ── Validation ───────────────────────────────────────────────────────────────

/// `_type_ok`
fn type_ok(value: &Value, kind: &str) -> bool {
    match kind {
        "string" | "date" => value.is_string(),
        "integer" => value.is_i64() || value.is_u64(),
        "number" => value.is_number(),
        "boolean" => value.is_boolean(),
        "array" => value.is_array(),
        "object" => value.is_object(),
        _ => true,
    }
}

/// `type(value).__name__`
fn python_type(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(number) if number.is_f64() => "float",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    }
}

fn failure(field: &str, message: String) -> Value {
    json!({"field": field, "ok": false, "severity": "error", "message": message})
}

fn empty(value: Option<&Value>) -> bool {
    matches!(value, None | Some(Value::Null)) || value.and_then(Value::as_str) == Some("")
}

/// The required parts of an object or of each object of a list that are missing.
fn missing_parts(name: &str, spec: &Map<String, Value>, value: &Value) -> Result<Vec<(String, String)>, Stop> {
    let fields = nested(spec)?;
    let kind = named(spec, "type", "string")?;
    let mut missing = Vec::new();
    let required = |sub: &&&Map<String, Value>| sub.get("required").is_some_and(truthy);
    if kind == "array" && !fields.is_empty() {
        for (at, item) in value.as_array().ok_or(OTHER)?.iter().enumerate() {
            for sub in fields.iter().filter(required) {
                let part = named(sub, "name", "")?;
                if !item.is_object() || empty(item.get(part)) {
                    missing.push((
                        format!("{name}[{at}].{part}"),
                        format!("Required field '{part}' is missing in {name}[{at}]."),
                    ));
                }
            }
        }
    } else if kind == "object" {
        for sub in fields.iter().filter(required) {
            let part = named(sub, "name", "")?;
            if empty(value.get(part)) {
                missing.push((format!("{name}.{part}"), format!("Required field '{part}' is missing in {name}.")));
            }
        }
    }
    Ok(missing)
}

/// `validate_payload`
fn report(payload: &Map<String, Value>, fields: &Value) -> Result<Value, Stop> {
    let (mut results, mut missing, mut mismatches) = (Vec::new(), Vec::new(), Vec::new());
    let mut errors = 0_u32;
    for spec in specs(fields)? {
        let name = named(spec, "name", "")?;
        let kind = named(spec, "type", "string")?;
        let Some(value) = payload.get(name).filter(|value| !value.is_null()) else {
            if spec.get("required").is_some_and(truthy) {
                missing.push(name.to_owned());
                results.push(failure(name, format!("Required field '{name}' is missing.")));
                errors += 1;
            }
            continue;
        };
        if !type_ok(value, kind) {
            let got = python_type(value);
            mismatches.push(json!({"field": name, "expected": kind, "got": got}));
            results.push(failure(name, format!("Field '{name}' expected {kind}, got {got}.")));
            errors += 1;
            continue;
        }
        let parts = missing_parts(name, spec, value)?;
        if parts.is_empty() {
            results.push(json!({"field": name, "ok": true, "severity": "info", "message": "OK"}));
        }
        for (field, message) in parts {
            results.push(failure(&field, message));
            missing.push(field);
            errors += 1;
        }
    }
    let total = u32::try_from(results.len()).map_err(|_| OTHER)?;
    let mut ratio = if total > 0 { f64::from(total - errors) * 3.0 / (f64::from(total) * 3.0) } else { 1.0 };
    if total > 0 && errors > 0 {
        ratio = ratio.min(0.5 / (1.0 + f64::from(errors)));
    }
    let score: f64 = format!("{ratio:.4}").parse().map_err(|_| OTHER)?;
    let report = json!({
        "status": if errors > 0 { "errors" } else { "passed" },
        "score": score,
        "checked": total,
        "errors": errors,
        "missing_required": missing,
        "type_mismatches": mismatches,
        "results": results,
    });
    // A score too small to be written alike on both sides is left to Python.
    if alike(&report) { Ok(report) } else { Err(OTHER) }
}

async fn validate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    let profile = profile_of(&held, &mut change).await?;
    let payload = parsed(Some(&held.payload))?;
    let report = report(payload.as_object().ok_or(OTHER)?, &profile.fields)?;
    let mut update = Update::new("oe_authority_submission_submission");
    if !same(&parsed(held.validation_report.as_deref())?, &report) {
        update.put("validation_report", dumps(&report), "::text::json");
    }
    if report["status"] == "passed" {
        if held.status == "draft" {
            update.put("status", "validated".to_owned(), "");
        }
    } else if matches!(held.status.as_str(), "validated" | "signed_pending") {
        update.put("status", "draft".to_owned(), "");
    }
    update.run(&held.id, change.db()).await?;
    let reply = Reply::json(&report)?;
    done(change, reply)
}

// ── XML ──────────────────────────────────────────────────────────────────────

/// `ElementTree` escaping of a text.
fn escaped(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

/// The same for the value of an attribute.
fn attribute(text: &str) -> String {
    escaped(text)
        .replace('"', "&quot;")
        .replace("\r\n", "&#13;&#10;")
        .replace('\r', "&#13;")
        .replace('\n', "&#10;")
        .replace('\t', "&#09;")
}

fn element(tag: &str, inner: &str, xml: &mut String) {
    if inner.is_empty() {
        xml.extend(["<", tag, " />"]);
    } else {
        xml.extend(["<", tag, ">", inner, "</", tag, ">"]);
    }
}

/// `_coerce_text`, escaped. `str` of a list or a dict is left to Python.
fn coerced(value: &Value) -> Result<String, Stop> {
    Ok(match value {
        Value::Null => String::new(),
        Value::Bool(value) => value.to_string(),
        Value::Number(_) => dumps(value),
        Value::String(text) => escaped(text),
        Value::Array(_) | Value::Object(_) => return Err(Stop::Forward("a value Python writes as its repr")),
    })
}

/// `_append_field`
fn append(spec: &Map<String, Value>, value: &Value, depth: u8, xml: &mut String) -> Result<(), Stop> {
    if depth > 16 {
        return Err(OTHER);
    }
    let tag = [word(spec, "xml_tag")?, word(spec, "name")?].into_iter().find(|tag| !tag.is_empty()).unwrap_or("field");
    let kind = named(spec, "type", "string")?;
    let mut inner = String::new();
    if kind == "array" {
        let item_tag = Some(word(spec, "item_tag")?).filter(|tag| !tag.is_empty()).unwrap_or("item");
        let fields = nested(spec)?;
        let items: &[Value] = match value {
            Value::Array(items) => items,
            value if !truthy(value) => &[],
            _ => return Err(OTHER),
        };
        for item in items {
            let mut body = String::new();
            match item.as_object().filter(|_| !fields.is_empty()) {
                Some(item) => children(&fields, item, depth, &mut body)?,
                None => body = coerced(item)?,
            }
            element(item_tag, &body, &mut inner);
        }
    } else if kind == "object" {
        if let Some(value) = value.as_object() {
            let fields = match spec.get("fields") {
                None => Vec::new(),
                Some(fields) => specs(fields)?,
            };
            children(&fields, value, depth, &mut inner)?;
        }
    } else {
        inner = coerced(value)?;
    }
    element(tag, &inner, xml);
    Ok(())
}

/// The fields of a spec that a value holds, in the spec's order.
fn children(
    fields: &[&Map<String, Value>],
    values: &Map<String, Value>,
    depth: u8,
    xml: &mut String,
) -> Result<(), Stop> {
    for spec in fields {
        if let Some(value) = spec.get("name").and_then(Value::as_str).and_then(|name| values.get(name)) {
            append(spec, value, depth + 1, xml)?;
        }
    }
    Ok(())
}

async fn generate_xml(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    let profile = profile_of(&held, &mut change).await?;
    let payload = parsed(Some(&held.payload))?;
    let mut body = String::new();
    children(&specs(&profile.fields)?, payload.as_object().ok_or(OTHER)?, 0, &mut body)?;
    let root = Some(profile.root.as_str()).filter(|root| !root.is_empty()).unwrap_or("Document");
    let open =
        format!("{root} schemaVersion=\"{}\" format=\"{}\"", attribute(&profile.version), attribute(&profile.format));
    let element = if body.is_empty() { format!("<{open} />") } else { format!("<{open}>{body}</{root}>") };
    let xml = format!("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n{element}");
    if held.generated_xml.as_ref() != Some(&xml) {
        let mut update = Update::new("oe_authority_submission_submission");
        update.put("generated_xml", xml.clone(), "");
        update.run(&held.id, change.db()).await?;
    }
    let reply = Reply::json(&json!({"submission_id": held.id, "xml": xml}))?;
    done(change, reply)
}
