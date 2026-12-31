//! A report that is still open is removed, one whose correction is verified is closed.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update,
    Written,
    body::{day, decimal, id, list, one_of, record, stripped, whole},
    json as columns,
    num::Num,
    projects,
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{ONE, Report, Row};

/// Python keeps no history of this and publishes no event.
pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("ncr_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_ncr_ncr WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "NCR not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "closed" || status == "void" {
        let remedy = if status == "closed" { "" } else { " Voiding already takes it out of the open register." };
        let detail = format!("Cannot delete a {status} NCR: it is kept as the quality record.{remedy}");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_ncr_ncr WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}

fn refused(detail: impl Into<String>) -> Stop {
    let detail: String = detail.into();
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

/// Whether a text says nothing, as the rules of the module see it.
fn blank(text: Option<&str>) -> bool {
    text.is_none_or(|text| py_strip(text).is_empty())
}

pub async fn close(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("ncr_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_ncr_ncr WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "NCR not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    match status.as_str() {
        "verification" => {}
        "closed" => return Err(refused("NCR is already closed")),
        "void" => return Err(refused("Cannot close a voided NCR")),
        _ => {
            return Err(refused(format!(
                "Cannot close an NCR from status '{status}'. \
                 An NCR must be in 'verification' status before it can be closed."
            )));
        }
    }
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;
    if row.corrective_action.as_deref().is_none_or(str::is_empty) {
        return Err(refused("Cannot close an NCR without a corrective action"));
    }
    let costs = row.cost_impact.as_deref().is_some_and(|cost| !cost.is_empty());
    if blank(row.root_cause.as_deref())
        || blank(row.corrective_action.as_deref())
        || (costs && blank(Some(&row.description)))
    {
        return Err(Stop::Forward("a rule of the module refuses this, and Python words it"));
    }
    let now = change.now().await?;
    let mut update = Update::new("oe_ncr_ncr");
    update.put("status", "closed", "");
    update.put("verified_by", user.id.clone(), "");
    update.put("verified_at", now, "::text::timestamptz");
    update.run(id, change.db()).await?;
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;

    let mut metadata = Map::new();
    metadata.insert("ncr_number".into(), row.ncr_number.clone().into());
    let moved =
        Activity { entity_type: "ncr", entity_id: id.to_owned(), action: "status_changed", module: None, metadata };
    let history = History::Full(Box::new(Entry {
        from: Some(status),
        to: Some("closed".into()),
        reason: Some("NCR closed via close_ncr()".to_owned()),
        ..Entry::of(moved)
    }));
    let events = if costs {
        Events::Send(vec![Event {
            name: "ncr.closed_with_cost_impact",
            source_module: "ncr",
            object: format!("ncr:{id}"),
            data: json!({
                "ncr_id": id,
                "project_id": row.project_id,
                "ncr_number": row.ncr_number,
                "title": row.title,
                "cost_impact": row.cost_impact,
                "schedule_impact_days": row.schedule_impact_days,
            }),
        }])
    } else {
        Events::Silent("a report without a cost concerns nobody else")
    };
    // Whoever closes a report verifies it, so no rule has a warning left.
    let reply = Reply::json(&Report::new(row)?)?;
    Ok(change.done(reply, history, events))
}

const KINDS: [&str; 5] = ["material", "workmanship", "design", "documentation", "safety"];
const SEVERITIES: [&str; 4] = ["critical", "major", "minor", "observation"];
const STATUSES: [&str; 6] = ["identified", "under_review", "corrective_action", "verification", "closed", "void"];

/// The texts of `NCRUpdate` that have a column of their own: name, least, most, whether NULL may be stored.
const TEXTS: [(&str, usize, usize, bool); 14] = [
    ("title", 1, 500, false),
    ("description", 1, 10_000, false),
    ("root_cause", 0, 5000, true),
    ("root_cause_category", 0, 100, true),
    ("corrective_action", 0, 5000, true),
    ("preventive_action", 0, 5000, true),
    ("cost_impact", 0, 50, true),
    ("location_description", 0, 500, true),
    ("linked_inspection_id", 0, 36, true),
    ("package_ref", 0, 64, true),
    ("change_order_id", 0, 36, true),
    ("document_id", 0, 36, true),
    ("file_version_id", 36, 36, true),
    ("location_id", 36, 36, true),
];
const PLACES: [(&str, u32, u32, u128); 3] =
    [("location_lat", 10, 7, 90), ("location_lon", 10, 7, 180), ("location_accuracy_m", 6, 2, 9999)];

/// The fields that were sent, `None` for a null.
pub struct Edit {
    texts: Vec<(&'static str, Option<String>)>,
    places: Vec<(&'static str, Option<Num>)>,
    kind: Option<String>,
    severity: Option<String>,
    status: Option<String>,
    days: Option<Option<i64>>,
    due: Option<Option<String>>,
    documents: Option<Vec<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const NULL: Stop = Stop::Forward("a null the column does not take");
        let mut texts = Vec::new();
        for (name, least, most, nullable) in TEXTS {
            let read = stripped(least, most);
            let sent = if name == "file_version_id" || name == "location_id" {
                fields.get(name, id)?.sent()
            } else {
                fields.get(name, read)?.sent()
            };
            let Some(value) = sent else { continue };
            if value.is_none() && !nullable {
                return Err(NULL);
            }
            texts.push((name, value));
        }
        let mut places = Vec::new();
        for (name, digits, scale, most) in PLACES {
            let signed = name != "location_accuracy_m";
            let within = |value: &Num| {
                let size = match value.is_negative() && !value.is_zero() {
                    false => Ok(*value),
                    true if signed => Num::ZERO.minus(*value),
                    true => return false,
                };
                size.and_then(|size| size.compare(Num::new(most, 0))).is_ok_and(|order| order.is_le())
            };
            let sent = fields.get(name, |value| {
                // Python checks the range after it has rounded; a number out of range either way is its.
                oe_core::body::amount(value).filter(&within)?;
                decimal(digits, scale)(value).filter(&within)
            })?;
            if let Some(value) = sent.sent() {
                places.push((name, value));
            }
        }
        let one = |name: &str, allowed: &[&str]| -> Result<Option<String>, Stop> {
            match fields.get(name, one_of(allowed))?.sent() {
                Some(None) => Err(NULL),
                sent => Ok(sent.flatten()),
            }
        };
        let documents = match fields.get("linked_document_ids", list(0, 50, id))?.sent() {
            sent @ Some(_) => Some(sent.flatten().unwrap_or_default()),
            None => None,
        };
        let metadata = match fields.get("metadata", record)?.sent() {
            Some(None) => return Err(NULL),
            sent => sent.flatten(),
        };
        Ok(Self {
            kind: one("ncr_type", &KINDS)?,
            severity: one("severity", &SEVERITIES)?,
            status: one("status", &STATUSES)?,
            days: fields.get("schedule_impact_days", whole(0, i64::from(i32::MAX)))?.sent(),
            due: fields.get("due_date", day)?.sent().map(|sent| sent.map(|day| day.to_string())),
            texts,
            places,
            documents,
            metadata,
        })
    }
}

fn moves(from: &str) -> &'static [&'static str] {
    match from {
        "identified" => &["under_review", "void"],
        "under_review" => &["corrective_action", "identified", "void"],
        "corrective_action" => &["under_review", "verification", "void"],
        "verification" => &["closed", "corrective_action"],
        _ => &[],
    }
}

pub async fn update(ctx: Ctx, user: Principal, new: Edit, mut change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped("ncr")?;
    let id = ctx.id("ncr_id")?;
    let held: String = sqlx::query_scalar("SELECT project_id FROM oe_ncr_ncr WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "NCR not found"))?;
    projects::check(&ctx.pool, &held, &user, Rule::Shared).await?;
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;
    if row.status == "closed" || row.status == "void" {
        return Err(refused(format!("Cannot edit an NCR with status '{}'", row.status)));
    }
    let text = |name: &str| new.texts.iter().find(|(sent, _)| *sent == name).map(|(_, value)| value.as_deref());
    if let Some(Some(place)) = text("location_id") {
        let there: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_locations_location WHERE id = $1 AND project_id = $2)")
                .bind(place)
                .bind(&held)
                .fetch_one(change.db())
                .await?;
        if !there {
            return Err(Stop::Forward("a place Python refuses"));
        }
    }
    let mut documents: Vec<&str> = Vec::new();
    for wanted in new.documents.iter().flatten() {
        if !documents.contains(&wanted.as_str()) {
            documents.push(wanted);
        }
    }
    for document in &documents {
        let there: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_documents_document WHERE id = $1 AND project_id = $2)")
                .bind(*document)
                .bind(&held)
                .fetch_one(change.db())
                .await?;
        if !there {
            return Err(refused("linked_document_ids names a document that is not in this project"));
        }
    }
    if let Some(Some(order)) = text("change_order_id")
        && !order.is_empty()
        && Some(order) != row.change_order_id.as_deref()
    {
        return Err(Stop::Forward("Python knows whether change orders are switched on"));
    }
    let placed = |name: &str, stored: bool| {
        new.places.iter().find(|(sent, _)| *sent == name).map_or(stored, |(_, value)| value.is_some())
    };
    if placed("location_lat", row.location_lat.is_some()) != placed("location_lon", row.location_lon.is_some()) {
        return Err(refused("location_lat and location_lon must both be set or both be cleared"));
    }
    let status = new.status.as_deref().filter(|status| *status != row.status);
    if let Some(status) = status {
        let allowed = moves(&row.status);
        if !allowed.contains(&status) {
            let mut names = allowed.to_vec();
            names.sort_unstable();
            let names = if names.is_empty() { "none".to_owned() } else { names.join(", ") };
            return Err(refused(format!(
                "Cannot transition NCR from '{}' to '{status}'. Allowed transitions: {names}",
                row.status
            )));
        }
        if status == "closed" {
            return Err(Stop::Forward("closing goes through its own action, and Python words that"));
        }
    }
    let sent = !new.texts.is_empty()
        || !new.places.is_empty()
        || [&new.kind, &new.severity, &new.status].iter().any(|value| value.is_some())
        || new.days.is_some()
        || new.due.is_some()
        || new.documents.is_some()
        || new.metadata.is_some();
    if !sent {
        let reply = Reply::json(&Report::new(row)?)?;
        let history = History::Silent("nothing was sent");
        return Ok(change.done(reply, history, Events::Silent("nothing changed")));
    }

    // Two rules of the module warn about a report that stays open: then Python answers with the warning.
    let due = new.due.as_ref().map_or(row.due_date.as_deref(), Option::as_deref);
    if let Some(due) = due {
        let past: bool = sqlx::query_scalar("SELECT $1::text::date <= (now() AT TIME ZONE 'UTC')::date")
            .bind(due)
            .fetch_one(change.db())
            .await?;
        if past {
            return Err(Stop::Forward("an overdue report, which Python warns about"));
        }
    }
    let cost = text("cost_impact").unwrap_or(row.cost_impact.as_deref());
    let description = text("description").flatten().unwrap_or(&row.description);
    if cost.is_some_and(|cost| !cost.is_empty()) && blank(Some(description)) {
        return Err(Stop::Forward("a cost without a description, which Python warns about"));
    }

    // Python writes every field that was sent, so `updated_at` moves with each of them.
    let mut set = Update::new("oe_ncr_ncr");
    for &(name, ref value) in &new.texts {
        set.put(name, value.clone(), "");
        set.put(column, value.clone(), "");
    }
    for &(name, value) in &new.places {
        set.put(name, value.map(|number| number.to_string()), "::text::numeric");
    }
    for (column, value) in [("ncr_type", &new.kind), ("severity", &new.severity), ("status", &new.status)] {
        if let Some(value) = value {
            set.put(column, value.clone(), "");
        }
    }
    if let Some(days) = new.days {
        set.put("schedule_impact_days", days.map(i32::try_from).and_then(Result::ok), "");
    }
    if let Some(due) = &new.due {
        set.put("due_date", due.clone(), "::text::date");
    }
    if new.documents.is_some() {
        let kept = Value::from(documents.iter().map(|id| (*id).to_owned()).collect::<Vec<_>>());
        set.put("linked_document_ids", columns::dumps(&kept), "::text::json");
    }
    if let Some(sent) = new.metadata.clone() {
        set.put("metadata", columns::merged(&row.metadata, sent)?, "::text::json");
    }
    set.run(id, change.db()).await?;
    let history = match status {
        None => History::Silent("Python notes only a change of status"),
        Some(to) => {
            let mut metadata = Map::new();
            metadata.insert("ncr_number".into(), row.ncr_number.clone().into());
            let moved = Activity {
                entity_type: "ncr",
                entity_id: id.to_owned(),
                action: "status_changed",
                module: None,
                metadata,
            };
            History::Full(Box::new(Entry {
                from: Some(row.status.clone()),
                to: Some(to.to_owned()),
                reason: Some("NCR status updated via update_ncr()".to_owned()),
                ..Entry::of(moved)
            }))
        }
    };
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;
    let reply = Reply::json(&Report::new(row)?)?;
    Ok(change.done(reply, history, Events::Silent("Python publishes none")))
}
