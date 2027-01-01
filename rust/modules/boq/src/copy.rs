//! A bill copied with its lines, quantity links and markups: as a duplicate, or as the next
//! revision of its lineage.

use std::collections::{HashMap, HashSet};

use oe_core::{Change, Ctx, Events, History, Principal, Stop, Written, json::dumps, new_id};
use serde_json::{Map, Value, json};

use crate::{
    access,
    bill_writes::{event, started_by},
    bills, guard, log, reads,
    stored::object,
};

const ODD: Stop = Stop::Forward("a stored line that Python copies its own way");
const UNRECORDED: &str = "Python writes no row of the platform history for this change";

#[derive(sqlx::FromRow)]
struct Line {
    id: String,
    parent_id: Option<String>,
    norm_id: Option<String>,
    norm_work_key: Option<String>,
    link_group_id: Option<String>,
    link_role: Option<String>,
    metadata: Option<String>,
    allocated: bool,
}

/// `uuid.UUID` reads more spellings than the one it writes; those stay with Python.
fn norm_id(value: &str) -> Result<String, Stop> {
    let shaped = value.len() == 36
        && value.bytes().enumerate().all(|(at, byte)| match at {
            8 | 13 | 18 | 23 => byte == b'-',
            _ => byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte),
        });
    if shaped { Ok(value.to_owned()) } else { Err(ODD) }
}

fn key_of(value: Option<&str>) -> Option<String> {
    let key = value?.trim();
    (!key.is_empty()).then(|| key.chars().take(120).collect())
}

/// The norm a copy was priced from: the columns of the line, else what its metadata says.
fn norm(line: &Line, metadata: &Map<String, Value>) -> Result<(Option<String>, Option<String>), Stop> {
    let stated = key_of(metadata.get("work_key").and_then(Value::as_str));
    if let Some(id) = &line.norm_id {
        return Ok((Some(id.clone()), key_of(line.norm_work_key.as_deref()).or(stated)));
    }
    match metadata.get("norm_id").and_then(Value::as_str).filter(|text| !text.trim().is_empty()) {
        Some(text) => Ok((Some(norm_id(text)?), stated)),
        None => Ok((None, None)),
    }
}

/// Copy the header of `source`, called `name`, then everything under it. Answers the new id.
async fn bill(change: &mut Change, source: &str, name: &str, metadata: &Map<String, Value>) -> Result<String, Stop> {
    let name = format!("{name} (Copy)");
    if name.chars().count() > 255 {
        return Err(Stop::Forward("a name the database does not hold"));
    }
    let new = new_id();
    sqlx::query(
        "INSERT INTO oe_boq_boq (id, created_at, updated_at, project_id, name, description, status, is_locked, \
         base_date, tax_date, variation_request_id, metadata) \
         SELECT $1, t, t, project_id, $2, description, 'draft', false, base_date, tax_date, variation_request_id, \
         $3::text::json FROM oe_boq_boq, clock_timestamp() t WHERE id = $4",
    )
    .bind(&new)
    .bind(name)
    .bind(dumps(&Value::Object(metadata.clone())))
    .bind(source)
    .execute(change.db())
    .await?;
    let places = lines(change, source, &new).await?;
    links(change, source, &new, &places).await?;
    markups(change, source, &new, &places).await?;
    Ok(new)
}

/// Copy every line of `source` into `target`. Answers the new id of each old one.
async fn lines(change: &mut Change, source: &str, target: &str) -> Result<HashMap<String, String>, Stop> {
    let held: Vec<Line> = sqlx::query_as(
        "SELECT id, parent_id, norm_id, norm_work_key, link_group_id, link_role, metadata::text AS metadata, \
         cost_line_id IS NOT NULL OR EXISTS (SELECT 1 FROM oe_costmodel_position_allocation a \
         WHERE a.position_id = p.id) AS allocated \
         FROM oe_boq_position p WHERE boq_id = $1 ORDER BY sort_order, ordinal",
    )
    .bind(source)
    .fetch_all(change.db())
    .await?;
    if held.iter().any(|line| line.allocated) {
        return Err(Stop::Forward("cost vectors to copy"));
    }
    let mut places = HashMap::new();
    let mut groups: HashMap<String, String> = HashMap::new();
    let mut used: HashSet<String> = HashSet::new();
    let (mut old, mut ids, mut norms, mut keys, mut group, mut role, mut kept) =
        (Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new());
    for line in &held {
        let new = new_id();
        let mut metadata = match line.metadata.as_deref() {
            None | Some("null") => Map::new(),
            text => object(text)?,
        };
        let stored = metadata.get("branch_lineage").and_then(Value::as_str).map(str::trim);
        let mut lineage = stored.filter(|key| !key.is_empty()).unwrap_or(&line.id).to_owned();
        if !used.insert(lineage.clone()) {
            lineage.clone_from(&line.id);
            used.insert(lineage.clone());
        }
        metadata.insert("branch_lineage".to_owned(), Value::from(lineage));
        let (norm, key) = norm(line, &metadata)?;
        let peers = match (&line.link_role, &line.link_group_id) {
            (Some(role), Some(id)) if role == "peer" => Some(groups.entry(id.clone()).or_insert_with(new_id).clone()),
            _ => None,
        };
        places.insert(line.id.clone(), new.clone());
        old.push(line.id.clone());
        ids.push(new);
        norms.push(norm);
        keys.push(key);
        role.push(peers.as_ref().map(|_| "peer".to_owned()));
        group.push(peers);
        kept.push(dumps(&Value::Object(metadata)));
    }
    sqlx::query(
        "INSERT INTO oe_boq_position (id, created_at, updated_at, boq_id, ordinal, description, unit, quantity, \
         unit_rate, total, classification, source, confidence, cad_element_ids, cad_model_id, norm_id, \
         norm_work_key, image_document_id, validation_status, reference_code, link_group_id, link_role, metadata, \
         sort_order) \
         SELECT n.id, t, t, $1, p.ordinal, p.description, p.unit, p.quantity, p.unit_rate, p.total, \
         p.classification, p.source, p.confidence, p.cad_element_ids, p.cad_model_id, n.norm_id, n.norm_key, \
         p.image_document_id, 'pending', p.reference_code, n.link_group, n.link_role, n.metadata::json, \
         p.sort_order \
         FROM unnest($2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::text[], $8::text[]) \
         AS n(old, id, norm_id, norm_key, link_group, link_role, metadata) \
         JOIN oe_boq_position p ON p.id = n.old CROSS JOIN clock_timestamp() t",
    )
    .bind(target)
    .bind(&old)
    .bind(&ids)
    .bind(&norms)
    .bind(&keys)
    .bind(&group)
    .bind(&role)
    .bind(&kept)
    .execute(change.db())
    .await?;
    let (children, parents): (Vec<&str>, Vec<&str>) = held
        .iter()
        .filter_map(|line| Some((places.get(&line.id)?.as_str(), places.get(line.parent_id.as_ref()?)?.as_str())))
        .unzip();
    sqlx::query(
        "UPDATE oe_boq_position p SET parent_id = n.parent, updated_at = clock_timestamp() \
         FROM unnest($1::text[], $2::text[]) AS n(child, parent) WHERE p.id = n.child",
    )
    .bind(children)
    .bind(parents)
    .execute(change.db())
    .await?;
    Ok(places)
}

/// The links of the copied lines; those of a line that was not copied are dropped.
async fn links(change: &mut Change, source: &str, target: &str, places: &HashMap<String, String>) -> Result<(), Stop> {
    let held: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, position_id FROM oe_boq_quantity_link WHERE boq_id = $1 ORDER BY position_id, created_at",
    )
    .bind(source)
    .fetch_all(change.db())
    .await?;
    for (link, position) in held {
        let Some(place) = places.get(&position) else { continue };
        sqlx::query(
            "INSERT INTO oe_boq_quantity_link (id, created_at, updated_at, position_id, boq_id, model_id, \
             element_stable_ids, quantity_field, target_field, aggregation, projection_mode, formula, \
             element_source, variable_overrides, status, source_model_version, last_applied_quantity, \
             last_pulled_at, last_applied_at, created_by, applied_by, metadata) \
             SELECT $1, t, t, $2, $3, model_id, coalesce(element_stable_ids::text, '[]')::json, quantity_field, \
             coalesce(nullif(target_field, ''), 'quantity'), coalesce(nullif(aggregation, ''), 'sum'), \
             coalesce(nullif(projection_mode, ''), 'field'), formula, coalesce(nullif(element_source, ''), 'own'), \
             coalesce(variable_overrides::text, '{}')::json, coalesce(nullif(status, ''), 'active'), \
             source_model_version, last_applied_quantity, last_pulled_at, last_applied_at, created_by, applied_by, \
             coalesce(metadata::text, '{}')::json \
             FROM oe_boq_quantity_link, clock_timestamp() t WHERE id = $4",
        )
        .bind(new_id())
        .bind(place)
        .bind(target)
        .bind(link)
        .execute(change.db())
        .await?;
    }
    Ok(())
}

async fn markups(
    change: &mut Change,
    source: &str,
    target: &str,
    places: &HashMap<String, String>,
) -> Result<(), Stop> {
    let held: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT id, scope_position_id, overrides_id FROM oe_boq_markup WHERE boq_id = $1 \
         ORDER BY sort_order, created_at",
    )
    .bind(source)
    .fetch_all(change.db())
    .await?;
    let copies: HashMap<&str, String> = held.iter().map(|(id, _, _)| (id.as_str(), new_id())).collect();
    for (id, scope, _) in &held {
        sqlx::query(
            "INSERT INTO oe_boq_markup (id, created_at, updated_at, boq_id, name, markup_type, category, \
             percentage, fixed_amount, apply_to, sort_order, is_active, scope_position_id, metadata) \
             SELECT $1, t, t, $2, name, markup_type, category, percentage, fixed_amount, apply_to, sort_order, \
             is_active, $3, coalesce(metadata::text, '{}')::json \
             FROM oe_boq_markup, clock_timestamp() t WHERE id = $4",
        )
        .bind(&copies[id.as_str()])
        .bind(target)
        .bind(scope.as_ref().and_then(|scope| places.get(scope)))
        .bind(id)
        .execute(change.db())
        .await?;
    }
    for (id, _, overrides) in &held {
        let Some(overridden) = overrides.as_deref().and_then(|overridden| copies.get(overridden)) else { continue };
        sqlx::query("UPDATE oe_boq_markup SET overrides_id = $1, updated_at = clock_timestamp() WHERE id = $2")
            .bind(overridden)
            .bind(&copies[id.as_str()])
            .execute(change.db())
            .await?;
    }
    Ok(())
}

/// Name, project and metadata of the bill to copy, without its revision number.
async fn head(change: &mut Change, source: &str) -> Result<(String, String, Map<String, Value>), Stop> {
    let held: Option<(String, String, Option<String>)> =
        sqlx::query_as("SELECT name, project_id, metadata::text FROM oe_boq_boq WHERE id = $1")
            .bind(source)
            .fetch_optional(change.db())
            .await?;
    let (name, project, metadata) = held.ok_or(Stop::Forward("the bill is gone"))?;
    let metadata = match metadata.as_deref() {
        None | Some("null") => Map::new(),
        text => object(text)?.into_iter().filter(|(key, _)| key != "revision").collect(),
    };
    Ok((name, project, metadata))
}

fn duplicated(source: &str, new: &str, project: &str) -> Events {
    let data = json!({"source_boq_id": source, "new_boq_id": new, "project_id": project});
    Events::Send(vec![event("boq.boq.duplicated", new, data)])
}

pub(crate) async fn duplicate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let source = access::bill(&ctx, &user).await?;
    let (name, project, metadata) = head(&mut change, source).await?;
    let new = bill(&mut change, source, &name, &metadata).await?;
    started_by(&mut change, &new, &user).await?;
    let reply = bills::told(change.db(), &new).await?.created();
    let sent = duplicated(source, &new, &project);
    Ok(change.done(reply, History::Silent(UNRECORDED), sent))
}

/// `name` without a trailing `(R<n>)` or `(Copy)`, and `(R<number>)` in its place.
fn revision_name(name: &str, number: i64) -> String {
    let name = name.trim();
    let tagged = name.strip_suffix(')').and_then(|rest| rest.rsplit_once('(')).filter(|(_, tag)| {
        *tag == "Copy" || tag.strip_prefix('R').is_some_and(|n| !n.is_empty() && n.chars().all(char::is_numeric))
    });
    let base = tagged.map_or(name, |(base, _)| base).trim();
    if base.is_empty() { format!("(R{number})") } else { format!("{base} (R{number})") }
}

pub(crate) async fn revision(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let source = access::bill(&ctx, &user).await?;
    let root = reads::members(&ctx.pool, source).await?.first().map(|root| root.id.clone()).ok_or(ODD)?;
    // Two revisions raised at once are numbered one after the other.
    guard::locked(&mut change, &root).await?;
    let members = reads::members(&ctx.pool, source).await?;
    let mut highest = i64::try_from(members.len()).map_err(|_| ODD)?.saturating_sub(1).max(0);
    for member in members.iter().filter(|member| member.id != root) {
        highest = highest.max(member.number()?.unwrap_or(0));
    }
    let number = highest.checked_add(1).ok_or(ODD)?;
    let (name, project, mut metadata) = head(&mut change, source).await?;
    let new = bill(&mut change, source, &name, &metadata).await?;
    metadata.insert("revision".to_owned(), json!({"number": number, "root_id": root, "lines_linked": true}));
    let name = revision_name(&name, number);
    if name.chars().count() > 255 {
        return Err(Stop::Forward("a name the database does not hold"));
    }
    sqlx::query(
        "UPDATE oe_boq_boq SET name = $1, parent_estimate_id = $2, created_by = $3, metadata = $4::text::json, \
         updated_at = clock_timestamp() WHERE id = $5",
    )
    .bind(&name)
    .bind(source)
    .bind(&user.id)
    .bind(dumps(&Value::Object(metadata.clone())))
    .bind(&new)
    .execute(change.db())
    .await?;
    let entry = log::Entry {
        action: "revision_created",
        target_type: "boq",
        target_id: Some(new.clone()),
        description: format!("Created revision '{name}'"),
    };
    log::log_changes(&mut change, &user, &new, entry, &json!({"source_boq_id": source})).await?;
    let reply = bills::told_with(change.db(), &new, Some(metadata)).await?.created();
    let sent = duplicated(source, &new, &project);
    Ok(change.done(reply, History::Silent(UNRECORDED), sent))
}

#[cfg(test)]
mod tests {
    use super::revision_name;

    #[test]
    fn a_revision_replaces_the_tag_of_its_source() {
        for (name, expected) in [
            ("Tender", "Tender (R3)"),
            ("Tender (R2)", "Tender (R3)"),
            ("Tender (Copy) ", "Tender (R3)"),
            ("Tender (draft)", "Tender (draft) (R3)"),
            ("(R1)", "(R3)"),
        ] {
            assert_eq!(revision_name(name, 3), expected, "{name}");
        }
    }
}
