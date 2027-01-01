//! The sessions of a project, what their source offers to group by, and the settings of one.

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written, ask,
    bill::Fx,
    body::{flag, list, one_of, record, text},
    json::dumps,
    num::{Num, sure},
    projects,
    stored::{Id, Record, alike, failed},
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    SESSION, SOURCES, STAGES, SessionRow, groups,
    labels::label,
    session_read,
    sources::{ORIGIN, Origin, Rows, number_in},
};

pub fn routes(module: Module) -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let seen = Access::NoProject { permission: None, reason: "the handler checks the project of the session" };
    let changed = Access::NoProject {
        permission: Some("match_elements.update"),
        reason: "the handler checks the project of the session",
    };
    let one = "/api/v1/match-elements/sessions/{session_id}";
    module
        .get("list_sessions", "/api/v1/match-elements/sessions", of_project, State::On, list_sessions)
        .get(
            "list_attribute_keys",
            "/api/v1/match-elements/sessions/{session_id}/attributes",
            seen,
            State::On,
            attributes,
        )
        .get("list_categories", "/api/v1/match-elements/sessions/{session_id}/categories", seen, State::On, categories)
        .write_body("update_session", Method::PATCH, one, changed, State::On, update)
        .write_body(
            "split_group",
            Method::POST,
            "/api/v1/match-elements/sessions/{session_id}/groups/split",
            changed,
            State::On,
            groups::split,
        )
        .write_body(
            "merge_groups",
            Method::POST,
            "/api/v1/match-elements/sessions/{session_id}/groups/merge",
            changed,
            State::On,
            groups::merge,
        )
        .write_body(
            "no_match",
            Method::POST,
            "/api/v1/match-elements/sessions/{session_id}/no-match",
            changed,
            State::On,
            groups::no_match,
        )
}

// The source of a session.

async fn rows(ctx: &Ctx, user: &Principal) -> Result<Rows, Stop> {
    let mut db = ctx.pool.acquire().await?;
    let origin: Option<Origin> = sqlx::query_as(ORIGIN).bind(ctx.id("session_id")?).fetch_optional(&mut *db).await?;
    let origin =
        origin.ok_or_else(|| Stop::from(Refusal::new(http::StatusCode::NOT_FOUND, "Match session not found")))?;
    projects::check(&ctx.pool, &origin.project_id, user, Rule::Shared).await?;
    if origin.of_model() {
        // local/access-3-20261230 asks for the folder rights on the model.
        return Err(Stop::Forward("a session of a model"));
    }
    Rows::read(&origin, &mut db).await
}

async fn attributes(ctx: Ctx, user: Principal) -> Outcome {
    let keys = rows(&ctx, &user).await?.attribute_keys();
    let keys: Vec<Value> = keys.into_iter().map(|key| json!({"key": key, "sample_values": []})).collect();
    Reply::json(&keys)
}

#[derive(Serialize)]
struct Category<'a> {
    category: &'a str,
    display_label: &'a str,
    trade: &'static str,
    is_subtractive: bool,
    count: usize,
}

async fn categories(ctx: Ctx, user: Principal) -> Outcome {
    let found = rows(&ctx, &user).await?.categories()?;
    let labels: Vec<_> = found.iter().map(|(name, _)| label(name)).collect();
    let found: Vec<Category<'_>> = found
        .iter()
        .zip(&labels)
        .map(|((category, count), label)| Category {
            category,
            display_label: &label.name,
            trade: label.trade,
            is_subtractive: label.subtractive,
            count: *count,
        })
        .collect();
    Reply::json(&found)
}

// The sessions of a project.

#[derive(sqlx::FromRow)]
struct Listed {
    id: Id,
    project_id: Id,
    name: Option<String>,
    source: String,
    last_active_at: Option<String>,
    created_at: String,
    is_archived: bool,
    groups: i64,
    confirmed: i64,
    applied: i64,
}

#[derive(Serialize)]
struct Summary {
    id: Id,
    project_id: Id,
    bim_model_id: Option<Id>,
    name: Option<String>,
    source: String,
    last_active_at: Option<String>,
    created_at: String,
    is_archived: bool,
    group_count: i64,
    confirmed_count: i64,
    applied_count: i64,
    total_value: String,
    currency: Option<String>,
}

const SESSIONS: &str = concat!(
    "SELECT t.id, t.project_id, t.name, t.source, ",
    oe_core::moment!("t.last_active_at"),
    " AS last_active_at, ",
    oe_core::moment!("t.created_at"),
    " AS created_at, t.is_archived, count(g.id) AS groups, ",
    "count(g.id) FILTER (WHERE g.status = 'confirmed') AS confirmed, ",
    "count(g.id) FILTER (WHERE g.status = 'applied') AS applied ",
    "FROM oe_match_elements_session t LEFT JOIN oe_match_elements_group g ON g.session_id = t.id ",
    "WHERE t.project_id = $1 AND ($2 OR NOT t.is_archived) GROUP BY t.id ",
    "ORDER BY t.last_active_at DESC NULLS LAST, t.created_at DESC LIMIT $3"
);

/// An applied group with the cost item it was given, as far as the user may see the item.
#[derive(sqlx::FromRow)]
struct Applied {
    session_id: String,
    quantities: String,
    chosen_unit: Option<String>,
    rate: Option<String>,
    currency: Option<String>,
    unit: Option<String>,
}

const APPLIED: &str = "SELECT g.session_id, g.quantities::text AS quantities, g.chosen_unit, c.rate, c.currency, c.unit \
     FROM oe_match_elements_group g JOIN oe_costs_item c ON c.id = g.chosen_candidate_id \
     WHERE g.session_id = ANY($1) AND g.status = 'applied' AND ($2 OR c.catalog_id IS NULL \
     OR c.catalog_id IN (SELECT id FROM oe_costs_catalog WHERE created_by = $3))";

async fn list_sessions(ctx: Ctx, user: Principal) -> Outcome {
    let archived = ask::flag(&ctx, "include_archived")?.unwrap_or(false);
    let limit = ask::whole(&ctx, "limit", 0, i64::from(i32::MAX))?.unwrap_or(50);
    let project = ctx.project()?;
    let modelled: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_match_elements_session WHERE project_id = $1 AND bim_model_id IS NOT NULL)",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await?;
    if modelled {
        // local/access-3-20261230 leaves out the sessions over models the user may not see.
        return Err(Stop::Forward("a project with sessions of a model"));
    }
    let sessions: Vec<Listed> =
        sqlx::query_as(SESSIONS).bind(project).bind(archived).bind(limit).fetch_all(&ctx.pool).await.map_err(failed)?;
    if sessions.iter().any(|session| !SOURCES.contains(&session.source.as_str())) {
        return Err(Stop::Forward("a session that Python refuses"));
    }
    let mut totals = totals(&ctx, &user, project, &sessions).await?;
    let mut found = Vec::with_capacity(sessions.len());
    for session in sessions {
        let (total, currency) = totals.remove(&session.id.0).unwrap_or_default();
        found.push(Summary {
            id: session.id,
            project_id: session.project_id,
            bim_model_id: None,
            name: session.name,
            source: session.source,
            last_active_at: session.last_active_at,
            created_at: session.created_at,
            is_archived: session.is_archived,
            group_count: session.groups,
            confirmed_count: session.confirmed,
            applied_count: session.applied,
            total_value: total.round(2)?.to_string(),
            currency,
        });
    }
    Reply::json(&found)
}

type Totals = HashMap<String, (Num, Option<String>)>;

/// What the applied groups of each session come to, in the currency of the project.
async fn totals(ctx: &Ctx, user: &Principal, project: &str, sessions: &[Listed]) -> Result<Totals, Stop> {
    let mut totals = Totals::new();
    let ids: Vec<&str> = sessions.iter().filter(|one| one.applied > 0).map(|one| one.id.0.as_str()).collect();
    if ids.is_empty() {
        return Ok(totals);
    }
    let rows: Vec<Applied> =
        sqlx::query_as(APPLIED).bind(&ids).bind(user.is_admin()).bind(&user.id).fetch_all(&ctx.pool).await?;
    let (currency, rates): (Option<String>, Option<String>) =
        sqlx::query_as("SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_one(&ctx.pool)
            .await?;
    let base = py_strip(currency.as_deref().unwrap_or_default()).to_uppercase();
    if base.chars().count() > 3 {
        return Err(Stop::Forward("a currency that is no code"));
    }
    let fx = Fx::new(Some(&base), rates.as_deref())?;
    for row in rows {
        let code = row.currency.as_deref().unwrap_or_default().to_uppercase();
        if code != py_strip(&code) {
            return Err(Stop::Forward("a currency with space around it"));
        }
        let mut amount = value(&row)?;
        if !amount.is_zero() {
            // Without a rate the row is left out.
            let Some(factor) = fx.factor(&code)? else { continue };
            if !base.is_empty() && !code.is_empty() && code != base {
                amount = amount.times(factor)?;
            }
        }
        let (total, stamp) = totals.entry(row.session_id).or_default();
        *total = total.plus(amount)?;
        *stamp = [Some(base.clone()), stamp.take(), Some(code)].into_iter().flatten().find(|code| !code.is_empty());
    }
    Ok(totals)
}

/// Rate and quantity of an applied group, as applying it puts them into the bill.
fn value(row: &Applied) -> Result<Num, Stop> {
    let own = row.chosen_unit.as_deref().unwrap_or_default();
    let (many, unit) = multiple(row.unit.as_deref().filter(|unit| !unit.is_empty()).unwrap_or(own))?;
    let mut rate = Num::of_float(number_in(row.rate.as_deref())?)?.over(Num::of_float(many)?)?;
    if let (Some(own), Some(unit)) = (dimension(own), dimension(unit)) {
        if own != unit {
            rate = Num::ZERO;
        }
    }
    let quantities: Value =
        serde_json::from_str(&row.quantities).map_err(|_| Stop::Forward("quantities of another shape"))?;
    let (name, divisor) = match own {
        "m3" => ("volume_m3", 1.0),
        "m2" => ("area_m2", 1.0),
        "m" => ("length_m", 1.0),
        "kg" => ("mass_kg", 1.0),
        "t" => ("mass_kg", 1000.0),
        _ => ("count", 1.0),
    };
    let quantity = match quantities.get(name) {
        None => 0.0,
        Some(Value::Number(number)) => number.as_f64().ok_or(Stop::Forward("a quantity without an end"))?,
        Some(_) => return Err(Stop::Forward("a quantity that is no number")),
    };
    rate.times(Num::of_float(quantity / divisor)?)
}

/// `_split_unit_multiplier`: "100 m3" is a hundred times "m3".
fn multiple(unit: &str) -> Result<(f64, &str), Stop> {
    let unit = py_strip(unit);
    let Some((first, rest)) = unit.split_once(crate::labels::is_space) else { return Ok((1.0, unit)) };
    let number = first.replace(',', ".");
    if number.contains('_') || number.chars().any(|sign| !sign.is_ascii() && sign.is_numeric()) {
        return Err(Stop::Forward("a number in another spelling"));
    }
    match number.parse::<f64>() {
        Ok(number) if number > 0.0 => Ok((sure(number)?, py_strip(rest))),
        _ => Ok((1.0, unit)),
    }
}

/// What a unit measures, over `_UNIT_LOCALE_MAP` and `_DIMENSION_GROUP`.
fn dimension(unit: &str) -> Option<&'static str> {
    let unit = py_strip(unit).to_lowercase().replace('\u{b2}', "2").replace('\u{b3}', "3").replace('^', "");
    Some(match unit.as_str() {
        "m"
        | "\u{43c}"
        | "\u{43c}."
        | "\u{43f}\u{43e}\u{433}.\u{43c}"
        | "\u{43f}\u{43e}\u{433}. \u{43c}"
        | "\u{43f}.\u{43c}"
        | "\u{43f}\u{43c}"
        | "ml"
        | "lm"
        | "lf" => "length",
        "m2" | "\u{43c}2" | "sf" | "sq.ft" | "sqft" => "area",
        "m3" | "\u{43c}3" | "cy" | "cuyd" => "volume",
        "kg" | "t" | "\u{442}" | "\u{43a}\u{433}" | "\u{433}" | "tn" | "tonne" => "mass",
        "pcs"
        | "\u{448}\u{442}"
        | "\u{448}\u{442}."
        | "\u{448}\u{442}\u{443}\u{43a}"
        | "\u{431}\u{440}\u{43e}\u{439}"
        | "\u{431}\u{440}\u{43e}\u{44f}"
        | "\u{431}\u{440}"
        | "\u{431}\u{440}."
        | "\u{441}\u{442}\u{44b}\u{43a}"
        | "\u{441}\u{432}\u{44a}\u{440}\u{437}\u{432}\u{430}\u{43d}\u{435}"
        | "stk"
        | "stk."
        | "st\u{fc}ck"
        | "st"
        | "ud"
        | "ud."
        | "u"
        | "uni"
        | "ea"
        | "each"
        | "no"
        | "no."
        | "nr" => "count",
        "h" => "time",
        "\u{43a}\u{43e}\u{43c}\u{43f}\u{43b}\u{435}\u{43a}\u{442}"
        | "\u{43a}\u{43e}\u{43c}\u{43f}\u{43b}"
        | "\u{43a}\u{43e}\u{43c}\u{43f}\u{43b}."
        | "\u{43a}\u{43e}\u{43c}\u{43f}\u{43b}\u{435}\u{43a}\u{442}\u{435}\u{43d}"
        | "lsum"
        | "ls" => "lsum",
        _ => return None,
    })
}

// A change of the settings.

pub struct Patch {
    name: Option<String>,
    group_by: Option<Vec<String>>,
    filters: Option<Record>,
    excluded: Option<Vec<String>>,
    threshold: Option<String>,
    net: Option<bool>,
    catalogue: Option<String>,
    archived: Option<bool>,
    stage: Option<Option<String>>,
}

/// `str(float)` of a share, where it fits its column.
fn threshold(value: &Value) -> Option<String> {
    let number = value.as_f64().filter(|number| *number == 0.0 || (1e-4..=1.0).contains(number))?;
    Some(format!("{:?}", number.abs())).filter(|text| text.len() <= 10)
}

fn lists(value: &Value) -> Option<Record> {
    record(value).filter(|lists| lists.values().all(|list| list.is_array() && alike(list)))
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let any = || text(0, usize::MAX);
        if fields.get("bim_model_id", |_| Some(()))?.optional().is_some() {
            // local/access-3-20261230 asks for the folder rights on the model.
            return Err(Stop::Forward("a model for the session"));
        }
        Ok(Self {
            name: fields.get("name", text(0, 255))?.optional(),
            group_by: fields.get("group_by", list(0, usize::MAX, any()))?.optional(),
            filters: fields.get("filters", lists)?.optional(),
            excluded: fields.get("excluded_categories", list(0, usize::MAX, any()))?.optional(),
            threshold: fields.get("auto_confirm_threshold", threshold)?.optional(),
            net: fields.get("use_net_quantities", flag)?.optional(),
            catalogue: fields.get("catalogue_id", any())?.optional(),
            archived: fields.get("is_archived", flag)?.optional(),
            stage: fields.get("construction_stage", one_of(&STAGES))?.sent(),
        })
    }
}

/// An id in the spelling of the column, or nothing for the name of a region.
fn catalogue_id(text: &str) -> Result<Option<String>, Stop> {
    let lower = text.to_lowercase();
    if is_id(&lower) {
        return Ok(Some(lower));
    }
    let bare = lower.replace("urn:", "").replace("uuid:", "").replace(['-', '{', '}'], "");
    if bare.chars().count() == 32 && !bare.chars().any(|sign| sign.is_ascii_alphabetic() && !sign.is_ascii_hexdigit()) {
        return Err(Stop::Forward("an id in another spelling"));
    }
    Ok(None)
}

async fn update(ctx: Ctx, user: Principal, sent: Patch, mut change: Change) -> Result<Written, Stop> {
    let (id, origin) = groups::session(&ctx, &user, &mut change).await?;
    let regroup = sent.group_by.is_some() || sent.filters.is_some() || sent.excluded.is_some() || sent.net.is_some();
    let mut update = Update::new("oe_match_elements_session");
    if let Some(name) = sent.name {
        update.put("name", name, "");
    }
    if let Some(fields) = sent.group_by {
        update.put("group_by", dumps(&json!(fields)), "::text::json");
    }
    if let Some(filters) = sent.filters {
        update.put("filters", dumps(&Value::Object(filters)), "::text::json");
    }
    if let Some(excluded) = sent.excluded {
        update.put("excluded_categories", dumps(&json!(excluded)), "::text::json");
    }
    if let Some(threshold) = sent.threshold {
        update.put("auto_confirm_threshold", threshold, "");
    }
    if let Some(net) = sent.net {
        update.put("use_net_quantities", net, "");
    }
    if let Some(catalogue) = sent.catalogue {
        let shape = Stop::Forward("metadata of another shape");
        let mut metadata = match serde_json::from_str(&origin.metadata) {
            Ok(Value::Object(fields)) => fields,
            Ok(Value::Null) => Map::new(),
            _ => return Err(shape),
        };
        metadata.shift_remove("catalogue_region");
        let column = catalogue_id(&catalogue)?;
        if column.is_none() && !catalogue.is_empty() {
            metadata.insert("catalogue_region".to_owned(), catalogue.into());
        }
        let metadata = Value::Object(metadata);
        if !alike(&metadata) {
            return Err(shape);
        }
        update.put("catalogue_id", column, "");
        update.put("metadata", dumps(&metadata), "::text::json");
    }
    if let Some(archived) = sent.archived {
        update.put("is_archived", archived, "");
    }
    if let Some(stage) = sent.stage {
        update.put("construction_stage", stage, "");
    }
    let now: String = sqlx::query_scalar("SELECT clock_timestamp()::text").fetch_one(change.db()).await?;
    update.put("last_active_at", now, "::text::timestamptz");
    update.run(&id, change.db()).await?;
    if regroup {
        let origin: Origin = sqlx::query_as(ORIGIN).bind(&id).fetch_one(change.db()).await?;
        groups::rebuild(&id, &origin, change.db()).await?;
    }
    let row: SessionRow = sqlx::query_as(SESSION).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = session_read(row)?;
    let history = History::Silent("matching keeps no history here");
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_units() {
        assert!(matches!(multiple("100 \u{43c}3"), Ok((many, "\u{43c}3")) if many == 100.0));
        assert!(matches!(multiple("sq ft"), Ok((many, "sq ft")) if many == 1.0));
        assert_eq!(dimension(" \u{43c}\u{b3} "), Some("volume"));
        assert_eq!(dimension("Stk."), Some("count"));
        assert_eq!(dimension("barrel"), None);
    }
}
