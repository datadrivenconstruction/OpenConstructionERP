//! Requirement registers: the sets, their requirements, gate results, priced positions and the
//! deliverables owed for them.
//!
//! Sets and deliverables are added here too, a set is changed, and single requirements are written.
//! One whole set, the exports and the similarity search stay in Python.

mod vocabulary;
mod write_more;

use std::collections::{BTreeMap, BTreeSet};

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask,
    json::{list, record},
    moment, projects,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

type Record = Map<String, Value>;

#[must_use]
pub fn module() -> Module {
    let permission = Some("requirements.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the row" };
    items::routes(write_more::routes(Module::new("requirements")))
        .get(
            "get_cycle_vocabulary",
            "/api/v1/requirements/vocabulary/",
            Access::Permission("requirements.read"),
            State::On,
            vocabulary::read,
        )
        .get("sets", "/api/v1/requirements/", of_project, State::On, sets)
        .reading(|ctx| paged(ctx).map(drop))
        .get("stats", "/api/v1/requirements/stats/", of_project, State::On, stats)
        .get("by_element", "/api/v1/requirements/by-bim-element/", of_project, State::On, by_element)
        .reading(|ctx| ask::required(ctx.query("bim_element_id")).map(drop))
        .get("gates", "/api/v1/requirements/{set_id}/gates/", by_id, State::On, gates)
        .get("links", "/api/v1/requirements/{set_id}/requirements/{req_id}/positions/", by_id, State::On, links)
        .get("of_position", "/api/v1/requirements/positions/{position_id}/requirements/", by_id, State::On, of_position)
        .get(
            "deliverables",
            "/api/v1/requirements/requirements/{requirement_id}/deliverables/",
            by_id,
            State::On,
            deliverables,
        )
        .reading(|ctx| asked_type(ctx).map(drop))
        .get(
            "coverage",
            "/api/v1/requirements/requirements/{requirement_id}/deliverables/coverage/",
            by_id,
            State::On,
            coverage,
        )
        .get("matrix", "/api/v1/requirements/projects/{project_id}/matrix/", of_project, State::On, matrix)
        .reading(|ctx| asked_type(ctx).map(drop))
        .write(
            "delete_set",
            Method::DELETE,
            "/api/v1/requirements/{set_id}",
            writing("requirements.delete"),
            State::On,
            write::delete_set,
        )
        .write(
            "delete_deliverable",
            Method::DELETE,
            DELIVERABLE,
            writing("requirements.delete"),
            State::On,
            write::delete_deliverable,
        )
        .write_body(
            "update_deliverable",
            Method::PATCH,
            DELIVERABLE,
            writing("requirements.update"),
            State::On,
            write::update_deliverable,
        )
}

const DELIVERABLE: &str = "/api/v1/requirements/requirements/{requirement_id}/deliverables/{deliverable_id}";

fn writing(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the row" }
}

macro_rules! sets_of {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('id', t.id, 'project_id', t.project_id, 'name', t.name, ",
            "'description', t.description, 'source_type', t.source_type, ",
            "'source_filename', t.source_filename, 'status', t.status, 'vocabulary', t.vocabulary, ",
            "'gate_status', t.gate_status, 'metadata', t.metadata, ",
            "'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text FROM oe_requirements_set t ",
            $rest
        )
    };
}

macro_rules! items_of {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('id', t.id, 'requirement_set_id', t.requirement_set_id, ",
            "'entity', t.entity, 'attribute', t.attribute, 'constraint_type', t.constraint_type, ",
            "'constraint_value', t.constraint_value, 'unit', t.unit, 'category', t.category, ",
            "'priority', t.priority, 'confidence', t.confidence, 'source_ref', t.source_ref, ",
            "'status', t.status, 'linked_position_id', t.linked_position_id, 'rationale', t.rationale, ",
            "'originator', t.originator, 'originator_role', t.originator_role, 'phase', t.phase, ",
            "'verification_method', t.verification_method, ",
            "'parent_requirement_id', t.parent_requirement_id, ",
            "'linked_position_ids', coalesce((SELECT json_agg(l.position_id ORDER BY l.created_at) ",
            "FROM oe_requirement_position_link l WHERE l.requirement_id = t.id), '[]'), ",
            "'unanswered_questions', NULL, 'cycle_completeness', NULL, ",
            "'notes', t.notes, 'metadata', t.metadata, 'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text FROM oe_requirements_item t ",
            $rest
        )
    };
}

macro_rules! gates_of {
    ($rest:literal) => {
        concat!(
            "SELECT id, requirement_set_id, gate_number, gate_name, status, score::float8 AS score, ",
            "findings::text AS findings, ",
            moment!("created_at"),
            " AS created_at FROM oe_requirements_gate_result ",
            $rest
        )
    };
}

/// The set as the API answers it, read inside the transaction of a write.
async fn one_set(db: &mut sqlx::PgConnection, id: &str) -> Result<Record, Stop> {
    let row: String = sqlx::query_scalar(sets_of!("WHERE t.id = $1")).bind(id).fetch_one(db).await?;
    set(&row)
}

async fn texts(ctx: &Ctx, query: &'static str, bound: &str) -> Result<Vec<String>, Stop> {
    Ok(sqlx::query_scalar(query).bind(bound).fetch_all(&ctx.pool).await?)
}

/// A share of `total` as a percentage with two decimals, rounded as Python's `round`.
fn percent(part: usize, total: usize) -> Result<f64, Stop> {
    if total == 0 {
        return Ok(0.0);
    }
    format!("{:.2}", part as f64 / total as f64 * 100.0).parse().map_err(|_| Stop::Forward("a share out of range"))
}

fn set(text: &str) -> Result<Record, Stop> {
    let row = record(text)?;
    if !["gate_status", "metadata"].iter().all(|name| row.get(*name).is_some_and(Value::is_object)) {
        return Err(Stop::Forward("a set with something else than an object where one is expected"));
    }
    Ok(row)
}

/// The number the answer model reads from the stored text.
fn confidence(stored: &str) -> Result<Value, Stop> {
    let text = py_strip(stored);
    if text.is_empty() {
        return Ok(Value::Null);
    }
    let plain = text.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    let number = text.parse::<f64>().ok().filter(|_| plain);
    number.map(Value::from).ok_or(Stop::Forward("a confidence that Python may read otherwise"))
}

fn requirement(text: &str) -> Result<Record, Stop> {
    let mut row = record(text)?;
    if !row.get("metadata").is_some_and(Value::is_object) {
        return Err(Stop::Forward("metadata that is no object"));
    }
    if let Some(Value::String(stored)) = row.get("confidence") {
        let number = confidence(stored)?;
        row.insert("confidence".to_owned(), number);
    }
    let legacy = row.get("linked_position_id").filter(|id| !id.is_null()).cloned();
    let Some(Value::Array(positions)) = row.get_mut("linked_position_ids") else {
        return Err(Stop::Forward("links that are no list"));
    };
    if let Some(legacy) = legacy
        && !positions.contains(&legacy)
    {
        positions.push(legacy);
    }
    let linked = !positions.is_empty();
    let answers = [("what", "entity"), ("why", "rationale"), ("who", "originator")];
    let more = [("when", "phase"), ("how", "verification_method")];
    let mut unanswered: Vec<&str> = answers
        .iter()
        .chain(&more)
        .filter(|(_, field)| row.get(*field).and_then(Value::as_str).is_none_or(str::is_empty))
        .map(|(question, _)| *question)
        .collect();
    if !linked {
        unanswered.push("with_what");
    }
    let share = percent(6 - unanswered.len(), 6)?;
    row.insert("unanswered_questions".to_owned(), json!(unanswered));
    row.insert("cycle_completeness".to_owned(), share.into());
    Ok(row)
}

fn requirements(rows: &[String]) -> Result<Vec<Record>, Stop> {
    rows.iter().map(|row| requirement(row)).collect()
}

fn paged(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

async fn sets(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let page = paged(&ctx)?;
    let status = ctx.query("status");
    if status.is_some_and(|value| value.contains('\0')) {
        return Err(Stop::Forward("a filter that the database refuses"));
    }
    let rows: Vec<String> = sqlx::query_scalar(sets_of!(
        "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ORDER BY t.created_at DESC \
         LIMIT $3 OFFSET $4"
    ))
    .bind(project)
    .bind(status)
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows.iter().map(|row| set(row)).collect::<Result<Vec<_>, _>>()?)
}

async fn by_element(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let element = ask::required(ctx.query("bim_element_id"))?;
    if element.contains('\0') {
        return Err(Stop::Forward("an element id that the database refuses"));
    }
    let rows: Vec<String> = sqlx::query_scalar(items_of!(
        "JOIN oe_requirements_set s ON t.requirement_set_id = s.id \
         WHERE t.metadata::jsonb @> jsonb_build_object('bim_element_ids', jsonb_build_array($1::text)) \
         AND s.project_id = $2"
    ))
    .bind(element)
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&requirements(&rows)?)
}

#[derive(sqlx::FromRow)]
struct GateRow {
    id: String,
    requirement_set_id: String,
    gate_number: i32,
    gate_name: String,
    status: String,
    score: f64,
    findings: String,
    created_at: String,
}

#[derive(Serialize)]
struct Gate {
    id: String,
    requirement_set_id: String,
    gate_number: i32,
    gate_name: String,
    status: String,
    score: f64,
    findings: Vec<Value>,
    created_at: String,
}

async fn gates_of_set(ctx: &Ctx, set_id: &str) -> Result<Vec<Gate>, Stop> {
    let rows: Vec<GateRow> = sqlx::query_as(gates_of!("WHERE requirement_set_id = $1 ORDER BY gate_number"))
        .bind(set_id)
        .fetch_all(&ctx.pool)
        .await?;
    rows.into_iter()
        .map(|row| {
            let findings = list(&row.findings)?;
            if !row.score.is_finite() || !findings.iter().all(Value::is_object) {
                return Err(Stop::Forward("a gate result that Python may read otherwise"));
            }
            Ok(Gate {
                id: row.id,
                requirement_set_id: row.requirement_set_id,
                gate_number: row.gate_number,
                gate_name: row.gate_name,
                status: row.status,
                score: row.score,
                findings,
                created_at: row.created_at,
            })
        })
        .collect()
}

/// The set of the path, once the caller may see its project.
async fn visible_set<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let id = ctx.id("set_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_requirements_set WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let Some(project) = project else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Requirement set not found").into());
    };
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

async fn gates(ctx: Ctx, user: Principal) -> Outcome {
    let id = visible_set(&ctx, &user).await?;
    Reply::json(&gates_of_set(&ctx, id).await?)
}

/// The requirement of the path under `name`, once the caller may see its project.
async fn visible_requirement<'a>(ctx: &'a Ctx, name: &str, user: &Principal) -> Result<&'a str, Stop> {
    let id = ctx.id(name)?;
    let project: Option<String> = sqlx::query_scalar(
        "SELECT s.project_id FROM oe_requirements_item t \
         JOIN oe_requirements_set s ON s.id = t.requirement_set_id WHERE t.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let Some(project) = project else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Requirement not found").into());
    };
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

async fn links(ctx: Ctx, user: Principal) -> Outcome {
    // The set of the path is not looked at, only that it is an id.
    ctx.id("set_id")?;
    let id = visible_requirement(&ctx, "req_id", &user).await?;
    let rows = texts(
        &ctx,
        concat!(
            "SELECT json_build_object('id', id, 'requirement_id', requirement_id, 'position_id', position_id, ",
            "'link_source', link_source, 'confirmed_by', confirmed_by, 'notes', notes, 'created_at', ",
            moment!("created_at"),
            ", 'updated_at', ",
            moment!("updated_at"),
            ")::text FROM oe_requirement_position_link WHERE requirement_id = $1 ORDER BY created_at"
        ),
        id,
    )
    .await?;
    Reply::json(&rows.iter().map(|row| record(row)).collect::<Result<Vec<_>, _>>()?)
}

async fn of_position(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("position_id")?;
    let project: Option<String> = sqlx::query_scalar(
        "SELECT b.project_id FROM oe_boq_boq b JOIN oe_boq_position p ON p.boq_id = b.id WHERE p.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let Some(project) = project else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "BOQ position not found").into());
    };
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let rows = texts(
        &ctx,
        items_of!(
            "WHERE t.linked_position_id = $1 OR EXISTS (SELECT 1 FROM oe_requirement_position_link k \
             WHERE k.requirement_id = t.id AND k.position_id = $1) ORDER BY t.created_at, t.id"
        ),
        id,
    )
    .await?;
    Reply::json(&requirements(&rows)?)
}

#[derive(Serialize, sqlx::FromRow, Clone)]
struct Deliverable {
    id: String,
    requirement_id: String,
    deliverable_type: String,
    lod: Option<String>,
    loi: Option<String>,
    due_milestone_id: Option<String>,
    submitted_at: Option<String>,
    accepted_at: Option<String>,
    notes: String,
    #[sqlx(skip)]
    status: &'static str,
    created_at: String,
    updated_at: String,
}

impl Deliverable {
    /// The status follows from the two days, whatever is stored.
    fn derived(mut self) -> Self {
        self.status = match (&self.accepted_at, &self.submitted_at) {
            (Some(_), _) => "accepted",
            (None, Some(_)) => "submitted",
            (None, None) => "missing",
        };
        self
    }
}

macro_rules! deliverables_of {
    ($rest:literal) => {
        concat!(
            "SELECT d.id, d.requirement_id, d.deliverable_type, d.lod, d.loi, d.due_milestone_id, ",
            moment!("d.submitted_at"),
            " AS submitted_at, ",
            moment!("d.accepted_at"),
            " AS accepted_at, d.notes, ",
            moment!("d.created_at"),
            " AS created_at, ",
            moment!("d.updated_at"),
            " AS updated_at FROM oe_requirement_deliverable d ",
            $rest
        )
    };
}

async fn one_deliverable(db: &mut sqlx::PgConnection, id: &str) -> Result<Deliverable, Stop> {
    let row: Deliverable = sqlx::query_as(deliverables_of!("WHERE d.id = $1")).bind(id).fetch_one(db).await?;
    Ok(row.derived())
}

fn asked_type(ctx: &Ctx) -> Result<Option<&str>, Stop> {
    ask::text(ctx, "deliverable_type", 0, 64)
}

async fn found(ctx: &Ctx, id: &str, kind: Option<&str>) -> Result<Vec<Deliverable>, Stop> {
    let rows: Vec<Deliverable> = sqlx::query_as(deliverables_of!(
        "WHERE d.requirement_id = $1 AND ($2::text IS NULL OR d.deliverable_type = $2) ORDER BY d.created_at"
    ))
    .bind(id)
    .bind(kind)
    .fetch_all(&ctx.pool)
    .await?;
    Ok(rows.into_iter().map(Deliverable::derived).collect())
}

async fn deliverables(ctx: Ctx, user: Principal) -> Outcome {
    let kind = asked_type(&ctx)?;
    let id = visible_requirement(&ctx, "requirement_id", &user).await?;
    Reply::json(&found(&ctx, id, kind).await?)
}

#[derive(Serialize, Default)]
struct Tally {
    total: usize,
    submitted: usize,
    accepted: usize,
    missing: usize,
}

impl Tally {
    fn add(&mut self, status: &str) {
        self.total += 1;
        match status {
            "accepted" => self.accepted += 1,
            "submitted" => self.submitted += 1,
            _ => self.missing += 1,
        }
    }
}

#[derive(Serialize)]
struct Coverage<'a> {
    requirement_id: &'a str,
    #[serde(flatten)]
    all: Tally,
    coverage_pct: f64,
    by_type: Map<String, Value>,
}

async fn coverage(ctx: Ctx, user: Principal) -> Outcome {
    let id = visible_requirement(&ctx, "requirement_id", &user).await?;
    let mut all = Tally::default();
    let mut by_type = Vec::<(String, Tally)>::new();
    for row in found(&ctx, id, None).await? {
        let kind = if row.deliverable_type.is_empty() { "other".to_owned() } else { row.deliverable_type };
        let at = by_type.iter().position(|(known, _)| *known == kind).unwrap_or_else(|| {
            by_type.push((kind, Tally::default()));
            by_type.len() - 1
        });
        by_type[at].1.add(row.status);
        all.add(row.status);
    }
    let coverage_pct = percent(all.accepted, all.total)?;
    let by_type = by_type.into_iter().map(|(kind, tally)| (kind, json!(tally))).collect();
    Reply::json(&Coverage { requirement_id: id, all, coverage_pct, by_type })
}

#[derive(Serialize)]
struct Cell {
    deliverable_id: Option<String>,
    lod: Option<String>,
    loi: Option<String>,
    status: &'static str,
    due_milestone_id: Option<String>,
    submitted_at: Option<String>,
    accepted_at: Option<String>,
}

#[derive(sqlx::FromRow)]
struct Head {
    id: String,
    requirement_set_id: String,
    entity: String,
    attribute: String,
    priority: String,
    linked_position_id: Option<String>,
}

#[derive(Serialize)]
struct Line {
    requirement_id: String,
    requirement_set_id: String,
    entity: String,
    attribute: String,
    priority: String,
    linked_position_id: Option<String>,
    cells: Map<String, Value>,
    coverage_pct: f64,
}

#[derive(Serialize)]
struct Matrix<'a> {
    project_id: &'a str,
    deliverable_types: Vec<String>,
    rows: Vec<Line>,
    coverage_pct: f64,
}

/// The kinds of deliverable every matrix has a column for.
const KINDS: [&str; 6] = ["model", "drawing", "schedule", "report", "cobie", "pset"];

async fn matrix(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let kind = asked_type(&ctx)?;
    let heads: Vec<Head> = sqlx::query_as(
        "SELECT t.id, t.requirement_set_id, t.entity, t.attribute, t.priority, t.linked_position_id \
         FROM oe_requirements_item t JOIN oe_requirements_set s ON t.requirement_set_id = s.id \
         WHERE s.project_id = $1 ORDER BY t.created_at",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let rows: Vec<Deliverable> = sqlx::query_as(deliverables_of!(
        "JOIN oe_requirements_item t ON t.id = d.requirement_id \
         JOIN oe_requirements_set s ON s.id = t.requirement_set_id WHERE s.project_id = $1 ORDER BY d.created_at"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let mut types: Vec<String> = KINDS.map(str::to_owned).into();
    let seen: BTreeSet<&str> = rows.iter().map(|row| row.deliverable_type.as_str()).collect();
    types.extend(seen.into_iter().filter(|one| !KINDS.contains(one)).map(str::to_owned));
    types.retain(|one| kind.is_none_or(|kind| one == kind));
    let mut of_requirement = BTreeMap::<String, Vec<Deliverable>>::new();
    for row in rows.into_iter().map(Deliverable::derived) {
        if kind.is_none_or(|kind| row.deliverable_type == kind) {
            of_requirement.entry(row.requirement_id.clone()).or_default().push(row);
        }
    }
    let (mut total, mut accepted) = (0, 0);
    let mut lines = Vec::with_capacity(heads.len());
    for head in heads {
        let mine = of_requirement.remove(&head.id).unwrap_or_default();
        let cells = types
            .iter()
            .map(|column| {
                // Accepted before submitted before the rest, the oldest first among equals.
                let first = mine
                    .iter()
                    .filter(|row| row.deliverable_type == *column)
                    .min_by_key(|row| (row.accepted_at.is_none(), row.submitted_at.is_none()))
                    .cloned();
                (column.clone(), json!(cell(first)))
            })
            .collect();
        let done = mine.iter().filter(|row| row.status == "accepted").count();
        total += mine.len();
        accepted += done;
        lines.push(Line {
            requirement_id: head.id,
            requirement_set_id: head.requirement_set_id,
            entity: head.entity,
            attribute: head.attribute,
            priority: head.priority,
            linked_position_id: head.linked_position_id,
            cells,
            coverage_pct: percent(done, mine.len())?,
        });
    }
    let coverage_pct = percent(accepted, total)?;
    Reply::json(&Matrix { project_id: project, deliverable_types: types, rows: lines, coverage_pct })
}

/// The cell shows the stored status of a deliverable, or `missing` without one.
fn cell(row: Option<Deliverable>) -> Cell {
    match row {
        None => Cell {
            deliverable_id: None,
            lod: None,
            loi: None,
            status: "missing",
            due_milestone_id: None,
            submitted_at: None,
            accepted_at: None,
        },
        Some(row) => Cell {
            deliverable_id: Some(row.id),
            lod: row.lod,
            loi: row.loi,
            status: row.status,
            due_milestone_id: row.due_milestone_id,
            submitted_at: row.submitted_at,
            accepted_at: row.accepted_at,
        },
    }
}

fn count(counts: &mut Map<String, Value>, key: String) {
    let slot = counts.entry(key).or_insert_with(|| 0.into());
    *slot = (slot.as_u64().unwrap_or_default() + 1).into();
}

#[derive(Serialize)]
struct Stats {
    total_requirements: usize,
    total_sets: i64,
    by_status: Map<String, Value>,
    by_category: Map<String, Value>,
    by_priority: Map<String, Value>,
    linked_count: usize,
    unlinked_count: usize,
}

async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let rows: Vec<(String, String, String, bool)> = sqlx::query_as(
        "SELECT t.status, t.category, t.priority, t.linked_position_id IS NOT NULL \
         FROM oe_requirements_item t JOIN oe_requirements_set s ON t.requirement_set_id = s.id \
         WHERE s.project_id = $1 ORDER BY t.created_at",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let total_sets = sqlx::query_scalar("SELECT count(*) FROM oe_requirements_set WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    let mut stats = Stats {
        total_requirements: rows.len(),
        total_sets,
        by_status: Map::new(),
        by_category: Map::new(),
        by_priority: Map::new(),
        linked_count: 0,
        unlinked_count: 0,
    };
    for (status, category, priority, linked) in rows {
        count(&mut stats.by_status, status);
        count(&mut stats.by_category, category);
        count(&mut stats.by_priority, priority);
        if linked {
            stats.linked_count += 1;
        } else {
            stats.unlinked_count += 1;
        }
    }
    Reply::json(&stats)
}

// Last, so that the macros above are in scope.
mod items;
mod write;
