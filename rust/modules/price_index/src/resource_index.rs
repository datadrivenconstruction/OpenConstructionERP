//! The resource-index method for positions that are sent and for a bill, and the choices kept on a bill.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, day, flag, list, one_of, record, stripped, text},
    json,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    boq_settings, quarter,
    resource_estimate::{
        Bill, CURRENCY, Choices, Estimate, Frame, Index, Kind, Norm, Position, Resource, Row, Vat, estimate, map_bill,
        refuse,
    },
    write::{SILENT, absent},
};

/// From nothing to a million millions.
fn figure(value: &Value) -> Option<Num> {
    amount(value).filter(|number| {
        !number.is_negative() && number.compare(Num::new(1_000_000_000_000, 0)).is_ok_and(std::cmp::Ordering::is_le)
    })
}

fn resource(value: &Value) -> Option<Resource> {
    let fields = Fields::of(value)?;
    let words = |name, most| fields.get(name, stripped(0, most)).ok()?.or(String::new()).ok();
    let kind = fields.get("kind", one_of(&["labor", "machine", "operator", "material"])).ok()?.required().ok()?;
    Some(Resource {
        code: words("code", 120)?,
        name: words("name", 500)?,
        unit: words("unit", 40)?,
        kind: Kind::read(&kind)?,
        quantity: fields.get("quantity", figure).ok()?.required().ok()?,
        price: fields.get("base_unit_price", figure).ok()?.required().ok()?,
    })
}

fn position(value: &Value) -> Option<Position> {
    let fields = Fields::of(value)?;
    let words = |name, most| fields.get(name, stripped(0, most)).ok()?.or(String::new()).ok();
    Some(Position {
        reference: words("ref", 64)?,
        ordinal: words("ordinal", 50)?,
        description: words("description", 2000)?,
        unit: words("unit", 40)?,
        quantity: fields.get("quantity", figure).ok()?.required().ok()?,
        work_type: fields.get("work_type", stripped(1, 64)).ok()?.required().ok()?,
        source: "explicit",
        resources: fields.get("resources", list(0, 500, resource)).ok()?.or(Vec::new()).ok()?,
    })
}

pub struct Asked {
    region: String,
    quarter: String,
    day: Option<String>,
    positions: Vec<Position>,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut positions = fields.get("positions", list(0, 5000, position))?.required()?;
        for (at, position) in positions.iter_mut().enumerate() {
            for name in [&mut position.reference, &mut position.ordinal] {
                if name.is_empty() {
                    *name = (at + 1).to_string();
                }
            }
        }
        Ok(Self {
            region: fields.get("region_code", stripped(1, 64))?.required()?.to_uppercase(),
            quarter: quarter(&fields.get("quarter", text(1, 64))?.required()?)?,
            day: fields.get("on_date", day)?.optional().map(|day| day.to_string()),
            positions,
        })
    }
}

/// The work type by position, without the blank ones.
fn work_types(sent: Map<String, Value>) -> Result<Map<String, Value>, Stop> {
    let read = stripped(0, 64);
    let mut kept = Map::new();
    for (position, code) in sent {
        let code = read(&code).ok_or(Stop::Forward("a work type Python refuses or trims otherwise"))?;
        if !position.is_empty() && !code.is_empty() {
            kept.insert(position, code.into());
        }
    }
    Ok(kept)
}

impl Input for Choices {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let period = fields.get("quarter", stripped(0, 7))?.or(String::new())?;
        let sent = fields.get("work_types", |value| record(value).filter(|sent| sent.len() <= 20_000))?;
        Ok(Self {
            region: fields.get("region_code", stripped(0, 64))?.or(String::new())?.to_uppercase(),
            quarter: if period.is_empty() { period } else { quarter(&period)? },
            default_work_type: fields.get("default_work_type", stripped(0, 64))?.or(String::new())?,
            work_types: work_types(sent.or(Map::new())?)?,
            at_base_prices: fields.get("resources_at_base_prices", flag)?.or(false)?,
        })
    }
}

pub struct AskedOfBill {
    choices: Choices,
    day: Option<String>,
}

impl Input for AskedOfBill {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let day = fields.get("on_date", day)?.optional().map(|day| day.to_string());
        Ok(Self { choices: Choices::read(ctx, fields)?, day })
    }
}

#[derive(FromRow)]
struct Tax {
    name: String,
    rate: String,
    combination: String,
    place: Option<String>,
    standard: bool,
    metadata: Option<Stored<Record>>,
}

const TAXES: &str = "SELECT tax_name AS name, rate_pct AS rate, combination, subdivision_code AS place, \
     is_default AS standard, metadata::text AS metadata FROM oe_i18n_tax_config WHERE country_code = 'RU' \
     AND (effective_from IS NULL OR effective_from COLLATE \"C\" <= $1) \
     AND (effective_to IS NULL OR effective_to COLLATE \"C\" >= $1)";

fn awaits_confirmation(tax: &Tax) -> bool {
    let notes = tax.metadata.as_ref().and_then(|stored| stored.0.get("local_confirmation")).and_then(Value::as_object);
    notes.is_some_and(|notes| {
        notes.get("required").is_some_and(json::truthy)
            && notes.get("status").and_then(Value::as_str) != Some("confirmed")
    })
}

/// The standard rate of a country that is taxed as a whole. Everything that needs the rules of
/// `tax_rules.py` beyond that is Python's.
fn standard(taxes: Vec<Tax>, day: &str) -> Result<Vat, Stop> {
    if taxes.is_empty() {
        let reason = format!("No tax rate is on file for country RU on {day}.");
        let message = format!("no VAT rate for RU on {day}: {reason}");
        return Err(refuse(&message, "vat_unresolved", json!({"on_date": day, "reason": reason})));
    }
    let whole = |tax: &Tax| ["national", "federal"].contains(&tax.combination.as_str()) && tax.place.is_none();
    if !taxes.iter().all(whole) || taxes.iter().any(awaits_confirmation) {
        return Err(Stop::Forward("rates that Python combines"));
    }
    let mut flagged = taxes.into_iter().filter(|tax| tax.standard);
    let (Some(one), None) = (flagged.next(), flagged.next()) else {
        return Err(Stop::Forward("not one standard rate"));
    };
    // `format_rate` leaves no zeros at the end.
    let text = one.rate.as_str();
    let short = if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.') } else { text };
    let rate = Num::read(short)?.filter(|rate| !rate.is_negative());
    Ok(Vat { rate: rate.ok_or(Stop::Forward("a tax rate that is no number"))?, name: one.name })
}

/// `_run`: what is on file for the region, the quarter and the day.
async fn run(ctx: &Ctx, frame: Frame, positions: Vec<Position>, bill: Bill) -> Result<Estimate, Stop> {
    let indices: Vec<Index> = sqlx::query_as(
        "SELECT resource_group, index_value::text AS value, source, is_sample FROM oe_price_index_resource_index \
         WHERE region_code = $1 AND quarter = $2",
    )
    .bind(&frame.region)
    .bind(&frame.quarter)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let norms: Vec<Norm> = sqlx::query_as(
        "SELECT work_type_code AS code, label, nr_pct::text AS nr, sp_pct::text AS sp, source, is_sample \
         FROM oe_price_index_overhead_norm",
    )
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let taxes: Vec<Tax> = sqlx::query_as(TAXES).bind(&frame.day).fetch_all(&ctx.pool).await.map_err(failed)?;
    let vat = standard(taxes, &frame.day)?;
    let indices: HashMap<String, Index> =
        indices.into_iter().map(|index| (index.resource_group.clone(), index)).collect();
    let norms: HashMap<String, Norm> = norms.into_iter().map(|norm| (norm.code.clone(), norm)).collect();
    estimate(frame, positions, &indices, &norms, vat, bill)
}

/// The day that was sent, or today.
async fn day_of(sent: Option<String>, change: &mut Change) -> Result<String, Stop> {
    match sent {
        Some(day) => Ok(day),
        None => Ok(change.now().await?.chars().take(10).collect()),
    }
}

pub async fn compute(ctx: Ctx, _: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let day = day_of(asked.day, &mut change).await?;
    let frame = Frame { region: asked.region, quarter: asked.quarter, day, currency: CURRENCY.to_owned() };
    let answer = run(&ctx, frame, asked.positions, Bill::default()).await?;
    Ok(change.done(Reply::json(&answer)?, SILENT.0, SILENT.1))
}

/// The project of the bill, which the caller may see.
async fn project_of(ctx: &Ctx, user: &Principal, bill: &str) -> Result<String, Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_boq_boq WHERE id = $1")
        .bind(bill)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or_else(|| absent("BOQ not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(project)
}

pub async fn compute_boq(ctx: Ctx, user: Principal, asked: AskedOfBill, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("boq_id")?;
    let project = project_of(&ctx, &user, id).await?;
    let AskedOfBill { choices, day } = asked;
    if choices.region.is_empty() || choices.quarter.is_empty() {
        let message = "choose the region and the quarter of the indices first";
        return Err(refuse(message, "settings_incomplete", Value::Null));
    }
    let (name, currency): (String, Option<String>) = sqlx::query_as(
        "SELECT b.name, p.currency FROM oe_boq_boq b JOIN oe_projects_project p ON p.id = b.project_id WHERE b.id = $1",
    )
    .bind(id)
    .fetch_one(&ctx.pool)
    .await?;
    let currency = Some(py_strip(currency.as_deref().unwrap_or_default()).to_uppercase())
        .filter(|code| !code.is_empty())
        .unwrap_or_else(|| CURRENCY.to_owned());
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT id, ordinal, description, unit, quantity, unit_rate, price_basis, metadata::text AS metadata \
         FROM oe_boq_position WHERE boq_id = $1 ORDER BY sort_order, ordinal",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let (positions, excluded) = map_bill(&rows, &currency, &choices)?;
    let day = day_of(day, &mut change).await?;
    let bill = Bill { id: Some(Id(id.to_owned())), name: Some(name), project: Some(Id(project)), excluded };
    let frame = Frame { region: choices.region, quarter: choices.quarter, day, currency };
    let answer = run(&ctx, frame, positions, bill).await?;
    Ok(change.done(Reply::json(&answer)?, SILENT.0, SILENT.1))
}

pub async fn put_settings(ctx: Ctx, user: Principal, new: Choices, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("boq_id")?;
    project_of(&ctx, &user, id).await?;
    let kept: Option<(bool, Option<String>)> =
        sqlx::query_as("SELECT is_locked, metadata::text FROM oe_boq_boq WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (locked, stored) = kept.ok_or_else(|| absent("BOQ not found"))?;
    if locked {
        let message = ctx.texts("core/validation/messages")?.say("errors.boq_locked", &[])?;
        return Err(Refusal::new(StatusCode::CONFLICT, message).into());
    }
    let now = change.now().await?.replace('Z', "+00:00");
    let chosen = json!({
        "region_code": new.region,
        "quarter": new.quarter,
        "default_work_type": new.default_work_type,
        "work_types": new.work_types,
        "resources_at_base_prices": new.at_base_prices,
        "updated_by": user.id,
        "updated_at": now,
    });
    let answer = chosen.as_object().and_then(boq_settings);
    // A region may grow beyond its limit in capitals, and is then read back as nothing.
    let reply = Reply::json(&answer.ok_or(Stop::Forward("choices Python reads back otherwise"))?)?;
    let mut update = Update::new("oe_boq_boq");
    let sent = Map::from_iter([("ru_resource_index".to_owned(), chosen)]);
    update.put("metadata", json::merged(stored.as_deref().unwrap_or("null"), sent)?, "::text::json");
    update.run(id, change.db()).await?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tax(name: &str, rate: &str, standard: bool) -> Tax {
        let (name, rate, combination) = (name.to_owned(), rate.to_owned(), "national".to_owned());
        Tax { name, rate, combination, place: None, standard, metadata: None }
    }

    #[test]
    fn the_standard_rate_is_the_flagged_one() {
        let vat = standard(vec![tax("reduced", "10.0", false), tax("full", "20.0", true)], "2025-03-01").unwrap();
        assert_eq!((vat.rate.to_string().as_str(), vat.name.as_str()), ("20", "full"));
        assert!(matches!(standard(vec![tax("a", "1", true), tax("b", "2", true)], "x"), Err(Stop::Forward(_))));
        let Err(Stop::Refuse(refusal)) = standard(Vec::new(), "1990-01-01") else { panic!("no refusal") };
        assert_eq!(
            refusal.detail["message"],
            "no VAT rate for RU on 1990-01-01: No tax rate is on file for country RU on 1990-01-01."
        );
    }

    #[test]
    fn a_position_is_read_whole_or_not_at_all() {
        let sent = json!({"quantity": "1.50", "work_type": " a ", "resources": [
            {"kind": "labor", "quantity": 2, "base_unit_price": "3"},
        ]});
        let read = position(&sent).unwrap();
        assert_eq!((read.quantity.to_string().as_str(), read.work_type.as_str()), ("1.50", "a"));
        assert!(position(&json!({"quantity": "-1", "work_type": "a"})).is_none());
        assert!(position(&json!({"quantity": 1, "work_type": "a", "resources": [{"kind": "x"}]})).is_none());
    }
}
