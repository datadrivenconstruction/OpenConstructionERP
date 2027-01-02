//! Making a parcel and changing it: `create_parcel`, `update_parcel` and `set_points`.

use oe_core::{
    Change, Ctx, Fields, Input, Principal, Reply, Stop, Update, Written,
    body::{day, decimal, list, one_of, text},
    markets, new_id,
    num::{Num, Plain},
    stored::failed,
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{geometry, read, write};

const MISSING: Stop = Stop::Forward("Python words this refusal");
const TOO_MUCH: Stop = Stop::Forward("a value that does not fit its column");
const STATUSES: [&str; 4] = ["needed", "negotiating", "acquired", "expropriation"];

/// `BoundaryPointIn`.
pub(crate) struct NewPoint {
    label: String,
    e: f64,
    n: f64,
    mark: String,
    accuracy_m: Option<f64>,
    corner_status: String,
    accuracy_class: String,
}

fn point(value: &Value) -> Option<NewPoint> {
    let fields = Fields::of(value)?;
    // The columns keep ten digits before the point.
    let grid = |value: &Value| value.as_f64().filter(|number| number.abs() < 1e9);
    let mark = |value: &Value| {
        let plain = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_';
        text(0, 30)(value).filter(|mark| mark.bytes().all(plain))
    };
    let accuracy = |value: &Value| value.as_f64().filter(|number| (0.0..=100.0).contains(number));
    Some(NewPoint {
        label: fields.get("label", text(0, 64)).ok()?.or(String::new()).ok()?,
        e: fields.get("e", grid).ok()?.required().ok()?,
        n: fields.get("n", grid).ok()?.required().ok()?,
        mark: fields.get("mark", mark).ok()?.or(String::new()).ok()?,
        accuracy_m: fields.get("accuracy_m", accuracy).ok()?.optional(),
        corner_status: fields.get("corner_status", text(0, 20)).ok()?.or(String::new()).ok()?,
        accuracy_class: fields.get("accuracy_class", text(0, 60)).ok()?.or(String::new()).ok()?,
    })
}

/// `finite_decimal(digits, places)` with `ge=0`.
fn positive(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| decimal(digits, places)(value).filter(|number| !number.is_negative())
}

fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// A number as the database takes it.
fn four(value: f64) -> Result<Num, Stop> {
    Num::of_float(value)?.round_even(4)
}

fn shown(value: Num) -> String {
    Plain(value).to_string()
}

/// `_write_points`: replace the corners and return the area they enclose.
async fn write_points(
    change: &mut Change,
    parcel: &str,
    reference: &str,
    points: &[NewPoint],
) -> Result<Option<Num>, Stop> {
    let ring: Vec<geometry::Pt> = points.iter().map(|p| (p.e, p.n)).collect();
    let kept = &points[..geometry::open_ring(&ring).len()];
    sqlx::query("DELETE FROM oe_land_parcel_point WHERE parcel_id = $1").bind(parcel).execute(change.db()).await?;
    let mut stored = Vec::new();
    for (i, point) in kept.iter().enumerate() {
        let label = py_strip(&point.label);
        let label = if label.is_empty() { format!("{reference}-{}", i + 1) } else { label.to_owned() };
        if label.chars().count() > 64 {
            return Err(TOO_MUCH);
        }
        let (e, n) = (four(point.e)?, four(point.n)?);
        stored.push((e, n));
        sqlx::query(
            "INSERT INTO oe_land_parcel_point (id, parcel_id, seq, label, e, n, mark, accuracy_m, corner_status, \
             accuracy_class, created_at, updated_at) SELECT $1, $2, $3, $4, $5::text::numeric, $6::text::numeric, \
             $7, $8::text::numeric, $9, $10, t, t FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(parcel)
        .bind(i32::try_from(i + 1).map_err(|_| TOO_MUCH)?)
        .bind(label)
        .bind(shown(e))
        .bind(shown(n))
        .bind(&point.mark)
        .bind(point.accuracy_m.map(four).transpose()?.map(shown))
        .bind(&point.corner_status)
        .bind(&point.accuracy_class)
        .execute(change.db())
        .await?;
    }
    if stored.len() < 3 {
        return Ok(None);
    }
    let area = geometry::shoelace_area(&stored)?.round_even(4)?;
    // The column keeps twelve digits before the point.
    if !area.compare(Num::new(1_000_000_000_000, 0))?.is_lt() {
        return Err(TOO_MUCH);
    }
    Ok(Some(area))
}

/// `ParcelCreate`.
pub(crate) struct Create {
    reference: String,
    name: String,
    legal_area: Option<Num>,
    status: String,
    cost: Option<Num>,
    acquired_on: Option<String>,
    note: String,
    points: Vec<NewPoint>,
}

impl Input for Create {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            reference: fields.get("parcel_ref", text(1, 100))?.required()?,
            name: fields.get("name", text(0, 255))?.or(String::new())?,
            legal_area: fields.get("legal_area", positive(16, 4))?.optional(),
            status: fields.get("status", one_of(&STATUSES))?.or("needed".to_owned())?,
            cost: fields.get("acquisition_cost", positive(18, 2))?.optional(),
            acquired_on: fields.get("acquired_on", date)?.optional(),
            note: fields.get("note", text(0, 4000))?.or(String::new())?,
            points: fields.get("points", list(0, 2000, point))?.or(Vec::new())?,
        })
    }
}

pub(crate) async fn create(ctx: Ctx, user: Principal, new: Create, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let found: Option<(Option<i32>, bool)> =
        sqlx::query_as("SELECT horizontal_epsg, is_local_grid FROM oe_survey_project_crs WHERE project_id = $1")
            .bind(&project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (epsg, local) = found.unwrap_or((None, false));
    if epsg.is_none() && !local {
        return Err(MISSING);
    }
    let currency: String = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(&project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(MISSING)?;
    let reference = py_strip(&new.reference).to_owned();
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_land_parcel (id, project_id, parcel_ref, name, legal_area, ring_closed, epsg, status, \
         acquisition_cost, currency, acquired_on, note, source, source_filename, created_by, superseded, \
         created_at, updated_at) SELECT $1, $2, $3, $4, $5::text::numeric, true, $6, $7, $8::text::numeric, $9, \
         $10::text::date, $11, 'manual', '', $12, false, t, t FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(&reference)
    .bind(py_strip(&new.name))
    .bind(new.legal_area.map(shown))
    .bind(epsg)
    .bind(&new.status)
    .bind(new.cost.map(shown))
    .bind(&currency)
    .bind(&new.acquired_on)
    .bind(&new.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    // Python writes the area after the corners, also where there is none to write.
    let area = write_points(&mut change, &id, &reference, &new.points).await?;
    sqlx::query("UPDATE oe_land_parcel SET computed_area = $2::text::numeric, updated_at = now() WHERE id = $1")
        .bind(&id)
        .bind(area.map(shown))
        .execute(change.db())
        .await?;
    let details = json!({ "parcel_ref": reference, "project_id": project });
    let row = write::audited(&mut change, &user, "create", "land_parcel", &id, details).await?;
    let parcel = read::reachable(&ctx, change.db(), &user, &id).await?;
    let mut detail = read::detail(&ctx, change.db(), &markets::active(&ctx, &user).await?, &parcel, "en").await?;
    detail.cost_as_sent(new.cost.map(shown));
    let reply = Reply::json(&detail)?.created();
    Ok(write::done(change, reply, row))
}

/// `ParcelUpdate`: the fields in the order of the schema, each with what was sent.
pub(crate) struct Patch {
    reference: Option<Option<String>>,
    name: Option<Option<String>>,
    legal_area: Option<Option<Num>>,
    status: Option<Option<String>>,
    cost: Option<Option<Num>>,
    acquired_on: Option<Option<String>>,
    note: Option<Option<String>>,
    clear: Vec<String>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const CLEARABLE: [&str; 3] = ["legal_area", "acquisition_cost", "acquired_on"];
        Ok(Self {
            reference: fields.get("parcel_ref", text(1, 100))?.sent(),
            name: fields.get("name", text(0, 255))?.sent(),
            legal_area: fields.get("legal_area", positive(16, 4))?.sent(),
            status: fields.get("status", one_of(&STATUSES))?.sent(),
            cost: fields.get("acquisition_cost", positive(18, 2))?.sent(),
            acquired_on: fields.get("acquired_on", date)?.sent(),
            note: fields.get("note", text(0, 4000))?.sent(),
            clear: fields.get("clear", list(0, 100, one_of(&CLEARABLE)))?.or(Vec::new())?,
        })
    }
}

/// The columns a change can name, as they are stored.
#[derive(Clone, sqlx::FromRow)]
struct Stored {
    parcel_ref: String,
    name: String,
    legal_area: Option<Num>,
    status: String,
    acquisition_cost: Option<Num>,
    acquired_on: Option<String>,
    note: String,
}

impl Stored {
    /// `_jsonable(getattr(parcel, name))`.
    fn told(&self, name: &str) -> Value {
        match name {
            "parcel_ref" => json!(self.parcel_ref),
            "name" => json!(self.name),
            "legal_area" => json!(self.legal_area.map(shown)),
            "status" => json!(self.status),
            "acquisition_cost" => json!(self.acquisition_cost.map(shown)),
            "acquired_on" => json!(self.acquired_on),
            _ => json!(self.note),
        }
    }
}

fn differs(old: Option<Num>, new: Option<Num>) -> Result<bool, Stop> {
    Ok(match (old, new) {
        (Some(old), Some(new)) => !old.compare(new)?.is_eq(),
        (old, new) => old.is_some() != new.is_some(),
    })
}

/// The parcel in the path, locked.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<read::Parcel, Stop> {
    let id = ctx.id("parcel_id")?;
    sqlx::query("SELECT id FROM oe_land_parcel WHERE id = $1 FOR UPDATE").bind(id).execute(change.db()).await?;
    read::reachable(ctx, change.db(), user, id).await
}

pub(crate) async fn update(ctx: Ctx, user: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let language = read::locale(&ctx)?.to_owned();
    let id = locked(&ctx, &user, &mut change).await?.id.0;
    let old: Stored = sqlx::query_as(
        "SELECT parcel_ref, name, legal_area::text AS legal_area, status, acquisition_cost::text AS acquisition_cost, \
         acquired_on::text AS acquired_on, note FROM oe_land_parcel WHERE id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let sent = [
        ("parcel_ref", new.reference.is_some()),
        ("name", new.name.is_some()),
        ("legal_area", new.legal_area.is_some()),
        ("status", new.status.is_some()),
        ("acquisition_cost", new.cost.is_some()),
        ("acquired_on", new.acquired_on.is_some()),
        ("note", new.note.is_some()),
    ];
    let mut names: Vec<&str> = sent.into_iter().filter(|(_, sent)| *sent).map(|(name, _)| name).collect();
    let before: Map<String, Value> = names.iter().map(|name| ((*name).to_owned(), old.told(name))).collect();
    let cost_sent = new.cost.flatten();

    let mut now = old.clone();
    if let Some(Some(value)) = &new.reference {
        py_strip(value).clone_into(&mut now.parcel_ref);
    }
    if let Some(Some(value)) = &new.name {
        py_strip(value).clone_into(&mut now.name);
    }
    now.legal_area = new.legal_area.flatten().or(now.legal_area);
    if let Some(Some(value)) = &new.status {
        value.clone_into(&mut now.status);
    }
    now.acquisition_cost = cost_sent.or(now.acquisition_cost);
    now.acquired_on = new.acquired_on.flatten().or(now.acquired_on);
    if let Some(Some(value)) = new.note {
        now.note = value;
    }
    for name in &new.clear {
        match name.as_str() {
            "legal_area" => now.legal_area = None,
            "acquisition_cost" => now.acquisition_cost = None,
            _ => now.acquired_on = None,
        }
    }
    let became_acquired = matches!(&new.status, Some(Some(status)) if status == "acquired");
    if became_acquired && now.acquired_on.is_none() && !new.clear.iter().any(|name| name == "acquired_on") {
        now.acquired_on = Some(
            sqlx::query_scalar("SELECT (now() AT TIME ZONE 'utc')::date::text")
                .fetch_one(change.db())
                .await
                .map_err(failed)?,
        );
    }

    let mut update = Update::new("oe_land_parcel");
    update.set("parcel_ref", &old.parcel_ref, now.parcel_ref.clone());
    update.set("name", &old.name, now.name.clone());
    update.set("status", &old.status, now.status.clone());
    update.set("note", &old.note, now.note.clone());
    if differs(old.legal_area, now.legal_area)? {
        update.put("legal_area", now.legal_area.map(shown), "::text::numeric");
    }
    if differs(old.acquisition_cost, now.acquisition_cost)? {
        update.put("acquisition_cost", now.acquisition_cost.map(shown), "::text::numeric");
    }
    if old.acquired_on != now.acquired_on {
        update.put("acquired_on", now.acquired_on.clone(), "::text::date");
    }
    update.run(&id, change.db()).await?;

    for name in &new.clear {
        if !names.contains(&name.as_str()) {
            names.push(name);
        }
    }
    // A number that was sent is told as it was sent, not as the column pads it.
    let told: Map<String, Value> = names.iter().map(|name| ((*name).to_owned(), now.told(name))).collect();
    let details = json!({ "old": before, "new": told });
    let row = write::audited(&mut change, &user, "update", "land_parcel", &id, details).await?;
    let parcel = read::reachable(&ctx, change.db(), &user, &id).await?;
    let mut detail = read::detail(&ctx, change.db(), &markets::active(&ctx, &user).await?, &parcel, &language).await?;
    if let Some(cost) = cost_sent.filter(|_| !new.clear.iter().any(|name| name == "acquisition_cost")) {
        detail.cost_as_sent(Some(shown(cost)));
    }
    let reply = Reply::json(&detail)?;
    Ok(write::done(change, reply, row))
}

/// `PointsIn`.
pub(crate) struct Points(Vec<NewPoint>);

impl Input for Points {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("points", list(0, 2000, point))?.required()?))
    }
}

pub(crate) async fn put(ctx: Ctx, user: Principal, new: Points, mut change: Change) -> Result<Written, Stop> {
    let found = locked(&ctx, &user, &mut change).await?;
    let (id, reference) = (found.id.0, found.parcel_ref);
    let old: (Option<Num>, bool) =
        sqlx::query_as("SELECT computed_area::text, ring_closed FROM oe_land_parcel WHERE id = $1")
            .bind(&id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let area = write_points(&mut change, &id, &reference, &new.0).await?;
    let mut update = Update::new("oe_land_parcel");
    update.set("ring_closed", &old.1, true);
    if differs(old.0, area)? {
        update.put("computed_area", area.map(shown), "::text::numeric");
    }
    update.run(&id, change.db()).await?;
    let details = json!({
        "points": new.0.len(),
        "computed_area_old": old.0.map(shown),
        "computed_area_new": area.map(shown),
    });
    let row = write::audited(&mut change, &user, "update", "land_parcel", &id, details).await?;
    let parcel = read::reachable(&ctx, change.db(), &user, &id).await?;
    let reply =
        Reply::json(&read::detail(&ctx, change.db(), &markets::active(&ctx, &user).await?, &parcel, "en").await?)?;
    Ok(write::done(change, reply, row))
}
