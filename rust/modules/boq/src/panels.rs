//! Side panels of the editor: the quantity history and the copilot thread of a line, and the trade
//! templates of the wizard.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, moment, stored::Id, stored::failed, text::py_strip};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use crate::access;

#[derive(Serialize, sqlx::FromRow)]
struct Change {
    id: Id,
    old_quantity: String,
    new_quantity: String,
    unit: String,
    source: String,
    source_ref: String,
    changed_by: Option<String>,
    #[sqlx(rename = "created")]
    created_at: String,
}

#[derive(Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn paging(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100);
    Ok((offset, limit))
}

pub async fn history(ctx: Ctx, user: Principal) -> Outcome {
    let (offset, limit) = paging(&ctx)?;
    let (position, _) = access::position(&ctx, &user).await?;
    // The moment as `datetime.isoformat` writes it.
    let items: Vec<Change> = sqlx::query_as(
        "SELECT id, old_quantity, new_quantity, unit, source, source_ref, changed_by, \
         replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+') \
         AS created FROM oe_boq_quantity_history WHERE position_id = $1 \
         ORDER BY created_at DESC, id LIMIT $2 OFFSET $3",
    )
    .bind(position)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_boq_quantity_history WHERE position_id = $1")
        .bind(position)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Paged { items, total, offset, limit })
}

/// One proposal as `CopilotActionProposal` writes it.
#[derive(Serialize)]
struct Proposal {
    action_type: String,
    payload: Map<String, Value>,
    before: Map<String, Value>,
    confidence: f64,
    source: Option<Map<String, Value>>,
    status: String,
    error: String,
}

/// A stored proposal in the shape Python wrote it. What Python would coerce, trim or drop is
/// left to it.
fn proposal(stored: &Value) -> Option<Proposal> {
    const KINDS: [&str; 4] = ["update_description", "set_quantity", "set_unit_rate", "add_resources"];
    const STATES: [&str; 5] = ["auto_applied", "needs_review", "applied", "dismissed", "failed"];
    let fields = stored.as_object()?;
    let record = |name| match fields.get(name) {
        None => Some(Map::new()),
        Some(Value::Object(inner)) => Some(inner.clone()),
        Some(_) => None,
    };
    let word = |name, usual: &str| match fields.get(name) {
        None => Some(usual.to_owned()),
        Some(Value::String(text)) if py_strip(text) == text => Some(text.clone()),
        Some(_) => None,
    };
    let action_type = fields.get("action_type")?.as_str().filter(|kind| KINDS.contains(kind))?.to_owned();
    let confidence = match fields.get("confidence") {
        None => 0.0,
        Some(value) => value.as_f64().filter(|n| *n == 0.0 || (1e-4..=1.0).contains(n))?,
    };
    let source = match fields.get("source") {
        None | Some(Value::Null) => None,
        Some(Value::Object(inner)) => Some(inner.clone()),
        Some(_) => return None,
    };
    let status = word("status", "needs_review").filter(|status| STATES.contains(&status.as_str()))?;
    Some(Proposal {
        action_type,
        payload: record("payload")?,
        before: record("before")?,
        confidence,
        source,
        status,
        error: word("error", "")?,
    })
}

fn proposals(stored: Option<&str>) -> Result<Vec<Proposal>, Stop> {
    const ODD: Stop = Stop::Forward("a proposal Python reads its own way");
    let Some(text) = stored else { return Ok(Vec::new()) };
    let value: Value = serde_json::from_str(text).map_err(|_| ODD)?;
    let Value::Array(listed) = value else { return Ok(Vec::new()) };
    if !listed.iter().all(oe_core::stored::alike) {
        return Err(ODD);
    }
    listed.iter().map(|one| proposal(one).ok_or(ODD)).collect()
}

#[derive(sqlx::FromRow)]
struct Turn {
    id: Id,
    position_id: Id,
    boq_id: Id,
    project_id: Id,
    role: String,
    content: String,
    actions: Option<String>,
    created: String,
    created_by: Option<Id>,
}

#[derive(Serialize)]
struct Message {
    id: Id,
    position_id: Id,
    boq_id: Id,
    project_id: Id,
    role: String,
    content: String,
    actions: Vec<Proposal>,
    created_at: String,
    created_by: Option<Id>,
}

pub async fn copilot(ctx: Ctx, user: Principal) -> Outcome {
    let (position, _) = access::position(&ctx, &user).await?;
    let turns: Vec<Turn> = sqlx::query_as(concat!(
        "SELECT m.id, m.position_id, m.boq_id, m.project_id, m.role, m.content, m.actions::text AS actions, ",
        moment!("m.created_at"),
        " AS created, m.created_by FROM oe_boq_position_copilot_message m WHERE m.position_id = $1 ",
        "ORDER BY m.created_at"
    ))
    .bind(position)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let messages = turns
        .into_iter()
        .map(|turn| {
            Ok(Message {
                actions: proposals(turn.actions.as_deref())?,
                id: turn.id,
                position_id: turn.position_id,
                boq_id: turn.boq_id,
                project_id: turn.project_id,
                role: turn.role,
                content: turn.content,
                created_at: turn.created,
                created_by: turn.created_by,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&messages)
}

/// `core/country_data/boq_trade_templates.json`, as `trade_templates._parse` reads it.
#[derive(Deserialize)]
struct Catalogue {
    #[serde(default)]
    neutral: Vec<Template>,
    #[serde(default)]
    countries: Option<Map<String, Value>>,
}

#[derive(Deserialize)]
struct Template {
    id: String,
    name: Option<String>,
    #[serde(default)]
    description: String,
    #[serde(default)]
    standard: String,
    icon: Option<String>,
    /// Ordinal, description and, for a section with subsections, their list.
    #[serde(default)]
    sections: Vec<Vec<Value>>,
}

#[derive(Serialize)]
struct Line {
    ordinal: String,
    description: String,
}

#[derive(Serialize)]
struct Section {
    ordinal: String,
    description: String,
    subsections: Vec<Line>,
}

#[derive(Serialize)]
struct Info {
    id: String,
    name: String,
    description: String,
    standard: String,
    icon: String,
    country: Option<String>,
    section_count: usize,
    subsection_count: usize,
    sections: Vec<Section>,
}

const ODD_TEMPLATE: Stop = Stop::Forward("a trade template Rust does not read");

fn line(row: &[Value]) -> Result<Line, Stop> {
    let text = |at: usize| row.get(at).and_then(Value::as_str).map(str::to_owned).ok_or(ODD_TEMPLATE);
    Ok(Line { ordinal: text(0)?, description: text(1)? })
}

fn section(row: &[Value]) -> Result<Section, Stop> {
    let head = line(row)?;
    let below = match row.get(2) {
        None => &[][..],
        Some(listed) => listed.as_array().ok_or(ODD_TEMPLATE)?,
    };
    let subsections = below
        .iter()
        .map(|sub| line(sub.as_array().ok_or(ODD_TEMPLATE)?))
        .collect::<Result<_, _>>()?;
    Ok(Section { ordinal: head.ordinal, description: head.description, subsections })
}

fn info(template: &Template, country: Option<&str>) -> Result<Info, Stop> {
    let sections = template.sections.iter().map(|row| section(row)).collect::<Result<Vec<_>, _>>()?;
    Ok(Info {
        id: template.id.clone(),
        name: template.name.clone().unwrap_or_else(|| template.id.clone()),
        description: template.description.clone(),
        standard: template.standard.clone(),
        icon: template.icon.clone().unwrap_or_else(|| "FileText".to_owned()),
        country: country.map(str::to_owned),
        section_count: sections.len(),
        subsection_count: sections.iter().map(|section| section.subsections.len()).sum(),
        sections,
    })
}

pub async fn trade_templates(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = paging(&ctx)?;
    let country = ask::text(&ctx, "country", 0, 2)?.unwrap_or_default();
    let wanted = py_strip(country);
    if !wanted.is_ascii() {
        return Err(Stop::Forward("a country in letters Python folds its own way"));
    }
    let wanted = wanted.to_ascii_uppercase();
    let catalogue = ctx.registry::<Catalogue>("core/country_data/boq_trade_templates.json")?;
    let mut found = Vec::new();
    for template in &catalogue.neutral {
        found.push(info(template, None)?);
    }
    for (code, listed) in catalogue.countries.iter().flatten() {
        let code = code.to_uppercase();
        if wanted.is_empty() || code != wanted {
            continue;
        }
        let listed = Vec::<Template>::deserialize(listed).map_err(|_| ODD_TEMPLATE)?;
        for template in &listed {
            found.push(info(template, Some(&code))?);
        }
    }
    let total = i64::try_from(found.len()).unwrap_or(i64::MAX);
    let items: Vec<Info> = found
        .into_iter()
        .skip(usize::try_from(offset).unwrap_or(usize::MAX))
        .take(usize::try_from(limit).unwrap_or(usize::MAX))
        .collect();
    Reply::json(&Paged { items, total, offset, limit })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_proposal_is_answered_as_stored_or_not_at_all() {
        let good = json!([{"action_type": "set_quantity", "payload": {"quantity": 2}, "confidence": 0.5}]);
        assert_eq!(proposals(Some(&good.to_string())).unwrap().len(), 1);
        assert!(proposals(Some("null")).unwrap().is_empty());
        for odd in [json!([1]), json!([{"action_type": "other"}]), json!([{"action_type": "set_quantity", "confidence": 2}])] {
            assert!(proposals(Some(&odd.to_string())).is_err(), "{odd}");
        }
    }
}
