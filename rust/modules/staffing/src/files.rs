//! The personnel files of `StaffingService`: who is cleared to work, the lifecycle of a file, its
//! documents, the compliance matrix and what is coming up. Opening one file is a read that is written
//! down, which stays in Python.

use std::collections::{BTreeMap, HashMap};

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State,
    Stop, Update, Written, ask,
    body::{flag, id, one_of, stripped},
    catalogues, governance, moment, new_id,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::{Date, Month};

use crate::{
    HEALTH, KIND, NAMED,
    absence::{File, key_gate_dates, log, open},
    plan::flagged,
    positions::{entries, entry, words},
    write::{refuse, refused},
};

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/staffing/projects/{project_id}/", $path)
    };
}

const FILE_ROW: &str = "staffing_personnel_file";
const DOCUMENT: &str = "staffing_personnel_document";
const BASES: [&str; 5] = ["employee", "posted_worker", "contractor_staff", "consultant", "agency"];
const LAWFUL: [&str; 3] = ["contract", "legal_obligation", "legitimate_interest"];
/// A count over fewer people than this names them.
const SUMMARY_MIN_GROUP: usize = 5;
const STATES: [&str; 5] = ["valid", "expiring", "expired", "missing", "waived"];

// --- the staffing model of the plan ---

#[derive(FromRow)]
struct Plan {
    catalogue_source: String,
    catalogue_id: String,
    catalogue_version: i32,
    requires_accommodation: bool,
}

/// `require_plan` and `catalogue_for`.
async fn require_plan(ctx: &Ctx, db: &mut PgConnection) -> Result<(Value, bool), Stop> {
    let plan: Option<Plan> = sqlx::query_as(
        "SELECT catalogue_source, catalogue_id, catalogue_version, requires_accommodation FROM oe_staffing_plan \
          WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(db)
    .await?;
    let Some(plan) = plan else { return refuse(ctx, StatusCode::NOT_FOUND, "plan_missing") };
    let pin = catalogues::Pin {
        catalogue_source: plan.catalogue_source,
        catalogue_id: plan.catalogue_id,
        catalogue_version: plan.catalogue_version,
    };
    let body = catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    let model = serde_json::to_value(&*body).map_err(|_| Stop::Forward("a staffing model that cannot be read"))?;
    Ok((model, plan.requires_accommodation))
}

async fn today(db: &mut PgConnection) -> Result<Date, Stop> {
    Ok(sqlx::query_scalar("SELECT (now() AT TIME ZONE 'UTC')::date").fetch_one(db).await?)
}

// --- the validity of a document, `recompute_status` of the credentials module ---

#[derive(FromRow, Clone)]
struct Paper {
    id: String,
    file: String,
    kind: String,
    waived: bool,
    waiver_rationale: String,
    number_last4: Option<String>,
    recorded_by: Option<String>,
    verified_by: Option<String>,
    verified: Option<String>,
    fit_for_role: Option<String>,
    credential_id: Option<String>,
    held: bool,
    stored: Option<String>,
    issued_at: Option<Date>,
    valid_until: Option<Date>,
    notify: Option<i32>,
}

impl Paper {
    /// The status of the validity record on a day; `None` without a record.
    fn status(&self, on: Date) -> Option<String> {
        if !self.held {
            return None;
        }
        let stored = self.stored.as_deref().unwrap_or_default();
        if matches!(stored, "suspended" | "revoked") {
            return Some(stored.to_owned());
        }
        let status = match self.valid_until {
            Some(until) if on > until => "expired",
            Some(until) if (until - on).whole_days() <= i64::from(self.notify.unwrap_or(0).max(0)) => "expiring_soon",
            _ => "active",
        };
        Some(status.to_owned())
    }
}

/// Every document of the project with its validity record, by kind.
async fn papers(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Paper>, Stop> {
    Ok(sqlx::query_as(concat!(
        "SELECT d.id, d.personnel_file_id AS file, d.document_kind AS kind, d.waived, d.waiver_rationale, \
                d.number_last4, d.recorded_by, d.verified_by, replace(",
        moment!("d.verified_at"),
        ", 'Z', '+00:00') AS verified, d.fit_for_role, d.credential_id, c.id IS NOT NULL AS held, \
                c.status AS stored, c.issued_at, c.valid_until, c.notify_days_before AS notify \
           FROM oe_staffing_document d \
           LEFT JOIN oe_credentials_credential c ON c.id = d.credential_id AND c.project_id = d.project_id \
          WHERE d.project_id = $1 ORDER BY d.document_kind, d.id"
    ))
    .bind(ctx.project()?)
    .fetch_all(db)
    .await?)
}

// --- who is on the plan, `StaffingService.people` ---

#[derive(FromRow)]
struct Assigned {
    member: String,
    role_code: Option<String>,
    status: String,
    from_date: Date,
    to_date: Option<Date>,
    name: Option<String>,
}

#[derive(FromRow)]
struct Envelope {
    id: String,
    member: Option<String>,
    employment_basis: String,
    nationality_required: bool,
}

pub(crate) struct Person {
    pub member: String,
    name: Option<String>,
    file: Option<String>,
    roles: Vec<String>,
    start: Date,
    end: Option<Date>,
    confirmed: bool,
    required: Vec<String>,
    documents: HashMap<String, Paper>,
    missing: Vec<String>,
    expired: Vec<String>,
}

impl Person {
    pub fn cleared(&self) -> bool {
        self.missing.is_empty() && self.expired.is_empty()
    }
}

fn required_kinds(model: &Value, roles: &[String], basis: &str, nationality: bool) -> Vec<String> {
    let mut required: Vec<String> = Vec::new();
    for role in roles.iter().filter_map(|code| entry(model, "roles", code)) {
        for kind in words(role, "required_document_kinds") {
            if !required.iter().any(|known| known == kind) {
                required.push(kind.to_owned());
            }
        }
    }
    let extra = [(basis == "posted_worker", "a1_posting_certificate"), (nationality, "work_permit")];
    for (wanted, kind) in extra {
        if wanted && entry(model, "document_kinds", kind).is_some() && !required.iter().any(|known| known == kind) {
            required.push(kind.to_owned());
        }
    }
    required
}

/// Each person with a fill that has not ended, in the order of their first fill.
pub(crate) async fn people(ctx: &Ctx, db: &mut PgConnection, model: &Value) -> Result<Vec<Person>, Stop> {
    let project = ctx.project()?;
    let assigned: Vec<Assigned> = sqlx::query_as(
        "SELECT f.roster_member_id AS member, p.role_code, f.status, f.from_date, f.to_date, m.display_name AS name \
           FROM oe_staffing_fill f \
           LEFT JOIN oe_staffing_position p ON p.id = f.position_id AND p.project_id = f.project_id \
           LEFT JOIN oe_teams_roster_member m ON m.id = f.roster_member_id AND m.project_id = f.project_id \
          WHERE f.project_id = $1 AND f.status <> 'ended' AND f.roster_member_id IS NOT NULL \
          ORDER BY f.from_date, f.id",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let files = envelopes(ctx, db).await?;
    let papers = papers(ctx, db).await?;
    let today = today(db).await?;
    let mut order: Vec<&str> = Vec::new();
    let mut own: BTreeMap<&str, Vec<&Assigned>> = BTreeMap::new();
    for row in &assigned {
        let rows = own.entry(&row.member).or_default();
        if rows.is_empty() {
            order.push(&row.member);
        }
        rows.push(row);
    }
    let mut out = Vec::with_capacity(order.len());
    for member in order {
        let own = own.get(member).map_or(&[][..], Vec::as_slice);
        let file = files.iter().rev().find(|file| file.member.as_deref() == Some(member));
        let roles: Vec<String> = own.iter().filter_map(|row| row.role_code.clone()).collect();
        let basis = file.map_or("employee", |file| file.employment_basis.as_str());
        let required = required_kinds(model, &roles, basis, file.is_some_and(|file| file.nationality_required));
        let confirmed = own.iter().filter(|row| row.status == "confirmed").map(|row| row.from_date).min();
        let Some(start) = confirmed.or_else(|| own.iter().map(|row| row.from_date).min()) else { continue };
        let on = start.max(today);
        let documents: HashMap<String, Paper> = papers
            .iter()
            .filter(|paper| file.is_some_and(|file| file.id == paper.file))
            .map(|paper| (paper.kind.clone(), paper.clone()))
            .collect();
        let (mut missing, mut expired) = (Vec::new(), Vec::new());
        for kind in &required {
            let paper = documents.get(kind);
            if paper.is_some_and(|paper| paper.waived) {
                continue;
            }
            match paper.and_then(|paper| paper.status(on)).as_deref() {
                None => missing.push(kind.clone()),
                Some("expired" | "revoked" | "suspended") => expired.push(kind.clone()),
                Some(_) => {}
            }
        }
        out.push(Person {
            member: member.to_owned(),
            name: own.first().and_then(|row| row.name.clone()),
            file: file.map(|file| file.id.clone()),
            roles,
            start,
            end: own.iter().filter_map(|row| row.to_date).max(),
            confirmed: confirmed.is_some(),
            required,
            documents,
            missing,
            expired,
        });
    }
    Ok(out)
}

async fn envelopes(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Envelope>, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, roster_member_id AS member, employment_basis, nationality_required FROM oe_staffing_file \
          WHERE project_id = $1 ORDER BY created_at, id",
    )
    .bind(ctx.project()?)
    .fetch_all(db)
    .await?)
}

// --- who may open a file, rule 13 ---

struct Caller<'a> {
    user: &'a str,
    read: bool,
    edit: bool,
    erase: bool,
}

impl<'a> Caller<'a> {
    fn of(ctx: &Ctx, user: &'a Principal) -> Result<Self, Stop> {
        Ok(Self {
            user: &user.id,
            read: ctx.holds(user, "staffing.personnel.read")?,
            edit: ctx.holds(user, "staffing.personnel.edit")?,
            erase: ctx.holds(user, "staffing.personnel.erase")?,
        })
    }

    /// Why this relationship does not open the file.
    fn refusal(&self, relation: Option<&str>, edit: bool) -> Option<&'static str> {
        match relation {
            Some("self") => edit.then_some("own_file_read_only"),
            Some(_) => {
                let held = if edit { self.edit } else { self.read };
                (!held).then_some("personnel_permission_missing")
            }
            None => Some("no_relationship_to_person"),
        }
    }
}

/// `self`, `area_owner`, `position_owner` or nothing.
async fn relation(
    ctx: &Ctx,
    caller: &Caller<'_>,
    member: Option<&str>,
    db: &mut PgConnection,
    model: Option<&governance::Catalogue>,
) -> Result<Option<&'static str>, Stop> {
    let project = ctx.project()?;
    if let Some(member) = member {
        let own: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_teams_roster_member WHERE id = $1 AND project_id = $2 AND user_id = $3)",
        )
        .bind(member)
        .bind(project)
        .bind(caller.user)
        .fetch_one(&mut *db)
        .await?;
        if own {
            return Ok(Some("self"));
        }
    }
    if let Some(model) = model
        && let Some(host) = model.host("staffing")
    {
        let area: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_governance_area WHERE project_id = $1 AND NOT retired \
              AND code = $2 AND $3 IN (owner_user_id, deputy_user_id))",
        )
        .bind(project)
        .bind(&host.area)
        .bind(caller.user)
        .fetch_one(&mut *db)
        .await?;
        if area {
            return Ok(Some("area_owner"));
        }
    }
    let Some(member) = member else { return Ok(None) };
    // Once no assignment runs, the managers of the ended ones remain.
    let manages: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_staffing_fill f JOIN oe_staffing_position p ON p.id = f.position_id \
          WHERE f.project_id = $1 AND f.roster_member_id = $2 AND p.owner_user_id = $3 \
            AND (f.status = 'confirmed' OR (f.status = 'ended' AND NOT EXISTS (\
                 SELECT 1 FROM oe_staffing_fill r JOIN oe_staffing_position q ON q.id = r.position_id \
                  WHERE r.project_id = $1 AND r.roster_member_id = $2 AND r.status = 'confirmed'))))",
    )
    .bind(project)
    .bind(member)
    .bind(caller.user)
    .fetch_one(db)
    .await?;
    Ok(manages.then_some("position_owner"))
}

// --- retention, rules 14 and 15 ---

fn add_months(day: Date, months: i64) -> Result<Date, Stop> {
    const ODD: Stop = Stop::Forward("a retention date out of range");
    let total = i64::from(u8::from(day.month())) - 1 + months;
    let year = i32::try_from(i64::from(day.year()) + total.div_euclid(12)).map_err(|_| ODD)?;
    let month = u8::try_from(total.rem_euclid(12) + 1).map_err(|_| ODD)?;
    let month = Month::try_from(month).map_err(|_| ODD)?;
    (1..=day.day().min(31)).rev().find_map(|last| Date::from_calendar_date(year, month, last).ok()).ok_or(ODD)
}

fn retention_end(
    rule: &Value,
    start: Option<Date>,
    end: Option<Date>,
    expiry: Option<Date>,
) -> Result<Option<Date>, Stop> {
    let by_document = rule.get("trigger").and_then(Value::as_str) == Some("document_expiry");
    let base = if by_document { expiry.or(end) } else { end };
    let Some(base) = base else { return Ok(None) };
    let months = rule.get("period_months").and_then(Value::as_i64);
    let months = months.ok_or(Stop::Forward("a retention rule without a period"))?;
    let mut due = add_months(base, months)?;
    let least = rule.get("min_months_from_start").and_then(Value::as_i64).filter(|months| *months != 0);
    if let (Some(least), Some(start)) = (least, start) {
        due = due.max(add_months(start, least)?);
    }
    Ok(Some(due))
}

struct Retention {
    due: Option<Date>,
    duty_running: bool,
}

/// `_retention`: what the rules of the file say now.
async fn retention(
    ctx: &Ctx,
    db: &mut PgConnection,
    model: &Value,
    file: &str,
    member: Option<&str>,
    ended_on: Option<Date>,
    today: Date,
) -> Result<Retention, Stop> {
    let documents: Vec<Paper> = papers(ctx, db).await?.into_iter().filter(|paper| paper.file == file).collect();
    let start: Option<Date> = match member {
        Some(member) => {
            sqlx::query_scalar(
                "SELECT min(from_date) FROM oe_staffing_fill WHERE project_id = $1 AND roster_member_id = $2",
            )
            .bind(ctx.project()?)
            .bind(member)
            .fetch_one(db)
            .await?
        }
        None => None,
    };
    let fallback = model.get("default_retention_rule").and_then(Value::as_str);
    let fallback = fallback.ok_or(Stop::Forward("a staffing model without a retention rule"))?;
    let rule_of = |kind: &str| {
        let kind = entry(model, "document_kinds", kind);
        kind.and_then(|kind| kind.get("retention_rule")).and_then(Value::as_str)
    };
    let (mut due, mut duty_running) = (None, false);
    for paper in &documents {
        let code = match entry(model, "document_kinds", &paper.kind) {
            Some(_) => rule_of(&paper.kind),
            None => Some(fallback),
        };
        if let Some(rule) = code.and_then(|code| entry(model, "retention_rules", code)) {
            due = due.max(retention_end(rule, start, ended_on, paper.valid_until)?);
        }
        // A statutory duty is only that of a kind the model knows.
        let duty = rule_of(&paper.kind).and_then(|code| entry(model, "retention_rules", code));
        if let Some(rule) = duty.filter(|rule| rule.get("legal_obligation") == Some(&Value::Bool(true))) {
            duty_running |= retention_end(rule, start, ended_on, paper.valid_until)?.is_none_or(|end| end > today);
        }
    }
    if documents.is_empty()
        && let Some(rule) = entry(model, "retention_rules", fallback)
    {
        due = retention_end(rule, start, ended_on, None)?;
    }
    Ok(Retention { due, duty_running })
}

fn transition_refusal(action: &str, status: &str) -> Option<&'static str> {
    match action {
        "end" => (status != "active").then_some("file_not_active"),
        "hold" if status == "retention_hold" => Some("already_in_state"),
        "hold" => (status != "ended").then_some("file_not_ended"),
        "release" => (status != "retention_hold").then_some("file_not_held"),
        _ if status == "anonymised" => Some("file_anonymised"),
        _ => (status == "retention_hold").then_some("retention_hold_active"),
    }
}

// --- one file, `file_view` ---

#[derive(FromRow)]
struct Header {
    id: String,
    member: Option<String>,
    employer_organisation: String,
    employment_basis: String,
    nationality_required: bool,
    lawful_basis: String,
    status: String,
    ended_on: Option<Date>,
    retention_due_at: Option<Date>,
    hold_rationale: String,
    held_by: Option<String>,
    anonymised: Option<String>,
    activity_counts: Option<String>,
    name: Option<String>,
}

/// The file of the project, locked until the change is in.
async fn header(ctx: &Ctx, db: &mut PgConnection, file: &str) -> Result<Header, Stop> {
    Ok(sqlx::query_as(concat!(
        "SELECT f.id, f.roster_member_id AS member, f.employer_organisation, f.employment_basis, \
                f.nationality_required, f.lawful_basis, f.status, f.ended_on, f.retention_due_at, f.hold_rationale, \
                f.held_by, replace(",
        moment!("f.anonymised_at"),
        ", 'Z', '+00:00') AS anonymised, f.activity_counts::text AS activity_counts, m.display_name AS name \
           FROM oe_staffing_file f \
           LEFT JOIN oe_teams_roster_member m ON m.id = f.roster_member_id AND m.project_id = f.project_id \
          WHERE f.id = $1 AND f.project_id = $2 FOR UPDATE OF f"
    ))
    .bind(file)
    .bind(ctx.project()?)
    .fetch_one(db)
    .await?)
}

fn verify_refusal(paper: Option<&Paper>, user: Option<&str>) -> Option<&'static str> {
    let Some(paper) = paper.filter(|paper| paper.credential_id.is_some()) else {
        return Some("document_without_validity");
    };
    if paper.verified.is_some() {
        Some("already_in_state")
    } else {
        (user.is_some() && paper.recorded_by.as_deref() == user).then_some("verifier_is_recorder")
    }
}

fn day(day: Option<Date>) -> Option<String> {
    day.map(|day| day.to_string())
}

fn document_views(
    model: &Value,
    documents: &[Paper],
    required: &[String],
    user: &str,
    editable: bool,
    today: Date,
) -> Vec<Value> {
    let mut kinds: Vec<&str> = required.iter().map(String::as_str).collect();
    for paper in documents {
        if !kinds.contains(&paper.kind.as_str()) {
            kinds.push(&paper.kind);
        }
    }
    kinds
        .into_iter()
        .map(|kind| {
            let paper = documents.iter().find(|paper| paper.kind == kind);
            let refused =
                if editable { verify_refusal(paper, Some(user)) } else { Some("personnel_permission_missing") };
            let special = entry(model, "document_kinds", kind)
                .and_then(|kind| kind.get("special_category"))
                .and_then(Value::as_bool)
                .unwrap_or(false);
            let held = paper.filter(|paper| paper.held);
            json!({
                "id": paper.map(|paper| &paper.id),
                "document_kind": kind,
                "required": required.iter().any(|known| known == kind),
                "status": paper.and_then(|paper| paper.status(today)),
                "issued_at": day(held.and_then(|paper| paper.issued_at)),
                "valid_until": day(held.and_then(|paper| paper.valid_until)),
                "number_last4": paper.and_then(|paper| paper.number_last4.as_ref()),
                "recorded_by": paper.and_then(|paper| paper.recorded_by.as_ref()),
                "verified_by": paper.and_then(|paper| paper.verified_by.as_ref()),
                "verified_at": paper.and_then(|paper| paper.verified.as_ref()),
                "waived": paper.is_some_and(|paper| paper.waived),
                "waiver_rationale": paper.map_or("", |paper| paper.waiver_rationale.as_str()),
                "fit_for_role": paper.filter(|_| kind == HEALTH).and_then(|paper| paper.fit_for_role.as_ref()),
                "special_category": special,
                "can": {"verify": flagged(refused, verify_refusal(paper, None))},
            })
        })
        .collect()
}

#[derive(FromRow)]
struct Trip {
    id: String,
    kind: String,
    from_place: String,
    to_place: String,
    depart_date: Date,
    return_date: Option<Date>,
    booking_ref: String,
    cost: Option<String>,
    currency: String,
    status: String,
    file: String,
}

impl Trip {
    fn view(&self) -> Value {
        json!({
            "id": self.id,
            "kind": self.kind,
            "from_place": self.from_place,
            "to_place": self.to_place,
            "depart_date": self.depart_date.to_string(),
            "return_date": day(self.return_date),
            "booking_ref": self.booking_ref,
            "cost": self.cost,
            "currency": self.currency,
            "status": self.status,
        })
    }

    fn mobilisation(&self) -> bool {
        self.kind == "mobilisation" && self.status != "cancelled"
    }
}

#[derive(FromRow)]
struct Leave {
    id: String,
    leave_type: String,
    from_date: Date,
    to_date: Date,
    status: String,
    approved_by: Option<String>,
    approved: Option<String>,
    file: String,
}

impl Leave {
    fn view(&self) -> Value {
        json!({
            "id": self.id,
            "leave_type": self.leave_type,
            "from_date": self.from_date.to_string(),
            "to_date": self.to_date.to_string(),
            "status": self.status,
            "approved_by": self.approved_by,
            "approved_at": self.approved,
        })
    }
}

async fn trips(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Trip>, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, kind, from_place, to_place, depart_date, return_date, booking_ref, cost::text AS cost, currency, \
                status, personnel_file_id AS file FROM oe_staffing_travel \
          WHERE project_id = $1 ORDER BY depart_date, created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(db)
    .await?)
}

async fn leaves(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Leave>, Stop> {
    Ok(sqlx::query_as(concat!(
        "SELECT id, leave_type, from_date, to_date, status, approved_by, replace(",
        moment!("approved_at"),
        ", 'Z', '+00:00') AS approved, personnel_file_id AS file FROM oe_staffing_leave \
          WHERE project_id = $1 ORDER BY from_date, created_at"
    ))
    .bind(ctx.project()?)
    .fetch_all(db)
    .await?)
}

#[derive(FromRow)]
struct Booking {
    id: String,
    room: String,
    accommodation: String,
    check_in: Date,
    check_out: Option<Date>,
    status: String,
}

async fn bookings(ctx: &Ctx, db: &mut PgConnection, member: &str) -> Result<Vec<Booking>, Stop> {
    Ok(sqlx::query_as(
        "SELECT b.id, r.label AS room, a.name AS accommodation, b.check_in, b.check_out, b.status \
           FROM oe_accommodation_booking b JOIN oe_accommodation_room r ON r.id = b.room_id \
           JOIN oe_accommodation_accommodation a ON a.id = r.accommodation_id \
          WHERE a.project_id = $1 AND b.roster_member_id = $2 ORDER BY b.check_in, b.id",
    )
    .bind(ctx.project()?)
    .bind(member)
    .fetch_all(db)
    .await?)
}

fn warning(code: &str, of: &str, detail: &str) -> Value {
    json!({"code": code, "ref": of, "severity": "warning", "detail": detail})
}

async fn file_view(ctx: &Ctx, caller: &Caller<'_>, db: &mut PgConnection, file: &str) -> Result<Value, Stop> {
    let (model, requires_accommodation) = require_plan(ctx, db).await?;
    let file = header(ctx, db, file).await?;
    let member = file.member.as_deref();
    let people = people(ctx, db, &model).await?;
    let person = people.iter().find(|person| Some(person.member.as_str()) == member);
    let travels: Vec<Trip> = trips(ctx, db).await?.into_iter().filter(|trip| trip.file == file.id).collect();
    let leaves: Vec<Leave> = leaves(ctx, db).await?.into_iter().filter(|leave| leave.file == file.id).collect();

    let mut warnings = Vec::new();
    let live = || travels.iter().filter(|trip| trip.status != "cancelled");
    if let Some(end) = person.and_then(|person| person.end) {
        let late = live().filter(|trip| trip.return_date.is_some_and(|back| back > end));
        warnings.extend(late.map(|trip| warning("travel_after_assignment", &trip.id, "")));
    }
    if file.status == "ended" && !live().any(|trip| trip.kind == "demobilisation") {
        warnings.push(warning("demobilisation_missing", "file", ""));
    }
    let gates = match member {
        Some(member) => key_gate_dates(ctx, member, db).await?,
        None => Vec::new(),
    };
    for leave in leaves.iter().filter(|leave| leave.status != "cancelled") {
        let within = |day: Date| leave.from_date <= day && day <= leave.to_date;
        let detail = if travels.iter().any(|trip| trip.mobilisation() && within(trip.depart_date)) {
            Some("mobilisation".to_owned())
        } else {
            gates.iter().find(|gate| within(**gate)).map(ToString::to_string)
        };
        if let Some(detail) = detail {
            warnings.push(warning("leave_conflicts_gate", &leave.id, &detail));
        }
    }
    let beds = match member {
        Some(member) => bookings(ctx, db, member).await?,
        None => Vec::new(),
    };
    if let (Some(member), Some(person)) = (member, person)
        && person.confirmed
        && requires_accommodation
        && !beds.iter().any(|bed| {
            !matches!(bed.status.as_str(), "cancelled" | "no_show")
                && bed.check_in <= person.start
                && bed.check_out.is_none_or(|out| person.start <= out)
        })
    {
        warnings.push(warning("no_accommodation", member, ""));
    }

    // Inside a change the one connection of the transaction is held already.
    let governed = governance::catalogue(ctx).await?;
    let relation = relation(ctx, caller, member, db, governed.as_deref()).await?;
    let mut why_not = caller.refusal(relation, true);
    let anonymised = file.status == "anonymised";
    if why_not.is_none() && anonymised {
        why_not = Some("file_anonymised");
    }
    let editable = why_not.is_none();
    let today = today(db).await?;
    let erase_refused = if caller.erase {
        let state = retention(ctx, db, &model, &file.id, member, file.ended_on, today).await?;
        transition_refusal("erase", &file.status)
            .or_else(|| state.duty_running.then_some("retention_obligation_active"))
    } else {
        Some("erase_permission_required")
    };
    let transition = |action: &str| {
        let by_state = transition_refusal(action, &file.status);
        flagged(why_not.or(by_state), by_state)
    };
    let documents: Vec<Paper> = papers(ctx, db).await?.into_iter().filter(|paper| paper.file == file.id).collect();
    let required = person.map_or(&[][..], |person| &person.required);
    let counts = match &file.activity_counts {
        Some(text) => serde_json::from_str(text).map_err(|_| Stop::Forward("counts that cannot be read"))?,
        None => Value::Null,
    };
    let counts = match counts {
        Value::Object(map) => Value::Object(map),
        _ => Value::Object(Map::new()),
    };
    let not_self = (relation != Some("self")).then_some("own_file_only");
    let accommodation: Vec<Value> = beds
        .iter()
        .map(|bed| {
            json!({
                "id": bed.id,
                "room": bed.room,
                "accommodation": bed.accommodation,
                "check_in": bed.check_in.to_string(),
                "check_out": day(bed.check_out),
                "status": bed.status,
            })
        })
        .collect();
    Ok(json!({
        "id": file.id,
        "roster_member_id": file.member,
        "name": file.name,
        "employer_organisation": file.employer_organisation,
        "employment_basis": file.employment_basis,
        "nationality_required": file.nationality_required,
        "lawful_basis": file.lawful_basis,
        "status": file.status,
        "ended_on": day(file.ended_on),
        "retention_due_at": day(file.retention_due_at),
        "hold_rationale": file.hold_rationale,
        "anonymised_at": file.anonymised,
        "activity_counts": counts,
        "roles": person.map_or(&[][..], |person| &person.roles),
        "start": person.map(|person| person.start.to_string()),
        "end": day(person.and_then(|person| person.end)),
        "cleared_to_work": person.map(Person::cleared),
        "missing": person.map_or(&[][..], |person| &person.missing),
        "expired": person.map_or(&[][..], |person| &person.expired),
        "documents": document_views(&model, &documents, required, caller.user, editable, today),
        "accommodation": accommodation,
        "travel": travels.iter().map(Trip::view).collect::<Vec<_>>(),
        "leave": leaves.iter().map(Leave::view).collect::<Vec<_>>(),
        "warnings": warnings,
        "can": {
            "edit": flagged(why_not, anonymised.then_some("file_anonymised")),
            "end": transition("end"),
            "hold": transition("hold"),
            "release": transition("release"),
            "erase": flagged(erase_refused, transition_refusal("erase", &file.status)),
            "export": flagged(not_self, not_self),
        },
        "can_edit": editable,
    }))
}

// --- the lists ---

async fn list_files(ctx: Ctx, user: Principal) -> Outcome {
    let caller = Caller::of(&ctx, &user)?;
    // Read before a connection is held: a second one taken beside it can starve the pool.
    let governed = governance::catalogue(&ctx).await?;
    let mut db = ctx.pool.acquire().await?;
    let (model, _) = require_plan(&ctx, &mut db).await?;
    let people = people(&ctx, &mut db, &model).await?;
    let files: Vec<(String, Option<String>, String, Option<String>)> = sqlx::query_as(
        "SELECT f.id, f.roster_member_id, f.status, m.display_name FROM oe_staffing_file f \
           LEFT JOIN oe_teams_roster_member m ON m.id = f.roster_member_id AND m.project_id = f.project_id \
          WHERE f.project_id = $1 ORDER BY f.created_at, f.id",
    )
    .bind(ctx.project()?)
    .fetch_all(&mut *db)
    .await?;
    let mut items = Vec::with_capacity(files.len());
    for (file, member, status, name) in &files {
        let person = people.iter().find(|person| Some(&person.member) == member.as_ref());
        let relation = relation(&ctx, &caller, member.as_deref(), &mut db, governed.as_deref()).await?;
        let refused = caller.refusal(relation, false);
        items.push(json!({
            "id": file,
            "roster_member_id": member,
            "name": name,
            "roles": person.map_or(&[][..], |person| &person.roles),
            "start": person.map(|person| person.start.to_string()),
            "end": day(person.and_then(|person| person.end)),
            "cleared_to_work": person.map(Person::cleared),
            "status": status,
            "can": {"open": flagged(refused, refused)},
            "can_open": refused.is_none(),
        }));
    }
    let mut candidates = Vec::new();
    for person in people.iter().filter(|person| person.file.is_none()) {
        let relation = relation(&ctx, &caller, Some(&person.member), &mut db, governed.as_deref()).await?;
        let refused = caller.refusal(relation, true);
        candidates.push(json!({
            "roster_member_id": person.member,
            "name": person.name,
            "roles": person.roles,
            "can": {"create_file": flagged(refused, refused)},
        }));
    }
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total, "candidates": candidates}))
}

/// `compliance_cell`: the state of one kind for one person.
fn cell(person: &Person, kind: &str, today: Date) -> (&'static str, Option<Option<i64>>) {
    let paper = person.documents.get(kind);
    if paper.is_none() && !person.required.iter().any(|known| known == kind) {
        return ("not_required", None);
    }
    if paper.is_some_and(|paper| paper.waived) {
        return ("waived", None);
    }
    match paper.and_then(|paper| paper.status(today)).as_deref() {
        None => ("missing", None),
        Some("expired" | "revoked" | "suspended") => ("expired", None),
        Some("expiring_soon") => {
            let until = paper.and_then(|paper| paper.valid_until);
            ("expiring", Some(until.map(|until| (until - today).whole_days())))
        }
        Some(_) => ("valid", None),
    }
}

/// Per kind, how many of the people whose rows are withheld stand in each state.
fn summary(people: &[&Person], kinds: &[&str], model: &Value, today: Date) -> Vec<Value> {
    let mut out = Vec::new();
    for kind in kinds {
        let special = entry(model, "document_kinds", kind).and_then(|kind| kind.get("special_category"));
        if special == Some(&Value::Bool(true)) {
            continue;
        }
        let mut counts = [0_usize; 5];
        for person in people {
            let state = cell(person, kind, today).0;
            if let Some(at) = STATES.iter().position(|known| *known == state) {
                counts[at] += 1;
            }
        }
        let required: usize = counts.iter().sum();
        if required < SUMMARY_MIN_GROUP {
            continue;
        }
        let uniform = counts.contains(&required);
        let mut row = json!({"document_kind": kind, "required": required, "uniform": uniform});
        if !uniform {
            for (name, count) in STATES.iter().zip(counts) {
                row[*name] = count.into();
            }
        }
        out.push(row);
    }
    out
}

async fn compliance(ctx: Ctx, user: Principal) -> Outcome {
    let caller = Caller::of(&ctx, &user)?;
    // Read before a connection is held: a second one taken beside it can starve the pool.
    let governed = governance::catalogue(&ctx).await?;
    let mut db = ctx.pool.acquire().await?;
    let (model, _) = require_plan(&ctx, &mut db).await?;
    let people = people(&ctx, &mut db, &model).await?;
    let today = today(&mut db).await?;
    let kinds: Vec<&str> = entries(&model, "document_kinds")
        .iter()
        .filter_map(|kind| kind.get("code").and_then(Value::as_str))
        .filter(|code| people.iter().any(|person| person.required.iter().any(|known| known == code)))
        .collect();
    let mut rows = Vec::with_capacity(people.len());
    let mut shown = false;
    let mut withheld = Vec::new();
    for person in &people {
        let relation = relation(&ctx, &caller, Some(&person.member), &mut db, governed.as_deref()).await?;
        let refused = caller.refusal(relation, false);
        let mut cells = Map::new();
        if refused.is_none() {
            shown = true;
            for kind in &kinds {
                let (state, days) = cell(person, kind, today);
                let mut found = json!({"state": state});
                if let Some(days) = days {
                    found["days"] = days.into();
                }
                cells.insert((*kind).to_owned(), found);
            }
        } else {
            withheld.push(person);
        }
        rows.push(json!({
            "roster_member_id": person.member,
            "name": person.name,
            "roles": person.roles,
            "file_id": person.file.as_ref().filter(|_| refused.is_none()),
            "cleared_to_work": person.cleared(),
            "cells": cells,
            "can": {"see_documents": flagged(refused, refused)},
        }));
    }
    let total = rows.len();
    let summary = summary(&withheld, &kinds, &model, today);
    let columns: &[&str] = if shown { &kinds } else { &[] };
    Reply::json(&json!({
        "document_kinds": columns,
        "items": rows,
        "total": total,
        "summary": summary,
        "summary_min_group": SUMMARY_MIN_GROUP,
        "offset": 0,
        "limit": total,
    }))
}

async fn upcoming(ctx: Ctx, user: Principal) -> Outcome {
    let days = ask::whole(&ctx, "days", 1, 365)?.unwrap_or(90);
    let caller = Caller::of(&ctx, &user)?;
    let governed = governance::catalogue(&ctx).await?;
    let mut db = ctx.pool.acquire().await?;
    let today = today(&mut db).await?;
    let files: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT f.id, f.roster_member_id, m.display_name FROM oe_staffing_file f \
           LEFT JOIN oe_teams_roster_member m ON m.id = f.roster_member_id AND m.project_id = f.project_id \
          WHERE f.project_id = $1 ORDER BY f.created_at, f.id",
    )
    .bind(ctx.project()?)
    .fetch_all(&mut *db)
    .await?;
    let mut names: HashMap<&str, Option<&str>> = HashMap::new();
    for (file, member, name) in &files {
        let relation = relation(&ctx, &caller, member.as_deref(), &mut db, governed.as_deref()).await?;
        if caller.refusal(relation, false).is_none() {
            names.insert(file, name.as_deref());
        }
    }
    let mut expiring = Vec::new();
    for paper in papers(&ctx, &mut db).await? {
        let (Some(name), Some(until), true) = (names.get(paper.file.as_str()), paper.valid_until, paper.held) else {
            continue;
        };
        let left = (until - today).whole_days();
        if left <= days {
            let bucket = if left <= 30 {
                30
            } else if left <= 60 {
                60
            } else {
                90
            };
            let row = json!({
                "file_id": paper.file,
                "name": name,
                "document_kind": paper.kind,
                "valid_until": until.to_string(),
                "days": left,
                "status": paper.status(today),
                "bucket": bucket,
            });
            expiring.push((left, row));
        }
    }
    expiring.sort_by_key(|row| row.0);
    let tagged = |mut view: Value, file: &str, name: Option<&str>| {
        view["file_id"] = file.into();
        view["name"] = name.into();
        view
    };
    let until = today.saturating_add(time::Duration::days(14));
    let mobilisations: Vec<Value> = trips(&ctx, &mut db)
        .await?
        .iter()
        .filter(|trip| trip.mobilisation() && today <= trip.depart_date && trip.depart_date <= until)
        .filter_map(|trip| names.get(trip.file.as_str()).map(|name| tagged(trip.view(), &trip.file, *name)))
        .collect();
    let leave: Vec<Value> = leaves(&ctx, &mut db)
        .await?
        .iter()
        .filter(|leave| matches!(leave.status.as_str(), "requested" | "approved") && leave.to_date >= today)
        .filter_map(|leave| names.get(leave.file.as_str()).map(|name| tagged(leave.view(), &leave.file, *name)))
        .collect();
    let expiring: Vec<Value> = expiring.into_iter().map(|row| row.1).collect();
    Reply::json(&json!({"expiring": expiring, "mobilisations": mobilisations, "leave": leave}))
}

// --- the lifecycle of a file ---

fn activity(what: &'static str, row: &str, action: &'static str, metadata: Map<String, Value>) -> Activity {
    Activity { entity_type: what, entity_id: row.to_owned(), action, module: Some("staffing"), metadata }
}

fn written(change: Change, reply: Reply, history: History) -> Written {
    change.done(reply, history, Events::Silent("staffing publishes nothing for these changes of a file"))
}

fn conflict_or_forbidden(ctx: &Ctx, reason: &str) -> Result<Stop, Stop> {
    let conflict = matches!(
        reason,
        "already_in_state"
            | "file_not_active"
            | "file_not_ended"
            | "file_not_held"
            | "file_anonymised"
            | "retention_hold_active"
            | "document_without_validity"
            | "verifier_is_recorder"
    );
    refused(ctx, if conflict { StatusCode::CONFLICT } else { StatusCode::FORBIDDEN }, reason, &[])
}

struct NewFile {
    member: String,
    employer: String,
    basis: String,
    nationality_required: bool,
    lawful_basis: String,
}

impl Input for NewFile {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&[
            "roster_member_id",
            "employer_organisation",
            "employment_basis",
            "nationality_required",
            "lawful_basis",
        ])?;
        Ok(Self {
            member: body.get("roster_member_id", id)?.required()?,
            employer: body.get("employer_organisation", stripped(0, 255))?.or(String::new())?,
            basis: body.get("employment_basis", one_of(&BASES))?.or("employee".to_owned())?,
            nationality_required: body.get("nationality_required", flag)?.or(false)?,
            lawful_basis: body.get("lawful_basis", one_of(&LAWFUL))?.or("contract".to_owned())?,
        })
    }
}

async fn create_file(ctx: Ctx, user: Principal, new: NewFile, mut change: Change) -> Result<Written, Stop> {
    let caller = Caller::of(&ctx, &user)?;
    require_plan(&ctx, change.db()).await?;
    let member: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_teams_roster_member WHERE id = $1 AND project_id = $2")
            .bind(&new.member)
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    if member.is_none() {
        return refuse(&ctx, StatusCode::NOT_FOUND, "roster_member_not_found");
    }
    let governed = governance::catalogue(&ctx).await?;
    let relation = relation(&ctx, &caller, Some(&new.member), change.db(), governed.as_deref()).await?;
    if let Some(reason) = caller.refusal(relation, true) {
        return Err(conflict_or_forbidden(&ctx, reason)?);
    }
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_staffing_file WHERE project_id = $1 AND roster_member_id = $2)",
    )
    .bind(ctx.project()?)
    .bind(&new.member)
    .fetch_one(change.db())
    .await?;
    if taken {
        return refuse(&ctx, StatusCode::CONFLICT, "file_exists");
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_staffing_file \
         (id, created_at, updated_at, project_id, roster_member_id, employer_organisation, employment_basis, \
          nationality_required, lawful_basis, status, hold_rationale, activity_counts) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, 'active', '', '{}'::json FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&new.member)
    .bind(&new.employer)
    .bind(&new.basis)
    .bind(new.nationality_required)
    .bind(&new.lawful_basis)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&file_view(&ctx, &caller, change.db(), &row).await?)?.created();
    let history = History::Rows(vec![activity(FILE_ROW, &row, "file_created", Map::new())]);
    Ok(written(change, reply, history))
}

struct FileChange {
    employer: Option<Option<String>>,
    basis: Option<Option<String>>,
    nationality_required: Option<Option<bool>>,
    lawful_basis: Option<Option<String>>,
}

impl Input for FileChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["employer_organisation", "employment_basis", "nationality_required", "lawful_basis"])?;
        Ok(Self {
            employer: body.get("employer_organisation", stripped(0, 255))?.sent(),
            basis: body.get("employment_basis", one_of(&BASES))?.sent(),
            nationality_required: body.get("nationality_required", flag)?.sent(),
            lawful_basis: body.get("lawful_basis", one_of(&LAWFUL))?.sent(),
        })
    }
}

/// The view after the change, and what is left behind.
async fn answer(
    ctx: &Ctx,
    caller: &Caller<'_>,
    mut change: Change,
    file: &str,
    history: History,
) -> Result<Written, Stop> {
    let reply = Reply::json(&file_view(ctx, caller, change.db(), file).await?)?;
    Ok(written(change, reply, history))
}

async fn update_file(ctx: Ctx, user: Principal, sent: FileChange, mut change: Change) -> Result<Written, Stop> {
    let empty: Vec<&str> = [
        ("employer_organisation", matches!(sent.employer, Some(None))),
        ("employment_basis", matches!(sent.basis, Some(None))),
        ("lawful_basis", matches!(sent.lawful_basis, Some(None))),
        ("nationality_required", matches!(sent.nationality_required, Some(None))),
    ]
    .into_iter()
    .filter_map(|(name, null)| null.then_some(name))
    .collect();
    if !empty.is_empty() {
        return Err(refused(&ctx, StatusCode::UNPROCESSABLE_ENTITY, "field_required", &empty)?);
    }
    let caller = Caller::of(&ctx, &user)?;
    let File { id, .. } = open(&ctx, &user, &mut change).await?;
    let old = header(&ctx, change.db(), &id).await?;
    if old.status == "anonymised" {
        return refuse(&ctx, StatusCode::CONFLICT, "file_anonymised");
    }
    let mut update = Update::new("oe_staffing_file");
    if let Some(Some(employer)) = sent.employer {
        update.set("employer_organisation", &old.employer_organisation, employer);
    }
    if let Some(Some(basis)) = sent.basis {
        update.set("employment_basis", &old.employment_basis, basis);
    }
    if let Some(Some(wanted)) = sent.nationality_required {
        update.set("nationality_required", &old.nationality_required, wanted);
    }
    if let Some(Some(lawful)) = sent.lawful_basis {
        update.set("lawful_basis", &old.lawful_basis, lawful);
    }
    update.run(&id, change.db()).await?;
    let history = History::Rows(vec![activity(FILE_ROW, &id, "file_updated", Map::new())]);
    answer(&ctx, &caller, change, &id, history).await
}

async fn end_file(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let caller = Caller::of(&ctx, &user)?;
    let File { id, member } = open(&ctx, &user, &mut change).await?;
    let old = header(&ctx, change.db(), &id).await?;
    if let Some(reason) = transition_refusal("end", &old.status) {
        return Err(conflict_or_forbidden(&ctx, reason)?);
    }
    let (model, _) = require_plan(&ctx, change.db()).await?;
    let today = today(change.db()).await?;
    let state = retention(&ctx, change.db(), &model, &id, member.as_deref(), Some(today), today).await?;
    let mut update = Update::new("oe_staffing_file");
    // One statement a step, as Python writes them.
    update.set("status", &old.status, "ended".to_owned());
    update.run(&id, change.db()).await?;
    let mut update = Update::new("oe_staffing_file");
    update.set("ended_on", &old.ended_on, Some(today));
    update.run(&id, change.db()).await?;
    let mut update = Update::new("oe_staffing_file");
    update.set("retention_due_at", &old.retention_due_at, state.due);
    update.run(&id, change.db()).await?;
    let mut metadata = Map::new();
    metadata.insert("retention_due_at".to_owned(), json!(day(state.due)));
    let history = History::Several(vec![
        log(&ctx, FILE_ROW, &id, old.status, "ended".to_owned(), "assignment ended")?,
        History::Rows(vec![activity(FILE_ROW, &id, "file_ended", metadata)]),
    ]);
    answer(&ctx, &caller, change, &id, history).await
}

struct Rationale(String);

impl Input for Rationale {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["rationale"])?;
        Ok(Self(body.get("rationale", stripped(1, 4000))?.required()?))
    }
}

async fn hold_file(ctx: Ctx, user: Principal, sent: Rationale, mut change: Change) -> Result<Written, Stop> {
    let caller = Caller::of(&ctx, &user)?;
    let File { id, .. } = open(&ctx, &user, &mut change).await?;
    let old = header(&ctx, change.db(), &id).await?;
    if let Some(reason) = transition_refusal("hold", &old.status) {
        return Err(conflict_or_forbidden(&ctx, reason)?);
    }
    let Rationale(rationale) = sent;
    let mut update = Update::new("oe_staffing_file");
    update.set("status", &old.status, "retention_hold".to_owned());
    update.run(&id, change.db()).await?;
    let mut update = Update::new("oe_staffing_file");
    update.set("hold_rationale", &old.hold_rationale, rationale.clone());
    update.set("held_by", &old.held_by, Some(user.id.clone()));
    update.run(&id, change.db()).await?;
    let held = History::Rows(vec![activity(FILE_ROW, &id, "file_held", Map::new())]).because(rationale);
    let moved = log(&ctx, FILE_ROW, &id, old.status, "retention_hold".to_owned(), "legal hold")?;
    answer(&ctx, &caller, change, &id, History::Several(vec![moved, held])).await
}

async fn release_file(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let caller = Caller::of(&ctx, &user)?;
    let File { id, .. } = open(&ctx, &user, &mut change).await?;
    let old = header(&ctx, change.db(), &id).await?;
    if let Some(reason) = transition_refusal("release", &old.status) {
        return Err(conflict_or_forbidden(&ctx, reason)?);
    }
    let mut update = Update::new("oe_staffing_file");
    update.set("status", &old.status, "ended".to_owned());
    update.run(&id, change.db()).await?;
    let mut update = Update::new("oe_staffing_file");
    update.set("hold_rationale", &old.hold_rationale, String::new());
    update.set("held_by", &old.held_by, None);
    update.run(&id, change.db()).await?;
    let history = History::Several(vec![
        log(&ctx, FILE_ROW, &id, old.status, "ended".to_owned(), "legal hold released")?,
        History::Rows(vec![activity(FILE_ROW, &id, "file_released", Map::new())]),
    ]);
    answer(&ctx, &caller, change, &id, history).await
}

// --- a document waived or verified ---

/// The one document of the view that the change was about.
async fn document_answer(
    ctx: &Ctx,
    caller: &Caller<'_>,
    mut change: Change,
    file: &str,
    kind: &str,
    history: History,
) -> Result<Written, Stop> {
    let mut view = file_view(ctx, caller, change.db(), file).await?;
    let documents = view.get_mut("documents").and_then(Value::as_array_mut);
    let found = documents.and_then(|documents| {
        let at = documents.iter().position(|row| row["document_kind"] == kind)?;
        Some(documents.swap_remove(at))
    });
    let found = found.ok_or(Stop::Forward("a document that is not in its own file"))?;
    Ok(written(change, Reply::json(&found)?, history))
}

async fn waive_document(ctx: Ctx, user: Principal, sent: Rationale, mut change: Change) -> Result<Written, Stop> {
    let caller = Caller::of(&ctx, &user)?;
    let kind = ctx.word("document_kind")?.to_owned();
    let File { id, .. } = open(&ctx, &user, &mut change).await?;
    if header(&ctx, change.db(), &id).await?.status == "anonymised" {
        return refuse(&ctx, StatusCode::CONFLICT, "file_anonymised");
    }
    let (model, _) = require_plan(&ctx, change.db()).await?;
    if entry(&model, "document_kinds", &kind).is_none() {
        return refuse(&ctx, StatusCode::UNPROCESSABLE_ENTITY, "document_kind_unknown");
    }
    let Rationale(rationale) = sent;
    let existing: Option<(String, bool)> = sqlx::query_as(
        "SELECT id, waived FROM oe_staffing_document WHERE project_id = $1 AND personnel_file_id = $2 \
            AND document_kind = $3 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(&id)
    .bind(&kind)
    .fetch_optional(change.db())
    .await?;
    let row = match existing {
        Some((_, true)) => return refuse(&ctx, StatusCode::CONFLICT, "already_in_state"),
        Some((row, false)) => row,
        None => {
            let row = new_id();
            sqlx::query(
                "INSERT INTO oe_staffing_document \
                 (id, created_at, updated_at, project_id, personnel_file_id, document_kind, waived, waiver_rationale) \
                 SELECT $1, t, t, $2, $3, $4, FALSE, '' FROM clock_timestamp() t",
            )
            .bind(&row)
            .bind(ctx.project()?)
            .bind(&id)
            .bind(&kind)
            .execute(change.db())
            .await?;
            row
        }
    };
    sqlx::query(
        "UPDATE oe_staffing_document SET waived = TRUE, waiver_rationale = $2, updated_at = clock_timestamp() \
          WHERE id = $1",
    )
    .bind(&row)
    .bind(&rationale)
    .execute(change.db())
    .await?;
    let history = History::Rows(vec![activity(DOCUMENT, &row, "document_waived", Map::new())]).because(rationale);
    document_answer(&ctx, &caller, change, &id, &kind, history).await
}

async fn verify_document(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let caller = Caller::of(&ctx, &user)?;
    let File { id, .. } = open(&ctx, &user, &mut change).await?;
    let document = ctx.id("document_id")?;
    let paper = papers(&ctx, change.db()).await?.into_iter().find(|paper| paper.id == document);
    let Some(paper) = paper.filter(|paper| paper.file == id) else {
        return refuse(&ctx, StatusCode::NOT_FOUND, "document_not_found");
    };
    if let Some(reason) = verify_refusal(Some(&paper), Some(&user.id)) {
        return Err(conflict_or_forbidden(&ctx, reason)?);
    }
    sqlx::query(
        "UPDATE oe_staffing_document SET verified_by = $2, verified_at = t, updated_at = t \
           FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(&paper.id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let history = History::Rows(vec![activity(DOCUMENT, &paper.id, "document_verified", Map::new())]);
    document_answer(&ctx, &caller, change, &id, &paper.kind, history).await
}

pub fn declare(module: Module) -> Module {
    // The file itself decides who may open or change it.
    let read = Access::Project { permission: Some("staffing.read"), rule: Rule::Shared };
    let files = at!("personnel-files");
    let file = at!("personnel-files/{file_id}");
    let verify = at!("personnel-files/{file_id}/documents/{document_id}/verify");
    let waive = at!("personnel-files/{file_id}/documents/{document_kind}/waive");
    module
        .get("list_files", files, read, State::On, list_files)
        .get("compliance", at!("compliance"), read, State::On, compliance)
        .get("upcoming", at!("upcoming"), read, State::On, upcoming)
        .reading(|ctx| ask::whole(ctx, "days", 1, 365).map(drop))
        .write_body("create_file", Method::POST, files, read, State::On, create_file)
        .write_body("update_file", Method::PATCH, file, read, State::On, update_file)
        .write("end_file", Method::POST, at!("personnel-files/{file_id}/end"), read, State::On, end_file)
        .write_body("hold_file", Method::POST, at!("personnel-files/{file_id}/hold"), read, State::On, hold_file)
        .write("release_file", Method::POST, at!("personnel-files/{file_id}/release"), read, State::On, release_file)
        .write("verify_document", Method::POST, verify, read, State::On, verify_document)
        .write_body("waive_document", Method::POST, waive, read, State::On, waive_document)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn date(year: i32, month: Month, day: u8) -> Date {
        Date::from_calendar_date(year, month, day).unwrap()
    }

    #[test]
    fn a_month_ends_where_the_calendar_does() {
        let end = add_months(date(2027, Month::January, 31), 1).unwrap();
        assert_eq!(end, date(2027, Month::February, 28));
        let next = add_months(date(2027, Month::November, 30), 3).unwrap();
        assert_eq!(next, date(2028, Month::February, 29));
    }
}
