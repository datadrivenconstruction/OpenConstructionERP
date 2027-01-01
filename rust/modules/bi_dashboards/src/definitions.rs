//! The KPIs people define themselves. What a definition may ask for is the catalogue Python serves; a
//! definition outside of it goes to Python, which names the part it refuses.

use std::{collections::BTreeMap, sync::Arc};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, Input, Principal, Reply, Stop, Written,
    body::{decimal, id, text},
    json::{dumps, exact, truthy},
    moment, new_id,
    num::{Num, Plain},
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    Kpi,
    write::{Born, HISTORY, LONG, allowed, born, missing, refusal, told, written},
};

const UNITS: [&str; 8] = ["currency", "percent", "days", "count", "ratio", "m2", "m3", "hours"];
const TRENDS: [&str; 6] = ["sum", "avg", "min", "max", "last", "derive"];
const CATEGORIES: [&str; 8] =
    ["financial", "schedule", "quality", "safety", "sustainability", "operational", "site_control", "cde"];
const SCOPES: [&str; 2] = ["project", "estimate"];
const MAX_IN_VALUES: usize = 100;
const REFUSED: Stop = Stop::Forward("a definition outside of the catalogue, which Python explains");

#[derive(Deserialize)]
struct Catalogue {
    entities: Vec<Entity>,
    aggregations: Vec<String>,
    filter_operators: Vec<String>,
}

#[derive(Deserialize)]
struct Named {
    name: String,
    kind: String,
}

#[derive(Deserialize)]
struct Entity {
    name: String,
    source_module: String,
    fields: Vec<Named>,
    display_name_for: BTreeMap<String, String>,
    json_path_fields: Vec<Named>,
    narrows_to_estimate: bool,
}

/// `[A-Za-z][A-Za-z0-9_]{0,63}`
fn is_key(key: &str) -> bool {
    key.len() <= 64
        && key.starts_with(|first: char| first.is_ascii_alphabetic())
        && key.chars().all(|letter| letter.is_ascii_alphanumeric() || letter == '_')
}

fn kind_in<'a>(fields: &'a [Named], name: &str) -> Option<&'a str> {
    fields.iter().find(|field| field.name == name).map(|field| field.kind.as_str())
}

impl Entity {
    /// The kind of a field, or of a key in a JSON column as `<column>.<key>`.
    fn kind(&self, name: &str) -> Option<&str> {
        kind_in(&self.fields, name).or_else(|| {
            let (column, key) = name.split_once('.')?;
            kind_in(&self.json_path_fields, column).filter(|_| is_key(key))
        })
    }

    fn numeric(&self, value: &Value) -> Result<String, Stop> {
        let name = value.as_str().filter(|name| self.kind(name) == Some("numeric"));
        name.map(str::to_owned).ok_or(REFUSED)
    }

    /// A field whose values can name a group.
    fn naming(&self, value: &Value) -> Result<String, Stop> {
        let name = value.as_str().filter(|name| self.kind(name).is_some_and(|kind| kind != "numeric"));
        name.map(str::to_owned).ok_or(REFUSED)
    }
}

/// The value of a filter as it is stored.
fn comparable(kind: &str, value: &Value) -> Result<Value, Stop> {
    let fits = match kind {
        // Python takes every number its decimal type reads; the plain ones are read here.
        "numeric" => match value {
            Value::Number(_) => exact(value),
            Value::String(text) => Num::read(text)?.is_some(),
            _ => false,
        },
        "bool" => value.is_boolean(),
        "uuid" => return id(value).map(Value::String).ok_or(REFUSED),
        _ => value.is_string(),
    };
    if fits { Ok(value.clone()) } else { Err(REFUSED) }
}

fn filter(entity: &Entity, operators: &[String], sent: &Value) -> Result<Value, Stop> {
    let given = |name: &str| sent.get(name).filter(|value| !value.is_null());
    let name = given("field").and_then(Value::as_str).ok_or(REFUSED)?;
    let kind = entity.kind(name).ok_or(REFUSED)?;
    let operator = given("op").and_then(Value::as_str).ok_or(REFUSED)?;
    if !operators.iter().any(|known| known == operator) {
        return Err(REFUSED);
    }
    let value = match (operator, given("value")) {
        ("is_null" | "not_null", None) => Value::Null,
        ("in", Some(Value::Array(values))) if (1..=MAX_IN_VALUES).contains(&values.len()) => {
            Value::Array(values.iter().map(|value| comparable(kind, value)).collect::<Result<Vec<_>, _>>()?)
        }
        ("lt" | "lte" | "gt" | "gte", Some(value)) if kind == "numeric" => comparable(kind, value)?,
        ("eq" | "ne", Some(value)) => comparable(kind, value)?,
        _ => return Err(REFUSED),
    };
    Ok(json!({"field": name, "op": operator, "value": value}))
}

/// `validate_spec`: the definition as it is stored, with its keys in the order Python writes them.
fn validated<'a>(catalogue: &'a Catalogue, sent: &Record) -> Result<(&'a Entity, Record), Stop> {
    let given = |name: &str| sent.get(name).filter(|value| !value.is_null());
    let word = |name: &str| given(name).and_then(Value::as_str).map(py_strip).ok_or(REFUSED);
    let (entity, aggregation) = (word("entity")?, word("aggregation")?);
    let entity = catalogue.entities.iter().find(|known| known.name == entity).ok_or(REFUSED)?;
    if !catalogue.aggregations.iter().any(|known| known == aggregation) {
        return Err(REFUSED);
    }
    let mut spec = Record::new();
    spec.insert("entity".to_owned(), entity.name.as_str().into());
    spec.insert("aggregation".to_owned(), aggregation.into());
    for (name, needed) in [
        ("field", aggregation != "count"),
        ("weight_field", aggregation == "weighted_avg"),
        ("denominator_field", aggregation == "ratio"),
    ] {
        match given(name) {
            Some(value) if needed => {
                spec.insert(name.to_owned(), entity.numeric(value)?.into());
            }
            None if !needed => {}
            _ => return Err(REFUSED),
        }
    }
    if aggregation == "ratio" && (spec["field"] == spec["denominator_field"] || given("group_by").is_some()) {
        return Err(REFUSED);
    }
    let group = given("group_by").map(|value| entity.naming(value)).transpose()?;
    let label = match (given("label_field"), &group) {
        (Some(_), None) if aggregation != "top_by" => return Err(REFUSED),
        (Some(value), _) => Some(entity.naming(value)?),
        (None, Some(group)) => entity.display_name_for.get(group).cloned(),
        (None, None) => None,
    };
    for (name, value) in [("group_by", group), ("label_field", label)] {
        if let Some(value) = value {
            spec.insert(name.to_owned(), value.into());
        }
    }
    let filters = match given("filters") {
        Some(Value::Array(filters)) => filters
            .iter()
            .map(|sent| filter(entity, &catalogue.filter_operators, sent))
            .collect::<Result<Vec<_>, _>>()?,
        Some(other) if truthy(other) => return Err(REFUSED),
        _ => Vec::new(),
    };
    spec.insert("filters".to_owned(), Value::Array(filters));
    Ok((entity, spec))
}

/// Whether a formula in the code answers for this KPI, also one of a module that is switched off here.
fn built_in(ctx: &Ctx, code: &str) -> Result<bool, Stop> {
    let codes: Arc<Vec<String>> = ctx.registry("tables/kpi_codes.json")?;
    Ok(codes.iter().any(|known| known == code))
}

/// `^[a-z][a-z0-9_]*$`
fn code(value: &Value) -> Option<String> {
    let plain = |letter: char| letter.is_ascii_lowercase() || letter.is_ascii_digit() || letter == '_';
    text(1, 64)(value)
        .filter(|code| code.starts_with(|first: char| first.is_ascii_lowercase()) && code.chars().all(plain))
}

fn word(known: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| value.as_str().filter(|word| known.contains(word)).map(str::to_owned)
}

fn record(value: &Value) -> Option<Record> {
    value.as_object().cloned()
}

pub struct NewKpi {
    code: String,
    name: String,
    description: String,
    unit: String,
    target: Option<Num>,
    aggregation: String,
    category: String,
    project: Option<String>,
    scope: String,
    spec: Record,
}

impl Input for NewKpi {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", code)?.required()?,
            name: fields.get("name", text(1, 255))?.required()?,
            description: fields.get("description", text(0, LONG))?.or(String::new())?,
            unit: fields.get("unit", word(&UNITS))?.or("ratio".to_owned())?,
            target: fields.get("target_default", decimal(20, 6))?.optional(),
            aggregation: fields.get("aggregation", word(&TRENDS))?.or("last".to_owned())?,
            category: fields.get("category", word(&CATEGORIES))?.or("operational".to_owned())?,
            project: fields.get("project_id", id)?.optional(),
            scope: fields.get("scope", word(&SCOPES))?.or("project".to_owned())?,
            spec: fields.get("spec", record)?.required()?,
        })
    }
}

pub async fn create_kpi(ctx: Ctx, user: Principal, new: NewKpi, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, new.project.as_deref(), &user).await?;
    let catalogue: Arc<Catalogue> = ctx.registry("answers/bi_dashboards/kpi_spec_catalog.json")?;
    let (entity, spec) = validated(&catalogue, &new.spec)?;
    if new.scope == "estimate" && !entity.narrows_to_estimate {
        return Err(REFUSED);
    }
    let code = new.code;
    if built_in(&ctx, &code)? {
        return Err(Stop::Forward("the code of a formula, which Python refuses"));
    }
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_bi_dashboards_kpi_definition WHERE code = $1)")
            .bind(&code)
            .fetch_one(change.db())
            .await?;
    if taken {
        let message = format!("KPI code '{code}' is not available: a KPI definition already exists under this code.");
        let detail = json!({"error": "kpi_code_in_use", "code": code, "message": message});
        return Err(refusal(StatusCode::CONFLICT, detail));
    }
    let key = new_id();
    let modules = vec![entity.source_module.clone()];
    let born: Born = sqlx::query_as(concat!(
        "INSERT INTO oe_bi_dashboards_kpi_definition (id, created_at, updated_at, code, name, description, \
         formula_ref, source_modules, unit, target_default, aggregation, category, is_system, spec_json, \
         project_id, scope) SELECT $1, now, now, $2, $3, $4, 'spec', $5::text::json, $6, $7::text::numeric, $8, $9, \
         false, $10::text::json, $11, $12 FROM clock_timestamp() now",
        born!()
    ))
    .bind(&key)
    .bind(&code)
    .bind(&new.name)
    .bind(&new.description)
    .bind(dumps(&json!(modules)))
    .bind(&new.unit)
    .bind(new.target.map(|target| Plain(target).to_string()))
    .bind(&new.aggregation)
    .bind(&new.category)
    .bind(written(&spec))
    .bind(new.project.as_deref())
    .bind(&new.scope)
    .fetch_one(change.db())
    .await?;
    let data = json!({
        "kpi_code": code,
        "entity": spec["entity"],
        "aggregation": spec["aggregation"],
        "project_id": new.project,
        "scope": new.scope,
    });
    let event = told("bi.kpi.definition_created", format!("kpi:{code}"), data);
    let row = Kpi {
        id: Id(key),
        code,
        name: new.name,
        description: new.description,
        formula_ref: "spec".to_owned(),
        source_modules: Stored(modules),
        unit: new.unit,
        target_default: new.target.map(|target| target.to_string()),
        aggregation: new.aggregation,
        category: new.category,
        is_system: false,
        spec_json: Stored(spec.clone()),
        project_id: new.project.map(Id),
        scope: new.scope,
        created_at: born.created_at,
        updated_at: born.updated_at,
    };
    let reply = Reply::json(&row)?.ordered_as(&spec)?.created();
    Ok(change.done(reply, HISTORY, Events::Send(vec![event])))
}

/// Whether the tree of an alert rule reads the KPI, at any depth.
fn reads(tree: &Value, code: &str) -> bool {
    let mut open = vec![tree];
    while let Some(node) = open.pop() {
        match node {
            Value::Object(fields) => {
                let says = |name: &str, what: &str| fields.get(name).and_then(Value::as_str) == Some(what);
                if says("op", "kpi") && says("code", code) {
                    return true;
                }
                open.extend(fields.values());
            }
            Value::Array(items) => open.extend(items),
            _ => {}
        }
    }
    false
}

/// Whether a report runs the KPI.
fn runs(spec: &Value, code: &str) -> Result<bool, Stop> {
    match spec.get("kpis") {
        Some(Value::Array(codes)) => Ok(codes.iter().any(|known| known.as_str() == Some(code))),
        Some(other) if truthy(other) => Err(Stop::Forward("a stored value of another shape")),
        _ => Ok(false),
    }
}

/// What still names the KPI: widgets, alert rules and reports.
async fn referrers(change: &mut Change, code: &str) -> Result<[Vec<String>; 3], Stop> {
    let widgets = sqlx::query_scalar("SELECT id FROM oe_bi_dashboards_widget WHERE kpi_code = $1")
        .bind(code)
        .fetch_all(change.db())
        .await?;
    let mut alerts: Vec<String> = sqlx::query_scalar("SELECT id FROM oe_bi_dashboards_alert_rule WHERE kpi_code = $1")
        .bind(code)
        .fetch_all(change.db())
        .await?;
    // The code as it stands in a stored text narrows the rows, their shape decides.
    let quoted = dumps(&json!(code));
    let trees: Vec<(String, Stored<Value>)> = sqlx::query_as(
        "SELECT id, expression_json::text FROM oe_bi_dashboards_alert_rule \
         WHERE strpos(expression_json::text, $1) > 0",
    )
    .bind(&quoted)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    for (rule, tree) in trees {
        if !alerts.contains(&rule) && reads(&tree.0, code) {
            alerts.push(rule);
        }
    }
    let specs: Vec<(String, Stored<Value>)> = sqlx::query_as(
        "SELECT id, query_spec_json::text FROM oe_bi_dashboards_report_definition \
         WHERE strpos(query_spec_json::text, $1) > 0",
    )
    .bind(&quoted)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let mut reports = Vec::new();
    for (report, spec) in specs {
        if runs(&spec.0, code)? {
            reports.push(report);
        }
    }
    Ok([widgets, alerts, reports])
}

pub async fn delete_kpi(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let code = ctx.word("code")?;
    let row: Option<(String, Option<String>, bool)> = sqlx::query_as(
        "SELECT id, project_id, is_system FROM oe_bi_dashboards_kpi_definition WHERE code = $1 FOR UPDATE",
    )
    .bind(code)
    .fetch_optional(change.db())
    .await?;
    let (id, project, is_system) = row.ok_or_else(|| missing("KPI definition not found"))?;
    allowed(&ctx, project.as_deref(), &user).await?;
    if !is_system && built_in(&ctx, code)? {
        return Err(Stop::Forward("the code of a formula, which Python may not have loaded"));
    }
    if is_system {
        let message = format!("KPI '{code}' is a built-in definition and cannot be deleted.");
        let detail = json!({"error": "kpi_is_system", "code": code, "message": message});
        return Err(refusal(StatusCode::CONFLICT, detail));
    }
    let [widgets, alerts, reports] = referrers(&mut change, code).await?;
    let counted: Vec<String> =
        [(widgets.len(), "widget(s)"), (alerts.len(), "alert rule(s)"), (reports.len(), "report definition(s)")]
            .into_iter()
            .filter(|(count, _)| *count > 0)
            .map(|(count, what)| format!("{count} {what}"))
            .collect();
    if !counted.is_empty() {
        let listed = counted.join(", ");
        let detail = json!({
            "error": "kpi_in_use",
            "code": code,
            "message": format!("KPI '{code}' is still referenced by {listed}. Repoint or remove them first."),
            "widget_ids": widgets,
            "alert_rule_ids": alerts,
            "report_definition_ids": reports,
        });
        return Err(refusal(StatusCode::CONFLICT, detail));
    }
    sqlx::query("DELETE FROM oe_bi_dashboards_kpi_definition WHERE id = $1").bind(&id).execute(change.db()).await?;
    let event = told("bi.kpi.definition_deleted", format!("kpi:{code}"), json!({"kpi_code": code}));
    Ok(change.done(Reply::nothing(), HISTORY, Events::Send(vec![event])))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn catalogue() -> Catalogue {
        serde_json::from_value(json!({
            "entities": [{
                "name": "line", "source_module": "oe_boq", "narrows_to_estimate": true,
                "fields": [
                    {"name": "amount", "kind": "numeric"}, {"name": "area", "kind": "numeric"},
                    {"name": "bill", "kind": "uuid"}, {"name": "bill_name", "kind": "text"},
                    {"name": "open", "kind": "bool"},
                ],
                "display_name_for": {"bill": "bill_name"},
                "json_path_fields": [{"name": "class", "kind": "text"}],
            }],
            "aggregations": ["count", "sum", "weighted_avg", "top_by", "ratio"],
            "filter_operators": ["eq", "ne", "lt", "lte", "gt", "gte", "in", "is_null", "not_null"],
        }))
        .unwrap()
    }

    fn checked(sent: &Value) -> Option<String> {
        let catalogue = catalogue();
        validated(&catalogue, sent.as_object().unwrap()).ok().map(|(_, spec)| Value::Object(spec).to_string())
    }

    #[test]
    fn a_definition_is_stored_in_one_form() {
        let sent = json!({
            "filters": [{"value": ["a"], "op": "in", "field": "class.din276"}, {"field": "open", "op": "is_null"}],
            "group_by": "bill", "field": "amount", "aggregation": " sum ", "entity": "line", "more": 1,
        });
        let stored = json!({
            "entity": "line", "aggregation": "sum", "field": "amount", "group_by": "bill", "label_field": "bill_name",
            "filters": [
                {"field": "class.din276", "op": "in", "value": ["a"]}, {"field": "open", "op": "is_null", "value": null},
            ],
        });
        assert_eq!(checked(&sent), Some(stored.to_string()));
        let ratio = json!({"entity": "line", "aggregation": "ratio", "field": "amount", "denominator_field": "area"});
        assert!(checked(&ratio).is_some());
    }

    #[test]
    fn a_definition_outside_of_the_catalogue_is_not_taken() {
        for mut sent in [
            json!({"aggregation": "count", "field": "amount"}),
            json!({"aggregation": "sum"}),
            json!({"aggregation": "sum", "field": "bill"}),
            json!({"aggregation": "ratio", "field": "amount", "denominator_field": "amount"}),
            json!({"aggregation": "count", "group_by": "amount"}),
            json!({"aggregation": "count", "label_field": "bill_name"}),
            json!({"aggregation": "count", "group_by": "class.1a"}),
            json!({"aggregation": "count", "filters": {"a": 1}}),
            json!({"aggregation": "count", "filters": [{"field": "bill_name", "op": "gt", "value": "a"}]}),
            json!({"aggregation": "count", "filters": [{"field": "amount", "op": "eq", "value": true}]}),
            json!({"aggregation": "count", "filters": [{"field": "open", "op": "in", "value": []}]}),
        ] {
            sent["entity"] = "line".into();
            assert!(checked(&sent).is_none(), "{sent}");
        }
    }

    #[test]
    fn a_rule_reads_a_kpi_at_any_depth() {
        let tree = json!({"op": "and", "args": [{"op": "not", "arg": {"op": "kpi", "code": "a"}}, {"op": "b"}]});
        assert!(reads(&tree, "a") && !reads(&tree, "b"));
        assert!(runs(&json!({"kpis": ["a"]}), "a").is_ok_and(|runs| runs));
        assert!(runs(&json!({"kpis": null}), "a").is_ok_and(|runs| !runs));
    }
}
