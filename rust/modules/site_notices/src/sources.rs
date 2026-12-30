//! Records of other registers that a notice can be drafted from.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    json::truthy,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

const NCR: &str = "\
    SELECT t.id, t.ncr_number AS number, t.title, t.description, t.location_description AS location, \
           t.corrective_action AS action, t.due_date::text AS due, t.status, t.metadata::text AS record \
      FROM oe_ncr_ncr t WHERE t.project_id = $1 ORDER BY t.created_at DESC LIMIT 200";

const INSPECTIONS: &str = "\
    SELECT t.id, t.inspection_number AS number, t.title, t.location, t.checklist_data::text AS checklist \
      FROM oe_inspections_inspection t WHERE t.project_id = $1 ORDER BY t.created_at DESC LIMIT 200";

/// A day stored at midnight of another time zone is Python's to read.
const PUNCH: &str = "\
    SELECT t.id, t.title, t.description, coalesce(nullif(t.area, ''), t.asset_label) AS location, t.status, \
           CASE WHEN extract(epoch FROM t.due_date) % 86400 <> 0 THEN 'unsure' \
                ELSE to_char(t.due_date AT TIME ZONE 'UTC', 'YYYY-MM-DD') END AS due \
      FROM oe_punchlist_item t WHERE t.project_id = $1 ORDER BY t.created_at DESC LIMIT 300";

const SUPERVISION: &str = "\
    SELECT t.id, t.ordinal, t.observation, t.category, t.status, t.structured_fields::text AS fields \
      FROM oe_site_supervision_entry t WHERE t.project_id = $1 ORDER BY t.created_at DESC LIMIT 300";

const CITED: &str = "\
    SELECT r.source_id, coalesce(nullif(n.notice_number, ''), 'draft') \
      FROM oe_site_notices_remark r JOIN oe_site_notices_notice n ON n.id = r.notice_id \
     WHERE n.project_id = $1 AND r.source_type = $2 AND r.source_id <> '' AND n.status <> 'withdrawn'";

#[derive(FromRow)]
struct Ncr {
    id: Id,
    number: String,
    title: String,
    description: String,
    location: Option<String>,
    action: Option<String>,
    due: Option<String>,
    status: String,
    record: Stored<Option<Record>>,
}

#[derive(FromRow)]
struct Inspection {
    id: Id,
    number: String,
    title: String,
    location: Option<String>,
    checklist: Stored<Value>,
}

#[derive(FromRow)]
struct Punch {
    id: Id,
    title: String,
    description: String,
    location: Option<String>,
    status: String,
    due: Option<String>,
}

#[derive(FromRow)]
struct Entry {
    id: Id,
    ordinal: String,
    observation: String,
    category: String,
    status: String,
    fields: Stored<Value>,
}

#[derive(Serialize)]
struct Candidate<'a> {
    source_type: &'a str,
    source_id: String,
    source_label: String,
    description: String,
    location: String,
    norm_ref: String,
    required_action: String,
    due_date: Option<String>,
    in_notices: Vec<String>,
}

#[derive(Serialize)]
struct Page<'a> {
    items: Vec<Candidate<'a>>,
    total: usize,
    offset: i64,
    limit: i64,
}

struct Asked<'a> {
    kind: &'a str,
    ids: Option<Vec<&'a str>>,
    offset: i64,
    limit: i64,
}

fn read(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    let ids = ask::text(ctx, "ids", 0, 10_000)?.filter(|ids| !ids.is_empty());
    Ok(Asked {
        kind: ask::required(ask::text(ctx, "source_type", 0, 40)?)?,
        ids: ids.map(|ids| ids.split(',').map(py_strip).filter(|id| !id.is_empty()).collect()),
        offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
        limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(500),
    })
}

pub(crate) fn query(ctx: &Ctx) -> Result<(), Stop> {
    read(ctx).map(|_| ())
}

fn cut(text: &str, longest: usize) -> String {
    text.chars().take(longest).collect()
}

/// `str(value or "")`, for a value that is a text or nothing.
fn text(value: Option<&Value>) -> Result<&str, Stop> {
    match value {
        Some(Value::String(text)) => Ok(text),
        Some(value) if truthy(value) => Err(Stop::Forward("a stored value that is no text")),
        _ => Ok(""),
    }
}

/// Title and text under each other, stripped.
fn both(title: &str, text: &str) -> String {
    py_strip(&format!("{title}\n{text}")).to_owned()
}

fn from_ncr(row: Ncr, ids: Option<&[&str]>) -> Result<Option<Candidate<'static>>, Stop> {
    let wanted = match ids {
        Some(ids) => ids.contains(&row.id.0.as_str()),
        None => !matches!(row.status.as_str(), "closed" | "resolved" | "verified" | "cancelled" | "void"),
    };
    if !wanted {
        return Ok(None);
    }
    let label = format!("{} {}", row.number, row.title);
    let description = if row.description.is_empty() || row.description == row.title {
        row.title
    } else {
        both(&row.title, &row.description)
    };
    let description = if description.is_empty() { label.as_str() } else { description.as_str() };
    let norm = text(row.record.0.as_ref().and_then(|record| record.get("norm_ref")))?;
    Ok(Some(Candidate {
        source_type: "ncr",
        source_id: row.id.0,
        source_label: cut(&label, 255),
        description: py_strip(description).to_owned(),
        location: cut(&row.location.unwrap_or_default(), 500),
        norm_ref: cut(norm, 500),
        required_action: row.action.unwrap_or_default(),
        due_date: row.due,
        in_notices: Vec::new(),
    }))
}

/// One candidate for every answer in the checklist that says no.
fn from_inspection(row: &Inspection, ids: Option<&[&str]>) -> Result<Vec<Candidate<'static>>, Stop> {
    let mut found = Vec::new();
    for (at, item) in row.checklist.0.as_array().into_iter().flatten().enumerate() {
        let Some(item) = item.as_object() else { continue };
        let answer = item.get("response").and_then(Value::as_str).unwrap_or("");
        if !matches!(py_strip(answer).to_lowercase().as_str(), "no" | "fail" | "false" | "0" | "failed") {
            continue;
        }
        let id = format!("{}:{at}", row.id.0);
        if ids.is_some_and(|ids| !ids.contains(&id.as_str()) && !ids.contains(&row.id.0.as_str())) {
            continue;
        }
        let question = text(item.get("question"))?;
        let label = cut(&format!("{} {}: {question}", row.number, row.title), 255);
        let description = both(question, text(item.get("notes"))?);
        let norm = match text(item.get("norm_ref"))? {
            "" => text(item.get("reference"))?,
            norm => norm,
        };
        found.push(Candidate {
            source_type: "inspection",
            source_id: id,
            description: if description.is_empty() { py_strip(&label).to_owned() } else { description },
            source_label: label,
            location: cut(row.location.as_deref().unwrap_or(""), 500),
            norm_ref: cut(norm, 500),
            required_action: String::new(),
            due_date: None,
            in_notices: Vec::new(),
        });
    }
    Ok(found)
}

fn from_punch(row: Punch, ids: Option<&[&str]>) -> Result<Option<Candidate<'static>>, Stop> {
    let wanted = match ids {
        Some(ids) => ids.contains(&row.id.0.as_str()),
        None => !matches!(row.status.as_str(), "closed" | "verified"),
    };
    if !wanted {
        return Ok(None);
    }
    if row.due.as_deref() == Some("unsure") {
        return Err(Stop::Forward("a day stored in another time zone"));
    }
    let description = if row.description.is_empty() {
        py_strip(&row.title).to_owned()
    } else {
        both(&row.title, &row.description)
    };
    Ok(Some(Candidate {
        source_type: "punch_item",
        source_id: row.id.0,
        description,
        source_label: cut(&row.title, 255),
        location: cut(&row.location.unwrap_or_default(), 500),
        norm_ref: String::new(),
        required_action: String::new(),
        due_date: row.due,
        in_notices: Vec::new(),
    }))
}

fn from_entry(row: Entry, ids: Option<&[&str]>) -> Result<Option<Candidate<'static>>, Stop> {
    let wanted = match ids {
        Some(ids) => ids.contains(&row.id.0.as_str()),
        None => !matches!(row.status.as_str(), "closed" | "refused_motivated") && row.category != "conformance",
    };
    if !wanted {
        return Ok(None);
    }
    let label = cut(py_strip(&format!("{} {}", row.ordinal, row.observation)), 255);
    let field = |name: &str| text(row.fields.0.get(name));
    let location = match field("location")? {
        "" => field("element")?,
        location => location,
    };
    Ok(Some(Candidate {
        source_type: "supervision_entry",
        source_id: row.id.0,
        description: py_strip(if row.observation.is_empty() { &label } else { &row.observation }).to_owned(),
        location: cut(location, 500),
        norm_ref: cut(field("norm_ref")?, 500),
        required_action: field("required_action")?.to_owned(),
        source_label: label,
        due_date: None,
        in_notices: Vec::new(),
    }))
}

pub(crate) async fn candidates(ctx: Ctx, _: Principal) -> Outcome {
    let asked = read(&ctx)?;
    let project = ctx.project()?;
    let ids = asked.ids.as_deref();
    let mut found = Vec::new();
    match asked.kind {
        "ncr" => {
            let rows: Vec<Ncr> = sqlx::query_as(NCR).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
            for row in rows {
                found.extend(from_ncr(row, ids)?);
            }
        }
        "inspection" => {
            let rows: Vec<Inspection> =
                sqlx::query_as(INSPECTIONS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
            for row in &rows {
                found.extend(from_inspection(row, ids)?);
            }
        }
        "punch_item" => {
            let rows: Vec<Punch> = sqlx::query_as(PUNCH).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
            for row in rows {
                found.extend(from_punch(row, ids)?);
            }
        }
        "supervision_entry" => {
            let rows: Vec<Entry> =
                sqlx::query_as(SUPERVISION).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
            for row in rows {
                found.extend(from_entry(row, ids)?);
            }
        }
        _ => {}
    }
    let total = found.len();
    let start = usize::try_from(asked.offset).unwrap_or(total);
    let limit = usize::try_from(asked.limit).unwrap_or(0);
    let mut items: Vec<Candidate> = found.into_iter().skip(start).take(limit).collect();
    if !items.is_empty() {
        let cited: Vec<(String, String)> =
            sqlx::query_as(CITED).bind(project).bind(asked.kind).fetch_all(&ctx.pool).await.map_err(failed)?;
        let mut numbers: HashMap<String, Vec<String>> = HashMap::new();
        for (id, number) in cited {
            numbers.entry(id).or_default().push(number);
        }
        for item in &mut items {
            item.in_notices = numbers.remove(&item.source_id).unwrap_or_default();
        }
    }
    Reply::json(&Page { items, total, offset: asked.offset, limit: asked.limit })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn failed_answers_of_an_inspection() {
        let checklist = serde_json::json!([
            {"question": "Dry?", "response": " NO ", "notes": "wet", "reference": "EN 1"},
            {"question": "Even?", "response": "yes"},
            "loose text",
            {"response": "0"},
        ]);
        let row = Inspection {
            id: Id("i".into()),
            number: "I-1".into(),
            title: "Slab".into(),
            location: None,
            checklist: Stored(checklist),
        };
        let all = from_inspection(&row, None).unwrap();
        assert_eq!(all.len(), 2);
        assert_eq!((all[0].source_id.as_str(), all[0].description.as_str()), ("i:0", "Dry?\nwet"));
        assert_eq!((all[0].norm_ref.as_str(), all[1].description.as_str()), ("EN 1", "I-1 Slab:"));
        assert_eq!(from_inspection(&row, Some(&["i:3"])).unwrap().len(), 1);
        assert_eq!(from_inspection(&row, Some(&["i"])).unwrap().len(), 2);
    }
}
