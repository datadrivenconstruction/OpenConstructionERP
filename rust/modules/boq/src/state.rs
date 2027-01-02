//! A locked bill is opened again, and the state of a bill is kept as a snapshot.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::text,
    json::dumps,
    moment, new_id,
    num::{Num, Plain},
    rows, stored,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{access, bills, money::Line, write::done};

/// Only an administrator or a manager unlocks. Python words both refusals.
pub(crate) async fn unlock(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    if !["admin", "manager"].contains(&user.role.as_str()) {
        return Err(Stop::Forward("a role that does not unlock"));
    }
    let bill = access::bill(&ctx, &user).await?;
    let opened = sqlx::query(
        "UPDATE oe_boq_boq SET is_locked = false, status = 'draft', updated_at = clock_timestamp() \
         WHERE id = $1 AND is_locked",
    )
    .bind(bill)
    .execute(change.db())
    .await?;
    if opened.rows_affected() == 0 {
        return Err(Stop::Forward("a bill that is not locked"));
    }
    let reply = bills::told(change.db(), bill).await?;
    let row = Activity {
        entity_type: "boq",
        entity_id: bill.to_owned(),
        action: "status_changed",
        module: None,
        metadata: Map::from_iter([("actor_role".to_owned(), Value::from(user.role.clone()))]),
    };
    let history = History::Moved { row, from: "final".to_owned(), to: "draft".to_owned() }
        .because("Unlocked via /boqs/{id}/unlock");
    Ok(change.done(reply, history, Events::Silent("Python publishes no event")))
}

pub(crate) struct Named {
    name: String,
    description: String,
}

impl Input for Named {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // `label` is the other name of `name`.
        let key = if fields.get("name", text(0, 255))?.sent().is_some() { "name" } else { "label" };
        Ok(Self {
            name: fields.get(key, text(0, 255))?.or(String::new())?,
            description: fields.get("description", text(0, 2000))?.or(String::new())?,
        })
    }
}

/// The columns of a line that a snapshot keeps, in the order of the model, then its ids.
const LINES: &str = "SELECT json_build_object(\
     'ordinal', ordinal, 'description', description, 'unit', unit, 'quantity', quantity, \
     'net_quantity', net_quantity, 'quantity_factor', quantity_factor, \
     'quantity_factor_note', quantity_factor_note, 'unit_rate', unit_rate, 'total', total, \
     'net_cost_rate', net_cost_rate, 'target_rate', target_rate, 'sale_rate', sale_rate, \
     'classification', classification, 'source', source, 'confidence', confidence, \
     'risk_dispersion', risk_dispersion, 'price_basis', price_basis, 'cad_element_ids', cad_element_ids, \
     'cad_model_id', cad_model_id, 'validation_status', validation_status, 'wbs_id', wbs_id, \
     'cost_code_id', cost_code_id, 'node_type', node_type, 'contractor_id', contractor_id, \
     'contract_id', contract_id, 'funding_source_id', funding_source_id, 'stage_id', stage_id, \
     'reference_code', reference_code, 'cost_line_id', cost_line_id, 'norm_id', norm_id, \
     'norm_work_key', norm_work_key, 'image_document_id', image_document_id, 'metadata', metadata, \
     'sort_order', sort_order, 'id', id, 'parent_id', parent_id, \
     'peer_group', CASE WHEN link_role = 'peer' THEN link_group_id END)::text \
     FROM oe_boq_position WHERE boq_id = $1 ORDER BY sort_order";

const MARKUPS: &str = "SELECT json_build_object(\
     'id', id, 'scope_position_id', scope_position_id, 'overrides_id', overrides_id, 'metadata', metadata, \
     'name', name, 'markup_type', markup_type, 'category', category, 'percentage', percentage, \
     'fixed_amount', fixed_amount, 'apply_to', apply_to, 'sort_order', sort_order, 'is_active', is_active)::text \
     FROM oe_boq_markup WHERE boq_id = $1 ORDER BY sort_order";

const LINKS: &str = "SELECT json_build_object(\
     'position_id', position_id, 'model_id', model_id, 'element_stable_ids', element_stable_ids, \
     'quantity_field', quantity_field, 'target_field', target_field, 'aggregation', aggregation, \
     'projection_mode', COALESCE(NULLIF(projection_mode, ''), 'field'), 'formula', formula, \
     'element_source', COALESCE(NULLIF(element_source, ''), 'own'), 'variable_overrides', variable_overrides, \
     'status', status, 'source_model_version', source_model_version, \
     'last_applied_quantity', last_applied_quantity, 'last_pulled_at', last_pulled_at, \
     'last_applied_at', last_applied_at, 'created_by', created_by, 'applied_by', applied_by, \
     'metadata', metadata)::text \
     FROM oe_boq_quantity_link WHERE boq_id = $1 ORDER BY position_id, created_at";

async fn records(change: &mut Change, sql: &'static str, bill: &str) -> Result<Vec<Map<String, Value>>, Stop> {
    let rows: Vec<String> = sqlx::query_scalar(sql).bind(bill).fetch_all(change.db()).await?;
    rows.iter().map(|row| record(row)).collect()
}

fn record(row: &str) -> Result<Map<String, Value>, Stop> {
    serde_json::from_str::<Value>(row)
        .ok()
        .filter(stored::alike)
        .and_then(|value| match value {
            Value::Object(record) => Some(record),
            _ => None,
        })
        .ok_or(Stop::Forward("a stored value that Python may write otherwise"))
}

/// What a priced line adds to the sum, as its total is stored. Headers and lines that a tender
/// leaves out of its sum add nothing.
fn adds(line: &Map<String, Value>) -> Result<Num, Stop> {
    const ODD: Stop = Stop::Forward("a line of another shape");
    let none = Map::new();
    let word = |name: &str| line.get(name).and_then(Value::as_str).unwrap_or_default();
    let metadata = match line.get("metadata") {
        Some(Value::Object(metadata)) => metadata,
        Some(Value::Null) => &none,
        _ => return Err(ODD),
    };
    let provis = metadata.get("gaeb_provis").and_then(Value::as_str).unwrap_or_default();
    let priced = Line {
        unit: word("unit"),
        description: "",
        quantity: word("quantity"),
        unit_rate: word("unit_rate"),
        total: word("total"),
        metadata,
    };
    if priced.is_section()? || provis.trim().to_lowercase() == "withouttotal" {
        return Ok(Num::ZERO);
    }
    Ok(Num::read(word("total"))?.unwrap_or(Num::ZERO))
}

/// The lines as the JSON text of the snapshot, their number and their sum. A large bill is held
/// once, as text, and one line at a time is read.
async fn positions(change: &mut Change, bill: &str) -> Result<(String, usize, Num), Stop> {
    let (mut text, mut count, mut sum) = (String::from("["), 0_usize, Num::ZERO);
    let lines = sqlx::query_scalar::<_, String>(LINES).bind(bill).fetch(change.db());
    rows::each(lines, |row| {
        let line = record(&row)?;
        sum = sum.plus(adds(&line)?)?;
        if count > 0 {
            text.push_str(", ");
        }
        text.push_str(&dumps(&Value::Object(line)));
        count += 1;
        Ok(())
    })
    .await?;
    text.push(']');
    Ok((text, count, sum))
}

#[derive(Serialize)]
struct Snapshot<'a> {
    id: &'a str,
    boq_id: &'a str,
    name: &'a str,
    description: &'a str,
    position_count: usize,
    grand_total: Plain,
    created_at: String,
    created_by: &'a str,
}

pub(crate) async fn create_snapshot(
    ctx: Ctx,
    user: Principal,
    new: Named,
    mut change: Change,
) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let head: Option<(String, String)> = sqlx::query_as("SELECT name, status FROM oe_boq_boq WHERE id = $1")
        .bind(bill)
        .fetch_optional(change.db())
        .await?;
    let (boq_name, boq_status) = head.ok_or(Stop::Forward("the bill is gone"))?;
    let (lines, count, total) = positions(&mut change, bill).await?;
    let markups = records(&mut change, MARKUPS, bill).await?;
    let mut links = records(&mut change, LINKS, bill).await?;
    // Python keeps an empty list or object where nothing is stored.
    for link in &mut links {
        for (name, empty) in
            [("element_stable_ids", json!([])), ("variable_overrides", json!({})), ("metadata", json!({}))]
        {
            if link.get(name).is_none_or(Value::is_null) {
                link.insert(name.to_owned(), empty);
            }
        }
    }
    let mut kept = format!(
        "{{\"boq_name\": {}, \"boq_status\": {}, \"positions\": ",
        dumps(&Value::from(boq_name)),
        dumps(&Value::from(boq_status))
    );
    kept.push_str(&lines);
    drop(lines);
    let markups = Value::from(markups.into_iter().map(Value::Object).collect::<Vec<_>>());
    let links = Value::from(links.into_iter().map(Value::Object).collect::<Vec<_>>());
    for (key, value) in [
        (", \"markups\": ", dumps(&markups)),
        (", \"position_count\": ", count.to_string()),
        (", \"quantity_links\": ", dumps(&links)),
    ] {
        kept.push_str(key);
        kept.push_str(&value);
    }
    kept.push('}');
    let name = if new.name.is_empty() { format!("Snapshot ({count} positions)") } else { new.name };
    if name.chars().count() > 255 {
        return Err(Stop::Forward("a name the database does not hold"));
    }
    let id = new_id();
    let created_at: String = sqlx::query_scalar(concat!(
        "INSERT INTO oe_boq_snapshot (id, boq_id, name, description, snapshot_data, total_value, position_count, ",
        "created_by, created_at, updated_at) VALUES ($1, $2, $3, $4, $5::text::json, $6, $7, $8, ",
        "clock_timestamp(), clock_timestamp()) RETURNING ",
        moment!("created_at")
    ))
    .bind(&id)
    .bind(bill)
    .bind(&name)
    .bind(&new.description)
    .bind(kept)
    .bind(total.to_string())
    .bind(i32::try_from(count).map_err(|_| Stop::Forward("too many lines"))?)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&Snapshot {
        id: &id,
        boq_id: bill,
        name: &name,
        description: &new.description,
        position_count: count,
        grand_total: Plain(total),
        created_at,
        created_by: &user.id,
    })?;
    done(change, reply.created())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_a_snapshot_adds_up() {
        let line = |unit: &str, quantity: &str, total: &str, metadata: Value| {
            let line =
                json!({"unit": unit, "quantity": quantity, "unit_rate": "0", "total": total, "metadata": metadata});
            line.as_object().cloned().unwrap()
        };
        let lines = [
            line("Section", "0", "999", json!({})),
            line("m2", "2", "100.0050", json!({})),
            line("m2", "1", "7", json!({"gaeb_provis": " WithoutTotal "})),
            line("m3", "1", "x", Value::Null),
            line("m", "0", "-0.5", json!({})),
        ];
        let sum = lines.iter().try_fold(Num::ZERO, |sum: Num, line| -> Result<Num, Stop> { sum.plus(adds(line)?) });
        assert_eq!(sum.unwrap().to_string(), "99.5050");
    }
}
