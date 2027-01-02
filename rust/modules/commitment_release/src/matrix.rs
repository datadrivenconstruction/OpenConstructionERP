//! The authority matrix of a project as its settings page reads it.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    catalogues::{self, Pin},
    governance::Label,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{NAMED, SCHEDULE};

const ODD: Stop = Stop::Forward("a schedule of another form");

#[derive(FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    schedule_source: String,
    schedule_id: String,
    schedule_version: i32,
    enforcement: String,
    fx_policy: String,
    require_link: bool,
    tier_routes: Stored<Record>,
    legal_entity_id: Option<Id>,
    currency: Option<String>,
}

#[derive(Serialize)]
struct Matrix {
    id: Id,
    project_id: Id,
    schedule_source: String,
    schedule_id: String,
    schedule_version: i32,
    enforcement: String,
    fx_policy: String,
    require_link: bool,
    tier_routes: Map<String, Value>,
    legal_entity_id: Option<Id>,
    base_currency: String,
    schedule_currency: String,
    tiers: Vec<Value>,
    commitment_types: Vec<Value>,
    novelty_flags: Vec<Value>,
}

pub async fn get_matrix(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(
        "SELECT m.id, m.project_id, m.schedule_source, m.schedule_id, m.schedule_version, m.enforcement, \
                m.fx_policy, m.require_link, m.tier_routes::text AS tier_routes, m.legal_entity_id, p.currency \
           FROM oe_commitment_matrix m JOIN oe_projects_project p ON p.id = m.project_id WHERE m.project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or_else(|| NAMED.not_found(&ctx, "matrix_missing"))?;
    // A tier with a route is judged by the steps that route has now.
    if !row.tier_routes.0.is_empty() {
        return Err(Stop::Forward("Python compares a route with what was accepted"));
    }
    let pin = Pin {
        catalogue_source: row.schedule_source.clone(),
        catalogue_id: row.schedule_id.clone(),
        catalogue_version: row.schedule_version,
    };
    let schedule = catalogues::pinned(&ctx, SCHEDULE, &pin, NAMED)?;
    let currency = row.currency.unwrap_or_default();
    let own = schedule.get("currency").and_then(Value::as_str).unwrap_or_default().trim().to_uppercase();
    let schedule_currency = if own.is_empty() { currency.trim().to_uppercase() } else { own };

    let texts = ctx.texts("modules/commitment_release/messages")?;
    let name = |item: &Value| -> Result<Label, Stop> {
        let key = item.get("name_key").and_then(Value::as_str).filter(|key| !key.is_empty());
        let labels = item.get("labels").and_then(Value::as_object).filter(|labels| !labels.is_empty());
        let text = match (labels, key) {
            (Some(labels), _) => Some(labels.clone()),
            (None, Some(key)) if texts.has(key)? => {
                Some(Map::from_iter([(ctx.language.to_owned(), texts.say(key, &[])?.into())]))
            }
            _ => None,
        };
        Ok(Label { key: key.map(str::to_owned), text })
    };
    let listed = |field: &str| schedule.get(field).and_then(Value::as_array).ok_or(ODD);
    let tiers = listed("tiers")?
        .iter()
        .map(|tier| {
            let approver = tier.get("approver").ok_or(ODD)?;
            Ok(json!({
                "code": tier.get("code"),
                "name": name(tier)?,
                "approver": {"kind": approver.get("kind"), "ref": approver.get("ref")},
                "steps_mode": tier.get("steps_mode").cloned().unwrap_or_else(|| "any".into()),
                "four_eyes": tier.get("four_eyes").cloned().unwrap_or(Value::Bool(true)),
                "route_id": null,
                "route_state": "none",
            }))
        })
        .collect::<Result<Vec<Value>, Stop>>()?;
    let commitment_types = listed("commitment_types")?
        .iter()
        .map(|kind| Ok(json!({"code": kind.get("code"), "name": name(kind)?})))
        .collect::<Result<Vec<Value>, Stop>>()?;
    let novelty_flags = listed("novelty_flags")?
        .iter()
        .map(|flag| Ok(json!({"code": flag.get("code"), "name": name(flag)?, "min_tier": flag.get("min_tier")})))
        .collect::<Result<Vec<Value>, Stop>>()?;
    Reply::json(&Matrix {
        id: row.id,
        project_id: row.project_id,
        schedule_source: row.schedule_source,
        schedule_id: row.schedule_id,
        schedule_version: row.schedule_version,
        enforcement: row.enforcement,
        fx_policy: row.fx_policy,
        require_link: row.require_link,
        tier_routes: Map::new(),
        legal_entity_id: row.legal_entity_id,
        base_currency: currency.to_uppercase(),
        schedule_currency,
        tiers,
        commitment_types,
        novelty_flags,
    })
}
