//! What a model element was priced through, and which elements a position or a component covers.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask, projects,
    stored::{self, Id, failed},
    text::is_id,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

const REFUSED: Stop = Stop::Forward("Python words this refusal");
const UNREAD: Stop = Stop::Forward("metadata only Python reads");

async fn open(ctx: &Ctx, user: &Principal, sql: &'static str, id: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    projects::check(&ctx.pool, &project.ok_or(REFUSED)?, user, Rule::Shared).await
}

#[derive(Serialize, FromRow)]
struct Component {
    component_id: Option<Id>,
    description: String,
    resource_type: Option<String>,
    unit: String,
    quantity: String,
    quantity_formula: Option<String>,
    factor: String,
    #[serde(skip)]
    assembly_id: String,
}

#[derive(FromRow)]
struct Position {
    id: String,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    metadata: Option<String>,
}

#[derive(Serialize)]
struct Derived {
    position_id: Id,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    assembly_id: Option<Id>,
    components: Vec<Component>,
    spec_codes: Vec<String>,
}

/// `str(value or absent)` of a copied resource.
fn words(value: Option<&Value>, absent: &str) -> Result<String, Stop> {
    match value {
        None | Some(Value::Null) => Ok(absent.to_owned()),
        Some(Value::String(text)) if text.is_empty() => Ok(absent.to_owned()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(Value::Number(number)) => {
            let float = number.as_f64().ok_or(UNREAD)?;
            if float == 0.0 {
                Ok(absent.to_owned())
            } else if number.is_f64() && !stored::plain(float) {
                Err(UNREAD)
            } else {
                Ok(number.to_string())
            }
        }
        Some(_) => Err(UNREAD),
    }
}

/// The resources copied into the position, for one whose assembly is gone or that was priced by hand.
fn copied(resources: Option<&Value>) -> Result<Vec<Component>, Stop> {
    let all = match resources {
        None | Some(Value::Null) => return Ok(Vec::new()),
        Some(Value::Array(all)) => all,
        Some(_) => return Err(UNREAD),
    };
    all.iter()
        .filter_map(Value::as_object)
        .map(|one| {
            let resource_type = match one.get("type") {
                None | Some(Value::Null) => None,
                Some(Value::String(text)) => Some(text.clone()),
                Some(_) => return Err(UNREAD),
            };
            Ok(Component {
                component_id: None,
                description: words(one.get("name"), "")?,
                resource_type,
                unit: words(one.get("unit"), "")?,
                quantity: words(one.get("quantity"), "0")?,
                quantity_formula: None,
                factor: "1".to_owned(),
                assembly_id: String::new(),
            })
        })
        .collect()
}

const ELEMENT_PROJECT: &str = "SELECT m.project_id FROM oe_bim_element e JOIN oe_bim_model m ON m.id = e.model_id \
     WHERE e.id = $1";
const POSITIONS: &str = "SELECT p.id, p.ordinal, p.description, p.unit, p.quantity, p.metadata::text AS metadata \
     FROM oe_boq_position p WHERE EXISTS (SELECT 1 FROM oe_bim_boq_link l \
     WHERE l.boq_position_id = p.id AND l.bim_element_id = $1) ORDER BY p.ordinal";
const COMPONENTS: &str = "SELECT id AS component_id, description, resource_type, unit, quantity, quantity_formula, \
     factor, assembly_id FROM oe_assemblies_component WHERE assembly_id = ANY($1) ORDER BY assembly_id, sort_order";
const CODES: &str = "SELECT l.boq_position_id, s.code FROM oe_product_specs_position_link l \
     JOIN oe_product_specs_spec s ON s.id = l.spec_id WHERE l.boq_position_id = ANY($1) ORDER BY s.code COLLATE \"C\"";

pub(crate) async fn derived_items(ctx: Ctx, user: Principal) -> Outcome {
    let element = ctx.id("element_id")?;
    open(&ctx, &user, ELEMENT_PROJECT, element).await?;
    let positions: Vec<Position> = sqlx::query_as(POSITIONS).bind(element).fetch_all(&ctx.pool).await?;
    let mut read = Vec::with_capacity(positions.len());
    for position in positions {
        let meta: Value = match &position.metadata {
            Some(text) => serde_json::from_str(text).map_err(|_| UNREAD)?,
            None => Value::Null,
        };
        let assembly = match meta.get("assembly_id") {
            None | Some(Value::Null) => None,
            Some(Value::String(text)) if text.is_empty() => None,
            Some(Value::String(text)) if is_id(text) => Some(text.clone()),
            Some(_) => return Err(UNREAD),
        };
        read.push((position, meta, assembly));
    }
    let assemblies: Vec<&String> = read.iter().filter_map(|(_, _, assembly)| assembly.as_ref()).collect();
    let rows: Vec<Component> = sqlx::query_as(COMPONENTS).bind(&assemblies).fetch_all(&ctx.pool).await?;
    let ids: Vec<&str> = read.iter().map(|(position, ..)| position.id.as_str()).collect();
    let named: Vec<(String, String)> = sqlx::query_as(CODES).bind(&ids).fetch_all(&ctx.pool).await?;
    let mut codes: HashMap<String, Vec<String>> = HashMap::new();
    for (position, code) in named {
        codes.entry(position).or_default().push(code);
    }
    let mut lines: HashMap<String, Vec<Component>> = HashMap::new();
    for row in rows {
        lines.entry(row.assembly_id.clone()).or_default().push(row);
    }
    let mut out = Vec::with_capacity(read.len());
    for (position, meta, assembly) in read {
        // Two positions may be built from one assembly.
        let shared = assembly.as_ref().and_then(|id| lines.get(id)).map(|all| all.iter().map(again).collect());
        let components = match shared {
            Some(components) => components,
            None => copied(meta.get("resources"))?,
        };
        out.push(Derived {
            spec_codes: codes.remove(&position.id).unwrap_or_default(),
            position_id: Id(position.id),
            ordinal: position.ordinal,
            description: position.description,
            unit: position.unit,
            quantity: position.quantity,
            assembly_id: assembly.map(Id),
            components,
        });
    }
    Reply::json(&json!({"element_id": element, "positions": out}))
}

fn again(line: &Component) -> Component {
    Component {
        component_id: line.component_id.as_ref().map(|id| Id(id.0.clone())),
        description: line.description.clone(),
        resource_type: line.resource_type.clone(),
        unit: line.unit.clone(),
        quantity: line.quantity.clone(),
        quantity_formula: line.quantity_formula.clone(),
        factor: line.factor.clone(),
        assembly_id: String::new(),
    }
}

/// The elements linked to any of the positions, in no order, as in Python.
async fn elements(ctx: &Ctx, positions: &[String]) -> Outcome {
    let pairs: Vec<(String, String)> = sqlx::query_as(
        "SELECT DISTINCT e.id, e.stable_id FROM oe_bim_element e \
         JOIN oe_bim_boq_link l ON l.bim_element_id = e.id WHERE l.boq_position_id = ANY($1)",
    )
    .bind(positions)
    .fetch_all(&ctx.pool)
    .await?;
    let (ids, stable): (Vec<String>, Vec<String>) = pairs.into_iter().unzip();
    Reply::json(&json!({"element_ids": ids, "stable_ids": stable}))
}

pub(crate) async fn position_elements(ctx: Ctx, user: Principal) -> Outcome {
    let position = ctx.id("position_id")?;
    let sql = "SELECT b.project_id FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = $1";
    open(&ctx, &user, sql, position).await?;
    elements(&ctx, &[position.to_owned()]).await
}

pub(crate) async fn component_elements(ctx: Ctx, user: Principal) -> Outcome {
    let component = ctx.id("component_id")?;
    let project = ask::id(&ctx, "project_id")?.ok_or(REFUSED)?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let assembly: Option<String> = sqlx::query_scalar("SELECT assembly_id FROM oe_assemblies_component WHERE id = $1")
        .bind(component)
        .fetch_optional(&ctx.pool)
        .await?;
    let positions: Vec<String> = sqlx::query_scalar(
        "SELECT p.id FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
         WHERE b.project_id = $1 AND p.metadata ->> 'assembly_id' = $2",
    )
    .bind(project)
    .bind(assembly.ok_or(REFUSED)?)
    .fetch_all(&ctx.pool)
    .await?;
    elements(&ctx, &positions).await
}
