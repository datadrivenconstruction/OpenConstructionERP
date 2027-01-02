//! How the elements of the models and the lines of the bills cover one another.

use std::collections::{BTreeSet, HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    bill::{Line, Object},
    moment,
    stored::{Fraction, Id, Record, Stored, failed, plain},
    text::is_id,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{
    Listed,
    elements::{figure, model_project, money},
    may_open,
};

const ODD: Stop = Stop::Forward("a stored value of another shape");

#[derive(FromRow)]
struct LinkedRow {
    boq_position_id: Id,
    bim_element_id: Id,
    link_type: String,
    confidence: Option<String>,
    boq_id: Id,
    ordinal: Option<String>,
    description: Option<String>,
    quantity: Option<String>,
    unit: Option<String>,
    unit_rate: Option<String>,
    total: Option<String>,
}

#[derive(Serialize)]
struct Aggregate {
    boq_position_id: Id,
    boq_id: Id,
    boq_position_ordinal: Option<String>,
    boq_position_description: Option<String>,
    boq_position_quantity: Option<Fraction>,
    boq_position_unit: Option<String>,
    boq_position_unit_rate: Option<String>,
    boq_position_total: Option<String>,
    link_type: String,
    confidence: Option<String>,
    element_ids: Vec<Id>,
}

pub(crate) async fn boq_links(ctx: Ctx, user: Principal) -> Outcome {
    let model = ctx.id("model_id")?;
    model_project(&ctx, &user, model).await?;
    let rows: Vec<LinkedRow> = sqlx::query_as(
        "SELECT l.boq_position_id, l.bim_element_id, l.link_type, l.confidence, p.boq_id, p.ordinal, p.description, \
         p.quantity::text AS quantity, p.unit, p.unit_rate::text AS unit_rate, p.total::text AS total \
         FROM oe_bim_boq_link l JOIN oe_bim_element e ON e.id = l.bim_element_id \
         JOIN oe_boq_position p ON p.id = l.boq_position_id WHERE e.model_id = $1",
    )
    .bind(model)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut places: HashMap<(String, String, Option<String>), usize> = HashMap::new();
    let mut items: Vec<Aggregate> = Vec::new();
    for row in rows {
        let key = (row.boq_position_id.0.clone(), row.link_type.clone(), row.confidence.clone());
        let at = match places.get(&key) {
            Some(&at) => at,
            None => {
                places.insert(key, items.len());
                items.push(Aggregate {
                    boq_position_id: row.boq_position_id,
                    boq_id: row.boq_id,
                    boq_position_ordinal: row.ordinal,
                    boq_position_description: row.description,
                    boq_position_quantity: figure(row.quantity.as_deref())?,
                    boq_position_unit: row.unit,
                    boq_position_unit_rate: money(row.unit_rate.as_deref())?,
                    boq_position_total: money(row.total.as_deref())?,
                    link_type: row.link_type,
                    confidence: row.confidence,
                    element_ids: Vec::new(),
                });
                items.len() - 1
            }
        };
        items[at].element_ids.push(row.bim_element_id);
    }
    let total = i64::try_from(items.len()).map_err(|_| ODD)?;
    Reply::json(&Listed { items, total })
}

macro_rules! unlinked {
    () => {
        " FROM oe_bim_element e WHERE e.model_id = $1 AND NOT EXISTS \
         (SELECT 1 FROM oe_bim_boq_link l WHERE l.bim_element_id = e.id)"
    };
}

#[derive(Serialize)]
struct UnlinkedIds<'a> {
    model_id: &'a str,
    element_ids: Vec<String>,
}

pub(crate) async fn unlinked_elements(ctx: Ctx, user: Principal) -> Outcome {
    let model = ctx.id("model_id")?;
    model_project(&ctx, &user, model).await?;
    let element_ids: Vec<String> =
        sqlx::query_scalar(concat!("SELECT e.id::text", unlinked!(), " ORDER BY e.stable_id"))
            .bind(model)
            .fetch_all(&ctx.pool)
            .await?;
    Reply::json(&UnlinkedIds { model_id: model, element_ids })
}

#[derive(Serialize)]
struct OfType {
    element_type: String,
    count: i64,
}

#[derive(Serialize, FromRow)]
struct Loose {
    id: String,
    stable_id: String,
    name: String,
    element_type: String,
}

#[derive(Serialize)]
struct ModelCover {
    model_id: String,
    name: String,
    version: String,
    element_total: i64,
    unlinked_total: i64,
    unlinked_by_type: Vec<OfType>,
    unlinked_elements: Vec<Loose>,
}

#[derive(Serialize)]
struct Elements {
    total: i64,
    unlinked: i64,
    coverage_pct: f64,
    models: Vec<ModelCover>,
}

#[derive(Serialize)]
struct Bare {
    id: String,
    boq_id: String,
    ordinal: Option<String>,
    description: String,
    unit: Option<String>,
}

#[derive(Serialize)]
struct Positions {
    total: usize,
    unlinked: usize,
    coverage_pct: f64,
    items: Vec<Bare>,
}

#[derive(Serialize)]
struct Completeness<'a> {
    project_id: &'a str,
    elements: Elements,
    positions: Positions,
}

/// `_pct`: a share in percent with one decimal; an empty whole counts as complete.
#[allow(clippy::cast_precision_loss)]
fn percent(part: i64, whole: i64) -> Result<f64, Stop> {
    if whole == 0 {
        return Ok(100.0);
    }
    format!("{:.1}", 100.0 * part as f64 / whole as f64).parse().map_err(|_| ODD)
}

#[derive(FromRow)]
struct BillRow {
    id: String,
    boq_id: String,
    ordinal: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    quantity: Option<String>,
    unit_rate: Option<String>,
    linked: bool,
}

pub(crate) async fn completeness(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.id("project_id")?;
    let model = ask::id(&ctx, "model_id")?;
    let bill = ask::id(&ctx, "boq_id")?;
    let limit = ask::whole(&ctx, "limit", 1, 2000)?.unwrap_or(200);
    may_open(&ctx, &user, project).await?;
    let found: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id::text, name, version FROM oe_bim_model WHERE project_id = $1 AND ($2::text IS NULL OR id = $2) \
         ORDER BY name, version",
    )
    .bind(project)
    .bind(model)
    .fetch_all(&ctx.pool)
    .await?;
    if found.len() > 50 {
        return Err(Stop::Forward("too many models for one answer"));
    }
    let mut models = Vec::new();
    for (model_id, name, version) in found {
        let element_total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_bim_element WHERE model_id = $1")
            .bind(&model_id)
            .fetch_one(&ctx.pool)
            .await?;
        let by_type: Vec<(Option<String>, i64)> = sqlx::query_as(concat!(
            "SELECT e.element_type, count(e.id)",
            unlinked!(),
            " GROUP BY e.element_type ORDER BY count(e.id) DESC, e.element_type"
        ))
        .bind(&model_id)
        .fetch_all(&ctx.pool)
        .await?;
        let unlinked_elements: Vec<Loose> = sqlx::query_as(concat!(
            "SELECT e.id::text AS id, e.stable_id, COALESCE(e.name, '') AS name, ",
            "COALESCE(e.element_type, '') AS element_type",
            unlinked!(),
            " ORDER BY e.stable_id LIMIT $2"
        ))
        .bind(&model_id)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await?;
        let unlinked_total = by_type.iter().map(|(_, count)| count).sum();
        let unlinked_by_type =
            by_type.into_iter().map(|(kind, count)| OfType { element_type: kind.unwrap_or_default(), count }).collect();
        models.push(ModelCover {
            model_id,
            name,
            version,
            element_total,
            unlinked_total,
            unlinked_by_type,
            unlinked_elements,
        });
    }
    let rows: Vec<BillRow> = sqlx::query_as(
        "SELECT p.id::text AS id, p.boq_id::text AS boq_id, p.ordinal, p.description, p.unit, \
         p.quantity::text AS quantity, p.unit_rate::text AS unit_rate, EXISTS (SELECT 1 FROM oe_bim_boq_link l \
         WHERE l.boq_position_id = p.id AND ($3::text IS NULL OR EXISTS (SELECT 1 FROM oe_bim_element e \
         WHERE e.id = l.bim_element_id AND e.model_id = $3))) AS linked FROM oe_boq_position p \
         JOIN oe_boq_boq b ON b.id = p.boq_id WHERE b.project_id = $1 AND ($2::text IS NULL OR b.id = $2) \
         ORDER BY b.name, p.sort_order, p.ordinal",
    )
    .bind(project)
    .bind(bill)
    .bind(model)
    .fetch_all(&ctx.pool)
    .await?;
    let empty = Object::new();
    let mut measurable = 0;
    let mut missing = 0;
    let mut items = Vec::new();
    for row in rows {
        let line = Line {
            unit: row.unit.as_deref().unwrap_or(""),
            description: "",
            quantity: row.quantity.as_deref().unwrap_or(""),
            unit_rate: row.unit_rate.as_deref().unwrap_or(""),
            total: "",
            metadata: &empty,
        };
        if line.is_section()? {
            continue;
        }
        measurable += 1;
        if !row.linked {
            missing += 1;
            if items.len() < usize::try_from(limit).unwrap_or(usize::MAX) {
                items.push(Bare {
                    id: row.id,
                    boq_id: row.boq_id,
                    ordinal: row.ordinal,
                    description: row.description.unwrap_or_default(),
                    unit: row.unit,
                });
            }
        }
    }
    let total: i64 = models.iter().map(|m| m.element_total).sum();
    let unlinked: i64 = models.iter().map(|m| m.unlinked_total).sum();
    let count = |value: usize| i64::try_from(value).map_err(|_| ODD);
    Reply::json(&Completeness {
        project_id: project,
        elements: Elements { total, unlinked, coverage_pct: percent(total - unlinked, total)?, models },
        positions: Positions {
            total: measurable,
            unlinked: missing,
            coverage_pct: percent(count(measurable - missing)?, count(measurable)?)?,
            items,
        },
    })
}

/// An id Python would read although it is not in the usual spelling.
fn other_spelling(text: &str) -> bool {
    !is_id(text) && text.chars().filter(char::is_ascii_hexdigit).count() == 32 && text.len() <= 45
}

#[derive(Serialize, FromRow)]
struct Duplicate {
    model_id: Id,
    name: String,
    version: String,
    status: String,
    created_at: Option<String>,
}

#[derive(Serialize)]
struct Duplicates {
    items: Vec<Duplicate>,
}

pub(crate) async fn upload_duplicates(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let name = ask::required(ask::text(&ctx, "file_name", 1, 500)?)?;
    let size = ask::required(ask::whole(&ctx, "file_size", 0, i64::MAX)?)?;
    may_open(&ctx, &user, project).await?;
    let stored: Vec<Option<String>> = sqlx::query_scalar(
        "SELECT metadata::text FROM oe_documents_document WHERE project_id = $1 AND name = $2 \
         AND file_size = $3::bigint",
    )
    .bind(project)
    .bind(name)
    .bind(size)
    .fetch_all(&ctx.pool)
    .await?;
    let mut sources = Vec::new();
    for text in stored {
        let meta: Value = serde_json::from_str(text.as_deref().unwrap_or("null")).map_err(|_| ODD)?;
        if meta.is_null() {
            continue;
        }
        let meta = meta.as_object().ok_or(ODD)?;
        if meta.get("source_module").and_then(Value::as_str) != Some("bim_hub") {
            continue;
        }
        if let Some(source) = meta.get("source_id").and_then(Value::as_str) {
            if other_spelling(source) {
                return Err(Stop::Forward("an id in another spelling"));
            }
            if is_id(source) {
                sources.push(source.to_owned());
            }
        }
    }
    let items: Vec<Duplicate> = sqlx::query_as(concat!(
        "SELECT t.id AS model_id, t.name, t.version, t.status, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_bim_model t WHERE t.id = ANY($1) AND t.project_id = $2 ORDER BY t.created_at DESC"
    ))
    .bind(&sources)
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Duplicates { items })
}

#[derive(Serialize)]
struct OfferedBill {
    boq_id: Id,
    boq_name: String,
    rule_count: usize,
    position_count: usize,
}

#[derive(Serialize)]
struct Offer<'a> {
    model_id: &'a str,
    parent_model_id: Option<Id>,
    rule_count: usize,
    boqs: Vec<OfferedBill>,
}

#[derive(FromRow)]
struct Model {
    project_id: Id,
    parent_model_id: Option<Id>,
    status: Option<String>,
}

pub(crate) async fn rule_offer(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("model_id")?;
    model_project(&ctx, &user, id).await?;
    let model: Model = sqlx::query_as("SELECT project_id, parent_model_id, status FROM oe_bim_model WHERE id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut offer = Offer { model_id: id, parent_model_id: model.parent_model_id.clone(), rule_count: 0, boqs: vec![] };
    let status = model.status.unwrap_or_default().trim().to_lowercase();
    if !["ready", "complete", "completed", "done", "active"].contains(&status.as_str()) {
        return Reply::json(&offer);
    }
    let mut earlier: Vec<String> = Vec::new();
    let mut current = model.parent_model_id.map(|parent| parent.0);
    while let Some(at) = current.take() {
        if earlier.contains(&at) || at == id || earlier.len() >= 100 {
            break;
        }
        let row: Option<(String, Option<String>)> =
            sqlx::query_as("SELECT project_id::text, parent_model_id::text FROM oe_bim_model WHERE id = $1")
                .bind(&at)
                .fetch_optional(&ctx.pool)
                .await?;
        match row {
            Some((project, parent)) if project == model.project_id.0 => {
                earlier.push(at);
                current = parent;
            }
            _ => break,
        }
    }
    if earlier.is_empty() {
        return Reply::json(&offer);
    }
    let rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT DISTINCT l.rule_id::text, p.boq_id::text, l.boq_position_id::text FROM oe_bim_boq_link l \
         JOIN oe_bim_element e ON e.id = l.bim_element_id JOIN oe_boq_position p ON p.id = l.boq_position_id \
         JOIN oe_boq_boq b ON b.id = p.boq_id WHERE e.model_id = ANY($1) AND l.link_type = 'rule_based' \
         AND l.rule_id IS NOT NULL AND b.project_id = $2",
    )
    .bind(&earlier)
    .bind(&model.project_id.0)
    .fetch_all(&ctx.pool)
    .await?;
    if rows.iter().any(|(rule, ..)| other_spelling(rule)) {
        return Err(Stop::Forward("an id in another spelling"));
    }
    let named: Vec<&str> = rows.iter().map(|(rule, ..)| rule.as_str()).filter(|rule| is_id(rule)).collect();
    let active: HashSet<String> =
        sqlx::query_scalar("SELECT id::text FROM oe_bim_quantity_map WHERE id = ANY($1) AND is_active")
            .bind(&named)
            .fetch_all(&ctx.pool)
            .await?
            .into_iter()
            .collect();
    let mut per_bill: HashMap<&str, (BTreeSet<&str>, BTreeSet<&str>)> = HashMap::new();
    let mut counted: BTreeSet<&str> = BTreeSet::new();
    for (rule, bill, position) in &rows {
        if !active.contains(rule) {
            continue;
        }
        let (rules, positions) = per_bill.entry(bill).or_default();
        rules.insert(rule);
        positions.insert(position);
        counted.insert(rule);
    }
    if per_bill.is_empty() {
        return Reply::json(&offer);
    }
    let bills: Vec<&str> = per_bill.keys().copied().collect();
    let names: HashMap<String, Option<String>> =
        sqlx::query_as::<_, (String, Option<String>)>("SELECT id::text, name FROM oe_boq_boq WHERE id = ANY($1)")
            .bind(&bills)
            .fetch_all(&ctx.pool)
            .await?
            .into_iter()
            .collect();
    let mut boqs: Vec<OfferedBill> = per_bill
        .into_iter()
        .map(|(bill, (rules, positions))| OfferedBill {
            boq_id: Id(bill.to_owned()),
            boq_name: names.get(bill).cloned().flatten().unwrap_or_default(),
            rule_count: rules.len(),
            position_count: positions.len(),
        })
        .collect();
    boqs.sort_by_cached_key(|bill| (bill.boq_name.to_lowercase(), bill.boq_id.0.clone()));
    offer.rule_count = counted.len();
    offer.boqs = boqs;
    Reply::json(&offer)
}

#[derive(Serialize)]
struct Schema {
    distinct_types: BTreeSet<String>,
    property_keys: Record,
    property_keys_truncated: Record,
    available_quantities: [&'static str; 5],
    element_count: usize,
    member_element_ids: [Id; 0],
}

/// `str(value).strip()`; `None` for what is not held.
fn written(value: &Value) -> Result<Option<String>, Stop> {
    Ok(match value {
        Value::Null => None,
        Value::String(text) => Some(text.trim().to_owned()),
        Value::Bool(true) => Some("True".to_owned()),
        Value::Bool(false) => Some("False".to_owned()),
        Value::Number(number) if !number.is_f64() || number.as_f64().is_some_and(plain) => Some(number.to_string()),
        _ => return Err(ODD),
    })
}

pub(crate) async fn schema(ctx: Ctx, user: Principal) -> Outcome {
    const CAP: usize = 1000;
    let model = ctx.id("model_id")?;
    model_project(&ctx, &user, model).await?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_bim_element WHERE model_id = $1")
        .bind(model)
        .fetch_one(&ctx.pool)
        .await?;
    if count > 20_000 {
        return Err(Stop::Forward("a model too large to hold at once"));
    }
    let rows: Vec<(Option<String>, Option<Stored<Value>>)> = sqlx::query_as(
        "SELECT element_type, properties::text FROM oe_bim_element WHERE model_id = $1 ORDER BY created_at",
    )
    .bind(model)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut distinct_types = BTreeSet::new();
    let mut keys: Vec<String> = Vec::new();
    let mut values: HashMap<String, BTreeSet<String>> = HashMap::new();
    let element_count = rows.len();
    for (element_type, properties) in rows {
        if let Some(kind) = element_type.filter(|kind| !kind.is_empty()) {
            distinct_types.insert(kind);
        }
        let Some(Value::Object(properties)) = properties.map(|stored| stored.0) else { continue };
        for (key, value) in properties {
            let text = written(&value)?;
            if text.as_deref() == Some("") {
                continue;
            }
            let held = values.entry(key.clone()).or_insert_with(|| {
                keys.push(key);
                BTreeSet::new()
            });
            held.extend(text);
        }
    }
    let mut property_keys = Record::new();
    let mut truncated = Record::new();
    for key in keys {
        let held = values.remove(&key).unwrap_or_default();
        truncated.insert(key.clone(), Value::Bool(held.len() > CAP));
        property_keys.insert(key, held.into_iter().take(CAP).collect::<Vec<_>>().into());
    }
    Reply::json(&Schema {
        distinct_types,
        property_keys,
        property_keys_truncated: truncated,
        available_quantities: ["area_m2", "volume_m3", "length_m", "weight_kg", "count"],
        element_count,
        member_element_ids: [],
    })
}

#[derive(FromRow, Serialize)]
struct Difference {
    id: Id,
    old_model_id: Id,
    new_model_id: Id,
    diff_summary: Stored<Record>,
    diff_details: Option<Stored<Option<Record>>>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

pub(crate) async fn diff(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("diff_id")?;
    let found: Option<Difference> = sqlx::query_as(concat!(
        "SELECT t.id, t.old_model_id, t.new_model_id, t.diff_summary::text AS diff_summary, ",
        "t.diff_details::text AS diff_details, t.metadata::text AS metadata, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_bim_model_diff t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let found = found.ok_or(Stop::Forward("a refusal that Python words"))?;
    model_project(&ctx, &user, &found.new_model_id.0).await?;
    Reply::json(&found)
}
