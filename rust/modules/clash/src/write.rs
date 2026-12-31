//! Run and profile removal, profiles, coordination rules, watching and suppression. A request Python
//! refuses is left to Python, which words the refusal.

use std::collections::{BTreeMap, BTreeSet};

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{flag, list, one_of, text, whole},
    json::dumps,
    moment, new_id, projects,
    stored::{alike, failed, plain},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{Issue, issue_rows};

const MODES: [&str; 4] = ["cross_discipline", "all", "selected", "selection_sets"];
const TYPES: [&str; 3] = ["hard", "clearance", "both"];
const REFUSED: Stop = Stop::Forward("Python words this refusal");
const OTHER: Stop = Stop::Forward("a stored value of another shape");

pub(crate) fn routes(module: Module) -> Module {
    let project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let issue =
        Access::NoProject { permission: Some("clash.update"), reason: "the handler checks the project of the issue" };
    let run = "/api/v1/clash/projects/{project_id}/runs/{run_id}";
    let profiles = "/api/v1/clash/projects/{project_id}/profiles";
    let profile = "/api/v1/clash/projects/{project_id}/profiles/{profile_id}";
    let watched = "/api/v1/clash/projects/{project_id}/runs/{run_id}/results/{result_id}/watch";
    module
        .write("delete_run", Method::DELETE, run, project("clash.delete"), State::On, delete_run)
        .write_body("create_profile", Method::POST, profiles, project("clash.create"), State::On, create_profile)
        .write_body("update_profile", Method::PATCH, profile, project("clash.update"), State::On, update_profile)
        .write("delete_profile", Method::DELETE, profile, project("clash.delete"), State::On, delete_profile)
        .write("watch_result", Method::POST, watched, project("clash.update"), State::On, watch)
        .write("unwatch_result", Method::DELETE, watched, project("clash.update"), State::On, unwatch)
        .write_body(
            "apply_rule_suggestion",
            Method::POST,
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/apply-rule-suggestion",
            project("clash.manage_rules"),
            State::On,
            apply_rule,
        )
        .write_body(
            "replace_rules",
            Method::PATCH,
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/rules",
            project("clash.manage_rules"),
            State::On,
            replace_rules,
        )
        .write_body(
            "suppress_issue",
            Method::POST,
            "/api/v1/clash/issues/{issue_id}/suppress",
            issue,
            State::On,
            suppress,
        )
        .write(
            "unsuppress_issue",
            Method::POST,
            "/api/v1/clash/issues/{issue_id}/unsuppress",
            issue,
            State::On,
            unsuppress,
        )
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("clash detection keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

// ── Stored shapes ────────────────────────────────────────────────────────────

/// `float` with `ge=0` and an upper bound.
fn float(most: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|number| (0.0..=most).contains(number) && plain(*number))
}

#[derive(Serialize)]
struct PairRule {
    id: String,
    discipline_a: String,
    discipline_b: String,
    tolerance_m: f64,
    severity_override: Option<String>,
    enabled: bool,
}

/// `ClashRule`, its defaults filled in.
fn rule(value: &Value) -> Option<PairRule> {
    let fields = value.as_object()?;
    let word = |name: &str, most: usize| fields.get(name).and_then(text(0, most));
    Some(PairRule {
        id: word("id", 64)?,
        discipline_a: word("discipline_a", 64)?,
        discipline_b: word("discipline_b", 64)?,
        tolerance_m: fields.get("tolerance_m").and_then(float(10.0))?,
        severity_override: match fields.get("severity_override") {
            None | Some(Value::Null) => None,
            Some(value) => Some(text(0, 16)(value)?),
        },
        enabled: fields.get("enabled").map_or(Some(true), flag)?,
    })
}

#[derive(Serialize)]
struct Selection {
    disciplines: Vec<String>,
    element_types: Vec<String>,
    categories: Vec<String>,
    ifc_entities: Vec<String>,
    properties: Map<String, Value>,
}

fn texts(most: usize) -> impl Fn(&Value) -> Option<Vec<String>> {
    move |value| list(0, most, |item: &Value| item.as_str().map(str::to_owned))(value)
}

/// `ClashSelectionSet`
fn selection(value: &Value) -> Option<Selection> {
    let fields = value.as_object()?;
    let chips = |name: &str, most| fields.get(name).map_or_else(|| Some(Vec::new()), texts(most));
    let properties = match fields.get("properties") {
        None => Map::new(),
        Some(value) => {
            let map = value.as_object()?;
            map.values().all(|values| texts(usize::MAX)(values).is_some()).then(|| map.clone())?
        }
    };
    Some(Selection {
        disciplines: chips("disciplines", 200)?,
        element_types: chips("element_types", 2000)?,
        categories: chips("categories", 2000)?,
        ifc_entities: chips("ifc_entities", 2000)?,
        properties,
    })
}

type Pairs = Vec<Vec<String>>;

fn pairs(value: &Value) -> Option<Pairs> {
    value.as_array()?.iter().map(texts(usize::MAX)).collect()
}

fn rules(value: &Value) -> Option<Vec<PairRule>> {
    value.as_array().filter(|items| items.len() <= 500)?.iter().map(rule).collect()
}

fn as_value<T: Serialize>(value: &T) -> Result<Value, Stop> {
    serde_json::to_value(value).map_err(|_| OTHER)
}

/// A stored JSON column, as long as both sides read it alike.
fn stored(text: Option<&str>) -> Result<Value, Stop> {
    let Some(text) = text else { return Ok(Value::Null) };
    serde_json::from_str(text).ok().filter(alike).ok_or(OTHER)
}

/// A stored value in the shape the answer has, or `null`.
fn shaped<T: Serialize>(value: &Value, read: impl Fn(&Value) -> Option<T>) -> Result<Value, Stop> {
    if value.is_null() {
        return Ok(Value::Null);
    }
    as_value(&read(value).ok_or(OTHER)?)
}

// ── Runs ─────────────────────────────────────────────────────────────────────

/// The run of the path, locked, with the two columns the changes read.
async fn run_of(ctx: &Ctx, change: &mut Change) -> Result<(String, String, String), Stop> {
    let run = ctx.id("run_id")?;
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT rules::text, summary::text FROM oe_clash_run WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(run)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    let (rules, summary) = found.ok_or(REFUSED)?;
    Ok((run.to_owned(), rules, summary))
}

async fn delete_run(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (run, ..) = run_of(&ctx, &mut change).await?;
    // The database removes its clashes, clusters and the issues it was the first or last to see.
    sqlx::query("DELETE FROM oe_clash_run WHERE id = $1").bind(run).execute(change.db()).await?;
    done(change, Reply::nothing())
}

struct Replaced(Vec<PairRule>);

impl Input for Replaced {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("rules", rules)?.or(Vec::new())?))
    }
}

async fn replace_rules(ctx: Ctx, _: Principal, new: Replaced, mut change: Change) -> Result<Written, Stop> {
    let (run, held, _) = run_of(&ctx, &mut change).await?;
    let rules = as_value(&new.0)?;
    if stored(Some(&held))? != rules {
        let mut update = Update::new("oe_clash_run");
        update.put("rules", dumps(&rules), "::text::json");
        update.run(&run, change.db()).await?;
    }
    let reply = Reply::json(&new.0)?;
    done(change, reply)
}

struct Suggested {
    a: String,
    b: String,
    tolerance: f64,
}

impl Input for Suggested {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let a = fields.get("discipline_a", text(1, 64))?.required()?;
        let b = fields.get("discipline_b", text(1, 64))?.required()?;
        let tolerance = fields.get("tolerance_m", float(10.0))?.required()?;
        let (a, b) = (py_strip(&a).to_owned(), py_strip(&b).to_owned());
        if a.is_empty() || b.is_empty() {
            return Err(REFUSED);
        }
        Ok(Self { a, b, tolerance })
    }
}

/// Two disciplines whichever way round.
fn pair(a: &str, b: &str) -> (String, String) {
    let (a, b) = (py_strip(a).to_lowercase(), py_strip(b).to_lowercase());
    if a <= b { (a, b) } else { (b, a) }
}

#[derive(sqlx::FromRow)]
struct Found {
    id: String,
    clash_type: String,
    a_discipline: String,
    b_discipline: String,
    penetration_m: f64,
    status: String,
    severity: String,
    a_storey: Option<i32>,
    b_storey: Option<i32>,
    history: String,
}

const OPEN: [&str; 3] = ["new", "active", "reviewed"];

#[derive(Default, Clone, Copy)]
struct Cell {
    count: i64,
    open: i64,
}

impl Cell {
    fn add(&mut self, open: bool) {
        self.count += 1;
        self.open += i64::from(open);
    }
}

fn add_one(counts: &mut Map<String, Value>, key: &str) {
    let count = counts.get(key).and_then(Value::as_i64).unwrap_or(0);
    counts.insert(key.to_owned(), Value::from(count + 1));
}

fn matrix<K: Serialize>(cells: &BTreeMap<(K, K), Cell>) -> Vec<Value> {
    cells.iter().map(|((a, b), cell)| json!({"a": a, "b": b, "count": cell.count, "open_count": cell.open})).collect()
}

/// `_build_summary`
fn summary(rows: &[Found]) -> Value {
    let mut disciplines = BTreeSet::new();
    let mut cells: BTreeMap<(&str, &str), Cell> = BTreeMap::new();
    let mut storeys = BTreeSet::new();
    let mut levels: BTreeMap<(i32, i32), Cell> = BTreeMap::new();
    let (mut by_status, mut by_type, mut by_severity) = (Map::new(), Map::new(), Map::new());
    for severity in ["critical", "high", "medium", "low"] {
        by_severity.insert(severity.to_owned(), Value::from(0));
    }
    let named = |name: &str| if name.is_empty() { "Unassigned".to_owned() } else { name.to_owned() };
    let names: Vec<(String, String)> = rows
        .iter()
        .map(|row| {
            let (a, b) = (named(&row.a_discipline), named(&row.b_discipline));
            if a <= b { (a, b) } else { (b, a) }
        })
        .collect();
    for (row, (a, b)) in rows.iter().zip(&names) {
        disciplines.insert(a.as_str());
        disciplines.insert(b.as_str());
        let open = OPEN.contains(&row.status.as_str());
        cells.entry((a, b)).or_default().add(open);
        add_one(&mut by_status, &row.status);
        add_one(&mut by_type, &row.clash_type);
        add_one(&mut by_severity, if row.severity.is_empty() { "medium" } else { &row.severity });
        if let (Some(a), Some(b)) = (row.a_storey, row.b_storey) {
            let (low, high) = if a <= b { (a, b) } else { (b, a) };
            storeys.insert(low);
            storeys.insert(high);
            levels.entry((low, high)).or_default().add(open);
        }
    }
    json!({
        "disciplines": disciplines,
        "matrix": matrix(&cells),
        "storeys": storeys,
        "level_matrix": matrix(&levels),
        "by_status": by_status,
        "by_type": by_type,
        "by_severity": by_severity,
    })
}

const HISTORY_NOW: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
     'YYYY-MM-DD\"T\"HH24:MI:SS.US+00:00'), '.000000+', '+')";

async fn apply_rule(ctx: Ctx, user: Principal, new: Suggested, mut change: Change) -> Result<Written, Stop> {
    let (run, held, held_summary) = run_of(&ctx, &mut change).await?;
    let held = stored(Some(&held))?;
    let existing = held.as_array().filter(|rules| rules.iter().all(Value::is_object)).ok_or(OTHER)?;
    let wanted = pair(&new.a, &new.b);
    let mut already = false;
    for rule in existing {
        let side = |name: &str| match rule.get(name) {
            Some(Value::String(side)) => Ok(side.as_str()),
            None | Some(Value::Null) => Ok(""),
            Some(_) => Err(OTHER),
        };
        if pair(side("discipline_a")?, side("discipline_b")?) == wanted {
            already = true;
            break;
        }
    }
    let mut update = Update::new("oe_clash_run");
    if !already {
        let at: i64 = sqlx::query_scalar("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint")
            .fetch_one(change.db())
            .await?;
        let id: String = format!("sugg-{}-{}-{at}", new.a, new.b).chars().take(64).collect();
        let mut rules = existing.clone();
        rules.push(json!({
            "id": id,
            "discipline_a": new.a,
            "discipline_b": new.b,
            "tolerance_m": new.tolerance,
            "severity_override": null,
            "enabled": true,
        }));
        rules.truncate(500);
        let rules = Value::from(rules);
        if rules != held {
            update.put("rules", dumps(&rules), "::text::json");
        }
    }
    let mut rows: Vec<Found> = sqlx::query_as(
        "SELECT id, clash_type, a_discipline, b_discipline, penetration_m::float8 AS penetration_m, status, \
         severity, a_storey, b_storey, history::text AS history FROM oe_clash_result WHERE run_id = $1",
    )
    .bind(&run)
    .fetch_all(change.db())
    .await?;
    let mut affected = 0_i64;
    for row in &mut rows {
        if row.clash_type != "hard"
            || pair(&row.a_discipline, &row.b_discipline) != wanted
            || row.penetration_m > new.tolerance
            || row.status == "ignored"
        {
            continue;
        }
        let history = stored(Some(&row.history))?;
        let mut history = history.as_array().ok_or(OTHER)?.clone();
        let now: String = sqlx::query_scalar(HISTORY_NOW).fetch_one(change.db()).await?;
        history.push(json!({
            "ts": now,
            "actor": user.id,
            "field": "status",
            "before": row.status,
            "after": "ignored",
        }));
        let mut ignored = Update::new("oe_clash_result");
        ignored.put("history", dumps(&Value::from(history)), "::text::json");
        ignored.put("status", "ignored".to_owned(), "");
        ignored.run(&row.id, change.db()).await?;
        "ignored".clone_into(&mut row.status);
        affected += 1;
    }
    if affected > 0 || !already {
        let summary = summary(&rows);
        if stored(Some(&held_summary))? != summary {
            update.put("summary", dumps(&summary), "::text::json");
        }
    }
    update.run(&run, change.db()).await?;
    let reply = Reply::json(&json!({"rule_added": !already, "results_affected": affected}))?;
    done(change, reply)
}

async fn set_watch(ctx: Ctx, user: Principal, mut change: Change, watching: bool) -> Result<Written, Stop> {
    let (run, ..) = run_of(&ctx, &mut change).await?;
    let result = ctx.id("result_id")?;
    let held: Option<String> =
        sqlx::query_scalar("SELECT watchers::text FROM oe_clash_result WHERE id = $1 AND run_id = $2 FOR UPDATE")
            .bind(result)
            .bind(&run)
            .fetch_optional(change.db())
            .await?;
    let held: Vec<String> = serde_json::from_str(&held.ok_or(REFUSED)?).map_err(|_| OTHER)?;
    let mut watchers: Vec<String> = held.iter().filter(|watcher| !watcher.is_empty()).cloned().collect();
    if !watching {
        watchers.retain(|watcher| *watcher != user.id);
    } else if !watchers.contains(&user.id) {
        watchers.push(user.id.clone());
    }
    if watchers != held {
        let mut update = Update::new("oe_clash_result");
        update.put("watchers", dumps(&Value::from(watchers.clone())), "::text::json");
        update.run(result, change.db()).await?;
    }
    let reply = Reply::json(&json!({"watchers": watchers, "watching": watchers.contains(&user.id)}))?;
    done(change, reply)
}

async fn watch(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    set_watch(ctx, user, change, true).await
}

async fn unwatch(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    set_watch(ctx, user, change, false).await
}

// ── Profiles ─────────────────────────────────────────────────────────────────

/// What a request sends of a profile. `None` is not sent, `Some(None)` is `null`.
struct Sent {
    name: Option<String>,
    description: Option<Option<String>>,
    clash_type: Option<String>,
    ignore_same_model: Option<Option<bool>>,
    tolerance_m: Option<f64>,
    clearance_m: Option<f64>,
    mode: Option<String>,
    discipline_filter: Option<Option<Pairs>>,
    set_a: Option<Option<Selection>>,
    set_b: Option<Option<Selection>>,
    rules: Option<Option<Vec<PairRule>>>,
    spatial_grid_mm: Option<i64>,
}

/// A field whose `null` is Python's to answer.
fn valued<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(REFUSED),
        sent => Ok(sent.flatten()),
    }
}

impl Sent {
    fn of(fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: valued(fields.get("name", text(1, 255))?.sent())?,
            description: fields.get("description", text(0, 2000))?.sent(),
            // A name Python does not know is refused by it, so only the known ones pass.
            clash_type: valued(fields.get("clash_type", one_of(&TYPES))?.sent())?,
            ignore_same_model: fields.get("ignore_same_model", flag)?.sent(),
            tolerance_m: valued(fields.get("tolerance_m", float(10.0))?.sent())?,
            clearance_m: valued(fields.get("clearance_m", float(50.0))?.sent())?,
            mode: valued(fields.get("mode", one_of(&MODES))?.sent())?,
            discipline_filter: fields.get("discipline_filter", pairs)?.sent(),
            set_a: fields.get("set_a", selection)?.sent(),
            set_b: fields.get("set_b", selection)?.sent(),
            rules: fields.get("rules", rules)?.sent(),
            spatial_grid_mm: valued(fields.get("spatial_grid_mm", whole(100, 5000))?.sent())?,
        })
    }
}

/// `(value or "").strip() or None`
fn kept(value: Option<&str>) -> Option<String> {
    Some(py_strip(value.unwrap_or_default())).filter(|text| !text.is_empty()).map(str::to_owned)
}

struct NewProfile(Sent);

impl Input for NewProfile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = Sent::of(fields)?;
        // Only the three optional ones may be `null` when a profile is made.
        if sent.name.is_none() || matches!(sent.ignore_same_model, Some(None)) || matches!(sent.rules, Some(None)) {
            return Err(REFUSED);
        }
        Ok(Self(sent))
    }
}

struct Changed(Sent);

impl Input for Changed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(Sent::of(fields)?))
    }
}

#[derive(sqlx::FromRow)]
pub(crate) struct ProfileRow {
    id: String,
    project_id: String,
    name: String,
    description: Option<String>,
    clash_type: String,
    ignore_same_model: bool,
    tolerance_m: f64,
    clearance_m: f64,
    mode: String,
    discipline_filter: Option<String>,
    set_a: Option<String>,
    set_b: Option<String>,
    rules: String,
    spatial_grid_mm: i32,
    created_by: String,
    created_at: String,
    updated_at: String,
}

macro_rules! profile_row {
    ($rest:literal) => {
        concat!(
            "SELECT id, project_id, name, description, clash_type, ignore_same_model, ",
            "tolerance_m::float8 AS tolerance_m, clearance_m::float8 AS clearance_m, mode, ",
            "discipline_filter::text AS discipline_filter, set_a::text AS set_a, set_b::text AS set_b, ",
            "rules::text AS rules, spatial_grid_mm, created_by, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_clash_profile WHERE ",
            $rest
        )
    };
}

pub(crate) const PROFILE: &str = profile_row!("id = $1 AND project_id = $2");
const PROFILE_LOCKED: &str = profile_row!("id = $1 AND project_id = $2 FOR UPDATE");
pub(crate) const PROFILES: &str = profile_row!("project_id = $1 ORDER BY created_at DESC");

pub(crate) fn filter(column: Option<&str>) -> Result<Value, Stop> {
    shaped(&stored(column)?, pairs)
}

pub(crate) fn set(column: Option<&str>) -> Result<Value, Stop> {
    shaped(&stored(column)?, selection)
}

/// `_coerce_rules`, then `ClashRule` for each. What is no list is no rules.
pub(crate) fn rule_list(column: &str) -> Result<Value, Stop> {
    let value = stored(Some(column))?;
    if !value.is_array() {
        return Ok(Value::Array(Vec::new()));
    }
    shaped(&value, rules)
}

/// `ClashProfileRead`
pub(crate) fn shown(row: ProfileRow) -> Result<Value, Stop> {
    if !plain(row.tolerance_m) || !plain(row.clearance_m) {
        return Err(OTHER);
    }
    Ok(json!({
        "clash_type": row.clash_type,
        "ignore_same_model": row.ignore_same_model,
        "tolerance_m": row.tolerance_m,
        "clearance_m": row.clearance_m,
        "mode": row.mode,
        "discipline_filter": filter(row.discipline_filter.as_deref())?,
        "set_a": set(row.set_a.as_deref())?,
        "set_b": set(row.set_b.as_deref())?,
        "rules": shaped(&stored(Some(&row.rules))?, rules)?,
        "spatial_grid_mm": row.spatial_grid_mm,
        "id": row.id,
        "project_id": row.project_id,
        "name": row.name,
        "description": row.description,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }))
}

async fn profile_shown(id: &str, project: &str, change: &mut Change) -> Result<Value, Stop> {
    let row: ProfileRow =
        sqlx::query_as(PROFILE).bind(id).bind(project).fetch_one(change.db()).await.map_err(failed)?;
    shown(row)
}

async fn name_taken(project: &str, name: &str, but: &str, change: &mut Change) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_clash_profile WHERE project_id = $1 AND name = $2 AND id <> $3)",
    )
    .bind(project)
    .bind(name)
    .bind(but)
    .fetch_one(change.db())
    .await?)
}

/// The text a JSON column takes for a value or for Python's `None`, which it keeps as `null`.
fn column<T: Serialize>(value: Option<&T>) -> Result<String, Stop> {
    Ok(match value {
        Some(value) => dumps(&as_value(value)?),
        None => "null".to_owned(),
    })
}

fn grid(value: i64) -> Result<i32, Stop> {
    i32::try_from(value).map_err(|_| REFUSED)
}

async fn create_profile(ctx: Ctx, user: Principal, new: NewProfile, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let sent = new.0;
    let name = sent.name.as_deref().map(py_strip).filter(|name| !name.is_empty()).ok_or(REFUSED)?;
    let id = new_id();
    if name_taken(project, name, &id, &mut change).await? {
        return Err(REFUSED);
    }
    let rules = sent.rules.flatten().unwrap_or_default();
    sqlx::query(
        "INSERT INTO oe_clash_profile (id, created_at, updated_at, project_id, name, description, clash_type, \
         ignore_same_model, tolerance_m, clearance_m, mode, discipline_filter, set_a, set_b, rules, \
         spatial_grid_mm, created_by) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json, \
         $11::text::json, $12::text::json, $13::text::json, $14, $15 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(name)
    .bind(kept(sent.description.flatten().as_deref()))
    .bind(sent.clash_type.unwrap_or_else(|| "both".to_owned()))
    .bind(sent.ignore_same_model.flatten().unwrap_or(false))
    .bind(sent.tolerance_m.unwrap_or(0.01))
    .bind(sent.clearance_m.unwrap_or(0.0))
    .bind(sent.mode.unwrap_or_else(|| "cross_discipline".to_owned()))
    .bind(column(sent.discipline_filter.flatten().as_ref())?)
    .bind(column(sent.set_a.flatten().as_ref())?)
    .bind(column(sent.set_b.flatten().as_ref())?)
    .bind(dumps(&as_value(&rules)?))
    .bind(grid(sent.spatial_grid_mm.unwrap_or(500))?)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&profile_shown(&id, project, &mut change).await?)?;
    done(change, reply.created())
}

/// Put a JSON column when what it holds and what is sent differ.
fn put_json<T: Serialize>(
    update: &mut Update,
    name: &'static str,
    held: Option<&str>,
    sent: Option<&T>,
) -> Result<(), Stop> {
    let new = sent.map_or(Ok(Value::Null), as_value)?;
    if stored(held)? != new {
        update.put(name, column(sent)?, "::text::json");
    }
    Ok(())
}

async fn update_profile(ctx: Ctx, _: Principal, new: Changed, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("profile_id")?;
    let held: Option<ProfileRow> =
        sqlx::query_as(PROFILE_LOCKED).bind(id).bind(project).fetch_optional(change.db()).await.map_err(failed)?;
    let held = held.ok_or(REFUSED)?;
    let sent = new.0;
    let mut update = Update::new("oe_clash_profile");
    if let Some(name) = &sent.name {
        let name = py_strip(name);
        if name.is_empty() || name != held.name && name_taken(project, name, id, &mut change).await? {
            return Err(REFUSED);
        }
        update.set("name", &held.name, name.to_owned());
    }
    if let Some(description) = &sent.description {
        let description = kept(description.as_deref());
        if description != held.description {
            update.put("description", description, "");
        }
    }
    // Sending either of the two checks both, the stored one too.
    if (sent.mode.is_some() || sent.clash_type.is_some())
        && !(MODES.contains(&sent.mode.as_deref().unwrap_or(&held.mode))
            && TYPES.contains(&sent.clash_type.as_deref().unwrap_or(&held.clash_type)))
    {
        return Err(REFUSED);
    }
    if let Some(clash_type) = sent.clash_type {
        update.set("clash_type", &held.clash_type, clash_type);
    }
    if let Some(ignore) = sent.ignore_same_model {
        update.set("ignore_same_model", &held.ignore_same_model, ignore.unwrap_or(false));
    }
    if let Some(tolerance) = sent.tolerance_m {
        update.set("tolerance_m", &held.tolerance_m, tolerance);
    }
    if let Some(clearance) = sent.clearance_m {
        update.set("clearance_m", &held.clearance_m, clearance);
    }
    if let Some(mode) = sent.mode {
        update.set("mode", &held.mode, mode);
    }
    if let Some(filter) = &sent.discipline_filter {
        put_json(&mut update, "discipline_filter", held.discipline_filter.as_deref(), filter.as_ref())?;
    }
    if let Some(set) = &sent.set_a {
        put_json(&mut update, "set_a", held.set_a.as_deref(), set.as_ref())?;
    }
    if let Some(set) = &sent.set_b {
        put_json(&mut update, "set_b", held.set_b.as_deref(), set.as_ref())?;
    }
    if let Some(Some(rules)) = &sent.rules {
        put_json(&mut update, "rules", Some(&held.rules), Some(rules))?;
    }
    if let Some(spatial) = sent.spatial_grid_mm {
        update.set("spatial_grid_mm", &held.spatial_grid_mm, grid(spatial)?);
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&profile_shown(id, project, &mut change).await?)?;
    done(change, reply)
}

async fn delete_profile(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let removed = sqlx::query("DELETE FROM oe_clash_profile WHERE id = $1 AND project_id = $2")
        .bind(ctx.id("profile_id")?)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(REFUSED);
    }
    done(change, Reply::nothing())
}

// ── Suppression ──────────────────────────────────────────────────────────────

struct Target {
    id: String,
    project: String,
    signature: String,
}

/// The issue of the path, locked, if the user may open its project.
async fn issue_of(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Target, Stop> {
    let id = ctx.id("issue_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, signature_hash FROM oe_clash_issue WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, signature) = found.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    let signature = py_strip(&signature).to_owned();
    if signature.is_empty() {
        return Err(REFUSED);
    }
    Ok(Target { id: id.to_owned(), project, signature })
}

/// The status of the issue the signature names, which is this one unless its hash has blank ends.
async fn mark(issue: &Target, from: Option<&str>, to: &str, change: &mut Change) -> Result<(), Stop> {
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT id, status FROM oe_clash_issue WHERE project_id = $1 AND signature_hash = $2 FOR UPDATE",
    )
    .bind(&issue.project)
    .bind(&issue.signature)
    .fetch_optional(change.db())
    .await?;
    let Some((id, status)) = found else { return Ok(()) };
    if status != to && from.is_none_or(|from| from == status) {
        let mut update = Update::new("oe_clash_issue");
        update.put("status", to.to_owned(), "");
        update.run(&id, change.db()).await?;
    }
    Ok(())
}

async fn issue_shown(id: &str, change: &mut Change) -> Result<Reply, Stop> {
    let issue: Issue =
        sqlx::query_as(issue_rows!("0::bigint", "s.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    // Python cannot write an issue that has a due date, and its failure is for Python to answer.
    if issue.due_date.is_some() {
        return Err(Stop::Forward("an issue with a due date"));
    }
    Reply::json(&issue)
}

struct Reason(String);

impl Input for Reason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let reason = fields.get("reason", text(1, 500))?.required()?;
        let reason = py_strip(&reason);
        if reason.is_empty() { Err(REFUSED) } else { Ok(Self(reason.to_owned())) }
    }
}

async fn suppress(ctx: Ctx, user: Principal, new: Reason, mut change: Change) -> Result<Written, Stop> {
    let issue = issue_of(&ctx, &user, &mut change).await?;
    let held: Option<(String, String, Option<String>)> = sqlx::query_as(
        "SELECT id, reason, suppressed_by_user_id FROM oe_clash_suppression \
         WHERE project_id = $1 AND signature_hash = $2 FOR UPDATE",
    )
    .bind(&issue.project)
    .bind(&issue.signature)
    .fetch_optional(change.db())
    .await?;
    if let Some((id, reason, by)) = held {
        let mut update = Update::new("oe_clash_suppression");
        update.set("reason", &reason, new.0);
        if by.as_deref() != Some(user.id.as_str()) {
            update.put("suppressed_by_user_id", user.id.clone(), "");
        }
        update.run(&id, change.db()).await?;
    } else {
        sqlx::query(
            "INSERT INTO oe_clash_suppression (id, created_at, updated_at, project_id, signature_hash, reason, \
             suppressed_by_user_id) SELECT $1, t, t, $2, $3, $4, $5 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&issue.project)
        .bind(&issue.signature)
        .bind(&new.0)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    }
    mark(&issue, None, "ignored", &mut change).await?;
    let reply = issue_shown(&issue.id, &mut change).await?;
    done(change, reply)
}

async fn unsuppress(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let issue = issue_of(&ctx, &user, &mut change).await?;
    let removed = sqlx::query("DELETE FROM oe_clash_suppression WHERE project_id = $1 AND signature_hash = $2")
        .bind(&issue.project)
        .bind(&issue.signature)
        .execute(change.db())
        .await?;
    if removed.rows_affected() > 0 {
        mark(&issue, Some("ignored"), "persisted", &mut change).await?;
    }
    let reply = issue_shown(&issue.id, &mut change).await?;
    done(change, reply)
}
