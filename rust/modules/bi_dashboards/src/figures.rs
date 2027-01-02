//! Alert rules, the stored values of an indicator and the cohorts projects are compared with.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
    text::{day, is_id, py_strip},
};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sqlx::FromRow;

const SHAPE: Stop = Stop::Forward("a stored value of another shape");

/// The projects the caller may open: `$1` the caller, `$2` whether they are an administrator.
macro_rules! accessible {
    () => {
        "SELECT j.id FROM oe_projects_project j WHERE $2::bool OR j.owner_id = $1 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                     WHERE m.user_id = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1)"
    };
}

#[derive(FromRow, Serialize)]
struct Alert {
    id: Id,
    name: String,
    kpi_code: String,
    condition: String,
    threshold_value: String,
    threshold_unit: Option<String>,
    severity: String,
    scope_project_id: Option<Id>,
    recipients_json: Stored<Vec<Record>>,
    channels_json: Stored<Vec<String>>,
    throttle_seconds: i32,
    last_triggered_at: Option<String>,
    enabled: bool,
    expression_json: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const ALERTS: &str = concat!(
    "SELECT a.id, a.name, a.kpi_code, a.condition, a.threshold_value::text AS threshold_value, a.threshold_unit, ",
    "a.severity, a.scope_project_id, a.recipients_json::text AS recipients_json, ",
    "a.channels_json::text AS channels_json, a.throttle_seconds, ",
    moment!("a.last_triggered_at"),
    " AS last_triggered_at, a.enabled, a.expression_json::text AS expression_json, ",
    moment!("a.created_at"),
    " AS created_at, ",
    moment!("a.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_alert_rule a ORDER BY a.name"
);

/// The rules of no project, and those of projects open to the caller.
pub async fn alerts(ctx: Ctx, user: Principal) -> Outcome {
    let mut rows: Vec<Alert> = sqlx::query_as(ALERTS).fetch_all(&ctx.pool).await.map_err(failed)?;
    if !user.is_admin() {
        let mut open: HashMap<String, bool> = HashMap::new();
        for project in rows.iter().filter_map(|row| row.scope_project_id.as_ref()) {
            if !open.contains_key(&project.0) {
                let allowed = match projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await {
                    Ok(()) => true,
                    Err(Stop::Refuse(_)) => false,
                    Err(unsure) => return Err(unsure),
                };
                open.insert(project.0.clone(), allowed);
            }
        }
        rows.retain(|row| row.scope_project_id.as_ref().is_none_or(|project| open.get(&project.0) == Some(&true)));
    }
    Reply::json(&rows)
}

pub struct History<'a> {
    project_id: Option<&'a str>,
    boq_id: Option<&'a str>,
    limit: i64,
}

impl<'a> History<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            project_id: ask::id(ctx, "project_id")?,
            boq_id: ask::id(ctx, "boq_id")?,
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(24),
        })
    }
}

#[derive(FromRow, Serialize)]
struct Point {
    period_start: String,
    period_end: String,
    value: String,
    unit: String,
    source_record_count: i32,
}

#[derive(Serialize)]
struct Points<'a> {
    kpi_code: &'a str,
    history: Vec<Point>,
}

/// The newest values, oldest first. Without a project only those of the caller's projects.
pub async fn history(ctx: Ctx, user: Principal) -> Outcome {
    let kpi_code = ctx.word("code")?;
    let asked = History::read(&ctx)?;
    let mut project = asked.project_id.map(str::to_owned);
    if let Some(boq) = asked.boq_id {
        let owner: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_boq_boq WHERE id = $1")
            .bind(boq)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
        let owner = owner.ok_or(Stop::Forward("no such estimate, which Python says"))?;
        if project.is_some_and(|project| project != owner) {
            return Err(Stop::Forward("an estimate of another project, which Python says"));
        }
        project = Some(owner);
    }
    if let Some(project) = &project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let mut history: Vec<Point> = sqlx::query_as(concat!(
        "SELECT v.period_start::text AS period_start, v.period_end::text AS period_end, v.value::text AS value, \
         v.unit, v.source_record_count FROM oe_bi_dashboards_kpi_value v WHERE v.kpi_code = $3 \
         AND v.boq_id IS NOT DISTINCT FROM $4 AND CASE WHEN $5::text IS NOT NULL THEN v.project_id = $5 \
         ELSE $2::bool OR v.project_id IN (",
        accessible!(),
        ") END ORDER BY v.period_start DESC, v.computed_at DESC LIMIT $6"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(kpi_code)
    .bind(asked.boq_id)
    .bind(project)
    .bind(asked.limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    history.reverse();
    Reply::json(&Points { kpi_code, history })
}

/// The stored cohort. A field it does not know is Python's to refuse.
#[derive(Default, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct Cohort {
    project_ids: Vec<String>,
    exclude_project_ids: Vec<String>,
    clients: Vec<String>,
    regions: Vec<String>,
    project_types: Vec<String>,
    statuses: Vec<String>,
    pub(crate) row_filters: Vec<Record>,
    period_start: Option<String>,
    period_end: Option<String>,
}

pub(crate) fn once(values: Vec<String>) -> Vec<String> {
    let mut kept: Vec<String> = Vec::with_capacity(values.len());
    for value in values {
        if !kept.contains(&value) {
            kept.push(value);
        }
    }
    kept
}

impl Cohort {
    pub(crate) fn read(stored: Value) -> Result<Self, Stop> {
        if stored.is_null() || !oe_core::json::truthy(&stored) {
            return Ok(Self::default());
        }
        let mut cohort: Self = serde_json::from_value(stored).map_err(|_| SHAPE)?;
        for ids in [&mut cohort.project_ids, &mut cohort.exclude_project_ids] {
            if ids.len() > 500 || !ids.iter().all(|id| is_id(id)) {
                return Err(SHAPE);
            }
            *ids = once(std::mem::take(ids));
        }
        for values in [&mut cohort.clients, &mut cohort.regions, &mut cohort.project_types, &mut cohort.statuses] {
            if values.len() > 50 || values.iter().any(|value| py_strip(value).chars().count() > 255) {
                return Err(SHAPE);
            }
            let clean = values.iter().map(|value| py_strip(value).to_owned()).filter(|value| !value.is_empty());
            *values = once(clean.collect());
        }
        let days = [&cohort.period_start, &cohort.period_end];
        if days.iter().any(|text| text.as_deref().is_some_and(|text| day(text).is_none()))
            || matches!(days, [Some(start), Some(end)] if start > end)
            || cohort.row_filters.len() > 10
        {
            return Err(SHAPE);
        }
        Ok(cohort)
    }
}

#[derive(FromRow)]
pub(crate) struct SetRow {
    id: Id,
    name: String,
    description: String,
    owner_user_id: Option<Id>,
    scope: String,
    kpis: Stored<Option<Vec<String>>>,
    cohort: Stored<Value>,
    statistic: String,
    min_projects: i32,
    min_records: i32,
    convert_units: bool,
    split_by: Option<String>,
    reporting_currency: Option<String>,
    is_owner: bool,
    created: String,
    updated: String,
}

#[derive(Serialize)]
pub(crate) struct Set {
    id: Id,
    pub(crate) name: String,
    pub(crate) description: String,
    owner_user_id: Option<Id>,
    pub(crate) scope: String,
    pub(crate) kpis: Vec<String>,
    pub(crate) cohort: Cohort,
    pub(crate) statistic: String,
    pub(crate) min_projects: i32,
    pub(crate) min_records: i32,
    pub(crate) convert_units: bool,
    pub(crate) split_by: Option<String>,
    pub(crate) reporting_currency: Option<String>,
    is_owner: bool,
    created_at: String,
    pub(crate) updated_at: String,
}

pub(crate) fn set(row: SetRow) -> Result<Set, Stop> {
    Ok(Set {
        id: row.id,
        name: row.name,
        description: row.description,
        owner_user_id: row.owner_user_id,
        scope: row.scope,
        kpis: row.kpis.0.unwrap_or_default(),
        cohort: Cohort::read(row.cohort.0)?,
        statistic: row.statistic,
        min_projects: row.min_projects,
        min_records: row.min_records,
        convert_units: row.convert_units,
        split_by: row.split_by,
        reporting_currency: row.reporting_currency,
        is_owner: row.is_owner,
        created_at: row.created,
        updated_at: row.updated,
    })
}

/// The caller's own sets and the shared ones. `$1` is the caller.
macro_rules! visible_sets {
    ($tail:literal) => {
        concat!(
            "SELECT b.id, b.name, b.description, b.owner_user_id, b.scope, b.kpis_json::text AS kpis, ",
            "b.cohort_json::text AS cohort, b.statistic, b.min_projects, b.min_records, b.convert_units, b.split_by, ",
            "b.reporting_currency, b.owner_user_id IS NOT DISTINCT FROM $1 AS is_owner, ",
            moment!("b.created_at"),
            " AS created, ",
            moment!("b.updated_at"),
            " AS updated FROM oe_bi_dashboards_benchmark_set b WHERE (b.scope = 'shared' OR b.owner_user_id = $1) ",
            $tail
        )
    };
}

pub fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100)))
}

#[derive(Serialize)]
struct Sets {
    items: Vec<Set>,
    total: i64,
    offset: i64,
    limit: i64,
}

pub async fn benchmark_sets(ctx: Ctx, user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_bi_dashboards_benchmark_set b WHERE b.scope = 'shared' OR b.owner_user_id = $1",
    )
    .bind(&user.id)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let rows: Vec<SetRow> = sqlx::query_as(visible_sets!("ORDER BY b.name, b.created_at OFFSET $2 LIMIT $3"))
        .bind(&user.id)
        .bind(offset)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Sets { items: rows.into_iter().map(set).collect::<Result<_, _>>()?, total, offset, limit })
}

pub async fn benchmark_set(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<SetRow> = sqlx::query_as(visible_sets!("AND b.id = $2"))
        .bind(&user.id)
        .bind(ctx.id("set_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&set(row.ok_or(Stop::Forward("no such set, which Python says"))?)?)
}

/// `str.casefold` for Latin, Greek and Cyrillic; any other script with cases is left to Python.
fn folded(text: &str) -> Result<String, Stop> {
    let mut key = String::with_capacity(text.len());
    for c in text.chars() {
        let known = c.is_ascii()
            || matches!(c, '\u{c0}'..='\u{24f}' | '\u{386}'..='\u{3ce}' | '\u{400}'..='\u{52f}')
                && !matches!(c, '\u{149}' | '\u{17f}' | '\u{1f0}' | '\u{390}' | '\u{3b0}');
        match c {
            'ß' => key.push_str("ss"),
            'ς' => key.push('σ'),
            _ if known || !(c.is_lowercase() || c.is_uppercase()) => key.extend(c.to_lowercase()),
            _ => return Err(Stop::Forward("a script whose order Python knows")),
        }
    }
    Ok(key)
}

/// The words once, in the order of `sorted(values, key=str.casefold)`.
fn sorted(values: Vec<Option<String>>) -> Result<Vec<String>, Stop> {
    let words: std::collections::BTreeSet<String> = values
        .into_iter()
        .flatten()
        .map(|value| py_strip(&value).to_owned())
        .filter(|value| !value.is_empty())
        .collect();
    let mut keyed = words.into_iter().map(|word| Ok((folded(&word)?, word))).collect::<Result<Vec<_>, Stop>>()?;
    keyed.sort();
    if keyed.windows(2).any(|pair| pair[0].0 == pair[1].0) {
        return Err(Stop::Forward("words that differ in their case only have no order in Python"));
    }
    Ok(keyed.into_iter().map(|(_, word)| word).collect())
}

/// What a benchmark can be split by without reading the rows.
pub(crate) const SPLITS: [&str; 7] = ["client", "region", "project_type", "status", "phase", "country", "end_year"];

#[derive(FromRow)]
struct Traits {
    clients: Vec<Option<String>>,
    regions: Vec<Option<String>>,
    project_types: Vec<Option<String>>,
    statuses: Vec<Option<String>>,
}

#[derive(Serialize)]
struct Options {
    clients: Vec<String>,
    regions: Vec<String>,
    project_types: Vec<String>,
    statuses: Vec<String>,
    project_splits: [&'static str; 7],
}

/// What the caller's projects, without the archived ones, can be told apart by.
pub async fn cohort_options(ctx: Ctx, user: Principal) -> Outcome {
    let traits: Traits = sqlx::query_as(concat!(
        "SELECT coalesce(array_agg(DISTINCT p.client_id::text), '{}') AS clients, \
         coalesce(array_agg(DISTINCT p.region::text), '{}') AS regions, \
         coalesce(array_agg(DISTINCT p.project_type::text), '{}') AS project_types, \
         coalesce(array_agg(DISTINCT p.status::text), '{}') AS statuses \
         FROM oe_projects_project p WHERE p.status <> 'archived' AND p.id IN (",
        accessible!(),
        ")"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Options {
        clients: sorted(traits.clients)?,
        regions: sorted(traits.regions)?,
        project_types: sorted(traits.project_types)?,
        statuses: sorted(traits.statuses)?,
        project_splits: SPLITS,
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_cohort_is_cleaned() {
        let cohort = Cohort::read(json!({"regions": [" DE ", "", "DE", "FR"], "period_start": "2026-01-01"})).unwrap();
        assert_eq!(cohort.regions, ["DE", "FR"]);
        assert!(Cohort::read(Value::Null).unwrap().clients.is_empty());
        for bad in [json!({"other": 1}), json!({"project_ids": ["x"]}), json!({"period_end": "01.02.2026"})] {
            assert!(Cohort::read(bad).is_err());
        }
    }

    #[test]
    fn words_in_the_order_of_python() {
        let words = |all: &[&str]| sorted(all.iter().map(|word| Some((*word).to_owned())).collect());
        assert_eq!(words(&["b", "A", " c", "", "b"]).unwrap(), ["A", "b", "c"]);
        assert!(words(&["de", "DE"]).is_err());
        assert_eq!(folded("Straße").unwrap(), "strasse");
        assert!(folded("ﬁ").is_err());
    }
}
