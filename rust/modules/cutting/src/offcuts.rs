//! What earlier plans left over and the site store still has.

use std::cmp::Ordering;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, num::Num, stored::Id, stored::Record, stored::Stored, stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::Page;

const ODD: Stop = Stop::Forward("an offcut of another shape");

/// Active items that are offcuts of the kind, with at least one whole piece in stock.
const ON_HAND: &str = "SELECT i.id, i.name, (i.metadata->'cutting_offcut')::text AS offcut, s.pieces \
     FROM oe_site_inventory_item i JOIN (SELECT m.item_id, floor(sum(CASE m.movement_type WHEN 'INBOUND' THEN m.quantity \
     WHEN 'CONSUMPTION' THEN -m.quantity WHEN 'WASTE' THEN -m.quantity ELSE 0 END))::bigint AS pieces \
     FROM oe_site_inventory_movement m WHERE m.project_id = $1 GROUP BY m.item_id) s ON s.item_id = i.id \
     WHERE i.project_id = $1 AND i.is_active AND s.pieces > 0 AND i.metadata->'cutting_offcut'->>'kind' = $2";

#[derive(FromRow)]
struct Item {
    id: Id,
    name: String,
    offcut: Stored<Record>,
    pieces: i64,
}

#[derive(Serialize)]
struct Offcut<'a> {
    inventory_item_id: Id,
    name: String,
    material: String,
    kind: &'a str,
    length_mm: Num,
    width_mm: Option<Num>,
    on_hand: i64,
}

/// A measure as the offcut names it, zero for what is no number.
fn measure(value: Option<&Value>) -> Result<Num, Stop> {
    let read = match value {
        Some(Value::String(text)) => Num::read(text)?,
        Some(Value::Number(number)) if !number.is_f64() => Num::read(&number.to_string())?,
        Some(Value::Number(number)) => Some(Num::of_float(number.as_f64().ok_or(ODD)?)?),
        _ => None,
    };
    Ok(read.unwrap_or(Num::ZERO))
}

fn longest_first(a: &Offcut<'_>, b: &Offcut<'_>) -> Result<Ordering, Stop> {
    Ok(b.length_mm.compare(a.length_mm)?.then_with(|| a.inventory_item_id.0.cmp(&b.inventory_item_id.0)))
}

/// The kind and the material, trimmed and in small letters, empty for any.
pub(crate) fn wanted(ctx: &Ctx) -> Result<(&str, String), Stop> {
    let kind = ask::one_of(ctx, "kind", &["linear", "sheet"])?.unwrap_or("linear");
    let material = ask::text(ctx, "material", 0, 120)?.unwrap_or_default();
    Ok((kind, py_strip(material).to_lowercase()))
}

pub(crate) async fn offcuts(ctx: Ctx, _: Principal) -> Outcome {
    let (kind, wanted) = wanted(&ctx)?;
    let stored: Vec<Item> =
        sqlx::query_as(ON_HAND).bind(ctx.project()?).bind(kind).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut items = Vec::with_capacity(stored.len());
    for Item { id, name, offcut: Stored(offcut), pieces } in stored {
        let material = match offcut.get("material") {
            None | Some(Value::Null) => String::new(),
            Some(Value::String(material)) => material.clone(),
            Some(_) => return Err(ODD),
        };
        if !wanted.is_empty() && py_strip(&material).to_lowercase() != wanted {
            continue;
        }
        let length_mm = measure(offcut.get("length_mm"))?;
        if !length_mm.is_positive() {
            continue;
        }
        let width = offcut.get("width_mm").filter(|width| oe_core::json::truthy(width));
        let width_mm = width.map(|width| measure(Some(width))).transpose()?;
        items.push(Offcut { inventory_item_id: id, name, material, kind, length_mm, width_mm, on_hand: pieces });
    }
    let mut failure = None;
    items.sort_by(|a, b| {
        longest_first(a, b).unwrap_or_else(|stop| {
            failure = Some(stop);
            Ordering::Equal
        })
    });
    if let Some(stop) = failure {
        return Err(stop);
    }
    let total = items.len() as i64;
    Reply::json(&Page { items, total, offset: 0, limit: total })
}
