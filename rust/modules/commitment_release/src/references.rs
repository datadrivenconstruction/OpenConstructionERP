//! What the item and precondition forms let a person pick, read from the modules that own it.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, catalogues,
    governance::Label,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

#[derive(FromRow)]
struct Gate {
    code: String,
    sort_order: i32,
    status: String,
    last_outcome: Option<String>,
}

#[derive(FromRow)]
struct Area {
    id: Id,
    code: String,
    sort_order: i32,
    name_override: Option<String>,
}

#[derive(FromRow)]
struct Document {
    id: Id,
    area_id: Id,
    doc_type: String,
    status: String,
}

#[derive(Serialize, FromRow)]
struct Funding {
    id: Id,
    code: String,
    title: String,
    status: String,
}

#[derive(Serialize, FromRow)]
struct Plant {
    id: Id,
    code: String,
    name: String,
    status: String,
}

/// The label of `code` in a list of the pinned phase model.
fn label(model: &Map<String, Value>, list: &str, code: &str) -> Label {
    let items = model.get(list).and_then(Value::as_array);
    let found =
        items.and_then(|items| items.iter().find(|item| item.get("code").and_then(Value::as_str) == Some(code)));
    let key = found.and_then(|item| item.get("name_key")).and_then(Value::as_str).filter(|key| !key.is_empty());
    let text = found.and_then(|item| item.get("labels")).and_then(Value::as_object).filter(|text| !text.is_empty());
    Label { key: key.map(str::to_owned), text: text.cloned() }
}

pub async fn project_references(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let pin: Option<(String, String, i32)> = sqlx::query_as(
        "SELECT catalogue_source, catalogue_id, catalogue_version FROM oe_governance_model WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let model = match pin {
        None => None,
        Some((source, id, version)) if source == "shipped" => Some(
            catalogues::body(&ctx, "phase_model", &id, Some(version.into()))?
                .ok_or(Stop::Forward("a phase model that does not resolve"))?,
        ),
        Some(_) => return Err(Stop::Forward("a phase model that does not come with the code")),
    };
    let (mut gates, mut areas, mut documents) = (Vec::new(), Vec::new(), Vec::new());
    if let Some(model) = &model {
        let mut rows: Vec<Gate> = sqlx::query_as(
            "SELECT code, sort_order, status, last_outcome FROM oe_governance_gate \
              WHERE project_id = $1 AND NOT historic ORDER BY sort_order",
        )
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        rows.sort_by(|a, b| (a.sort_order, &a.code).cmp(&(b.sort_order, &b.code)));
        for gate in rows {
            gates.push(json!({
                "code": gate.code,
                "name": label(model, "gates", &gate.code),
                "status": gate.status,
                "last_outcome": gate.last_outcome.filter(|outcome| !outcome.is_empty()),
            }));
        }
        let mut places: Vec<Area> = sqlx::query_as(
            "SELECT id, code, sort_order, name_override FROM oe_governance_area \
              WHERE project_id = $1 AND NOT retired ORDER BY sort_order, code",
        )
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        places.sort_by(|a, b| (a.sort_order, &a.code).cmp(&(b.sort_order, &b.code)));
        for area in &places {
            let name = match area.name_override.as_deref().filter(|name| !name.is_empty()) {
                Some(name) => json!({"key": null, "text": {"en": name}}),
                None => json!(label(model, "areas", &area.code)),
            };
            areas.push(json!({"code": area.code, "name": name}));
        }
        let rows: Vec<Document> = sqlx::query_as(
            "SELECT id, area_id, doc_type, status FROM oe_governance_document WHERE project_id = $1 ORDER BY doc_type",
        )
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        let mut kept: Vec<(usize, Document)> = rows
            .into_iter()
            .filter_map(|row| places.iter().position(|area| area.id.0 == row.area_id.0).map(|at| (at, row)))
            .collect();
        kept.sort_by(|a, b| (a.0, &a.1.doc_type).cmp(&(b.0, &b.1.doc_type)));
        for (at, document) in kept {
            documents.push(json!({
                "id": document.id,
                "doc_type": document.doc_type,
                "name": label(model, "document_types", &document.doc_type),
                "area_code": places[at].code,
                "status": document.status,
            }));
        }
    }
    let funding: Vec<Funding> = sqlx::query_as(
        "SELECT id, code, title, status FROM oe_funding_application WHERE project_id = $1 ORDER BY code",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut plant: Vec<Plant> = sqlx::query_as(
        "SELECT id, code, title AS name, status FROM oe_plant_item WHERE project_id = $1 ORDER BY code, id",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    plant.sort_by(|a, b| a.code.cmp(&b.code));
    Reply::json(&json!({
        "has_model": model.is_some(),
        "gates_in_use": !gates.is_empty(),
        "plant_items": {"available": true, "items": plant},
        "gates": gates,
        "areas": areas,
        "frame_documents": documents,
        "funding_applications": funding,
    }))
}
