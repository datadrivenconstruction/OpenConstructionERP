//! The permits of the transports: the list, a new one, a change and a move to another state.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop, Update, Written,
    body::{id, list, stripped},
    json::{self, dumps},
    new_id,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    NAME,
    lists::page,
    plan::{Flag, Machine, Moves, flag, may, moves},
    planned,
    registers::{audit, catalogue, code, date, linked, needed, some},
    values::{site_today, start},
};

const PERMIT: Machine = &[
    ("draft", &["applied"]),
    ("applied", &["granted", "refused"]),
    ("granted", &["expired"]),
    ("refused", &[]),
    ("expired", &[]),
];
const FROZEN: &[&str] =
    &["allowed_windows", "covers_transport_ids", "permit_kind", "transport_id", "valid_from", "valid_to"];
const TRANSPORT: &str = "SELECT project_id FROM oe_site_logistics_transport WHERE id = $1";

pub(crate) fn declare(module: Module) -> Module {
    let read = Access::Project { rule: Rule::Shared, permission: Some("site_logistics.read") };
    let write = Access::Project { rule: Rule::Shared, permission: Some("site_logistics.write") };
    let all = "/api/v1/site-logistics/projects/{project_id}/permits";
    module
        .get("plan_list_permits", all, read, State::On, list_permits)
        .write_body("plan_create_permit", Method::POST, all, write, State::On, create_permit)
        .write_body(
            "plan_update_permit",
            Method::PATCH,
            "/api/v1/site-logistics/projects/{project_id}/permits/{permit_id}",
            write,
            State::On,
            update_permit,
        )
        .write_body(
            "plan_transition_permit",
            Method::POST,
            "/api/v1/site-logistics/projects/{project_id}/permits/{permit_id}/transition",
            write,
            State::On,
            transition_permit,
        )
}

#[derive(Serialize)]
struct Steps {
    edit: Flag,
    frozen_fields: &'static [&'static str],
    delete: Flag,
    transitions: Moves,
}

#[derive(Serialize, FromRow)]
struct Permit {
    id: Id,
    transport_id: Option<Id>,
    #[sqlx(skip)]
    covers_transport_ids: Vec<String>,
    permit_kind: String,
    authority: String,
    reference: String,
    applied_on: Option<String>,
    valid_from: Option<String>,
    valid_to: Option<String>,
    allowed_windows: Stored<Value>,
    conditions: String,
    route_geojson: Option<Stored<Value>>,
    document_ref: Option<String>,
    authority_permit_id: Option<Id>,
    state: String,
    #[sqlx(skip)]
    can: Option<Steps>,
}

impl Permit {
    fn open(&self) -> bool {
        matches!(self.state.as_str(), "draft" | "applied")
    }

    fn allow(&mut self, write: bool) {
        if !json::truthy(&self.allowed_windows.0) {
            self.allowed_windows = Stored(json!([]));
        }
        let dated = self.valid_from.is_some() && self.valid_to.is_some();
        self.can = Some(Steps {
            edit: may(write),
            frozen_fields: if self.open() { &[] } else { FROZEN },
            delete: flag(write, (self.state == "granted").then_some("permit_frozen"), true),
            transitions: moves(PERMIT, &self.state, write, |target| {
                (target == "granted" && !dated).then_some("validity_required")
            }),
        });
    }
}

macro_rules! permits {
    ($rest:literal) => {
        concat!(
            "SELECT id, transport_id, permit_kind, authority, reference, applied_on::text AS applied_on, \
                    valid_from::text AS valid_from, valid_to::text AS valid_to, \
                    allowed_windows::text AS allowed_windows, conditions, route_geojson::text AS route_geojson, \
                    document_ref, authority_permit_id, state \
               FROM oe_site_logistics_transport_permit ",
            $rest
        )
    };
}

/// `permit_links`
async fn links(db: &mut PgConnection, project: &str, permit: &str) -> Result<Vec<String>, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT transport_id FROM oe_site_logistics_permit_transport WHERE project_id = $1 AND permit_id = $2",
    )
    .bind(project)
    .bind(permit)
    .fetch_all(db)
    .await?)
}

async fn list_permits(ctx: Ctx, user: Principal) -> Outcome {
    let write = ctx.holds(&user, "site_logistics.write")?;
    let project = ctx.project()?;
    let mut rows: Vec<Permit> = sqlx::query_as(permits!("WHERE project_id = $1 ORDER BY valid_to"))
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    for row in &mut rows {
        row.covers_transport_ids = links(&mut db, project, &row.id.0).await?;
        row.allow(write);
    }
    page(rows, may(write))
}

#[derive(Debug, Clone, Serialize)]
struct Window {
    weekdays: Vec<i64>,
    from: String,
    to: String,
}

/// `HH:MM` of a day.
fn clock(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let digits = |part: &str, most: u32| {
        (part.len() == 2 && part.bytes().all(|b| b.is_ascii_digit()))
            .then(|| part.parse::<u32>().ok())
            .flatten()
            .is_some_and(|number| number <= most)
    };
    let (hours, minutes) = text.split_once(':')?;
    (digits(hours, 23) && digits(minutes, 59)).then(|| text.to_owned())
}

fn window(value: &Value) -> Option<Window> {
    let fields = value.as_object()?;
    if fields.keys().any(|key| !matches!(key.as_str(), "weekdays" | "from" | "to")) {
        return None;
    }
    let weekdays = match fields.get("weekdays") {
        None => (0..7).collect(),
        Some(sent) => {
            let days = sent.as_array().filter(|days| days.len() <= 7)?;
            days.iter().map(Value::as_i64).collect::<Option<Vec<_>>>()?
        }
    };
    Some(Window { weekdays, from: clock(fields.get("from")?)?, to: clock(fields.get("to")?)? })
}

/// The fields of a permit. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct PermitFields {
    transport_id: Option<Option<String>>,
    covers_transport_ids: Option<Option<Vec<String>>>,
    permit_kind: Option<Option<String>>,
    authority: Option<Option<String>>,
    reference: Option<Option<String>>,
    applied_on: Option<Option<String>>,
    valid_from: Option<Option<String>>,
    valid_to: Option<Option<String>>,
    allowed_windows: Option<Option<Vec<Window>>>,
    conditions: Option<Option<String>>,
    route_geojson: Option<Option<Record>>,
    document_ref: Option<Option<String>>,
    authority_permit_id: Option<Option<String>>,
}

impl Input for PermitFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "transport_id",
            "covers_transport_ids",
            "permit_kind",
            "authority",
            "reference",
            "applied_on",
            "valid_from",
            "valid_to",
            "allowed_windows",
            "conditions",
            "route_geojson",
            "document_ref",
            "authority_permit_id",
        ])?;
        Ok(Self {
            transport_id: fields.get("transport_id", id)?.sent(),
            covers_transport_ids: fields.get("covers_transport_ids", list(0, 200, id))?.sent(),
            permit_kind: fields.get("permit_kind", code)?.sent(),
            authority: fields.get("authority", stripped(0, 255))?.sent(),
            reference: fields.get("reference", stripped(0, 120))?.sent(),
            applied_on: fields.get("applied_on", date)?.sent(),
            valid_from: fields.get("valid_from", date)?.sent(),
            valid_to: fields.get("valid_to", date)?.sent(),
            allowed_windows: fields.get("allowed_windows", list(0, 50, window))?.sent(),
            conditions: fields.get("conditions", stripped(0, 10000))?.sent(),
            route_geojson: fields.get("route_geojson", oe_core::body::record)?.sent(),
            document_ref: fields.get("document_ref", stripped(0, 120))?.sent(),
            authority_permit_id: fields.get("authority_permit_id", id)?.sent(),
        })
    }
}

/// `_permit_checks` and `_windows`: the windows as they are stored.
async fn checks(ctx: &Ctx, change: &mut Change, fields: &PermitFields) -> Result<Option<Vec<Window>>, Stop> {
    if let Some(kind) = &fields.permit_kind {
        let kind = kind.as_ref().ok_or(Stop::Forward("Python says that the catalogue has no such kind"))?;
        needed(&catalogue(ctx).await?, "permit_kinds", kind)?;
    }
    if fields.route_geojson.is_some() {
        return Err(Stop::Forward("a route on the site plan, or a JSON null Python writes"));
    }
    let transport = fields.transport_id.as_ref().and_then(Option::as_ref);
    linked(ctx, change, TRANSPORT, "transport_not_found", transport).await?;
    if fields.authority_permit_id.as_ref().is_some_and(Option::is_some) {
        return Err(Stop::Forward("a link to the permit register"));
    }
    let Some(windows) = &fields.allowed_windows else { return Ok(None) };
    let mut windows = windows.clone().ok_or(Stop::Forward("Python says that the windows are required"))?;
    for window in &mut windows {
        if window.weekdays.iter().any(|day| !(0..=6).contains(day)) {
            return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "window_invalid", ctx.language));
        }
        window.weekdays.sort_unstable();
        window.weekdays.dedup();
    }
    Ok(Some(windows))
}

fn ordered(ctx: &Ctx, row: &Permit) -> Result<(), Stop> {
    match (&row.valid_from, &row.valid_to) {
        (Some(from), Some(to)) if to < from => {
            Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "validity_invalid", ctx.language))
        }
        _ => Ok(()),
    }
}

/// `_set_links`
async fn set_links(ctx: &Ctx, change: &mut Change, permit: &str, sent: &[String]) -> Result<(), Stop> {
    let project = ctx.project()?;
    let mut wanted: Vec<&String> = Vec::new();
    for transport in sent {
        let found: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM oe_site_logistics_transport WHERE id = $1 AND project_id = $2")
                .bind(transport)
                .bind(project)
                .fetch_optional(change.db())
                .await?;
        if found.is_none() {
            return Err(planned(StatusCode::NOT_FOUND, "transport_not_found", ctx.language));
        }
        if !wanted.contains(&transport) {
            wanted.push(transport);
        }
    }
    sqlx::query("DELETE FROM oe_site_logistics_permit_transport WHERE project_id = $1 AND permit_id = $2")
        .bind(project)
        .bind(permit)
        .execute(change.db())
        .await?;
    for transport in wanted {
        sqlx::query(
            "INSERT INTO oe_site_logistics_permit_transport (id, created_at, updated_at, project_id, permit_id, \
             transport_id) VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4)",
        )
        .bind(new_id())
        .bind(project)
        .bind(permit)
        .bind(transport)
        .execute(change.db())
        .await?;
    }
    Ok(())
}

fn silent(change: Change, reply: Reply, history: History) -> Written {
    change.done(reply, history, Events::Silent("a permit publishes no event"))
}

async fn create_permit(ctx: Ctx, _: Principal, fields: PermitFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    start(&ctx, &mut change).await?;
    let kind = fields.permit_kind.clone().flatten();
    let kind = kind.ok_or(Stop::Forward("Python says that the catalogue has no such kind"))?;
    let windows = checks(&ctx, &mut change, &fields).await?.unwrap_or_default();
    let windows = serde_json::to_value(&windows).map_err(|_| Stop::Forward("windows that do not serialise"))?;
    let text = |value: Option<Option<String>>| value.map_or(Ok(String::new()), some);
    let mut row = Permit {
        id: Id(new_id()),
        transport_id: fields.transport_id.flatten().map(Id),
        covers_transport_ids: Vec::new(),
        permit_kind: kind,
        authority: text(fields.authority)?,
        reference: text(fields.reference)?,
        applied_on: fields.applied_on.flatten(),
        valid_from: fields.valid_from.flatten(),
        valid_to: fields.valid_to.flatten(),
        allowed_windows: Stored(windows),
        conditions: text(fields.conditions)?,
        route_geojson: None,
        document_ref: fields.document_ref.flatten(),
        authority_permit_id: None,
        state: "draft".to_owned(),
        can: None,
    };
    ordered(&ctx, &row)?;
    sqlx::query(
        "INSERT INTO oe_site_logistics_transport_permit (id, created_at, updated_at, project_id, transport_id, \
         permit_kind, authority, reference, applied_on, valid_from, valid_to, allowed_windows, conditions, \
         document_ref, state) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $7::text::date, $8::text::date, \
         $9::text::date, $10::text::json, $11, $12, $13)",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(row.transport_id.as_ref().map(|v| &v.0))
    .bind(&row.permit_kind)
    .bind(&row.authority)
    .bind(&row.reference)
    .bind(&row.applied_on)
    .bind(&row.valid_from)
    .bind(&row.valid_to)
    .bind(dumps(&row.allowed_windows.0))
    .bind(&row.conditions)
    .bind(&row.document_ref)
    .bind(&row.state)
    .execute(change.db())
    .await?;
    if let Some(sent) = fields.covers_transport_ids.flatten() {
        set_links(&ctx, &mut change, &row.id.0, &sent).await?;
    }
    let metadata = Map::from_iter([("kind".to_owned(), json!(row.permit_kind))]);
    let history = audit("logistics_permit", &row.id.0, "permit_created", metadata);
    row.covers_transport_ids = links(change.db(), project, &row.id.0).await?;
    row.allow(true);
    let reply = Reply::json(&row)?.created();
    Ok(silent(change, reply, history))
}

/// The permit of the path, locked until the change is done.
async fn permit(ctx: &Ctx, change: &mut Change) -> Result<Permit, Stop> {
    sqlx::query_as(permits!("WHERE id = $1 AND project_id = $2 FOR UPDATE"))
        .bind(ctx.id("permit_id")?)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| planned(StatusCode::NOT_FOUND, "permit_not_found", ctx.language))
}

async fn update_permit(ctx: Ctx, _: Principal, fields: PermitFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let mut row = permit(&ctx, &mut change).await?;
    let windows = checks(&ctx, &mut change, &fields).await?;
    let windows = match windows {
        Some(windows) => {
            Some(serde_json::to_value(&windows).map_err(|_| Stop::Forward("windows that do not serialise"))?)
        }
        None => None,
    };
    let held = links(change.db(), project, &row.id.0).await?;
    if !row.open() {
        let other = |sent: &Option<Option<String>>, held: Option<&String>| {
            sent.as_ref().is_some_and(|sent| sent.as_ref() != held)
        };
        let covers = fields.covers_transport_ids.as_ref().is_some_and(|sent| {
            let sent: std::collections::BTreeSet<&String> = sent.iter().flatten().collect();
            sent != held.iter().collect()
        });
        if covers
            || other(&fields.transport_id, row.transport_id.as_ref().map(|v| &v.0))
            || other(&fields.permit_kind, Some(&row.permit_kind))
            || other(&fields.valid_from, row.valid_from.as_ref())
            || other(&fields.valid_to, row.valid_to.as_ref())
            || windows.as_ref().is_some_and(|sent| *sent != row.allowed_windows.0)
        {
            return Err(Stop::Forward("Python names the frozen fields"));
        }
    }
    let mut update = Update::new("oe_site_logistics_transport_permit");
    let mut changed = Map::new();
    if let Some(value) = fields.transport_id {
        changed.insert("transport_id".to_owned(), json!(value));
        if value.as_ref() != row.transport_id.as_ref().map(|v| &v.0) {
            update.put("transport_id", value.clone(), "");
            row.transport_id = value.map(Id);
        }
    }
    for (column, value, held) in [
        ("permit_kind", fields.permit_kind, &mut row.permit_kind),
        ("authority", fields.authority, &mut row.authority),
        ("reference", fields.reference, &mut row.reference),
        ("conditions", fields.conditions, &mut row.conditions),
    ] {
        if let Some(value) = value {
            let value = some(value)?;
            changed.insert(column.to_owned(), json!(value));
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    for (column, value, held) in [
        ("applied_on", fields.applied_on, &mut row.applied_on),
        ("valid_from", fields.valid_from, &mut row.valid_from),
        ("valid_to", fields.valid_to, &mut row.valid_to),
    ] {
        if let Some(value) = value {
            changed.insert(column.to_owned(), json!(value));
            if value != *held {
                update.put(column, value.clone(), "::text::date");
                *held = value;
            }
        }
    }
    if let Some(value) = fields.document_ref {
        changed.insert("document_ref".to_owned(), json!(value));
        if value != row.document_ref {
            update.put("document_ref", value.clone(), "");
            row.document_ref = value;
        }
    }
    if fields.authority_permit_id.is_some() {
        // Only a null gets this far.
        changed.insert("authority_permit_id".to_owned(), Value::Null);
        if row.authority_permit_id.is_some() {
            update.put("authority_permit_id", None::<String>, "");
            row.authority_permit_id = None;
        }
    }
    if let Some(value) = windows {
        changed.insert("allowed_windows".to_owned(), value.clone());
        if value != row.allowed_windows.0 {
            update.put("allowed_windows", dumps(&value), "::text::json");
        }
        row.allowed_windows = Stored(value);
    }
    ordered(&ctx, &row)?;
    update.run(&row.id.0, change.db()).await?;
    if row.open()
        && let Some(Some(sent)) = &fields.covers_transport_ids
    {
        set_links(&ctx, &mut change, &row.id.0, sent).await?;
    }
    let history = audit("logistics_permit", &row.id.0, "permit_updated", changed);
    row.covers_transport_ids = links(change.db(), project, &row.id.0).await?;
    row.allow(true);
    let reply = Reply::json(&row)?;
    Ok(silent(change, reply, history))
}

pub struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target"])?;
        Ok(Self(fields.get("target", stripped(1, 30))?.required()?))
    }
}

async fn transition_permit(ctx: Ctx, _: Principal, to: Target, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let mut row = permit(&ctx, &mut change).await?;
    let Target(target) = to;
    let next = PERMIT.iter().find(|(from, _)| *from == row.state).map_or(&[][..], |(_, to)| *to);
    if !next.contains(&target.as_str()) {
        return Err(planned(StatusCode::CONFLICT, "invalid_transition", ctx.language));
    }
    if target == "granted" && (row.valid_from.is_none() || row.valid_to.is_none()) {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "validity_required", ctx.language));
    }
    if target == "applied" && row.applied_on.is_none() {
        row.applied_on = Some(site_today(&mut change, project).await?);
    }
    sqlx::query(
        "UPDATE oe_site_logistics_transport_permit SET state = $2, applied_on = $3::text::date, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&row.id.0)
    .bind(&target)
    .bind(&row.applied_on)
    .execute(change.db())
    .await?;
    let entry = Entry {
        from: Some(std::mem::replace(&mut row.state, target.clone())),
        to: Some(target),
        ..Entry::of(Activity {
            entity_type: "logistics_permit",
            entity_id: row.id.0.clone(),
            action: "permit_transition",
            module: Some(NAME),
            metadata: Map::new(),
        })
    };
    row.covers_transport_ids = links(change.db(), project, &row.id.0).await?;
    row.allow(true);
    let reply = Reply::json(&row)?;
    Ok(silent(change, reply, History::Full(Box::new(entry))))
}
