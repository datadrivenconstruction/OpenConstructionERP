//! Writing the coordination log and the complaints of the neighbours, and what a link field can name.
//! An owner that Python checks stays with Python.

use std::{collections::HashMap, sync::Arc};

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State,
    Stop, Update, Written,
    body::{day, id, one_of, record, stripped},
    catalogues::{self, Named},
    json::dumps,
    new_id,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    NAME,
    plan::{Complaint, Coordination, Entry, complaint_rows},
    planned,
    reads::Merged,
};

const KIND: &str = "site_logistics";
const NAMED: Named = Named { module: "site_logistics", prefix: "site_logistics.errors" };
const BODIES: [&str; 6] = ["municipality", "utility", "police", "neighbours", "authority", "other"];
const LOG: &str = "/api/v1/site-logistics/projects/{project_id}/coordination";
const ISSUE: &str = "/api/v1/site-logistics/projects/{project_id}/neighbour-issues/{issue_id}";

pub(crate) fn declare(module: Module) -> Module {
    let write = Access::Project { rule: Rule::Shared, permission: Some("site_logistics.write") };
    let read = Access::Project { rule: Rule::Shared, permission: Some("site_logistics.read") };
    module
        .get(
            "plan_link_options",
            "/api/v1/site-logistics/projects/{project_id}/link-options/{kind}",
            read,
            State::On,
            link_options,
        )
        .write_body("plan_create_coordination", Method::POST, LOG, write, State::On, create_coordination)
        .write_body(
            "plan_update_coordination",
            Method::PATCH,
            "/api/v1/site-logistics/projects/{project_id}/coordination/{entry_id}",
            write,
            State::On,
            update_coordination,
        )
        .write_body("plan_update_complaint", Method::PATCH, ISSUE, write, State::On, update_complaint)
        .write_body(
            "plan_transition_complaint",
            Method::POST,
            "/api/v1/site-logistics/projects/{project_id}/neighbour-issues/{issue_id}/transition",
            write,
            State::On,
            transition_complaint,
        )
}

/// A null where the column or Python takes none.
pub(crate) fn some<T>(value: Option<T>) -> Result<T, Stop> {
    value.ok_or(Stop::Forward("a null Python refuses"))
}

/// A `date` as sent. Any other form is left to Python.
pub(crate) fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

pub(crate) fn audit(
    entity_type: &'static str,
    entity_id: &str,
    action: &'static str,
    metadata: Map<String, Value>,
) -> History {
    History::Rows(vec![Activity { entity_type, entity_id: entity_id.to_owned(), action, module: Some(NAME), metadata }])
}

fn done(change: Change, reply: Reply, history: History) -> Written {
    change.done(reply, history, Events::Silent("a plan record publishes no event"))
}

/// `_soft`: a link has to name a row of the same project.
pub(crate) async fn linked(
    ctx: &Ctx,
    change: &mut Change,
    find: &'static str,
    missing: &str,
    link: Option<&String>,
) -> Result<(), Stop> {
    let Some(link) = link else { return Ok(()) };
    let owner: Option<String> = sqlx::query_scalar(find).bind(link).fetch_optional(change.db()).await?;
    if owner.as_deref() == Some(ctx.project()?) {
        Ok(())
    } else {
        Err(planned(StatusCode::NOT_FOUND, missing, ctx.language))
    }
}

const CORRESPONDENCE: &str = "SELECT project_id FROM oe_correspondence_correspondence WHERE id = $1";
const TRANSPORT: &str = "SELECT project_id FROM oe_site_logistics_transport WHERE id = $1";
const DELIVERY: &str = "SELECT project_id FROM oe_site_logistics_delivery WHERE id = $1";

/// The fields of an entry. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct EntryFields {
    entry_date: Option<Option<String>>,
    body: Option<Option<String>>,
    topic: Option<Option<String>>,
    outcome: Option<Option<String>>,
    next_action_due: Option<Option<String>>,
    correspondence_id: Option<Option<String>>,
}

impl Input for EntryFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["entry_date", "body", "topic", "outcome", "next_action_due", "correspondence_id"])?;
        Ok(Self {
            entry_date: fields.get("entry_date", date)?.sent(),
            body: fields.get("body", one_of(&BODIES))?.sent(),
            topic: fields.get("topic", stripped(0, 255))?.sent(),
            outcome: fields.get("outcome", stripped(0, 10000))?.sent(),
            next_action_due: fields.get("next_action_due", date)?.sent(),
            correspondence_id: fields.get("correspondence_id", id)?.sent(),
        })
    }
}

async fn create_coordination(ctx: Ctx, _: Principal, fields: EntryFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    crate::values::start(&ctx, &mut change).await?;
    let entry_date = match fields.entry_date {
        None => crate::values::site_today(&mut change, project).await?,
        Some(sent) => some(sent)?,
    };
    let row = Coordination {
        id: Id(new_id()),
        entry_date,
        body: fields.body.map_or(Ok("municipality".to_owned()), some)?,
        topic: fields.topic.map_or(Ok(String::new()), some)?,
        outcome: fields.outcome.map_or(Ok(String::new()), some)?,
        next_action_due: fields.next_action_due.flatten(),
        correspondence_id: fields.correspondence_id.flatten().map(Id),
    };
    let link = row.correspondence_id.as_ref().map(|link| &link.0);
    linked(&ctx, &mut change, CORRESPONDENCE, "correspondence_not_found", link).await?;
    sqlx::query(
        "INSERT INTO oe_site_logistics_coordination (id, created_at, updated_at, project_id, entry_date, body, topic, \
         outcome, next_action_due, correspondence_id) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3::text::date, $4, $5, $6, $7::text::date, $8)",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(&row.entry_date)
    .bind(&row.body)
    .bind(&row.topic)
    .bind(&row.outcome)
    .bind(&row.next_action_due)
    .bind(link)
    .execute(change.db())
    .await?;
    let metadata = Map::from_iter([("body".to_owned(), json!(row.body))]);
    let history = audit("logistics_coordination", &row.id.0, "coordination_logged", metadata);
    let reply = Reply::json(&Entry::of(row, true))?.created();
    Ok(done(change, reply, history))
}

async fn update_coordination(ctx: Ctx, _: Principal, fields: EntryFields, mut change: Change) -> Result<Written, Stop> {
    let (project, entry) = (ctx.project()?, ctx.id("entry_id")?);
    let mut row: Coordination = sqlx::query_as(
        "SELECT id, entry_date::text AS entry_date, body, topic, outcome, next_action_due::text AS next_action_due, \
                correspondence_id \
           FROM oe_site_logistics_coordination WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(entry)
    .bind(project)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or_else(|| planned(StatusCode::NOT_FOUND, "entry_not_found", ctx.language))?;
    let link = fields.correspondence_id.as_ref().and_then(Option::as_ref);
    linked(&ctx, &mut change, CORRESPONDENCE, "correspondence_not_found", link).await?;
    let mut update = Update::new("oe_site_logistics_coordination");
    let mut changed = Map::new();
    if let Some(value) = fields.entry_date {
        let value = some(value)?;
        changed.insert("entry_date".to_owned(), json!(value));
        if value != row.entry_date {
            update.put("entry_date", value.clone(), "::text::date");
            row.entry_date = value;
        }
    }
    for (column, value, held) in [
        ("body", fields.body, &mut row.body),
        ("topic", fields.topic, &mut row.topic),
        ("outcome", fields.outcome, &mut row.outcome),
    ] {
        if let Some(value) = value {
            let value = some(value)?;
            changed.insert(column.to_owned(), json!(value));
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    if let Some(value) = fields.next_action_due {
        changed.insert("next_action_due".to_owned(), json!(value));
        if value != row.next_action_due {
            update.put("next_action_due", value.clone(), "::text::date");
            row.next_action_due = value;
        }
    }
    if let Some(value) = fields.correspondence_id {
        changed.insert("correspondence_id".to_owned(), json!(value));
        if value.as_ref() != row.correspondence_id.as_ref().map(|link| &link.0) {
            update.put("correspondence_id", value.clone(), "");
            row.correspondence_id = value.map(Id);
        }
    }
    update.run(entry, change.db()).await?;
    let history = audit("logistics_coordination", entry, "coordination_updated", changed);
    let reply = Reply::json(&Entry::of(row, true))?;
    Ok(done(change, reply, history))
}

/// The complaint of the path, locked until the change is done.
async fn complaint(ctx: &Ctx, change: &mut Change) -> Result<Complaint, Stop> {
    sqlx::query_as(complaint_rows!("WHERE id = $1 AND project_id = $2 FOR UPDATE"))
        .bind(ctx.id("issue_id")?)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| planned(StatusCode::NOT_FOUND, "complaint_not_found", ctx.language))
}

pub struct ComplaintFields {
    kind: Option<Option<String>>,
    reported_on: Option<Option<String>>,
    reporter: Option<Option<String>>,
    location: Option<Option<Record>>,
    description: Option<Option<String>>,
    transport_id: Option<Option<String>>,
    delivery_id: Option<Option<String>>,
    response: Option<Option<String>>,
    response_due: Option<Option<String>>,
    owner_user_id: Option<Option<String>>,
}

/// `pattern` of a catalogue code.
pub(crate) fn code(value: &Value) -> Option<String> {
    let text = stripped(1, 40)(value)?;
    let plain = text.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_');
    (plain && !text.starts_with('_')).then_some(text)
}

impl Input for ComplaintFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "kind",
            "reported_on",
            "reporter",
            "location",
            "description",
            "transport_id",
            "delivery_id",
            "response",
            "response_due",
            "owner_user_id",
        ])?;
        Ok(Self {
            kind: fields.get("kind", code)?.sent(),
            reported_on: fields.get("reported_on", date)?.sent(),
            reporter: fields.get("reporter", stripped(0, 255))?.sent(),
            location: fields.get("location", record)?.sent(),
            description: fields.get("description", stripped(0, 10000))?.sent(),
            transport_id: fields.get("transport_id", id)?.sent(),
            delivery_id: fields.get("delivery_id", id)?.sent(),
            response: fields.get("response", stripped(0, 10000))?.sent(),
            response_due: fields.get("response_due", date)?.sent(),
            owner_user_id: fields.get("owner_user_id", id)?.sent(),
        })
    }
}

/// The catalogue the plan of the project is pinned to, or the one a new plan would pin.
pub(crate) async fn catalogue(ctx: &Ctx) -> Result<Value, Stop> {
    let pin = match catalogues::pin(ctx, "oe_site_logistics_concept").await? {
        Some(pin) => pin,
        None => catalogues::default_pin(ctx, KIND).await?,
    };
    catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    let merged: Arc<HashMap<String, Merged>> = ctx.registry("tables/site_logistics_catalogues.json")?;
    let found = merged.get(&pin.catalogue_id).ok_or(Stop::Forward("a catalogue that was not exported"))?;
    let mut body = found.body.clone();
    body.insert("resolved_thresholds".to_owned(), Value::Object(found.resolved_thresholds.clone()));
    Ok(Value::Object(body))
}

/// `entry(group, code)` of the catalogue.
pub(crate) fn entry<'a>(body: &'a Value, group: &str, code: &str) -> Option<&'a Value> {
    body.get(group)?.as_array()?.iter().find(|entry| entry.get("code").and_then(Value::as_str) == Some(code))
}

/// `_need`: the code has to be one of the pinned catalogue.
pub(crate) fn needed<'a>(body: &'a Value, group: &str, code: &str) -> Result<&'a Value, Stop> {
    entry(body, group, code).ok_or(Stop::Forward("Python says that the catalogue has no such kind"))
}

async fn update_complaint(
    ctx: Ctx,
    user: Principal,
    fields: ComplaintFields,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = complaint(&ctx, &mut change).await?;
    if row.state == "closed" {
        return Err(planned(StatusCode::CONFLICT, "complaint_closed", ctx.language));
    }
    if let Some(kind) = &fields.kind {
        let kind = some(kind.as_deref())?;
        needed(&catalogue(&ctx).await?, "neighbour_issue_kinds", kind)?;
    }
    let link = fields.transport_id.as_ref().and_then(Option::as_ref);
    linked(&ctx, &mut change, TRANSPORT, "transport_not_found", link).await?;
    let link = fields.delivery_id.as_ref().and_then(Option::as_ref);
    linked(&ctx, &mut change, DELIVERY, "delivery_not_found", link).await?;
    if let Some(Some(owner)) = &fields.owner_user_id
        && *owner != user.id
    {
        return Err(Stop::Forward("whether somebody else may open the project"));
    }
    let mut update = Update::new("oe_site_logistics_neighbour_issue");
    let mut changed = Map::new();
    for (column, value, held) in [
        ("kind", fields.kind, &mut row.kind),
        ("reporter", fields.reporter, &mut row.reporter),
        ("description", fields.description, &mut row.description),
        ("response", fields.response, &mut row.response),
    ] {
        if let Some(value) = value {
            let value = some(value)?;
            changed.insert(column.to_owned(), json!(value));
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    if let Some(value) = fields.reported_on {
        let value = some(value)?;
        changed.insert("reported_on".to_owned(), json!(value));
        if value != row.reported_on {
            update.put("reported_on", value.clone(), "::text::date");
            row.reported_on = value;
        }
    }
    if let Some(value) = fields.response_due {
        changed.insert("response_due".to_owned(), json!(value));
        if value != row.response_due {
            update.put("response_due", value.clone(), "::text::date");
            row.response_due = value;
        }
    }
    for (column, value, held) in [
        ("transport_id", fields.transport_id, &mut row.transport_id),
        ("delivery_id", fields.delivery_id, &mut row.delivery_id),
        ("owner_user_id", fields.owner_user_id, &mut row.owner_user_id),
    ] {
        if let Some(value) = value {
            changed.insert(column.to_owned(), json!(value));
            if value.as_ref() != held.as_ref().map(|link| &link.0) {
                update.put(column, value.clone(), "");
                *held = value.map(Id);
            }
        }
    }
    if let Some(value) = fields.location {
        // Python writes a JSON `null` here, which is left to it.
        let value = Value::Object(some(value)?);
        changed.insert("location".to_owned(), value.clone());
        if row.location.as_ref().map(|held| &held.0) != Some(&value) {
            update.put("location", dumps(&value), "::text::json");
        }
        row.location = Some(Stored(value));
    }
    let id = row.id.0.clone();
    if update.changes() {
        update.run(&id, change.db()).await?;
        let sent = row.location.take();
        let location = changed.contains_key("location");
        row = complaint(&ctx, &mut change).await?;
        // The row is not read again by Python, so a sent object keeps its own order.
        if location {
            row.location = sent;
        }
    }
    row.allow(true);
    let history = audit("logistics_complaint", &id, "complaint_updated", changed);
    let reply = Reply::json(&row)?;
    Ok(done(change, reply, history))
}

pub struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target"])?;
        Ok(Self(fields.get("target", stripped(1, 30))?.required()?))
    }
}

async fn transition_complaint(ctx: Ctx, _: Principal, to: Target, mut change: Change) -> Result<Written, Stop> {
    let row = complaint(&ctx, &mut change).await?;
    let Target(target) = to;
    let allowed = matches!(
        (row.state.as_str(), target.as_str()),
        ("received", "acknowledged") | ("acknowledged", "action_taken" | "closed") | ("action_taken", "closed")
    );
    if !allowed {
        return Err(Stop::Forward("Python says that the state cannot be reached"));
    }
    if target != "acknowledged" && text::py_strip(&row.response).is_empty() {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "response_required", ctx.language));
    }
    let id = row.id.0.clone();
    sqlx::query(
        "UPDATE oe_site_logistics_neighbour_issue SET state = $2, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&id)
    .bind(&target)
    .execute(change.db())
    .await?;
    let mut after = complaint(&ctx, &mut change).await?;
    after.allow(true);
    let entry = oe_core::Entry {
        from: Some(row.state),
        to: Some(target),
        ..oe_core::Entry::of(Activity {
            entity_type: "logistics_complaint",
            entity_id: id,
            action: "complaint_transition",
            module: Some(NAME),
            metadata: Map::new(),
        })
    };
    let reply = Reply::json(&after)?;
    Ok(done(change, reply, History::Full(Box::new(entry))))
}

/// A row a link field can point at. `None` is a key the kind does not have.
#[derive(Serialize, FromRow)]
struct Choice {
    id: Id,
    label: String,
    detail: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    #[sqlx(skip)]
    start_date: Option<Option<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    #[sqlx(skip)]
    end_date: Option<Option<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    #[sqlx(skip)]
    takt_schedule_id: Option<Option<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    #[sqlx(skip)]
    delivery_date: Option<Option<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    #[sqlx(skip)]
    mime_type: Option<Option<String>>,
    #[serde(skip)]
    first: Option<String>,
    #[serde(skip)]
    second: Option<String>,
}

macro_rules! choices {
    ($label:literal, $detail:literal, $first:literal, $second:literal, $from:literal, $order:literal) => {
        concat!(
            "SELECT t.id, coalesce(",
            $label,
            ", '') AS label, coalesce(",
            $detail,
            ", '') AS detail, ",
            $first,
            " AS first, ",
            $second,
            " AS second FROM ",
            $from,
            " AND ($2::text IS NULL OR ",
            $label,
            " ILIKE $2 ESCAPE '\\') ORDER BY ",
            $order,
            " LIMIT $3"
        )
    };
}

const ACTIVITIES: &str = choices!(
    "t.name",
    "t.wbs_code",
    "t.start_date",
    "t.end_date",
    "oe_schedule_activity t JOIN oe_schedule_schedule s ON s.id = t.schedule_id WHERE s.project_id = $1",
    "t.sort_order, t.name"
);
const TAKTS: &str = choices!(
    "t.name",
    "m.name",
    "NULL::text",
    "NULL::text",
    "oe_schedule_advanced_takt_schedule t JOIN oe_schedule_advanced_master_schedule m \
     ON m.id = t.master_schedule_id WHERE m.project_id = $1",
    "t.name"
);
const LOCATIONS: &str = choices!(
    "t.name",
    "k.name",
    "k.id",
    "NULL::text",
    "oe_schedule_advanced_takt_location t JOIN oe_schedule_advanced_takt_schedule k ON k.id = t.takt_schedule_id \
     JOIN oe_schedule_advanced_master_schedule m ON m.id = k.master_schedule_id WHERE m.project_id = $1",
    "k.name, t.sequence_order"
);
const ORDERS: &str = choices!(
    "t.po_number",
    "t.status",
    "t.delivery_date",
    "NULL::text",
    "oe_procurement_po t WHERE t.project_id = $1",
    "t.po_number"
);
const DOCUMENTS: &str = choices!(
    "t.name",
    "t.drawing_number",
    "t.mime_type",
    "NULL::text",
    "oe_documents_document t WHERE t.project_id = $1",
    "t.name"
);

async fn link_options(ctx: Ctx, _: Principal) -> Outcome {
    let kind = ctx.word("kind")?;
    let sql = match kind {
        "activity" => ACTIVITIES,
        "takt_schedule" => TAKTS,
        "takt_location" => LOCATIONS,
        "purchase_order" => ORDERS,
        "document" => DOCUMENTS,
        _ => return Err(Stop::Forward("Python says that there is no such kind of link")),
    };
    let search = ctx.query("search");
    if search.is_some_and(|search| search.chars().count() > 120) {
        return Err(Stop::Forward("a search too long"));
    }
    let needle = search
        .map(text::py_strip)
        .filter(|search| !search.is_empty())
        .map(|search| format!("%{}%", search.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_")));
    let limit = match ctx.query("limit") {
        None => 200,
        Some(sent) => sent
            .parse::<i64>()
            .ok()
            .filter(|limit| (1..=500).contains(limit) && limit.to_string() == sent)
            .ok_or(Stop::Forward("a limit Python reads"))?,
    };
    let mut items: Vec<Choice> =
        sqlx::query_as(sql).bind(ctx.project()?).bind(needle).bind(limit).fetch_all(&ctx.pool).await.map_err(failed)?;
    for item in &mut items {
        let (first, second) = (item.first.take(), item.second.take());
        match kind {
            "activity" => (item.start_date, item.end_date) = (Some(first), Some(second)),
            "takt_location" => item.takt_schedule_id = Some(first),
            "purchase_order" => item.delivery_date = Some(first),
            "document" => item.mime_type = Some(first),
            _ => {}
        }
    }
    #[derive(Serialize)]
    struct Choices {
        items: Vec<Choice>,
        total: usize,
    }
    let total = items.len();
    Reply::json(&Choices { items, total })
}
