//! Benchmark sets are saved once every indicator in them is known. One of somebody's own making, a
//! filter on rows and a split by a field of the rows are checked by Python.

use http::{Method, StatusCode};
use oe_core::{
    Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{flag, list, one_of, text, whole},
    json, moment, new_id,
    stored::failed,
    text::py_strip,
};
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{
    figures::{Cohort, SPLITS, Set, SetRow, once, set},
    write::{answer, by, missing, refusal},
};

pub(crate) fn routes(module: Module) -> Module {
    let filter = by("bi.filter.write");
    module
        .write_body(
            "create_benchmark_set",
            Method::POST,
            "/api/v1/bi-dashboards/performance/benchmark-sets",
            filter,
            State::On,
            create_set,
        )
        .write_body(
            "update_benchmark_set",
            Method::PATCH,
            "/api/v1/bi-dashboards/performance/benchmark-sets/{set_id}",
            filter,
            State::On,
            update_set,
        )
}

const FIELDS: [&str; 11] = [
    "name",
    "description",
    "scope",
    "kpis",
    "cohort",
    "statistic",
    "min_projects",
    "min_records",
    "convert_units",
    "split_by",
    "reporting_currency",
];

fn name(value: &Value) -> Option<String> {
    let name = text(1, 255)(value)?;
    Some(py_strip(&name).to_owned()).filter(|name| !name.is_empty())
}

fn indicators(value: &Value) -> Option<Vec<String>> {
    let sent = list(1, 8, text(0, usize::MAX))(value)?;
    let clean = once(sent.iter().map(|code| py_strip(code).to_owned()).filter(|code| !code.is_empty()).collect());
    (!clean.is_empty() && clean.iter().all(|code| code.chars().count() <= 100)).then_some(clean)
}

fn cohort(value: &Value) -> Option<Cohort> {
    value.as_object()?;
    Cohort::read(value.clone()).ok()
}

/// A trait of the project, or nothing for an empty text.
fn split(value: &Value) -> Option<Option<String>> {
    let name = value.as_str()?;
    (name.is_empty() || SPLITS.contains(&name)).then(|| Some(name.to_owned()).filter(|name| !name.is_empty()))
}

fn currency(value: &Value) -> Option<Option<String>> {
    let code = value.as_str()?;
    let fine = code.is_empty() || code.len() == 3 && code.bytes().all(|b| b.is_ascii_alphabetic());
    fine.then(|| Some(code.to_ascii_uppercase()).filter(|code| !code.is_empty()))
}

fn least(most: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(0, most)(value).and_then(|number| i32::try_from(number).ok())
}

/// One indicator every installation has.
#[derive(Deserialize)]
struct Preset {
    key: String,
    spec: PresetSpec,
}

#[derive(Deserialize)]
struct PresetSpec {
    aggregation: String,
}

/// `validate_benchmark_definition`
async fn known(
    ctx: &Ctx,
    db: &mut PgConnection,
    codes: &[String],
    rows: bool,
    split: Option<&str>,
) -> Result<(), Stop> {
    const OWN: Stop = Stop::Forward("an indicator, a filter or a split whose definition Python reads");
    if rows || split.is_some_and(|split| !SPLITS.contains(&split)) {
        return Err(OWN);
    }
    let presets = ctx.registry::<Vec<Preset>>("answers/bi_dashboards/performance_presets.json")?;
    for code in codes {
        match presets.iter().find(|preset| preset.key == *code) {
            Some(preset) if preset.spec.aggregation == "top_by" => return Err(OWN),
            Some(_) => {}
            None => {
                let defined: bool = sqlx::query_scalar(
                    "SELECT EXISTS (SELECT 1 FROM oe_bi_dashboards_kpi_definition WHERE code = $1 \
                     AND coalesce(spec_json::text, '{}') <> '{}')",
                )
                .bind(code)
                .fetch_one(&mut *db)
                .await?;
                if defined {
                    return Err(OWN);
                }
                let detail = json!({"error": "unknown_kpi", "path": "kpis", "value": code});
                return Err(refusal(StatusCode::UNPROCESSABLE_ENTITY, detail));
            }
        }
    }
    Ok(())
}

/// A set of the caller, locked.
async fn own(db: &mut PgConnection, id: &str, user: &Principal) -> Result<Option<Set>, Stop> {
    let row: Option<SetRow> = sqlx::query_as(concat!(
        "SELECT b.id, b.name, b.description, b.owner_user_id, b.scope, b.kpis_json::text AS kpis, \
         b.cohort_json::text AS cohort, b.statistic, b.min_projects, b.min_records, b.convert_units, b.split_by, \
         b.reporting_currency, true AS is_owner, ",
        moment!("b.created_at"),
        " AS created, ",
        moment!("b.updated_at"),
        " AS updated FROM oe_bi_dashboards_benchmark_set b WHERE b.id = $1 AND b.owner_user_id = $2 FOR UPDATE"
    ))
    .bind(id)
    .bind(&user.id)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    row.map(set).transpose()
}

fn dumped(cohort: &Cohort) -> Result<String, Stop> {
    let value = serde_json::to_value(cohort).map_err(|_| Stop::Forward("a cohort that cannot be written"))?;
    Ok(json::dumps(&value))
}

pub struct NewSet {
    name: String,
    description: String,
    scope: String,
    kpis: Vec<String>,
    cohort: Cohort,
    statistic: String,
    min_projects: i32,
    min_records: i32,
    convert_units: bool,
    split_by: Option<String>,
    currency: Option<String>,
}

impl Input for NewSet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&FIELDS)?;
        let filled = |value: &Value| value.as_str().is_some_and(|text| !text.is_empty());
        Ok(Self {
            name: fields.get("name", name)?.required()?,
            description: fields.get("description", text(0, 4000))?.or(String::new())?,
            scope: fields.get("scope", one_of(&["personal", "shared"]))?.or("personal".to_owned())?,
            kpis: fields.get("kpis", indicators)?.required()?,
            cohort: fields.get("cohort", cohort)?.or(Cohort::default())?,
            statistic: fields.get("statistic", one_of(&["weighted", "mean", "median"]))?.or("weighted".to_owned())?,
            min_projects: fields.get("min_projects", least(500))?.or(3)?,
            min_records: fields.get("min_records", least(1_000_000))?.or(0)?,
            convert_units: fields.get("convert_units", flag)?.or(true)?,
            split_by: fields.get("split_by", |value| split(value).filter(|_| filled(value)))?.optional().flatten(),
            currency: fields
                .get("reporting_currency", |value| currency(value).filter(|_| filled(value)))?
                .optional()
                .flatten(),
        })
    }
}

async fn create_set(ctx: Ctx, user: Principal, new: NewSet, mut change: Change) -> Result<Written, Stop> {
    known(&ctx, change.db(), &new.kpis, !new.cohort.row_filters.is_empty(), new.split_by.as_deref()).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_bi_dashboards_benchmark_set (id, created_at, updated_at, name, description, owner_user_id, \
         scope, kpis_json, cohort_json, statistic, min_projects, min_records, convert_units, split_by, \
         reporting_currency) SELECT $1, now, now, $2, $3, $4, $5, $6::text::json, $7::text::json, $8, $9, $10, $11, \
         $12, $13 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&user.id)
    .bind(&new.scope)
    .bind(json::dumps(&json!(new.kpis)))
    .bind(dumped(&new.cohort)?)
    .bind(&new.statistic)
    .bind(new.min_projects)
    .bind(new.min_records)
    .bind(new.convert_units)
    .bind(new.split_by.as_deref())
    .bind(new.currency.as_deref())
    .execute(change.db())
    .await?;
    let row = own(change.db(), &id, &user).await?.ok_or(Stop::Forward("a set that is gone at once"))?;
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply))
}

/// A `null` changes nothing; an empty text clears the split or the currency.
pub struct SetChange {
    name: Option<String>,
    description: Option<String>,
    scope: Option<String>,
    kpis: Option<Vec<String>>,
    cohort: Option<Cohort>,
    statistic: Option<String>,
    min_projects: Option<i32>,
    min_records: Option<i32>,
    convert_units: Option<bool>,
    split_by: Option<Option<String>>,
    currency: Option<Option<String>>,
}

impl Input for SetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&FIELDS)?;
        Ok(Self {
            name: fields.get("name", name)?.optional(),
            description: fields.get("description", text(0, 4000))?.optional(),
            scope: fields.get("scope", one_of(&["personal", "shared"]))?.optional(),
            kpis: fields.get("kpis", indicators)?.optional(),
            cohort: fields.get("cohort", cohort)?.optional(),
            statistic: fields.get("statistic", one_of(&["weighted", "mean", "median"]))?.optional(),
            min_projects: fields.get("min_projects", least(500))?.optional(),
            min_records: fields.get("min_records", least(1_000_000))?.optional(),
            convert_units: fields.get("convert_units", flag)?.optional(),
            split_by: fields.get("split_by", split)?.optional(),
            currency: fields.get("reporting_currency", currency)?.optional(),
        })
    }
}

async fn update_set(ctx: Ctx, user: Principal, sent: SetChange, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("set_id")?;
    let mut row = own(change.db(), id, &user).await?.ok_or_else(|| missing("Benchmark set not found"))?;
    known(
        &ctx,
        change.db(),
        sent.kpis.as_ref().unwrap_or(&row.kpis),
        !sent.cohort.as_ref().unwrap_or(&row.cohort).row_filters.is_empty(),
        sent.split_by.as_ref().unwrap_or(&row.split_by).as_deref(),
    )
    .await?;
    let mut update = Update::new("oe_bi_dashboards_benchmark_set");
    for (column, old, new) in [
        ("name", &mut row.name, sent.name),
        ("description", &mut row.description, sent.description),
        ("scope", &mut row.scope, sent.scope),
        ("statistic", &mut row.statistic, sent.statistic),
    ] {
        if let Some(new) = new {
            update.set(column, &*old, new.clone());
            *old = new;
        }
    }
    for (column, old, new) in [
        ("min_projects", &mut row.min_projects, sent.min_projects),
        ("min_records", &mut row.min_records, sent.min_records),
    ] {
        if let Some(new) = new {
            update.set(column, &*old, new);
            *old = new;
        }
    }
    if let Some(convert) = sent.convert_units {
        update.set("convert_units", &row.convert_units, convert);
        row.convert_units = convert;
    }
    if let Some(kpis) = sent.kpis {
        if row.kpis != kpis {
            update.put("kpis_json", json::dumps(&json!(kpis)), "::text::json");
        }
        row.kpis = kpis;
    }
    if let Some(cohort) = sent.cohort {
        // The stored text may lack fields the cohort has by default, so it is compared as it lies there.
        let new = dumped(&cohort)?;
        let same: bool = sqlx::query_scalar(
            "SELECT cohort_json::jsonb = $2::text::jsonb FROM oe_bi_dashboards_benchmark_set WHERE id = $1",
        )
        .bind(id)
        .bind(&new)
        .fetch_one(change.db())
        .await?;
        if !same {
            update.put("cohort_json", new, "::text::json");
        }
        row.cohort = cohort;
    }
    for (column, old, new) in [
        ("split_by", &mut row.split_by, sent.split_by),
        ("reporting_currency", &mut row.reporting_currency, sent.currency),
    ] {
        if let Some(new) = new {
            update.set(column, &*old, new.clone());
            *old = new;
        }
    }
    if let Some(at) = update.run(id, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    Ok(answer(change, reply))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_fields_of_a_set() {
        assert_eq!(name(&json!(" Norm ")).unwrap(), "Norm");
        assert!(name(&json!("  ")).is_none());
        assert_eq!(indicators(&json!([" a ", "a", "", "b"])).unwrap(), ["a", "b"]);
        assert!(indicators(&json!([" "])).is_none());
        assert_eq!(currency(&json!("eur")).unwrap().as_deref(), Some("EUR"));
        assert_eq!(currency(&json!("")), Some(None));
        assert!(currency(&json!("EURO")).is_none());
        assert_eq!(split(&json!("region")).unwrap().as_deref(), Some("region"));
        assert!(split(&json!("classification.din276")).is_none());
        assert!(cohort(&json!([])).is_none());
        assert!(cohort(&json!({})).is_some());
    }
}
