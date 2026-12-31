//! Writing, changing and deleting a skill. Each change of a skill adds a version and an event.
//! Every refusal is left to Python to word.

use oe_core::{
    Change, Ctx, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, list, one_of, record, text, whole},
    json, new_id, projects,
    stored::{Record, failed},
    write::{Event, Events},
};
use serde_json::{Map, Value, json};

use crate::generated::{SkillOut, skill_out};

const NAME: &str = "project_skills";
const KINDS: [&str; 8] =
    ["naming", "sheet_set", "status_codes", "approval_stages", "procedure", "house_style", "norms", "custom"];

/// `SkillExample`, with its fields in Python's order.
fn example(value: &Value) -> Option<Record> {
    let fields = value.as_object()?;
    let note = |text: &Value| text.as_str().filter(|text| text.chars().count() <= 500).map(str::to_owned);
    let mut out = Map::new();
    out.insert("value".into(), Value::String(note(fields.get("value")?)?));
    let valid = fields.get("valid").map_or(Some(true), flag)?;
    out.insert("valid".into(), Value::Bool(valid));
    let remark = fields.get("note").map_or_else(|| Some(String::new()), note)?;
    out.insert("note".into(), Value::String(remark));
    Some(out)
}

fn priority(value: &Value) -> Option<i32> {
    i32::try_from(whole(0, 100)(value)?).ok()
}

fn key(value: &Value) -> Option<String> {
    let key = value.as_str()?;
    let first = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    let sure = (1..=80).contains(&key.len())
        && key.bytes().next().is_some_and(first)
        && key.bytes().all(|b| first(b) || b"_.-".contains(&b));
    sure.then(|| key.to_owned())
}

pub struct New {
    project: String,
    key: String,
    title: String,
    kind: String,
    rule: Record,
    instructions: String,
    examples: Vec<Record>,
    tags: Vec<String>,
    priority: i32,
    is_active: bool,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            key: fields.get("key", key)?.required()?,
            title: fields.get("title", text(1, 200))?.required()?,
            kind: fields.get("kind", one_of(&KINDS))?.or("custom".to_owned())?,
            rule: fields.get("rule", record)?.or(Map::new())?,
            instructions: fields.get("instructions", text(0, 20_000))?.or(String::new())?,
            examples: fields.get("examples", list(0, 50, example))?.or(Vec::new())?,
            tags: fields.get("tags", list(0, 30, text(0, usize::MAX)))?.or(Vec::new())?,
            priority: fields.get("priority", priority)?.or(50)?,
            is_active: fields.get("is_active", flag)?.or(true)?,
        })
    }
}

async fn load(id: &str, change: &mut Change) -> Result<SkillOut, Stop> {
    sqlx::query_as(concat!("SELECT ", skill_out!(), "FROM oe_project_skills_skill t WHERE t.id = $1 FOR UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("no such skill"))
}

/// The state of a skill as it is kept with its version.
fn snapshot(row: &SkillOut) -> String {
    let state = json!({
        "key": row.key,
        "kind": row.kind,
        "title": row.title,
        "rule": row.rule.0,
        "instructions": row.instructions,
        "examples": row.examples.0,
        "tags": row.tags.0,
        "priority": row.priority,
        "is_active": row.is_active,
    });
    json::dumps(&state)
}

async fn add_version(row: &SkillOut, user: &Principal, note: &str, change: &mut Change) -> Result<(), Stop> {
    let note: String = note.chars().take(500).collect();
    sqlx::query(
        "INSERT INTO oe_project_skills_version \
         (id, created_at, updated_at, skill_id, project_id, version, snapshot, changed_by, change_note) \
         SELECT $1, now, now, $2, $3, $4, $5::text::json, $6, $7 FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&row.id.0)
    .bind(&row.project_id.0)
    .bind(row.version)
    .bind(snapshot(row))
    .bind(&user.id)
    .bind(note)
    .execute(change.db())
    .await?;
    Ok(())
}

fn told(name: &'static str, row: &SkillOut, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: NAME, object: format!("project_skill:{}", row.id.0), data }])
}

fn history() -> History {
    History::Silent("Python keeps none")
}

pub async fn create_skill(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let added: Option<String> = sqlx::query_scalar(
        "INSERT INTO oe_project_skills_skill \
         (id, created_at, updated_at, project_id, key, kind, title, rule, instructions, examples, tags, priority, \
          is_active, version, source, updated_by) \
         SELECT $1, now, now, $2, $3, $4, $5, $6::text::json, $7, $8::text::json, $9::text::json, $10, $11, 1, \
          'custom', $12 FROM clock_timestamp() now ON CONFLICT (project_id, key) DO NOTHING RETURNING id",
    )
    .bind(new_id())
    .bind(&new.project)
    .bind(&new.key)
    .bind(&new.kind)
    .bind(&new.title)
    .bind(json::dumps(&Value::Object(new.rule.clone())))
    .bind(&new.instructions)
    .bind(json::dumps(&json!(new.examples.clone())))
    .bind(json::dumps(&json!(new.tags)))
    .bind(new.priority)
    .bind(new.is_active)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let id = added.ok_or(Stop::Forward("a key that is taken"))?;
    let row = load(&id, &mut change).await?;
    add_version(&row, &user, "created", &mut change).await?;
    let data = json!({"project_id": row.project_id.0, "skill_id": row.id.0, "key": row.key, "version": 1});
    let events = told("project_skills.skill.created", &row, data);
    let reply = Reply::json(&row)?.ordered_as(&new.examples)?.ordered_as(&new.rule)?.created();
    Ok(change.done(reply, history(), events))
}

pub struct Changes {
    title: Option<String>,
    rule: Option<Record>,
    instructions: Option<String>,
    examples: Option<Vec<Record>>,
    tags: Option<Vec<String>>,
    priority: Option<i32>,
    is_active: Option<bool>,
    note: String,
}

/// A field that was sent. A `null` would reach a column that takes none, so Python gets it.
fn sent<T>(field: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match field {
        Some(None) => Err(Stop::Forward("a field that is null")),
        other => Ok(other.flatten()),
    }
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: sent(fields.get("title", text(1, 200))?.sent())?,
            rule: sent(fields.get("rule", record)?.sent())?,
            instructions: sent(fields.get("instructions", text(0, 20_000))?.sent())?,
            examples: sent(fields.get("examples", list(0, 50, example))?.sent())?,
            tags: sent(fields.get("tags", list(0, 30, text(0, usize::MAX)))?.sent())?,
            priority: sent(fields.get("priority", priority)?.sent())?,
            is_active: sent(fields.get("is_active", flag)?.sent())?,
            note: fields.get("change_note", text(0, 500))?.or(String::new())?,
        })
    }
}

/// Equality as Python has it, where `1`, `1.0` and `True` are one value.
fn equal(a: &Value, b: &Value) -> bool {
    let number = |value: &Value| value.as_f64().or_else(|| value.as_bool().map(|flag| f64::from(u8::from(flag))));
    match (a, b) {
        (Value::Array(a), Value::Array(b)) => a.len() == b.len() && a.iter().zip(b).all(|(a, b)| equal(a, b)),
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len() && a.iter().all(|(key, a)| b.get(key).is_some_and(|b| equal(a, b)))
        }
        (Value::Number(x), Value::Number(y)) if !x.is_f64() && !y.is_f64() => x == y,
        _ => number(a).map_or_else(|| a == b, |a| number(b) == Some(a)),
    }
}

pub async fn update_skill(ctx: Ctx, user: Principal, new: Changes, mut change: Change) -> Result<Written, Stop> {
    let mut row = load(ctx.id("skill_id")?, &mut change).await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    let mut update = Update::new("oe_project_skills_skill");
    let mut changed: Vec<&str> = Vec::new();
    // The answer keeps the sent order of what is written; the reload has the database's.
    let mut written: Vec<Value> = Vec::new();
    if let Some(title) = new.title.filter(|title| *title != row.title) {
        update.put("title", title.clone(), "");
        row.title = title;
        changed.push("title");
    }
    if let Some(rule) = new.rule.filter(|rule| !equal(&json!(rule), &json!(row.rule.0))) {
        update.put("rule", json::dumps(&json!(rule)), "::text::json");
        written.push(json!(rule));
        changed.push("rule");
    }
    if let Some(instructions) = new.instructions.filter(|sent| *sent != row.instructions) {
        update.put("instructions", instructions, "");
        changed.push("instructions");
    }
    if let Some(examples) = new.examples.filter(|sent| !equal(&json!(sent), &json!(row.examples.0))) {
        update.put("examples", json::dumps(&json!(examples)), "::text::json");
        written.push(json!(examples));
        changed.push("examples");
    }
    if let Some(tags) = new.tags.filter(|sent| *sent != row.tags.0) {
        update.put("tags", json::dumps(&json!(tags)), "::text::json");
        changed.push("tags");
    }
    if let Some(priority) = new.priority.filter(|sent| *sent != row.priority) {
        update.put("priority", priority, "");
        changed.push("priority");
    }
    if let Some(is_active) = new.is_active.filter(|sent| *sent != row.is_active) {
        update.put("is_active", is_active, "");
        changed.push("is_active");
    }
    if changed.is_empty() {
        let reply = Reply::json(&row)?;
        return Ok(change.done(reply, history(), Events::Silent("nothing changed")));
    }
    update.put("version", if row.version == 0 { 2 } else { row.version + 1 }, "");
    update.put("updated_by", user.id.clone(), "");
    update.run(&row.id.0, change.db()).await?;
    let row = load(&row.id.0, &mut change).await?;
    let note = if new.note.is_empty() {
        changed.sort_unstable();
        changed.join(", ")
    } else {
        new.note
    };
    add_version(&row, &user, &note, &mut change).await?;
    let data = json!({"project_id": row.project_id.0, "skill_id": row.id.0, "key": row.key, "version": row.version});
    let events = told("project_skills.skill.updated", &row, data);
    let mut reply = Reply::json(&row)?;
    for part in &written {
        reply = reply.ordered_as(part)?;
    }
    Ok(change.done(reply, history(), events))
}

pub async fn delete_skill(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = load(ctx.id("skill_id")?, &mut change).await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_project_skills_skill WHERE id = $1").bind(&row.id.0).execute(change.db()).await?;
    let data = json!({"project_id": row.project_id.0, "skill_id": row.id.0, "key": row.key});
    let events = told("project_skills.skill.deleted", &row, data);
    Ok(change.done(Reply::nothing(), history(), events))
}
