//! Changes of warranties and of the defects raised under them. Python keeps no history of these and
//! publishes no event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{day, id, stripped, whole},
    json, moment, new_id,
    stored::{self, failed},
};
use serde_json::{Map, Value};
use time::Date;

use super::{Defect, Warranty, regimes, register};

const SEVERITIES: [&str; 3] = ["minor", "major", "critical"];
const DEFECT_STATUSES: [&str; 5] = ["open", "rectifying", "rectified", "rejected", "closed"];
const NO_WARRANTY: &str = "Warranty not found in this project";
const NO_DEFECT: &str = "Defect not found in this project";

pub fn declare(module: Module) -> Module {
    let access = Access::Project { permission: Some("defects_liability.write"), rule: Rule::Shared };
    module
        .write_body(
            "create_warranty",
            Method::POST,
            "/api/v1/defects-liability/projects/{project_id}/warranties",
            access,
            State::On,
            create_warranty,
        )
        .write_body(
            "update_warranty",
            Method::PATCH,
            "/api/v1/defects-liability/projects/{project_id}/warranties/{warranty_id}",
            access,
            State::On,
            update_warranty,
        )
        .write(
            "delete_warranty",
            Method::DELETE,
            "/api/v1/defects-liability/projects/{project_id}/warranties/{warranty_id}",
            access,
            State::On,
            delete_warranty,
        )
        .write_body(
            "create_defect",
            Method::POST,
            "/api/v1/defects-liability/projects/{project_id}/warranties/{warranty_id}/defects",
            access,
            State::On,
            create_defect,
        )
        .write_body(
            "update_defect",
            Method::PATCH,
            "/api/v1/defects-liability/projects/{project_id}/defects/{defect_id}",
            access,
            State::On,
            update_defect,
        )
        .write(
            "remove_defect_photo",
            Method::DELETE,
            "/api/v1/defects-liability/projects/{project_id}/defects/{defect_id}/photos/{index}",
            access,
            State::On,
            remove_defect_photo,
        )
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for defects liability");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

// ── Readers ──

fn line(value: &Value) -> Option<String> {
    stripped(1, 40)(value)
}

fn title(value: &Value) -> Option<String> {
    stripped(1, 255)(value)
}

fn name(value: &Value) -> Option<String> {
    stripped(0, 255)(value)
}

fn package(value: &Value) -> Option<String> {
    stripped(0, 120)(value)
}

fn long_text(value: &Value) -> Option<String> {
    stripped(0, 20_000)(value)
}

fn short_id(value: &Value) -> Option<String> {
    stripped(0, 36)(value)
}

fn among<'a>(allowed: &'a [&'a str]) -> impl Fn(&Value) -> Option<String> + 'a {
    move |value| value.as_str().filter(|text| allowed.contains(text)).map(str::to_owned)
}

fn number(least: i64, most: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(least, most)(value).and_then(|number| i32::try_from(number).ok())
}

/// A coordinate sent as a number both sides write alike.
fn degrees(limit: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|number| number.abs() <= limit && stored::plain(*number))
}

/// A field whose column takes no `null`: Python fails on one, so the request is left to it.
fn kept<T>(field: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match field {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        other => Ok(other.flatten()),
    }
}

/// `repr(reference)` as far as it is the text between single quotes.
fn quoted(reference: &str) -> Result<String, Stop> {
    let plain = |c: char| c != '\'' && c != '\\' && (c == ' ' || c.is_ascii_graphic() || c.is_alphanumeric());
    if !reference.chars().all(plain) {
        return Err(Stop::Forward("a reference Python quotes its own way"));
    }
    Ok(format!("'{reference}'"))
}

// ── Warranties ──

/// The warranty fields of a body. Each is `Some` when it was sent.
struct Sent {
    reference: Option<String>,
    title: Option<String>,
    element_description: Option<Option<String>>,
    subcontractor_id: Option<Option<String>>,
    subcontractor_name: Option<Option<String>>,
    work_package: Option<Option<String>>,
    warranty_type: Option<Option<String>>,
    handover_date: Option<Option<Date>>,
    warranty_start_date: Option<Option<Date>>,
    warranty_months: Option<Option<i32>>,
    warranty_end_date: Option<Option<Date>>,
    limitation_regime: Option<Option<String>>,
    dlp_end_date: Option<Option<Date>>,
    status: Option<String>,
    retention_release_date: Option<Option<Date>>,
    contract_id: Option<Option<String>>,
    document_id: Option<Option<String>>,
    sort_order: Option<i32>,
    notes: Option<Option<String>>,
}

impl Sent {
    fn read(fields: &Fields) -> Result<Self, Stop> {
        let codes = regimes::codes();
        Ok(Self {
            reference: kept(fields.get("reference", line)?.sent())?,
            title: kept(fields.get("title", title)?.sent())?,
            element_description: fields.get("element_description", long_text)?.sent(),
            subcontractor_id: fields.get("subcontractor_id", id)?.sent(),
            subcontractor_name: fields.get("subcontractor_name", name)?.sent(),
            work_package: fields.get("work_package", package)?.sent(),
            warranty_type: fields.get("warranty_type", among(&register::TYPES))?.sent(),
            handover_date: fields.get("handover_date", day)?.sent(),
            warranty_start_date: fields.get("warranty_start_date", day)?.sent(),
            warranty_months: fields.get("warranty_months", number(0, 1200))?.sent(),
            warranty_end_date: fields.get("warranty_end_date", day)?.sent(),
            limitation_regime: fields.get("limitation_regime", among(&codes))?.sent(),
            dlp_end_date: fields.get("dlp_end_date", day)?.sent(),
            status: kept(fields.get("status", among(&register::STATUSES))?.sent())?,
            retention_release_date: fields.get("retention_release_date", day)?.sent(),
            contract_id: fields.get("contract_id", id)?.sent(),
            document_id: fields.get("document_id", id)?.sent(),
            sort_order: kept(fields.get("sort_order", number(0, i64::from(i32::MAX)))?.sent())?,
            notes: fields.get("notes", long_text)?.sent(),
        })
    }
}

struct NewWarranty(Sent);

impl Input for NewWarranty {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = Sent::read(fields)?;
        if sent.reference.is_none() || sent.title.is_none() {
            return Err(Stop::Forward("a warranty without its reference and title"));
        }
        Ok(Self(sent))
    }
}

struct WarrantyPatch(Sent);

impl Input for WarrantyPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Sent::read(fields).map(Self)
    }
}

async fn taken(change: &mut Change, project: &str, reference: &str, except: &str) -> Result<(), Stop> {
    let found: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT FROM oe_dlp_warranty WHERE project_id = $1 AND reference = $2 AND id <> $3)",
    )
    .bind(project)
    .bind(reference)
    .bind(except)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if found {
        let detail = format!("A warranty with reference {} already exists in this project", quoted(reference)?);
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    Ok(())
}

async fn lock_warranty(change: &mut Change, project: &str, id: &str) -> Result<(), Stop> {
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_dlp_warranty WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(id)
            .bind(project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    found.map(drop).ok_or_else(|| refused(StatusCode::NOT_FOUND, NO_WARRANTY))
}

async fn shown(change: &mut Change, project: &str, id: &str) -> Result<Warranty, Stop> {
    let row: Warranty = sqlx::query_as(warranties!("AND t.id = $4"))
        .bind(project)
        .bind(regimes::codes())
        .bind(regimes::months())
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    Ok(row.cited())
}

/// `_apply_derived_period`: the regime the caller has just chosen fills what the body left open.
async fn derive(change: &mut Change, id: &str, sent: &Sent) -> Result<(), Stop> {
    let Some(regime) = regimes::find(sent.limitation_regime.as_ref().and_then(Option::as_deref)) else {
        return Ok(());
    };
    sqlx::query(
        "UPDATE oe_dlp_warranty SET \
           warranty_months = CASE WHEN $3 THEN $2 ELSE warranty_months END, \
           warranty_end_date = CASE WHEN $4 THEN \
             (coalesce(warranty_start_date, handover_date) + make_interval(months => $2))::date \
             ELSE warranty_end_date END, \
           updated_at = clock_timestamp() \
         WHERE id = $1 AND coalesce(warranty_start_date, handover_date) IS NOT NULL \
           AND (($3 AND warranty_months IS DISTINCT FROM $2) OR ($4 AND warranty_end_date IS DISTINCT FROM \
             (coalesce(warranty_start_date, handover_date) + make_interval(months => $2))::date))",
    )
    .bind(id)
    .bind(regime.months)
    .bind(sent.warranty_months.is_none())
    .bind(sent.warranty_end_date.is_none())
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(())
}

async fn create_warranty(ctx: Ctx, user: Principal, new: NewWarranty, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let sent = new.0;
    let reference = sent.reference.clone().unwrap_or_default();
    taken(&mut change, project, &reference, "").await?;
    let row_id = new_id();
    // `_apply_derived_period`, for what the body left open. Without a day to count from, nothing.
    let regime = regimes::find(sent.limitation_regime.as_ref().and_then(Option::as_deref))
        .filter(|_| sent.warranty_start_date.flatten().or(sent.handover_date.flatten()).is_some());
    let months = regime.filter(|_| sent.warranty_months.is_none()).map(|regime| regime.months);
    let until = regime.filter(|_| sent.warranty_end_date.is_none()).map(|regime| regime.months);
    sqlx::query(
        "INSERT INTO oe_dlp_warranty (id, created_at, updated_at, project_id, reference, title, element_description, \
         subcontractor_id, subcontractor_name, work_package, warranty_type, handover_date, warranty_start_date, \
         warranty_months, warranty_end_date, limitation_regime, dlp_end_date, status, retention_release_date, \
         contract_id, document_id, sort_order, notes, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, \
         CASE WHEN $23::int4 IS NULL THEN $13 \
              ELSE (coalesce($11, $10) + make_interval(months => $23::int4))::date END, \
         $14, $15, $16, $17, $18, $19, $20, $21, $22 FROM clock_timestamp() t",
    )
    .bind(&row_id)
    .bind(project)
    .bind(&reference)
    .bind(&sent.title)
    .bind(sent.element_description.clone().flatten())
    .bind(sent.subcontractor_id.clone().flatten())
    .bind(sent.subcontractor_name.clone().flatten())
    .bind(sent.work_package.clone().flatten())
    .bind(sent.warranty_type.clone().flatten())
    .bind(sent.handover_date.flatten())
    .bind(sent.warranty_start_date.flatten())
    .bind(months.or(sent.warranty_months.flatten()))
    .bind(sent.warranty_end_date.flatten())
    .bind(sent.limitation_regime.clone().flatten())
    .bind(sent.dlp_end_date.flatten())
    .bind(sent.status.clone().unwrap_or_else(|| "in_dlp".to_owned()))
    .bind(sent.retention_release_date.flatten())
    .bind(sent.contract_id.clone().flatten())
    .bind(sent.document_id.clone().flatten())
    .bind(sent.sort_order.unwrap_or(0))
    .bind(sent.notes.clone().flatten())
    .bind(&user.id)
    .bind(until)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row = shown(&mut change, project, &row_id).await?;
    let reply = Reply::json(&row)?.created();
    done(change, reply)
}

async fn update_warranty(ctx: Ctx, _: Principal, new: WarrantyPatch, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("warranty_id")?;
    lock_warranty(&mut change, project, id).await?;
    let row = shown(&mut change, project, id).await?;
    let sent = new.0;
    if let Some(reference) = sent.reference.as_ref().filter(|reference| **reference != row.reference) {
        taken(&mut change, project, reference, id).await?;
    }
    let mut update = Update::new("oe_dlp_warranty");
    macro_rules! texts {
        ($($column:ident),*) => {$(
            if let Some(value) = sent.$column.clone() {
                update.set(stringify!($column), &row.$column, value);
            }
        )*};
    }
    macro_rules! ids {
        ($($column:ident),*) => {$(
            if let Some(value) = sent.$column.clone() {
                if row.$column.as_ref().map(|id| id.0.as_str()) != value.as_deref() {
                    update.put(stringify!($column), value, "");
                }
            }
        )*};
    }
    macro_rules! days {
        ($($column:ident),*) => {$(
            if let Some(value) = sent.$column {
                if row.$column != value.map(|day| day.to_string()) {
                    update.put(stringify!($column), value, "");
                }
            }
        )*};
    }
    texts!(element_description, subcontractor_name, work_package, warranty_type, limitation_regime, notes);
    ids!(subcontractor_id, contract_id, document_id);
    days!(handover_date, warranty_start_date, warranty_end_date, dlp_end_date, retention_release_date);
    if let Some(reference) = sent.reference.clone() {
        update.set("reference", &row.reference, reference);
    }
    if let Some(title) = sent.title.clone() {
        update.set("title", &row.title, title);
    }
    if let Some(status) = sent.status.clone() {
        update.set("status", &row.status, status);
    }
    if let Some(months) = sent.warranty_months {
        update.set("warranty_months", &row.warranty_months, months);
    }
    if let Some(order) = sent.sort_order {
        update.set("sort_order", &row.sort_order, order);
    }
    update.run(id, change.db()).await?;
    derive(&mut change, id, &sent).await?;
    let row = shown(&mut change, project, id).await?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

/// The defects go with their warranty, by the foreign key.
async fn delete_warranty(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("warranty_id")?;
    lock_warranty(&mut change, ctx.project()?, id).await?;
    sqlx::query("DELETE FROM oe_dlp_warranty WHERE id = $1").bind(id).execute(change.db()).await.map_err(failed)?;
    done(change, Reply::nothing())
}

// ── Defects ──

const DEFECT: &str = concat!(
    "SELECT t.id, t.project_id, t.warranty_id, t.reference, t.description, t.severity, \
     t.raised_date::text AS raised_date, t.due_date::text AS due_date, t.status, \
     t.rectified_date::text AS rectified_date, t.responsible_party, t.punchlist_id, t.ncr_id, \
     t.photos::text AS photos, t.geo_lat, t.geo_lon, t.created_by, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_dlp_defect t WHERE t.id = $1 AND t.project_id = $2 FOR UPDATE"
);

/// The defect of the project, locked until the change ends.
async fn defect(change: &mut Change, project: &str, id: &str) -> Result<Defect, Stop> {
    let row: Option<Defect> =
        sqlx::query_as(DEFECT).bind(id).bind(project).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or_else(|| refused(StatusCode::NOT_FOUND, NO_DEFECT))
}

struct DefectFields {
    reference: Option<String>,
    description: Option<String>,
    severity: Option<Option<String>>,
    raised_date: Option<Option<Date>>,
    due_date: Option<Option<Date>>,
    status: Option<String>,
    rectified_date: Option<Option<Date>>,
    responsible_party: Option<Option<String>>,
    punchlist_id: Option<Option<String>>,
    ncr_id: Option<Option<String>>,
    geo_lat: Option<Option<f64>>,
    geo_lon: Option<Option<f64>>,
}

impl DefectFields {
    fn read(fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            reference: kept(fields.get("reference", line)?.sent())?,
            description: kept(fields.get("description", stripped(1, 20_000))?.sent())?,
            severity: fields.get("severity", among(&SEVERITIES))?.sent(),
            raised_date: fields.get("raised_date", day)?.sent(),
            due_date: fields.get("due_date", day)?.sent(),
            status: kept(fields.get("status", among(&DEFECT_STATUSES))?.sent())?,
            rectified_date: fields.get("rectified_date", day)?.sent(),
            responsible_party: fields.get("responsible_party", name)?.sent(),
            punchlist_id: fields.get("punchlist_id", short_id)?.sent(),
            ncr_id: fields.get("ncr_id", short_id)?.sent(),
            geo_lat: fields.get("geo_lat", degrees(90.0))?.sent(),
            geo_lon: fields.get("geo_lon", degrees(180.0))?.sent(),
        })
    }
}

struct NewDefect(DefectFields);

impl Input for NewDefect {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = DefectFields::read(fields)?;
        if sent.reference.is_none() || sent.description.is_none() {
            return Err(Stop::Forward("a defect without its reference and description"));
        }
        Ok(Self(sent))
    }
}

struct DefectPatch(DefectFields);

impl Input for DefectPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        DefectFields::read(fields).map(Self)
    }
}

async fn create_defect(ctx: Ctx, user: Principal, new: NewDefect, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let warranty = ctx.id("warranty_id")?;
    lock_warranty(&mut change, project, warranty).await?;
    let sent = new.0;
    let row_id = new_id();
    sqlx::query(
        "INSERT INTO oe_dlp_defect (id, created_at, updated_at, project_id, warranty_id, reference, description, \
         severity, raised_date, due_date, status, rectified_date, responsible_party, punchlist_id, ncr_id, geo_lat, \
         geo_lon, photos, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, '[]'::json, $16 \
         FROM clock_timestamp() t",
    )
    .bind(&row_id)
    .bind(project)
    .bind(warranty)
    .bind(&sent.reference)
    .bind(&sent.description)
    .bind(sent.severity.flatten())
    .bind(sent.raised_date.flatten())
    .bind(sent.due_date.flatten())
    .bind(sent.status.unwrap_or_else(|| "open".to_owned()))
    .bind(sent.rectified_date.flatten())
    .bind(sent.responsible_party.flatten())
    .bind(sent.punchlist_id.flatten())
    .bind(sent.ncr_id.flatten())
    .bind(sent.geo_lat.flatten())
    .bind(sent.geo_lon.flatten())
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row = defect(&mut change, project, &row_id).await?;
    let reply = Reply::json(&row)?.created();
    done(change, reply)
}

async fn update_defect(ctx: Ctx, _: Principal, new: DefectPatch, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("defect_id")?;
    let row = defect(&mut change, project, id).await?;
    let sent = new.0;
    let mut update = Update::new("oe_dlp_defect");
    macro_rules! texts {
        ($($column:ident),*) => {$(
            if let Some(value) = sent.$column {
                update.set(stringify!($column), &row.$column, value);
            }
        )*};
    }
    macro_rules! days {
        ($($column:ident),*) => {$(
            if let Some(value) = sent.$column {
                if row.$column != value.map(|day| day.to_string()) {
                    update.put(stringify!($column), value, "");
                }
            }
        )*};
    }
    macro_rules! degrees {
        ($($column:ident),*) => {$(
            if let Some(value) = sent.$column {
                if row.$column.as_ref().map(|stored| stored.0) != value {
                    update.put(stringify!($column), value, "");
                }
            }
        )*};
    }
    texts!(severity, responsible_party, punchlist_id, ncr_id);
    days!(raised_date, due_date, rectified_date);
    degrees!(geo_lat, geo_lon);
    if let Some(reference) = sent.reference {
        update.set("reference", &row.reference, reference);
    }
    if let Some(description) = sent.description {
        update.set("description", &row.description, description);
    }
    if let Some(status) = sent.status {
        update.set("status", &row.status, status);
    }
    update.run(id, change.db()).await?;
    let row = defect(&mut change, project, id).await?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn remove_defect_photo(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("defect_id")?;
    let index = ctx.word("index")?;
    let digits = index.strip_prefix('-').unwrap_or(index);
    if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return Err(Stop::Forward("an index Python reads its own way"));
    }
    let index: i64 = index.parse().map_err(|_| Stop::Forward("a large number"))?;
    defect(&mut change, project, id).await?;
    let text: Option<String> = sqlx::query_scalar("SELECT photos::text FROM oe_dlp_defect WHERE id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let mut photos: Vec<Map<String, Value>> = match text {
        Some(text) => serde_json::from_str(&text).map_err(|_| Stop::Forward("stored photos of another shape"))?,
        None => Vec::new(),
    };
    let found = usize::try_from(index).ok().filter(|index| *index < photos.len());
    let Some(found) = found else {
        let detail = format!("Photo index {index} out of range");
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, &detail));
    };
    photos.remove(found);
    let photos = Value::Array(photos.into_iter().map(Value::Object).collect());
    if !stored::alike(&photos) {
        return Err(Stop::Forward("stored photos of another shape"));
    }
    let mut update = Update::new("oe_dlp_defect");
    update.put("photos", json::dumps(&photos), "::text::json");
    update.run(id, change.db()).await?;
    let row = defect(&mut change, project, id).await?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}
