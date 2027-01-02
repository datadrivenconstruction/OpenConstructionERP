//! A measurable limit of a condition becomes a requirement of the project, which the condition names.

use oe_core::{
    Change, Ctx, Event, Events, Fields, Input, Principal, Reply, Stop, Update, Written,
    body::{one_of, stripped},
    new_id,
    stored::failed,
};
use serde_json::json;

use crate::conditions::noted;

const REFUSED: Stop = Stop::Forward("a limit of a condition Python refuses");
const SET: &str = "Permit conditions";

pub(crate) struct Limit {
    entity: String,
    attribute: String,
    constraint: String,
    value: String,
    unit: String,
}

impl Input for Limit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["entity", "attribute", "constraint_type", "constraint_value", "unit"])?;
        let kinds = [
            "equals",
            "not_equals",
            "min",
            "max",
            "range",
            "contains",
            "not_contains",
            "regex",
            "exists",
            "not_exists",
        ];
        Ok(Self {
            entity: fields.get("entity", stripped(1, 255))?.required()?,
            attribute: fields.get("attribute", stripped(1, 255))?.required()?,
            constraint: fields.get("constraint_type", one_of(&kinds))?.or("equals".to_owned())?,
            value: fields.get("constraint_value", stripped(0, 500))?.or(String::new())?,
            unit: fields.get("unit", stripped(0, 50))?.or(String::new())?,
        })
    }
}

/// `condition_to_requirement`
pub(crate) async fn track(ctx: Ctx, user: Principal, limit: Limit, mut change: Change) -> Result<Written, Stop> {
    type Found = (String, String, Option<String>, String, String);
    let (project, condition) = (ctx.project()?, ctx.id("condition_id")?);
    let found: Option<Found> = sqlx::query_as(
        "SELECT c.number, c.trigger, c.requirement_id::text, p.reference, p.permit_type_code \
           FROM oe_permits_condition c JOIN oe_permits_permit p ON p.id = c.permit_id AND p.project_id = c.project_id \
          WHERE c.project_id = $1 AND c.id = $2 FOR UPDATE OF c",
    )
    .bind(project)
    .bind(condition)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let Some((number, trigger, None, reference, kind)) = found else { return Err(REFUSED) };
    let phase = match trigger.as_str() {
        "before_occupation" => "handover",
        "after_completion" => "operation",
        _ => "construction",
    };
    let permit = if reference.is_empty() { kind } else { reference };
    let source: String = format!("{permit} / {number}").chars().take(500).collect();
    let held: Option<String> =
        sqlx::query_scalar("SELECT id::text FROM oe_requirements_set WHERE project_id = $1 AND name = $2 LIMIT 1")
            .bind(project)
            .bind(SET)
            .fetch_optional(change.db())
            .await?;
    let set = if let Some(set) = held {
        set
    } else {
        let set = new_id();
        sqlx::query(
            "INSERT INTO oe_requirements_set (id, created_at, updated_at, project_id, name, description, \
             source_type, source_filename, status, vocabulary, gate_status, created_by, metadata) \
             SELECT $1, t, t, $2, $3, '', 'manual', '', 'draft', 'neutral', '{}'::json, $4, '{}'::json \
               FROM clock_timestamp() t",
        )
        .bind(&set)
        .bind(project)
        .bind(SET)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        set
    };
    let made = new_id();
    sqlx::query(
        "INSERT INTO oe_requirements_item (id, created_at, updated_at, requirement_set_id, entity, attribute, \
         constraint_type, constraint_value, unit, category, priority, source_ref, status, rationale, originator, \
         originator_role, phase, verification_method, notes, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, 'general', 'must', $8, 'open', '', '', 'authority', $9, '', '', \
         $10, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&made)
    .bind(&set)
    .bind(&limit.entity)
    .bind(&limit.attribute)
    .bind(&limit.constraint)
    .bind(&limit.value)
    .bind(&limit.unit)
    .bind(source.trim())
    .bind(phase)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut update = Update::new("oe_permits_condition");
    update.put("requirement_id", made.clone(), "");
    update.run(condition, change.db()).await?;
    let reply = json!({"condition_id": condition, "requirement_id": made, "requirement_set_id": set});
    let history = noted(condition, "requirement_created", json!({"requirement": made}));
    let event = Event {
        name: "requirements.requirement.created",
        source_module: "oe_requirements",
        object: format!("requirement:{made}"),
        data: json!({"requirement_id": made, "requirement_set_id": set}),
    };
    Ok(change.done(Reply::json(&reply)?.created(), history, Events::Send(vec![event])))
}
