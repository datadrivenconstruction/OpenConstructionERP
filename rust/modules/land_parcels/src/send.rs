//! `send_to_boq`: the acquisition cost of a parcel as a line of a bill of the same project.

use oe_core::{
    Change, Ctx, Fields, Input, Principal, Reply, Stop, Update, Written,
    body::{self, text},
    json::dumps,
    new_id,
    num::{Num, Plain},
    stored::failed,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{read, write};

const REFUSED: Stop = Stop::Forward("Python words this refusal");
const ODD: Stop = Stop::Forward("a stored value of another shape");

/// `SendBody`.
pub(crate) struct Send {
    boq: String,
    position: Option<String>,
    description: String,
}

impl Input for Send {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            boq: fields.get("boq_id", body::id)?.required()?,
            position: fields.get("position_id", body::id)?.optional(),
            description: fields.get("description", text(0, 2000))?.or(String::new())?,
        })
    }
}

#[derive(FromRow)]
struct Sent {
    project_id: String,
    cost: Option<String>,
    computed_area: Option<String>,
    legal_area: Option<String>,
    status: String,
    epsg: Option<i32>,
    currency: String,
}

#[derive(FromRow)]
struct Position {
    ordinal: String,
    description: String,
    quantity: Option<String>,
    unit_rate: Option<String>,
    total: Option<String>,
    metadata: Option<String>,
}

#[derive(Serialize)]
struct Answer<'a> {
    position_id: &'a str,
    boq_id: &'a str,
    ordinal: String,
    description: String,
    total: &'a str,
    mode: &'static str,
}

fn record(text: Option<&str>) -> Result<serde_json::Map<String, Value>, Stop> {
    match serde_json::from_str(text.unwrap_or("null")).map_err(|_| ODD)? {
        Value::Object(fields) => Ok(fields),
        Value::Null => Ok(serde_json::Map::new()),
        _ => Err(ODD),
    }
}

pub(crate) async fn send(ctx: Ctx, user: Principal, asked: Send, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("parcel_id")?;
    if !ctx.holds(&user, "survey.confirm")? {
        return Err(Stop::Forward("who may confirm is for Python to say"));
    }
    sqlx::query("SELECT id FROM oe_land_parcel WHERE id = $1 FOR UPDATE").bind(id).execute(change.db()).await?;
    let found = read::reachable(&ctx, change.db(), &user, id).await?;
    let (id, reference) = (found.id.0, found.parcel_ref);
    let parcel: Sent = sqlx::query_as(
        "SELECT project_id::text AS project_id, acquisition_cost::text AS cost, computed_area::text AS computed_area, \
         legal_area::text AS legal_area, status, epsg, currency FROM oe_land_parcel WHERE id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let cost = parcel.cost.clone().ok_or(REFUSED)?;
    let bill: Option<(String, bool)> =
        sqlx::query_as("SELECT project_id::text, is_locked FROM oe_boq_boq WHERE id = $1 FOR UPDATE")
            .bind(&asked.boq)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if !bill.is_some_and(|(project, locked)| project == parcel.project_id && !locked) {
        return Err(REFUSED);
    }
    let chip = json!({
        "parcel_id": id,
        "parcel_ref": reference,
        "computed_area_m2": parcel.computed_area,
        "legal_area_m2": parcel.legal_area,
        "status": parcel.status,
        "epsg": parcel.epsg,
        "sent_by": user.id,
    });

    let (position, ordinal, description, old, mode) = if let Some(position) = &asked.position {
        let held: Option<Position> = sqlx::query_as(
            "SELECT ordinal, description, quantity, unit_rate, total, metadata::text AS metadata \
             FROM oe_boq_position WHERE id = $1 AND boq_id = $2 FOR UPDATE",
        )
        .bind(position)
        .bind(&asked.boq)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
        let held = held.ok_or(REFUSED)?;
        let old = json!({"quantity": held.quantity, "unit_rate": held.unit_rate, "total": held.total});
        let written = held.quantity.as_deref().filter(|text| !text.is_empty()).unwrap_or("0");
        let mut quantity = Num::read(written)?.ok_or(ODD)?;
        let kept = quantity.is_positive();
        if !kept {
            quantity = Num::ONE;
        }
        let amount = Num::read(&cost)?.ok_or(ODD)?;
        let rate = Plain(amount.over(quantity)?.round_even(4)?).to_string();
        let mut metadata = record(held.metadata.as_deref())?;
        let before = metadata.clone();
        metadata.insert("land_parcels".to_owned(), chip);
        let mut update = Update::new("oe_boq_position");
        if !kept {
            update.set("quantity", &held.quantity, Some("1".to_owned()));
        }
        update.set("unit_rate", &held.unit_rate, Some(rate));
        update.set("total", &held.total, Some(cost.clone()));
        if metadata != before {
            update.put("metadata", Some(dumps(&Value::Object(metadata))), "::text::json");
        }
        update.run(position, change.db()).await?;
        (position.clone(), held.ordinal, held.description, old, "replaced")
    } else {
        let (count, top): (i64, i64) = sqlx::query_as(
            "SELECT count(*) FILTER (WHERE source = 'land_parcels'), COALESCE(max(sort_order), 0)::bigint \
             FROM oe_boq_position WHERE boq_id = $1",
        )
        .bind(&asked.boq)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        let position = new_id();
        let ordinal = format!("LND.{:03}", count + 1);
        let description = if asked.description.is_empty() { reference.clone() } else { asked.description.clone() };
        let description: String = description.chars().take(2000).collect();
        let metadata = json!({"land_parcels": chip});
        sqlx::query(
            "INSERT INTO oe_boq_position (id, created_at, updated_at, boq_id, ordinal, description, unit, quantity, \
             unit_rate, total, classification, source, cad_element_ids, validation_status, metadata, sort_order) \
             SELECT $1, t, t, $2, $3, $4, 'lsum', '1', $5, $5, '{}'::json, 'land_parcels', '[]'::json, 'pending', \
             $6::text::json, $7::bigint FROM clock_timestamp() t",
        )
        .bind(&position)
        .bind(&asked.boq)
        .bind(&ordinal)
        .bind(&description)
        .bind(&cost)
        .bind(dumps(&metadata))
        .bind(top + 1)
        .execute(change.db())
        .await?;
        (position, ordinal, description, Value::Null, "added")
    };
    sqlx::query(
        "UPDATE oe_land_parcel SET boq_position_id = $2, sent_at = clock_timestamp(), sent_by = $3, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&id)
    .bind(&position)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let details = json!({
        "target": "boq", "boq_id": asked.boq, "position_id": position, "mode": mode, "old": old,
        "total": cost, "currency": parcel.currency,
    });
    let row = write::audited(&mut change, &user, "send", "land_parcel", &id, details).await?;
    let answer = Answer { position_id: &position, boq_id: &asked.boq, ordinal, description, total: &cost, mode };
    let reply = Reply::json(&answer)?;
    Ok(write::done(change, reply, row))
}
