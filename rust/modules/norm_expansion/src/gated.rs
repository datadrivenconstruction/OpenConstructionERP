//! A norm is created and changed, and the answer tells what the rules of the module find in it. They
//! refuse nothing.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Stop, Update, Written,
    body::{amount, decimal, flag, list, stripped, whole},
    new_id,
    num::{Num, Plain},
};
use serde_json::Value;
use sqlx::PgConnection;

use crate::{
    Norm,
    rules::{Line, RULES, Subject},
    stored_norm,
    write::{done, missing, within},
};

/// `Decimal18_6` with `ge=0, le=_NUM_MAX`, which hold before the number is rounded and after it.
fn coefficient(value: &Value) -> Option<Num> {
    amount(value).filter(|number| within(*number))?;
    decimal(18, 6)(value).filter(|number| within(*number))
}

pub struct NewNorm {
    work_key: String,
    name: String,
    unit: String,
    category: String,
    labor_hours: Num,
    machine_hours: Num,
    notes: String,
    is_active: bool,
    materials: Vec<NewLine>,
}

struct NewLine {
    name: String,
    unit: String,
    quantity: Num,
    sort_order: i32,
}

fn line(value: &Value) -> Option<NewLine> {
    let read = |fields: Fields| {
        Ok::<_, Stop>(NewLine {
            name: fields.get("name", stripped(1, 255))?.required()?,
            unit: fields.get("unit", stripped(1, 20))?.required()?,
            quantity: fields.get("qty_per_unit", coefficient)?.or(Num::new(0, 0))?,
            sort_order: fields.get("sort_order", place)?.or(0)?,
        })
    };
    read(Fields::of(value)?).ok()
}

fn place(value: &Value) -> Option<i32> {
    i32::try_from(whole(0, 100_000)(value)?).ok()
}

impl Input for NewNorm {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            work_key: fields.get("work_key", stripped(1, 120))?.required()?,
            name: fields.get("name", stripped(0, 255))?.or(String::new())?,
            unit: fields.get("unit", stripped(1, 20))?.required()?,
            category: fields.get("category", stripped(0, 100))?.or(String::new())?,
            labor_hours: fields.get("labor_hours_per_unit", coefficient)?.or(Num::new(0, 0))?,
            machine_hours: fields.get("machine_hours_per_unit", coefficient)?.or(Num::new(0, 0))?,
            notes: fields.get("notes", stripped(0, 2000))?.or(String::new())?,
            is_active: fields.get("is_active", flag)?.or(true)?,
            materials: fields.get("materials", list(0, 200, line))?.or(Vec::new())?,
        })
    }
}

/// Of two requests at once with one key the table refuses the second, which Python then answers.
async fn unused(work_key: &str, db: &mut PgConnection) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_norm_expansion_norm WHERE work_key = $1)")
        .bind(work_key)
        .fetch_one(db)
        .await?;
    if taken {
        return Err(Refusal::new(StatusCode::CONFLICT, format!("work_key already exists: {work_key}")).into());
    }
    Ok(())
}

pub async fn create_norm(ctx: Ctx, _: Principal, new: NewNorm, mut change: Change) -> Result<Written, Stop> {
    unused(&new.work_key, change.db()).await?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_norm_expansion_norm (id, created_at, updated_at, work_key, name, unit, category, \
         labor_hours_per_unit, machine_hours_per_unit, notes, is_active) VALUES ($1, $2::text::timestamptz, \
         $2::text::timestamptz, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9, $10)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.work_key)
    .bind(&new.name)
    .bind(&new.unit)
    .bind(&new.category)
    .bind(new.labor_hours.to_string())
    .bind(new.machine_hours.to_string())
    .bind(&new.notes)
    .bind(new.is_active)
    .execute(change.db())
    .await?;
    let ids: Vec<String> = new.materials.iter().map(|_| new_id()).collect();
    if !ids.is_empty() {
        // No order sent, or 0: the place in the list.
        let place = |(at, line): (i32, &NewLine)| if line.sort_order == 0 { at } else { line.sort_order };
        let lines = &new.materials;
        sqlx::query(
            "INSERT INTO oe_norm_expansion_material (id, created_at, updated_at, norm_id, name, unit, qty_per_unit, \
             sort_order) SELECT m.id, $1::text::timestamptz, $1::text::timestamptz, $2, m.name, m.unit, \
             m.quantity::numeric, m.place \
             FROM unnest($3::text[], $4::text[], $5::text[], $6::text[], $7::int[]) AS m(id, name, unit, quantity, place)",
        )
        .bind(&now)
        .bind(&id)
        .bind(&ids)
        .bind(lines.iter().map(|line| line.name.as_str()).collect::<Vec<_>>())
        .bind(lines.iter().map(|line| line.unit.as_str()).collect::<Vec<_>>())
        .bind(lines.iter().map(|line| line.quantity.to_string()).collect::<Vec<_>>())
        .bind((0..).zip(lines).map(place).collect::<Vec<i32>>())
        .execute(change.db())
        .await?;
    }
    let mut norm = stored_norm(change.db(), &id).await?.ok_or(Stop::Forward("a new norm is gone"))?;
    // Python answers with the numbers and the order it was sent, not with those of the columns.
    norm.labor_hours_per_unit = Plain(new.labor_hours).to_string();
    norm.machine_hours_per_unit = Plain(new.machine_hours).to_string();
    norm.materials.sort_by_key(|material| ids.iter().position(|id| *id == material.id.0));
    for (material, line) in norm.materials.iter_mut().zip(&new.materials) {
        material.qty_per_unit = Plain(line.quantity).to_string();
    }
    judged(&ctx, &mut norm)?;
    let reply = Reply::json(&norm)?.created();
    Ok(done(change, reply))
}

/// What the rules find, for the answer.
fn judged(ctx: &Ctx, norm: &mut Norm) -> Result<(), Stop> {
    let number = |text: &str| Num::read(text)?.ok_or(Stop::Forward("a stored number of another form"));
    let line = |material: &crate::Material| {
        Ok::<_, Stop>(Line {
            name: material.name.clone(),
            unit: material.unit.clone(),
            quantity: number(&material.qty_per_unit)?,
        })
    };
    let subject = Subject {
        work_key: norm.work_key.clone(),
        labor_hours: number(&norm.labor_hours_per_unit)?,
        machine_hours: number(&norm.machine_hours_per_unit)?,
        materials: norm.materials.iter().map(line).collect::<Result<_, _>>()?,
    };
    norm.validation_warnings = RULES.gate_as(ctx, "norm_rules_failed", &subject)?;
    Ok(())
}

pub struct NormFields {
    work_key: Option<String>,
    /// `name`, `unit`, `category` and `notes`.
    texts: [Option<String>; 4],
    labor_hours: Option<Num>,
    machine_hours: Option<Num>,
    is_active: Option<bool>,
}

impl Input for NormFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python refuses a null in any field, also in one it does not know.
        fields.only_known(&[
            "work_key",
            "name",
            "unit",
            "category",
            "notes",
            "labor_hours_per_unit",
            "machine_hours_per_unit",
            "is_active",
        ])?;
        let text = |name, least, most| given(fields.get(name, stripped(least, most))?.sent());
        Ok(Self {
            work_key: text("work_key", 1, 120)?,
            texts: [text("name", 0, 255)?, text("unit", 1, 20)?, text("category", 0, 100)?, text("notes", 0, 2000)?],
            labor_hours: given(fields.get("labor_hours_per_unit", coefficient)?.sent())?,
            machine_hours: given(fields.get("machine_hours_per_unit", coefficient)?.sent())?,
            is_active: given(fields.get("is_active", flag)?.sent())?,
        })
    }
}

fn given<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null, which Python refuses")),
        sent => Ok(sent.flatten()),
    }
}

pub async fn update_norm(ctx: Ctx, _: Principal, new: NormFields, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("norm_id")?;
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_norm_expansion_norm WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    if found.is_none() {
        return Err(missing("Production norm not found"));
    }
    let old = stored_norm(change.db(), id).await?.ok_or(Stop::Forward("a locked norm is gone"))?;
    let mut update = Update::new("oe_norm_expansion_norm");
    if let Some(key) = new.work_key.filter(|key| *key != old.work_key) {
        unused(&key, change.db()).await?;
        update.put("work_key", key, "");
    }
    let columns = [("name", &old.name), ("unit", &old.unit), ("category", &old.category), ("notes", &old.notes)];
    for ((column, old), new) in columns.into_iter().zip(new.texts) {
        if let Some(new) = new {
            update.set(column, old, new);
        }
    }
    let numbers = [
        ("labor_hours_per_unit", &old.labor_hours_per_unit, new.labor_hours),
        ("machine_hours_per_unit", &old.machine_hours_per_unit, new.machine_hours),
    ];
    for (column, old, new) in numbers {
        let Some(new) = new else { continue };
        let old = Num::read(old)?.ok_or(Stop::Forward("a stored number of another form"))?;
        if new.compare(old)?.is_ne() {
            update.put(column, new.to_string(), "::text::numeric");
        }
    }
    if let Some(active) = new.is_active {
        update.set("is_active", &old.is_active, active);
    }
    update.run(id, change.db()).await?;
    let mut norm = stored_norm(change.db(), id).await?.ok_or(Stop::Forward("a locked norm is gone"))?;
    // Python shows a number as it was sent.
    if let Some(hours) = new.labor_hours {
        norm.labor_hours_per_unit = Plain(hours).to_string();
    }
    if let Some(hours) = new.machine_hours {
        norm.machine_hours_per_unit = Plain(hours).to_string();
    }
    judged(&ctx, &mut norm)?;
    let reply = Reply::json(&norm)?;
    Ok(done(change, reply))
}
