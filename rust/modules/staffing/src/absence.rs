//! Trips and leave of a person. The personnel file they hang on opens only for those who are responsible
//! for the person and hold the permission for it.

use std::{cmp::Ordering, sync::Arc};

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written,
    body::{amount, day, one_of, stripped},
    catalogues, governance, moment, new_id,
    num::Num,
    stored::failed,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;
use time::Date;

use crate::{
    KIND, NAMED,
    write::{FILE, done, refuse, refused},
};

macro_rules! of_file {
    ($path:literal) => {
        concat!("/api/v1/staffing/projects/{project_id}/personnel-files/{file_id}/", $path)
    };
}

const TRAVEL: &str = "staffing_travel";
const LEAVE: &str = "staffing_leave";
const KINDS: [&str; 4] = ["mobilisation", "rotation", "business", "demobilisation"];
/// From, to and the description of a move, `staffing/fsm.py`.
type Moves = [(&'static str, &'static str, &'static str); 4];
const TRAVEL_MOVES: Moves = [
    ("planned", "booked", "booked"),
    ("booked", "done", "travelled"),
    ("planned", "cancelled", "cancelled"),
    ("booked", "cancelled", "cancelled"),
];
const LEAVE_MOVES: Moves = [
    ("requested", "approved", "approved"),
    ("approved", "taken", "taken"),
    ("requested", "cancelled", "cancelled"),
    ("approved", "cancelled", "cancelled"),
];

const UNPROCESSABLE: StatusCode = StatusCode::UNPROCESSABLE_ENTITY;

// --- who may change a file ---

pub(crate) struct File {
    pub id: String,
    pub member: Option<String>,
}

/// Whether the user is responsible for the person: the line manager of a position, or the owner or the
/// deputy of the area that hosts staffing.
async fn responsible(ctx: &Ctx, user: &str, member: Option<&str>, change: &mut Change) -> Result<bool, Stop> {
    // Once no assignment runs, the managers of the ended ones remain.
    let manages: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_staffing_fill f JOIN oe_staffing_position p ON p.id = f.position_id \
          WHERE f.project_id = $1 AND f.roster_member_id = $2 AND p.owner_user_id = $3 \
            AND (f.status = 'confirmed' OR (f.status = 'ended' AND NOT EXISTS (\
                 SELECT 1 FROM oe_staffing_fill r JOIN oe_staffing_position q ON q.id = r.position_id \
                  WHERE r.project_id = $1 AND r.roster_member_id = $2 AND r.status = 'confirmed'))))",
    )
    .bind(ctx.project()?)
    .bind(member)
    .bind(user)
    .fetch_one(change.db())
    .await?;
    if manages {
        return Ok(true);
    }
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(false) };
    let Some(host) = model.host("staffing") else { return Ok(false) };
    let sql = "SELECT EXISTS (SELECT 1 FROM oe_governance_area WHERE project_id = $1 AND NOT retired \
                AND code = $2 AND $3 IN (owner_user_id, deputy_user_id))";
    Ok(sqlx::query_scalar(sql).bind(ctx.project()?).bind(&host.area).bind(user).fetch_one(change.db()).await?)
}

/// `open_file` for a change. The person a file is about reads it and never changes it.
pub(crate) async fn open(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<File, Stop> {
    let found: Option<(String, Option<String>, bool)> = sqlx::query_as(
        "SELECT f.id, f.roster_member_id, COALESCE(m.user_id = $3, FALSE) FROM oe_staffing_file f \
           LEFT JOIN oe_teams_roster_member m ON m.id = f.roster_member_id AND m.project_id = f.project_id \
          WHERE f.id = $1 AND f.project_id = $2",
    )
    .bind(ctx.id("file_id")?)
    .bind(ctx.project()?)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    let Some((id, member, own)) = found else {
        return refuse(ctx, StatusCode::NOT_FOUND, "file_not_found");
    };
    let reason = if own {
        "own_file_read_only"
    } else if !responsible(ctx, &user.id, member.as_deref(), change).await? {
        "no_relationship_to_person"
    } else if !ctx.holds(user, "staffing.personnel.edit")? {
        "personnel_permission_missing"
    } else {
        return Ok(File { id, member });
    };
    refuse(ctx, StatusCode::FORBIDDEN, reason)
}

/// A file that takes new records.
async fn open_for_new(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<File, Stop> {
    let file = open(ctx, user, change).await?;
    let status: String = sqlx::query_scalar("SELECT status FROM oe_staffing_file WHERE id = $1")
        .bind(&file.id)
        .fetch_one(change.db())
        .await?;
    if status == "anonymised" {
        return refuse(ctx, StatusCode::CONFLICT, "file_anonymised");
    }
    Ok(file)
}

// --- a change of state ---

/// The description of the move, or the refusal with what the state machine says about it.
fn moved(ctx: &Ctx, what: &str, moves: &Moves, from: &str, to: &str) -> Result<&'static str, Stop> {
    if from == to {
        return refuse(ctx, StatusCode::CONFLICT, "already_in_state");
    }
    if let Some((_, _, description)) = moves.iter().find(|row| row.0 == from && row.1 == to) {
        return Ok(*description);
    }
    let info = no_way(what, moves, from, to);
    let code = "invalid_transition";
    let key = format!("staffing.errors.{code}");
    let message = ctx.texts(FILE)?.say(&key, &[])?;
    let detail = json!({"code": code, "message_key": key, "message": message, "info": info});
    Err(Refusal::new(StatusCode::CONFLICT, detail).into())
}

fn no_way(what: &str, moves: &Moves, from: &str, to: &str) -> String {
    let mut allowed: Vec<&str> = moves.iter().filter(|row| row.0 == from).map(|row| row.1).collect();
    allowed.sort_unstable();
    let allowed = if allowed.is_empty() { "none".to_owned() } else { allowed.join(", ") };
    format!("Cannot transition {what} from '{from}' to '{to}'. Allowed: {allowed}.")
}

pub(crate) fn log(
    ctx: &Ctx,
    what: &'static str,
    row: &str,
    from: String,
    to: String,
    why: &str,
) -> Result<History, Stop> {
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), why.into());
    metadata.insert("project_id".to_owned(), ctx.project()?.into());
    let row =
        Activity { entity_type: what, entity_id: row.to_owned(), action: "status_changed", module: None, metadata };
    Ok(History::Moved { row, from, to })
}

fn done_after(change: Change, reply: Reply, moved: History, row: Activity) -> Written {
    let history = History::Several(vec![moved, History::Rows(vec![row])]);
    change.done(reply, history, Events::Silent("staffing publishes nothing for trips and leave"))
}

struct NewState(String);

impl Input for NewState {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["status"])?;
        // The refusal quotes the word as Python writes it, so an unusual one is Python's.
        let word = |value: &Value| {
            stripped(0, 20)(value).filter(|text| text.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'))
        };
        Ok(Self(body.get("status", word)?.required()?))
    }
}

// --- trips ---

struct Trip {
    kind: String,
    from_place: String,
    to_place: String,
    depart_date: Date,
    return_date: Option<Date>,
    booking_ref: String,
    cost: Option<Num>,
    currency: String,
}

impl Trip {
    /// `_travel_values`: what is wrong with the trip.
    fn fault(&self) -> Result<Option<&'static str>, Stop> {
        if let Some(cost) = self.cost {
            let most = Num::new(99_999_999_999_999, 2);
            if cost.is_negative()
                || cost.compare(most)? == Ordering::Greater
                || cost.compare(cost.round(2)?)? != Ordering::Equal
            {
                return Ok(Some("cost_invalid"));
            }
            if self.currency.is_empty() {
                return Ok(Some("currency_required"));
            }
            if self.currency.chars().count() != 3 || !self.currency.chars().all(char::is_alphabetic) {
                return Ok(Some("currency_invalid"));
            }
        }
        Ok(self.return_date.is_some_and(|back| back < self.depart_date).then_some("exit_before_entry"))
    }

    fn checked(&self, ctx: &Ctx) -> Result<(), Stop> {
        self.fault()?.map_or(Ok(()), |code| refuse(ctx, UNPROCESSABLE, code))
    }

    fn view(&self, id: &str, status: &str) -> Result<Reply, Stop> {
        Reply::json(&json!({
            "id": id,
            "kind": self.kind,
            "from_place": self.from_place,
            "to_place": self.to_place,
            "depart_date": self.depart_date.to_string(),
            "return_date": self.return_date.map(|day| day.to_string()),
            "booking_ref": self.booking_ref,
            "cost": self.cost.map(|cost| cost.to_string()),
            "currency": self.currency,
            "status": status,
        }))
    }
}

/// An amount with the digits it was sent with. An empty text is no amount.
fn cost(value: &Value) -> Option<Option<Num>> {
    match value {
        Value::String(text) if text.is_empty() => Some(None),
        Value::Number(number) if number.is_f64() => None,
        value => amount(value).filter(|number| number.places() <= 6).map(Some),
    }
}

impl Input for Trip {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&[
            "kind",
            "from_place",
            "to_place",
            "depart_date",
            "return_date",
            "booking_ref",
            "cost",
            "currency",
        ])?;
        Ok(Self {
            kind: body.get("kind", one_of(&KINDS))?.required()?,
            from_place: body.get("from_place", stripped(0, 120))?.or(String::new())?,
            to_place: body.get("to_place", stripped(0, 120))?.or(String::new())?,
            depart_date: body.get("depart_date", day)?.required()?,
            return_date: body.get("return_date", day)?.optional(),
            booking_ref: body.get("booking_ref", stripped(0, 64))?.or(String::new())?,
            cost: body.get("cost", cost)?.optional().flatten(),
            currency: body.get("currency", stripped(0, 3))?.or(String::new())?,
        })
    }
}

async fn create_travel(ctx: Ctx, user: Principal, new: Trip, mut change: Change) -> Result<Written, Stop> {
    let file = open_for_new(&ctx, &user, &mut change).await?;
    new.checked(&ctx)?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_staffing_travel \
         (id, created_at, updated_at, project_id, personnel_file_id, kind, from_place, to_place, depart_date, \
          return_date, booking_ref, cost, currency, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::numeric, $11, 'planned' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&file.id)
    .bind(&new.kind)
    .bind(&new.from_place)
    .bind(&new.to_place)
    .bind(new.depart_date)
    .bind(new.return_date)
    .bind(&new.booking_ref)
    .bind(new.cost.map(|cost| cost.to_string()))
    .bind(&new.currency)
    .execute(change.db())
    .await?;
    let reply = new.view(&row, "planned")?.created();
    Ok(done(change, reply, TRAVEL, &row, "travel_created"))
}

#[derive(sqlx::FromRow)]
struct Stored {
    id: String,
    kind: String,
    from_place: String,
    to_place: String,
    depart_date: Date,
    return_date: Option<Date>,
    booking_ref: String,
    cost: Option<Num>,
    currency: String,
    status: String,
}

async fn stored_trip(ctx: &Ctx, file: &File, change: &mut Change) -> Result<(Trip, String, String), Stop> {
    let found: Option<Stored> = sqlx::query_as(
        "SELECT id, kind, from_place, to_place, depart_date, return_date, booking_ref, cost::text AS cost, \
         currency, status FROM oe_staffing_travel \
         WHERE id = $1 AND project_id = $2 AND personnel_file_id = $3 FOR UPDATE",
    )
    .bind(ctx.id("travel_id")?)
    .bind(ctx.project()?)
    .bind(&file.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let Some(row) = found else {
        return refuse(ctx, StatusCode::NOT_FOUND, "travel_not_found");
    };
    let trip = Trip {
        kind: row.kind,
        from_place: row.from_place,
        to_place: row.to_place,
        depart_date: row.depart_date,
        return_date: row.return_date,
        booking_ref: row.booking_ref,
        cost: row.cost,
        currency: row.currency,
    };
    Ok((trip, row.id, row.status))
}

struct TripChange {
    kind: Option<Option<String>>,
    from_place: Option<Option<String>>,
    to_place: Option<Option<String>>,
    depart_date: Option<Option<Date>>,
    return_date: Option<Option<Date>>,
    booking_ref: Option<Option<String>>,
    cost: Option<Option<Num>>,
    currency: Option<Option<String>>,
}

impl Input for TripChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&[
            "kind",
            "from_place",
            "to_place",
            "depart_date",
            "return_date",
            "booking_ref",
            "cost",
            "currency",
        ])?;
        Ok(Self {
            kind: body.get("kind", one_of(&KINDS))?.sent(),
            from_place: body.get("from_place", stripped(0, 120))?.sent(),
            to_place: body.get("to_place", stripped(0, 120))?.sent(),
            depart_date: body.get("depart_date", day)?.sent(),
            return_date: body.get("return_date", day)?.sent(),
            booking_ref: body.get("booking_ref", stripped(0, 64))?.sent(),
            cost: body.get("cost", cost)?.sent().map(Option::flatten),
            currency: body.get("currency", stripped(0, 3))?.sent(),
        })
    }
}

/// `_refuse_nulls`. The fields come by name.
fn no_nulls(ctx: &Ctx, fields: &[(&str, bool)]) -> Result<(), Stop> {
    let empty: Vec<&str> = fields.iter().filter(|(_, is_null)| *is_null).map(|(name, _)| *name).collect();
    if empty.is_empty() { Ok(()) } else { Err(refused(ctx, UNPROCESSABLE, "field_required", &empty)?) }
}

fn same(one: Option<Num>, other: Option<Num>) -> Result<bool, Stop> {
    match (one, other) {
        (Some(one), Some(other)) => Ok(one.compare(other)? == Ordering::Equal),
        (one, other) => Ok(one.is_none() && other.is_none()),
    }
}

async fn update_travel(ctx: Ctx, user: Principal, sent: TripChange, mut change: Change) -> Result<Written, Stop> {
    let file = open(&ctx, &user, &mut change).await?;
    let (old, id, status) = stored_trip(&ctx, &file, &mut change).await?;
    no_nulls(
        &ctx,
        &[
            ("booking_ref", matches!(sent.booking_ref, Some(None))),
            ("currency", matches!(sent.currency, Some(None))),
            ("depart_date", matches!(sent.depart_date, Some(None))),
            ("from_place", matches!(sent.from_place, Some(None))),
            ("kind", matches!(sent.kind, Some(None))),
            ("to_place", matches!(sent.to_place, Some(None))),
        ],
    )?;
    let new = Trip {
        kind: sent.kind.flatten().unwrap_or_else(|| old.kind.clone()),
        from_place: sent.from_place.flatten().unwrap_or_else(|| old.from_place.clone()),
        to_place: sent.to_place.flatten().unwrap_or_else(|| old.to_place.clone()),
        depart_date: sent.depart_date.flatten().unwrap_or(old.depart_date),
        return_date: sent.return_date.unwrap_or(old.return_date),
        booking_ref: sent.booking_ref.flatten().unwrap_or_else(|| old.booking_ref.clone()),
        cost: sent.cost.unwrap_or(old.cost),
        currency: sent.currency.flatten().unwrap_or_else(|| old.currency.clone()),
    };
    new.checked(&ctx)?;
    let mut update = Update::new("oe_staffing_travel");
    update.set("kind", &old.kind, new.kind.clone());
    update.set("from_place", &old.from_place, new.from_place.clone());
    update.set("to_place", &old.to_place, new.to_place.clone());
    update.set("depart_date", &old.depart_date, new.depart_date);
    update.set("return_date", &old.return_date, new.return_date);
    update.set("booking_ref", &old.booking_ref, new.booking_ref.clone());
    update.set("currency", &old.currency, new.currency.clone());
    if !same(old.cost, new.cost)? {
        update.put("cost", new.cost.map(|cost| cost.to_string()), "::text::numeric");
    }
    update.run(&id, change.db()).await?;
    let reply = new.view(&id, &status)?;
    Ok(done(change, reply, TRAVEL, &id, "travel_updated"))
}

fn activity(what: &'static str, row: &str, action: &'static str) -> Activity {
    Activity { entity_type: what, entity_id: row.to_owned(), action, module: Some("staffing"), metadata: Map::new() }
}

async fn set_travel_status(ctx: Ctx, user: Principal, sent: NewState, mut change: Change) -> Result<Written, Stop> {
    let NewState(target) = sent;
    let file = open(&ctx, &user, &mut change).await?;
    let (trip, id, status) = stored_trip(&ctx, &file, &mut change).await?;
    if target.is_empty() {
        // Nothing moves, and Python still writes the trip down as changed.
        trip.checked(&ctx)?;
        let reply = trip.view(&id, &status)?;
        return Ok(done(change, reply, TRAVEL, &id, "travel_updated"));
    }
    let why = moved(&ctx, TRAVEL, &TRAVEL_MOVES, &status, &target)?;
    trip.checked(&ctx)?;
    let mut update = Update::new("oe_staffing_travel");
    update.set("status", &status, target.clone());
    update.run(&id, change.db()).await?;
    let reply = trip.view(&id, &target)?;
    let moved = log(&ctx, TRAVEL, &id, status, target, why)?;
    Ok(done_after(change, reply, moved, activity(TRAVEL, &id, "travel_updated")))
}

async fn delete_travel(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let file = open(&ctx, &user, &mut change).await?;
    let (_, id, _) = stored_trip(&ctx, &file, &mut change).await?;
    sqlx::query("DELETE FROM oe_staffing_travel WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), TRAVEL, &id, "travel_deleted"))
}

// --- leave ---

fn code(value: &Value) -> Option<String> {
    stripped(1, 30)(value).filter(|text| {
        !text.starts_with('_') && text.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
    })
}

#[derive(sqlx::FromRow)]
struct Leave {
    id: String,
    leave_type: String,
    from_date: Date,
    to_date: Date,
    status: String,
    approved_by: Option<String>,
    approved: Option<String>,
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

async fn stored_leave(ctx: &Ctx, file: &File, change: &mut Change) -> Result<Leave, Stop> {
    let found: Option<Leave> = sqlx::query_as(concat!(
        "SELECT id, leave_type, from_date, to_date, status, approved_by, replace(",
        moment!("approved_at"),
        ", 'Z', '+00:00') AS approved FROM oe_staffing_leave \
         WHERE id = $1 AND project_id = $2 AND personnel_file_id = $3 FOR UPDATE"
    ))
    .bind(ctx.id("leave_id")?)
    .bind(ctx.project()?)
    .bind(&file.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    found.map_or_else(|| refuse(ctx, StatusCode::NOT_FOUND, "leave_not_found"), Ok)
}

/// Refuses a type the staffing model of the plan does not know.
async fn known_type(ctx: &Ctx, leave_type: &str) -> Result<(), Stop> {
    let Some(pin) = catalogues::pin(ctx, "oe_staffing_plan").await? else {
        return refuse(ctx, StatusCode::NOT_FOUND, "plan_missing");
    };
    let model = catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    let types = model.get("leave_types").and_then(Value::as_array);
    let types = types.ok_or(Stop::Forward("a staffing model without types of leave"))?;
    if types.iter().any(|row| row.get("code").and_then(Value::as_str) == Some(leave_type)) {
        return Ok(());
    }
    refuse(ctx, UNPROCESSABLE, "leave_type_unknown")
}

/// The days of the gates that the person's key roles are needed for, earliest first.
pub(crate) async fn key_gate_dates(ctx: &Ctx, member: &str, db: &mut PgConnection) -> Result<Vec<Date>, Stop> {
    let tags: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT p.required_before FROM oe_staffing_fill f JOIN oe_staffing_position p \
             ON p.id = f.position_id AND p.project_id = f.project_id \
          WHERE f.project_id = $1 AND f.roster_member_id = $2 AND p.key_role AND p.required_before <> ''",
    )
    .bind(ctx.project()?)
    .bind(member)
    .fetch_all(db)
    .await?;
    if tags.is_empty() {
        return Ok(Vec::new());
    }
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(Vec::new()) };
    let capabilities: Arc<Vec<String>> = ctx.registry("tables/phase_capabilities.json")?;
    let needed = |phase: &str| {
        let phase = model.phases.iter().find(|row| row.code == phase);
        phase.is_some_and(|row| row.enables.iter().any(|tag| tags.contains(tag) && capabilities.contains(tag)))
    };
    let gates = governance::gates(ctx, &model).await?;
    let mut days: Vec<Date> =
        gates.iter().filter(|gate| needed(&gate.to_phase)).filter_map(|gate| gate.target_date).collect();
    days.sort_unstable();
    days.dedup();
    Ok(days)
}

struct NewLeave {
    leave_type: String,
    from_date: Date,
    to_date: Date,
}

impl Input for NewLeave {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["leave_type", "from_date", "to_date"])?;
        Ok(Self {
            leave_type: body.get("leave_type", code)?.required()?,
            from_date: body.get("from_date", day)?.required()?,
            to_date: body.get("to_date", day)?.required()?,
        })
    }
}

async fn create_leave(ctx: Ctx, user: Principal, new: NewLeave, mut change: Change) -> Result<Written, Stop> {
    let file = open_for_new(&ctx, &user, &mut change).await?;
    known_type(&ctx, &new.leave_type).await?;
    if new.to_date < new.from_date {
        return refuse(&ctx, UNPROCESSABLE, "exit_before_entry");
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_staffing_leave \
         (id, created_at, updated_at, project_id, personnel_file_id, leave_type, from_date, to_date, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, 'requested' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&file.id)
    .bind(&new.leave_type)
    .bind(new.from_date)
    .bind(new.to_date)
    .execute(change.db())
    .await?;
    let travels: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_staffing_travel WHERE project_id = $1 AND personnel_file_id = $2 \
            AND kind = 'mobilisation' AND status <> 'cancelled' AND depart_date BETWEEN $3 AND $4)",
    )
    .bind(ctx.project()?)
    .bind(&file.id)
    .bind(new.from_date)
    .bind(new.to_date)
    .fetch_one(change.db())
    .await?;
    let gate = match &file.member {
        // Python works out the gates in any case, and a model it cannot read stops it there.
        Some(member) => {
            let days = key_gate_dates(&ctx, member, change.db()).await?;
            days.into_iter().find(|day| new.from_date <= *day && *day <= new.to_date)
        }
        None => None,
    };
    let conflict = if travels { Some("mobilisation".to_owned()) } else { gate.map(|day| day.to_string()) };
    let warning =
        |detail: String| json!({"code": "leave_conflicts_gate", "ref": row, "severity": "warning", "detail": detail});
    let warnings: Vec<Value> = conflict.into_iter().map(warning).collect();
    let leave = Leave {
        id: row.clone(),
        leave_type: new.leave_type,
        from_date: new.from_date,
        to_date: new.to_date,
        status: "requested".to_owned(),
        approved_by: None,
        approved: None,
    };
    let mut body = leave.view();
    body["warnings"] = warnings.into();
    let reply = Reply::json(&body)?.created();
    Ok(done(change, reply, LEAVE, &row, "leave_requested"))
}

struct LeaveChange {
    leave_type: Option<Option<String>>,
    from_date: Option<Option<Date>>,
    to_date: Option<Option<Date>>,
}

impl Input for LeaveChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["leave_type", "from_date", "to_date"])?;
        Ok(Self {
            leave_type: body.get("leave_type", code)?.sent(),
            from_date: body.get("from_date", day)?.sent(),
            to_date: body.get("to_date", day)?.sent(),
        })
    }
}

async fn update_leave(ctx: Ctx, user: Principal, sent: LeaveChange, mut change: Change) -> Result<Written, Stop> {
    no_nulls(
        &ctx,
        &[
            ("from_date", matches!(sent.from_date, Some(None))),
            ("leave_type", matches!(sent.leave_type, Some(None))),
            ("to_date", matches!(sent.to_date, Some(None))),
        ],
    )?;
    let file = open(&ctx, &user, &mut change).await?;
    let mut leave = stored_leave(&ctx, &file, &mut change).await?;
    if leave.status != "requested" {
        return refuse(&ctx, StatusCode::CONFLICT, "leave_not_requested");
    }
    let leave_type = sent.leave_type.flatten();
    if let Some(leave_type) = &leave_type {
        known_type(&ctx, leave_type).await?;
    }
    let from_date = sent.from_date.flatten().unwrap_or(leave.from_date);
    let to_date = sent.to_date.flatten().unwrap_or(leave.to_date);
    if to_date < from_date {
        return refuse(&ctx, UNPROCESSABLE, "exit_before_entry");
    }
    let leave_type = leave_type.unwrap_or_else(|| leave.leave_type.clone());
    let mut update = Update::new("oe_staffing_leave");
    update.set("leave_type", &leave.leave_type, leave_type.clone());
    update.set("from_date", &leave.from_date, from_date);
    update.set("to_date", &leave.to_date, to_date);
    update.run(&leave.id, change.db()).await?;
    (leave.leave_type, leave.from_date, leave.to_date) = (leave_type, from_date, to_date);
    let reply = Reply::json(&leave.view())?;
    Ok(done(change, reply, LEAVE, &leave.id, "leave_updated"))
}

async fn set_leave_status(ctx: Ctx, user: Principal, sent: NewState, mut change: Change) -> Result<Written, Stop> {
    let NewState(target) = sent;
    let file = open(&ctx, &user, &mut change).await?;
    let old = stored_leave(&ctx, &file, &mut change).await?;
    let why = moved(&ctx, LEAVE, &LEAVE_MOVES, &old.status, &target)?;
    let action = match target.as_str() {
        "approved" => "leave_approved",
        "taken" => "leave_taken",
        _ => "leave_cancelled",
    };
    sqlx::query("UPDATE oe_staffing_leave SET status = $2, updated_at = clock_timestamp() WHERE id = $1")
        .bind(&old.id)
        .bind(&target)
        .execute(change.db())
        .await?;
    // Python writes who approved in a second change of the row.
    if target == "approved" {
        sqlx::query(
            "UPDATE oe_staffing_leave SET approved_by = $2, approved_at = t, updated_at = t \
               FROM clock_timestamp() t WHERE id = $1",
        )
        .bind(&old.id)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&stored_leave(&ctx, &file, &mut change).await?.view())?;
    let moved = log(&ctx, LEAVE, &old.id, old.status, target, why)?;
    Ok(done_after(change, reply, moved, activity(LEAVE, &old.id, action)))
}

async fn delete_leave(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let file = open(&ctx, &user, &mut change).await?;
    let leave = stored_leave(&ctx, &file, &mut change).await?;
    sqlx::query("DELETE FROM oe_staffing_leave WHERE id = $1").bind(&leave.id).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), LEAVE, &leave.id, "leave_deleted"))
}

pub fn declare(module: Module) -> Module {
    // The file itself decides who may change it.
    let read = Access::Project { permission: Some("staffing.read"), rule: Rule::Shared };
    let travel = of_file!("travel/{travel_id}");
    let leave = of_file!("leave/{leave_id}");
    let travel_status = of_file!("travel/{travel_id}/status");
    let leave_status = of_file!("leave/{leave_id}/status");
    module
        .write_body("create_travel", Method::POST, of_file!("travel"), read, State::On, create_travel)
        .write_body("update_travel", Method::PATCH, travel, read, State::On, update_travel)
        .write_body("set_travel_status", Method::POST, travel_status, read, State::On, set_travel_status)
        .write("delete_travel", Method::DELETE, travel, read, State::On, delete_travel)
        .write_body("create_leave", Method::POST, of_file!("leave"), read, State::On, create_leave)
        .write_body("update_leave", Method::PATCH, leave, read, State::On, update_leave)
        .write_body("set_leave_status", Method::POST, leave_status, read, State::On, set_leave_status)
        .write("delete_leave", Method::DELETE, leave, read, State::On, delete_leave)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn trip(cost: &str, currency: &str) -> Trip {
        Trip {
            kind: "business".to_owned(),
            from_place: String::new(),
            to_place: String::new(),
            depart_date: day(&json!("2026-03-01")).unwrap(),
            return_date: None,
            booking_ref: String::new(),
            cost: super::cost(&json!(cost)).unwrap(),
            currency: currency.to_owned(),
        }
    }

    #[test]
    fn what_a_trip_costs() {
        for (cost, currency, fault) in [
            ("", "", None),
            ("12.5", "EUR", None),
            ("1.500", "EUR", None),
            ("999999999999.99", "EUR", None),
            ("1000000000000", "EUR", Some("cost_invalid")),
            ("1.505", "EUR", Some("cost_invalid")),
            ("-1", "EUR", Some("cost_invalid")),
            ("0", "", Some("currency_required")),
            ("1", "E1R", Some("currency_invalid")),
            ("1", "EU", Some("currency_invalid")),
        ] {
            assert_eq!(trip(cost, currency).fault().ok().unwrap(), fault, "{cost} {currency}");
        }
        assert!(super::cost(&json!(1.5)).is_none());
        assert!(super::cost(&json!(true)).is_none());
    }

    #[test]
    fn a_trip_ends_after_it_began() {
        let back = |text: &str| Trip { return_date: day(&json!(text)), ..trip("", "") };
        assert_eq!(back("2026-03-01").fault().ok().unwrap(), None);
        assert_eq!(back("2026-02-28").fault().ok().unwrap(), Some("exit_before_entry"));
    }

    #[test]
    fn a_move_that_is_none() {
        assert_eq!(
            no_way(TRAVEL, &TRAVEL_MOVES, "planned", "done"),
            "Cannot transition staffing_travel from 'planned' to 'done'. Allowed: booked, cancelled."
        );
        assert_eq!(
            no_way(LEAVE, &LEAVE_MOVES, "taken", "approved"),
            "Cannot transition staffing_leave from 'taken' to 'approved'. Allowed: none."
        );
    }
}
