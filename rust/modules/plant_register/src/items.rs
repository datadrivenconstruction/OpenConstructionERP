//! An item is registered, changed, moved on, given its route and handed over. A person named as its
//! owner has to see the project, and a service contract creates an asset of another module: both are
//! left to Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply,
    Rule, State, Stop, Written,
    body::{day, flag, id, list, one_of, record, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::{Record, failed},
};
use serde_json::{Map, Value, json};

use crate::{
    catalogue_of,
    views::{self, Cat, ItemRow, View, item_select},
    write::{conflict, editor, invalid, lists, message, missing, quantity, refuse},
};

const VENDOR_BOUND: [&str; 4] = ["standardisation", "existing_estate", "warranty", "sole_source"];
const SPECIFICATION: [&str; 5] =
    ["component_class_code", "performance", "redundancy_scheme", "vendor_policy", "vendor_id"];
const CLASSIFICATION: [&str; 4] =
    ["critical_override", "critical_reason", "long_lead_override", "long_lead_override_reason"];

/// The texts of an item, with the least and the most characters each takes.
const TEXTS: [(&str, usize, usize); 13] = [
    ("title", 1, 255),
    ("description", 0, 10_000),
    ("component_class_code", 0, 64),
    ("unit", 0, 20),
    ("tag", 0, 64),
    ("space_ref", 0, 255),
    ("redundancy_scheme", 0, 16),
    ("vendor_bound_reason", 0, 40),
    ("critical_reason", 0, 4000),
    ("maintenance_strategy", 0, 40),
    ("no_strategic_spare_reason", 0, 4000),
    ("long_lead_override_reason", 0, 4000),
    ("vendor_policy", 0, 20),
];
const IDS: [&str; 8] = [
    "wbs_id",
    "boq_position_id",
    "cx_system_id",
    "vendor_id",
    "need_activity_id",
    "purchase_order_id",
    "submittal_id",
    "owner_user_id",
];
const OTHERS: [&str; 8] = [
    "critical_override",
    "long_lead_override",
    "need_date_fixed",
    "quantity",
    "bim_element_ids",
    "performance",
    "maintainability",
    "order_buffers",
];

/// Only what was sent, as it is stored.
struct Sent(Record);

fn nullable<T: Into<Value>>(field: Option<Option<T>>) -> Option<Value> {
    field.map(|value| value.map_or(Value::Null, Into::into))
}

fn never_null<T: Into<Value>>(field: Option<Option<T>>) -> Result<Option<Value>, Stop> {
    match field {
        Some(None) => Err(Stop::Forward("a null the schema refuses")),
        field => Ok(field.flatten().map(Into::into)),
    }
}

fn performance(value: &Value) -> Option<Value> {
    let row = Fields::of(value)?;
    row.only_known(&["key", "value", "unit"]).ok()?;
    let key = row.get("key", stripped(1, 120)).ok()?.required().ok()?;
    let told = row.get("value", stripped(0, 255)).ok()?.or(String::new()).ok()?;
    let unit = row.get("unit", stripped(0, 40)).ok()?.or(String::new()).ok()?;
    Some(json!({"key": key, "value": told, "unit": unit}))
}

fn buffers(value: &Value) -> Option<Value> {
    const NAMES: [&str; 4] = ["transport_days", "install_lead_days", "approval_buffer_days", "drawing_review_days"];
    let fits = |(name, days): (&String, &Value)| {
        NAMES.contains(&name.as_str()) && days.as_i64().is_some_and(|days| (0..=365).contains(&days))
    };
    value.as_object().filter(|map| map.iter().all(fits)).map(|_| value.clone())
}

fn sent_fields(body: &Fields) -> Result<Record, Stop> {
    let mut out = Record::new();
    let mut keep = |name: &str, value: Option<Value>| {
        if let Some(value) = value {
            out.insert(name.to_owned(), value);
        }
    };
    for (name, least, most) in TEXTS {
        keep(name, never_null(body.get(name, stripped(least, most))?.sent())?);
    }
    for name in IDS {
        keep(name, nullable(body.get(name, id)?.sent()));
    }
    for name in ["critical_override", "long_lead_override"] {
        keep(name, nullable(body.get(name, flag)?.sent()));
    }
    let on_day = |value: &Value| day(value).and_then(|_| value.as_str().map(str::to_owned));
    keep("need_date_fixed", nullable(body.get("need_date_fixed", on_day)?.sent()));
    // `Decimal` with 18 digits, three of them behind the point. No float; zero and less are refused later.
    let decimal = |value: &Value| {
        let text = match value {
            Value::String(text) => text.clone(),
            Value::Number(number) if !number.is_f64() => number.to_string(),
            _ => return None,
        };
        let positive = quantity(&Value::String(text.clone())).is_some();
        let zero_or_less = Num::read(&text).ok().flatten().is_some_and(|number| !number.is_positive());
        (positive || (zero_or_less && !text.contains('.'))).then_some(text)
    };
    keep("quantity", never_null(body.get("quantity", decimal)?.sent())?);
    let elements = list(0, 500, stripped(0, usize::MAX));
    keep("bim_element_ids", never_null(body.get("bim_element_ids", elements)?.sent())?.map(Value::from));
    keep("performance", never_null(body.get("performance", list(0, 100, performance))?.sent())?.map(Value::from));
    keep("maintainability", never_null(body.get("maintainability", record)?.sent())?.map(Value::from));
    keep("order_buffers", never_null(body.get("order_buffers", buffers)?.sent())?);
    if out.get("vendor_policy").is_some_and(|policy| policy != "neutral" && policy != "bound") {
        return Err(Stop::Forward("a vendor policy the schema refuses"));
    }
    Ok(out)
}

fn names(more: &[&'static str]) -> Vec<&'static str> {
    TEXTS.iter().map(|(name, _, _)| *name).chain(IDS).chain(OTHERS).chain(more.iter().copied()).collect()
}

struct NewItem(Sent);

impl Input for NewItem {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&names(&["code"]))?;
        let mut sent = sent_fields(body)?;
        let code = body.get("code", stripped(1, 64))?.required()?;
        let plain =
            |(at, c): (usize, char)| c.is_ascii_alphanumeric() || (at > 0 && matches!(c, '_' | '.' | '-' | '/'));
        let title = sent.contains_key("title");
        if !code.chars().enumerate().all(plain) || !title || !sent.contains_key("component_class_code") {
            return Err(Stop::Forward("a body the schema refuses"));
        }
        sent.insert("code".to_owned(), code.into());
        Ok(Self(Sent(sent)))
    }
}

struct Changes(Sent);

impl Input for Changes {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&names(&[]))?;
        Ok(Self(Sent(sent_fields(body)?)))
    }
}

/// A rule that blocks, which the answer also lists.
pub(crate) fn blocked<T>(ctx: &Ctx, rules: &[String]) -> Result<T, Stop> {
    let code = views::blocked_code(rules);
    let key = format!("plant.errors.{code}");
    let mut violations = views::violations(rules);
    for violation in &mut violations {
        let said = |name: &str| violation.get(name).and_then(Value::as_str).map(str::to_owned);
        let text = said("message_key").map(|key| message(ctx, &key)).transpose()?;
        let reason = said("reason_key").map(|key| message(ctx, &key)).transpose()?;
        violation["message"] = json!(text);
        violation["reason_message"] = json!(reason);
    }
    let detail = json!({
        "code": code, "message_key": key, "message": message(ctx, &key)?, "violations": violations,
    });
    Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into())
}

/// The item of the path, locked until the change is in.
async fn locked(ctx: &Ctx, change: &mut Change) -> Result<ItemRow, Stop> {
    let sql = concat!(item_select!(), " WHERE s.id = $1 AND s.project_id = $2 FOR UPDATE");
    let item: Option<ItemRow> = sqlx::query_as(sql)
        .bind(ctx.id("item_id")?)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    match item {
        Some(item) => Ok(item),
        None => missing(ctx, "item_not_found"),
    }
}

/// Every link has to lead to a row, of this project where the target belongs to one.
async fn links(ctx: &Ctx, change: &mut Change, sent: &Record) -> Result<(), Stop> {
    const LINKS: [(&str, &str); 7] = [
        (
            "boq_position_id",
            "SELECT 1 FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
              WHERE p.id = $1 AND b.project_id = $2",
        ),
        ("cx_system_id", "SELECT 1 FROM oe_commissioning_system WHERE id = $1 AND project_id = $2"),
        (
            "need_activity_id",
            "SELECT 1 FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
              WHERE a.id = $1 AND s.project_id = $2",
        ),
        ("purchase_order_id", "SELECT 1 FROM oe_procurement_po WHERE id = $1 AND project_id = $2"),
        ("submittal_id", "SELECT 1 FROM oe_submittals_submittal WHERE id = $1 AND project_id = $2"),
        ("vendor_id", "SELECT 1 FROM oe_supplier_catalogs_vendor WHERE id = $1 AND $2::text IS NOT NULL"),
        ("wbs_id", "SELECT 1 FROM oe_projects_wbs WHERE id = $1 AND project_id = $2"),
    ];
    for (name, sql) in LINKS {
        let Some(target) = sent.get(name).and_then(Value::as_str) else { continue };
        let found: Option<i32> =
            sqlx::query_scalar(sql).bind(target).bind(ctx.project()?).fetch_optional(change.db()).await?;
        if found.is_none() {
            return refuse(ctx, StatusCode::NOT_FOUND, "link_not_found", Some(name));
        }
    }
    Ok(())
}

fn text<'a>(item: &'a Record, name: &str) -> &'a str {
    item.get(name).and_then(Value::as_str).unwrap_or_default()
}

/// `_check_item_fields`, which also sets the class of the item and drops a reason nothing binds.
fn check(ctx: &Ctx, catalogue: &Record, cat: &Cat, item: &mut Record) -> Result<(), Stop> {
    let Some(class) = cat.class(text(item, "component_class_code")) else {
        return invalid(ctx, "unknown_component_class");
    };
    item.insert("item_class".to_owned(), class.item_class.clone().into());
    let scheme = text(item, "redundancy_scheme");
    if !scheme.is_empty() && !cat.has_scheme(scheme) {
        return invalid(ctx, "unknown_redundancy_scheme");
    }
    let strategy = text(item, "maintenance_strategy");
    if !strategy.is_empty() && !lists(catalogue, "maintenance_strategies", strategy) {
        return invalid(ctx, "unknown_maintenance_strategy");
    }
    if text(item, "vendor_policy") == "bound" {
        let reason = text(item, "vendor_bound_reason");
        if reason.is_empty() {
            return invalid(ctx, "vendor_bound_needs_reason");
        }
        if !VENDOR_BOUND.contains(&reason) {
            return invalid(ctx, "unknown_vendor_bound_reason");
        }
    } else if !text(item, "vendor_bound_reason").is_empty() {
        item.insert("vendor_bound_reason".to_owned(), "".into());
    }
    for (flag, reason, code) in [
        ("critical_override", "critical_reason", "critical_override_needs_reason"),
        ("long_lead_override", "long_lead_override_reason", "long_lead_override_needs_reason"),
    ] {
        let set = item.get(flag).is_some_and(|value| !value.is_null());
        if set && oe_core::text::py_strip(text(item, reason)).is_empty() {
            return invalid(ctx, code);
        }
    }
    if !Num::read(text(item, "quantity"))?.is_some_and(Num::is_positive) {
        return invalid(ctx, "quantity_not_positive");
    }
    Ok(())
}

/// The item as the caller sees it after the change. A quantity that was just written reads as sent.
async fn shown(ctx: &Ctx, user: &Principal, change: &mut Change, id: &str, sent: Option<&str>) -> Result<View, Stop> {
    let mut found = views::load(ctx, change.db(), Some(id), views::today_now()).await?;
    views::capabilities(ctx, user, &mut found).await?;
    let Some(mut view) = found.pop() else { return missing(ctx, "item_not_found") };
    if let Some(sent) = sent {
        sent.clone_into(&mut view.item.quantity);
    }
    Ok(view)
}

fn note(entity_id: &str, action: &'static str, metadata: Value) -> Activity {
    let metadata = if let Value::Object(metadata) = metadata { metadata } else { Map::new() };
    let module = Some("plant_register");
    Activity { entity_type: "plant_item", entity_id: entity_id.to_owned(), action, module, metadata }
}

fn event(name: &'static str, item: &str, data: Value) -> Event {
    Event { name, source_module: "plant_register", object: format!("plant_item:{item}"), data }
}

/// A step of the state machine of an item, as `EntityFSM.apply` notes it, and the event about it.
async fn step(
    ctx: &Ctx,
    change: &mut Change,
    id: &str,
    (from, to): (&str, &str),
    more: Value,
) -> Result<(History, Event), Stop> {
    let Some(description) = views::edge(from, to) else { return conflict(ctx, "invalid_transition") };
    sqlx::query("UPDATE oe_plant_item SET status = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(to)
        .bind(id)
        .execute(change.db())
        .await?;
    let project = ctx.project()?;
    let mut metadata = json!({"transition_description": description, "project_id": project});
    if let (Value::Object(all), Value::Object(more)) = (&mut metadata, more) {
        all.extend(more);
    }
    let history = History::Moved {
        row: Activity { module: None, ..note(id, "status_changed", metadata) },
        from: from.to_owned(),
        to: to.to_owned(),
    };
    let data = json!({"project_id": project, "item_id": id, "from": from, "to": to});
    Ok((history, event("plant.item.state_changed", id, data)))
}

/// Rule 11: the state the sources of an item support, when it is another one.
async fn sync(ctx: &Ctx, change: &mut Change, item: &ItemRow) -> Result<Option<(History, Event)>, Stop> {
    let status = item.status.as_str();
    if !views::at_least(status, views::ROUTE_SET) || views::closed(status) {
        return Ok(None);
    }
    let project = ctx.project()?;
    let mut best: Option<&'static str> = None;
    if let Some(order) = &item.purchase_order_id {
        let found: Option<String> =
            sqlx::query_scalar("SELECT status FROM oe_procurement_po WHERE id = $1 AND project_id = $2")
                .bind(&order.0)
                .bind(project)
                .fetch_optional(change.db())
                .await?;
        best = match found.as_deref() {
            Some("issued" | "partially_received") => Some("ordered"),
            Some("completed") => Some("delivered"),
            _ => None,
        };
    }
    if let Some(system) = &item.cx_system_id
        && best == Some("delivered")
    {
        let found: Option<String> =
            sqlx::query_scalar("SELECT status FROM oe_commissioning_system WHERE id = $1 AND project_id = $2")
                .bind(&system.0)
                .bind(project)
                .fetch_optional(change.db())
                .await?;
        if found.as_deref() == Some("commissioned") {
            best = Some("commissioned");
        }
    }
    let target = best.unwrap_or("route_set");
    if target == status || (status == "manufactured" && target == "ordered") {
        return Ok(None);
    }
    step(ctx, change, &item.id.0, (status, target), json!({"source": "external"})).await.map(Some)
}

const COLUMNS: &str = "code, title, description, component_class_code, item_class, quantity, unit, tag, wbs_id, \
     boq_position_id, bim_element_ids, cx_system_id, space_ref, performance, redundancy_scheme, maintainability, \
     vendor_policy, vendor_bound_reason, vendor_id, critical_override, critical_reason, need_activity_id, \
     need_date_fixed, order_buffers, purchase_order_id, submittal_id, maintenance_strategy, \
     no_strategic_spare_reason, long_lead_override, long_lead_override_reason, owner_user_id";

/// Naming somebody else as the owner asks whether that person sees the project, which Python answers.
fn own_name(sent: &Record, user: &Principal) -> Result<(), Stop> {
    match sent.get("owner_user_id").and_then(Value::as_str) {
        Some(owner) if owner != user.id => Err(Stop::Forward("another person as the owner")),
        _ => Ok(()),
    }
}

async fn create_item(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let sent = new.0.0;
    editor(&ctx, &user).await?;
    let classified = |name: &&str| sent.get(*name).is_some_and(|value| !value.is_null() && value != "");
    if CLASSIFICATION.iter().any(classified) && !ctx.holds(&user, "plant.manage")? {
        return refuse(&ctx, StatusCode::FORBIDDEN, "manage_required", None);
    }
    own_name(&sent, &user)?;
    let catalogue = catalogue_of(&ctx).await?;
    let cat = Cat::read(&catalogue)?;
    let project = ctx.project()?.to_owned();
    // A project that pinned nothing keeps the version its first item was judged by.
    let version = catalogue.get("version").and_then(Value::as_i64).and_then(|v| i32::try_from(v).ok());
    let version = version.ok_or(Stop::Forward("a catalogue without a version"))?;
    sqlx::query(
        "INSERT INTO oe_plant_settings \
         (id, created_at, updated_at, project_id, catalogue_source, catalogue_id, catalogue_version, created_by) \
         SELECT $1, t, t, $2, 'shipped', 'neutral', $3, $4 FROM clock_timestamp() t \
          WHERE NOT EXISTS (SELECT 1 FROM oe_plant_settings WHERE project_id = $2)",
    )
    .bind(new_id())
    .bind(&project)
    .bind(version)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    links(&ctx, &mut change, &sent).await?;
    let mut item = json!({
        "bim_element_ids": [], "performance": [], "maintainability": {}, "order_buffers": {}, "quantity": "1",
        "unit": "pcs", "vendor_policy": "neutral", "vendor_bound_reason": "", "critical_reason": "",
        "long_lead_override_reason": "", "no_strategic_spare_reason": "", "description": "", "tag": "",
        "space_ref": "", "redundancy_scheme": "", "maintenance_strategy": "",
    });
    let Value::Object(item) = &mut item else { return Err(Stop::Forward("a row that is not a record")) };
    item.extend(sent.clone());
    if text(item, "maintenance_strategy").is_empty() {
        let usual =
            cat.class(text(item, "component_class_code")).map(|class| class.default_maintenance_strategy.clone());
        item.insert("maintenance_strategy".to_owned(), usual.unwrap_or_default().into());
    }
    if item.get("owner_user_id").is_none_or(Value::is_null) {
        item.insert("owner_user_id".to_owned(), user.id.clone().into());
    }
    check(&ctx, &catalogue, &cat, item)?;
    let row = new_id();
    item.insert("id".to_owned(), row.clone().into());
    item.insert("project_id".to_owned(), project.clone().into());
    item.insert("status".to_owned(), "identified".into());
    item.insert("created_by".to_owned(), user.id.clone().into());
    let added = sqlx::query(sqlx::AssertSqlSafe(format!(
        "INSERT INTO oe_plant_item (id, created_at, updated_at, project_id, status, created_by, {COLUMNS}) \
         SELECT id, clock_timestamp(), clock_timestamp(), project_id, status, created_by, {COLUMNS} \
           FROM json_populate_record(NULL::oe_plant_item, $1::text::json) ON CONFLICT DO NOTHING"
    )))
    .bind(dumps(&Value::Object(item.clone())))
    .execute(change.db())
    .await?;
    if added.rows_affected() == 0 {
        return conflict(&ctx, "item_code_taken");
    }
    let told = text(item, "quantity").to_owned();
    let reply = Reply::json(&shown(&ctx, &user, &mut change, &row, Some(&told)).await?)?.created();
    let history = History::Full(Box::new(Entry {
        to: Some("identified".to_owned()),
        ..Entry::of(note(&row, "created", Value::Null))
    }));
    let data = json!({"project_id": project, "item_id": row, "code": text(item, "code")});
    Ok(change.done(reply, history, Events::Send(vec![event("plant.item.created", &row, data)])))
}

/// Whether a field is another one than stored. Quantities are compared as numbers.
fn differs(name: &str, old: Option<&Value>, new: &Value) -> Result<bool, Stop> {
    let old = old.unwrap_or(&Value::Null);
    if name == "quantity" {
        let read = |value: &Value| Num::read(value.as_str().unwrap_or_default());
        let (Some(old), Some(new)) = (read(old)?, read(new)?) else { return Ok(true) };
        return Ok(!old.compare(new)?.is_eq());
    }
    Ok(old != new)
}

async fn update_item(ctx: Ctx, user: Principal, sent: Changes, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let stored = locked(&ctx, &mut change).await?;
    if views::closed(&stored.status) {
        return conflict(&ctx, "item_closed");
    }
    let Value::Object(old) = serde_json::to_value(&stored).map_err(|_| Stop::Forward("a row that is not JSON"))? else {
        return Err(Stop::Forward("a row that is not a record"));
    };
    let mut changed = Record::new();
    for (name, value) in sent.0.0 {
        if differs(&name, old.get(&name), &value)? {
            changed.insert(name, value);
        }
    }
    let touches = |group: &[&str]| group.iter().any(|name| changed.contains_key(*name));
    let open = views::open_specification(&stored.status);
    if touches(&SPECIFICATION) && !open {
        return conflict(&ctx, "specification_frozen");
    }
    if touches(&CLASSIFICATION) {
        if !ctx.holds(&user, "plant.manage")? {
            return refuse(&ctx, StatusCode::FORBIDDEN, "manage_required", None);
        }
        if !open {
            return conflict(&ctx, "classification_frozen");
        }
    }
    own_name(&changed, &user)?;
    links(&ctx, &mut change, &changed).await?;
    let mut item = old.clone();
    item.extend(changed.clone());
    let catalogue = catalogue_of(&ctx).await?;
    check(&ctx, &catalogue, &Cat::read(&catalogue)?, &mut item)?;
    let mut written = changed.clone();
    for name in ["item_class", "vendor_bound_reason"] {
        if let Some(value) = item.get(name).filter(|value| old.get(name) != Some(*value)) {
            written.insert(name.to_owned(), value.clone());
        }
    }
    let row = stored.id.0.clone();
    if !written.is_empty() {
        sqlx::query(sqlx::AssertSqlSafe(format!(
            "UPDATE oe_plant_item t SET ({COLUMNS}) = \
             (SELECT {COLUMNS} FROM json_populate_record(t, $1::text::json)), updated_at = clock_timestamp() \
             WHERE t.id = $2"
        )))
        .bind(dumps(&Value::Object(written)))
        .bind(&row)
        .execute(change.db())
        .await?;
    }
    let project = ctx.project()?.to_owned();
    let mut fields: Vec<&str> = changed.keys().map(String::as_str).collect();
    fields.sort_unstable();
    let mut history = vec![History::Rows(vec![note(&row, "updated", json!({"fields": fields}))])];
    let mut events = vec![event("plant.item.updated", &row, json!({"project_id": project, "item_id": row}))];
    if touches(&["purchase_order_id", "cx_system_id"]) {
        let now = locked(&ctx, &mut change).await?;
        if let Some((moved, told)) = sync(&ctx, &mut change, &now).await? {
            history.push(moved);
            events.push(told);
        }
    }
    let told = changed.get("quantity").and_then(Value::as_str);
    let reply = Reply::json(&shown(&ctx, &user, &mut change, &row, told).await?)?;
    Ok(change.done(reply, History::Several(history), Events::Send(events)))
}

struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["target"])?;
        Ok(Self(body.get("target", stripped(1, 30))?.required()?))
    }
}

async fn transition_item(ctx: Ctx, user: Principal, sent: Target, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let target = sent.0.as_str();
    if !["specified", "enquired", "route_set", "manufactured", "cancelled"].contains(&target) {
        return conflict(&ctx, "state_read_from_source");
    }
    let item = locked(&ctx, &mut change).await?;
    let row = item.id.0.clone();
    if views::edge(&item.status, target).is_none() {
        return conflict(&ctx, "invalid_transition");
    }
    if views::reads_rules(&item.status, target) {
        let found = views::load(&ctx, change.db(), Some(&row), views::today_now()).await?;
        let rules = found.first().map(|view| views::transition_blockers(view, target)).unwrap_or_default();
        if !rules.is_empty() {
            return blocked(&ctx, &rules);
        }
    }
    let (history, told) = step(&ctx, &mut change, &row, (&item.status, target), Value::Null).await?;
    let reply = Reply::json(&shown(&ctx, &user, &mut change, &row, None).await?)?;
    Ok(change.done(reply, history, Events::Send(vec![told])))
}

async fn sync_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let item = locked(&ctx, &mut change).await?;
    let (history, events) = match sync(&ctx, &mut change, &item).await? {
        Some((history, told)) => (history, Events::Send(vec![told])),
        None => (History::Silent("nothing moved"), Events::Silent("nothing moved")),
    };
    let reply = Reply::json(&shown(&ctx, &user, &mut change, &item.id.0, None).await?)?;
    Ok(change.done(reply, history, events))
}

struct Route {
    route: String,
    package: bool,
}

impl Input for Route {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["procurement_route", "contract_package_id"])?;
        let routes = one_of(&[
            "contractor_furnished_installed",
            "owner_furnished_contractor_installed",
            "owner_furnished_owner_installed",
            "owner_procured_novated",
        ]);
        Ok(Self {
            route: body.get("procurement_route", routes)?.required()?,
            package: body.get("contract_package_id", id)?.optional().is_some(),
        })
    }
}

async fn set_route(ctx: Ctx, user: Principal, sent: Route, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let item = locked(&ctx, &mut change).await?;
    if views::is_ordered(&item.status) || item.status == "cancelled" {
        return conflict(&ctx, "route_frozen");
    }
    if !lists(catalogue_of(&ctx).await?.as_ref(), "procurement_routes", &sent.route) {
        return invalid(&ctx, "unknown_route");
    }
    // Without the delivery model there is no plan a package id could be read in.
    if sent.package {
        return invalid(&ctx, "package_plan_unavailable");
    }
    let row = item.id.0.clone();
    sqlx::query(
        "UPDATE oe_plant_item SET procurement_route = $1, contract_package_id = NULL, \
         owner_furnished_item_id = NULL, updated_at = clock_timestamp() WHERE id = $2 AND \
         (procurement_route IS DISTINCT FROM $1 OR contract_package_id IS NOT NULL \
          OR owner_furnished_item_id IS NOT NULL)",
    )
    .bind(&sent.route)
    .bind(&row)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&shown(&ctx, &user, &mut change, &row, None).await?)?;
    let history = History::Rows(vec![note(&row, "route_set", json!({"route": sent.route, "package": null}))]);
    let data = json!({"project_id": ctx.project()?, "item_id": row, "route": sent.route});
    Ok(change.done(reply, history, Events::Send(vec![event("plant.item.updated", &row, data)])))
}

struct Handover {
    confirm: bool,
    reason: String,
}

impl Input for Handover {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["confirm", "service_contract_id", "no_asset_reason"])?;
        if body.get("service_contract_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a service asset is created by the service module"));
        }
        Ok(Self {
            confirm: body.get("confirm", flag)?.or(false)?,
            reason: body.get("no_asset_reason", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

async fn handover_item(ctx: Ctx, user: Principal, sent: Handover, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let item = locked(&ctx, &mut change).await?;
    if item.status != "commissioned" {
        return conflict(&ctx, "handover_needs_commissioned");
    }
    let row = item.id.0.clone();
    let found = views::load(&ctx, change.db(), Some(&row), views::today_now()).await?;
    let mut rules = found.first().map(views::handover_blockers).unwrap_or_default();
    let reason = oe_core::text::py_strip(&sent.reason).to_owned();
    if reason.is_empty() {
        rules.push("handover_needs_service_asset".to_owned());
    }
    if !rules.is_empty() {
        return blocked(&ctx, &rules);
    }
    if !sent.confirm {
        return invalid(&ctx, "handover_needs_confirmation");
    }
    let more = json!({"service_asset": null, "no_asset_reason": reason});
    let (history, told) = step(&ctx, &mut change, &row, ("commissioned", "handed_over"), more).await?;
    let reply = Reply::json(&shown(&ctx, &user, &mut change, &row, None).await?)?;
    Ok(change.done(reply, history, Events::Send(vec![told])))
}

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/plant-register/projects/{project_id}/", $path)
    };
}

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("plant.edit"), rule: Rule::Shared };
    let item = at!("items/{item_id}");
    module
        .write_body("create_item", Method::POST, at!("items"), edit, State::On, create_item)
        .write_body("update_item", Method::PATCH, item, edit, State::On, update_item)
        .write_body(
            "transition_item",
            Method::POST,
            at!("items/{item_id}/transition"),
            edit,
            State::On,
            transition_item,
        )
        .write("sync_item", Method::POST, at!("items/{item_id}/sync"), edit, State::On, sync_item)
        .write_body("set_route", Method::PUT, at!("items/{item_id}/route"), edit, State::On, set_route)
        .write_body("handover_item", Method::POST, at!("items/{item_id}/handover"), edit, State::On, handover_item)
}
