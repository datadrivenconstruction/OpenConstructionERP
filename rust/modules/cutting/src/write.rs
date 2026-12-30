//! Creating, editing and deleting cutting jobs, their pieces and their stock. Python keeps no history
//! of these and publishes no event.

use std::collections::HashSet;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{amount, decimal, flag, id, list, one_of, stripped, whole},
    new_id,
    num::Num,
    projects,
    stored::failed,
};
use serde_json::{Map, Value};
use sqlx::PgConnection;

use crate::single;

const NEEDS_WIDTHS: &str = "Sheet jobs need width_mm on every piece and stock entry";
const HELD: &str = "SELECT project_id, kind FROM oe_cutting_job WHERE id = $1 FOR UPDATE";

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("cutting jobs keep no history"), Events::Silent("and publish no event"))
}

// The fields.

/// A `finite_decimal(digits, places)` of at most `most`, above zero if `positive` and never below it.
/// A figure near a bound, which rounding could move across it, is left to Python.
fn figure(digits: u32, places: u32, most: u64, positive: bool) -> impl Fn(&Value) -> Option<String> {
    move |value| {
        let limit = Num::new(u128::from(most), 0);
        let within = |number: Num| {
            let above = !number.is_negative() && !(positive && number.is_zero());
            above && number.compare(limit).is_ok_and(|order| order.is_le())
        };
        amount(value).filter(|number| within(*number))?;
        decimal(digits, places)(value).filter(|number| within(*number)).map(|number| number.to_string())
    }
}

/// `unit_cost`, which the column rounds and not the schema.
fn cost(value: &Value) -> Option<String> {
    let number = amount(value).filter(|number| !number.is_negative())?;
    number.compare(Num::new(100_000_000, 0)).ok().filter(|order| order.is_le())?;
    Some(number.to_string())
}

fn length(value: &Value) -> Option<String> {
    figure(12, 1, 1_000_000, true)(value)
}

fn required<T>(item: &Map<String, Value>, key: &str, read: impl Fn(&Value) -> Option<T>) -> Option<T> {
    read(item.get(key)?)
}

fn or<T>(item: &Map<String, Value>, key: &str, default: T, read: impl Fn(&Value) -> Option<T>) -> Option<T> {
    match item.get(key) {
        None => Some(default),
        Some(value) => read(value),
    }
}

/// `X | None = None`.
fn maybe<T>(item: &Map<String, Value>, key: &str, read: impl Fn(&Value) -> Option<T>) -> Option<Option<T>> {
    match item.get(key) {
        None | Some(Value::Null) => Some(None),
        Some(value) => read(value).map(Some),
    }
}

pub struct Piece {
    mark: String,
    label: String,
    length: String,
    width: Option<String>,
    quantity: i64,
    rotatable: bool,
    source: Option<String>,
}

fn piece(value: &Value) -> Option<Piece> {
    let item = value.as_object()?;
    Some(Piece {
        mark: required(item, "ref", stripped(1, 64))?,
        label: or(item, "label", String::new(), stripped(0, 255))?,
        length: required(item, "length_mm", length)?,
        width: maybe(item, "width_mm", length)?,
        quantity: or(item, "quantity", 1, whole(1, 100_000))?,
        rotatable: or(item, "rotatable", true, flag)?,
        source: maybe(item, "source_ref", stripped(0, 255))?,
    })
}

pub struct Stock {
    mark: String,
    label: String,
    length: String,
    width: Option<String>,
    unit_cost: String,
    available: Option<i64>,
    offcut: bool,
    inventory: Option<String>,
}

fn stock(value: &Value) -> Option<Stock> {
    let item = value.as_object()?;
    Some(Stock {
        mark: required(item, "ref", stripped(1, 64))?,
        label: or(item, "label", String::new(), stripped(0, 255))?,
        length: required(item, "length_mm", length)?,
        width: maybe(item, "width_mm", length)?,
        unit_cost: or(item, "unit_cost", "0".to_owned(), cost)?,
        available: maybe(item, "available", whole(0, 1_000_000))?,
        offcut: or(item, "is_offcut", false, flag)?,
        inventory: maybe(item, "inventory_item_id", id)?,
    })
}

/// A list whose refs are each used once. Python refuses the others.
fn cut_list(value: &Value) -> Option<Vec<Piece>> {
    let pieces = list(0, 5000, piece)(value)?;
    let mut seen = HashSet::new();
    pieces.iter().all(|piece| seen.insert(piece.mark.as_str())).then_some(())?;
    Some(pieces)
}

fn offer(value: &Value) -> Option<Vec<Stock>> {
    let stocks = list(0, 500, stock)(value)?;
    let mut seen = HashSet::new();
    stocks.iter().all(|stock| seen.insert(stock.mark.as_str())).then_some(())?;
    Some(stocks)
}

// The rows.

/// All pieces in one statement, in the order they were sent.
async fn add_pieces(db: &mut PgConnection, job: &str, pieces: &[Piece]) -> Result<(), Stop> {
    let ids: Vec<String> = pieces.iter().map(|_| new_id()).collect();
    sqlx::query(
        "INSERT INTO oe_cutting_piece (id, created_at, updated_at, job_id, ref, label, length_mm, width_mm, \
         quantity, rotatable, source_ref, sort_order) SELECT u.id, now(), now(), $1, u.mark, u.label, \
         u.len::numeric, u.wid::numeric, u.quantity, u.rotatable, u.source, (u.pos - 1)::int \
         FROM unnest($2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::bigint[], $8::boolean[], \
         $9::text[]) WITH ORDINALITY u(id, mark, label, len, wid, quantity, rotatable, source, pos)",
    )
    .bind(job)
    .bind(ids)
    .bind(pieces.iter().map(|p| p.mark.clone()).collect::<Vec<_>>())
    .bind(pieces.iter().map(|p| p.label.clone()).collect::<Vec<_>>())
    .bind(pieces.iter().map(|p| p.length.clone()).collect::<Vec<_>>())
    .bind(pieces.iter().map(|p| p.width.clone()).collect::<Vec<_>>())
    .bind(pieces.iter().map(|p| p.quantity).collect::<Vec<_>>())
    .bind(pieces.iter().map(|p| p.rotatable).collect::<Vec<_>>())
    .bind(pieces.iter().map(|p| p.source.clone()).collect::<Vec<_>>())
    .execute(db)
    .await?;
    Ok(())
}

async fn add_stocks(db: &mut PgConnection, job: &str, stocks: &[Stock]) -> Result<(), Stop> {
    let ids: Vec<String> = stocks.iter().map(|_| new_id()).collect();
    sqlx::query(
        "INSERT INTO oe_cutting_stock (id, created_at, updated_at, job_id, ref, label, length_mm, width_mm, \
         unit_cost, available, is_offcut, inventory_item_id, sort_order) SELECT u.id, now(), now(), $1, u.mark, \
         u.label, u.len::numeric, u.wid::numeric, u.cost::numeric, u.available, u.offcut, u.inventory, \
         (u.pos - 1)::int FROM unnest($2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::text[], \
         $8::bigint[], $9::boolean[], $10::text[]) WITH ORDINALITY \
         u(id, mark, label, len, wid, cost, available, offcut, inventory, pos)",
    )
    .bind(job)
    .bind(ids)
    .bind(stocks.iter().map(|s| s.mark.clone()).collect::<Vec<_>>())
    .bind(stocks.iter().map(|s| s.label.clone()).collect::<Vec<_>>())
    .bind(stocks.iter().map(|s| s.length.clone()).collect::<Vec<_>>())
    .bind(stocks.iter().map(|s| s.width.clone()).collect::<Vec<_>>())
    .bind(stocks.iter().map(|s| s.unit_cost.clone()).collect::<Vec<_>>())
    .bind(stocks.iter().map(|s| s.available).collect::<Vec<_>>())
    .bind(stocks.iter().map(|s| s.offcut).collect::<Vec<_>>())
    .bind(stocks.iter().map(|s| s.inventory.clone()).collect::<Vec<_>>())
    .execute(db)
    .await?;
    Ok(())
}

/// The job of the path and its kind, locked, if the user may open its project.
async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String), Stop> {
    let id = ctx.id("job_id")?.to_owned();
    let row: Option<(String, String)> =
        sqlx::query_as(HELD).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let (project, kind) = row.ok_or(Stop::Forward("no such cutting job"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok((id, kind))
}

async fn answer(mut change: Change, id: &str) -> Result<Written, Stop> {
    let reply = single::written(change.db(), id).await?;
    Ok(done(change, reply))
}

// Jobs.

pub struct NewJob {
    project: String,
    name: String,
    kind: String,
    material: String,
    kerf: String,
    trim: String,
    min_offcut: String,
    threshold: String,
    unit_mass: Option<String>,
    currency: String,
    position: Option<String>,
    requisition: Option<String>,
    notes: Option<String>,
    pieces: Vec<Piece>,
    stocks: Vec<Stock>,
}

impl Input for NewJob {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let job = Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: fields.get("kind", one_of(&["linear", "sheet"]))?.or("linear".into())?,
            material: fields.get("material", stripped(0, 120))?.or(String::new())?,
            kerf: fields.get("kerf_mm", figure(8, 2, 100, false))?.or("0".into())?,
            trim: fields.get("trim_mm", figure(8, 2, 10_000, false))?.or("0".into())?,
            min_offcut: fields.get("min_offcut_mm", figure(12, 1, 1_000_000, false))?.or("0".into())?,
            threshold: fields.get("yield_threshold_pct", figure(5, 2, 100, false))?.or("85".into())?,
            unit_mass: fields.get("unit_mass_kg", figure(12, 4, 100_000, true))?.optional(),
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            position: fields.get("boq_position_id", id)?.optional(),
            requisition: fields.get("procurement_req_item_id", id)?.optional(),
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
            pieces: fields.get("pieces", cut_list)?.or(Vec::new())?,
            stocks: fields.get("stocks", offer)?.or(Vec::new())?,
        };
        let narrow = job.pieces.iter().any(|p| p.width.is_none()) || job.stocks.iter().any(|s| s.width.is_none());
        if job.kind == "sheet" && narrow {
            return Err(Stop::Forward("a sheet job with a width missing"));
        }
        Ok(job)
    }
}

pub async fn create_job(_: Ctx, user: Principal, new: NewJob, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_cutting_job (id, created_at, updated_at, project_id, name, kind, material, kerf_mm, trim_mm, \
         min_offcut_mm, yield_threshold_pct, unit_mass_kg, currency, source_type, boq_position_id, \
         procurement_req_item_id, status, notes, created_by) VALUES ($1, now(), now(), $2, $3, $4, $5, \
         $6::text::numeric, $7::text::numeric, $8::text::numeric, $9::text::numeric, $10::text::numeric, $11, \
         'manual', $12, $13, 'draft', $14, $15)",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.material)
    .bind(&new.kerf)
    .bind(&new.trim)
    .bind(&new.min_offcut)
    .bind(&new.threshold)
    .bind(&new.unit_mass)
    .bind(&new.currency)
    .bind(&new.position)
    .bind(&new.requisition)
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    add_pieces(change.db(), &id, &new.pieces).await?;
    add_stocks(change.db(), &id, &new.stocks).await?;
    let reply = single::written(change.db(), &id).await?.created();
    Ok(done(change, reply))
}

/// What a change of a job sends. A `null` on a column that cannot be empty changes nothing.
pub struct JobChange {
    name: Option<String>,
    material: Option<String>,
    kerf: Option<String>,
    trim: Option<String>,
    min_offcut: Option<String>,
    threshold: Option<String>,
    unit_mass: Option<Option<String>>,
    currency: Option<String>,
    position: Option<Option<String>>,
    requisition: Option<Option<String>>,
    notes: Option<Option<String>>,
}

impl Input for JobChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            material: fields.get("material", stripped(0, 120))?.optional(),
            kerf: fields.get("kerf_mm", figure(8, 2, 100, false))?.optional(),
            trim: fields.get("trim_mm", figure(8, 2, 10_000, false))?.optional(),
            min_offcut: fields.get("min_offcut_mm", figure(12, 1, 1_000_000, false))?.optional(),
            threshold: fields.get("yield_threshold_pct", figure(5, 2, 100, false))?.optional(),
            unit_mass: fields.get("unit_mass_kg", figure(12, 4, 100_000, true))?.sent(),
            currency: fields.get("currency", stripped(0, 10))?.optional(),
            position: fields.get("boq_position_id", id)?.sent(),
            requisition: fields.get("procurement_req_item_id", id)?.sent(),
            notes: fields.get("notes", stripped(0, 5000))?.sent(),
        })
    }
}

/// One statement, which leaves the row and its `updated_at` alone when nothing would differ.
const CHANGE: &str = "WITH asked AS (SELECT t.id, coalesce($2, t.name) AS name, coalesce($3, t.material) AS material, \
     coalesce($4::text::numeric, t.kerf_mm) AS kerf_mm, coalesce($5::text::numeric, t.trim_mm) AS trim_mm, \
     coalesce($6::text::numeric, t.min_offcut_mm) AS min_offcut_mm, \
     coalesce($7::text::numeric, t.yield_threshold_pct) AS yield_threshold_pct, \
     CASE WHEN $8 THEN $9::text::numeric ELSE t.unit_mass_kg END AS unit_mass_kg, \
     coalesce($10, t.currency) AS currency, CASE WHEN $11 THEN $12 ELSE t.boq_position_id END AS boq_position_id, \
     CASE WHEN $13 THEN $14 ELSE t.procurement_req_item_id END AS procurement_req_item_id, \
     CASE WHEN $15 THEN $16 ELSE t.notes END AS notes FROM oe_cutting_job t WHERE t.id = $1) \
     UPDATE oe_cutting_job j SET name = n.name, material = n.material, kerf_mm = n.kerf_mm, trim_mm = n.trim_mm, \
     min_offcut_mm = n.min_offcut_mm, yield_threshold_pct = n.yield_threshold_pct, unit_mass_kg = n.unit_mass_kg, \
     currency = n.currency, boq_position_id = n.boq_position_id, \
     procurement_req_item_id = n.procurement_req_item_id, notes = n.notes, status = 'draft', updated_at = now() \
     FROM asked n WHERE j.id = n.id AND (j.status, j.name, j.material, j.kerf_mm, j.trim_mm, j.min_offcut_mm, \
     j.yield_threshold_pct, j.unit_mass_kg, j.currency, j.boq_position_id, j.procurement_req_item_id, j.notes) \
     IS DISTINCT FROM ('draft', n.name, n.material, n.kerf_mm, n.trim_mm, n.min_offcut_mm, n.yield_threshold_pct, \
     n.unit_mass_kg, n.currency, n.boq_position_id, n.procurement_req_item_id, n.notes)";

pub async fn update_job(ctx: Ctx, user: Principal, sent: JobChange, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = held(&ctx, &user, &mut change).await?;
    sqlx::query(CHANGE)
        .bind(&id)
        .bind(&sent.name)
        .bind(&sent.material)
        .bind(&sent.kerf)
        .bind(&sent.trim)
        .bind(&sent.min_offcut)
        .bind(&sent.threshold)
        .bind(sent.unit_mass.is_some())
        .bind(sent.unit_mass.flatten())
        .bind(&sent.currency)
        .bind(sent.position.is_some())
        .bind(sent.position.flatten())
        .bind(sent.requisition.is_some())
        .bind(sent.requisition.flatten())
        .bind(sent.notes.is_some())
        .bind(sent.notes.flatten())
        .execute(change.db())
        .await?;
    answer(change, &id).await
}

pub async fn delete_job(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = held(&ctx, &user, &mut change).await?;
    // Pieces, stock and plans go with the job by their foreign keys.
    sqlx::query("DELETE FROM oe_cutting_job WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Cut list and stock.

pub struct NewPieces(Vec<Piece>);

impl Input for NewPieces {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("pieces", cut_list)?.or(Vec::new())?))
    }
}

pub struct NewStocks(Vec<Stock>);

impl Input for NewStocks {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("stocks", offer)?.or(Vec::new())?))
    }
}

/// A job whose list was replaced is a draft again. Python writes the job row only if it was none.
async fn redraft(change: &mut Change, id: &str) -> Result<(), Stop> {
    sqlx::query("UPDATE oe_cutting_job SET status = 'draft', updated_at = now() WHERE id = $1 AND status <> 'draft'")
        .bind(id)
        .execute(change.db())
        .await?;
    Ok(())
}

fn widths(kind: &str, mut sent: impl Iterator<Item = bool>) -> Result<(), Stop> {
    if kind == "sheet" && sent.any(|missing| missing) {
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, NEEDS_WIDTHS).into());
    }
    Ok(())
}

pub async fn replace_pieces(ctx: Ctx, user: Principal, sent: NewPieces, mut change: Change) -> Result<Written, Stop> {
    let (id, kind) = held(&ctx, &user, &mut change).await?;
    widths(&kind, sent.0.iter().map(|p| p.width.is_none()))?;
    sqlx::query("DELETE FROM oe_cutting_piece WHERE job_id = $1").bind(&id).execute(change.db()).await?;
    add_pieces(change.db(), &id, &sent.0).await?;
    redraft(&mut change, &id).await?;
    answer(change, &id).await
}

pub async fn replace_stocks(ctx: Ctx, user: Principal, sent: NewStocks, mut change: Change) -> Result<Written, Stop> {
    let (id, kind) = held(&ctx, &user, &mut change).await?;
    widths(&kind, sent.0.iter().map(|s| s.width.is_none()))?;
    sqlx::query("DELETE FROM oe_cutting_stock WHERE job_id = $1").bind(&id).execute(change.db()).await?;
    add_stocks(change.db(), &id, &sent.0).await?;
    redraft(&mut change, &id).await?;
    answer(change, &id).await
}
