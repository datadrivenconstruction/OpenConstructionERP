//! One block graph with its canvas and the outcome of its last validation.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, moment, stored::Fraction, stored::failed};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::{MISSING, object, stored};

const COLORS: [&str; 5] = ["selector", "logic", "attribute", "constraint", "variable"];
const DATA_TYPES: [&str; 9] =
    ["selector", "predicate", "attribute", "constraint", "variable", "number", "string", "boolean", "any"];
const OTHER: Stop = Stop::Forward("a stored canvas that Python reads its own way");

#[derive(FromRow)]
struct Head {
    id: String,
    name: String,
    description: Option<String>,
    output_mode: String,
    rule_id: Option<String>,
    ruleset_id: Option<String>,
    project_id: Option<String>,
    tags: String,
    revision: i32,
    validation_status: String,
    validation_findings: String,
    validation_score: Option<Fraction>,
    created_at: Option<String>,
    updated_at: Option<String>,
}

#[derive(FromRow)]
struct BlockRow {
    client_id: String,
    kind: String,
    color: String,
    title: String,
    x: Fraction,
    y: Fraction,
    slots: String,
    params: String,
    ordinal: i32,
}

#[derive(Serialize)]
struct Position {
    x: Fraction,
    y: Fraction,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Slot {
    id: String,
    #[serde(default)]
    label: String,
    direction: String,
    #[serde(rename = "dataType")]
    data_type: String,
    #[serde(default)]
    multi: Option<bool>,
}

#[derive(Serialize)]
struct Block {
    client_id: String,
    kind: String,
    color: String,
    title: String,
    position: Position,
    slots: Vec<Slot>,
    params: Map<String, Value>,
    ordinal: i32,
}

#[derive(Serialize, FromRow)]
struct Wire {
    client_id: String,
    source_block_client_id: String,
    source_slot_id: String,
    target_block_client_id: String,
    target_slot_id: String,
    data_type: String,
    ordinal: i32,
}

#[derive(Serialize, Deserialize)]
struct Finding {
    rule_id: String,
    severity: String,
    message: String,
    #[serde(default)]
    element_ref: Option<String>,
    #[serde(default)]
    suggestion: Option<String>,
    #[serde(default)]
    details: Map<String, Value>,
}

#[derive(Serialize)]
struct Report {
    status: String,
    score: Option<Fraction>,
    findings: Vec<Finding>,
}

#[derive(Serialize)]
struct Graph {
    id: String,
    name: String,
    description: Option<String>,
    output_mode: String,
    rule_id: Option<String>,
    ruleset_id: Option<String>,
    project_id: Option<String>,
    tags: Vec<String>,
    revision: i32,
    validation_status: String,
    block_count: usize,
    connection_count: usize,
    created_at: Option<String>,
    updated_at: Option<String>,
    blocks: Vec<Block>,
    connections: Vec<Wire>,
    validation: Report,
}

fn read<T: serde::de::DeserializeOwned>(text: &str) -> Result<T, Stop> {
    serde_json::from_value(stored(text)?).map_err(|_| OTHER)
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let head: Head = sqlx::query_as(concat!(
        "SELECT id, name, description, output_mode, rule_id, ruleset_id, project_id, tags::text AS tags, revision, ",
        "validation_status, validation_findings::text AS validation_findings, validation_score, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_eac_block_graph WHERE id = $1 AND tenant_id = $2"
    ))
    .bind(ctx.id("graph_id")?)
    .bind(user.id.as_str())
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?
    .ok_or(MISSING)?;
    let rows: Vec<BlockRow> = sqlx::query_as(
        "SELECT client_id, kind, color, title, position_x AS x, position_y AS y, slots::text AS slots, \
         params::text AS params, ordinal FROM oe_eac_block WHERE graph_id = $1 ORDER BY ordinal",
    )
    .bind(&head.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let connections: Vec<Wire> = sqlx::query_as(
        "SELECT client_id, source_block_client_id, source_slot_id, target_block_client_id, target_slot_id, \
         data_type, ordinal FROM oe_eac_block_connection WHERE graph_id = $1 ORDER BY ordinal",
    )
    .bind(&head.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    if connections.iter().any(|wire| !DATA_TYPES.contains(&wire.data_type.as_str())) {
        return Err(OTHER);
    }
    let blocks = rows
        .into_iter()
        .map(|row| {
            let slots: Vec<Slot> = read(&row.slots)?;
            let known = |slot: &Slot| {
                ["input", "output"].contains(&slot.direction.as_str()) && DATA_TYPES.contains(&slot.data_type.as_str())
            };
            if !COLORS.contains(&row.color.as_str()) || !slots.iter().all(known) {
                return Err(OTHER);
            }
            Ok(Block {
                client_id: row.client_id,
                kind: row.kind,
                color: row.color,
                title: row.title,
                position: Position { x: row.x, y: row.y },
                slots,
                params: object(Some(&row.params))?.unwrap_or_default(),
                ordinal: row.ordinal,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Graph {
        tags: read::<Option<Vec<String>>>(&head.tags)?.unwrap_or_default(),
        validation: Report {
            status: head.validation_status.clone(),
            score: head.validation_score,
            findings: read::<Option<Vec<Finding>>>(&head.validation_findings)?.unwrap_or_default(),
        },
        id: head.id,
        name: head.name,
        description: head.description,
        output_mode: head.output_mode,
        rule_id: head.rule_id,
        ruleset_id: head.ruleset_id,
        project_id: head.project_id,
        revision: head.revision,
        validation_status: head.validation_status,
        block_count: blocks.len(),
        connection_count: connections.len(),
        created_at: head.created_at,
        updated_at: head.updated_at,
        blocks,
        connections,
    })
}
