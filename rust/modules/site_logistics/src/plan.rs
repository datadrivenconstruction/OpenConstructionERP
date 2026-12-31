//! Plain registers of the logistics plan: areas, supply connections and the neighbourhood.

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, json,
    stored::{Id, Stored, failed},
    text,
};
use serde::{Serialize, ser::SerializeMap};
use serde_json::Value;
use sqlx::FromRow;

pub(crate) fn declare(module: Module) -> Module {
    let plan = Access::Project { permission: Some("site_logistics.read"), rule: Rule::Shared };
    module
        .get("list_areas", "/api/v1/site-logistics/projects/{project_id}/areas", plan, State::On, areas)
        .get("list_media", "/api/v1/site-logistics/projects/{project_id}/media", plan, State::On, media)
        .get(
            "get_neighbourhood",
            "/api/v1/site-logistics/projects/{project_id}/neighbourhood",
            plan,
            State::On,
            neighbourhood,
        )
        .get(
            "list_complaints",
            "/api/v1/site-logistics/projects/{project_id}/neighbour-issues",
            plan,
            State::On,
            complaints,
        )
        .get(
            "list_coordination",
            "/api/v1/site-logistics/projects/{project_id}/coordination",
            plan,
            State::On,
            coordination,
        )
}

/// Whether one move exists for the record now, whether it would pass, and why not.
#[derive(Debug, Clone, Copy, Serialize)]
pub(crate) struct Flag {
    allowed: bool,
    applies: bool,
    reason: Option<&'static str>,
}

pub(crate) fn flag(permitted: bool, reason: Option<&'static str>, applies: bool) -> Flag {
    if !permitted {
        return Flag { allowed: false, applies, reason: Some("permission_denied") };
    }
    Flag { allowed: applies && reason.is_none(), applies, reason }
}

pub(crate) fn may(permitted: bool) -> Flag {
    flag(permitted, None, true)
}

/// The states of a record and the steps each one allows.
pub(crate) type Machine = &'static [(&'static str, &'static [&'static str])];

pub(crate) const MEDIA: Machine = &[
    ("identified", &["requested"]),
    ("requested", &["offered", "identified"]),
    ("offered", &["contracted", "requested"]),
    ("contracted", &["connected"]),
    ("connected", &["disconnected"]),
    ("disconnected", &[]),
];

const COMPLAINT: Machine = &[
    ("received", &["acknowledged"]),
    ("acknowledged", &["action_taken", "closed"]),
    ("action_taken", &["closed"]),
    ("closed", &[]),
];

/// One flag per other state, in the order of the machine.
pub(crate) struct Moves(pub(crate) Vec<(&'static str, Flag)>);

impl Serialize for Moves {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (state, flag) in &self.0 {
            map.serialize_entry(state, flag)?;
        }
        map.end()
    }
}

pub(crate) fn moves(
    machine: Machine,
    state: &str,
    permitted: bool,
    guard: impl Fn(&str) -> Option<&'static str>,
) -> Moves {
    let next = machine.iter().find(|(from, _)| *from == state).map_or(&[][..], |(_, to)| *to);
    let flags = machine.iter().filter(|(target, _)| *target != state).map(|(target, _)| {
        if next.contains(target) {
            (*target, flag(permitted, guard(target), true))
        } else {
            (*target, flag(permitted, Some("invalid_transition"), false))
        }
    });
    Moves(flags.collect())
}

#[derive(Serialize)]
struct Add {
    create: Flag,
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
    can: Add,
}

fn page<T: Serialize>(items: Vec<T>, write: bool) -> Outcome {
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total, can: Add { create: may(write) } })
}

fn write(ctx: &Ctx, user: &Principal) -> Result<bool, Stop> {
    ctx.holds(user, "site_logistics.write")
}

#[derive(Serialize)]
pub(crate) struct Changes {
    edit: Flag,
    delete: Flag,
}

#[derive(Serialize, FromRow)]
pub(crate) struct Allocation {
    id: Id,
    site_area_id: Id,
    stage_id: Id,
    area_kind: String,
    allocated_m2: Money,
    use_note: String,
}

#[derive(Serialize, FromRow)]
pub(crate) struct Area {
    id: Id,
    code: String,
    name: String,
    area_kind: String,
    geometry: Option<Stored<Value>>,
    frame: String,
    area_m2: Option<Money>,
    area_m2_declared: Option<Money>,
    effective_m2: Option<Money>,
    geo_overlay_id: Option<Id>,
    takt_location_id: Option<Id>,
    owner_party: String,
    #[sqlx(skip)]
    allocations: Vec<Allocation>,
    #[sqlx(skip)]
    can: Option<Changes>,
}

async fn areas(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let write = write(&ctx, &user)?;
    let allocations: Vec<Allocation> = sqlx::query_as(
        "SELECT id, site_area_id, stage_id, area_kind, allocated_m2, use_note \
           FROM oe_site_logistics_area_allocation WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut rows: Vec<Area> = sqlx::query_as(
        "SELECT id, code, name, area_kind, geometry::text AS geometry, frame, area_m2, area_m2_declared, \
                coalesce(area_m2, area_m2_declared) AS effective_m2, geo_overlay_id, takt_location_id, owner_party \
           FROM oe_site_logistics_area WHERE project_id = $1 ORDER BY code",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for allocation in allocations {
        if let Some(area) = rows.iter_mut().find(|area| area.id.0 == allocation.site_area_id.0) {
            area.allocations.push(allocation);
        }
    }
    for area in &mut rows {
        area.can = Some(Changes { edit: may(write), delete: may(write) });
    }
    page(rows, write)
}

#[derive(Serialize)]
pub(crate) struct Steps {
    edit: Flag,
    delete: Flag,
    transitions: Moves,
}

#[derive(Serialize, FromRow)]
struct Medium {
    id: Id,
    media_kind: String,
    phase: String,
    provider_name: String,
    provider_vendor_id: Option<Id>,
    connection_point: String,
    connection_point_geometry: Option<Stored<Value>>,
    capacity_unit: String,
    available_capacity: Option<Money>,
    contracted_capacity: Option<Money>,
    application_ref: String,
    applied_on: Option<String>,
    promised_on: Option<String>,
    connected_on: Option<String>,
    document_ref: Option<String>,
    state: String,
    #[sqlx(skip)]
    can: Option<Steps>,
}

async fn media(ctx: Ctx, user: Principal) -> Outcome {
    let write = write(&ctx, &user)?;
    let mut rows: Vec<Medium> = sqlx::query_as(
        "SELECT id, media_kind, phase, provider_name, provider_vendor_id, connection_point, \
                connection_point_geometry::text AS connection_point_geometry, capacity_unit, available_capacity, \
                contracted_capacity, application_ref, applied_on::text AS applied_on, \
                promised_on::text AS promised_on, connected_on::text AS connected_on, document_ref, state \
           FROM oe_site_logistics_media WHERE project_id = $1 ORDER BY media_kind",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for row in &mut rows {
        let contracted = row.contracted_capacity.is_some();
        row.can = Some(Steps {
            edit: may(write),
            delete: may(write),
            transitions: moves(MEDIA, &row.state, write, |target| {
                (target == "contracted" && !contracted).then_some("contracted_capacity_required")
            }),
        });
    }
    page(rows, write)
}

#[derive(Serialize, FromRow)]
pub(crate) struct Complaint {
    pub(crate) id: Id,
    pub(crate) kind: String,
    pub(crate) reported_on: String,
    pub(crate) reporter: String,
    pub(crate) location: Option<Stored<Value>>,
    pub(crate) description: String,
    pub(crate) transport_id: Option<Id>,
    pub(crate) delivery_id: Option<Id>,
    pub(crate) response: String,
    pub(crate) response_due: Option<String>,
    pub(crate) owner_user_id: Option<Id>,
    pub(crate) state: String,
    overdue: bool,
    created_at: String,
    #[sqlx(skip)]
    can: Option<Steps>,
}

/// `overdue` is read against the day in UTC, and `created_at` as `datetime.isoformat` writes it.
macro_rules! complaint_rows {
    ($rest:literal) => {
        concat!(
            "SELECT id, kind, reported_on::text AS reported_on, reporter, location::text AS location, description, \
                    transport_id, delivery_id, response, response_due::text AS response_due, owner_user_id, state, \
                    coalesce(state = 'received' AND (now() AT TIME ZONE 'UTC')::date > response_due, false) \
                        AS overdue, \
                    replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                            '.000000+', '+') AS created_at \
               FROM oe_site_logistics_neighbour_issue ",
            $rest
        )
    };
}
pub(crate) use complaint_rows;

const COMPLAINTS: &str =
    complaint_rows!("WHERE project_id = $1 AND ($2::text IS NULL OR state = $2) ORDER BY reported_on DESC");

impl Complaint {
    /// What the caller may do with the record as it stands.
    pub(crate) fn allow(&mut self, write: bool) {
        let answered = !text::py_strip(&self.response).is_empty();
        self.can = Some(Steps {
            edit: flag(write, (self.state == "closed").then_some("complaint_closed"), true),
            delete: may(write),
            transitions: moves(COMPLAINT, &self.state, write, |target| {
                (matches!(target, "action_taken" | "closed") && !answered).then_some("response_required")
            }),
        });
    }
}

async fn complaints(ctx: Ctx, user: Principal) -> Outcome {
    let write = write(&ctx, &user)?;
    let state = ctx.query("state");
    if state.is_some_and(|state| state.chars().count() > 20) {
        return Err(Stop::Forward("a state too long to ask for"));
    }
    let mut rows: Vec<Complaint> =
        sqlx::query_as(COMPLAINTS).bind(ctx.project()?).bind(state).fetch_all(&ctx.pool).await.map_err(failed)?;
    for row in &mut rows {
        row.allow(write);
    }
    page(rows, write)
}

#[derive(Serialize)]
pub(crate) struct Entry<T: Serialize> {
    #[serde(flatten)]
    row: T,
    can: Changes,
}

impl<T: Serialize> Entry<T> {
    pub(crate) fn of(row: T, write: bool) -> Self {
        Self { row, can: Changes { edit: may(write), delete: may(write) } }
    }
}

#[derive(Serialize, FromRow)]
pub(crate) struct Coordination {
    pub(crate) id: Id,
    pub(crate) entry_date: String,
    pub(crate) body: String,
    pub(crate) topic: String,
    pub(crate) outcome: String,
    pub(crate) next_action_due: Option<String>,
    pub(crate) correspondence_id: Option<Id>,
}

async fn coordination(ctx: Ctx, user: Principal) -> Outcome {
    let write = write(&ctx, &user)?;
    let rows: Vec<Coordination> = sqlx::query_as(
        "SELECT id, entry_date::text AS entry_date, body, topic, outcome, next_action_due::text AS next_action_due, \
                correspondence_id \
           FROM oe_site_logistics_coordination WHERE project_id = $1 ORDER BY entry_date DESC",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let rows = rows.into_iter().map(|row| Entry::of(row, write));
    page(rows.collect(), write)
}

#[derive(Serialize)]
struct Editable {
    edit: Flag,
}

#[derive(Serialize, FromRow)]
struct Neighbourhood {
    id: Option<Id>,
    zone_type: String,
    noise_limit_source: String,
    day_dba: Option<Money>,
    night_dba: Option<Money>,
    quiet_hours: Stored<Value>,
    site_traffic_routes: Option<Stored<Value>>,
    parking_note: String,
    municipality_contact: String,
    correspondence_thread_id: Option<Id>,
    #[sqlx(skip)]
    can: Option<Editable>,
}

async fn neighbourhood(ctx: Ctx, user: Principal) -> Outcome {
    let write = write(&ctx, &user)?;
    let row: Option<Neighbourhood> = sqlx::query_as(
        "SELECT id, zone_type, noise_limit_source, day_dba, night_dba, quiet_hours::text AS quiet_hours, \
                site_traffic_routes::text AS site_traffic_routes, parking_note, municipality_contact, \
                correspondence_thread_id \
           FROM oe_site_logistics_neighbourhood WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    // A project without a plan reads the defaults and no id.
    let mut plan = row.unwrap_or_else(|| Neighbourhood {
        id: None,
        zone_type: "mixed".to_owned(),
        noise_limit_source: String::new(),
        day_dba: None,
        night_dba: None,
        quiet_hours: Stored(Value::Null),
        site_traffic_routes: None,
        parking_note: String::new(),
        municipality_contact: String::new(),
        correspondence_thread_id: None,
        can: None,
    });
    if !json::truthy(&plan.quiet_hours.0) {
        plan.quiet_hours = Stored(Value::Array(Vec::new()));
    }
    plan.can = Some(Editable { edit: may(write) });
    #[derive(Serialize)]
    struct Answer {
        plan: Neighbourhood,
    }
    Reply::json(&Answer { plan })
}
