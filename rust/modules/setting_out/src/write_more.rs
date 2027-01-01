//! A new setting-out request, an edit of one and a stake added to it.
//!
//! Python records each in its audit log. A tolerance profile and an alignment are worked out by
//! Python, so whatever needs one is left to it, as is every refusal.

use http::Method;
use oe_core::{
    Access, Audit, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{one_of, stripped},
    new_id,
    num::Num,
    stored::{failed, plain},
};
use serde_json::{Map, Value, json};

use crate::{Request, Stake, owned, requests};

const WRITE: &str = "survey.write";
const MISSING: Stop = Stop::Forward("Python words this refusal");
pub(crate) const OF_REQUEST: &str = "SELECT t.project_id FROM oe_setting_out_request t WHERE t.id = $1";
/// The plain text fields of a request, in the order Python lists them.
const TEXTS: [(&str, usize, usize); 7] = [
    ("name", 1, 255),
    ("element_ref_type", 0, 64),
    ("element_ref_id", 0, 255),
    ("element_ref_label", 0, 255),
    ("instrument", 0, 255),
    ("control_ref", 0, 255),
    ("note", 0, 5000),
];

pub(crate) fn routes(module: Module) -> Module {
    let of = || Access::NoProject { permission: Some(WRITE), reason: "the project is that of the request" };
    module
        .write_body(
            "update_request",
            Method::PATCH,
            "/api/v1/setting-out/requests/{request_id}",
            of(),
            State::On,
            update_request,
        )
        .write_body(
            "add_stake",
            Method::POST,
            "/api/v1/setting-out/requests/{request_id}/stakes",
            of(),
            State::On,
            add_stake,
        )
        .write_body(
            "create_request",
            Method::POST,
            "/api/v1/setting-out/projects/{project_id}/requests",
            Access::Project { permission: Some(WRITE), rule: Rule::Shared },
            State::On,
            create_request,
        )
}

pub(crate) async fn audited(
    change: &mut Change,
    user: &Principal,
    action: &'static str,
    id: &str,
    details: Value,
) -> Result<(), Stop> {
    let details = match details {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    let entry = Audit {
        action,
        entity_type: "setting_out",
        entity_id: Some(id.to_owned()),
        user_id: Some(user.id.clone()),
        ip_address: None,
        details,
    };
    change.audit(&entry).await
}

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("the audit entry has written its own row");
    change.done(reply, history, Events::Silent("Python publishes no event"))
}

/// A number of a `float` field that both sides write alike.
fn number(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| plain(*number))
}

/// `Field(gt=0, le=10000)`.
fn millimetres(value: &Value) -> Option<f64> {
    number(value).filter(|number| *number > 0.0 && *number <= 10_000.0)
}

/// `Decimal(str(value)).quantize(places)`, half to even.
pub(crate) fn quantized(value: f64, places: u32) -> Result<Num, Stop> {
    Num::of_float(value)?.round_even(places)
}

pub struct RequestSets {
    /// In the order of [`TEXTS`]; a `null` sent is kept for the audit entry.
    texts: [Option<Option<String>>; 7],
    across: Option<Option<f64>>,
    up: Option<Option<f64>>,
}

impl Input for RequestSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        for resolved in ["item_type", "tolerance_key"] {
            if fields.get(resolved, |_| Some(()))?.sent().is_some() {
                return Err(Stop::Forward("a tolerance profile is to be resolved"));
            }
        }
        let mut texts: [Option<Option<String>>; 7] = Default::default();
        for (slot, (name, least, most)) in texts.iter_mut().zip(TEXTS) {
            // The kinds of element are a list of Python's, so only the other fields are read here.
            if name == "element_ref_type" {
                if fields.get(name, |_| Some(()))?.sent().is_some() {
                    return Err(Stop::Forward("a kind of element for Python to check"));
                }
                continue;
            }
            *slot = fields.get(name, stripped(least, most))?.sent();
        }
        Ok(Self {
            texts,
            across: fields.get("tol_h_mm", millimetres)?.sent(),
            up: fields.get("tol_v_mm", millimetres)?.sent(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    name: String,
    element_ref_type: String,
    element_ref_id: String,
    element_ref_label: String,
    instrument: String,
    control_ref: String,
    note: String,
    tol_h_mm: Option<String>,
    tol_v_mm: Option<String>,
}

async fn update_request(ctx: Ctx, user: Principal, new: RequestSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("request_id")?;
    owned(&ctx, &user, OF_REQUEST, id).await?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT name, element_ref_type, element_ref_id, element_ref_label, instrument, control_ref, note, \
         tol_h_mm::text AS tol_h_mm, tol_v_mm::text AS tol_v_mm FROM oe_setting_out_request WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(MISSING)?;
    let stored = [
        &held.name,
        &held.element_ref_type,
        &held.element_ref_id,
        &held.element_ref_label,
        &held.instrument,
        &held.control_ref,
        &held.note,
    ];
    let (mut old, mut sent) = (Map::new(), Map::new());
    let mut update = Update::new("oe_setting_out_request");
    for (((column, _, _), value), stored) in TEXTS.into_iter().zip(new.texts).zip(stored) {
        let Some(value) = value else { continue };
        old.insert(column.to_owned(), Value::String(stored.clone()));
        sent.insert(column.to_owned(), value.clone().map_or(Value::Null, Value::String));
        if let Some(value) = value.filter(|value| value != stored) {
            update.put(column, value, "");
        }
    }
    for (column, value, stored) in [("tol_h_mm", new.across, held.tol_h_mm), ("tol_v_mm", new.up, held.tol_v_mm)] {
        let Some(value) = value else { continue };
        old.insert(column.to_owned(), Value::String(stored.clone().unwrap_or_else(|| "None".to_owned())));
        sent.insert(column.to_owned(), json!(value));
        let value = value.map(|number| quantized(number, 1)).transpose()?;
        let same = match (&value, &stored) {
            (Some(value), Some(stored)) => {
                let stored = Num::read(stored)?.ok_or(Stop::Forward("a stored value that is no number"))?;
                value.compare(stored)?.is_eq()
            }
            (None, None) => true,
            _ => false,
        };
        if !same {
            update.put(column, value.map(|number| number.to_string()), "::text::numeric");
        }
    }
    update.run(id, change.db()).await?;
    let row: Request =
        sqlx::query_as(requests!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    audited(&mut change, &user, "update", id, json!({"old": old, "new": sent})).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub struct NewStake {
    point_id: String,
    e: Option<f64>,
    n: Option<f64>,
    z: Option<f64>,
    chainage: Option<f64>,
    offset: Option<f64>,
    code: String,
}

impl Input for NewStake {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            point_id: fields.get("point_id", stripped(1, 64))?.required()?,
            e: fields.get("e", number)?.optional(),
            n: fields.get("n", number)?.optional(),
            z: fields.get("z", number)?.optional(),
            chainage: fields.get("chainage", number)?.optional(),
            offset: fields.get("offset_m", number)?.optional(),
            code: fields.get("code", stripped(0, 64))?.or(String::new())?,
        })
    }
}

async fn add_stake(ctx: Ctx, user: Principal, new: NewStake, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("request_id")?;
    owned(&ctx, &user, OF_REQUEST, id).await?;
    let held: Option<(String, bool)> = sqlx::query_as(
        "SELECT project_id, alignment IS NOT NULL AND alignment::text <> 'null' \
         FROM oe_setting_out_request WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, aligned) = held.ok_or(MISSING)?;
    if aligned {
        return Err(Stop::Forward("a stake on an alignment"));
    }
    let (Some(e), Some(n)) = (new.e, new.n) else { return Err(MISSING) };
    let (count, taken): (i64, i64) = sqlx::query_as(
        "SELECT count(*), count(*) FILTER (WHERE point_id = $2) FROM oe_setting_out_point WHERE request_id = $1",
    )
    .bind(id)
    .bind(&new.point_id)
    .fetch_one(change.db())
    .await?;
    if taken > 0 {
        return Err(MISSING);
    }
    let fixed = |value: Option<f64>| -> Result<Option<String>, Stop> {
        Ok(value.map(|number| quantized(number, 4)).transpose()?.map(|number| number.to_string()))
    };
    let stake = new_id();
    sqlx::query(
        "INSERT INTO oe_setting_out_point (id, created_at, updated_at, project_id, request_id, point_id, design_e, \
         design_n, design_z, chainage, offset_m, code, sort_order) SELECT $1, t, t, $2, $3, $4, $5::text::numeric, \
         $6::text::numeric, $7::text::numeric, $8::text::numeric, $9::text::numeric, $10, $11 \
         FROM clock_timestamp() t",
    )
    .bind(&stake)
    .bind(&project)
    .bind(id)
    .bind(&new.point_id)
    .bind(fixed(Some(e))?)
    .bind(fixed(Some(n))?)
    .bind(fixed(new.z)?)
    .bind(fixed(new.chainage)?)
    .bind(fixed(new.offset)?)
    .bind(&new.code)
    .bind(count)
    .execute(change.db())
    .await?;
    let mut row: Stake = sqlx::query_as(
        "SELECT t.id, t.point_id, t.design_e::float8 AS design_e, t.design_n::float8 AS design_n, \
         t.design_z::float8 AS design_z, t.chainage::float8 AS chainage, t.offset_m::float8 AS offset_m, t.code \
         FROM oe_setting_out_point t WHERE t.id = $1",
    )
    .bind(&stake)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    "open".clone_into(&mut row.verdict);
    audited(&mut change, &user, "create", id, json!({"stake": new.point_id, "e": e, "n": n})).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

const ITEM_TYPES: [&str; 9] =
    ["column", "wall", "pile", "anchor_bolt", "kerb", "centreline", "grid_line", "boundary_corner", "other"];

/// `RequestCreate` without a tolerance profile, which Python resolves.
#[derive(Default)]
pub struct NewRequest {
    pub(crate) name: String,
    pub(crate) item_type: String,
    pub(crate) tol_h_mm: Option<f64>,
    pub(crate) tol_v_mm: Option<f64>,
    pub(crate) element_ref_type: String,
    pub(crate) element_ref_id: String,
    pub(crate) element_ref_label: String,
    pub(crate) instrument: String,
    pub(crate) control_ref: String,
    pub(crate) note: String,
}

impl Input for NewRequest {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |name: &str, most: usize| fields.get(name, stripped(0, most))?.or(String::new());
        if !text("tolerance_key", 80)?.is_empty() {
            return Err(Stop::Forward("a tolerance profile is to be resolved"));
        }
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            item_type: fields.get("item_type", one_of(&ITEM_TYPES))?.or("other".to_owned())?,
            tol_h_mm: fields.get("tol_h_mm", millimetres)?.optional(),
            tol_v_mm: fields.get("tol_v_mm", millimetres)?.optional(),
            element_ref_type: fields.get("element_ref_type", one_of(&["", "boq", "bim", "cad"]))?.or(String::new())?,
            element_ref_id: text("element_ref_id", 255)?,
            element_ref_label: text("element_ref_label", 255)?,
            instrument: text("instrument", 255)?,
            control_ref: text("control_ref", 255)?,
            note: text("note", 5000)?,
        })
    }
}

/// What a tolerance profile gives to a request.
#[derive(Default)]
pub(crate) struct Tolerance {
    key: &'static str,
    label: &'static str,
    source: &'static str,
    reference: &'static str,
    /// Across and up, in millimetres, where the request names none of its own.
    both: Option<f64>,
}

impl Tolerance {
    pub(crate) const DEMO: Self = Self {
        key: "demo",
        label: "Demo 10 mm",
        source: "demo",
        reference: "Demo values, not a standard",
        both: Some(10.0),
    };
}

/// Save a new request under the next free code and note it. Returns its id.
pub(crate) async fn insert_request(
    change: &mut Change,
    user: &Principal,
    project: &str,
    new: &NewRequest,
    tolerance: &Tolerance,
) -> Result<String, Stop> {
    let codes: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_setting_out_request WHERE project_id = $1")
        .bind(project)
        .fetch_all(change.db())
        .await?;
    let mut number = codes.len() + 1;
    let code = loop {
        let code = format!("SO-{number:03}");
        if !codes.contains(&code) {
            break code;
        }
        number += 1;
    };
    let fixed = |value: Option<f64>| -> Result<Option<String>, Stop> {
        Ok(value.map(|number| quantized(number, 1)).transpose()?.map(|number| number.to_string()))
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_setting_out_request (id, created_at, updated_at, project_id, code, name, item_type, \
         tolerance_key, tolerance_label, tolerance_source, tolerance_reference, tol_h_mm, tol_v_mm, \
         element_ref_type, element_ref_id, element_ref_label, instrument, control_ref, source_filename, note, \
         created_by) SELECT $1, t, t, $2, $3, $4, $5, $15, $16, $17, $18, $6::text::numeric, $7::text::numeric, \
         $8, $9, $10, $11, $12, '', $13, $14 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&code)
    .bind(&new.name)
    .bind(&new.item_type)
    .bind(fixed(new.tol_h_mm.or(tolerance.both))?)
    .bind(fixed(new.tol_v_mm.or(tolerance.both))?)
    .bind(&new.element_ref_type)
    .bind(&new.element_ref_id)
    .bind(&new.element_ref_label)
    .bind(&new.instrument)
    .bind(&new.control_ref)
    .bind(&new.note)
    .bind(&user.id)
    .bind(tolerance.key)
    .bind(tolerance.label)
    .bind(tolerance.source)
    .bind(tolerance.reference)
    .execute(change.db())
    .await?;
    let body = json!({
        "name": new.name, "item_type": new.item_type, "tolerance_key": tolerance.key, "tol_h_mm": new.tol_h_mm,
        "tol_v_mm": new.tol_v_mm, "element_ref_type": new.element_ref_type, "element_ref_id": new.element_ref_id,
        "element_ref_label": new.element_ref_label, "instrument": new.instrument, "control_ref": new.control_ref,
        "note": new.note,
    });
    audited(change, user, "create", &id, json!({"request": body, "code": code})).await?;
    Ok(id)
}

async fn create_request(ctx: Ctx, user: Principal, new: NewRequest, mut change: Change) -> Result<Written, Stop> {
    let id = insert_request(&mut change, &user, ctx.project()?, &new, &Tolerance::default()).await?;
    let row: Request =
        sqlx::query_as(requests!("WHERE t.id = $1")).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}
