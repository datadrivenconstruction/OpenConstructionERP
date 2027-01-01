//! A new table set from the element quantities of a model: one table per category, a row per element name.

use std::{cmp::Reverse, collections::BTreeMap};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, list, text},
    new_id,
    num::Num,
    projects, rows,
    stored::read,
    text::py_strip,
};
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::sets::{self, Column, Row, Table};

/// More names than this in a category fall into one row in Python, in the order they are read.
const MOST_ROWS: usize = 5000;
const MOST_QUANTITIES: usize = 12;
const UNITS: [(&str, &str); 11] = [
    ("area", "m2"),
    ("volume", "m3"),
    ("length", "m"),
    ("perimeter", "m"),
    ("height", "m"),
    ("width", "m"),
    ("thickness", "m"),
    ("depth", "m"),
    ("weight", "kg"),
    ("mass", "kg"),
    ("count", "pcs"),
];
const ODD: Stop = Stop::Forward("element quantities of another shape");

pub struct Wanted {
    project: String,
    model: String,
    categories: Option<Vec<String>>,
}

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["project_id", "model_id", "categories"])?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            model: fields.get("model_id", id)?.required()?,
            categories: fields.get("categories", list(0, 200, text(0, usize::MAX)))?.optional(),
        })
    }
}

#[derive(FromRow)]
struct Element {
    category: Option<String>,
    name: Option<String>,
    quantities: Option<String>,
}

#[derive(Default)]
struct Group {
    count: i64,
    sums: BTreeMap<String, Num>,
}

#[derive(Default)]
struct Category {
    names: BTreeMap<String, Group>,
    /// How many elements have the quantity.
    keys: BTreeMap<String, i64>,
}

/// `as_decimal`: nothing for what is no finite number.
fn number(value: &Value) -> Result<Option<Num>, Stop> {
    match value {
        Value::String(text) => Num::read(whole(text).as_deref().unwrap_or(text)),
        Value::Number(number) => match number.as_f64().filter(|_| number.is_f64()) {
            Some(fraction) => Num::of_float(fraction).map(Some),
            None => Num::read(&number.to_string()),
        },
        _ => Ok(None),
    }
}

/// "1.5e3" as "1500", which is how the sum is written. Any other text is none of this one's.
fn whole(text: &str) -> Option<String> {
    let (number, exponent) = text.trim().split_once(['e', 'E'])?;
    let exponent = exponent.parse::<usize>().ok().filter(|exponent| *exponent <= 20)?;
    let (digits, decimals) = number.split_once('.').unwrap_or((number, ""));
    let bare = digits.strip_prefix(['-', '+']).unwrap_or(digits);
    let are = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    (!bare.is_empty() && are(bare) && are(decimals) && decimals.len() <= exponent)
        .then(|| format!("{digits}{decimals}{}", "0".repeat(exponent - decimals.len())))
}

fn add(found: &mut BTreeMap<String, Category>, element: Element) -> Result<(), Stop> {
    let named = element.category.as_deref().map_or("", py_strip);
    let category = found.entry(if named.is_empty() { "Uncategorised" } else { named }.to_owned()).or_default();
    let group = category.names.entry(element.name.as_deref().map_or("", py_strip).to_owned()).or_default();
    group.count += 1;
    match element.quantities.map(|text| read(&text).ok_or(ODD)).transpose()? {
        None | Some(Value::Null) => {}
        Some(Value::Object(quantities)) => {
            for (key, value) in quantities {
                if let Some(value) = number(&value)? {
                    let sum = group.sums.entry(key.clone()).or_default();
                    *sum = sum.plus(value)?;
                    *category.keys.entry(key).or_default() += 1;
                }
            }
        }
        Some(_) => return Err(ODD),
    }
    if category.names.len() > MOST_ROWS {
        return Err(Stop::Forward("a category with very many element names"));
    }
    Ok(())
}

/// `canonical_number` of the sum with three places.
fn shown(sum: Num) -> Result<String, Stop> {
    let sum = sum.round_even(3)?;
    for places in 0..3 {
        let shorter = sum.round_even(places)?;
        if shorter.compare(sum)?.is_eq() {
            return Ok(shorter.to_string());
        }
    }
    Ok(sum.to_string())
}

fn quantity_column(at: usize, key: &str) -> Column {
    let lower = key.to_lowercase();
    let unit = UNITS.iter().find(|(word, _)| lower.contains(*word));
    let header = unit.map_or_else(|| key.to_owned(), |(_, unit)| format!("{key} [{unit}]"));
    number_column(at, header)
}

fn number_column(at: usize, header: String) -> Column {
    Column { key: format!("c{at}"), header, kind: "number".to_owned(), decimal_mark: Some(".".to_owned()) }
}

fn tables(found: BTreeMap<String, Category>) -> Result<Vec<Table>, Stop> {
    let mut made = Vec::with_capacity(found.len());
    for (index, (title, category)) in (0i64..).zip(found) {
        let mut keys: Vec<(String, i64)> = category.keys.into_iter().collect();
        // The sort keeps the order of the names among equals.
        keys.sort_by_key(|(_, count)| Reverse(*count));
        keys.truncate(MOST_QUANTITIES);
        let name =
            Column { key: "c0".to_owned(), header: "Name".to_owned(), kind: "text".to_owned(), decimal_mark: None };
        let mut columns = vec![name, number_column(1, "Count".to_owned())];
        for (key, _) in &keys {
            columns.push(quantity_column(columns.len(), key));
        }
        let mut rows = Vec::with_capacity(category.names.len());
        for (name, group) in category.names {
            let mut cells = vec![name, group.count.to_string()];
            for (key, _) in &keys {
                cells.push(group.sums.get(key).map_or_else(|| Ok(String::new()), |sum| shown(*sum))?);
            }
            rows.push(Row { id: format!("r{}", rows.len() + 1), cells });
        }
        made.push(Table { index, page: None, sheet: Some(title.clone()), title, columns, rows, warnings: Vec::new() });
    }
    Ok(made)
}

pub async fn build_bim_schedule(
    ctx: Ctx,
    user: Principal,
    wanted: Wanted,
    mut change: Change,
) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &wanted.project, &user, Rule::Shared).await?;
    let model: Option<(String, String)> = sqlx::query_as("SELECT project_id, name FROM oe_bim_model WHERE id = $1")
        .bind(&wanted.model)
        .fetch_optional(change.db())
        .await?;
    let Some((_, name)) = model.filter(|(project, _)| *project == wanted.project) else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Model not found").into());
    };
    let categories = wanted.categories.filter(|categories| !categories.is_empty());
    let elements = sqlx::query_as::<_, Element>(
        "SELECT e.element_type AS category, e.name, e.quantities::text AS quantities FROM oe_bim_element e \
         WHERE e.model_id = $1 AND ($2::text[] IS NULL OR e.element_type = ANY($2))",
    )
    .bind(&wanted.model)
    .bind(categories)
    .fetch(change.db());
    let (mut found, mut count) = (BTreeMap::new(), 0i32);
    rows::each(elements, |element| {
        count += 1;
        add(&mut found, element)
    })
    .await?;
    let tables = tables(found)?;
    let row_count: usize = tables.iter().map(|table| table.rows.len()).sum();
    let selected: Vec<i64> = tables.iter().map(|table| table.index).collect();
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_document_tables_set (id, created_at, updated_at, project_id, source_kind, source_id, \
         source_name, source_format, source_version, status, tables, selected, current_tables, info, \
         schedule_version, created_by) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, 'bim_model', \
         $4, $5, 'bim', $6, 'extracted', $7::text::json, $8::text::json, '[]', $9::text::json, 0, $10)",
    )
    .bind(&id)
    .bind(now)
    .bind(&wanted.project)
    .bind(&wanted.model)
    .bind(name)
    .bind(count)
    .bind(json!(tables).to_string())
    .bind(json!(selected).to_string())
    .bind(json!({"element_count": count}).to_string())
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let set = sets::one(&id, change.db()).await?.ok_or(Stop::Forward("a new row that cannot be read"))?;
    let event = Event {
        name: "documents.table.extracted",
        source_module: "oe_document_tables",
        object: format!("document_table_set:{id}"),
        data: json!({
            "project_id": wanted.project,
            "set_id": id,
            "source_kind": "bim_model",
            "source_id": wanted.model,
            "source_version": count,
            "table_count": tables.len(),
            "row_count": row_count,
        }),
    };
    let reply = Reply::json(&set)?.created();
    Ok(change.done(reply, History::Silent("Python keeps none"), Events::Send(vec![event])))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn element(category: &str, name: &str, quantities: Value) -> Element {
        Element {
            category: Some(category.to_owned()),
            name: Some(name.to_owned()),
            quantities: Some(quantities.to_string()),
        }
    }

    #[test]
    fn a_table_for_each_category() {
        let mut found = BTreeMap::new();
        for one in [
            element("Walls", "W2", json!({"NetArea": 1.25, "Mark": "x", "Load": true})),
            element("Walls", " W1 ", json!({"NetArea": "2.50", "Volume": 3})),
            element(" ", "", json!({})),
            element("Walls", "W2", json!({"NetArea": 0.1255, "Fire": null})),
        ] {
            add(&mut found, one).unwrap();
        }
        let made = json!(tables(found).unwrap());
        assert_eq!(made[0]["title"], "Uncategorised");
        assert_eq!(made[0]["rows"], json!([{"id": "r1", "cells": ["", "1"]}]));
        let headers: Vec<&Value> = made[1]["columns"].as_array().unwrap().iter().map(|c| &c["header"]).collect();
        assert_eq!(headers, ["Name", "Count", "NetArea [m2]", "Volume [m3]"]);
        let cells =
            json!([{"id": "r1", "cells": ["W1", "1", "2.5", "3"]}, {"id": "r2", "cells": ["W2", "2", "1.376", ""]}]);
        assert_eq!(made[1]["rows"], cells);
        assert!(add(&mut BTreeMap::new(), element("a", "b", json!([1]))).is_err());
    }

    #[test]
    fn a_sum_without_trailing_zeros() {
        for (sum, text) in
            [("1200", "1200"), ("1.2500", "1.25"), ("0.0005", "0"), ("-0.0004", "-0"), ("7.1235", "7.124")]
        {
            assert_eq!(shown(Num::read(sum).unwrap().unwrap()).unwrap(), text);
        }
    }
}
