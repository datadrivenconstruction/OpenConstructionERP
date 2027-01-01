//! Raising, changing, moving and deleting punch items. Every refusal is left to Python to word, and
//! so is an item that is placed on a document or in a location.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop,
    Update, Written,
    body::{day, id, record, stripped, whole},
    json::{dumps, merged},
    new_id, projects,
    stored::{Stored, failed},
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{Item, ONE, finished};

const PRIORITIES: [&str; 4] = ["low", "medium", "high", "critical"];
const CATEGORIES: [&str; 11] = [
    "structural",
    "mechanical",
    "electrical",
    "architectural",
    "fire_safety",
    "plumbing",
    "finishing",
    "hvac",
    "exterior",
    "landscaping",
    "general",
];
const ASSETS: [&str; 3] = ["bim_element", "plant", "tag"];
const TARGETS: [&str; 7] = ["open", "assigned", "in_progress", "resolved", "verified", "closed", "reopened"];

const ONE_ITEM: &str = "/api/v1/punchlist/items/{item_id}";

/// The moment as `datetime.now(UTC).isoformat()` writes it.
const NOW: &str = "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')";

fn of_row(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the item" }
}

pub fn routes(module: Module) -> Module {
    let create_in = Access::ProjectInBody { permission: Some("punchlist.create"), rule: Rule::Shared };
    module
        .write_body("create_item", Method::POST, "/api/v1/punchlist/items/", create_in, State::On, create)
        .write_body("create_item_root_alias", Method::POST, "/api/v1/punchlist/", create_in, State::On, create)
        .write_body("update_item", Method::PATCH, ONE_ITEM, of_row("punchlist.update"), State::On, change_item)
        .write("delete_item", Method::DELETE, ONE_ITEM, of_row("punchlist.delete"), State::On, delete_item)
        .write_body(
            "transition_status",
            Method::POST,
            "/api/v1/punchlist/items/{item_id}/transition/",
            of_row("punchlist.update"),
            State::On,
            transition,
        )
        .write_body(
            "bulk_close",
            Method::POST,
            "/api/v1/punchlist/bulk-close/",
            Access::ProjectInBody { permission: Some("punchlist.update"), rule: Rule::Shared },
            State::On,
            bulk_close,
        )
}

fn event(name: &'static str, item: &str, data: Value) -> Event {
    Event { name, source_module: "oe_punchlist", object: format!("punch_item:{item}"), data }
}

fn status_changed(item: &str, project: &str, from: &str, to: &str, user: &str) -> Value {
    json!({"item_id": item, "project_id": project, "from_status": from, "to_status": to, "user_id": user})
}

/// A text of a column, sent as one of `allowed`.
fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, usize::MAX)(value).filter(|text| allowed.contains(&text.as_str()))
}

fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

fn place(least: f64, most: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|number| (least..=most).contains(number))
}

/// The stored text of a plain amount of at most four places, without trailing zeros.
fn cost(value: &Value) -> Option<String> {
    let text = stripped(1, 40)(value)?;
    let (whole, part) = text.split_once('.').unwrap_or((&text, "0"));
    let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    if !digits(whole) || !digits(part) || part.len() > 4 || whole.len() > 15 {
        return None;
    }
    let whole = whole.trim_start_matches('0');
    let part = part.trim_end_matches('0');
    let whole = if whole.is_empty() { "0" } else { whole };
    Some(if part.is_empty() { whole.to_owned() } else { format!("{whole}.{part}") })
}

fn currency(value: &Value) -> Option<String> {
    let code = stripped(3, 3)(value)?;
    code.bytes().all(|b| b.is_ascii_alphabetic()).then(|| code.to_ascii_uppercase())
}

struct NewItem {
    project: String,
    contract: Option<String>,
    title: String,
    description: String,
    page: Option<i64>,
    x: Option<f64>,
    y: Option<f64>,
    priority: String,
    assigned: Option<String>,
    due: Option<String>,
    category: Option<String>,
    trade: Option<String>,
    area: Option<String>,
    asset_kind: Option<String>,
    asset_ref: Option<String>,
    asset_label: Option<String>,
    lat: Option<f64>,
    lon: Option<f64>,
    cost: Option<String>,
    currency: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // What these lead to is not here: the version of a document, the location a point is in, the
        // record of an offline operation.
        for name in ["client_op_id", "document_id", "file_version_id", "location_id"] {
            if fields.get(name, |_| None::<()>)?.optional().is_some() {
                return Err(Stop::Forward("an item that Python places"));
            }
        }
        let text = |name, most| Ok::<_, Stop>(fields.get(name, stripped(0, most))?.optional());
        let priority = fields.get("priority", word(&PRIORITIES))?.or("medium".to_owned())?;
        let currency = match fields.get("rework_cost_currency", currency)?.sent() {
            None => None,
            Some(code) => Some(code.ok_or(Stop::Forward("a currency that is null"))?),
        };
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            contract: fields.get("contract_id", id)?.optional(),
            title: fields.get("title", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 5000))?.or(String::new())?,
            page: fields.get("page", whole(1, i64::from(i32::MAX)))?.optional(),
            x: fields.get("location_x", place(0.0, 1.0))?.optional(),
            y: fields.get("location_y", place(0.0, 1.0))?.optional(),
            priority,
            assigned: text("assigned_to", 36)?,
            due: fields.get("due_date", date)?.optional(),
            category: fields.get("category", word(&CATEGORIES))?.optional(),
            trade: text("trade", 100)?,
            area: text("area", 255)?,
            asset_kind: fields.get("asset_kind", word(&ASSETS))?.optional(),
            asset_ref: text("asset_ref", 100)?,
            asset_label: text("asset_label", 255)?,
            lat: fields.get("geo_lat", place(-90.0, 90.0))?.optional(),
            lon: fields.get("geo_lon", place(-180.0, 180.0))?.optional(),
            cost: fields.get("rework_cost", cost)?.optional(),
            currency,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn contract_of(db: &mut PgConnection, contract: &str, project: &str) -> Result<(), Stop> {
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_contracts_contract WHERE id = $1 AND project_id = $2")
            .bind(contract)
            .bind(project)
            .fetch_optional(db)
            .await?;
    found.map(drop).ok_or(Stop::Forward("no such contract in the project"))
}

/// The item as the transaction sees it, with the names of its people.
async fn shown(ctx: &Ctx, db: &mut PgConnection, item: &str) -> Result<Item, Stop> {
    let row: Item = sqlx::query_as(ONE).bind(item).fetch_one(db).await.map_err(failed)?;
    finished(ctx, vec![row]).await?.pop().ok_or(Stop::Forward("no such item"))
}

async fn create(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    if let Some(contract) = &new.contract {
        contract_of(change.db(), contract, &new.project).await?;
    }
    let currency = match new.currency {
        Some(code) => code,
        None => {
            let stored: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
                .bind(&new.project)
                .fetch_optional(change.db())
                .await?
                .flatten();
            let code = stored.unwrap_or_default().trim().to_uppercase();
            if !code.is_ascii() {
                return Err(Stop::Forward("a currency Python may read otherwise"));
            }
            let usable = code.len() == 3 && code.bytes().all(|b| b.is_ascii_alphabetic());
            if usable { code } else { "USD".to_owned() }
        }
    };
    let asset = new.asset_ref.filter(|text| !text.is_empty());
    let item = new_id();
    sqlx::query(
        "INSERT INTO oe_punchlist_item (id, created_at, updated_at, project_id, contract_id, title, description, \
         page, location_x, location_y, priority, status, assigned_to, due_date, category, trade, area, asset_kind, \
         asset_ref, asset_label, geo_lat, geo_lon, rework_cost, rework_cost_currency, created_by, metadata, photos, \
         reopen_history, version) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, 'open', $10, \
         ($11::text || ' 00:00:00+00')::timestamptz, $12, $13, $14, $15, $16, $17, $18, $19, $20, $21, $22, \
         $23::text::json, '[]'::json, '[]'::json, 1 FROM clock_timestamp() t",
    )
    .bind(&item)
    .bind(&new.project)
    .bind(&new.contract)
    .bind(&new.title)
    .bind(&new.description)
    .bind(new.page.and_then(|page| i32::try_from(page).ok()))
    .bind(new.x)
    .bind(new.y)
    .bind(&new.priority)
    .bind(&new.assigned)
    .bind(&new.due)
    .bind(&new.category)
    .bind(&new.trade)
    .bind(new.area.filter(|text| !text.is_empty()))
    .bind(asset.as_ref().and(new.asset_kind))
    .bind(&asset)
    .bind(asset.as_ref().and(new.asset_label))
    .bind(new.lat)
    .bind(new.lon)
    .bind(&new.cost)
    .bind(&currency)
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let mut answer = shown(&ctx, change.db(), &item).await?;
    // Python does not read the row again, so the metadata keeps the order it was sent in.
    answer.metadata = Stored::sent(Value::Object(new.metadata))?;
    let reply = Reply::json(&answer)?.created();
    let data = json!({
        "item_id": item, "project_id": new.project, "priority": new.priority, "status": "open",
        "assigned_to": new.assigned, "created_by": user.id, "title": new.title,
    });
    let created = event("punchlist.item.created", &item, data);
    let history = History::Silent("Python keeps none");
    Ok(change.done(reply, history, Events::Send(vec![created])))
}

/// The item of the path, locked.
struct Held<'c> {
    id: &'c str,
    project: String,
    status: String,
    priority: String,
    metadata: String,
    history: String,
}

async fn held<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<Held<'c>, Stop> {
    let item = ctx.id("item_id")?;
    let row: Option<(String, String, String, String, String)> = sqlx::query_as(
        "SELECT project_id::text, status, priority, COALESCE(metadata::text, 'null'), \
         COALESCE(NULLIF(reopen_history::text, 'null'), '[]') FROM oe_punchlist_item WHERE id = $1 FOR UPDATE",
    )
    .bind(item)
    .fetch_optional(change.db())
    .await?;
    let (project, status, priority, metadata, history) = row.ok_or(Stop::Forward("no such item"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(Held { id: item, project, status, priority, metadata, history })
}

enum Sent {
    Text(Option<String>),
    Whole(Option<i32>),
    Number(Option<f64>),
}

struct Patch {
    version: Option<i64>,
    /// In the order of the model, which the event repeats.
    columns: Vec<(&'static str, Sent)>,
    metadata: Option<Map<String, Value>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut columns: Vec<(&'static str, Sent)> = Vec::new();
        macro_rules! take {
            ($name:literal, $read:expr, $kind:ident) => {
                if let Some(value) = fields.get($name, $read)?.sent() {
                    columns.push(($name, Sent::$kind(value)));
                }
            };
        }
        take!("contract_id", id, Text);
        take!("title", stripped(1, 255), Text);
        take!("description", stripped(0, 5000), Text);
        take!("document_id", stripped(0, 36), Text);
        take!("file_version_id", id, Text);
        take!("page", |value| whole(1, i64::from(i32::MAX))(value).and_then(|page| i32::try_from(page).ok()), Whole);
        take!("location_x", place(0.0, 1.0), Number);
        take!("location_y", place(0.0, 1.0), Number);
        take!("priority", word(&PRIORITIES), Text);
        take!("assigned_to", stripped(0, 36), Text);
        take!("due_date", date, Text);
        take!("category", word(&CATEGORIES), Text);
        take!("trade", stripped(0, 100), Text);
        take!("area", stripped(0, 255), Text);
        take!("asset_kind", word(&ASSETS), Text);
        take!("asset_ref", stripped(0, 100), Text);
        take!("asset_label", stripped(0, 255), Text);
        take!("resolution_notes", stripped(0, 5000), Text);
        take!("geo_lat", place(-90.0, 90.0), Number);
        take!("geo_lon", place(-180.0, 180.0), Number);
        take!("rework_cost", cost, Text);
        take!("rework_cost_currency", currency, Text);
        if fields.get("location_id", |_| None::<()>)?.optional().is_some() {
            return Err(Stop::Forward("a location Python checks"));
        }
        if fields.get("location_id", |_| None::<()>)?.sent().is_some() {
            columns.push(("location_id", Sent::Text(None)));
        }
        let required = ["title", "description", "priority", "rework_cost_currency"];
        if columns.iter().any(|(name, value)| required.contains(name) && matches!(value, Sent::Text(None))) {
            return Err(Stop::Forward("a null where the column takes none"));
        }
        let metadata = fields.get("metadata", record)?.sent();
        Ok(Self {
            version: fields.get("version", whole(1, i64::MAX))?.optional(),
            columns,
            metadata: metadata.map(|sent| sent.ok_or(Stop::Forward("metadata that is null"))).transpose()?,
        })
    }
}

/// `bump` of the router, together with the columns of the change.
async fn store(db: &mut PgConnection, item: &str, mut update: Update) -> Result<(), Stop> {
    let version: i32 =
        sqlx::query_scalar("SELECT COALESCE(NULLIF(version, 0), 1) + 1 FROM oe_punchlist_item WHERE id = $1")
            .bind(item)
            .fetch_one(&mut *db)
            .await?;
    update.put("version", version, "");
    update.run(item, db).await?;
    Ok(())
}

async fn change_item(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    if let Some(expected) = patch.version {
        let version: i32 =
            sqlx::query_scalar("SELECT COALESCE(NULLIF(version, 0), 1) FROM oe_punchlist_item WHERE id = $1")
                .bind(held.id)
                .fetch_one(change.db())
                .await?;
        if expected != i64::from(version) {
            return Err(Stop::Forward("another version"));
        }
    }
    let mut columns = patch.columns;
    let empty = |text: &Option<String>| text.as_ref().is_none_or(String::is_empty);
    let mut unlinked = false;
    for (name, value) in &mut columns {
        if let Sent::Text(text) = value
            && matches!(*name, "area" | "asset_ref")
            && empty(text)
        {
            *text = None;
            unlinked |= *name == "asset_ref";
        }
    }
    let mut names: Vec<&str> = columns.iter().map(|(name, _)| *name).collect();
    if patch.metadata.is_some() {
        names.push("metadata_");
    }
    if unlinked {
        for name in ["asset_kind", "asset_label"] {
            columns.retain(|(known, _)| *known != name);
            columns.push((name, Sent::Text(None)));
            if !names.contains(&name) {
                names.push(name);
            }
        }
    }
    if let Some((_, Sent::Text(Some(contract)))) = columns.iter().find(|(name, _)| *name == "contract_id") {
        contract_of(change.db(), contract, &held.project).await?;
    }
    let mut update = Update::new("oe_punchlist_item");
    for (name, value) in columns {
        match value {
            Sent::Text(Some(text)) if name == "due_date" => {
                update.put(name, format!("{text} 00:00:00+00"), "::text::timestamptz");
            }
            Sent::Text(None) if name == "due_date" => update.put(name, None::<String>, "::text::timestamptz"),
            Sent::Text(text) => update.put(name, text, ""),
            Sent::Whole(number) => update.put(name, number, ""),
            Sent::Number(number) => update.put(name, number, ""),
        }
    }
    if let Some(sent) = patch.metadata {
        update.put("metadata", merged(&held.metadata, sent)?, "::text::json");
    }
    store(change.db(), held.id, update).await?;
    let answer = shown(&ctx, change.db(), held.id).await?;
    let events = if names.is_empty() {
        Events::Silent("nothing was sent")
    } else {
        let data = json!({
            "item_id": held.id, "project_id": held.project, "updated_fields": names,
            "assigned_to": answer.assigned_to, "title": answer.title,
        });
        Events::Send(vec![event("punchlist.item.updated", held.id, data)])
    };
    let reply = Reply::json(&answer)?;
    Ok(change.done(reply, History::Silent("Python keeps none"), events))
}

async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_punchlist_item WHERE id = $1").bind(held.id).execute(change.db()).await?;
    let data = json!({"item_id": held.id, "project_id": held.project});
    let deleted = event("punchlist.item.deleted", held.id, data);
    Ok(change.done(Reply::nothing(), History::Silent("Python keeps none"), Events::Send(vec![deleted])))
}

struct Move {
    to: String,
    notes: Option<String>,
}

impl Input for Move {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            to: fields.get("new_status", word(&TARGETS))?.required()?,
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
        })
    }
}

/// `VALID_TRANSITIONS` of the service. Going back to open is always allowed.
fn allowed(from: &str, to: &str) -> bool {
    match from {
        "open" => matches!(to, "assigned" | "in_progress"),
        "assigned" => to == "in_progress",
        "in_progress" => matches!(to, "resolved" | "verified" | "assigned"),
        "resolved" => to == "verified",
        "verified" => to == "closed",
        _ => false,
    }
}

async fn open_critical(db: &mut PgConnection, project: &str, item: &str) -> Result<i64, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT count(*) FROM oe_punchlist_item WHERE project_id = $1 AND priority = 'critical' \
         AND status NOT IN ('verified', 'closed') AND id <> $2",
    )
    .bind(project)
    .bind(item)
    .fetch_one(db)
    .await?)
}

async fn transition(ctx: Ctx, user: Principal, sent: Move, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change).await?;
    if matches!(sent.to.as_str(), "verified" | "closed") && !ctx.holds(&user, "punchlist.verify")? {
        return Err(Stop::Forward("no right to verify"));
    }
    let to = if sent.to == "reopened" { "open" } else { sent.to.as_str() };
    let from = held.status.as_str();
    let reopen = to == "open";
    let notes = sent.notes.as_deref().filter(|notes| !notes.is_empty());
    if reopen && matches!(from, "resolved" | "verified" | "closed") && notes.is_none() {
        return Err(Stop::Forward("a reopening without a reason"));
    }
    if !reopen && !allowed(from, to) {
        return Err(Stop::Forward("a step the item cannot take"));
    }
    let now: String = sqlx::query_scalar(NOW).fetch_one(change.db()).await?;
    let mut update = Update::new("oe_punchlist_item");
    update.put("status", to.to_owned(), "");
    if let Some(notes) = notes {
        update.put("resolution_notes", notes.to_owned(), "");
    }
    if matches!(to, "assigned" | "resolved") {
        let mut metadata = oe_core::json::record(&held.metadata)?;
        let (key, value) =
            if to == "assigned" { ("assigned_at", now.clone()) } else { ("resolved_by", user.id.clone()) };
        metadata.insert(key.to_owned(), value.into());
        update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    }
    if to == "resolved" {
        update.put("resolved_at", now.clone(), "::text::timestamptz");
    }
    if to == "verified" {
        // Allowed under either policy of the server only when somebody else has resolved it.
        let metadata = oe_core::json::record(&held.metadata)?;
        if from != "resolved" || metadata.get("resolved_by").and_then(Value::as_str) == Some(user.id.as_str()) {
            return Err(Stop::Forward("a verification that the policy of Python decides"));
        }
        update.put("verified_at", now.clone(), "::text::timestamptz");
        update.put("verified_by", user.id.clone(), "");
    }
    if to == "closed" && held.priority == "critical" && open_critical(change.db(), &held.project, held.id).await? > 0 {
        return Err(Stop::Forward("other critical items are open"));
    }
    if matches!(from, "closed" | "verified") && matches!(to, "open" | "in_progress") {
        let mut history = oe_core::json::list(&held.history)?;
        let mut entry = json!({"reopened_at": now, "reopened_by": user.id, "previous_status": from});
        if let Some(notes) = notes {
            entry["reason"] = notes.into();
        }
        history.push(entry);
        update.put("reopen_history", dumps(&Value::Array(history)), "::text::json");
    }
    store(change.db(), held.id, update).await?;
    let answer = shown(&ctx, change.db(), held.id).await?;
    let mut metadata = Map::new();
    if reopen {
        metadata.insert("reopened".to_owned(), true.into());
    } else {
        metadata.insert("priority".to_owned(), held.priority.clone().into());
    }
    let row = Activity {
        entity_type: "punch_item",
        entity_id: held.id.to_owned(),
        action: "status_changed",
        module: Some("punchlist"),
        metadata,
    };
    let mut history = History::Moved { row, from: from.to_owned(), to: to.to_owned() };
    if let Some(notes) = sent.notes.clone() {
        history = history.because(notes);
    }
    let history = history
        .under("project", held.project.clone())
        .between(Some(json!({"status": from})), Some(json!({"status": to})));
    let data = status_changed(held.id, &held.project, from, to, &user.id);
    let moved = event("punchlist.item.status_changed", held.id, data);
    let reply = Reply::json(&answer)?;
    Ok(change.done(reply, history, Events::Send(vec![moved])))
}

struct Closing {
    project: String,
    ids: Vec<String>,
    comment: Option<String>,
}

impl Input for Closing {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let all = |value: &Value| {
            let sent = value.as_array().filter(|list| (1..=500).contains(&list.len()))?;
            sent.iter().map(id).collect::<Option<Vec<_>>>()
        };
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            ids: fields.get("ids", all)?.required()?,
            comment: fields.get("comment", stripped(0, 2000))?.optional(),
        })
    }
}

async fn bulk_close(ctx: Ctx, user: Principal, sent: Closing, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &sent.project, &user, Rule::Shared).await?;
    if !ctx.holds(&user, "punchlist.verify")? {
        return Err(Stop::Forward("no right to verify"));
    }
    let comment = sent.comment.filter(|comment| !comment.is_empty());
    let (mut closed, mut skipped) = (0, 0);
    let (mut errors, mut events) = (Vec::new(), Vec::new());
    for item in &sent.ids {
        let row: Option<(String, String, String)> =
            sqlx::query_as("SELECT project_id::text, status, priority FROM oe_punchlist_item WHERE id = $1 FOR UPDATE")
                .bind(item)
                .fetch_optional(change.db())
                .await?;
        let refused = match row {
            None => "not_found".to_owned(),
            Some((project, _, _)) if project != sent.project => "project_mismatch".to_owned(),
            Some((_, status, _)) if status == "closed" => {
                skipped += 1;
                continue;
            }
            Some((_, status, _)) if status != "verified" => "not_verified".to_owned(),
            Some((_, status, priority)) => {
                let open =
                    if priority == "critical" { open_critical(change.db(), &sent.project, item).await? } else { 0 };
                if open == 0 {
                    let mut update = Update::new("oe_punchlist_item");
                    update.put("status", "closed".to_owned(), "");
                    if let Some(comment) = &comment {
                        update.put("resolution_notes", comment.clone(), "");
                    }
                    update.run(item, change.db()).await?;
                    closed += 1;
                    let mut data = status_changed(item, &sent.project, &status, "closed", &user.id);
                    data["bulk"] = true.into();
                    events.push(event("punchlist.item.status_changed", item, data));
                    continue;
                }
                format!("critical_blocked:{open}_other_open")
            }
        };
        errors.push(json!({"id": item, "error": refused}));
    }
    let reply = Reply::json(&json!({"closed": closed, "skipped": skipped, "errors": errors}))?;
    Ok(change.done(reply, History::Silent("Python keeps none"), Events::Send(events)))
}
