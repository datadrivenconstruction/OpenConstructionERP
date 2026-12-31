//! Adding, changing, deleting and linking single requirements. Every refusal is left to Python to
//! word. The events only feed the search index of Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{flag, id, record, stripped},
    json::{dumps, merged},
    moment, new_id, projects,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{Record, requirement, writing};

const CONSTRAINTS: [&str; 10] =
    ["equals", "not_equals", "min", "max", "range", "contains", "not_contains", "regex", "exists", "not_exists"];
const PRIORITIES: [&str; 5] = ["must", "should", "could", "wont", "may"];
const ROLES: [&str; 7] = ["", "client", "designer", "contractor", "authority", "operator", "end_user"];
const PHASES: [&str; 12] = [
    "",
    "strategy",
    "brief",
    "concept",
    "design",
    "approval",
    "detail",
    "tender",
    "award",
    "construction",
    "handover",
    "operation",
];
const METHODS: [&str; 7] = ["", "inspection", "analysis", "demonstration", "test", "document_review", "model_check"];
const STATUSES: [&str; 4] = ["open", "verified", "linked", "conflict"];
const LINKS: [&str; 4] = ["manual", "import", "ai", "migrated"];
const SILENT: History = History::Silent("Python keeps none");

const ONE: &str = "/api/v1/requirements/{set_id}/requirements/{req_id}";

pub fn routes(module: Module) -> Module {
    module
        .write_body(
            "add_requirement",
            Method::POST,
            "/api/v1/requirements/{set_id}/requirements/",
            writing("requirements.create"),
            State::On,
            add,
        )
        .write_rows(
            "bulk_add_requirements",
            Method::POST,
            "/api/v1/requirements/{set_id}/requirements/bulk/",
            writing("requirements.create"),
            State::On,
            add_many,
        )
        .write_body(
            "bulk_delete_requirements",
            Method::POST,
            "/api/v1/requirements/{set_id}/requirements/bulk-delete/",
            writing("requirements.delete"),
            State::On,
            delete_many,
        )
        .write_body("update_requirement", Method::PATCH, ONE, writing("requirements.update"), State::On, change_one)
        .write("delete_requirement", Method::DELETE, ONE, writing("requirements.delete"), State::On, delete_one)
        .write_body(
            "link_requirement_to_bim",
            Method::PATCH,
            "/api/v1/requirements/{set_id}/requirements/{req_id}/bim-links/",
            writing("requirements.update"),
            State::On,
            link_elements,
        )
        .write(
            "link_to_position",
            Method::POST,
            "/api/v1/requirements/{set_id}/requirements/{req_id}/link/{position_id}",
            writing("requirements.update"),
            State::On,
            link_position,
        )
        .write_body(
            "attach_position",
            Method::POST,
            "/api/v1/requirements/{set_id}/requirements/{req_id}/positions/",
            writing("requirements.update"),
            State::On,
            attach,
        )
        .write(
            "detach_position",
            Method::DELETE,
            "/api/v1/requirements/{set_id}/requirements/{req_id}/positions/{position_id}",
            writing("requirements.update"),
            State::On,
            detach,
        )
}

fn event(name: &'static str, set: &str, data: Value) -> Event {
    Event { name, source_module: "oe_requirements", object: format!("requirement_set:{set}"), data }
}

fn ids(requirement: &str, set: &str) -> Value {
    json!({"requirement_id": requirement, "requirement_set_id": set})
}

/// A text that has to be one of `allowed`.
fn word(value: String, allowed: &[&str]) -> Result<String, Stop> {
    if allowed.contains(&value.as_str()) { Ok(value) } else { Err(Stop::Forward("a word Python refuses")) }
}

/// The text the column keeps for a share between 0 and 1.
fn share(value: &Value) -> Option<String> {
    let number = value.as_f64().filter(|number| (0.0..=1.0).contains(number))?;
    Some(dumps(&Value::from(number))).filter(|text| text.len() <= 10)
}

struct NewItem {
    entity: String,
    attribute: String,
    constraint_type: String,
    constraint_value: String,
    unit: String,
    category: String,
    priority: String,
    confidence: Option<String>,
    source_ref: String,
    rationale: String,
    originator: String,
    originator_role: String,
    phase: String,
    method: String,
    parent: Option<String>,
    notes: String,
    metadata: Map<String, Value>,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |name, most, fallback: &str| fields.get(name, stripped(0, most))?.or(fallback.to_owned());
        let long = usize::MAX;
        Ok(Self {
            entity: fields.get("entity", stripped(1, 255))?.required()?,
            attribute: fields.get("attribute", stripped(1, 255))?.required()?,
            constraint_type: word(text("constraint_type", long, "equals")?, &CONSTRAINTS)?,
            constraint_value: text("constraint_value", 500, "")?,
            unit: text("unit", 50, "")?,
            category: text("category", 100, "general")?,
            priority: word(text("priority", long, "must")?, &PRIORITIES)?,
            confidence: fields.get("confidence", share)?.optional(),
            source_ref: text("source_ref", 500, "")?,
            rationale: text("rationale", long, "")?,
            originator: text("originator", 255, "")?,
            originator_role: word(text("originator_role", long, "")?, &ROLES)?,
            phase: word(text("phase", long, "")?, &PHASES)?,
            method: word(text("verification_method", long, "")?, &METHODS)?,
            parent: fields.get("parent_requirement_id", id)?.optional(),
            notes: text("notes", long, "")?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

/// The project of the set in the path.
async fn set_of<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<&'c str, Stop> {
    let set = ctx.id("set_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id::text FROM oe_requirements_set WHERE id = $1")
        .bind(set)
        .fetch_optional(change.db())
        .await?;
    let project = project.ok_or(Stop::Forward("no such set"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(set)
}

/// The requirement in the path, locked.
struct Held<'c> {
    id: &'c str,
    set: String,
    project: String,
    position: Option<String>,
    metadata: String,
}

/// The requirement decides the project; the set of the path only has to be an id.
async fn held<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<Held<'c>, Stop> {
    ctx.id("set_id")?;
    let requirement = ctx.id("req_id")?;
    let row: Option<(String, String, Option<String>, String)> = sqlx::query_as(
        "SELECT i.requirement_set_id::text, s.project_id::text, i.linked_position_id::text, \
         COALESCE(i.metadata::text, 'null') FROM oe_requirements_item i \
         JOIN oe_requirements_set s ON s.id = i.requirement_set_id WHERE i.id = $1 FOR UPDATE OF i",
    )
    .bind(requirement)
    .fetch_optional(change.db())
    .await?;
    let (set, project, position, metadata) = row.ok_or(Stop::Forward("no such requirement"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(Held { id: requirement, set, project, position, metadata })
}

async fn shown(db: &mut PgConnection, id: &str) -> Result<Record, Stop> {
    let row: String = sqlx::query_scalar(items_of!("WHERE t.id = $1")).bind(id).fetch_one(db).await?;
    requirement(&row)
}

/// The row is not read again by Python, so its metadata keeps the order it was sent in.
async fn insert(db: &mut PgConnection, set: &str, user: &str, new: NewItem) -> Result<(String, Record), Stop> {
    let item = new_id();
    sqlx::query(
        "INSERT INTO oe_requirements_item (id, created_at, updated_at, requirement_set_id, entity, attribute, \
         constraint_type, constraint_value, unit, category, priority, confidence, source_ref, status, rationale, \
         originator, originator_role, phase, verification_method, parent_requirement_id, notes, created_by, \
         metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'open', $12, $13, $14, $15, $16, $17, \
         $18, $19, $20::text::json FROM clock_timestamp() t",
    )
    .bind(&item)
    .bind(set)
    .bind(&new.entity)
    .bind(&new.attribute)
    .bind(&new.constraint_type)
    .bind(&new.constraint_value)
    .bind(&new.unit)
    .bind(&new.category)
    .bind(&new.priority)
    .bind(&new.confidence)
    .bind(&new.source_ref)
    .bind(&new.rationale)
    .bind(&new.originator)
    .bind(&new.originator_role)
    .bind(&new.phase)
    .bind(&new.method)
    .bind(&new.parent)
    .bind(&new.notes)
    .bind(user)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(&mut *db)
    .await?;
    let mut answer = shown(db, &item).await?;
    answer.insert("metadata".to_owned(), Value::Object(new.metadata));
    Ok((item, answer))
}

async fn add(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let set = set_of(&ctx, &user, &mut change).await?;
    let (item, answer) = insert(change.db(), set, &user.id, new).await?;
    let reply = Reply::json(&answer)?.created();
    let created = event("requirements.requirement.created", set, ids(&item, set));
    Ok(change.done(reply, SILENT, Events::Send(vec![created])))
}

async fn add_many(ctx: Ctx, user: Principal, rows: Vec<NewItem>, mut change: Change) -> Result<Written, Stop> {
    let set = set_of(&ctx, &user, &mut change).await?;
    let (mut answers, mut events) = (Vec::new(), Vec::new());
    for new in rows {
        let (item, answer) = insert(change.db(), set, &user.id, new).await?;
        events.push(event("requirements.requirement.created", set, ids(&item, set)));
        answers.push(answer);
    }
    let reply = Reply::json(&answers)?.created();
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

/// Python detaches the children itself, which moves their `updated_at`.
async fn remove(db: &mut PgConnection, id: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_requirements_item SET parent_requirement_id = NULL, updated_at = clock_timestamp() \
         WHERE parent_requirement_id = $1",
    )
    .bind(id)
    .execute(&mut *db)
    .await?;
    sqlx::query("DELETE FROM oe_requirements_item WHERE id = $1").bind(id).execute(db).await?;
    Ok(())
}

async fn delete_one(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let set = set_of(&ctx, &user, &mut change).await?;
    let item = ctx.id("req_id")?;
    let of: Option<String> =
        sqlx::query_scalar("SELECT requirement_set_id::text FROM oe_requirements_item WHERE id = $1 FOR UPDATE")
            .bind(item)
            .fetch_optional(change.db())
            .await?;
    if of.as_deref() != Some(set) {
        return Err(Stop::Forward("no such requirement in the set"));
    }
    remove(change.db(), item).await?;
    let deleted = event("requirements.requirement.deleted", set, ids(item, set));
    Ok(change.done(Reply::nothing(), SILENT, Events::Send(vec![deleted])))
}

struct Doomed(Vec<String>);

impl Input for Doomed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let all = |value: &Value| {
            let sent = value.as_array().filter(|list| (1..=500).contains(&list.len()))?;
            sent.iter().map(id).collect::<Option<Vec<_>>>()
        };
        Ok(Self(fields.get("requirement_ids", all)?.required()?))
    }
}

async fn delete_many(ctx: Ctx, user: Principal, doomed: Doomed, mut change: Change) -> Result<Written, Stop> {
    let set = set_of(&ctx, &user, &mut change).await?;
    let (mut events, mut skipped) = (Vec::new(), 0);
    for item in &doomed.0 {
        let found: Option<i32> = sqlx::query_scalar(
            "SELECT 1 FROM oe_requirements_item WHERE id = $1 AND requirement_set_id = $2 FOR UPDATE",
        )
        .bind(item)
        .bind(set)
        .fetch_optional(change.db())
        .await?;
        if found.is_none() {
            skipped += 1;
            continue;
        }
        remove(change.db(), item).await?;
        events.push(event("requirements.requirement.deleted", set, ids(item, set)));
    }
    let reply = Reply::json(&json!({"deleted_count": events.len(), "skipped_count": skipped}))?;
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

struct Patch {
    texts: Vec<(&'static str, String)>,
    confidence: Option<Option<String>>,
    parent: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let long = usize::MAX;
        let columns: [(&'static str, usize, usize, &[&str]); 14] = [
            ("entity", 1, 255, &[]),
            ("attribute", 1, 255, &[]),
            ("constraint_type", 0, long, &CONSTRAINTS),
            ("constraint_value", 0, 500, &[]),
            ("unit", 0, 50, &[]),
            ("category", 0, 100, &[]),
            ("priority", 0, long, &PRIORITIES),
            ("source_ref", 0, 500, &[]),
            ("status", 0, long, &STATUSES),
            ("rationale", 0, long, &[]),
            ("originator", 0, 255, &[]),
            ("originator_role", 0, long, &ROLES),
            ("phase", 0, long, &PHASES),
            ("verification_method", 0, long, &METHODS),
        ];
        let mut texts = Vec::new();
        for (column, least, most, allowed) in columns {
            if let Some(value) = fields.get(column, stripped(least, most))?.sent() {
                let value = value.ok_or(Stop::Forward("a null where the column takes none"))?;
                let value = if allowed.is_empty() { value } else { word(value, allowed)? };
                texts.push((column, value));
            }
        }
        if let Some(value) = fields.get("notes", stripped(0, long))?.sent() {
            texts.push(("notes", value.ok_or(Stop::Forward("notes that are null"))?));
        }
        let metadata = fields.get("metadata", record)?.sent();
        Ok(Self {
            texts,
            confidence: fields.get("confidence", share)?.sent(),
            parent: fields.get("parent_requirement_id", id)?.sent(),
            metadata: metadata.map(|sent| sent.ok_or(Stop::Forward("metadata that is null"))).transpose()?,
        })
    }
}

async fn change_one(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_requirements_item");
    for (column, value) in patch.texts {
        update.put(column, value, "");
    }
    if let Some(confidence) = patch.confidence {
        update.put("confidence", confidence, "");
    }
    if let Some(parent) = patch.parent {
        update.put("parent_requirement_id", parent, "");
    }
    if let Some(sent) = patch.metadata {
        update.put("metadata", merged(&held.metadata, sent)?, "::text::json");
    }
    let events = if update.changes() {
        let updated = event("requirements.requirement.updated", &held.set, ids(held.id, &held.set));
        Events::Send(vec![updated])
    } else {
        Events::Silent("nothing was sent")
    };
    update.run(held.id, change.db()).await?;
    let reply = Reply::json(&shown(change.db(), held.id).await?)?;
    Ok(change.done(reply, SILENT, events))
}

/// The position has to stand in a bill of the requirement's project.
async fn own_position(db: &mut PgConnection, position: &str, project: &str) -> Result<(), Stop> {
    let found: Option<i32> = sqlx::query_scalar(
        "SELECT 1 FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = $1 AND b.project_id = $2",
    )
    .bind(position)
    .bind(project)
    .fetch_optional(db)
    .await?;
    found.map(drop).ok_or(Stop::Forward("no such position in the project"))
}

async fn link_position(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let position = ctx.id("position_id")?;
    let held = held(&ctx, &user, &mut change).await?;
    own_position(change.db(), position, &held.project).await?;
    sqlx::query(
        "UPDATE oe_requirements_item SET linked_position_id = $2, status = 'linked', updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(held.id)
    .bind(position)
    .execute(change.db())
    .await?;
    sqlx::query(
        "INSERT INTO oe_requirement_position_link (id, created_at, updated_at, requirement_id, position_id, \
         link_source, confirmed_by, notes) SELECT $1, t, t, $2, $3, 'manual', '', '' FROM clock_timestamp() t \
         ON CONFLICT (requirement_id, position_id) DO NOTHING",
    )
    .bind(new_id())
    .bind(held.id)
    .bind(position)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&shown(change.db(), held.id).await?)?;
    let mut data = ids(held.id, &held.set);
    data["link_type"] = "boq_position".into();
    data["linked_position_id"] = position.into();
    let updated = event("requirements.requirement.updated", &held.set, data);
    Ok(change.done(reply, SILENT, Events::Send(vec![updated])))
}

struct NewLink {
    position: String,
    source: String,
    notes: String,
}

impl Input for NewLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let source = fields.get("link_source", stripped(0, usize::MAX))?.or("manual".to_owned())?;
        Ok(Self {
            position: fields.get("position_id", id)?.required()?,
            source: word(source, &LINKS)?,
            notes: fields.get("notes", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

async fn attach(ctx: Ctx, user: Principal, new: NewLink, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    own_position(change.db(), &new.position, &held.project).await?;
    let confirmed = if new.source == "ai" { "" } else { user.id.as_str() };
    let made = sqlx::query(
        "INSERT INTO oe_requirement_position_link (id, created_at, updated_at, requirement_id, position_id, \
         link_source, confirmed_by, notes) SELECT $1, t, t, $2, $3, $4, $5, $6 FROM clock_timestamp() t \
         ON CONFLICT (requirement_id, position_id) DO NOTHING",
    )
    .bind(new_id())
    .bind(held.id)
    .bind(&new.position)
    .bind(&new.source)
    .bind(confirmed)
    .bind(&new.notes)
    .execute(change.db())
    .await?
    .rows_affected();
    let row: String = sqlx::query_scalar(concat!(
        "SELECT json_build_object('id', id, 'requirement_id', requirement_id, 'position_id', position_id, ",
        "'link_source', link_source, 'confirmed_by', confirmed_by, 'notes', notes, 'created_at', ",
        moment!("created_at"),
        ", 'updated_at', ",
        moment!("updated_at"),
        ")::text FROM oe_requirement_position_link WHERE requirement_id = $1 AND position_id = $2"
    ))
    .bind(held.id)
    .bind(&new.position)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&oe_core::json::record(&row)?)?.created();
    let events = if made == 0 {
        Events::Silent("the position was attached before")
    } else {
        let mut data = ids(held.id, &held.set);
        data["position_id"] = new.position.as_str().into();
        data["link_source"] = new.source.as_str().into();
        Events::Send(vec![event("requirements.requirement.linked_position", &held.set, data)])
    };
    Ok(change.done(reply, SILENT, events))
}

async fn detach(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let position = ctx.id("position_id")?;
    let held = held(&ctx, &user, &mut change).await?;
    let mut removed =
        sqlx::query("DELETE FROM oe_requirement_position_link WHERE requirement_id = $1 AND position_id = $2")
            .bind(held.id)
            .bind(position)
            .execute(change.db())
            .await?
            .rows_affected()
            > 0;
    if held.position.as_deref() == Some(position) {
        sqlx::query(
            "UPDATE oe_requirements_item SET linked_position_id = NULL, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(held.id)
        .execute(change.db())
        .await?;
        removed = true;
    }
    if !removed {
        return Err(Stop::Forward("the position is not linked"));
    }
    let updated = event("requirements.requirement.updated", &held.set, ids(held.id, &held.set));
    Ok(change.done(Reply::nothing(), SILENT, Events::Send(vec![updated])))
}

struct Elements {
    ids: Vec<String>,
    replace: bool,
}

/// The id as `str(uuid.UUID(sent))` writes it, `None` when Python drops it.
fn element(sent: &str) -> Result<Option<String>, Stop> {
    let bare = sent.replace("urn:", "").replace("uuid:", "");
    let hex = bare.trim_matches(['{', '}']).replace('-', "");
    if hex.chars().count() != 32 {
        return Ok(None);
    }
    if !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(Stop::Forward("an element id that Python may read otherwise"));
    }
    let hex = hex.to_ascii_lowercase();
    Ok(Some(format!("{}-{}-{}-{}-{}", &hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..])))
}

impl Input for Elements {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let texts = |value: &Value| {
            value.as_array()?.iter().map(|one| one.as_str().map(str::to_owned)).collect::<Option<Vec<_>>>()
        };
        let mut ids: Vec<String> = Vec::new();
        for sent in fields.get("bim_element_ids", texts)?.required()? {
            if let Some(one) = element(&sent)?
                && !ids.contains(&one)
            {
                ids.push(one);
            }
        }
        Ok(Self { ids, replace: fields.get("replace", flag)?.or(false)? })
    }
}

async fn link_elements(ctx: Ctx, user: Principal, sent: Elements, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    if held.set != ctx.id("set_id")? {
        return Err(Stop::Forward("a requirement of another set"));
    }
    let mut metadata = oe_core::json::record(&held.metadata)?;
    let mut all: Vec<String> = Vec::new();
    if !sent.replace {
        match metadata.get("bim_element_ids") {
            None | Some(Value::Null) => {}
            Some(Value::Array(before)) => {
                for one in before.iter().filter_map(Value::as_str) {
                    if !one.is_empty() && !all.iter().any(|kept| kept == one) {
                        all.push(one.to_owned());
                    }
                }
            }
            Some(_) => return Err(Stop::Forward("stored elements that are no list")),
        }
    }
    for one in sent.ids {
        if !all.contains(&one) {
            all.push(one);
        }
    }
    metadata.insert("bim_element_ids".to_owned(), json!(all));
    let mut update = Update::new("oe_requirements_item");
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.run(held.id, change.db()).await?;
    let reply = Reply::json(&shown(change.db(), held.id).await?)?;
    let mut data = ids(held.id, &held.set);
    data["bim_element_ids"] = json!(all);
    data["replace"] = sent.replace.into();
    let linked = event("requirements.requirement.linked_bim", &held.set, data);
    Ok(change.done(reply, SILENT, Events::Send(vec![linked])))
}
