//! The rule engine's stored rules, rulesets and runs. Everything belongs to the caller's own
//! tenant, which is the caller, `eac/router.py`. The list of block graphs carries a total
//! in a header, and the comparison of two runs is computed, so those stay in Python.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, json, moment, projects,
    stored::{Id, alike, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, Postgres, QueryBuilder};

mod aliases;
mod graph;
mod write;
mod write_more;

const MISSING: Stop = Stop::Forward("Python translates this refusal");
const KINDS: [&str; 5] = ["boq", "validation", "clash_matrix", "schedule_link", "mixed"];
const MODES: [&str; 4] = ["aggregate", "boolean", "clash", "issue"];

#[must_use]
pub fn module() -> Module {
    let read = Access::NoProject { permission: Some("eac.read"), reason: "the rows are the caller's own tenant" };
    let author = Access::NoProject { permission: Some("eac.write"), reason: "the handler checks the project sent" };
    let remove = Access::NoProject { permission: Some("eac.delete"), reason: "the rows are the caller's own tenant" };
    write_more::routes(Module::new("eac"))
        .get("list_rules", "/api/v1/eac/rules", read, State::On, rules)
        .get("get_rule", "/api/v1/eac/rules/{rule_id}", read, State::On, rule)
        .get("list_rulesets", "/api/v1/eac/rulesets", read, State::On, rulesets)
        .get("get_ruleset", "/api/v1/eac/rulesets/{ruleset_id}", read, State::On, ruleset)
        .get("list_runs", "/api/v1/eac/runs", read, State::On, runs)
        .get("get_run", "/api/v1/eac/runs/{run_id}", read, State::On, run)
        .get("list_run_results", "/api/v1/eac/runs/{run_id}/results", read, State::On, results)
        .get("get_run_status_endpoint", "/api/v1/eac/runs/{run_id}/status", read, State::On, status)
        .get("get_block_graph", "/api/v1/eac/graphs/{graph_id}", read, State::On, graph::one)
        .get("list_aliases_route", "/api/v1/eac/aliases", read, State::On, aliases::list)
        .get("get_alias_route", "/api/v1/eac/aliases/{alias_id}", read, State::On, aliases::one)
        .get("get_alias_usages_route", "/api/v1/eac/aliases/{alias_id}/usages", read, State::On, aliases::usages)
        .write_body("create_rule", Method::POST, "/api/v1/eac/rules", author, State::On, write::create_rule)
        .write_body("update_rule", Method::PUT, "/api/v1/eac/rules/{rule_id}", author, State::On, write::update_rule)
        .write("delete_rule", Method::DELETE, "/api/v1/eac/rules/{rule_id}", remove, State::On, write::delete_rule)
        .write_body("create_ruleset", Method::POST, "/api/v1/eac/rulesets", author, State::On, write::create_ruleset)
        .write_body(
            "update_ruleset",
            Method::PUT,
            "/api/v1/eac/rulesets/{ruleset_id}",
            author,
            State::On,
            write::update_ruleset,
        )
        .write(
            "delete_ruleset",
            Method::DELETE,
            "/api/v1/eac/rulesets/{ruleset_id}",
            remove,
            State::On,
            write::delete_ruleset,
        )
        .write(
            "delete_block_graph",
            Method::DELETE,
            "/api/v1/eac/graphs/{graph_id}",
            remove,
            State::On,
            write::delete_block_graph,
        )
}

/// The page asked for, with the bounds of the route.
fn cut(ctx: &Ctx, default: i64, most: i64) -> Result<(i64, i64), Stop> {
    let limit = ask::whole(ctx, "limit", 1, most)?.unwrap_or(default);
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((limit, offset))
}

/// The project a list is narrowed to, once the caller may see it.
async fn asked_project<'a>(ctx: &'a Ctx, user: &Principal) -> Result<Option<&'a str>, Stop> {
    let project = ask::id(ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    Ok(project)
}

/// A stored JSON value that both sides write alike.
fn stored(text: &str) -> Result<Value, Stop> {
    let value: Value = serde_json::from_str(text).map_err(|_| Stop::Forward("a stored value of another shape"))?;
    if alike(&value) { Ok(value) } else { Err(Stop::Forward("a stored value Python writes otherwise")) }
}

/// A stored JSON object, or the null that a column without one holds.
fn object(text: Option<&str>) -> Result<Option<Map<String, Value>>, Stop> {
    match text.map(stored).transpose()? {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Object(map)) => Ok(Some(map)),
        Some(_) => Err(Stop::Forward("a stored value that is no object")),
    }
}

fn condition(sql: &mut QueryBuilder<Postgres>, test: &str, value: Option<&str>) {
    if let Some(value) = value {
        sql.push(" AND ").push(test).push_bind(value);
    }
}

#[derive(FromRow)]
struct RuleRow {
    id: Id,
    ruleset_id: Option<Id>,
    name: String,
    description: Option<String>,
    output_mode: String,
    definition_json: String,
    formula: Option<String>,
    result_unit: Option<String>,
    tags: String,
    version: i32,
    is_active: bool,
    tenant_id: Id,
    project_id: Option<Id>,
    created_at: Option<String>,
    updated_at: Option<String>,
    created_by_user_id: Option<Id>,
    updated_by_user_id: Option<Id>,
}

#[derive(Serialize)]
struct RuleOut {
    id: Id,
    ruleset_id: Option<Id>,
    name: String,
    description: Option<String>,
    output_mode: String,
    definition_json: Map<String, Value>,
    formula: Option<String>,
    result_unit: Option<String>,
    tags: Vec<String>,
    version: i32,
    is_active: bool,
    tenant_id: Id,
    project_id: Option<Id>,
    created_at: Option<String>,
    updated_at: Option<String>,
    created_by_user_id: Option<Id>,
    updated_by_user_id: Option<Id>,
}

impl RuleRow {
    fn out(self) -> Result<RuleOut, Stop> {
        Ok(RuleOut {
            definition_json: object(Some(&self.definition_json))?.ok_or(Stop::Forward("a rule without a body"))?,
            tags: json::texts(&self.tags)?,
            id: self.id,
            ruleset_id: self.ruleset_id,
            name: self.name,
            description: self.description,
            output_mode: self.output_mode,
            formula: self.formula,
            result_unit: self.result_unit,
            version: self.version,
            is_active: self.is_active,
            tenant_id: self.tenant_id,
            project_id: self.project_id,
            created_at: self.created_at,
            updated_at: self.updated_at,
            created_by_user_id: self.created_by_user_id,
            updated_by_user_id: self.updated_by_user_id,
        })
    }
}

const RULE_SQL: &str = concat!(
    "SELECT id, ruleset_id, name, description, output_mode, definition_json::text AS definition_json, formula, \
     result_unit, tags::text AS tags, version, is_active, tenant_id, project_id, ",
    moment!("r.created_at"),
    " AS created_at, ",
    moment!("r.updated_at"),
    " AS updated_at, created_by_user_id, updated_by_user_id FROM oe_eac_rule r"
);

async fn rules(ctx: Ctx, user: Principal) -> Outcome {
    let mode = ask::one_of(&ctx, "output_mode", &MODES)?;
    let (limit, offset) = cut(&ctx, 100, 500)?;
    let (ruleset, active) = (ask::id(&ctx, "ruleset_id")?, ask::flag(&ctx, "is_active")?);
    let project = asked_project(&ctx, &user).await?;
    let mut sql = QueryBuilder::new(RULE_SQL);
    sql.push(" WHERE tenant_id = ").push_bind(user.id.as_str());
    condition(&mut sql, "ruleset_id = ", ruleset);
    condition(&mut sql, "project_id = ", project);
    condition(&mut sql, "output_mode = ", mode);
    if let Some(active) = active {
        sql.push(if active { " AND is_active IS TRUE" } else { " AND is_active IS FALSE" });
    }
    if let Some(search) = ctx.query("search").filter(|search| !search.is_empty()) {
        let like = format!("%{search}%");
        sql.push(" AND (name ILIKE ").push_bind(like.clone()).push(" OR description ILIKE ").push_bind(like).push(")");
    }
    if let Some(tag) = ctx.query("tag").filter(|tag| !tag.is_empty()) {
        sql.push(" AND tags::jsonb @> jsonb_build_array(").push_bind(tag).push("::text)");
    }
    sql.push(" ORDER BY r.created_at DESC LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    let rows: Vec<RuleRow> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(RuleRow::out).collect::<Result<Vec<_>, _>>()?)
}

async fn rule(ctx: Ctx, user: Principal) -> Outcome {
    let mut sql = QueryBuilder::new(RULE_SQL);
    sql.push(" WHERE id = ").push_bind(ctx.id("rule_id")?).push(" AND tenant_id = ").push_bind(user.id.as_str());
    let row: Option<RuleRow> = sql.build_query_as().fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(MISSING)?.out()?)
}

#[derive(FromRow)]
struct RulesetRow {
    id: Id,
    name: String,
    description: Option<String>,
    kind: String,
    classifier_id: Option<Id>,
    parent_ruleset_id: Option<Id>,
    tenant_id: Id,
    project_id: Option<Id>,
    is_template: bool,
    is_public_in_marketplace: bool,
    tags: String,
    created_at: Option<String>,
    updated_at: Option<String>,
}

#[derive(Serialize)]
struct Ruleset {
    id: Id,
    name: String,
    description: Option<String>,
    kind: String,
    classifier_id: Option<Id>,
    parent_ruleset_id: Option<Id>,
    tenant_id: Id,
    project_id: Option<Id>,
    is_template: bool,
    is_public_in_marketplace: bool,
    tags: Vec<String>,
    created_at: Option<String>,
    updated_at: Option<String>,
}

impl RulesetRow {
    fn out(self) -> Result<Ruleset, Stop> {
        Ok(Ruleset {
            tags: json::texts(&self.tags)?,
            id: self.id,
            name: self.name,
            description: self.description,
            kind: self.kind,
            classifier_id: self.classifier_id,
            parent_ruleset_id: self.parent_ruleset_id,
            tenant_id: self.tenant_id,
            project_id: self.project_id,
            is_template: self.is_template,
            is_public_in_marketplace: self.is_public_in_marketplace,
            created_at: self.created_at,
            updated_at: self.updated_at,
        })
    }
}

const RULESET_SQL: &str = concat!(
    "SELECT id, name, description, kind, classifier_id, parent_ruleset_id, tenant_id, project_id, is_template, \
     is_public_in_marketplace, tags::text AS tags, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_eac_ruleset s"
);

async fn rulesets(ctx: Ctx, user: Principal) -> Outcome {
    let kind = ask::one_of(&ctx, "kind", &KINDS)?;
    let (limit, offset) = cut(&ctx, 100, 500)?;
    let template = ask::flag(&ctx, "is_template")?;
    let public = ask::flag(&ctx, "is_public_in_marketplace")?;
    let project = asked_project(&ctx, &user).await?;
    let mut sql = QueryBuilder::new(RULESET_SQL);
    sql.push(" WHERE tenant_id = ").push_bind(user.id.as_str());
    condition(&mut sql, "project_id = ", project);
    condition(&mut sql, "kind = ", kind);
    if let Some(template) = template {
        sql.push(if template { " AND is_template IS TRUE" } else { " AND is_template IS FALSE" });
    }
    if let Some(public) = public {
        sql.push(" AND is_public_in_marketplace IS ").push(if public { "TRUE" } else { "FALSE" });
    }
    sql.push(" ORDER BY s.created_at DESC LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    let rows: Vec<RulesetRow> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(RulesetRow::out).collect::<Result<Vec<_>, _>>()?)
}

async fn ruleset(ctx: Ctx, user: Principal) -> Outcome {
    let mut sql = QueryBuilder::new(RULESET_SQL);
    sql.push(" WHERE id = ").push_bind(ctx.id("ruleset_id")?).push(" AND tenant_id = ").push_bind(user.id.as_str());
    let row: Option<RulesetRow> = sql.build_query_as().fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(MISSING)?.out()?)
}

#[derive(FromRow)]
struct RunRow {
    id: Id,
    ruleset_id: Id,
    model_version_id: Option<Id>,
    started_at: Option<String>,
    finished_at: Option<String>,
    status: String,
    summary_json: Option<String>,
    elements_evaluated: i32,
    elements_matched: i32,
    error_count: i32,
    triggered_by: String,
}

#[derive(Serialize)]
struct Run {
    id: Id,
    ruleset_id: Id,
    model_version_id: Option<Id>,
    started_at: Option<String>,
    finished_at: Option<String>,
    status: String,
    summary_json: Option<Map<String, Value>>,
    elements_evaluated: i32,
    elements_matched: i32,
    error_count: i32,
    triggered_by: String,
}

impl RunRow {
    fn out(self) -> Result<Run, Stop> {
        Ok(Run {
            summary_json: object(self.summary_json.as_deref())?,
            id: self.id,
            ruleset_id: self.ruleset_id,
            model_version_id: self.model_version_id,
            started_at: self.started_at,
            finished_at: self.finished_at,
            status: self.status,
            elements_evaluated: self.elements_evaluated,
            elements_matched: self.elements_matched,
            error_count: self.error_count,
            triggered_by: self.triggered_by,
        })
    }
}

const RUN_SQL: &str = concat!(
    "SELECT id, ruleset_id, model_version_id, ",
    moment!("x.started_at"),
    " AS started_at, ",
    moment!("x.finished_at"),
    " AS finished_at, status, summary_json::text AS summary_json, elements_evaluated, elements_matched, \
     error_count, triggered_by FROM oe_eac_run x"
);

async fn runs(ctx: Ctx, user: Principal) -> Outcome {
    let (limit, offset) = cut(&ctx, 50, 500)?;
    let mut sql = QueryBuilder::new(RUN_SQL);
    sql.push(" WHERE tenant_id = ").push_bind(user.id.as_str());
    condition(&mut sql, "ruleset_id = ", ask::id(&ctx, "ruleset_id")?);
    condition(&mut sql, "status = ", ctx.query("status"));
    condition(&mut sql, "triggered_by = ", ctx.query("triggered_by"));
    sql.push(" ORDER BY x.started_at DESC LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    let rows: Vec<RunRow> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(RunRow::out).collect::<Result<Vec<_>, _>>()?)
}

/// The run of the path, when it is the caller's.
async fn own_run(ctx: &Ctx, user: &Principal) -> Result<RunRow, Stop> {
    let mut sql = QueryBuilder::new(RUN_SQL);
    sql.push(" WHERE id = ").push_bind(ctx.id("run_id")?).push(" AND tenant_id = ").push_bind(user.id.as_str());
    let row: Option<RunRow> = sql.build_query_as().fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(MISSING)
}

async fn run(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&own_run(&ctx, &user).await?.out()?)
}

#[derive(Serialize)]
struct Status {
    run_id: Id,
    status: String,
    progress: f64,
    elements_evaluated: i32,
    elements_matched: i32,
    error_count: i32,
    started_at: Option<String>,
    finished_at: Option<String>,
    errors: Vec<String>,
}

/// How far a run is: all or nothing once it ended, else by the results it has stored.
fn progress(status: &str, evaluated: i32, summary: Option<&Map<String, Value>>) -> Result<f64, Stop> {
    if ["success", "failed", "partial", "cancelled"].contains(&status) {
        return Ok(if evaluated > 0 { 1.0 } else { 0.0 });
    }
    if evaluated <= 0 {
        return Ok(0.0);
    }
    let persisted = match summary.and_then(|summary| summary.get("persisted_result_items")) {
        Some(value) if json::truthy(value) => value.as_i64().ok_or(Stop::Forward("a count that is no whole number"))?,
        _ => 0,
    };
    let persisted = i32::try_from(persisted.max(0)).map_err(|_| Stop::Forward("a count out of range"))?;
    let ratio = (f64::from(persisted) / f64::from(evaluated)).min(1.0);
    if ratio == 0.0 || oe_core::stored::plain(ratio) {
        Ok(ratio)
    } else {
        Err(Stop::Forward("a ratio Python writes otherwise"))
    }
}

/// The error of each rule that failed, named.
fn errors(summary: Option<&Map<String, Value>>) -> Result<Vec<String>, Stop> {
    const OTHER: Stop = Stop::Forward("a run summary of another shape");
    let rules = match summary.and_then(|summary| summary.get("rules")) {
        Some(Value::Array(rules)) => rules.as_slice(),
        Some(other) if json::truthy(other) => return Err(OTHER),
        _ => &[],
    };
    let mut errors = Vec::new();
    for outcome in rules {
        let outcome = outcome.as_object().ok_or(OTHER)?;
        let Some(error) = outcome.get("error").filter(|error| json::truthy(error)) else { continue };
        let name = match outcome.get("rule_name") {
            None => "?",
            Some(name) => name.as_str().ok_or(OTHER)?,
        };
        errors.push(format!("{name}: {}", error.as_str().ok_or(OTHER)?));
    }
    Ok(errors)
}

async fn status(ctx: Ctx, user: Principal) -> Outcome {
    let run = own_run(&ctx, &user).await?;
    let summary = object(run.summary_json.as_deref())?;
    Reply::json(&Status {
        progress: progress(&run.status, run.elements_evaluated, summary.as_ref())?,
        errors: errors(summary.as_ref())?,
        run_id: run.id,
        status: run.status,
        elements_evaluated: run.elements_evaluated,
        elements_matched: run.elements_matched,
        error_count: run.error_count,
        started_at: run.started_at,
        finished_at: run.finished_at,
    })
}

#[derive(FromRow)]
struct ResultRow {
    id: Id,
    run_id: Id,
    rule_id: Id,
    element_id: String,
    passed: Option<bool>,
    attribute_snapshot: Option<String>,
    result_value: Option<String>,
    error: Option<String>,
}

#[derive(Serialize)]
struct Item {
    id: Id,
    run_id: Id,
    rule_id: Id,
    element_id: String,
    pass_: Option<bool>,
    attribute_snapshot: Option<Map<String, Value>>,
    result_value: Option<Map<String, Value>>,
    error: Option<String>,
}

async fn results(ctx: Ctx, user: Principal) -> Outcome {
    let (limit, offset) = cut(&ctx, 200, 2000)?;
    let rule = ask::id(&ctx, "rule_id")?;
    let failures = ask::flag(&ctx, "only_failures")?;
    let has_error = ask::flag(&ctx, "has_error")?;
    let run = own_run(&ctx, &user).await?;
    let mut sql = QueryBuilder::new(
        "SELECT id, run_id, rule_id, element_id, \"pass\" AS passed, \
         attribute_snapshot::text AS attribute_snapshot, result_value::text AS result_value, error \
         FROM oe_eac_run_result_item WHERE run_id = ",
    );
    sql.push_bind(run.id.0.as_str());
    condition(&mut sql, "rule_id = ", rule);
    if failures == Some(true) {
        sql.push(" AND \"pass\" IS FALSE");
    }
    if let Some(has_error) = has_error {
        sql.push(if has_error { " AND error IS NOT NULL" } else { " AND error IS NULL" });
    }
    sql.push(" ORDER BY id LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    let rows: Vec<ResultRow> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    let items = rows
        .into_iter()
        .map(|row| {
            Ok(Item {
                attribute_snapshot: object(row.attribute_snapshot.as_deref())?,
                result_value: object(row.result_value.as_deref())?,
                id: row.id,
                run_id: row.run_id,
                rule_id: row.rule_id,
                element_id: row.element_id,
                pass_: row.passed,
                error: row.error,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&items)
}
