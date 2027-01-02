//! Spares and delivery limits of an item and the information-technology services of a project are
//! stored, changed and removed. A contract package comes from the package plan of another module, so
//! a request that names one is left to Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written,
    body::{amount, day, id, list, one_of, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::{Id, Record, failed},
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{All, ItService, Limit, Spare, catalogue_of, owns_area};

const FILE: &str = "modules/plant_register/messages";
const SPARE: &str = "plant_spare_part";
const SERVICE: &str = "plant_it_service";
/// The lifecycle of an item. A cancelled one is before all of these.
const STATES: [&str; 10] = [
    "identified",
    "specified",
    "enquired",
    "route_set",
    "ordered",
    "manufactured",
    "delivered",
    "installed",
    "commissioned",
    "handed_over",
];

/// What a field of a change was sent with: nothing, a null or a value.
type Sent<T> = Option<Option<T>>;

fn message(ctx: &Ctx, key: &str) -> Result<String, Stop> {
    ctx.texts(FILE)?.say(key, &[])
}

/// The body of a `PlantError`.
fn refuse<T>(ctx: &Ctx, status: StatusCode, code: &str, info: Option<&str>) -> Result<T, Stop> {
    let key = format!("plant.errors.{code}");
    let mut detail = json!({"code": code, "message_key": key, "message": message(ctx, &key)?});
    if let Some(info) = info {
        detail["info"] = info.into();
    }
    Err(Refusal::new(status, detail).into())
}

fn invalid<T>(ctx: &Ctx, code: &str) -> Result<T, Stop> {
    refuse(ctx, StatusCode::UNPROCESSABLE_ENTITY, code, None)
}

fn conflict<T>(ctx: &Ctx, code: &str) -> Result<T, Stop> {
    refuse(ctx, StatusCode::CONFLICT, code, None)
}

fn missing<T>(ctx: &Ctx, code: &str) -> Result<T, Stop> {
    refuse(ctx, StatusCode::NOT_FOUND, code, None)
}

/// A rule that blocks, which the answer also lists.
fn blocked<T>(ctx: &Ctx, code: &str) -> Result<T, Stop> {
    let key = format!("plant.errors.{code}");
    let said = message(ctx, &key)?;
    let violation = json!({
        "code": code, "message_key": key, "reason": "", "reason_key": null, "message": said, "reason_message": null,
    });
    let detail = json!({"code": code, "message_key": key, "message": said, "violations": [violation]});
    Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into())
}

/// Whoever manages the register may change it, and who owns the area that hosts it or stands in.
async fn editor(ctx: &Ctx, user: &Principal) -> Result<(), Stop> {
    if ctx.holds(user, "plant.manage")? || owns_area(ctx, user).await? {
        return Ok(());
    }
    refuse(ctx, StatusCode::FORBIDDEN, "not_equipment_owner", None)
}

fn done(
    change: Change,
    reply: Reply,
    (entity_type, entity_id): (&'static str, &str),
    action: &'static str,
    metadata: Value,
) -> Written {
    let metadata = if let Value::Object(metadata) = metadata { metadata } else { Map::new() };
    let row =
        Activity { entity_type, entity_id: entity_id.to_owned(), action, module: Some("plant_register"), metadata };
    change.done(reply, History::Rows(vec![row]), Events::Silent("the register publishes nothing for these changes"))
}

/// A step of a state machine, as `EntityFSM.apply` notes it.
fn moved(
    change: Change,
    reply: Reply,
    (entity_type, entity_id): (&'static str, &str),
    project: &str,
    (from, to): (String, String),
) -> Written {
    let note = json!({"transition_description": "", "project_id": project});
    let metadata = if let Value::Object(note) = note { note } else { Map::new() };
    let row =
        Activity { entity_type, entity_id: entity_id.to_owned(), action: "status_changed", module: None, metadata };
    change.done(reply, History::Moved { row, from, to }, Events::Silent("the register publishes none for this step"))
}

/// The entries of one group of the catalogue.
fn entries<'a>(catalogue: &'a Record, group: &str) -> impl Iterator<Item = (&'a str, &'a Value)> {
    let list = catalogue.get(group).and_then(Value::as_array);
    list.into_iter().flatten().filter_map(|entry| Some((entry.get("code")?.as_str()?, entry)))
}

fn lists(catalogue: &Record, group: &str, code: &str) -> bool {
    entries(catalogue, group).any(|(known, _)| known == code)
}

/// The steps of a delivery in their order.
pub fn steps(catalogue: &Record) -> Vec<String> {
    let mut steps: Vec<(i64, &str)> = entries(catalogue, "delivery_limit_steps")
        .map(|(code, entry)| (entry.get("order").and_then(Value::as_i64).unwrap_or(0), code))
        .collect();
    steps.sort_by_key(|(order, _)| *order);
    steps.into_iter().map(|(_, code)| code.to_owned()).collect()
}

/// A null is refused before the database would refuse it, in the words of the schema.
fn never_null<T>(sent: Sent<T>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null the schema refuses")),
        sent => Ok(sent.flatten()),
    }
}

/// A package is looked up in a plan that Python puts together.
fn no_package(fields: &Fields, name: &str) -> Result<(), Stop> {
    fields.get(name, |_| None::<()>).map(|_| ())
}

fn iso_day(value: &Value) -> Option<String> {
    day(value).and_then(|_| value.as_str().map(str::to_owned))
}

/// `Decimal` with 18 digits, three of them behind the point, and more than nothing. No float.
fn quantity(value: &Value) -> Option<Num> {
    let below = |number: Num| number.compare(Num::new(10u128.pow(15), 0)).is_ok_and(std::cmp::Ordering::is_lt);
    amount(value).filter(|number| !value.is_f64() && number.is_positive() && number.places() <= 3 && below(*number))
}

#[derive(FromRow)]
struct Item {
    status: String,
    component_class_code: String,
    item_class: String,
    critical_override: Option<bool>,
    no_strategic_spare_reason: String,
}

impl Item {
    fn has_route(&self) -> bool {
        STATES.iter().position(|state| *state == self.status).is_some_and(|at| at >= 3)
    }

    /// From the choice of a route on, a critical item keeps its last strategic spare.
    fn keeps_spares(&self, catalogue: &Record, rest: &[String]) -> bool {
        let by_class = || {
            entries(catalogue, "component_classes")
                .find(|(code, _)| *code == self.component_class_code)
                .and_then(|(_, class)| class.get("critical_by_default")?.as_bool())
                .unwrap_or(false)
        };
        !self.has_route()
            || !self.critical_override.unwrap_or_else(by_class)
            || rest.iter().any(|category| category == "strategic_spares")
            || !oe_core::text::py_strip(&self.no_strategic_spare_reason).is_empty()
    }
}

/// An item that is not closed, locked until the change is in.
async fn open_item(ctx: &Ctx, change: &mut Change) -> Result<Item, Stop> {
    let item: Option<Item> = sqlx::query_as(
        "SELECT status, component_class_code, item_class, critical_override, no_strategic_spare_reason \
           FROM oe_plant_item WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(ctx.id("item_id")?)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    let Some(item) = item else { return missing(ctx, "item_not_found") };
    if matches!(item.status.as_str(), "handed_over" | "cancelled") {
        return conflict(ctx, "item_closed");
    }
    Ok(item)
}

// Delivery limits

struct Limits(Vec<(String, String, String)>);

impl Input for Limits {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["limits"])?;
        let limit = |value| {
            let fields = Fields::of(value)?;
            fields.only_known(&["step", "party", "contract_package_id", "note"]).ok()?;
            no_package(&fields, "contract_package_id").ok()?;
            Some((
                fields.get("step", stripped(1, 40)).ok()?.required().ok()?,
                fields.get("party", stripped(0, 40)).ok()?.or(String::new()).ok()?,
                fields.get("note", stripped(0, 2000)).ok()?.or(String::new()).ok()?,
            ))
        };
        Ok(Self(body.get("limits", list(0, 40, limit))?.required()?))
    }
}

async fn put_limits(ctx: Ctx, user: Principal, sent: Limits, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let item = open_item(&ctx, &mut change).await?;
    let catalogue = catalogue_of(&ctx).await?;
    let steps = steps(&catalogue);
    let mut seen: Vec<&str> = Vec::new();
    for (step, party, _) in &sent.0 {
        if !steps.contains(step) {
            return invalid(&ctx, "unknown_step");
        }
        if seen.contains(&step.as_str()) {
            return conflict(&ctx, "two_parties_on_one_step");
        }
        seen.push(step);
        if party.is_empty() {
            return invalid(&ctx, "limit_needs_party");
        }
        if !lists(&catalogue, "parties", party) {
            return invalid(&ctx, "unknown_party");
        }
    }
    let limited = matches!(item.item_class.as_str(), "main_component" | "user_equipment");
    if item.has_route() && limited && seen.len() < steps.len() {
        return blocked(&ctx, "delivery_limit_gap");
    }
    seen.sort_unstable();
    let noted = json!({"steps": seen});
    let (project, of) = (ctx.project()?, ctx.id("item_id")?);
    sqlx::query("DELETE FROM oe_plant_delivery_limit WHERE project_id = $1 AND plant_item_id = $2")
        .bind(project)
        .bind(of)
        .execute(change.db())
        .await?;
    let mut items = Vec::new();
    for (step, party, note) in sent.0 {
        sqlx::query(
            "INSERT INTO oe_plant_delivery_limit \
             (id, created_at, updated_at, project_id, plant_item_id, step, party, note) \
             SELECT $1, t, t, $2, $3, $4, $5, $6 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(project)
        .bind(of)
        .bind(&step)
        .bind(&party)
        .bind(&note)
        .execute(change.db())
        .await?;
        items.push(Limit { step, party, contract_package_id: None, note });
    }
    let count = items.len();
    let reply = Reply::json(&All { items, total: count, offset: 0, limit: count })?;
    Ok(done(change, reply, ("plant_item", of), "delivery_limits_set", noted))
}

// Spares

const SPARE_FIELDS: [&str; 7] =
    ["category", "description", "handover_target", "quantity", "supply_by", "supply_package_id", "unit"];

struct SpareFields {
    /// The names as Python sorts them.
    names: Vec<&'static str>,
    category: Option<String>,
    description: Option<String>,
    quantity: Option<Num>,
    unit: Option<String>,
    supply_by: Option<String>,
    handover_target: Option<String>,
}

impl Input for SpareFields {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&SPARE_FIELDS)?;
        let text = |name: &str, most: usize| never_null(body.get(name, stripped(0, most))?.sent());
        let mut names = Vec::new();
        for name in SPARE_FIELDS {
            if body.get(name, |_| Some(()))?.sent().is_some() {
                names.push(name);
            }
        }
        no_package(body, "supply_package_id")?;
        Ok(Self {
            names,
            category: text("category", 40)?,
            description: text("description", 4000)?,
            quantity: never_null(body.get("quantity", quantity)?.sent())?,
            unit: text("unit", 20)?,
            supply_by: text("supply_by", 40)?,
            handover_target: text("handover_target", 255)?,
        })
    }
}

/// The spare of this item, locked until the change is in.
async fn spare(ctx: &Ctx, row: &str, change: &mut Change) -> Result<Spare, Stop> {
    const SQL: &str = concat!(
        "SELECT ",
        spare_columns!(),
        " FROM oe_plant_spare_part s WHERE s.id = $1 AND s.project_id = $2 AND s.plant_item_id = $3 FOR UPDATE"
    );
    let found: Option<Spare> = sqlx::query_as(SQL)
        .bind(row)
        .bind(ctx.project()?)
        .bind(ctx.id("item_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    match found {
        Some(found) => Ok(found),
        None => missing(ctx, "spare_not_found"),
    }
}

async fn other_categories(ctx: &Ctx, row: &str, change: &mut Change) -> Result<Vec<String>, Stop> {
    let sql = "SELECT category FROM oe_plant_spare_part WHERE project_id = $1 AND plant_item_id = $2 AND id <> $3";
    let of = sqlx::query_scalar(sql).bind(ctx.project()?).bind(ctx.id("item_id")?).bind(row);
    Ok(of.fetch_all(change.db()).await?)
}

async fn create_spare(ctx: Ctx, user: Principal, new: SpareFields, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    open_item(&ctx, &mut change).await?;
    let Some(category) = new.category else { return invalid(&ctx, "unknown_spare_category") };
    if !lists(catalogue_of(&ctx).await?.as_ref(), "spare_categories", &category) {
        return invalid(&ctx, "unknown_spare_category");
    }
    let (row, of) = (new_id(), ctx.id("item_id")?);
    // Python answers with the quantity as it was sent, not as the column keeps it.
    let quantity = new.quantity.unwrap_or(Num::ONE).to_string();
    sqlx::query(
        "INSERT INTO oe_plant_spare_part (id, created_at, updated_at, project_id, plant_item_id, category, \
         description, quantity, unit, supply_by, handover_target, waiver_reason, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, $8, $9, '', 'required' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(of)
    .bind(category)
    .bind(new.description.unwrap_or_default())
    .bind(&quantity)
    .bind(new.unit.unwrap_or_else(|| "pcs".to_owned()))
    .bind(new.supply_by.unwrap_or_default())
    .bind(new.handover_target.unwrap_or_default())
    .execute(change.db())
    .await?;
    let made = Spare { quantity, ..spare(&ctx, &row, &mut change).await? };
    let reply = Reply::json(&made)?.created();
    Ok(done(change, reply, (SPARE, &row), "created", json!({"item": of})))
}

async fn update_spare(ctx: Ctx, user: Principal, sent: SpareFields, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let item = open_item(&ctx, &mut change).await?;
    let row = ctx.id("spare_id")?;
    let old = spare(&ctx, row, &mut change).await?;
    if matches!(old.status.as_str(), "handed_over" | "waived") {
        return conflict(&ctx, "spare_closed");
    }
    let chosen = match &sent.category {
        Some(category) => Some((category, catalogue_of(&ctx).await?)),
        None => None,
    };
    if chosen.as_ref().is_some_and(|(category, catalogue)| !lists(catalogue, "spare_categories", category)) {
        return invalid(&ctx, "unknown_spare_category");
    }
    let stored = Num::read(&old.quantity)?.ok_or(Stop::Forward("a stored quantity that is no number"))?;
    if !sent.quantity.unwrap_or(stored).is_positive() {
        return invalid(&ctx, "quantity_not_positive");
    }
    if let Some((category, catalogue)) = &chosen {
        let mut rest = other_categories(&ctx, row, &mut change).await?;
        rest.push((*category).clone());
        if !item.keeps_spares(catalogue, &rest) {
            return blocked(&ctx, "critical_without_strategic_spares");
        }
    }
    let mut update = Update::new("oe_plant_spare_part");
    for (column, old, new) in [
        ("category", &old.category, sent.category),
        ("description", &old.description, sent.description),
        ("unit", &old.unit, sent.unit),
        ("supply_by", &old.supply_by, sent.supply_by),
        ("handover_target", &old.handover_target, sent.handover_target),
    ] {
        if let Some(new) = new {
            update.set(column, old, new);
        }
    }
    if let Some(quantity) = sent.quantity
        && quantity.compare(stored)?.is_ne()
    {
        update.put("quantity", quantity.to_string(), "::text::numeric");
    }
    if sent.names.contains(&"supply_package_id") {
        update.set("supply_package_id", &old.supply_package_id.map(|id| id.0), None);
    }
    update.run(row, change.db()).await?;
    let mut now = spare(&ctx, row, &mut change).await?;
    if let Some(quantity) = sent.quantity {
        now.quantity = quantity.to_string();
    }
    let reply = Reply::json(&now)?;
    Ok(done(change, reply, (SPARE, row), "updated", json!({"fields": sent.names})))
}

struct SpareStep {
    target: String,
    reason: String,
}

impl Input for SpareStep {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["target", "reason"])?;
        Ok(Self {
            target: body.get("target", one_of(&["specified", "delivered", "handed_over", "waived"]))?.required()?,
            reason: body.get("reason", stripped(0, 4000))?.or(String::new())?,
        })
    }
}

async fn transition_spare(ctx: Ctx, user: Principal, sent: SpareStep, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let row = ctx.id("spare_id")?;
    let mut spare = spare(&ctx, row, &mut change).await?;
    let waived = sent.target == "waived";
    let known = match spare.status.as_str() {
        "required" => waived || sent.target == "specified",
        "specified" => waived || sent.target == "delivered",
        "delivered" => waived || sent.target == "handed_over",
        _ => false,
    };
    if !known {
        return conflict(&ctx, "invalid_transition");
    }
    let mut update = Update::new("oe_plant_spare_part");
    if waived {
        if sent.reason.is_empty() {
            return invalid(&ctx, "waiver_needs_reason");
        }
        update.set("waiver_reason", &spare.waiver_reason, sent.reason.clone());
        spare.waiver_reason = sent.reason;
    }
    update.set("status", &spare.status, sent.target.clone());
    update.run(row, change.db()).await?;
    let from = std::mem::replace(&mut spare.status, sent.target.clone());
    let reply = Reply::json(&spare)?;
    Ok(moved(change, reply, (SPARE, row), ctx.project()?, (from, sent.target)))
}

async fn delete_spare(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let item = open_item(&ctx, &mut change).await?;
    let row = ctx.id("spare_id")?;
    if spare(&ctx, row, &mut change).await?.status != "required" {
        return conflict(&ctx, "spare_not_deletable");
    }
    let rest = other_categories(&ctx, row, &mut change).await?;
    if item.has_route() && !item.keeps_spares(catalogue_of(&ctx).await?.as_ref(), &rest) {
        return blocked(&ctx, "critical_without_strategic_spares");
    }
    sqlx::query("DELETE FROM oe_plant_spare_part WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), (SPARE, row), "deleted", Value::Null))
}

// Information-technology services

const SERVICE_FIELDS: [&str; 8] = [
    "access_roles",
    "cde_container_id",
    "description",
    "kind",
    "needed_from",
    "needed_from_activity_id",
    "needed_until",
    "responsible_party",
];

struct ServiceFields {
    /// The names as Python sorts them.
    names: Vec<&'static str>,
    kind: Option<String>,
    description: Option<String>,
    responsible_party: Option<String>,
    needed_from: Sent<String>,
    needed_until: Sent<String>,
    activity: Sent<String>,
    access_roles: Option<Vec<String>>,
    container: Sent<String>,
}

impl Input for ServiceFields {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&SERVICE_FIELDS)?;
        let text = |name: &str, most: usize| never_null(body.get(name, stripped(0, most))?.sent());
        let mut names = Vec::new();
        for name in SERVICE_FIELDS {
            if body.get(name, |_| Some(()))?.sent().is_some() {
                names.push(name);
            }
        }
        Ok(Self {
            names,
            kind: text("kind", 40)?,
            description: text("description", 4000)?,
            responsible_party: text("responsible_party", 40)?,
            needed_from: body.get("needed_from", iso_day)?.sent(),
            needed_until: body.get("needed_until", iso_day)?.sent(),
            activity: body.get("needed_from_activity_id", id)?.sent(),
            access_roles: never_null(body.get("access_roles", list(0, 40, stripped(0, usize::MAX)))?.sent())?,
            container: body.get("cde_container_id", id)?.sent(),
        })
    }
}

/// The container and the activity are of this project, or the request names nothing that exists.
async fn links(ctx: &Ctx, sent: &ServiceFields, change: &mut Change) -> Result<(), Stop> {
    const CONTAINER: &str = "SELECT EXISTS (SELECT 1 FROM oe_cde_container WHERE id = $1 AND project_id = $2)";
    const ACTIVITY: &str = "SELECT EXISTS (SELECT 1 FROM oe_schedule_activity a \
         JOIN oe_schedule_schedule s ON s.id = a.schedule_id WHERE a.id = $1 AND s.project_id = $2)";
    for (name, sql, value) in
        [("cde_container_id", CONTAINER, &sent.container), ("needed_from_activity_id", ACTIVITY, &sent.activity)]
    {
        let Some(Some(value)) = value else { continue };
        let known: bool = sqlx::query_scalar(sql).bind(value).bind(ctx.project()?).fetch_one(change.db()).await?;
        if !known {
            return refuse(ctx, StatusCode::NOT_FOUND, "link_not_found", Some(name));
        }
    }
    Ok(())
}

fn in_order(ctx: &Ctx, from: Option<&String>, until: Option<&String>) -> Result<(), Stop> {
    // Both are written as year, month and day.
    if from.zip(until).is_some_and(|(from, until)| until < from) {
        return invalid(ctx, "it_service_range_invalid");
    }
    Ok(())
}

async fn service(ctx: &Ctx, row: &str, change: &mut Change) -> Result<ItService, Stop> {
    const SQL: &str = concat!(
        "SELECT ",
        service_columns!(),
        " FROM oe_plant_it_service s WHERE s.id = $1 AND s.project_id = $2 FOR UPDATE"
    );
    let found: Option<ItService> =
        sqlx::query_as(SQL).bind(row).bind(ctx.project()?).fetch_optional(change.db()).await.map_err(failed)?;
    match found {
        Some(found) => Ok(found),
        None => missing(ctx, "it_service_not_found"),
    }
}

async fn create_service(ctx: Ctx, user: Principal, new: ServiceFields, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let catalogue = catalogue_of(&ctx).await?;
    let kind = new.kind.as_deref().unwrap_or_default();
    let Some((kind, entry)) = entries(&catalogue, "it_service_kinds").find(|(code, _)| *code == kind) else {
        return invalid(&ctx, "unknown_it_service_kind");
    };
    links(&ctx, &new, &mut change).await?;
    let provider = entry.get("responsible_party").and_then(Value::as_str).unwrap_or("owner");
    let party = new.responsible_party.filter(|party| !party.is_empty()).unwrap_or_else(|| provider.to_owned());
    let (from, until) = (new.needed_from.flatten(), new.needed_until.flatten());
    in_order(&ctx, from.as_ref(), until.as_ref())?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_plant_it_service (id, created_at, updated_at, project_id, kind, description, \
         responsible_party, needed_from, needed_until, needed_from_activity_id, access_roles, cde_container_id, \
         status) SELECT $1, t, t, $2, $3, $4, $5, $6::text::date, $7::text::date, $8, $9::text::json, $10, 'planned' \
         FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(kind)
    .bind(new.description.unwrap_or_default())
    .bind(party)
    .bind(from)
    .bind(until)
    .bind(new.activity.flatten())
    .bind(dumps(&json!(new.access_roles.unwrap_or_default())))
    .bind(new.container.flatten())
    .execute(change.db())
    .await?;
    let reply = Reply::json(&service(&ctx, &row, &mut change).await?)?.created();
    Ok(done(change, reply, (SERVICE, &row), "created", Value::Null))
}

async fn update_service(ctx: Ctx, user: Principal, sent: ServiceFields, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let row = ctx.id("service_id")?;
    let old = service(&ctx, row, &mut change).await?;
    if let Some(kind) = &sent.kind
        && !lists(catalogue_of(&ctx).await?.as_ref(), "it_service_kinds", kind)
    {
        return invalid(&ctx, "unknown_it_service_kind");
    }
    if old.status == "retired" {
        return conflict(&ctx, "it_service_retired");
    }
    links(&ctx, &sent, &mut change).await?;
    let text_of = |id: Option<Id>| id.map(|id| id.0);
    let (old_activity, old_container) = (text_of(old.needed_from_activity_id), text_of(old.cde_container_id));
    let from = sent.needed_from.as_ref().unwrap_or(&old.needed_from);
    let until = sent.needed_until.as_ref().unwrap_or(&old.needed_until);
    in_order(&ctx, from.as_ref(), until.as_ref())?;
    let kind = sent.kind.as_ref().unwrap_or(&old.kind);
    let container = sent.container.as_ref().unwrap_or(&old_container);
    if old.status == "provisioned" && kind == "cde_access" && container.is_none() {
        return blocked(&ctx, "it_cde_not_linked");
    }
    let mut update = Update::new("oe_plant_it_service");
    for (column, old, new) in [
        ("kind", &old.kind, sent.kind),
        ("description", &old.description, sent.description),
        ("responsible_party", &old.responsible_party, sent.responsible_party),
    ] {
        if let Some(new) = new {
            update.set(column, old, new);
        }
    }
    for (column, old, new, cast) in [
        ("needed_from", &old.needed_from, sent.needed_from, "::text::date"),
        ("needed_until", &old.needed_until, sent.needed_until, "::text::date"),
        ("needed_from_activity_id", &old_activity, sent.activity, ""),
        ("cde_container_id", &old_container, sent.container, ""),
    ] {
        if let Some(new) = new.filter(|new| new != old) {
            update.put(column, new, cast);
        }
    }
    if let Some(roles) = sent.access_roles.filter(|roles| *roles != old.access_roles.0) {
        update.put("access_roles", dumps(&json!(roles)), "::text::json");
    }
    update.run(row, change.db()).await?;
    let reply = Reply::json(&service(&ctx, row, &mut change).await?)?;
    Ok(done(change, reply, (SERVICE, row), "updated", json!({"fields": sent.names})))
}

struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["target"])?;
        Ok(Self(body.get("target", stripped(1, 30))?.required()?))
    }
}

async fn transition_service(ctx: Ctx, user: Principal, sent: Target, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let row = ctx.id("service_id")?;
    let mut service = service(&ctx, row, &mut change).await?;
    if !matches!((service.status.as_str(), sent.0.as_str()), ("planned", "provisioned") | ("provisioned", "retired")) {
        return conflict(&ctx, "invalid_transition");
    }
    if sent.0 == "provisioned" && service.kind == "cde_access" && service.cde_container_id.is_none() {
        return blocked(&ctx, "it_cde_not_linked");
    }
    let mut update = Update::new("oe_plant_it_service");
    update.set("status", &service.status, sent.0.clone());
    update.run(row, change.db()).await?;
    let from = std::mem::replace(&mut service.status, sent.0.clone());
    let reply = Reply::json(&service)?;
    Ok(moved(change, reply, (SERVICE, row), ctx.project()?, (from, sent.0)))
}

async fn delete_service(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let row = ctx.id("service_id")?;
    service(&ctx, row, &mut change).await?;
    sqlx::query("DELETE FROM oe_plant_it_service WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), (SERVICE, row), "deleted", Value::Null))
}

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/plant-register/projects/{project_id}/", $path)
    };
}

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("plant.edit"), rule: Rule::Shared };
    let spare = at!("items/{item_id}/spares/{spare_id}");
    let spare_step = at!("items/{item_id}/spares/{spare_id}/transition");
    let service = at!("it-services/{service_id}");
    let service_step = at!("it-services/{service_id}/transition");
    module
        .write_body("put_limits", Method::PUT, at!("items/{item_id}/delivery-limits"), edit, State::On, put_limits)
        .write_body("create_spare", Method::POST, at!("items/{item_id}/spares"), edit, State::On, create_spare)
        .write_body("update_spare", Method::PATCH, spare, edit, State::On, update_spare)
        .write_body("transition_spare", Method::POST, spare_step, edit, State::On, transition_spare)
        .write("delete_spare", Method::DELETE, spare, edit, State::On, delete_spare)
        .write_body("create_it_service", Method::POST, at!("it-services"), edit, State::On, create_service)
        .write_body("update_it_service", Method::PATCH, service, edit, State::On, update_service)
        .write_body("transition_it_service", Method::POST, service_step, edit, State::On, transition_service)
        .write("delete_it_service", Method::DELETE, service, edit, State::On, delete_service)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(status: &str, critical: Option<bool>) -> Item {
        Item {
            status: status.to_owned(),
            component_class_code: "chiller".to_owned(),
            item_class: "main_component".to_owned(),
            critical_override: critical,
            no_strategic_spare_reason: " ".to_owned(),
        }
    }

    #[test]
    fn the_last_strategic_spare_stays() {
        let catalogue: Record =
            serde_json::from_value(json!({"component_classes": [{"code": "chiller", "critical_by_default": true}]}))
                .unwrap();
        assert!(item("enquired", None).keeps_spares(&catalogue, &[]));
        assert!(item("cancelled", None).keeps_spares(&catalogue, &[]));
        assert!(!item("route_set", None).keeps_spares(&catalogue, &["special_tools".to_owned()]));
        assert!(item("ordered", None).keeps_spares(&catalogue, &["strategic_spares".to_owned()]));
        assert!(item("ordered", Some(false)).keeps_spares(&catalogue, &[]));
    }

    #[test]
    fn quantities() {
        for (sent, read) in [(json!("12.50"), true), (json!(5), true), (json!("0"), false), (json!("1.2345"), false)] {
            assert_eq!(quantity(&sent).is_some(), read, "{sent}");
        }
        assert!(quantity(&json!(1.5)).is_none());
        assert!(quantity(&json!("1000000000000000")).is_none());
    }
}
