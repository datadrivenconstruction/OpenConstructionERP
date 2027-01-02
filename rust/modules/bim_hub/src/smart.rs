//! Smart views: the fields a model can be filtered by, and what a rule tree matches (`smart_views.py`).

use std::collections::{BTreeMap, BTreeSet};

use oe_core::{
    Change, Ctx, Fields, Input, Outcome, Principal, Reply, Stop, Written, ask, body,
    json::truthy,
    num::{float_of, sure},
    stored::{Record, Stored, alike, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::elements::{model_project, read_only};
use crate::may_open;

const REFUSED: Stop = Stop::Forward("a refusal that Python words");
const ODD: Stop = Stop::Forward("a value whose text only Python knows");

const ELEMENTS: usize = 50_000;
const MAX_DEPTH: usize = 6;
const MAX_LEAVES: usize = 200;
const SAMPLE: usize = 25;

const GEOMETRY: [(&str, &[&str]); 7] = [
    ("area_m2", &["area_m2", "Area", "area", "Gross Area", "Surface Area"]),
    ("volume_m3", &["volume_m3", "Volume", "volume", "Gross Volume"]),
    ("length_m", &["length_m", "Length", "length"]),
    ("height_m", &["height_m", "Height", "height"]),
    ("thickness_m", &["thickness_m", "Thickness", "thickness", "Width", "width"]),
    ("weight_kg", &["weight_kg", "Weight", "weight", "Mass", "mass"]),
    ("count", &["count", "Count"]),
];

#[derive(FromRow)]
struct Element {
    id: String,
    name: Option<String>,
    element_type: Option<String>,
    storey: Option<String>,
    discipline: Option<String>,
    properties: Stored<Record>,
    quantities: Stored<Record>,
}

macro_rules! elements {
    ($tail:literal) => {
        concat!(
            "SELECT t.id::text AS id, t.name, t.element_type, t.storey, t.discipline, ",
            "t.properties::text AS properties, t.quantities::text AS quantities FROM oe_bim_element t ",
            $tail
        )
    };
}

/// `str(value)`, with `None` as the empty text.
fn py_str(value: &Value) -> Result<String, Stop> {
    match value {
        Value::Null => Ok(String::new()),
        Value::String(text) => Ok(text.clone()),
        Value::Bool(flag) => Ok(if *flag { "True" } else { "False" }.to_owned()),
        Value::Number(number) => match number.as_f64().filter(|_| number.is_f64()) {
            Some(value) => serde_json::to_string(&sure(value)?).map_err(|_| ODD),
            None => Ok(number.to_string()),
        },
        Value::Array(_) | Value::Object(_) => Err(ODD),
    }
}

fn to_float(value: &Value) -> Result<Option<f64>, Stop> {
    match value {
        Value::Bool(flag) => Ok(Some(f64::from(u8::from(*flag)))),
        Value::Number(number) => Ok(number.as_f64()),
        Value::String(text) if !text.is_empty() => float_of(text),
        _ => Ok(None),
    }
}

fn source_format(format: Option<&str>) -> String {
    let Some(format) = format.filter(|format| !format.is_empty()) else { return "other".to_owned() };
    let lower = format.to_lowercase();
    let known = [("rvt", "RVT"), ("revit", "RVT"), ("ifc", "IFC"), ("dwg", "DWG"), ("dgn", "DGN"), ("pdf", "PDF")];
    let found = known.iter().find(|(part, _)| lower.contains(part));
    found.map_or_else(|| lower.to_uppercase(), |(_, name)| (*name).to_owned())
}

#[derive(Default)]
struct Bucket {
    group: usize,
    values: BTreeSet<String>,
    numeric: usize,
    total: usize,
}

const GROUPS: [&str; 4] = ["identity", "geometry", "quantities", "properties"];
const IDENTITY: usize = 0;
const GEOMETRIC: usize = 1;
const QUANTITIES: usize = 2;
const PROPERTIES: usize = 3;

#[derive(Default)]
struct Catalog(BTreeMap<String, Bucket>);

impl Catalog {
    fn record(&mut self, field: String, group: usize, value: &Value) -> Result<(), Stop> {
        let bucket = self.0.entry(field).or_insert_with(|| Bucket { group, ..Bucket::default() });
        bucket.total += 1;
        if value.is_null() || value.as_str() == Some("") {
            return Ok(());
        }
        bucket.values.insert(py_str(value)?);
        // Beyond this Python keeps the values it happens to meet first.
        if bucket.values.len() > SAMPLE * 8 {
            return Err(Stop::Forward("more distinct values than Python samples"));
        }
        if to_float(value)?.is_some() {
            bucket.numeric += 1;
        }
        Ok(())
    }

    fn element(&mut self, element: &Element) -> Result<(), Stop> {
        let identity = [
            ("name", &element.name),
            ("element_type", &element.element_type),
            ("discipline", &element.discipline),
            ("storey", &element.storey),
        ];
        for (field, value) in identity {
            self.record(field.to_owned(), IDENTITY, &json!(value))?;
        }
        let properties = &element.properties.0;
        if let Some(Value::Object(classification)) = properties.get("classification") {
            for (key, value) in classification {
                self.record(format!("identity.{key}"), IDENTITY, value)?;
            }
        }
        for (key, value) in properties.iter().filter(|(key, _)| *key != "classification") {
            let field = format!("properties.{key}");
            if value.is_object() || value.is_array() {
                self.record(field, PROPERTIES, &json!("<complex>"))?;
            } else {
                self.record(field, PROPERTIES, value)?;
            }
        }
        let quantities = &element.quantities.0;
        for (canonical, aliases) in GEOMETRY {
            let found = aliases.iter().find_map(|alias| quantities.get(*alias).filter(|value| !value.is_null()));
            if let Some(value) = found {
                self.record(format!("geometry.{canonical}"), GEOMETRIC, value)?;
            }
        }
        for (key, value) in quantities.iter().filter(|(_, value)| !value.is_object() && !value.is_array()) {
            self.record(format!("quantities.{key}"), QUANTITIES, value)?;
        }
        Ok(())
    }

    fn entries(self, source: &str, labels: Option<&Record>) -> Result<Vec<Entry>, Stop> {
        let mut entries = Vec::new();
        for (field, bucket) in self.0.into_iter().filter(|(_, bucket)| !bucket.values.is_empty()) {
            let distinct = bucket.values.len();
            let data_type = if bucket.numeric * 10 >= bucket.total.max(1) * 7 {
                "number"
            } else if distinct <= 20 {
                "enum"
            } else {
                "string"
            };
            let leaf = field.rsplit('.').next().unwrap_or_default();
            let label = match labels.and_then(|labels| labels.get(leaf)) {
                Some(Value::String(label)) if !label.is_empty() => label.clone(),
                Some(other) if truthy(other) => return Err(ODD),
                _ => leaf.replace('_', " "),
            };
            entries.push((
                bucket.group,
                Entry {
                    label,
                    field,
                    group: GROUPS[bucket.group],
                    data_type,
                    source_formats: if source == "other" { Vec::new() } else { vec![source.to_owned()] },
                    sample_values: bucket.values.into_iter().take(SAMPLE).collect(),
                    distinct_count: distinct,
                    truncated: distinct > SAMPLE,
                },
            ));
        }
        // The map is by field already, and the sort keeps that order within a group.
        entries.sort_by_key(|(group, _)| *group);
        Ok(entries.into_iter().map(|(_, entry)| entry).collect())
    }
}

#[derive(Serialize)]
struct Entry {
    field: String,
    label: String,
    group: &'static str,
    data_type: &'static str,
    source_formats: Vec<String>,
    sample_values: Vec<String>,
    distinct_count: usize,
    truncated: bool,
}

#[derive(Serialize)]
struct Properties<'a> {
    model_id: &'a str,
    source_format: String,
    element_count: usize,
    entries: Vec<Entry>,
}

pub(crate) async fn properties(ctx: Ctx, user: Principal) -> Outcome {
    let model = ask::required(ask::id(&ctx, "model_id")?)?;
    model_project(&ctx, &user, model).await?;
    let (format, metadata): (Option<String>, Option<String>) =
        sqlx::query_as("SELECT model_format, metadata::text FROM oe_bim_model WHERE id = $1")
            .bind(model)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?
            .ok_or(REFUSED)?;
    let metadata: Value = serde_json::from_str(metadata.as_deref().unwrap_or("null")).map_err(|_| ODD)?;
    let labels = match &metadata {
        Value::Object(metadata) => match metadata.get("column_labels") {
            Some(Value::Object(labels)) => Some(labels),
            Some(other) if truthy(other) => return Err(ODD),
            _ => None,
        },
        other if truthy(other) => return Err(ODD),
        _ => None,
    };
    let rows: Vec<Element> = sqlx::query_as(elements!("WHERE t.model_id = $1 ORDER BY t.created_at LIMIT 50001"))
        .bind(model)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    // Which of them Python reads beyond the cap is up to the database.
    if rows.len() > ELEMENTS {
        return Err(Stop::Forward("more elements than Python reads"));
    }
    let mut catalog = Catalog::default();
    for row in &rows {
        catalog.element(row)?;
    }
    let source = source_format(format.as_deref());
    let entries = catalog.entries(&source, labels)?;
    Reply::json(&Properties { model_id: model, source_format: source, element_count: rows.len(), entries })
}

fn top_level(field: &str) -> bool {
    ["id", "name", "element_type", "discipline", "storey", "category"].contains(&field)
}

fn allowed(field: &str) -> bool {
    top_level(field)
        || ["properties.", "quantities.", "geometry.", "identity."]
            .iter()
            .any(|prefix| field.strip_prefix(prefix).is_some_and(|rest| !rest.is_empty()))
}

fn group_of(node: &Record) -> Option<bool> {
    match node.get("op").and_then(Value::as_str) {
        Some("AND") => Some(true),
        Some("OR") => Some(false),
        _ => None,
    }
}

/// `_validate_leaf`. A regular expression is left to Python, whose dialect it is.
fn leaf_is_valid(node: &Record) -> Result<(), Stop> {
    let field = node.get("field").and_then(Value::as_str).ok_or(REFUSED)?;
    if field.chars().count() > 80 || !allowed(field) {
        return Err(REFUSED);
    }
    let value = node.get("value").unwrap_or(&Value::Null);
    let number = |value: &Value| -> Result<(), Stop> {
        let read = match value {
            Value::String(text) => float_of(text)?.is_some(),
            Value::Number(_) | Value::Bool(_) => true,
            _ => false,
        };
        if read { Ok(()) } else { Err(REFUSED) }
    };
    match node.get("op").and_then(Value::as_str).ok_or(REFUSED)? {
        "is_empty" | "is_not_empty" => Ok(()),
        "between" => match value.as_array().map(Vec::as_slice) {
            Some([low, high]) => number(low).and_then(|()| number(high)),
            _ => Err(REFUSED),
        },
        "in" | "not_in" => {
            if value.as_array().is_some_and(|values| values.len() <= 200) {
                Ok(())
            } else {
                Err(REFUSED)
            }
        }
        ">" | "<" | ">=" | "<=" => number(value),
        "=" | "!=" | "contains" | "starts_with" | "ends_with" => {
            if value.as_str().is_some_and(|text| text.chars().count() > 320) { Err(REFUSED) } else { Ok(()) }
        }
        _ => Err(Stop::Forward("an operator that Python reads")),
    }
}

fn node_is_valid(node: &Value, depth: usize, leaves: &mut usize) -> Result<(), Stop> {
    let node = node.as_object().ok_or(REFUSED)?;
    if depth > MAX_DEPTH {
        return Err(REFUSED);
    }
    if group_of(node).is_some() {
        let rules = node.get("rules").and_then(Value::as_array).ok_or(REFUSED)?;
        return rules.iter().try_for_each(|child| node_is_valid(child, depth + 1, leaves));
    }
    *leaves += 1;
    if *leaves > MAX_LEAVES {
        return Err(REFUSED);
    }
    leaf_is_valid(node)
}

fn match_all(rules: Vec<Value>) -> Value {
    json!({"op": "AND", "rules": rules})
}

/// `validate_rule_tree` for a record.
fn validated(tree: Record) -> Result<Value, Stop> {
    if tree.is_empty() {
        return Ok(match_all(Vec::new()));
    }
    let tree = if group_of(&tree).is_some() {
        Value::Object(tree)
    } else if tree.contains_key("field") {
        match_all(vec![Value::Object(tree)])
    } else {
        return Err(REFUSED);
    };
    node_is_valid(&tree, 0, &mut 0)?;
    Ok(tree)
}

/// `legacy_criteria_to_tree`.
fn from_criteria(mut criteria: Record) -> Result<Value, Stop> {
    if group_of(&criteria).is_some() {
        return validated(criteria);
    }
    if criteria.get("rule_tree").is_some_and(Value::is_object) {
        let Some(Value::Object(tree)) = criteria.remove("rule_tree") else { return Err(ODD) };
        return validated(tree);
    }
    let mut leaves = Vec::new();
    for field in ["element_type", "discipline", "storey", "category"] {
        let Some(value) = criteria.get(field).filter(|value| truthy(value)) else { continue };
        leaves.push(match value {
            Value::Array(values) => {
                let values = values
                    .iter()
                    .map(|value| if value.is_null() { Ok("None".to_owned()) } else { py_str(value) })
                    .collect::<Result<Vec<_>, _>>()?;
                json!({"field": field, "op": "in", "value": values})
            }
            other => json!({"field": field, "op": "=", "value": py_str(other)?}),
        });
    }
    if let Some(name) = criteria.get("name_contains").and_then(Value::as_str).filter(|name| !name.is_empty()) {
        leaves.push(json!({"field": "name", "op": "contains", "value": name}));
    }
    if let Some(Value::Object(filter)) = criteria.get("property_filter") {
        for (key, value) in filter.iter().filter(|(_, value)| !value.is_null()) {
            leaves.push(json!({"field": format!("properties.{key}"), "op": "=", "value": value}));
        }
    }
    Ok(match_all(leaves))
}

/// `_lookup_key`: the exact key, then the key without case, then the parameter of the type.
fn lookup<'a>(map: &'a Record, key: &str) -> Option<&'a Value> {
    if let Some(value) = map.get(key) {
        return Some(value);
    }
    let wanted = py_strip(key).to_lowercase();
    let of_type = format!("[type] {wanted}");
    let named = |name: &str| map.iter().find(|(key, _)| py_strip(key).to_lowercase() == name).map(|(_, value)| value);
    named(&wanted).or_else(|| named(&of_type))
}

fn resolve(element: &Element, field: &str) -> Value {
    let (properties, quantities) = (&element.properties.0, &element.quantities.0);
    let column = |name: &str| match name {
        "id" => json!(element.id),
        "name" => json!(element.name),
        "element_type" => json!(element.element_type),
        "discipline" => json!(element.discipline),
        _ => json!(element.storey),
    };
    if field == "category" {
        return match properties.get("category").filter(|value| truthy(value)) {
            Some(category) => category.clone(),
            None => column("element_type"),
        };
    }
    if top_level(field) {
        return column(field);
    }
    let found = match field.split_once('.') {
        Some(("identity", key)) => {
            let classification = properties.get("classification").and_then(Value::as_object);
            classification.and_then(|found| found.get(key)).or_else(|| properties.get(key))
        }
        Some(("properties", key)) => lookup(properties, key),
        Some(("quantities", key)) => lookup(quantities, key),
        Some(("geometry", key)) => {
            let of = |alias: &str| quantities.get(alias).filter(|value| !value.is_null());
            match GEOMETRY.iter().find(|(canonical, _)| *canonical == key) {
                Some((_, aliases)) => aliases.iter().find_map(|alias| of(alias)),
                None => of(key),
            }
        }
        _ => None,
    };
    found.cloned().unwrap_or_default()
}

/// `actual in values`, for what their texts did not already match.
fn same(actual: &Value, value: &Value) -> Result<bool, Stop> {
    let number = |value: &Value| match value {
        Value::Bool(flag) => Some(f64::from(u8::from(*flag))),
        Value::Number(number) => number.as_f64(),
        _ => None,
    };
    if actual.is_object() || actual.is_array() || value.is_object() || value.is_array() {
        return Err(ODD);
    }
    Ok(match (number(actual), number(value)) {
        (Some(left), Some(right)) => (left - right).abs() == 0.0,
        _ => actual == value,
    })
}

fn listed(actual: &Value, values: &[Value]) -> Result<bool, Stop> {
    let text = py_str(actual)?;
    for value in values {
        let written = if value.is_null() { "None".to_owned() } else { py_str(value)? };
        if written == text || same(actual, value)? {
            return Ok(true);
        }
    }
    Ok(false)
}

fn leaf_holds(element: &Element, leaf: &Record) -> Result<bool, Stop> {
    let field = leaf.get("field").and_then(Value::as_str).ok_or(ODD)?;
    let op = leaf.get("op").and_then(Value::as_str).ok_or(ODD)?;
    let value = leaf.get("value").unwrap_or(&Value::Null);
    let actual = resolve(element, field);
    let empty = || match &actual {
        Value::Null => true,
        Value::String(text) => text.is_empty(),
        Value::Array(items) => items.is_empty(),
        Value::Object(fields) => fields.is_empty(),
        _ => false,
    };
    let texts = || Ok::<_, Stop>((py_str(&actual)?.to_lowercase(), py_str(value)?.to_lowercase()));
    let values = value.as_array().map(Vec::as_slice);
    match op {
        "is_empty" => Ok(empty()),
        "is_not_empty" => Ok(!empty()),
        "contains" => texts().map(|(text, part)| text.contains(&part)),
        "starts_with" => texts().map(|(text, part)| text.starts_with(&part)),
        "ends_with" => texts().map(|(text, part)| text.ends_with(&part)),
        "in" => values.map_or(Ok(false), |values| listed(&actual, values)),
        "not_in" => values.map_or(Ok(true), |values| listed(&actual, values).map(|found| !found)),
        "=" | "!=" => {
            let equal = match (to_float(&actual)?, to_float(value)?) {
                (Some(left), Some(right)) => (left - right).abs() < 1e-9,
                _ => texts().map(|(left, right)| left == right)?,
            };
            Ok(equal == (op == "="))
        }
        "regex" => Err(Stop::Forward("a regular expression of Python")),
        _ => {
            let Some(actual) = to_float(&actual)? else { return Ok(false) };
            if op == "between" {
                let Some([low, high]) = values else { return Ok(false) };
                let (Some(low), Some(high)) = (to_float(low)?, to_float(high)?) else { return Ok(false) };
                return Ok(low.min(high) <= actual && actual <= low.max(high));
            }
            let Some(wanted) = to_float(value)? else { return Ok(false) };
            Ok(match op {
                ">" => actual > wanted,
                "<" => actual < wanted,
                ">=" => actual >= wanted,
                "<=" => actual <= wanted,
                _ => false,
            })
        }
    }
}

fn holds(element: &Element, node: &Value) -> Result<bool, Stop> {
    let node = node.as_object().ok_or(ODD)?;
    let Some(all) = group_of(node) else { return leaf_holds(element, node) };
    let rules = node.get("rules").and_then(Value::as_array).ok_or(ODD)?;
    for child in rules {
        if holds(element, child)? != all {
            return Ok(!all);
        }
    }
    Ok(all)
}

/// The body of a preview.
pub(crate) struct Asked {
    model: Option<String>,
    project: Option<String>,
    tree: Option<Record>,
    criteria: Option<Record>,
    sample: i64,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["model_id", "project_id", "rule_tree", "filter_criteria", "sample_limit"])?;
        let record = |name: &str| fields.get(name, |value| value.as_object().cloned()).map(body::Field::optional);
        Ok(Self {
            model: fields.get("model_id", body::id)?.optional(),
            project: fields.get("project_id", body::id)?.optional(),
            tree: record("rule_tree")?,
            criteria: record("filter_criteria")?,
            sample: fields.get("sample_limit", body::whole(0, 200))?.or(20)?,
        })
    }
}

#[derive(Serialize)]
struct Preview {
    matched_count: usize,
    sample_element_ids: Vec<String>,
    truncated: bool,
    normalised_rule_tree: Value,
}

pub(crate) async fn preview(ctx: Ctx, user: Principal, asked: Asked, change: Change) -> Result<Written, Stop> {
    match (&asked.model, &asked.project) {
        (Some(model), _) => {
            model_project(&ctx, &user, model).await?;
        }
        (None, Some(project)) => may_open(&ctx, &user, project).await?,
        (None, None) => return Err(REFUSED),
    }
    let tree = match (asked.tree, asked.criteria.filter(|criteria| !criteria.is_empty())) {
        (Some(tree), _) => validated(tree)?,
        (None, Some(criteria)) => from_criteria(criteria)?,
        (None, None) => match_all(Vec::new()),
    };
    if !alike(&tree) {
        return Err(Stop::Forward("a fraction that Python may write in another form"));
    }
    // Neither side orders the elements, so both take them as the database holds them.
    let rows: Vec<Element> = match &asked.model {
        Some(model) => sqlx::query_as::<_, Element>(elements!("WHERE t.model_id = $1 LIMIT 50000")).bind(model),
        None => sqlx::query_as::<_, Element>(elements!(
            "WHERE t.model_id IN (SELECT m.id FROM oe_bim_model m WHERE m.project_id = $1) LIMIT 50000"
        ))
        .bind(&asked.project),
    }
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut matched = Vec::new();
    for row in &rows {
        if holds(row, &tree)? {
            matched.push(row.id.clone());
        }
    }
    let count = matched.len();
    matched.truncate(usize::try_from(asked.sample).map_err(|_| ODD)?);
    let preview = Preview {
        matched_count: count,
        sample_element_ids: matched,
        truncated: rows.len() >= ELEMENTS,
        normalised_rule_tree: tree,
    };
    Ok(read_only(change, Reply::json(&preview)?))
}
