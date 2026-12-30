//! Finding, importing and removing locations. Python keeps no history of these changes.

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, text},
    json, new_id, projects,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{LOCATIONS, Location, NAMED, shaped};

const UNLOGGED: History = History::Silent("Python logs no activity for locations");
const REFUSED: Stop = Stop::Forward("Python words this refusal");

fn event(name: &'static str, kind: &str, id: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "locations", object: format!("{kind}:{id}"), data }])
}

async fn read(change: &mut Change, ids: &[String]) -> Result<Vec<Location>, Stop> {
    let mut rows = shaped(sqlx::query_as(NAMED).bind(ids).fetch_all(change.db()).await.map_err(failed)?)?;
    for row in &mut rows {
        // These answers name a location by its code alone.
        row.path.clone_from(&row.code);
    }
    Ok(rows)
}

pub(crate) struct Wanted {
    project: String,
    location: Option<String>,
    code: Option<String>,
    text: Option<String>,
    storey: Option<String>,
}

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let some =
            |name| Ok::<_, Stop>(fields.get(name, text(0, usize::MAX))?.optional().filter(|text| !text.is_empty()));
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            location: fields.get("location_id", id)?.optional(),
            code: some("code")?,
            text: some("text")?,
            storey: some("storey")?,
        })
    }
}

fn folded(text: &str) -> String {
    py_strip(text).to_lowercase()
}

/// How deep a kind sits, as `KIND_RANK` of the Python module has it.
fn depth(kind: &str) -> u8 {
    match kind {
        "building" => 1,
        "level" => 2,
        "zone" => 3,
        "room" | "grid_area" => 4,
        _ => 0,
    }
}

/// The exact code, then a code or name whatever its case, then the deepest location of the storey.
fn find<'a>(rows: &'a [Location], wanted: &Wanted) -> Option<&'a Location> {
    let by_code = |code: &String| rows.iter().find(|row| row.code == py_strip(code));
    let by_text = |text: &String| {
        let text = folded(text);
        // Python does not strip what is stored.
        rows.iter().find(|row| row.code.to_lowercase() == text || row.name.to_lowercase() == text)
    };
    let by_storey = |storey: &String| {
        let storey = folded(storey);
        let here = |row: &&Location| folded(row.bim_storey.as_deref().unwrap_or("")) == storey;
        // The first of the deepest, where `max_by_key` alone would take the last.
        rows.iter().rev().filter(here).max_by_key(|row| depth(&row.kind))
    };
    let found = wanted.code.as_ref().and_then(by_code);
    let found = found.or_else(|| wanted.text.as_ref().and_then(by_text));
    found.or_else(|| wanted.storey.as_ref().and_then(by_storey))
}

/// Asked with a body, though it changes nothing.
pub(crate) async fn resolve(_: Ctx, _: Principal, wanted: Wanted, mut change: Change) -> Result<Written, Stop> {
    let found = if let Some(location) = &wanted.location {
        read(&mut change, std::slice::from_ref(location))
            .await?
            .into_iter()
            .find(|row| row.project_id.0 == wanted.project)
    } else {
        let rows: Vec<Location> =
            sqlx::query_as(LOCATIONS).bind(&wanted.project).fetch_all(change.db()).await.map_err(failed)?;
        let id = find(&rows, &wanted).map(|row| row.id.0.clone());
        read(&mut change, id.as_slice()).await?.pop()
    };
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, UNLOGGED, Events::Silent("nothing has changed")))
}

pub(crate) struct Import {
    project: String,
    takt: String,
    parent: Option<String>,
}

impl Input for Import {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            takt: fields.get("takt_schedule_id", id)?.required()?,
            parent: fields.get("parent_id", id)?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Imported {
    created: Vec<Location>,
    existing: usize,
}

/// "Z03", or "Z03-2" and so on where that is taken.
fn code(order: i32, taken: &mut HashSet<String>) -> String {
    let base = format!("Z{order:02}");
    let mut code = base.clone();
    let mut n = 2;
    while !taken.insert(code.clone()) {
        code = format!("{base}-{n}");
        n += 1;
    }
    code
}

/// One zone for each takt location that has none yet.
pub(crate) async fn import_takt(_: Ctx, _: Principal, sent: Import, mut change: Change) -> Result<Written, Stop> {
    let here: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_schedule_advanced_takt_schedule t \
         JOIN oe_schedule_advanced_master_schedule m ON m.id = t.master_schedule_id \
         WHERE t.id = $1 AND m.project_id = $2)",
    )
    .bind(&sent.takt)
    .bind(&sent.project)
    .fetch_one(change.db())
    .await?;
    if !here {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Takt schedule not found").into());
    }
    if let Some(parent) = &sent.parent {
        let here: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_locations_location WHERE id = $1 AND project_id = $2)")
                .bind(parent)
                .bind(&sent.project)
                .fetch_one(change.db())
                .await?;
        if !here {
            return Err(REFUSED);
        }
    }
    let zones: Vec<(Id, i32)> = sqlx::query_as(
        "SELECT id, sequence_order FROM oe_schedule_advanced_takt_location WHERE takt_schedule_id = $1 \
         ORDER BY sequence_order",
    )
    .bind(&sent.takt)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let known: Vec<(String, Option<Id>)> =
        sqlx::query_as("SELECT code, takt_location_id FROM oe_locations_location WHERE project_id = $1")
            .bind(&sent.project)
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
    let (mut taken, mut linked) = (HashSet::new(), HashSet::new());
    for (code, zone) in known {
        taken.insert(code);
        linked.extend(zone.map(|zone| zone.0));
    }
    let (mut ids, mut from, mut codes) = (Vec::new(), Vec::new(), Vec::new());
    let all = zones.len();
    for (zone, order) in zones {
        if !linked.contains(&zone.0) {
            ids.push(new_id());
            from.push(zone.0);
            codes.push(code(order, &mut taken));
        }
    }
    if !ids.is_empty() {
        sqlx::query(
            "INSERT INTO oe_locations_location (id, created_at, updated_at, project_id, parent_id, kind, code, name, \
             description, sort_order, bim_element_ids, takt_location_id, area_sqm, metadata) \
             SELECT n.id, clock_timestamp(), clock_timestamp(), $1, $2, 'zone', n.code, z.name, z.description, \
             z.sequence_order, '[]'::json, z.id, z.work_area_sqm, $3::text::json \
             FROM unnest($4::text[], $5::text[], $6::text[]) n(id, zone, code) \
             JOIN oe_schedule_advanced_takt_location z ON z.id = n.zone",
        )
        .bind(&sent.project)
        .bind(&sent.parent)
        .bind(json::dumps(&json!({"imported_from": {"kind": "takt", "takt_schedule_id": sent.takt}})))
        .bind(&ids)
        .bind(&from)
        .bind(&codes)
        .execute(change.db())
        .await?;
    }
    let created = read(&mut change, &ids).await?;
    let events = if created.is_empty() {
        Events::Silent("nothing was imported")
    } else {
        let data = json!({"project_id": sent.project, "source": "takt", "count": created.len()});
        event("locations.location.imported", "project", &sent.project, data)
    };
    let existing = all - created.len();
    let reply = Reply::json(&Imported { created, existing })?;
    Ok(change.done(reply, UNLOGGED, events))
}

/// The location and all below it, in the order `descendants` of the Python service walks them.
fn below(root: &str, rows: Vec<(Id, Option<Id>)>) -> Vec<String> {
    let mut children: HashMap<String, Vec<String>> = HashMap::new();
    for (id, parent) in rows {
        if let Some(parent) = parent {
            children.entry(parent.0).or_default().push(id.0);
        }
    }
    let (mut found, mut seen, mut stack) = (Vec::new(), HashSet::new(), vec![root.to_owned()]);
    while let Some(at) = stack.pop() {
        if seen.insert(at.clone()) {
            stack.extend(children.get(&at).into_iter().flatten().cloned());
            found.push(at);
        }
    }
    found
}

/// What is below the location goes with it, by the foreign key. Python names the records that still
/// point into it.
pub(crate) async fn delete_location(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("location_id")?;
    let project: Option<Id> =
        sqlx::query_scalar("SELECT project_id FROM oe_locations_location WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Location not found")))?.0;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let rows: Vec<(Id, Option<Id>)> = sqlx::query_as(
        "SELECT id, parent_id FROM oe_locations_location WHERE project_id = $1 ORDER BY sort_order, code",
    )
    .bind(&project)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let subtree = below(id, rows);
    let used: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_ncr_ncr WHERE location_id = ANY($1)) \
         OR EXISTS (SELECT 1 FROM oe_punchlist_item WHERE location_id = ANY($1)) \
         OR EXISTS (SELECT 1 FROM oe_rfi_rfi WHERE location_id = ANY($1)) \
         OR EXISTS (SELECT 1 FROM oe_inspections_inspection WHERE location_id = ANY($1)) \
         OR EXISTS (SELECT 1 FROM oe_cc_asbuilt_record WHERE location_id = ANY($1)) \
         OR EXISTS (SELECT 1 FROM oe_progress_entry WHERE location_id = ANY($1)) \
         OR EXISTS (SELECT 1 FROM oe_progress_plan WHERE location_id = ANY($1)) \
         OR EXISTS (SELECT 1 FROM oe_documents_photo WHERE location_id = ANY($1))",
    )
    .bind(&subtree)
    .fetch_one(change.db())
    .await?;
    if used {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_locations_location WHERE id = $1").bind(id).execute(change.db()).await?;
    let data = json!({"project_id": project, "location_id": id, "subtree": subtree});
    let events = event("locations.location.deleted", "location", id, data);
    Ok(change.done(Reply::nothing(), UNLOGGED, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_code_that_is_taken_gets_a_number() {
        let mut taken = HashSet::from(["Z03".to_owned(), "Z03-2".to_owned()]);
        assert_eq!(code(3, &mut taken), "Z03-3");
        assert_eq!(code(3, &mut taken), "Z03-4");
        assert_eq!(code(12, &mut taken), "Z12");
        assert_eq!(code(-1, &mut taken), "Z-1");
    }

    #[test]
    fn what_is_below_a_location() {
        let row = |id: &str, parent: Option<&str>| (Id(id.into()), parent.map(|parent| Id(parent.into())));
        let rows = vec![row("a", None), row("b", Some("a")), row("c", Some("a")), row("d", Some("b")), row("e", None)];
        assert_eq!(below("a", rows), ["a", "c", "b", "d"]);
        assert_eq!(below("r", vec![row("r", Some("r"))]), ["r"]);
    }
}
