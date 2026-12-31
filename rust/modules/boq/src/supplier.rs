//! The supplier suggested for a position and for each of its material resources.

use std::collections::HashMap;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, stored::failed, text};
use serde::Serialize;
use serde_json::Value;

use crate::access;

/// The kinds `price_breakdown` reads as material.
const MATERIAL: [&str; 14] = [
    "material",
    "materials",
    "stoffkosten",
    "baustoff",
    "baustoffe",
    "materiau",
    "materiaux",
    "fourniture",
    "fournitures",
    "materiales",
    "materiale",
    "materiali",
    "материал",
    "материалы",
];
const OTHER: Stop = Stop::Forward("stored metadata that Python reads its own way");

#[derive(Serialize)]
struct Resource {
    resource_key: String,
    name: String,
    code: Option<String>,
    unit: Option<String>,
    suggested_vendor_id: Option<String>,
    effective_vendor_id: Option<String>,
    effective_vendor_name: Option<String>,
    effective_vendor_status: Option<String>,
    origin: Option<&'static str>,
}

#[derive(Serialize)]
struct Suggestion {
    position_id: String,
    default_vendor_id: Option<String>,
    default_vendor_name: Option<String>,
    default_vendor_status: Option<String>,
    resources: Vec<Resource>,
}

/// Whether Python takes the value for true.
fn given(value: Option<&Value>) -> Option<&Value> {
    value.filter(|value| match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(list) => !list.is_empty(),
        Value::Object(map) => !map.is_empty(),
    })
}

/// `str(value or "").strip()`
fn shown(value: Option<&Value>) -> Result<String, Stop> {
    match given(value) {
        None => Ok(String::new()),
        Some(Value::String(text)) => Ok(text::py_strip(text).to_owned()),
        Some(Value::Number(number)) if number.is_i64() || number.is_u64() => Ok(number.to_string()),
        Some(_) => Err(OTHER),
    }
}

fn vendor(value: Option<&Value>) -> Result<Option<String>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(id)) if id.is_empty() => Ok(None),
        Some(Value::String(id)) if text::is_id(id) => Ok(Some(id.clone())),
        Some(_) => Err(OTHER),
    }
}

pub(crate) async fn suggested(ctx: Ctx, user: Principal) -> Outcome {
    let (position, _) = access::position(&ctx, &user).await?;
    let metadata: Option<String> = sqlx::query_scalar("SELECT metadata::text FROM oe_boq_position WHERE id = $1")
        .bind(position)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let meta: Value = metadata.as_deref().map_or(Ok(Value::Null), serde_json::from_str).map_err(|_| OTHER)?;
    let default = vendor(meta.get("suggested_vendor_id"))?;
    let listed = meta.get("resources").and_then(Value::as_array).map_or(&[][..], Vec::as_slice);
    let mut resources = Vec::new();
    for (index, resource) in listed.iter().enumerate() {
        let Some(map) = resource.as_object() else { continue };
        let kind = ["type", "resource_type", "kind"].iter().find_map(|name| given(map.get(*name)));
        let kind = kind.and_then(Value::as_str).map(|kind| text::py_strip(kind).to_lowercase());
        if !kind.is_some_and(|kind| MATERIAL.contains(&kind.as_str())) {
            continue;
        }
        let code = shown(map.get("code"))?;
        let id = shown(map.get("id"))?;
        let resource_key = match (id.is_empty(), code.is_empty()) {
            (false, _) => id,
            (true, false) => format!("{index}:{code}"),
            (true, true) => index.to_string(),
        };
        let name = ["name", "description", "code"].iter().find_map(|name| given(map.get(*name)));
        let name = Some(shown(name)?).filter(|name| !name.is_empty()).unwrap_or_else(|| "-".to_owned());
        let own = vendor(map.get("suggested_vendor_id"))?;
        let (effective, origin) = match (&own, &default) {
            (Some(own), _) => (Some(own.clone()), Some("resource")),
            (None, Some(default)) => (Some(default.clone()), Some("position")),
            (None, None) => (None, None),
        };
        resources.push(Resource {
            resource_key,
            name,
            code: Some(code).filter(|code| !code.is_empty()),
            unit: Some(shown(map.get("unit"))?).filter(|unit| !unit.is_empty()),
            suggested_vendor_id: own,
            effective_vendor_id: effective,
            effective_vendor_name: None,
            effective_vendor_status: None,
            origin,
        });
    }
    let wanted: Vec<&str> = resources
        .iter()
        .flat_map(|resource| [&resource.suggested_vendor_id, &resource.effective_vendor_id])
        .chain([&default])
        .filter_map(Option::as_deref)
        .collect();
    let names: Vec<(String, String, String)> =
        sqlx::query_as("SELECT id, name, status FROM oe_supplier_catalogs_vendor WHERE id = ANY($1)")
            .bind(wanted)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let names: HashMap<String, (String, String)> =
        names.into_iter().map(|(id, name, status)| (id, (name, status))).collect();
    let entry = |id: Option<&str>| id.and_then(|id| names.get(id));
    for resource in &mut resources {
        let found = entry(resource.effective_vendor_id.as_deref());
        resource.effective_vendor_name = found.map(|(name, _)| name.clone());
        resource.effective_vendor_status = found.map(|(_, status)| status.clone());
    }
    let found = entry(default.as_deref());
    Reply::json(&Suggestion {
        position_id: position.to_owned(),
        default_vendor_name: found.map(|(name, _)| name.clone()),
        default_vendor_status: found.map(|(_, status)| status.clone()),
        default_vendor_id: default,
        resources,
    })
}
