//! A record added by hand and a record deleted. Python keeps no history of either and publishes no
//! event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{day, decimal, list, one_of, text},
    new_id,
    num::{Num, Plain},
};
use serde::Serialize;
use serde_json::Value;

pub const SILENT: (History, Events) =
    (History::Silent("benchmarks have no history"), Events::Silent("and publish no event"));

struct Element {
    code: String,
    label: String,
    amount: Num,
}

pub struct New {
    kind: String,
    name: String,
    project_type: String,
    country: String,
    region: String,
    currency: String,
    cost_date: String,
    standard: String,
    gfa_m2: Option<Num>,
    functional_unit: String,
    functional_units: Option<Num>,
    total_cost: Option<Num>,
    notes: String,
    elements: Vec<Element>,
}

fn not_below_zero(digits: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| decimal(digits, 2)(value).filter(|amount| !amount.is_negative())
}

fn element(value: &Value) -> Option<Element> {
    let fields = Fields::of(value)?;
    Some(Element {
        code: fields.get("code", text(1, 30)).ok()?.required().ok()?,
        label: fields.get("label", text(0, 255)).ok()?.or(String::new()).ok()?,
        amount: fields.get("amount", not_below_zero(18)).ok()?.required().ok()?,
    })
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let plain = |name: &'static str, least, most| -> Result<String, Stop> {
            fields.get(name, text(least, most))?.or(String::new())
        };
        Ok(Self {
            kind: fields.get("kind", one_of(&["completed", "estimate"]))?.or("completed".to_owned())?,
            name: fields.get("name", text(1, 255))?.required()?,
            project_type: plain("project_type", 0, 50)?,
            country: plain("country", 0, 2)?,
            region: plain("region", 0, 64)?,
            currency: fields.get("currency", text(3, 3))?.required()?,
            cost_date: fields.get("cost_date", day)?.required()?.to_string(),
            // `bench_math.STANDARDS`.
            standard: fields
                .get("standard", one_of(&["din276", "nrm1", "masterformat", "uniformat"]))?
                .or("din276".to_owned())?,
            gfa_m2: fields.get("gfa_m2", not_below_zero(14))?.optional(),
            functional_unit: plain("functional_unit", 0, 30)?,
            functional_units: fields.get("functional_units", not_below_zero(14))?.optional(),
            total_cost: fields.get("total_cost", not_below_zero(18))?.optional(),
            notes: plain("notes", 0, usize::MAX)?,
            elements: fields.get("elements", list(0, usize::MAX, element))?.or(Vec::new())?,
        })
    }
}

#[derive(Serialize)]
struct Kept {
    code: String,
    label: String,
    amount: Plain,
}

/// The record as sent: Python answers with the values it holds, not with those of the columns.
#[derive(Serialize)]
struct Created {
    id: String,
    kind: String,
    project_id: Option<String>,
    name: String,
    project_type: String,
    country: String,
    region: String,
    currency: String,
    cost_date: String,
    standard: String,
    gfa_m2: Option<Plain>,
    functional_unit: String,
    functional_units: Option<Plain>,
    total_cost: Plain,
    is_synthetic: bool,
    source: &'static str,
    elements: Vec<Kept>,
}

pub async fn create(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    // Without a total of its own the record takes the sum of its elements.
    let mut total = new.total_cost.unwrap_or(Num::ZERO);
    if total.is_zero() && !new.elements.is_empty() {
        total = Num::ZERO;
        for element in &new.elements {
            total = total.plus(element.amount)?;
        }
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_cost_benchmarks_record (id, created_at, updated_at, tenant_id, kind, name, project_type, \
         country, region, currency, cost_date, standard, gfa_m2, functional_unit, functional_units, total_cost, \
         is_synthetic, source, notes, created_by, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9::text::date, $10, $11::text::numeric, $12, \
         $13::text::numeric, $14::text::numeric, false, 'manual', $15, $2, '{}'::json FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&user.id)
    .bind(&new.kind)
    .bind(&new.name)
    .bind(&new.project_type)
    .bind(&new.country)
    .bind(&new.region)
    .bind(&new.currency)
    .bind(&new.cost_date)
    .bind(&new.standard)
    .bind(new.gfa_m2.map(|number| number.to_string()))
    .bind(&new.functional_unit)
    .bind(new.functional_units.map(|number| number.to_string()))
    .bind(total.to_string())
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    let mut elements = Vec::with_capacity(new.elements.len());
    for element in new.elements {
        sqlx::query(
            "INSERT INTO oe_cost_benchmarks_element (id, created_at, updated_at, record_id, code, label, amount) \
             SELECT $1, now, now, $2, $3, $4, $5::text::numeric FROM clock_timestamp() now",
        )
        .bind(new_id())
        .bind(&id)
        .bind(&element.code)
        .bind(&element.label)
        .bind(element.amount.to_string())
        .execute(change.db())
        .await?;
        elements.push(Kept { code: element.code, label: element.label, amount: Plain(element.amount) });
    }
    let reply = Reply::json(&Created {
        id,
        kind: new.kind,
        project_id: None,
        name: new.name,
        project_type: new.project_type,
        country: new.country,
        region: new.region,
        currency: new.currency,
        cost_date: new.cost_date,
        standard: new.standard,
        gfa_m2: new.gfa_m2.map(Plain),
        functional_unit: new.functional_unit,
        functional_units: new.functional_units.map(Plain),
        total_cost: Plain(total),
        is_synthetic: false,
        source: "manual",
        elements,
    })?
    .created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    // The elements go with their record, by the foreign key.
    let gone = sqlx::query("DELETE FROM oe_cost_benchmarks_record WHERE id = $1 AND tenant_id = $2")
        .bind(ctx.id("record_id")?)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Benchmark record not found").into());
    }
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}
