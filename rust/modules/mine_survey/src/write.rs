//! Units, periods, material polygons, face pickups, drive profiles and the removal of lines and blast
//! patterns. No history is kept and no event is published for any of them.

use std::collections::HashMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{day, id, one_of, text},
    json::dumps,
    new_id,
    num::{Num, float_of, sure},
    projects,
    stored::{failed, plain},
    text::py_strip,
};
use serde_json::{Value, json};
use time::Date;

use crate::{Period, Unit, periods, units};

pub(crate) const UNIT_TYPES: [&str; 5] = ["pit", "bench", "block", "stope", "drive"];
const MATERIALS: [&str; 4] = ["ore", "waste", "low_grade", "other"];

pub(crate) fn routes(module: Module) -> Module {
    let write = "survey.write";
    let make = Access::Project { permission: Some(write), rule: Rule::Shared };
    let of = Access::NoProject { permission: Some(write), reason: "the handler checks the project of the record" };
    let unit = "/api/v1/mine-survey/units/{unit_id}";
    module
        .write_body(
            "create_unit",
            Method::POST,
            "/api/v1/mine-survey/projects/{project_id}/units",
            make,
            State::On,
            create_unit,
        )
        .write_body(
            "create_period",
            Method::POST,
            "/api/v1/mine-survey/projects/{project_id}/periods",
            make,
            State::On,
            create_period,
        )
        .write_body("update_unit", Method::PATCH, unit, of, State::On, update_unit)
        .write("delete_unit", Method::DELETE, unit, of, State::On, delete_unit)
        .write("delete_entry", Method::DELETE, "/api/v1/mine-survey/entries/{entry_id}", of, State::On, delete_entry)
        .write(
            "delete_material",
            Method::DELETE,
            "/api/v1/mine-survey/materials/{material_id}",
            of,
            State::On,
            delete_material,
        )
        .write(
            "delete_pattern",
            Method::DELETE,
            "/api/v1/mine-survey/blast-patterns/{pattern_id}",
            of,
            State::On,
            delete_pattern,
        )
        .write_body(
            "add_material",
            Method::POST,
            "/api/v1/mine-survey/units/{unit_id}/materials",
            of,
            State::On,
            add_material,
        )
        .write_body("add_face", Method::POST, "/api/v1/mine-survey/units/{unit_id}/faces", of, State::On, add_face)
        .write_body(
            "add_profile",
            Method::POST,
            "/api/v1/mine-survey/units/{unit_id}/profiles",
            of,
            State::On,
            add_profile,
        )
        .write_body(
            "import_profiles",
            Method::POST,
            "/api/v1/mine-survey/units/{unit_id}/profiles/import",
            of,
            State::On,
            import_profiles,
        )
}

pub(crate) fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("the mine survey keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

pub(crate) fn refuse(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// The project of the row `sql` finds by the id in the path, which locks it, if the user may open it.
pub(crate) async fn owned(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    id: &str,
    missing: &str,
) -> Result<String, Stop> {
    let project: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    let project = project.ok_or_else(|| refuse(StatusCode::NOT_FOUND, missing))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(project)
}

async fn unit_of(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String), Stop> {
    let id = ctx.id("unit_id")?;
    let sql = "SELECT project_id FROM oe_mine_unit WHERE id = $1 FOR UPDATE";
    let project = owned(ctx, user, change, sql, id, "Unit not found").await?;
    Ok((id.to_owned(), project))
}

/// A `float` with its bounds; `positive` for `gt=0`, else `ge=0`.
pub(crate) fn float(most: f64, positive: bool) -> impl Fn(&Value) -> Option<f64> {
    move |value| {
        let number = value.as_f64().filter(|number| *number <= most && plain(*number))?;
        (number > 0.0 || !positive && number == 0.0).then_some(number)
    }
}

/// `calc.dec(value).quantize(..., ROUND_HALF_UP)`
fn quantized(value: f64, places: u32) -> Result<Num, Stop> {
    Num::of_float(value)?.round(places)
}

/// The text a numeric column is written with.
pub(crate) fn column(value: Option<f64>, places: u32) -> Result<Option<String>, Stop> {
    value.map(|value| quantized(value, places).map(|number| number.to_string())).transpose()
}

/// `float(number)` of an answer.
fn answered(number: Num) -> Result<f64, Stop> {
    sure(number.float()?)
}

struct NewUnit {
    name: String,
    unit_type: String,
    density: Option<f64>,
    note: String,
    from: Option<f64>,
    to: Option<f64>,
    area: Option<f64>,
}

impl Input for NewUnit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            unit_type: fields.get("unit_type", one_of(&UNIT_TYPES))?.or("bench".to_owned())?,
            density: fields.get("density_t_m3", float(30.0, true))?.optional(),
            note: fields.get("note", text(0, 2000))?.or(String::new())?,
            from: fields.get("design_ch_from_m", float(1e7, false))?.optional(),
            to: fields.get("design_ch_to_m", float(1e7, false))?.optional(),
            area: fields.get("design_area_m2", float(10_000.0, true))?.optional(),
        })
    }
}

/// Whether another unit of the project has this name, as Python compares names.
async fn name_taken(project: &str, name: &str, change: &mut Change) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_mine_unit WHERE project_id = $1 AND lower(name) = $2)")
        .bind(project)
        .bind(py_strip(name).to_lowercase())
        .fetch_one(change.db())
        .await?)
}

/// The next free `MU-001`.
fn next_code(codes: &[String]) -> Result<String, Stop> {
    let mut top = 0_u64;
    for code in codes {
        let tail = code.strip_prefix("MU-").unwrap_or_default();
        if !tail.is_ascii() {
            return Err(Stop::Forward("Python also counts digits of other scripts"));
        }
        if !tail.is_empty() && tail.bytes().all(|b| b.is_ascii_digit()) {
            top = top.max(tail.parse().map_err(|_| Stop::Forward("a code beyond counting"))?);
        }
    }
    let next = top.checked_add(1).ok_or(Stop::Forward("a code beyond counting"))?;
    Ok(format!("MU-{next:03}"))
}

async fn unit_shown(id: &str, change: &mut Change) -> Result<Unit, Stop> {
    sqlx::query_as(units!("u.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn create_unit(ctx: Ctx, user: Principal, new: NewUnit, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    if name_taken(project, &new.name, &mut change).await? {
        return Err(refuse(StatusCode::CONFLICT, "A unit with this name already exists"));
    }
    let codes: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_mine_unit WHERE project_id = $1")
        .bind(project)
        .fetch_all(change.db())
        .await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_mine_unit (id, created_at, updated_at, project_id, code, name, unit_type, density_t_m3, \
         note, created_by, design_ch_from_m, design_ch_to_m, design_area_m2) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, $8, $9::text::numeric, $10::text::numeric, \
         $11::text::numeric FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(next_code(&codes)?)
    .bind(py_strip(&new.name))
    .bind(&new.unit_type)
    .bind(column(new.density, 4)?)
    .bind(&new.note)
    .bind(&user.id)
    .bind(column(new.from, 3)?)
    .bind(column(new.to, 3)?)
    .bind(column(new.area, 3)?)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&unit_shown(&id, &mut change).await?)?;
    done(change, reply.created())
}

struct UnitChange {
    name: Option<String>,
    unit_type: Option<String>,
    density: Option<f64>,
    note: Option<String>,
    /// Each sent one with its value, which may be `null`.
    design: [Option<Option<f64>>; 3],
}

const DESIGN: [&str; 3] = ["design_ch_from_m", "design_ch_to_m", "design_area_m2"];

impl Input for UnitChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.optional(),
            unit_type: fields.get("unit_type", one_of(&UNIT_TYPES))?.optional(),
            density: fields.get("density_t_m3", float(30.0, true))?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
            design: [
                fields.get(DESIGN[0], float(1e7, false))?.sent(),
                fields.get(DESIGN[1], float(1e7, false))?.sent(),
                fields.get(DESIGN[2], float(10_000.0, true))?.sent(),
            ],
        })
    }
}

#[derive(sqlx::FromRow)]
struct Stored {
    name: String,
    unit_type: String,
    density: Option<String>,
    note: String,
    from: Option<String>,
    to: Option<String>,
    area: Option<String>,
}

async fn update_unit(ctx: Ctx, user: Principal, new: UnitChange, mut change: Change) -> Result<Written, Stop> {
    let (id, project) = unit_of(&ctx, &user, &mut change).await?;
    let old: Stored = sqlx::query_as(
        "SELECT name, unit_type, density_t_m3::text AS density, note, design_ch_from_m::text AS \"from\", \
         design_ch_to_m::text AS \"to\", design_area_m2::text AS area FROM oe_mine_unit WHERE id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await?;
    let mut update = Update::new("oe_mine_unit");
    if let Some(name) = &new.name
        && py_strip(name).to_lowercase() != old.name.to_lowercase()
    {
        if name_taken(&project, name, &mut change).await? {
            return Err(refuse(StatusCode::CONFLICT, "A unit with this name already exists"));
        }
        update.set("name", &old.name, py_strip(name).to_owned());
    }
    if let Some(unit_type) = new.unit_type {
        update.set("unit_type", &old.unit_type, unit_type);
    }
    if let Some(density) = new.density {
        let density = column(Some(density), 4)?;
        if density != old.density {
            update.put("density_t_m3", density, "::text::numeric");
        }
    }
    if let Some(note) = new.note {
        update.set("note", &old.note, note);
    }
    let held = [old.from, old.to, old.area];
    for ((name, sent), held) in DESIGN.into_iter().zip(new.design).zip(held) {
        let Some(sent) = sent else { continue };
        let value = column(sent, 3)?;
        if value != held {
            update.put(name, value, "::text::numeric");
        }
    }
    update.run(&id, change.db()).await?;
    let reply = Reply::json(&unit_shown(&id, &mut change).await?)?;
    done(change, reply)
}

async fn delete_unit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, project) = unit_of(&ctx, &user, &mut change).await?;
    let used: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_mine_period_entry WHERE unit_id = $1 AND project_id = $2)")
            .bind(&id)
            .bind(&project)
            .fetch_one(change.db())
            .await?;
    if used {
        return Err(refuse(StatusCode::CONFLICT, "The unit is used in a period: remove its lines first"));
    }
    sqlx::query("DELETE FROM oe_mine_unit WHERE id = $1").bind(&id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

struct NewPeriod {
    label: String,
    lo: Option<f64>,
    hi: Option<f64>,
    truck: Option<f64>,
    overbreak: Option<f64>,
    profile_label: String,
    note: String,
}

/// `^\d{4}-(0[1-9]|1[0-2])$`, in ASCII and after the year 0, which Python cannot make a date of.
fn month(value: &Value) -> Option<String> {
    let label = value.as_str()?;
    let (year, month) = label.split_once('-')?;
    let digits = |text: &str, length| text.len() == length && text.bytes().all(|b| b.is_ascii_digit());
    (digits(year, 4) && year != "0000" && digits(month, 2) && matches!(month.parse(), Ok(1..=12_u8)))
        .then(|| label.to_owned())
}

impl Input for NewPeriod {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            label: fields.get("label", month)?.required()?,
            lo: fields.get("band_lo_pct", float(1000.0, false))?.optional(),
            hi: fields.get("band_hi_pct", float(1000.0, false))?.optional(),
            truck: fields.get("truck_tolerance_pct", float(100.0, false))?.optional(),
            overbreak: fields.get("overbreak_tol_pct", float(100.0, false))?.optional(),
            profile_label: fields.get("profile_label", text(0, 120))?.or(String::new())?,
            note: fields.get("note", text(0, 2000))?.or(String::new())?,
        };
        let one_end = new.lo.is_some() != new.hi.is_some();
        if one_end || matches!((new.lo, new.hi), (Some(lo), Some(hi)) if lo > hi) {
            return Err(Stop::Forward("Python words this refusal"));
        }
        Ok(new)
    }
}

async fn create_period(ctx: Ctx, user: Principal, new: NewPeriod, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_mine_period WHERE project_id = $1 AND label = $2)")
            .bind(project)
            .bind(&new.label)
            .fetch_one(change.db())
            .await?;
    if taken {
        return Err(refuse(StatusCode::CONFLICT, "This period already exists"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_mine_period (id, created_at, updated_at, project_id, label, period_start, period_end, \
         band_lo_pct, band_hi_pct, truck_tolerance_pct, overbreak_tol_pct, profile_label, note, created_by) \
         SELECT $1, t, t, $2, $3, ($3 || '-01')::date, (($3 || '-01')::date + interval '1 month - 1 day')::date, \
         $4::text::numeric, $5::text::numeric, $6::text::numeric, $7::text::numeric, $8, $9, $10 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&new.label)
    .bind(column(new.lo, 2)?)
    .bind(column(new.hi, 2)?)
    .bind(column(new.truck, 2)?)
    .bind(column(new.overbreak, 2)?)
    .bind(py_strip(&new.profile_label))
    .bind(&new.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let shown: Period = sqlx::query_as(periods!("p.id = $1")).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&shown)?;
    done(change, reply.created())
}

async fn delete_entry(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let sql = "SELECT project_id FROM oe_mine_period_entry WHERE id = $1 FOR UPDATE";
    owned(&ctx, &user, &mut change, sql, id, "Line not found").await?;
    let (claimed, volume): (bool, Option<String>) =
        sqlx::query_as("SELECT claim_entry_id IS NOT NULL, actual_volume_id FROM oe_mine_period_entry WHERE id = $1")
            .bind(id)
            .fetch_one(change.db())
            .await?;
    if claimed {
        return Err(refuse(StatusCode::CONFLICT, "The line is on a progress claim and is locked"));
    }
    let status: Option<(String, String)> =
        sqlx::query_as("SELECT id, status FROM oe_survey_volume WHERE id = $1 FOR UPDATE")
            .bind(&volume)
            .fetch_optional(change.db())
            .await?;
    if status.as_ref().is_some_and(|(_, status)| status != "draft") {
        return Err(refuse(StatusCode::CONFLICT, "The line uses a confirmed volume and cannot be removed"));
    }
    sqlx::query("DELETE FROM oe_mine_period_entry WHERE id = $1").bind(id).execute(change.db()).await?;
    if let Some((volume, _)) = status {
        sqlx::query("DELETE FROM oe_survey_volume WHERE id = $1").bind(volume).execute(change.db()).await?;
    }
    done(change, Reply::nothing())
}

async fn delete_material(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("material_id")?;
    let sql = "SELECT project_id FROM oe_mine_material WHERE id = $1 FOR UPDATE";
    owned(&ctx, &user, &mut change, sql, id, "Material polygon not found").await?;
    sqlx::query("DELETE FROM oe_mine_material WHERE id = $1").bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

async fn delete_pattern(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("pattern_id")?;
    let sql = "SELECT project_id FROM oe_mine_blast_pattern WHERE id = $1 FOR UPDATE";
    owned(&ctx, &user, &mut change, sql, id, "Blast pattern not found").await?;
    sqlx::query("DELETE FROM oe_mine_blast_pattern WHERE id = $1").bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

type Ring = Vec<(f64, f64)>;

/// `list[tuple[float, float]]`
fn ring(value: &Value) -> Option<Ring> {
    let point = |value: &Value| match value.as_array()?.as_slice() {
        [x, y] => Some((x.as_f64().filter(|x| plain(*x))?, y.as_f64().filter(|y| plain(*y))?)),
        _ => None,
    };
    value.as_array().filter(|points| points.len() <= 5000)?.iter().map(point).collect()
}

/// The area of a polygon around its centre, with the most that rounding can have moved it.
fn polygon_area(ring: &Ring) -> (f64, f64) {
    if ring.len() < 3 {
        return (0.0, 0.0);
    }
    #[allow(clippy::cast_precision_loss)]
    let count = ring.len() as f64;
    let (cx, cy) = ring.iter().fold((0.0, 0.0), |(x, y), point| (x + point.0, y + point.1));
    let (cx, cy) = (cx / count, cy / count);
    let (mut twice, mut size) = (0.0_f64, 0.0_f64);
    for (at, &(x, y)) in ring.iter().enumerate() {
        let (next_x, next_y) = ring[(at + 1) % ring.len()];
        let (a, b) = ((x - cx) * (next_y - cy), (y - cy) * (next_x - cx));
        twice += a - b;
        size += a.abs() + b.abs();
    }
    (0.5 * twice.abs(), size * count * 1e-15)
}

/// `round(value, places)`
fn rounded(value: f64, places: usize) -> Result<f64, Stop> {
    format!("{value:.places$}").parse().map_err(|_| Stop::Forward("no number"))
}

struct NewMaterial {
    material: String,
    name: String,
    density: Option<f64>,
    ring: Ring,
}

impl Input for NewMaterial {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            material: fields.get("material", one_of(&MATERIALS))?.or("ore".to_owned())?,
            name: fields.get("name", text(0, 255))?.or(String::new())?,
            density: fields.get("density_t_m3", float(30.0, true))?.optional(),
            ring: fields.get("ring", |value| ring(value).filter(|ring| ring.len() >= 3))?.required()?,
        })
    }
}

async fn add_material(ctx: Ctx, user: Principal, new: NewMaterial, mut change: Change) -> Result<Written, Stop> {
    let (unit, project) = unit_of(&ctx, &user, &mut change).await?;
    // Python refuses a polygon without an area; one that is nearly that is its decision too.
    let (area, slack) = polygon_area(&new.ring);
    if area <= slack {
        return Err(Stop::Forward("a polygon without a certain area"));
    }
    let name = if new.name.is_empty() { &new.material } else { &new.name };
    let name: String = py_strip(name).chars().take(255).collect();
    let density = new.density.map(|density| quantized(density, 4)).transpose()?;
    let mut points = Vec::with_capacity(new.ring.len());
    for &(x, y) in &new.ring {
        points.push((sure(rounded(x, 4)?)?, sure(rounded(y, 4)?)?));
    }
    let (area, slack) = polygon_area(&points);
    let shown = rounded(area, 3)?;
    if rounded((area - slack).max(0.0), 3)?.to_bits() != rounded(area + slack, 3)?.to_bits() {
        return Err(Stop::Forward("an area between two roundings"));
    }
    let points = Value::from(points.iter().map(|&(x, y)| json!([x, y])).collect::<Vec<_>>());
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_mine_material (id, created_at, updated_at, project_id, unit_id, material, name, \
         density_t_m3, ring, source, source_filename, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7::text::json, 'manual', '', $8 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(&unit)
    .bind(&new.material)
    .bind(&name)
    .bind(density.map(|density| density.to_string()))
    .bind(dumps(&points))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "unit_id": unit,
        "material": new.material,
        "name": name,
        "density_t_m3": density.map(answered).transpose()?,
        "ring": points,
        "area_m2": shown,
        "source": "manual",
        "source_filename": "",
    }))?;
    done(change, reply.created())
}

/// Whether the period, if one is named, is on file. Python leaves that to the foreign key.
async fn known_period(period: Option<&str>, change: &mut Change) -> Result<(), Stop> {
    let Some(period) = period else { return Ok(()) };
    let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_mine_period WHERE id = $1)")
        .bind(period)
        .fetch_one(change.db())
        .await?;
    if known { Ok(()) } else { Err(Stop::Forward("a period that is not on file")) }
}

struct NewFace {
    chainage: f64,
    picked_on: Option<Date>,
    period: Option<String>,
    note: String,
}

impl Input for NewFace {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            chainage: fields.get("chainage_m", float(1e7, false))?.required()?,
            picked_on: fields.get("picked_on", day)?.optional(),
            period: fields.get("period_id", id)?.optional(),
            note: fields.get("note", text(0, 1000))?.or(String::new())?,
        })
    }
}

/// The advance of the period's line is what lies between its first and its last face pickup.
async fn sync_advance(unit: &str, period: &str, change: &mut Change) -> Result<(), Stop> {
    let chainages: Vec<String> = sqlx::query_scalar(
        "SELECT chainage_m::text FROM oe_mine_drive_face WHERE unit_id = $1 AND period_id = $2 ORDER BY chainage_m",
    )
    .bind(unit)
    .bind(period)
    .fetch_all(change.db())
    .await?;
    let [first, .., last] = chainages.as_slice() else { return Ok(()) };
    let (Some(first), Some(last)) = (Num::read(first)?, Num::read(last)?) else {
        return Err(Stop::Forward("a chainage that is no number"));
    };
    let advance = last.minus(first)?.round(2)?.to_string();
    let line: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT id, actual_advance_m::text FROM oe_mine_period_entry WHERE period_id = $1 AND unit_id = $2 \
         LIMIT 1 FOR UPDATE",
    )
    .bind(period)
    .bind(unit)
    .fetch_optional(change.db())
    .await?;
    let Some((line, held)) = line else { return Ok(()) };
    if held.as_deref() != Some(advance.as_str()) {
        let mut update = Update::new("oe_mine_period_entry");
        update.put("actual_advance_m", advance, "::text::numeric");
        update.run(&line, change.db()).await?;
    }
    Ok(())
}

async fn add_face(ctx: Ctx, user: Principal, new: NewFace, mut change: Change) -> Result<Written, Stop> {
    let (unit, project) = unit_of(&ctx, &user, &mut change).await?;
    known_period(new.period.as_deref(), &mut change).await?;
    let chainage = quantized(new.chainage, 3)?;
    let picked_on = new.picked_on.map(|day| day.to_string());
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_mine_drive_face (id, created_at, updated_at, project_id, unit_id, period_id, chainage_m, \
         picked_on, note) SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::date, $7 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(&unit)
    .bind(&new.period)
    .bind(chainage.to_string())
    .bind(&picked_on)
    .bind(&new.note)
    .execute(change.db())
    .await?;
    if let Some(period) = &new.period {
        sync_advance(&unit, period, &mut change).await?;
    }
    let reply = Reply::json(&json!({
        "id": id,
        "unit_id": unit,
        "period_id": new.period,
        "chainage_m": answered(chainage)?,
        "picked_on": picked_on,
        "note": new.note,
    }))?;
    done(change, reply.created())
}

/// `calc.section_area`, the shoelace in `Decimal`.
fn section_area(ring: &Ring) -> Result<f64, Stop> {
    if ring.len() < 3 {
        return Ok(0.0);
    }
    let mut sum = Num::ZERO;
    for (at, &(x, y)) in ring.iter().enumerate() {
        let (next_x, next_y) = ring[(at + 1) % ring.len()];
        let across = Num::of_float(x)?.times(Num::of_float(next_y)?)?;
        let back = Num::of_float(next_x)?.times(Num::of_float(y)?)?;
        sum = sum.plus(across.minus(back)?)?;
    }
    sum.abs().over(Num::new(2, 0))?.round(3)?.float()
}

struct Profile {
    chainage: f64,
    area: Option<f64>,
    ring: Ring,
    design: Option<f64>,
}

struct NewProfile {
    profile: Profile,
    period: Option<String>,
}

impl Input for NewProfile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let profile = Profile {
            chainage: fields.get("chainage_m", float(1e7, false))?.required()?,
            area: fields.get("actual_area_m2", float(10_000.0, true))?.optional(),
            ring: fields.get("ring", ring)?.or(Vec::new())?,
            design: fields.get("design_area_m2", float(10_000.0, true))?.optional(),
        };
        if profile.area.is_none() && profile.ring.len() < 3 {
            return Err(Stop::Forward("Python words this refusal"));
        }
        Ok(Self { profile, period: fields.get("period_id", id)?.optional() })
    }
}

/// What a profile is compared with.
struct Design {
    area: Option<Num>,
    from: Option<Num>,
    to: Option<Num>,
}

async fn design_of(unit: &str, change: &mut Change) -> Result<Design, Stop> {
    let (area, from, to): (Option<String>, Option<String>, Option<String>) = sqlx::query_as(
        "SELECT design_area_m2::text, design_ch_from_m::text, design_ch_to_m::text FROM oe_mine_unit WHERE id = $1",
    )
    .bind(unit)
    .fetch_one(change.db())
    .await?;
    let number = |text: Option<String>| text.map_or(Ok(None), |text| Num::read(&text));
    Ok(Design { area: number(area)?, from: number(from)?, to: number(to)? })
}

/// Write one profile and say what Python answers for it.
async fn measured(
    unit: &str,
    project: &str,
    period: Option<&str>,
    design: &Design,
    profile: &Profile,
    change: &mut Change,
) -> Result<Value, Stop> {
    let area = match profile.area {
        Some(area) => area,
        None => section_area(&profile.ring)?,
    };
    if area <= 0.0 {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let chainage = quantized(profile.chainage, 3)?;
    let actual = quantized(area, 3)?;
    let own = profile.design.map(|design| quantized(design, 3)).transpose()?;
    let source = if profile.area.is_none() { "outline" } else { "manual" };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_mine_drive_profile (id, created_at, updated_at, project_id, unit_id, period_id, chainage_m, \
         actual_area_m2, design_area_m2, source) SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, \
         $7::text::numeric, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(unit)
    .bind(period)
    .bind(chainage.to_string())
    .bind(actual.to_string())
    .bind(own.map(|own| own.to_string()))
    .bind(source)
    .execute(change.db())
    .await?;
    // `p.design_area_m2 or u.design_area_m2`, and a zero is not divided by.
    let compared = own.filter(|own| !own.is_zero()).or(design.area).filter(|area| !area.is_zero());
    let over =
        compared.map(|design| actual.minus(design)?.over(design)?.times(Num::new(100, 0))?.round(2)).transpose()?;
    let inside = match (design.from, design.to) {
        (Some(from), Some(to)) => {
            let (low, high) = if from.compare(to)?.is_le() { (from, to) } else { (to, from) };
            Some(low.compare(chainage)?.is_le() && chainage.compare(high)?.is_le())
        }
        _ => None,
    };
    Ok(json!({
        "id": id,
        "unit_id": unit,
        "period_id": period,
        "chainage_m": answered(chainage)?,
        "actual_area_m2": answered(actual)?,
        "design_area_m2": own.map(answered).transpose()?,
        "overbreak_pct": over.map(answered).transpose()?,
        "inside_design": inside,
    }))
}

async fn add_profile(ctx: Ctx, user: Principal, new: NewProfile, mut change: Change) -> Result<Written, Stop> {
    let (unit, project) = unit_of(&ctx, &user, &mut change).await?;
    let period = new.period.as_deref();
    known_period(period, &mut change).await?;
    let design = design_of(&unit, &mut change).await?;
    let shown = measured(&unit, &project, period, &design, &new.profile, &mut change).await?;
    let reply = Reply::json(&shown)?;
    done(change, reply.created())
}

struct Csv {
    text: String,
    period: Option<String>,
}

impl Input for Csv {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            text: fields.get("text", text(1, 2_000_000))?.required()?,
            period: fields.get("period_id", id)?.optional(),
        })
    }
}

/// The profiles of a plain CSV. A line Python only lists as a problem is left out; a file that
/// needs its CSV reader, or a value it fails on, is its own.
fn profiles(body: &str) -> Result<Vec<Profile>, Stop> {
    let body = body.trim_start_matches('\u{feff}');
    let head: String = body.chars().take(2048).collect();
    let delimiter = if head.matches(';').count() > head.matches(',').count() { ';' } else { ',' };
    let mut lines = body.split('\n').map(|line| line.strip_suffix('\r').unwrap_or(line));
    let header = lines.next().unwrap_or_default();
    if header.is_empty() || body.contains(['"', '\0']) {
        return Err(Stop::Forward("a file for Python's CSV reader"));
    }
    let names: Vec<String> = header.split(delimiter).map(|name| py_strip(name).to_lowercase()).collect();
    let mut found = Vec::new();
    for line in lines.filter(|line| !line.is_empty()) {
        let cells: Vec<&str> = line.split(delimiter).collect();
        if cells.len() > names.len() || line.contains('\r') {
            return Err(Stop::Forward("a line Python fails on"));
        }
        let row: HashMap<&str, String> = names
            .iter()
            .enumerate()
            .map(|(at, name)| {
                let cell = cells.get(at).copied().unwrap_or_default();
                (name.as_str(), py_strip(cell).replace(',', "."))
            })
            .collect();
        let cell = |name: &str| row.get(name).cloned().filter(|cell| !cell.is_empty());
        let Some(chainage) = float_of(&cell("chainage").or_else(|| cell("ch")).unwrap_or_default())? else {
            continue;
        };
        let Some(area) = float_of(&cell("area").or_else(|| cell("actual_area")).unwrap_or_default())? else {
            continue;
        };
        let design = match cell("design_area") {
            None => None,
            Some(text) => match float_of(&text)? {
                Some(design) => Some(design),
                None => continue,
            },
        };
        if chainage < 0.0 || area <= 0.0 {
            continue;
        }
        let allowed = chainage <= 1e7 && area <= 10_000.0 && design.is_none_or(|d| d > 0.0 && d <= 10_000.0);
        if !allowed {
            return Err(Stop::Forward("a value Python fails on"));
        }
        found.push(Profile { chainage: sure(chainage)?, area: Some(area), ring: Vec::new(), design });
    }
    Ok(found)
}

async fn import_profiles(ctx: Ctx, user: Principal, new: Csv, mut change: Change) -> Result<Written, Stop> {
    let (unit, project) = unit_of(&ctx, &user, &mut change).await?;
    let found = profiles(&new.text)?;
    if found.len() > 500 {
        return Err(Stop::Forward("a file too long to write here row by row"));
    }
    let period = new.period.as_deref();
    let design = design_of(&unit, &mut change).await?;
    if !found.is_empty() {
        known_period(period, &mut change).await?;
    }
    let mut shown = Vec::with_capacity(found.len());
    for profile in &found {
        shown.push(measured(&unit, &project, period, &design, profile, &mut change).await?);
    }
    let reply = Reply::json(&shown)?;
    done(change, reply)
}
