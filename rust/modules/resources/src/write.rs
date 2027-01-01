//! What changes the register, its calendars and bookings. None of these keeps history or publishes
//! an event. Resources Python refuses as missing are left to it where it words that in the
//! user's language.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written,
    body::{Moment, amount, day, decimal, id, moment, one_of, record, stripped, text, whole},
    json::{dumps, merged},
    moment, new_id,
    num::Num,
    projects,
    stored::{failed, plain},
};
use serde_json::{Map, Value, json};
use sqlx::{AssertSqlSafe, FromRow, Postgres, QueryBuilder, postgres::PgRow};

use crate::{CertificationResponse, ResourceLinkResponse, SkillResponse, planning, reads, skill_response};

const CREATE: &str = "resources.create";
const UPDATE: &str = "resources.update";
const DELETE: &str = "resources.delete";
const ASSIGN: &str = "resources.assign";
const CONFIRM: &str = "resources.confirm_assignment";

const SKILL: &str = concat!("SELECT ", skill_response!(), "FROM oe_resources_skill t ");

const NO_SKILL: &str = "Skill not found";
const NO_WINDOW: &str = "Availability window not found";
const NO_CERTIFICATE: &str = "Certification not found";
const NO_LINK: &str = "Resource link not found";
const NO_RATE: &str = "Rate not found";
const NO_BOOKING: &str = "Assignment not found";
const NO_REQUEST: &str = "Resource request not found";

/// The register of the company and its catalogue.
fn register_routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the register of the company; Python checks the permission only",
    };
    let resource = "/api/v1/resources/resources/{resource_id}";
    let skill = "/api/v1/resources/skills/{skill_id}";
    let certificate = "/api/v1/resources/certifications/{cert_id}";
    let window = "/api/v1/resources/availability/{window_id}";
    let link = "/api/v1/resources/links/{link_id}";
    let skills = "/api/v1/resources/resources/{resource_id}/skills";
    let detach = "/api/v1/resources/resources/{resource_id}/skills/{skill_id}";
    module
        .write_body(
            "create_resource",
            Method::POST,
            "/api/v1/resources/resources/",
            of(CREATE),
            State::On,
            create_resource,
        )
        .write_body("update_resource", Method::PATCH, resource, of(UPDATE), State::On, update_resource)
        .write("delete_resource", Method::DELETE, resource, of(DELETE), State::On, delete_resource)
        .write_body("create_skill", Method::POST, "/api/v1/resources/skills/", of(CREATE), State::On, create_skill)
        .write_body("update_skill", Method::PATCH, skill, of(UPDATE), State::On, update_skill)
        .write("delete_skill", Method::DELETE, skill, of(DELETE), State::On, delete_skill)
        .write_body("attach_skill", Method::POST, skills, of(UPDATE), State::On, attach_skill)
        .write("detach_skill", Method::DELETE, detach, of(UPDATE), State::On, detach_skill)
        .write_body(
            "create_certification",
            Method::POST,
            "/api/v1/resources/certifications/",
            of(CREATE),
            State::On,
            create_certification,
        )
        .write_body("update_certification", Method::PATCH, certificate, of(UPDATE), State::On, update_certification)
        .write("delete_certification", Method::DELETE, certificate, of(DELETE), State::On, delete_certification)
        .write_body(
            "create_window",
            Method::POST,
            "/api/v1/resources/availability/",
            of(CREATE),
            State::On,
            create_window,
        )
        .write_body("update_window", Method::PATCH, window, of(UPDATE), State::On, update_window)
        .write("delete_window", Method::DELETE, window, of(DELETE), State::On, delete_window)
        .write_body("create_link", Method::POST, "/api/v1/resources/links/", of(CREATE), State::On, create_link)
        .write_body("update_link", Method::PATCH, link, of(UPDATE), State::On, update_link)
        .write("delete_link", Method::DELETE, link, of(DELETE), State::On, delete_link)
        .write_body("create_rate", Method::POST, "/api/v1/resources/rates/", of(CREATE), State::On, create_rate)
        .write("delete_rate", Method::DELETE, "/api/v1/resources/rates/{rate_id}", of(DELETE), State::On, delete_rate)
}

/// Bookings, requests and plans: each may belong to a project, which [`may_change`] asks about.
pub(crate) fn declare(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let booking = "/api/v1/resources/assignments/{assignment_id}";
    let complete = "/api/v1/resources/assignments/{assignment_id}/complete";
    let cancel = "/api/v1/resources/assignments/{assignment_id}/cancel";
    let curve = "/api/v1/resources/assignments/{assignment_id}/curve";
    let units = "/api/v1/resources/assignments/{assignment_id}/units";
    let request = "/api/v1/resources/requests/{request_id}";
    let scenario = "/api/v1/resources/portfolio/leveling/scenarios/{scenario_id}";
    register_routes(module)
        .write_body(
            "create_assignment",
            Method::POST,
            "/api/v1/resources/assignments/",
            of(ASSIGN),
            State::On,
            create_assignment,
        )
        .write("delete_assignment", Method::DELETE, booking, of(DELETE), State::On, delete_assignment)
        .write("complete_assignment", Method::POST, complete, of(ASSIGN), State::On, complete_assignment)
        .write("cancel_assignment", Method::POST, cancel, of(ASSIGN), State::On, cancel_assignment)
        .write_body("upsert_curve", Method::PUT, curve, of(UPDATE), State::On, upsert_curve)
        .write("delete_curve", Method::DELETE, curve, of(UPDATE), State::On, delete_curve)
        .write_body("set_assignment_units", Method::PATCH, units, of(UPDATE), State::On, set_units)
        .write_body("update_request", Method::PATCH, request, of(UPDATE), State::On, update_request)
        .write("delete_request", Method::DELETE, request, of(DELETE), State::On, delete_request)
        .write("levelling_scenario_delete", Method::DELETE, scenario, of(UPDATE), State::On, delete_scenario)
        .write(
            "levelling_scenario_undo",
            Method::POST,
            "/api/v1/resources/portfolio/leveling/scenarios/{scenario_id}/undo",
            of("schedule.update"),
            State::On,
            undo_scenario,
        )
        .write(
            "levelling_scenario_apply",
            Method::POST,
            "/api/v1/resources/portfolio/leveling/scenarios/{scenario_id}/apply",
            of("schedule.update"),
            State::On,
            apply_scenario,
        )
}

/// What a write is about, as far as access goes.
enum Of<'a> {
    /// A booking or request, with its project if it has one.
    Record(Option<&'a str>),
    /// A levelling: the project it is pinned to and those it moves.
    Plan(Option<&'a str>, &'a [&'a str]),
}

/// Who may change what belongs to a project. Every write of this module asks here.
async fn may_change(ctx: &Ctx, user: &Principal, of: Of<'_>) -> Result<(), Stop> {
    match of {
        Of::Record(Some(project)) => projects::check(&ctx.pool, project, user, Rule::Shared).await,
        Of::Record(None) => Ok(()),
        Of::Plan(pinned, affected) => {
            if let Some(project) = pinned
                && projects::check(&ctx.pool, project, user, Rule::Shared).await.is_err()
            {
                return Err(Stop::Forward("a scenario of a project the user may not open"));
            }
            if !user.is_admin() {
                let open: Vec<String> = sqlx::query_scalar(planning::OPEN)
                    .bind(affected)
                    .bind(&user.id)
                    .fetch_all(&ctx.pool)
                    .await
                    .map_err(failed)?;
                if !affected.iter().all(|project| open.iter().any(|id| id == project)) {
                    return Err(Stop::Forward("a plan that moves a project the user may not edit"));
                }
            }
            Ok(())
        }
    }
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    Ok(change.done(
        reply,
        History::Silent("the register keeps no history"),
        Events::Silent("nor does this change publish an event"),
    ))
}

fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

fn conflict(detail: String) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

fn invalid(detail: &str) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

/// The row as the read routes show it, from inside the change.
async fn row<T>(change: &mut Change, select: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let mut query = QueryBuilder::<Postgres>::new(select);
    query.push("WHERE t.id = ").push_bind(id.to_owned());
    query.build_query_as().fetch_one(change.db()).await.map_err(failed)
}

/// The row in the path, locked until the change is done; a refusal when there is none.
async fn locked(change: &mut Change, sql: &'static str, id: &str, what: &str) -> Result<(), Stop> {
    let found: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    found.map(drop).ok_or_else(|| missing(what))
}

/// Delete the row in the path, or say that there is none.
async fn remove(ctx: &Ctx, mut change: Change, sql: &'static str, key: &str, what: &str) -> Result<Written, Stop> {
    let gone = sqlx::query(sql).bind(ctx.id(key)?).execute(change.db()).await?.rows_affected();
    if gone == 0 {
        return Err(missing(what));
    }
    done(change, Reply::nothing())
}

/// A resource that is named. Python words its absence in the user's language.
async fn resource_is_there(change: &mut Change, id: &str) -> Result<(), Stop> {
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_resources_resource WHERE id = $1 FOR SHARE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    found.map(drop).ok_or(Stop::Forward("no such resource, which Python says in the user's language"))
}

// ── Values ──────────────────────────────────────────────────────────────

/// `str` with a pattern of fixed words, in a schema that strips.
fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 64)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// The shape of `\d{4}-\d{2}-\d{2}`. Python does not ask whether the day exists.
fn shaped(text: &str) -> bool {
    text.len() == 10
        && text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() })
}

/// A day as text, in a schema that strips.
fn iso(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| shaped(text))
}

/// The same in a schema that does not strip.
fn iso_as_sent(value: &Value) -> Option<String> {
    text(10, 10)(value).filter(|text| shaped(text))
}

/// `date`, kept as the text that was sent.
fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// `Decimal18_4` with `ge=0`.
fn money(value: &Value) -> Option<Num> {
    decimal(18, 4)(value).filter(|amount| !amount.is_negative())
}

fn shown(number: Option<Num>) -> Option<String> {
    number.map(|number| number.to_string())
}

fn or_empty(field: Field<String>) -> Result<String, Stop> {
    field.or(String::new())
}

const RESOURCE_TYPES: &[&str] = &["person", "crew", "equipment", "subcontractor"];
const RESOURCE_STATES: &[&str] = &["active", "inactive", "on_leave"];
const CATEGORIES: &[&str] = &["trade", "certification", "language", "other"];
const CERTIFICATE_STATES: &[&str] = &["valid", "expired", "revoked"];
const WINDOW_TYPES: &[&str] = &["available", "unavailable", "holiday", "sick"];
const LINK_TYPES: &[&str] = &["operator", "buddy", "crew_member"];
const BOOKING_STATES: &[&str] = &["proposed", "confirmed", "in_progress", "completed", "cancelled"];
const PRIORITIES: &[&str] = &["low", "med", "high", "critical"];
const REQUEST_STATES: &[&str] = &["open", "fulfilled", "cancelled"];

// ── Changes of the fields that were sent ────────────────────────────────

/// A value of a column that a change writes.
enum Cell {
    Text(Option<String>),
    Number(Option<Num>),
    Whole(Option<i64>),
    Time(Option<String>),
    Json(Option<String>),
}

/// The columns of a change with `exclude_unset`. Python writes every one that was sent, also with
/// the value it has.
#[derive(Default)]
pub struct Sets {
    cells: Vec<(&'static str, Cell)>,
    metadata: Option<Map<String, Value>>,
}

impl Sets {
    /// `null` says whether the column takes one; where it does not, Python fails in its own way.
    fn add<'a, T>(
        &mut self,
        fields: &Fields<'a>,
        name: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        cell: fn(Option<T>) -> Cell,
        null: bool,
    ) -> Result<(), Stop> {
        match fields.get(name, read)?.sent() {
            Some(None) if !null => return Err(Stop::Forward("a null for a column that takes none")),
            Some(value) => self.cells.push((name, cell(value))),
            None => {}
        }
        Ok(())
    }

    fn metadata(&mut self, fields: &Fields) -> Result<(), Stop> {
        match fields.get("metadata", record)?.sent() {
            Some(None) => return Err(Stop::Forward("a null for a column that takes none")),
            sent => self.metadata = sent.flatten(),
        }
        Ok(())
    }

    /// Write them to the row, which the handler has locked.
    async fn run(self, table: &'static str, id: &str, change: &mut Change) -> Result<(), Stop> {
        let mut cells = self.cells;
        if let Some(sent) = self.metadata {
            let sql = format!("SELECT COALESCE(metadata::text, 'null') FROM {table} WHERE id = $1");
            let stored: String = sqlx::query_scalar(AssertSqlSafe(sql)).bind(id).fetch_one(change.db()).await?;
            cells.push(("metadata", Cell::Json(Some(merged(&stored, sent)?))));
        }
        let mut update = Update::new(table);
        for (column, cell) in cells {
            match cell {
                Cell::Text(value) => update.put(column, value, ""),
                Cell::Number(value) => update.put(column, shown(value), "::text::numeric"),
                Cell::Whole(value) => update.put(column, value, ""),
                Cell::Time(value) => update.put(column, value, "::text::timestamptz"),
                Cell::Json(value) => update.put(column, value, "::text::json"),
            }
        }
        update.run(id, change.db()).await?;
        Ok(())
    }
}

fn instant(value: &Value) -> Option<String> {
    moment(value).map(|sent| sent.stored())
}

// ── Resources ───────────────────────────────────────────────────────────

pub struct NewResource {
    code: String,
    name: String,
    kind: String,
    home: Option<String>,
    contact: Option<String>,
    payroll: Option<String>,
    rate: Num,
    currency: String,
    capacity: Option<i64>,
    status: String,
    avatar: Option<String>,
    notes: String,
    metadata: Map<String, Value>,
}

impl Input for NewResource {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: fields.get("resource_type", word(RESOURCE_TYPES))?.or("person".to_owned())?,
            home: fields.get("home_project_id", id)?.optional(),
            contact: fields.get("contact_id", id)?.optional(),
            payroll: fields.get("payroll_ref", stripped(0, 100))?.optional().filter(|text| !text.is_empty()),
            rate: fields.get("default_cost_rate", money)?.or(Num::new(0, 0))?,
            currency: or_empty(fields.get("currency", stripped(0, 3))?)?,
            capacity: fields.get("capacity_percent", whole(0, 10_000))?.optional(),
            status: fields.get("status", word(RESOURCE_STATES))?.or("active".to_owned())?,
            avatar: fields.get("avatar_url", stripped(0, 1024))?.optional(),
            notes: or_empty(fields.get("notes", stripped(0, 5000))?)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_resource(_: Ctx, _: Principal, new: NewResource, mut change: Change) -> Result<Written, Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_resources_resource WHERE code = $1)")
        .bind(&new.code)
        .fetch_one(change.db())
        .await?;
    if taken {
        return Err(conflict(format!("Resource with code '{}' already exists", new.code)));
    }
    let (id, now) = (new_id(), change.now().await?);
    let metadata = Value::Object(new.metadata.clone());
    sqlx::query(
        "INSERT INTO oe_resources_resource (id, created_at, updated_at, code, name, resource_type, home_project_id, \
         contact_id, payroll_ref, default_cost_rate, currency, capacity_percent, status, avatar_url, notes, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9::text::numeric, $10, \
         $11, $12, $13, $14, $15::text::json)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.home)
    .bind(&new.contact)
    .bind(&new.payroll)
    .bind(new.rate.to_string())
    .bind(&new.currency)
    .bind(new.capacity)
    .bind(&new.status)
    .bind(&new.avatar)
    .bind(&new.notes)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "code": new.code,
        "name": new.name,
        "resource_type": new.kind,
        "home_project_id": new.home,
        "contact_id": new.contact,
        "payroll_ref": new.payroll,
        "default_cost_rate": new.rate,
        "currency": new.currency,
        "capacity_percent": new.capacity,
        "status": new.status,
        "avatar_url": new.avatar,
        "notes": new.notes,
        "metadata": metadata,
        "created_at": now,
        "updated_at": now,
    }))?;
    done(change, reply.ordered_as(&new.metadata)?.created())
}

pub struct ResourceSets(Sets);

impl Input for ResourceSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "code", stripped(1, 50), Cell::Text, false)?;
        sets.add(fields, "name", stripped(1, 255), Cell::Text, false)?;
        sets.add(fields, "resource_type", word(RESOURCE_TYPES), Cell::Text, false)?;
        sets.add(fields, "home_project_id", id, Cell::Text, true)?;
        sets.add(fields, "contact_id", id, Cell::Text, true)?;
        sets.add(fields, "payroll_ref", stripped(0, 100), Cell::Text, true)?;
        sets.add(fields, "default_cost_rate", money, Cell::Number, false)?;
        sets.add(fields, "currency", stripped(0, 3), Cell::Text, false)?;
        sets.add(fields, "capacity_percent", whole(0, 10_000), Cell::Whole, true)?;
        sets.add(fields, "status", word(RESOURCE_STATES), Cell::Text, false)?;
        sets.add(fields, "avatar_url", stripped(0, 1024), Cell::Text, true)?;
        sets.add(fields, "notes", stripped(0, 5000), Cell::Text, false)?;
        sets.metadata(fields)?;
        Ok(Self(sets))
    }
}

async fn update_resource(ctx: Ctx, _: Principal, new: ResourceSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("resource_id")?;
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_resources_resource WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    found.ok_or(Stop::Forward("no such resource, which Python says in the user's language"))?;
    new.0.run("oe_resources_resource", id, &mut change).await?;
    let saved: reads::Resource = row(&mut change, reads::RESOURCES, id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply)
}

async fn delete_resource(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("resource_id")?;
    let code: Option<String> = sqlx::query_scalar("SELECT code FROM oe_resources_resource WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    let code = code.ok_or(Stop::Forward("no such resource, which Python says in the user's language"))?;
    let worked: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_resources_assignment WHERE resource_id = $1 \
         AND status IN ('in_progress', 'completed')",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if worked > 0 {
        return Err(conflict(format!(
            "Resource {code} has {worked} worked assignment(s) and cannot be deleted. Set its status to inactive \
             instead."
        )));
    }
    sqlx::query("DELETE FROM oe_resources_resource WHERE id = $1").bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

// ── Skills ──────────────────────────────────────────────────────────────

pub struct NewSkill {
    code: String,
    name: String,
    category: String,
    description: String,
    metadata: Map<String, Value>,
}

impl Input for NewSkill {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 64))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            category: fields.get("category", word(CATEGORIES))?.or("trade".to_owned())?,
            description: or_empty(fields.get("description", stripped(0, 5000))?)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_skill(_: Ctx, _: Principal, new: NewSkill, mut change: Change) -> Result<Written, Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_resources_skill WHERE code = $1)")
        .bind(&new.code)
        .fetch_one(change.db())
        .await?;
    if taken {
        return Err(conflict(format!("Skill with code '{}' already exists", new.code)));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_resources_skill (id, created_at, updated_at, code, name, category, description, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.category)
    .bind(&new.description)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let saved: SkillResponse = row(&mut change, SKILL, &id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply.ordered_as(&new.metadata)?.created())
}

pub struct SkillSets(Sets);

impl Input for SkillSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "code", stripped(1, 64), Cell::Text, false)?;
        sets.add(fields, "name", stripped(1, 255), Cell::Text, false)?;
        sets.add(fields, "category", word(CATEGORIES), Cell::Text, false)?;
        sets.add(fields, "description", stripped(0, 5000), Cell::Text, false)?;
        sets.metadata(fields)?;
        Ok(Self(sets))
    }
}

async fn update_skill(ctx: Ctx, _: Principal, new: SkillSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("skill_id")?;
    locked(&mut change, "SELECT id FROM oe_resources_skill WHERE id = $1 FOR UPDATE", id, NO_SKILL).await?;
    new.0.run("oe_resources_skill", id, &mut change).await?;
    let saved: SkillResponse = row(&mut change, SKILL, id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply)
}

async fn delete_skill(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    remove(&ctx, change, "DELETE FROM oe_resources_skill WHERE id = $1", "skill_id", NO_SKILL).await
}

pub struct Attached {
    skill: String,
    level: String,
    acquired: Option<String>,
    expires: Option<String>,
    notes: String,
}

impl Input for Attached {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            skill: fields.get("skill_id", id)?.required()?,
            level: fields.get("level", one_of(&["basic", "competent", "expert"]))?.or("competent".to_owned())?,
            acquired: fields.get("acquired_at", iso_as_sent)?.optional(),
            expires: fields.get("expires_at", iso_as_sent)?.optional(),
            notes: or_empty(fields.get("notes", text(0, 2000))?)?,
        })
    }
}

#[derive(FromRow)]
struct Held {
    id: String,
    level: String,
    acquired_at: Option<String>,
    expires_at: Option<String>,
    notes: String,
}

async fn attach_skill(ctx: Ctx, _: Principal, new: Attached, mut change: Change) -> Result<Written, Stop> {
    let resource = ctx.id("resource_id")?;
    resource_is_there(&mut change, resource).await?;
    locked(&mut change, "SELECT id FROM oe_resources_skill WHERE id = $1 FOR SHARE", &new.skill, NO_SKILL).await?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT id, level, acquired_at, expires_at, notes FROM oe_resources_resource_skill \
         WHERE resource_id = $1 AND skill_id = $2 FOR UPDATE",
    )
    .bind(resource)
    .bind(&new.skill)
    .fetch_optional(change.db())
    .await?;
    let id = if let Some(held) = held {
        let mut update = Update::new("oe_resources_resource_skill");
        update.set("level", &held.level, new.level);
        update.set("acquired_at", &held.acquired_at, new.acquired);
        update.set("expires_at", &held.expires_at, new.expires);
        update.set("notes", &held.notes, new.notes);
        update.run(&held.id, change.db()).await?;
        held.id
    } else {
        let id = new_id();
        sqlx::query(
            "INSERT INTO oe_resources_resource_skill (id, created_at, updated_at, resource_id, skill_id, level, \
             acquired_at, expires_at, notes, metadata) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, '{}'::json FROM clock_timestamp() t",
        )
        .bind(&id)
        .bind(resource)
        .bind(&new.skill)
        .bind(&new.level)
        .bind(&new.acquired)
        .bind(&new.expires)
        .bind(&new.notes)
        .execute(change.db())
        .await?;
        id
    };
    let saved: reads::ResourceSkill = sqlx::query_as(AssertSqlSafe(format!("{} AND t.id = $2", reads::SKILLS_OF)))
        .bind(resource)
        .bind(&id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let reply = Reply::json(&saved)?;
    done(change, reply.created())
}

/// Python answers 204 also where there was nothing to take away.
async fn detach_skill(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    sqlx::query("DELETE FROM oe_resources_resource_skill WHERE resource_id = $1 AND skill_id = $2")
        .bind(ctx.id("resource_id")?)
        .bind(ctx.id("skill_id")?)
        .execute(change.db())
        .await?;
    done(change, Reply::nothing())
}

// ── Certifications ──────────────────────────────────────────────────────

/// `derive_certification_status`, on the day of UTC.
async fn derived(change: &mut Change, valid_until: Option<&str>, revoked: bool) -> Result<&'static str, Stop> {
    if revoked {
        return Ok("revoked");
    }
    let Some(sent) = valid_until else { return Ok("valid") };
    let Some(first) = sent.get(..10).filter(|first| shaped(first)) else {
        return Err(Stop::Forward("a stored day of another shape"));
    };
    if day(&Value::from(first)).is_none() {
        return Ok("valid");
    }
    let today: String = sqlx::query_scalar("SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
        .fetch_one(change.db())
        .await?;
    Ok(if first >= today.as_str() { "valid" } else { "expired" })
}

pub struct NewCertificate {
    resource: String,
    kind: String,
    number: Option<String>,
    issuer: Option<String>,
    issued: Option<String>,
    valid_until: Option<String>,
    url: Option<String>,
    status: String,
    notes: String,
    metadata: Map<String, Value>,
}

impl Input for NewCertificate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            resource: fields.get("resource_id", id)?.required()?,
            kind: fields.get("cert_type", stripped(1, 128))?.required()?,
            number: fields.get("cert_number", stripped(0, 128))?.optional(),
            issuer: fields.get("issued_by", stripped(0, 255))?.optional(),
            issued: fields.get("issue_date", iso)?.optional(),
            valid_until: fields.get("valid_until", iso)?.optional(),
            url: fields.get("document_url", stripped(0, 1024))?.optional(),
            status: fields.get("status", word(CERTIFICATE_STATES))?.or("valid".to_owned())?,
            notes: or_empty(fields.get("notes", stripped(0, 5000))?)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_certification(_: Ctx, _: Principal, new: NewCertificate, mut change: Change) -> Result<Written, Stop> {
    resource_is_there(&mut change, &new.resource).await?;
    let status = derived(&mut change, new.valid_until.as_deref(), new.status == "revoked").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_resources_certification (id, created_at, updated_at, resource_id, cert_type, cert_number, \
         issued_by, issue_date, valid_until, document_url, status, notes, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.resource)
    .bind(&new.kind)
    .bind(&new.number)
    .bind(&new.issuer)
    .bind(&new.issued)
    .bind(&new.valid_until)
    .bind(&new.url)
    .bind(status)
    .bind(&new.notes)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let saved: CertificationResponse = row(&mut change, reads::CERTIFICATIONS, &id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply.ordered_as(&new.metadata)?.created())
}

pub struct CertificateSets {
    sets: Sets,
    valid_until: Option<Option<String>>,
    status: Option<Option<String>>,
}

impl Input for CertificateSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "cert_type", stripped(1, 128), Cell::Text, false)?;
        sets.add(fields, "cert_number", stripped(0, 128), Cell::Text, true)?;
        sets.add(fields, "issued_by", stripped(0, 255), Cell::Text, true)?;
        sets.add(fields, "issue_date", iso, Cell::Text, true)?;
        sets.add(fields, "valid_until", iso, Cell::Text, true)?;
        sets.add(fields, "document_url", stripped(0, 1024), Cell::Text, true)?;
        sets.add(fields, "notes", stripped(0, 5000), Cell::Text, false)?;
        sets.metadata(fields)?;
        Ok(Self {
            sets,
            valid_until: fields.get("valid_until", iso)?.sent(),
            // A null is allowed: the status is derived in any case.
            status: fields.get("status", word(CERTIFICATE_STATES))?.sent(),
        })
    }
}

async fn update_certification(
    ctx: Ctx,
    _: Principal,
    mut new: CertificateSets,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("cert_id")?;
    let held: Option<(Option<String>, String)> =
        sqlx::query_as("SELECT valid_until, status FROM oe_resources_certification WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (valid_until, status) = held.ok_or_else(|| missing(NO_CERTIFICATE))?;
    let valid_until = new.valid_until.unwrap_or(valid_until);
    let revoked = new.status.unwrap_or(Some(status)).as_deref() == Some("revoked");
    let status = derived(&mut change, valid_until.as_deref(), revoked).await?;
    new.sets.cells.push(("status", Cell::Text(Some(status.to_owned()))));
    new.sets.run("oe_resources_certification", id, &mut change).await?;
    let saved: CertificationResponse = row(&mut change, reads::CERTIFICATIONS, id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply)
}

async fn delete_certification(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_resources_certification WHERE id = $1";
    remove(&ctx, change, sql, "cert_id", NO_CERTIFICATE).await
}

// ── Availability ────────────────────────────────────────────────────────

/// Python cannot compare a moment with a zone to one without.
async fn ends_too_soon(change: &mut Change, start: &Moment, end: &Moment) -> Result<bool, Stop> {
    let zoned = |sent: &Moment| sent.shown() == sent.stored();
    if zoned(start) != zoned(end) {
        return Err(Stop::Forward("one moment with a zone and one without"));
    }
    Ok(sqlx::query_scalar("SELECT $1::text::timestamptz <= $2::text::timestamptz")
        .bind(end.stored())
        .bind(start.stored())
        .fetch_one(change.db())
        .await?)
}

pub struct NewWindow {
    resource: String,
    kind: String,
    start: Moment,
    end: Moment,
    recurrence: Option<String>,
    note: String,
    metadata: Map<String, Value>,
}

impl Input for NewWindow {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            resource: fields.get("resource_id", id)?.required()?,
            kind: fields.get("window_type", word(WINDOW_TYPES))?.or("available".to_owned())?,
            start: fields.get("start_at", moment)?.required()?,
            end: fields.get("end_at", moment)?.required()?,
            recurrence: fields.get("recurrence_rule", stripped(0, 512))?.optional(),
            note: or_empty(fields.get("note", stripped(0, 2000))?)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_window(_: Ctx, _: Principal, new: NewWindow, mut change: Change) -> Result<Written, Stop> {
    resource_is_there(&mut change, &new.resource).await?;
    if ends_too_soon(&mut change, &new.start, &new.end).await? {
        return Err(invalid("end_at must be after start_at"));
    }
    let (id, now) = (new_id(), change.now().await?);
    let metadata = Value::Object(new.metadata);
    sqlx::query(
        "INSERT INTO oe_resources_availability_window (id, created_at, updated_at, resource_id, window_type, \
         start_at, end_at, recurrence_rule, note, metadata) VALUES ($1, $2::text::timestamptz, \
         $2::text::timestamptz, $3, $4, $5::text::timestamptz, $6::text::timestamptz, $7, $8, $9::text::json)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.resource)
    .bind(&new.kind)
    .bind(new.start.stored())
    .bind(new.end.stored())
    .bind(&new.recurrence)
    .bind(&new.note)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    // The moments as they were sent: Python does not read them back.
    let reply = Reply::json(&json!({
        "id": id,
        "resource_id": new.resource,
        "window_type": new.kind,
        "start_at": new.start.shown(),
        "end_at": new.end.shown(),
        "recurrence_rule": new.recurrence,
        "note": new.note,
        "metadata": metadata,
        "created_at": now,
        "updated_at": now,
    }))?;
    done(change, reply.created())
}

pub struct WindowSets(Sets);

impl Input for WindowSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "window_type", word(WINDOW_TYPES), Cell::Text, false)?;
        sets.add(fields, "start_at", instant, Cell::Time, false)?;
        sets.add(fields, "end_at", instant, Cell::Time, false)?;
        sets.add(fields, "recurrence_rule", stripped(0, 512), Cell::Text, true)?;
        sets.add(fields, "note", stripped(0, 2000), Cell::Text, false)?;
        sets.metadata(fields)?;
        Ok(Self(sets))
    }
}

async fn update_window(ctx: Ctx, _: Principal, new: WindowSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("window_id")?;
    let sql = "SELECT id FROM oe_resources_availability_window WHERE id = $1 FOR UPDATE";
    locked(&mut change, sql, id, NO_WINDOW).await?;
    new.0.run("oe_resources_availability_window", id, &mut change).await?;
    let saved: reads::Window = row(&mut change, reads::WINDOWS, id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply)
}

async fn delete_window(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_resources_availability_window WHERE id = $1";
    remove(&ctx, change, sql, "window_id", NO_WINDOW).await
}

// ── Links ───────────────────────────────────────────────────────────────

pub struct NewLink {
    primary: String,
    secondary: String,
    kind: String,
    notes: String,
    metadata: Map<String, Value>,
}

impl Input for NewLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            primary: fields.get("primary_resource_id", id)?.required()?,
            secondary: fields.get("secondary_resource_id", id)?.required()?,
            kind: fields.get("link_type", word(LINK_TYPES))?.or("buddy".to_owned())?,
            notes: or_empty(fields.get("notes", stripped(0, 2000))?)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_link(_: Ctx, _: Principal, new: NewLink, mut change: Change) -> Result<Written, Stop> {
    resource_is_there(&mut change, &new.primary).await?;
    resource_is_there(&mut change, &new.secondary).await?;
    if new.primary == new.secondary {
        return Err(invalid("Cannot link a resource to itself"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_resources_resource_link (id, created_at, updated_at, primary_resource_id, \
         secondary_resource_id, link_type, notes, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.primary)
    .bind(&new.secondary)
    .bind(&new.kind)
    .bind(&new.notes)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let saved: ResourceLinkResponse = row(&mut change, reads::LINKS, &id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply.ordered_as(&new.metadata)?.created())
}

pub struct LinkSets(Sets);

impl Input for LinkSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "link_type", word(LINK_TYPES), Cell::Text, false)?;
        sets.add(fields, "notes", stripped(0, 2000), Cell::Text, false)?;
        sets.metadata(fields)?;
        Ok(Self(sets))
    }
}

async fn update_link(ctx: Ctx, _: Principal, new: LinkSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("link_id")?;
    locked(&mut change, "SELECT id FROM oe_resources_resource_link WHERE id = $1 FOR UPDATE", id, NO_LINK).await?;
    new.0.run("oe_resources_resource_link", id, &mut change).await?;
    let saved: ResourceLinkResponse = row(&mut change, reads::LINKS, id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply)
}

async fn delete_link(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    remove(&ctx, change, "DELETE FROM oe_resources_resource_link WHERE id = $1", "link_id", NO_LINK).await
}

// ── Rates ───────────────────────────────────────────────────────────────

pub struct NewRate {
    resource: String,
    rate: Num,
    kind: String,
    from: String,
    to: Option<String>,
    currency: String,
}

impl Input for NewRate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["resource_id", "rate", "rate_type", "effective_from", "effective_to", "currency"])?;
        let price = |value: &Value| amount(value).filter(|rate| !rate.is_negative() && rate.places() <= 6);
        Ok(Self {
            resource: fields.get("resource_id", id)?.required()?,
            rate: fields.get("rate", price)?.or(Num::new(0, 0))?,
            kind: fields.get("rate_type", one_of(&["cost", "billing", "overtime"]))?.or("cost".to_owned())?,
            from: fields.get("effective_from", date)?.required()?,
            to: fields.get("effective_to", date)?.optional(),
            currency: or_empty(fields.get("currency", text(0, 3))?)?,
        })
    }
}

async fn create_rate(_: Ctx, _: Principal, new: NewRate, mut change: Change) -> Result<Written, Stop> {
    resource_is_there(&mut change, &new.resource).await?;
    if new.to.as_ref().is_some_and(|to| *to <= new.from) {
        return Err(invalid("effective_to must be after effective_from"));
    }
    let (id, now) = (new_id(), change.now().await?);
    sqlx::query(
        "INSERT INTO oe_resources_rate (id, created_at, updated_at, resource_id, rate, rate_type, effective_from, \
         effective_to, currency) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4::text::numeric, \
         $5, $6::text::date, $7::text::date, $8)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.resource)
    .bind(new.rate.to_string())
    .bind(&new.kind)
    .bind(&new.from)
    .bind(&new.to)
    .bind(&new.currency)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "resource_id": new.resource,
        "rate": new.rate.to_string(),
        "rate_type": new.kind,
        "effective_from": new.from,
        "effective_to": new.to,
        "currency": new.currency,
        "created_at": now,
        "updated_at": now,
    }))?;
    done(change, reply.created())
}

async fn delete_rate(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    remove(&ctx, change, "DELETE FROM oe_resources_rate WHERE id = $1", "rate_id", NO_RATE).await
}

// ── Bookings ────────────────────────────────────────────────────────────

pub struct NewBooking {
    resource: String,
    project: Option<String>,
    task: Option<String>,
    activity: Option<String>,
    work_order: Option<String>,
    start: Moment,
    end: Moment,
    allocation: i64,
    status: String,
    planned: Option<Num>,
    remaining: Option<Num>,
    actual: Option<Num>,
    priority: i64,
    cost: Num,
    currency: String,
    notes: String,
    metadata: Map<String, Value>,
}

impl Input for NewBooking {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            resource: fields.get("resource_id", id)?.required()?,
            project: fields.get("project_id", id)?.optional(),
            task: fields.get("task_id", id)?.optional(),
            activity: fields.get("activity_id", id)?.optional(),
            work_order: fields.get("work_order_id", stripped(0, 36))?.optional(),
            start: fields.get("start_at", moment)?.required()?,
            end: fields.get("end_at", moment)?.required()?,
            allocation: fields.get("allocation_percent", whole(0, 100))?.or(100)?,
            status: fields.get("status", word(BOOKING_STATES))?.or("proposed".to_owned())?,
            planned: fields.get("planned_effort_h", money)?.optional(),
            remaining: fields.get("remaining_effort_h", money)?.optional(),
            actual: fields.get("actual_override_h", money)?.optional(),
            priority: fields.get("priority", whole(1, 5))?.or(3)?,
            cost: fields.get("cost_rate", money)?.or(Num::new(0, 0))?,
            currency: or_empty(fields.get("currency", stripped(0, 3))?)?,
            notes: or_empty(fields.get("notes", stripped(0, 5000))?)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_assignment(ctx: Ctx, user: Principal, new: NewBooking, mut change: Change) -> Result<Written, Stop> {
    may_change(&ctx, &user, Of::Record(new.project.as_deref())).await?;
    if matches!(new.status.as_str(), "confirmed" | "in_progress") && !ctx.holds(&user, CONFIRM)? {
        return Err(Stop::Forward("a booking that only a confirmer may make, which Python refuses"));
    }
    resource_is_there(&mut change, &new.resource).await?;
    if ends_too_soon(&mut change, &new.start, &new.end).await? {
        return Err(invalid("end_at must be after start_at"));
    }
    let (id, now) = (new_id(), change.now().await?);
    let metadata = Value::Object(new.metadata);
    sqlx::query(
        "INSERT INTO oe_resources_assignment (id, created_at, updated_at, resource_id, project_id, task_id, \
         activity_id, work_order_id, start_at, end_at, allocation_percent, status, planned_effort_h, \
         remaining_effort_h, actual_override_h, priority, cost_rate, currency, notes, created_by, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8::text::timestamptz, \
         $9::text::timestamptz, $10, $11, $12::text::numeric, $13::text::numeric, $14::text::numeric, $15, \
         $16::text::numeric, $17, $18, $19, $20::text::json)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.resource)
    .bind(&new.project)
    .bind(&new.task)
    .bind(&new.activity)
    .bind(&new.work_order)
    .bind(new.start.stored())
    .bind(new.end.stored())
    .bind(new.allocation)
    .bind(&new.status)
    .bind(shown(new.planned))
    .bind(shown(new.remaining))
    .bind(shown(new.actual))
    .bind(new.priority)
    .bind(new.cost.to_string())
    .bind(&new.currency)
    .bind(&new.notes)
    .bind(&user.id)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "resource_id": new.resource,
        "project_id": new.project,
        "project_name": "",
        "task_id": new.task,
        "task_name": "",
        "activity_id": new.activity,
        "work_order_id": new.work_order,
        "start_at": new.start.shown(),
        "end_at": new.end.shown(),
        "allocation_percent": new.allocation,
        "status": new.status,
        "planned_effort_h": new.planned,
        "remaining_effort_h": new.remaining,
        "actual_override_h": new.actual,
        "effort": Value::Null,
        "priority": new.priority,
        "cost_rate": new.cost,
        "currency": new.currency,
        "notes": new.notes,
        "created_by": user.id,
        "metadata": metadata,
        "created_at": now,
        "updated_at": now,
    }))?;
    done(change, reply.created())
}

#[derive(FromRow)]
struct Booked {
    project_id: Option<String>,
    status: String,
    notes: String,
    units: Option<String>,
    unit_kind: String,
}

/// The booking in the path, locked, if the user may change what its project holds.
async fn booking(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Booked, Stop> {
    let found: Option<Booked> = sqlx::query_as(
        "SELECT project_id, status, notes, units::text AS units, unit_kind FROM oe_resources_assignment \
         WHERE id = $1 FOR UPDATE",
    )
    .bind(ctx.id("assignment_id")?)
    .fetch_optional(change.db())
    .await?;
    let found = found.ok_or_else(|| missing(NO_BOOKING))?;
    may_change(ctx, user, Of::Record(found.project_id.as_deref())).await?;
    Ok(found)
}

async fn answered_booking(mut change: Change, id: &str) -> Result<Written, Stop> {
    let saved: reads::Assignment = row(&mut change, reads::ASSIGNMENTS, id).await?;
    let reply = Reply::json(&saved)?;
    done(change, reply)
}

async fn delete_assignment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let held = booking(&ctx, &user, &mut change).await?;
    if held.status == "in_progress" {
        return Err(conflict(
            "An assignment in progress has been worked and cannot be deleted. Cancel it instead.".to_owned(),
        ));
    }
    if held.status == "completed" {
        return Err(conflict("A completed assignment is the record of work done and cannot be deleted.".to_owned()));
    }
    remove(&ctx, change, "DELETE FROM oe_resources_assignment WHERE id = $1", "assignment_id", NO_BOOKING).await
}

async fn complete_assignment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let ended = reads::moment_asked(&ctx, "actual_end")?;
    let held = booking(&ctx, &user, &mut change).await?;
    let id = ctx.id("assignment_id")?;
    if !matches!(held.status.as_str(), "confirmed" | "in_progress") {
        return Err(conflict(format!(
            "Cannot complete assignment in status '{}'; must be 'confirmed' or 'in_progress'",
            held.status
        )));
    }
    let mut update = Update::new("oe_resources_assignment");
    update.put("status", "completed", "");
    if let Some(ended) = ended {
        let early: bool =
            sqlx::query_scalar("SELECT $1::text::timestamptz <= start_at FROM oe_resources_assignment WHERE id = $2")
                .bind(ended)
                .bind(id)
                .fetch_one(change.db())
                .await?;
        if early {
            return Err(invalid("actual_end must be after the assignment start"));
        }
        update.put("end_at", ended, "::text::timestamptz");
    }
    update.run(id, change.db()).await?;
    answered_booking(change, id).await
}

async fn cancel_assignment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let reason = ctx.query("reason").unwrap_or_default();
    if reason.contains('\0') {
        return Err(Stop::Forward("a reason PostgreSQL cannot keep"));
    }
    let held = booking(&ctx, &user, &mut change).await?;
    let id = ctx.id("assignment_id")?;
    if held.status == "completed" {
        return Err(conflict("Cannot cancel a completed assignment".to_owned()));
    }
    if held.status != "cancelled" {
        let notes = if reason.is_empty() {
            held.notes
        } else {
            oe_core::text::py_strip(&format!("{}\nCANCELLED: {reason}", held.notes)).to_owned()
        };
        let mut update = Update::new("oe_resources_assignment");
        update.put("status", "cancelled", "");
        update.put("notes", notes, "");
        update.run(id, change.db()).await?;
    }
    answered_booking(change, id).await
}

// ── Loading curves and native units ─────────────────────────────────────

pub struct CurveSent {
    kind: String,
    weights: Vec<f64>,
}

impl Input for CurveSent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["curve_type", "manual_weights"])?;
        let number = |value: &Value| value.as_f64().filter(|number| plain(*number));
        let weights = |value: &Value| value.as_array()?.iter().map(number).collect::<Option<Vec<_>>>();
        let kinds = one_of(&["flat", "front_load", "back_load", "bell"]);
        Ok(Self {
            kind: fields.get("curve_type", kinds)?.or("flat".to_owned())?,
            weights: fields.get("manual_weights", weights)?.or(Vec::new())?,
        })
    }
}

async fn upsert_curve(ctx: Ctx, user: Principal, new: CurveSent, mut change: Change) -> Result<Written, Stop> {
    booking(&ctx, &user, &mut change).await?;
    let assignment = ctx.id("assignment_id")?;
    let held: Option<(String, String, String)> = sqlx::query_as(
        "SELECT id, curve_type, COALESCE(manual_weights::text, 'null') FROM oe_resources_assignment_curve \
         WHERE assignment_id = $1 FOR UPDATE",
    )
    .bind(assignment)
    .fetch_optional(change.db())
    .await?;
    let written = dumps(&Value::from(new.weights.clone()));
    if let Some((id, kind, weights)) = held {
        let weights: Vec<f64> =
            serde_json::from_str(&weights).map_err(|_| Stop::Forward("stored weights of another shape"))?;
        let mut update = Update::new("oe_resources_assignment_curve");
        update.set("curve_type", &kind, new.kind.clone());
        if weights != new.weights {
            update.put("manual_weights", written, "::text::json");
        }
        update.run(&id, change.db()).await?;
    } else {
        sqlx::query(
            "INSERT INTO oe_resources_assignment_curve (id, created_at, updated_at, assignment_id, curve_type, \
             manual_weights) SELECT $1, t, t, $2, $3, $4::text::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(assignment)
        .bind(&new.kind)
        .bind(written)
        .execute(change.db())
        .await?;
    }
    let (id, created, updated): (String, String, String) = sqlx::query_as(concat!(
        "SELECT id, ",
        moment!("created_at"),
        ", ",
        moment!("updated_at"),
        " FROM oe_resources_assignment_curve WHERE assignment_id = $1"
    ))
    .bind(assignment)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "assignment_id": assignment,
        "curve_type": new.kind,
        "manual_weights": new.weights,
        "created_at": created,
        "updated_at": updated,
    }))?;
    done(change, reply)
}

async fn delete_curve(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    booking(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_resources_assignment_curve WHERE assignment_id = $1")
        .bind(ctx.id("assignment_id")?)
        .execute(change.db())
        .await?;
    done(change, Reply::nothing())
}

pub struct UnitsSent {
    units: Option<Option<f64>>,
    kind: Option<String>,
}

impl Input for UnitsSent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["units", "unit_kind"])?;
        // Four places at most: PostgreSQL rounds more, and Python's float rounds them its own way.
        let units = |value: &Value| {
            value
                .as_f64()
                .filter(|n| n.is_sign_positive() && *n < 1e14 && plain(*n) && (n * 10_000.0).round() / 10_000.0 == *n)
        };
        let kinds = one_of(&["labor", "equipment", "material", "other"]);
        Ok(Self { units: fields.get("units", units)?.sent(), kind: fields.get("unit_kind", kinds)?.optional() })
    }
}

/// `float == Decimal` of Python, for a stored value of four places: only sixteenths can be equal.
fn unchanged(stored: Option<f64>, sent: Option<f64>) -> bool {
    match (stored, sent) {
        (None, None) => true,
        (Some(stored), Some(sent)) => stored == sent && (sent * 16.0).fract() == 0.0,
        _ => false,
    }
}

async fn set_units(ctx: Ctx, user: Principal, new: UnitsSent, mut change: Change) -> Result<Written, Stop> {
    let held = booking(&ctx, &user, &mut change).await?;
    let id = ctx.id("assignment_id")?;
    let stored: Option<f64> = held
        .units
        .as_deref()
        .map(str::parse)
        .transpose()
        .map_err(|_| Stop::Forward("stored units of another shape"))?;
    let mut update = Update::new("oe_resources_assignment");
    if let Some(sent) = new.units
        && !unchanged(stored, sent)
    {
        update.put("units", sent.map(|number| number.to_string()), "::text::numeric");
    }
    if let Some(kind) = &new.kind {
        update.set("unit_kind", &held.unit_kind, kind.clone());
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&json!({
        "assignment_id": id,
        "units": new.units.unwrap_or(stored),
        "unit_kind": new.kind.unwrap_or(held.unit_kind),
    }))?;
    done(change, reply)
}

// ── Requests ────────────────────────────────────────────────────────────

pub struct RequestSets(Sets);

impl Input for RequestSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "title", stripped(1, 500), Cell::Text, false)?;
        sets.add(fields, "description", stripped(0, 5000), Cell::Text, false)?;
        let skills = |value: &Value| {
            let ids = value.as_array()?.iter().map(id).collect::<Option<Vec<_>>>()?;
            Some(dumps(&Value::from(ids)))
        };
        sets.add(fields, "required_skills", skills, Cell::Json, false)?;
        sets.add(fields, "start_at", instant, Cell::Time, false)?;
        sets.add(fields, "end_at", instant, Cell::Time, false)?;
        sets.add(fields, "quantity", whole(1, 999), Cell::Whole, false)?;
        sets.add(fields, "priority", word(PRIORITIES), Cell::Text, false)?;
        sets.add(fields, "status", word(REQUEST_STATES), Cell::Text, false)?;
        sets.metadata(fields)?;
        Ok(Self(sets))
    }
}

/// The request in the path, locked, if the user may change what its project holds.
async fn request(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_resources_resource_request WHERE id = $1 FOR UPDATE")
            .bind(ctx.id("request_id")?)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(|| missing(NO_REQUEST))?;
    may_change(ctx, user, Of::Record(Some(&project))).await
}

async fn update_request(ctx: Ctx, user: Principal, new: RequestSets, mut change: Change) -> Result<Written, Stop> {
    request(&ctx, &user, &mut change).await?;
    let id = ctx.id("request_id")?;
    new.0.run("oe_resources_resource_request", id, &mut change).await?;
    let saved: reads::Request = row(&mut change, reads::REQUESTS, id).await?;
    let reply = Reply::json(&reads::skills_are_ids(vec![saved])?.pop())?;
    done(change, reply)
}

async fn delete_request(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    request(&ctx, &user, &mut change).await?;
    let sql = "DELETE FROM oe_resources_resource_request WHERE id = $1";
    remove(&ctx, change, sql, "request_id", NO_REQUEST).await
}

// ── Levelling scenarios ─────────────────────────────────────────────────

fn stored_record(text: &str) -> Result<Map<String, Value>, Stop> {
    match serde_json::from_str(text) {
        Ok(Value::Object(fields)) => Ok(fields),
        Ok(Value::Null) => Ok(Map::new()),
        _ => Err(Stop::Forward("stored planning data of another shape")),
    }
}

/// `datetime.isoformat()` of a stored instant, as a levelling keeps it.
macro_rules! isoformat {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            " AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')"
        )
    };
}
pub(crate) use isoformat;

const ACTIVITY_DATES: &str = "SELECT start_date, end_date FROM oe_schedule_activity WHERE id = $1 FOR UPDATE";
const BOOKING_DATES: &str = concat!(
    "SELECT ",
    isoformat!("start_at"),
    ", ",
    isoformat!("end_at"),
    " FROM oe_resources_assignment WHERE id = $1 FOR UPDATE"
);
const ACTIVITY_BACK: &str = "UPDATE oe_schedule_activity SET start_date = $2, end_date = $3, \
     updated_at = clock_timestamp() WHERE id = $1 AND (start_date, end_date) IS DISTINCT FROM ($2, $3)";
const BOOKING_BACK: &str = "UPDATE oe_resources_assignment SET start_at = $2::text::timestamptz, \
     end_at = $3::text::timestamptz, updated_at = clock_timestamp() \
     WHERE id = $1 AND (start_at, end_at) IS DISTINCT FROM ($2::text::timestamptz, $3::text::timestamptz)";

/// A text of one moved row. Python fails on a row that lacks it.
fn of_row<'a>(row: &'a Value, key: &str) -> Result<&'a str, Stop> {
    row.get(key).and_then(Value::as_str).ok_or(Stop::Forward("a moved row of another shape"))
}

/// The dates an applied levelling replaced, unless one of them was edited since.
async fn undo_scenario(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("scenario_id")?;
    let saved: Option<(String, String, String, String)> = sqlx::query_as(
        "SELECT status, COALESCE(params::text, 'null'), COALESCE(result::text, 'null'), \
         COALESCE(changes::text, 'null') FROM oe_resources_levelling_scenario WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (status, params, result, changes) = saved.ok_or(Stop::Forward("no such levelling scenario"))?;
    let (params, result, changes) = (stored_record(&params)?, stored_record(&result)?, stored_record(&changes)?);
    let (activities, bookings) =
        (planning::changed(&changes, "activities")?, planning::changed(&changes, "assignments")?);
    let mut affected: Vec<&str> = Vec::new();
    for moved in activities.iter().chain(bookings).chain(planning::changed(&result, "moves")?) {
        affected.extend(planning::named(moved.get("project_id"))?);
    }
    may_change(&ctx, &user, Of::Plan(planning::named(params.get("project_id"))?, &affected)).await?;
    if status != "applied" {
        return Err(Stop::Forward("only an applied scenario can be undone"));
    }
    let kinds = [(activities, ACTIVITY_DATES, ACTIVITY_BACK), (bookings, BOOKING_DATES, BOOKING_BACK)];
    // Every row is compared before the first one is put back.
    for (rows, dates, _) in kinds {
        for moved in rows {
            let row = of_row(moved, "id")?;
            if !oe_core::text::is_id(row) {
                return Err(Stop::Forward("a row id in another form"));
            }
            let now: Option<(String, String)> =
                sqlx::query_as(dates).bind(row).fetch_optional(change.db()).await.map_err(failed)?;
            let (start, end) = (of_row(moved, "new_start")?, of_row(moved, "new_end")?);
            if now.is_none_or(|now| now.0 != start || now.1 != end) {
                return Err(Stop::Forward("moved rows were changed after apply"));
            }
        }
    }
    for (rows, _, back) in kinds {
        for moved in rows {
            sqlx::query(back)
                .bind(of_row(moved, "id")?)
                .bind(of_row(moved, "old_start")?)
                .bind(of_row(moved, "old_end")?)
                .execute(change.db())
                .await?;
        }
    }
    sqlx::query(
        "UPDATE oe_resources_levelling_scenario SET status = 'undone', undone_by = $2, \
         undone_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = planning::scenario_after(&ctx, &user, change.db(), id).await?;
    done(change, reply)
}

/// Write the dates of a preview, unless the plan changed since it was made.
async fn apply_scenario(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("scenario_id")?;
    let saved: Option<(String, String, String, String, String)> = sqlx::query_as(
        "SELECT status, COALESCE(params::text, 'null'), COALESCE(result::text, 'null'), \
         COALESCE(changes::text, 'null'), base_hash FROM oe_resources_levelling_scenario WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (status, params, result, changes, hash) = saved.ok_or(Stop::Forward("no such levelling scenario"))?;
    let (params, result, changes) = (stored_record(&params)?, stored_record(&result)?, stored_record(&changes)?);
    let (activities, bookings) =
        (planning::changed(&changes, "activities")?, planning::changed(&changes, "assignments")?);
    let mut affected: Vec<&str> = Vec::new();
    for moved in activities.iter().chain(bookings).chain(planning::changed(&result, "moves")?) {
        affected.extend(planning::named(moved.get("project_id"))?);
    }
    may_change(&ctx, &user, Of::Plan(planning::named(params.get("project_id"))?, &affected)).await?;
    let refused = |code: &str, message: &str| -> Stop {
        Refusal::new(StatusCode::CONFLICT, json!({"code": code, "message": message})).into()
    };
    if status != "preview" {
        return Err(refused(&status, &format!("Scenario is {status}, only a preview can be applied")));
    }
    let plan = planning::plan::now(change.db(), &params).await?;
    if plan.hash != hash {
        return Err(refused("stale", "The plan changed after this preview was made. Run the preview again."));
    }
    let (activities, bookings) = plan.shifted(&ctx)?;
    for (rows, update) in [(&activities, ACTIVITY_BACK), (&bookings, BOOKING_BACK)] {
        for row in rows {
            sqlx::query(update).bind(&row.id).bind(&row.new_start).bind(&row.new_end).execute(change.db()).await?;
        }
    }
    sqlx::query(
        "UPDATE oe_resources_levelling_scenario SET status = 'applied', changes = $2::text::json, applied_by = $3, \
         applied_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(dumps(&json!({"activities": activities, "assignments": bookings})))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = planning::scenario_after(&ctx, &user, change.db(), id).await?;
    done(change, reply)
}

async fn delete_scenario(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let saved: Option<(String, String, String, String)> = sqlx::query_as(
        "SELECT status, COALESCE(params::text, 'null'), COALESCE(result::text, 'null'), \
         COALESCE(changes::text, 'null') FROM oe_resources_levelling_scenario WHERE id = $1 FOR UPDATE",
    )
    .bind(ctx.id("scenario_id")?)
    .fetch_optional(change.db())
    .await?;
    let (status, params, result, changes) = saved.ok_or(Stop::Forward("no such levelling scenario"))?;
    let (params, result, changes) = (stored_record(&params)?, stored_record(&result)?, stored_record(&changes)?);
    let mut affected: Vec<&str> = Vec::new();
    for kind in ["activities", "assignments"] {
        for moved in planning::changed(&changes, kind)? {
            affected.extend(planning::named(moved.get("project_id"))?);
        }
    }
    for moved in planning::changed(&result, "moves")? {
        affected.extend(planning::named(moved.get("project_id"))?);
    }
    may_change(&ctx, &user, Of::Plan(planning::named(params.get("project_id"))?, &affected)).await?;
    if status == "applied" {
        return Err(Stop::Forward("an applied scenario, which Python refuses to delete"));
    }
    sqlx::query("DELETE FROM oe_resources_levelling_scenario WHERE id = $1")
        .bind(ctx.id("scenario_id")?)
        .execute(change.db())
        .await?;
    done(change, Reply::empty())
}
