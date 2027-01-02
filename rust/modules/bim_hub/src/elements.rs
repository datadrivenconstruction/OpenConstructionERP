//! The elements of a model, with what the platform knows about each of them.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Stop, Update, Written, ask,
    body::flag,
    json::dumps,
    moment,
    num::float_of,
    stored::{Fraction, Id, Record, Stored, failed, plain},
    text::is_id,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::may_open;

const REFUSED: Stop = Stop::Forward("a refusal that Python words");
const ODD: Stop = Stop::Forward("a stored value of another shape");

/// Parameters that only a family type of Revit has.
const TYPE_ONLY: [&str; 2] = ["export type to ifc", "export type to ifc as"];
/// What the skeleton listing keeps of the properties.
const SKELETON_KEYS: [&str; 16] = [
    "category",
    "[other] category",
    "revit_category",
    "family",
    "family_name",
    "type_name",
    "family_and_type",
    "family and type",
    "objecttype",
    "object_type",
    "predefinedtype",
    "material",
    "materials",
    "material_name",
    "structural material",
    "structural_material",
];

#[derive(FromRow)]
struct Row {
    id: Id,
    model_id: Id,
    stable_id: String,
    element_type: Option<String>,
    name: Option<String>,
    storey: Option<String>,
    discipline: Option<String>,
    properties: Stored<Record>,
    quantities: Stored<Record>,
    geometry_hash: Option<String>,
    bounding_box: Option<Stored<Option<Record>>>,
    mesh_ref: Option<String>,
    lod_variants: Option<Stored<Option<Record>>>,
    metadata: Stored<Record>,
    asset_info: Stored<Record>,
    is_tracked_asset: bool,
    created_at: String,
    updated_at: String,
}

macro_rules! elements {
    ($tail:expr) => {
        concat!(
            "SELECT t.id, t.model_id, t.stable_id, t.element_type, t.name, t.storey, t.discipline, ",
            "t.properties::text AS properties, t.quantities::text AS quantities, t.geometry_hash, ",
            "t.bounding_box::text AS bounding_box, t.mesh_ref, t.lod_variants::text AS lod_variants, ",
            "t.metadata::text AS metadata, t.asset_info::text AS asset_info, t.is_tracked_asset, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_bim_element t ",
            $tail
        )
    };
}

#[derive(Serialize)]
struct BoqBrief {
    id: Id,
    boq_position_id: Id,
    boq_position_ordinal: Option<String>,
    boq_position_description: Option<String>,
    boq_position_quantity: Option<Fraction>,
    boq_position_unit: Option<String>,
    boq_position_unit_rate: Option<String>,
    boq_position_total: Option<String>,
    link_type: String,
    confidence: Option<String>,
}

#[derive(Serialize, Clone, FromRow)]
struct DocumentBrief {
    id: Id,
    document_id: Id,
    document_name: Option<String>,
    document_category: Option<String>,
    link_type: String,
    confidence: Option<String>,
}

#[derive(Serialize, Clone)]
struct TaskBrief {
    id: Id,
    project_id: Id,
    title: String,
    status: String,
    task_type: String,
    due_date: Option<String>,
}

#[derive(Serialize, Clone)]
struct ActivityBrief {
    id: Id,
    name: String,
    start_date: Option<String>,
    end_date: Option<String>,
    status: String,
    percent_complete: Fraction,
}

#[derive(Serialize, Clone, FromRow)]
struct RequirementBrief {
    id: Id,
    requirement_set_id: Id,
    entity: String,
    attribute: String,
    constraint_type: String,
    constraint_value: String,
    unit: String,
    category: String,
    priority: String,
    status: String,
    phase: String,
    verification_method: String,
}

#[derive(Serialize, Clone)]
struct Finding {
    rule_id: String,
    severity: String,
    message: String,
}

#[derive(Serialize)]
struct Element {
    id: Id,
    model_id: Id,
    stable_id: String,
    element_type: Option<String>,
    name: Option<String>,
    storey: Option<String>,
    discipline: Option<String>,
    properties: Record,
    quantities: Record,
    geometry_hash: Option<String>,
    bounding_box: Option<Record>,
    mesh_ref: Option<String>,
    lod_variants: Option<Record>,
    metadata: Record,
    asset_info: Record,
    is_tracked_asset: bool,
    boq_links: Vec<BoqBrief>,
    linked_documents: Vec<DocumentBrief>,
    linked_tasks: Vec<TaskBrief>,
    linked_activities: Vec<ActivityBrief>,
    linked_requirements: Vec<RequirementBrief>,
    validation_results: Vec<Finding>,
    validation_status: &'static str,
    current_pct: Option<Fraction>,
    current_pct_date: Option<String>,
    is_type_definition: bool,
    created_at: String,
    updated_at: String,
}

fn empty_value(value: &Value) -> bool {
    value.is_null() || value.as_str() == Some("")
}

impl From<Row> for Element {
    fn from(row: Row) -> Self {
        let bounding_box = row.bounding_box.and_then(|stored| stored.0);
        let properties = row.properties.0;
        let placed = row.storey.as_deref().is_some_and(|storey| !storey.is_empty())
            || bounding_box.as_ref().is_some_and(|bounds| !bounds.is_empty());
        let is_type_definition = !placed
            && properties
                .iter()
                .any(|(key, value)| TYPE_ONLY.contains(&key.trim().to_lowercase().as_str()) && !empty_value(value));
        Self {
            id: row.id,
            model_id: row.model_id,
            stable_id: row.stable_id,
            element_type: row.element_type,
            name: row.name,
            storey: row.storey,
            discipline: row.discipline,
            properties,
            quantities: row.quantities.0,
            geometry_hash: row.geometry_hash,
            bounding_box,
            mesh_ref: row.mesh_ref,
            lod_variants: row.lod_variants.and_then(|stored| stored.0),
            metadata: row.metadata.0,
            asset_info: row.asset_info.0,
            is_tracked_asset: row.is_tracked_asset,
            boq_links: Vec::new(),
            linked_documents: Vec::new(),
            linked_tasks: Vec::new(),
            linked_activities: Vec::new(),
            linked_requirements: Vec::new(),
            validation_results: Vec::new(),
            validation_status: "unchecked",
            current_pct: None,
            current_pct_date: None,
            is_type_definition,
            created_at: row.created_at,
            updated_at: row.updated_at,
        }
    }
}

#[derive(Serialize)]
struct Page {
    items: Vec<Element>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[derive(FromRow)]
struct LinkRow {
    id: Id,
    boq_position_id: Id,
    bim_element_id: String,
    link_type: String,
    confidence: Option<String>,
}

async fn links(ctx: &Ctx, ids: &[&str]) -> Result<Vec<LinkRow>, Stop> {
    sqlx::query_as(
        "SELECT t.id, t.boq_position_id, t.bim_element_id, t.link_type, t.confidence FROM oe_bim_boq_link t \
         WHERE t.bim_element_id = ANY($1)",
    )
    .bind(ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

fn bare(link: LinkRow) -> BoqBrief {
    BoqBrief {
        id: link.id,
        boq_position_id: link.boq_position_id,
        boq_position_ordinal: None,
        boq_position_description: None,
        boq_position_quantity: None,
        boq_position_unit: None,
        boq_position_unit_rate: None,
        boq_position_total: None,
        link_type: link.link_type,
        confidence: link.confidence,
    }
}

/// An element as a query loads it: its links, and nothing of the positions they name.
async fn with_links(ctx: &Ctx, rows: Vec<Row>) -> Result<Vec<Element>, Stop> {
    let mut items: Vec<Element> = rows.into_iter().map(Element::from).collect();
    let ids: Vec<&str> = items.iter().map(|item| item.id.0.as_str()).collect();
    let found = links(ctx, &ids).await?;
    let places: HashMap<String, usize> = ids.iter().enumerate().map(|(at, id)| ((*id).to_owned(), at)).collect();
    for link in found {
        if let Some(&at) = places.get(&link.bim_element_id) {
            items[at].boq_links.push(bare(link));
        }
    }
    Ok(items)
}

/// `Decimal` written out, for a figure stored as text. Blank is nothing.
pub(crate) fn money(text: Option<&str>) -> Result<Option<String>, Stop> {
    let Some(text) = text.filter(|text| !text.trim().is_empty()) else { return Ok(None) };
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let unsigned = text.strip_prefix('-').unwrap_or(text);
    let (whole, fraction) = unsigned.split_once('.').map_or((unsigned, None), |(a, b)| (a, Some(b)));
    let plainly = digits(whole) && (whole.len() == 1 || !whole.starts_with('0')) && fraction.is_none_or(digits);
    if !plainly || text.len() > 25 {
        return Err(Stop::Forward("a figure Python writes in another form"));
    }
    Ok(Some(text.to_owned()))
}

/// `float(text)` of a quantity; a text that is no number is nothing.
pub(crate) fn figure(text: Option<&str>) -> Result<Option<Fraction>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else { return Ok(None) };
    match float_of(text)? {
        Some(number) if plain(number) => Ok(Some(Fraction(number))),
        Some(_) => Err(Stop::Forward("a fraction Python writes with an exponent")),
        None => Ok(None),
    }
}

#[derive(FromRow)]
struct Position {
    id: String,
    ordinal: Option<String>,
    description: Option<String>,
    quantity: Option<String>,
    unit: Option<String>,
    unit_rate: Option<String>,
    total: Option<String>,
}

/// The element ids a stored value names: the texts of a list. A task also reads the keys of an object,
/// every other record takes only a list.
fn named(stored: Option<&str>, keys: bool) -> Result<HashSet<String>, Stop> {
    let value: Value = serde_json::from_str(stored.unwrap_or("null")).map_err(|_| ODD)?;
    match value {
        Value::Null => Ok(HashSet::new()),
        Value::Array(items) => Ok(items.into_iter().filter_map(|item| item.as_str().map(str::to_owned)).collect()),
        Value::Object(items) if keys => Ok(items.into_iter().map(|(key, _)| key).collect()),
        _ if !keys => Ok(HashSet::new()),
        _ => Err(ODD),
    }
}

#[derive(FromRow)]
struct TaskRow {
    id: Id,
    project_id: Id,
    title: String,
    status: String,
    task_type: String,
    due_date: Option<String>,
    elements: Option<String>,
}

#[derive(FromRow)]
struct ActivityRow {
    id: Id,
    name: String,
    start_date: Option<String>,
    end_date: Option<String>,
    status: String,
    progress_pct: Option<String>,
    elements: Option<String>,
}

#[derive(FromRow)]
struct RequirementRow {
    #[sqlx(flatten)]
    brief: RequirementBrief,
    elements: Option<String>,
}

/// Everything the platform knows about the elements of one page of a model.
async fn enrich(ctx: &Ctx, project: &str, model: &str, items: &mut [Element]) -> Result<(), Stop> {
    let ids: Vec<String> = items.iter().map(|item| item.id.0.clone()).collect();
    let borrowed: Vec<&str> = ids.iter().map(String::as_str).collect();
    let places: HashMap<&str, usize> = borrowed.iter().enumerate().map(|(at, id)| (*id, at)).collect();
    let found = links(ctx, &borrowed).await?;
    let positions: Vec<&str> = found.iter().map(|link| link.boq_position_id.0.as_str()).collect();
    let held: Vec<Position> = sqlx::query_as(
        "SELECT id::text AS id, ordinal, description, quantity::text AS quantity, unit, \
         unit_rate::text AS unit_rate, total::text AS total FROM oe_boq_position WHERE id = ANY($1)",
    )
    .bind(&positions)
    .fetch_all(&ctx.pool)
    .await?;
    let progress: Vec<(String, f64, Option<String>)> = if positions.is_empty() {
        Vec::new()
    } else {
        sqlx::query_as(
            "SELECT boq_position_id::text, percent_complete::float8, CASE WHEN recorded_at IS NOT NULL THEN \
             replace(to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
             '.000000+', '+') END FROM (SELECT boq_position_id, percent_complete, recorded_at, row_number() OVER \
             (PARTITION BY boq_position_id ORDER BY seq DESC, recorded_at DESC, created_at DESC, id DESC) AS rn \
             FROM oe_progress_entry WHERE project_id = $1 AND boq_position_id = ANY($2)) r WHERE rn = 1",
        )
        .bind(project)
        .bind(&positions)
        .fetch_all(&ctx.pool)
        .await?
    };
    let held: HashMap<&str, &Position> = held.iter().map(|position| (position.id.as_str(), position)).collect();
    let progress: HashMap<&str, (f64, Option<&str>)> =
        progress.iter().map(|(id, share, at)| (id.as_str(), (*share, at.as_deref()))).collect();
    for link in &found {
        let Some(&at) = places.get(link.bim_element_id.as_str()) else { continue };
        let position = held.get(link.boq_position_id.0.as_str()).copied();
        let item = &mut items[at];
        if let Some(&(share, recorded)) = progress.get(link.boq_position_id.0.as_str()) {
            if !plain(share) {
                return Err(ODD);
            }
            if item.current_pct.is_none_or(|best| share > best.0) {
                item.current_pct = Some(Fraction(share));
                item.current_pct_date = recorded.map(str::to_owned);
            }
        }
        item.boq_links.push(BoqBrief {
            id: link.id.clone(),
            boq_position_id: link.boq_position_id.clone(),
            boq_position_ordinal: position.and_then(|p| p.ordinal.clone()),
            boq_position_description: position.and_then(|p| p.description.clone()),
            boq_position_quantity: figure(position.and_then(|p| p.quantity.as_deref()))?,
            boq_position_unit: position.and_then(|p| p.unit.clone()),
            boq_position_unit_rate: money(position.and_then(|p| p.unit_rate.as_deref()))?,
            boq_position_total: money(position.and_then(|p| p.total.as_deref()))?,
            link_type: link.link_type.clone(),
            confidence: link.confidence.clone(),
        });
    }
    documents(ctx, &borrowed, &places, items).await?;
    work(ctx, project, &places, items).await?;
    findings(ctx, model, &places, items).await
}

async fn documents(ctx: &Ctx, ids: &[&str], places: &HashMap<&str, usize>, items: &mut [Element]) -> Result<(), Stop> {
    #[derive(FromRow)]
    struct Linked {
        element: String,
        #[sqlx(flatten)]
        brief: DocumentBrief,
    }
    let rows: Vec<Linked> = sqlx::query_as(
        "SELECT l.bim_element_id::text AS element, l.id, l.document_id, d.name AS document_name, \
         d.category AS document_category, l.link_type, l.confidence FROM oe_documents_bim_link l \
         JOIN oe_documents_document d ON d.id = l.document_id WHERE l.bim_element_id = ANY($1) \
         ORDER BY l.created_at DESC",
    )
    .bind(ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for row in rows {
        if let Some(&at) = places.get(row.element.as_str()) {
            items[at].linked_documents.push(row.brief);
        }
    }
    Ok(())
}

/// Give every element of the page that a record names a copy of its brief.
fn hand_out<T: Clone>(
    names: &HashSet<String>,
    places: &HashMap<&str, usize>,
    brief: &T,
    mut give: impl FnMut(usize, T),
) {
    for name in names {
        if let Some(&at) = places.get(name.as_str()) {
            give(at, brief.clone());
        }
    }
}

/// The tasks, schedule activities and requirements of the project that name an element.
async fn work(ctx: &Ctx, project: &str, places: &HashMap<&str, usize>, items: &mut [Element]) -> Result<(), Stop> {
    let tasks: Vec<TaskRow> = sqlx::query_as(
        "SELECT t.id, t.project_id, t.title, t.status, t.task_type, t.due_date, t.bim_element_ids::text AS elements \
         FROM oe_tasks_task t WHERE t.project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for row in tasks {
        let names = named(row.elements.as_deref(), true)?;
        let brief = TaskBrief {
            id: row.id,
            project_id: row.project_id,
            title: row.title,
            status: row.status,
            task_type: row.task_type,
            due_date: row.due_date,
        };
        hand_out(&names, places, &brief, |at, brief| items[at].linked_tasks.push(brief));
    }
    let activities: Vec<ActivityRow> = sqlx::query_as(
        "SELECT a.id, a.name, a.start_date, a.end_date, a.status, a.progress_pct, a.bim_element_ids::text AS elements \
         FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON a.schedule_id = s.id \
         WHERE s.project_id = $1 AND a.bim_element_ids IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for row in activities {
        let names = named(row.elements.as_deref(), false)?;
        let share = figure(row.progress_pct.as_deref())?.unwrap_or(Fraction(0.0));
        let brief = ActivityBrief {
            id: row.id,
            name: row.name,
            start_date: row.start_date,
            end_date: row.end_date,
            status: row.status,
            percent_complete: share,
        };
        hand_out(&names, places, &brief, |at, brief| items[at].linked_activities.push(brief));
    }
    let requirements: Vec<RequirementRow> = sqlx::query_as(
        "SELECT r.id, r.requirement_set_id, r.entity, r.attribute, \
         COALESCE(NULLIF(r.constraint_type, ''), 'equals') AS constraint_type, r.constraint_value, \
         COALESCE(r.unit, '') AS unit, COALESCE(NULLIF(r.category, ''), 'general') AS category, \
         COALESCE(NULLIF(r.priority, ''), 'must') AS priority, COALESCE(NULLIF(r.status, ''), 'open') AS status, \
         COALESCE(r.phase, '') AS phase, COALESCE(r.verification_method, '') AS verification_method, \
         (r.metadata::jsonb -> 'bim_element_ids')::text AS elements FROM oe_requirements_item r \
         JOIN oe_requirements_set s ON r.requirement_set_id = s.id WHERE s.project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for row in requirements {
        let names = named(row.elements.as_deref(), false)?;
        let brief = row.brief;
        let required = [&brief.entity, &brief.attribute, &brief.constraint_value];
        if !names.is_empty() && required.iter().any(|text| text.is_empty()) {
            return Err(ODD);
        }
        hand_out(&names, places, &brief, |at, brief| items[at].linked_requirements.push(brief));
    }
    Ok(())
}

/// The findings of the latest validation report of the model.
async fn findings(ctx: &Ctx, model: &str, places: &HashMap<&str, usize>, items: &mut [Element]) -> Result<(), Stop> {
    let report: Option<Option<String>> = sqlx::query_scalar(
        "SELECT results::text FROM oe_validation_report WHERE target_type = 'bim_model' AND target_id = $1 \
         ORDER BY created_at DESC LIMIT 1",
    )
    .bind(model)
    .fetch_optional(&ctx.pool)
    .await?;
    let Some(results) = report else { return Ok(()) };
    let results: Value = serde_json::from_str(results.as_deref().unwrap_or("null")).map_err(|_| ODD)?;
    let entries = match results {
        Value::Null => Vec::new(),
        Value::Array(entries) => entries,
        _ => return Err(ODD),
    };
    let text = |value: Option<&Value>| match value {
        None => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(ODD),
    };
    for entry in &entries {
        let Some(at) = entry.get("element_id").and_then(Value::as_str).and_then(|id| places.get(id)) else {
            continue;
        };
        let known = |severity: &&str| matches!(*severity, "error" | "warning" | "info");
        let severity = entry.get("severity").and_then(Value::as_str).filter(known).unwrap_or("info");
        items[*at].validation_results.push(Finding {
            rule_id: text(entry.get("rule_id"))?,
            severity: severity.to_owned(),
            message: text(entry.get("message"))?,
        });
    }
    for item in items {
        let worst = |severity: &str| item.validation_results.iter().any(|f| f.severity == severity);
        item.validation_status = if worst("error") {
            "error"
        } else if worst("warning") {
            "warning"
        } else {
            "pass"
        };
    }
    Ok(())
}

/// The project of a model the caller may open.
pub(crate) async fn model_project(ctx: &Ctx, user: &Principal, model: &str) -> Result<String, Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id::text FROM oe_bim_model WHERE id = $1")
        .bind(model)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or(REFUSED)?;
    may_open(ctx, user, &project).await?;
    Ok(project)
}

async fn element(ctx: &Ctx, user: &Principal) -> Result<(Row, String), Stop> {
    let id = ctx.id("element_id")?;
    let row: Option<Row> =
        sqlx::query_as(elements!("WHERE t.id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(REFUSED)?;
    let project = model_project(ctx, user, &row.model_id.0).await?;
    Ok((row, project))
}

pub(crate) async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let (row, _) = element(&ctx, &user).await?;
    let mut items = with_links(&ctx, vec![row]).await?;
    Reply::json(&items.pop().ok_or(REFUSED)?)
}

pub(crate) async fn context(ctx: Ctx, user: Principal) -> Outcome {
    let (row, project) = element(&ctx, &user).await?;
    let model = row.model_id.0.clone();
    let mut items = [Element::from(row)];
    enrich(&ctx, &project, &model, &mut items).await?;
    let [item] = items;
    Reply::json(&item)
}

macro_rules! filtered {
    () => {
        "WHERE t.model_id = $1 AND ($2::text IS NULL OR t.element_type = $2) \
         AND ($3::text IS NULL OR t.storey = $3) AND ($4::text IS NULL OR t.discipline = $4) \
         AND ($5::text[] IS NULL OR t.id = ANY($5)) "
    };
}

/// The members a saved group holds.
async fn members(ctx: &Ctx, group: &str) -> Result<Vec<String>, Stop> {
    let stored: Option<Option<String>> =
        sqlx::query_scalar("SELECT element_ids::text FROM oe_bim_element_group WHERE id = $1")
            .bind(group)
            .fetch_optional(&ctx.pool)
            .await?;
    let stored = stored.ok_or(REFUSED)?;
    match serde_json::from_str::<Value>(stored.as_deref().unwrap_or("null")).map_err(|_| ODD)? {
        Value::Null => Ok(Vec::new()),
        Value::Array(items) => {
            items.into_iter().map(|item| item.as_str().filter(|id| is_id(id)).map(str::to_owned).ok_or(ODD)).collect()
        }
        _ => Err(ODD),
    }
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let model = ctx.id("model_id")?;
    let element_type = ask::text(&ctx, "element_type", 0, usize::MAX)?;
    let storey = ask::text(&ctx, "storey", 0, usize::MAX)?;
    let discipline = ask::text(&ctx, "discipline", 0, usize::MAX)?;
    let group = ask::id(&ctx, "group_id")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200_000)?.unwrap_or(2000);
    let skeleton = ask::flag(&ctx, "skeleton")?.unwrap_or(false);
    let every_property = ask::flag(&ctx, "include_properties")?.unwrap_or(false);
    let project = model_project(&ctx, &user, model).await?;
    let limit = limit.min(if skeleton { 50_000 } else { 2000 });
    let only = match group.filter(|_| !skeleton) {
        Some(group) => Some(members(&ctx, group).await?),
        None => None,
    };
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*) FROM oe_bim_element t ", filtered!()))
        .bind(model)
        .bind(element_type)
        .bind(storey)
        .bind(discipline)
        .bind(only.as_deref())
        .fetch_one(&ctx.pool)
        .await?;
    // A skeleton of a large model is Python's: this crate would hold all of it at once.
    if limit.min(total) > 5000 {
        return Err(Stop::Forward("a page too long to hold"));
    }
    let rows: Vec<Row> = sqlx::query_as(elements!(concat!(filtered!(), "ORDER BY t.created_at OFFSET $6 LIMIT $7")))
        .bind(model)
        .bind(element_type)
        .bind(storey)
        .bind(discipline)
        .bind(only.as_deref())
        .bind(offset)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items: Vec<Element> = rows.into_iter().map(Element::from).collect();
    if skeleton {
        for item in &mut items {
            if !every_property {
                item.properties
                    .retain(|key, value| SKELETON_KEYS.contains(&key.to_lowercase().as_str()) && !empty_value(value));
            }
            item.metadata = Record::new();
        }
    } else {
        enrich(&ctx, &project, model, &mut items).await?;
    }
    Reply::json(&Page { items, total, offset, limit })
}

/// The fields of asset details that a request declares, with the longest text each takes.
const ASSET_FIELDS: [(&str, usize); 9] = [
    ("manufacturer", 255),
    ("model", 255),
    ("serial_number", 255),
    ("warranty_until", 20),
    ("commissioned_at", 20),
    ("operational_status", 50),
    ("parent_system", 255),
    ("asset_tag", 100),
    ("notes", 2000),
];

/// The asset details as Python dumps the request: every declared field, then the others.
pub(crate) struct Asset {
    info: Vec<(String, Value)>,
    tracked: Option<bool>,
}

impl Input for Asset {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const SHAPE: Stop = Stop::Forward("asset details in another shape");
        let sent = fields.get("asset_info", |value| value.as_object().cloned())?.required()?;
        let tracked = fields.get("is_tracked_asset", flag)?.optional();
        let mut info = Vec::new();
        for (name, longest) in ASSET_FIELDS {
            let value = match sent.get(name) {
                None | Some(Value::Null) => Value::Null,
                Some(Value::String(text)) if text.chars().count() <= longest && text.trim() == text => {
                    Value::String(text.clone())
                }
                Some(_) => return Err(SHAPE),
            };
            info.push((name.to_owned(), value));
        }
        for (name, value) in &sent {
            if ASSET_FIELDS.iter().any(|(declared, _)| declared == name) {
                continue;
            }
            if value.as_str().is_some_and(|text| text.trim() != text) || value.is_number() {
                return Err(SHAPE);
            }
            info.push((name.clone(), value.clone()));
        }
        Ok(Self { info, tracked })
    }
}

pub(crate) async fn asset_info(ctx: Ctx, user: Principal, new: Asset, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("element_id")?;
    let model: Option<String> =
        sqlx::query_scalar("SELECT model_id::text FROM oe_bim_element WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    model_project(&ctx, &user, &model.ok_or(REFUSED)?).await?;
    let (stored, tracked): (Option<String>, bool) =
        sqlx::query_as("SELECT asset_info::text, is_tracked_asset FROM oe_bim_element WHERE id = $1")
            .bind(id)
            .fetch_one(change.db())
            .await?;
    let old = match serde_json::from_str::<Value>(stored.as_deref().unwrap_or("null")).map_err(|_| ODD)? {
        Value::Null => Record::new(),
        Value::Object(old) => old,
        _ => return Err(ODD),
    };
    let mut merged = old.clone();
    for (name, value) in new.info {
        if empty_value(&value) {
            merged.retain(|key, _| *key != name);
        } else {
            merged.insert(name, value);
        }
    }
    let mut update = Update::new("oe_bim_element");
    let flagged = new.tracked.unwrap_or(tracked || !merged.is_empty());
    update.set("is_tracked_asset", &tracked, flagged);
    if merged != old {
        update.put("asset_info", dumps(&Value::Object(merged)), "::text::json");
    }
    update.run(id, change.db()).await?;
    let row: Row =
        sqlx::query_as(elements!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let mut items = with_links(&ctx, vec![row]).await?;
    let reply = Reply::json(&items.pop().ok_or(REFUSED)?)?;
    Ok(change.done(
        reply,
        History::Silent("Python logs no activity for this change"),
        Events::Silent("and publishes no event"),
    ))
}

/// The body of a lookup by ids: a list of texts, or nothing.
pub(crate) struct Wanted(Value);

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("element_ids", |value| Some(value.clone()))?.optional().unwrap_or_default()))
    }
}

/// A lookup that arrives as `POST` and writes nothing.
pub(crate) fn read_only(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("this only reads"), Events::Silent("this only reads"))
}

pub(crate) async fn by_ids(ctx: Ctx, user: Principal, wanted: Wanted, change: Change) -> Result<Written, Stop> {
    let model = ctx.id("model_id")?;
    model_project(&ctx, &user, model).await?;
    let sent = match wanted.0 {
        Value::Null => Vec::new(),
        Value::Array(sent) => sent,
        _ => return Err(Stop::Forward("ids in another shape")),
    };
    let items = if sent.is_empty() || sent.len() > 100 {
        Vec::new()
    } else {
        let names: Vec<&str> = sent.iter().map(Value::as_str).collect::<Option<_>>().ok_or(ODD)?;
        // Python reads an id in more spellings than the usual one.
        let spelled = |name: &&str| {
            !is_id(name) && name.chars().filter(char::is_ascii_hexdigit).count() == 32 && name.len() <= 45
        };
        if names.iter().any(spelled) {
            return Err(Stop::Forward("an id in another spelling"));
        }
        let ids: Vec<&str> = names.iter().copied().filter(|name| is_id(name)).collect();
        let rows: Vec<Row> =
            sqlx::query_as(elements!("WHERE t.model_id = $1 AND (t.id = ANY($2) OR t.stable_id = ANY($3))"))
                .bind(model)
                .bind(&ids)
                .bind(&names)
                .fetch_all(&ctx.pool)
                .await
                .map_err(failed)?;
        with_links(&ctx, rows).await?
    };
    let count = i64::try_from(items.len()).map_err(|_| ODD)?;
    let reply = Reply::json(&Page { items, total: count, offset: 0, limit: count })?;
    Ok(read_only(change, reply))
}
