//! Removing norms and materials, adding a material, and expanding quantities. A norm is created and
//! changed in `gated.rs`, which runs its validation rules on it.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{amount, decimal, list, stripped, whole},
    new_id,
    num::{Num, Plain},
    stored::failed,
};
use serde::Serialize;
use serde_json::Value;

use crate::Material;

/// `_NUM_MAX`
const MOST: Num = Num::new(1_000_000_000, 0);

pub fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("the norm library keeps no history"),
        Events::Silent("and it publishes no event"),
    )
}

pub fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// Delete the record in the path. The materials of a norm go with it by the key of the database.
async fn remove(
    ctx: &Ctx,
    mut change: Change,
    param: &'static str,
    sql: &'static str,
    absent: &'static str,
) -> Result<Written, Stop> {
    let id = ctx.id(param)?;
    if sqlx::query(sql).bind(id).execute(change.db()).await?.rows_affected() == 0 {
        return Err(missing(absent));
    }
    Ok(done(change, Reply::nothing()))
}

pub async fn delete_norm(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_norm_expansion_norm WHERE id = $1";
    remove(&ctx, change, "norm_id", sql, "Production norm not found").await
}

pub async fn delete_material(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_norm_expansion_material WHERE id = $1";
    remove(&ctx, change, "material_id", sql, "Material not found").await
}

// ── A material of a norm ─────────────────────────────────────────────

pub struct NewMaterial {
    name: String,
    unit: String,
    quantity: Option<Num>,
    sort_order: i64,
}

impl Input for NewMaterial {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The limits hold before the number is rounded and after it.
        let quantity = |value: &Value| {
            amount(value).filter(|number| within(*number))?;
            decimal(18, 6)(value).filter(|number| within(*number))
        };
        let quantity = match fields.get("qty_per_unit", quantity)? {
            oe_core::Field::Null => return Err(Stop::Forward("a number that is null")),
            sent => sent.optional(),
        };
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            unit: fields.get("unit", stripped(1, 20))?.required()?,
            quantity,
            sort_order: fields.get("sort_order", whole(0, 100_000))?.or(0)?,
        })
    }
}

/// `ge=0, le=_NUM_MAX`
pub fn within(number: Num) -> bool {
    !number.is_negative() && number.compare(MOST).is_ok_and(std::cmp::Ordering::is_le)
}

pub async fn add_material(ctx: Ctx, _: Principal, new: NewMaterial, mut change: Change) -> Result<Written, Stop> {
    let norm = ctx.id("norm_id")?;
    // Keeps the norm in place without making a second material wait, as in Python.
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_norm_expansion_norm WHERE id = $1 FOR KEY SHARE")
        .bind(norm)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    if found.is_none() {
        return Err(missing("Production norm not found"));
    }
    let id = new_id();
    // Python answers with the quantity it holds, not with that of the column.
    let quantity = new.quantity.map_or_else(|| "0".to_owned(), |number| number.to_string());
    // No order sent, or 0: after the last one.
    sqlx::query(
        "INSERT INTO oe_norm_expansion_material (id, created_at, updated_at, norm_id, name, unit, qty_per_unit, \
         sort_order) \
         SELECT $1, now, now, $2, $3, $4, $5::text::numeric, COALESCE(NULLIF($6::bigint, 0), \
         (SELECT COALESCE(max(sort_order), -1) + 1 FROM oe_norm_expansion_material WHERE norm_id = $2))::int \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(norm)
    .bind(&new.name)
    .bind(&new.unit)
    .bind(&quantity)
    .bind(new.sort_order)
    .execute(change.db())
    .await?;
    let mut material: Material = sqlx::query_as(concat!(
        "SELECT m.id, m.norm_id, m.name, m.unit, m.qty_per_unit::text AS qty_per_unit, m.sort_order, ",
        oe_core::moment!("m.created_at"),
        " AS created_at, ",
        oe_core::moment!("m.updated_at"),
        " AS updated_at FROM oe_norm_expansion_material m WHERE m.id = $1"
    ))
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    material.qty_per_unit = quantity;
    let reply = Reply::json(&material)?.created();
    Ok(done(change, reply))
}

// ── Expansion ────────────────────────────────────────────────────────

pub struct Wanted {
    work_key: String,
    quantity: Num,
}

fn wanted(fields: &Fields) -> Result<Wanted, Stop> {
    let positive = |value: &Value| amount(value).filter(|number| number.is_positive() && within(*number));
    Ok(Wanted {
        work_key: fields.get("work_key", stripped(1, 120))?.required()?,
        quantity: fields.get("quantity", positive)?.required()?,
    })
}

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        wanted(fields)
    }
}

pub struct Batch(Vec<Wanted>);

impl Input for Batch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let item = |value| Fields::of(value).and_then(|fields| wanted(&fields).ok());
        Ok(Self(fields.get("items", list(1, 500, item))?.required()?))
    }
}

#[derive(Serialize)]
struct Demand {
    name: String,
    unit: String,
    qty: Plain,
}

#[derive(Serialize)]
struct Expansion {
    work_key: String,
    name: String,
    unit: String,
    quantity: Plain,
    labor_hours: Plain,
    machine_hours: Plain,
    materials: Vec<Demand>,
}

#[derive(Serialize)]
struct Expansions {
    results: Vec<Expansion>,
    unmatched: Vec<String>,
}

#[derive(sqlx::FromRow)]
struct Coefficients {
    id: String,
    work_key: String,
    name: String,
    unit: String,
    labor_hours_per_unit: Num,
    machine_hours_per_unit: Num,
}

#[derive(sqlx::FromRow)]
struct Consumed {
    norm_id: String,
    name: String,
    unit: String,
    qty_per_unit: Num,
}

/// The demand behind each item, and the keys no norm has. One question for all norms, one for all
/// their materials.
async fn expanded(change: &mut Change, items: &[Wanted]) -> Result<Expansions, Stop> {
    let keys: Vec<&str> = items.iter().map(|item| item.work_key.as_str()).collect();
    let norms: Vec<Coefficients> = sqlx::query_as(
        "SELECT id, work_key, name, unit, labor_hours_per_unit::text AS labor_hours_per_unit, \
                machine_hours_per_unit::text AS machine_hours_per_unit \
         FROM oe_norm_expansion_norm WHERE work_key = ANY($1)",
    )
    .bind(&keys)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = norms.iter().map(|norm| norm.id.as_str()).collect();
    let consumed: Vec<Consumed> = sqlx::query_as(
        "SELECT norm_id, name, unit, qty_per_unit::text AS qty_per_unit FROM oe_norm_expansion_material \
         WHERE norm_id = ANY($1) ORDER BY sort_order",
    )
    .bind(&ids)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let mut materials: HashMap<&str, Vec<&Consumed>> = HashMap::new();
    for material in &consumed {
        materials.entry(&material.norm_id).or_default().push(material);
    }
    let by_key: HashMap<&str, &Coefficients> = norms.iter().map(|norm| (norm.work_key.as_str(), norm)).collect();
    let demand = |each: Num, quantity: Num| -> Result<Plain, Stop> { each.times(quantity)?.round(4).map(Plain) };
    let (mut results, mut unmatched) = (Vec::new(), Vec::new());
    for item in items {
        let Some(norm) = by_key.get(item.work_key.as_str()) else {
            unmatched.push(item.work_key.clone());
            continue;
        };
        let lines = materials.get(norm.id.as_str()).map(Vec::as_slice).unwrap_or_default();
        results.push(Expansion {
            work_key: norm.work_key.clone(),
            name: norm.name.clone(),
            unit: norm.unit.clone(),
            quantity: Plain(item.quantity),
            labor_hours: demand(norm.labor_hours_per_unit, item.quantity)?,
            machine_hours: demand(norm.machine_hours_per_unit, item.quantity)?,
            materials: lines
                .iter()
                .map(|line| -> Result<Demand, Stop> {
                    let qty = demand(line.qty_per_unit, item.quantity)?;
                    Ok(Demand { name: line.name.clone(), unit: line.unit.clone(), qty })
                })
                .collect::<Result<_, _>>()?,
        });
    }
    Ok(Expansions { results, unmatched })
}

/// Changes nothing: a `POST` is served like the writes.
pub async fn expand_one(_: Ctx, _: Principal, item: Wanted, mut change: Change) -> Result<Written, Stop> {
    let found = expanded(&mut change, std::slice::from_ref(&item)).await?.results.pop();
    let reply = Reply::json(&found.ok_or(Stop::Forward("no norm for the key, which Python says"))?)?;
    Ok(done(change, reply))
}

pub async fn expand_batch(_: Ctx, _: Principal, batch: Batch, mut change: Change) -> Result<Written, Stop> {
    let found = expanded(&mut change, &batch.0).await?;
    let reply = Reply::json(&found)?;
    Ok(done(change, reply))
}
