//! The requirements of the brief's set, each with the concept items that answer it.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[derive(Serialize, FromRow)]
struct Requirement {
    id: Id,
    entity: String,
    attribute: String,
    constraint_type: String,
    constraint_value: String,
    unit: String,
    category: String,
    priority: String,
    verification_method: String,
    originator: String,
    originator_role: String,
    source_ref: String,
    rationale: String,
    phase: String,
    status: String,
    #[sqlx(skip)]
    answered_by: Vec<String>,
}

#[derive(Serialize)]
struct Page {
    items: Vec<Requirement>,
    total: usize,
    offset: usize,
    limit: usize,
}

pub async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let brief: Option<(Option<String>,)> =
        sqlx::query_as("SELECT requirement_set_id::text FROM oe_engbrief_brief WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (set,) = brief.ok_or(Stop::Forward("Python words the refusal"))?;
    let concepts: Vec<(String, Stored<Vec<String>>)> = sqlx::query_as(
        "SELECT code, COALESCE(NULLIF(requirement_ids::text, 'null'), '[]') FROM oe_engbrief_concept \
          WHERE project_id = $1 ORDER BY sort_order, code",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut answered: HashMap<String, Vec<String>> = HashMap::new();
    for (code, ids) in concepts {
        for id in ids.0 {
            answered.entry(id).or_default().push(code.clone());
        }
    }
    let mut items: Vec<Requirement> = match set {
        None => Vec::new(),
        Some(set) => sqlx::query_as(
            "SELECT id, entity, attribute, constraint_type, constraint_value, unit, category, priority, \
                    verification_method, originator, originator_role, source_ref, rationale, phase, status \
               FROM oe_requirements_item WHERE requirement_set_id = $1 ORDER BY created_at",
        )
        .bind(set)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?,
    };
    for item in &mut items {
        item.answered_by = answered.get(&item.id.0).cloned().unwrap_or_default();
    }
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}
