//! Clash detection: the runs of a project, the clashes of a run and the issues that live across runs. Of the changes, the
//! plain ones; running, importing and exporting stay with Python.

mod reads;
mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, moment,
    stored::{Fraction, Id, Record, Stored, alike, failed},
    text::is_id,
};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::Value;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("clash.read"), rule: Rule::Shared };
    let module = Module::new("clash")
        .get("list_runs", "/api/v1/clash/projects/{project_id}/runs/", of_project, State::On, runs)
        .get(
            "list_results",
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/results",
            of_project,
            State::On,
            results,
        )
        .get("list_issues", "/api/v1/clash/issues", of_project, State::On, issues);
    reads::routes(write::routes(module))
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn ids(list: &[String]) -> Result<(), Stop> {
    if list.iter().all(|id| is_id(id)) { Ok(()) } else { Err(Stop::Forward("an id in another form")) }
}

// ── Runs ─────────────────────────────────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct Run {
    id: Id,
    name: String,
    description: Option<String>,
    clash_type: String,
    status: String,
    model_ids: Stored<Vec<String>>,
    element_count: i32,
    total_clashes: i32,
    federation_id: Option<Id>,
    created_at: String,
    completed_at: Option<String>,
}

const RUNS: &str = concat!(
    "SELECT s.id, s.name, s.description, s.clash_type, s.status, s.model_ids::text AS model_ids, ",
    "s.element_count, s.total_clashes, s.federation_id, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.completed_at"),
    " AS completed_at FROM oe_clash_run s WHERE s.project_id = $1 ORDER BY s.created_at DESC"
);

async fn runs(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Run> = sqlx::query_as(RUNS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    for row in &rows {
        ids(&row.model_ids.0)?;
    }
    Reply::json(&rows)
}

// ── Results ──────────────────────────────────────────────────────────────────

/// A comment as Python validates it: missing fields get their default, other fields are dropped.
#[derive(Serialize, Deserialize)]
struct Comment {
    #[serde(default)]
    author: String,
    #[serde(default)]
    author_id: Option<String>,
    #[serde(default)]
    ts: String,
    #[serde(default)]
    text: String,
    #[serde(default)]
    reply_to: Option<String>,
}

#[derive(Serialize, Deserialize)]
pub(crate) struct Entry {
    #[serde(default)]
    ts: String,
    #[serde(default)]
    actor: String,
    #[serde(default)]
    field: String,
    #[serde(default)]
    before: Option<String>,
    #[serde(default)]
    after: Option<String>,
}

/// A stored list of objects. `serde` would also read a list as an object, which Python refuses.
fn entries<T: DeserializeOwned>(stored: &str) -> Result<Vec<T>, Stop> {
    const OTHER: Stop = Stop::Forward("a stored value of another shape");
    let values: Vec<Value> = serde_json::from_str(stored).map_err(|_| OTHER)?;
    values
        .into_iter()
        .map(|value| {
            if !value.is_object() || !alike(&value) {
                return Err(OTHER);
            }
            serde_json::from_value(value).map_err(|_| OTHER)
        })
        .collect()
}

#[derive(FromRow)]
struct ResultRow {
    #[sqlx(flatten)]
    head: Head,
    assigned_to: Option<String>,
    due_date: Option<String>,
    comments: String,
    watchers: Stored<Vec<String>>,
    history: String,
    meta: Stored<Record>,
    cluster_id: Option<i32>,
    bcf_topic_guid: Option<String>,
}

#[derive(Serialize, FromRow)]
struct Head {
    id: Id,
    run_id: Id,
    a_element_id: Id,
    b_element_id: Id,
    a_stable_id: String,
    b_stable_id: String,
    a_name: String,
    b_name: String,
    a_discipline: String,
    b_discipline: String,
    a_element_type: String,
    b_element_type: String,
    a_element_system: String,
    b_element_system: String,
    a_model_id: Id,
    b_model_id: Id,
    a_storey: Option<i32>,
    b_storey: Option<i32>,
    clash_type: String,
    penetration_m: Fraction,
    distance_m: Fraction,
    cx: Fraction,
    cy: Fraction,
    cz: Fraction,
    status: String,
    severity: String,
    signature: String,
}

#[derive(Serialize)]
struct Clash {
    #[serde(flatten)]
    head: Head,
    assigned_to: Option<String>,
    due_date: Option<String>,
    comments: Vec<Comment>,
    watchers: Vec<String>,
    history: Vec<Entry>,
    meta: Record,
    cluster_id: Option<i32>,
    bcf_topic_guid: Option<String>,
}

/// `$2` to `$7` are the filters. An empty discipline is no filter, and two of them match either way round.
macro_rules! of_results {
    () => {
        "s.run_id = $1 AND ($2::text IS NULL OR s.status = $2) AND ($3::text IS NULL OR s.clash_type = $3) \
         AND ($4::text IS NULL OR s.severity = $4) AND ($5::text IS NULL OR $5 IN (s.a_discipline, s.b_discipline)) \
         AND CASE WHEN $6::text IS NOT NULL AND $7::text IS NOT NULL \
                  THEN (s.a_discipline = $6 AND s.b_discipline = $7) OR (s.a_discipline = $7 AND s.b_discipline = $6) \
                  ELSE COALESCE($6, $7) IS NULL OR COALESCE($6, $7) IN (s.a_discipline, s.b_discipline) END"
    };
}

macro_rules! result_rows {
    ($order:literal) => {
        concat!(
            "SELECT s.id, s.run_id, s.a_element_id, s.b_element_id, s.a_stable_id, s.b_stable_id, s.a_name, ",
            "s.b_name, s.a_discipline, s.b_discipline, s.a_element_type, s.b_element_type, s.a_element_system, ",
            "s.b_element_system, s.a_model_id, s.b_model_id, s.a_storey, s.b_storey, s.clash_type, ",
            "s.penetration_m, s.distance_m, s.cx, s.cy, s.cz, s.status, s.severity, s.signature, s.assigned_to, ",
            "s.due_date, s.comments::text AS comments, s.watchers::text AS watchers, s.history::text AS history, ",
            "s.meta::text AS meta, s.cluster_id, s.bcf_topic_guid FROM oe_clash_result s WHERE ",
            of_results!(),
            " ORDER BY ",
            $order,
            " LIMIT $8 OFFSET $9"
        )
    };
}

const BY_TYPE: &str = result_rows!("s.clash_type, s.penetration_m DESC");
const BY_SEVERITY: &str = result_rows!(
    "CASE s.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END, \
     s.penetration_m DESC"
);
const RESULT_COUNT: &str = concat!("SELECT count(*) FROM oe_clash_result s WHERE ", of_results!());
const RUN_OF_PROJECT: &str = "SELECT EXISTS (SELECT 1 FROM oe_clash_run WHERE id = $1 AND project_id = $2)";

fn clash(row: ResultRow) -> Result<Clash, Stop> {
    Ok(Clash {
        comments: entries(&row.comments)?,
        history: entries(&row.history)?,
        head: row.head,
        assigned_to: row.assigned_to,
        due_date: row.due_date,
        watchers: row.watchers.0,
        meta: row.meta.0,
        cluster_id: row.cluster_id,
        bcf_topic_guid: row.bcf_topic_guid,
    })
}

async fn results(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    let run = ctx.id("run_id")?;
    let known: bool = sqlx::query_scalar(RUN_OF_PROJECT).bind(run).bind(ctx.project()?).fetch_one(&ctx.pool).await?;
    if !known {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let status = ask::one_of(&ctx, "status", &["new", "active", "reviewed", "approved", "resolved", "ignored"])?;
    let kind = ask::one_of(&ctx, "clash_type", &["hard", "clearance", "both"])?;
    let severity = ask::one_of(&ctx, "severity", &["critical", "high", "medium", "low"])?;
    let discipline = |name: &str| ctx.query(name).filter(|value| !value.is_empty());
    let asked =
        [status, kind, severity, discipline("discipline"), discipline("discipline_a"), discipline("discipline_b")];
    let mut count = sqlx::query_scalar(RESULT_COUNT).bind(run);
    let order = if ctx.query("order_by") == Some("severity") { BY_SEVERITY } else { BY_TYPE };
    let mut page = sqlx::query_as(order).bind(run);
    for value in asked {
        count = count.bind(value);
        page = page.bind(value);
    }
    let total = count.fetch_one(&ctx.pool).await?;
    let rows: Vec<ResultRow> = page.bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    let items = rows.into_iter().map(clash).collect::<Result<_, _>>()?;
    Reply::json(&Listed::<Clash> { items, total, offset, limit })
}

// ── Issues ───────────────────────────────────────────────────────────────────

#[derive(Serialize, FromRow)]
pub(crate) struct Issue {
    id: Id,
    project_id: Id,
    signature_hash: String,
    status: String,
    first_seen_run_id: Id,
    last_seen_run_id: Id,
    resolved_run_id: Option<Id>,
    missing_run_count: i32,
    assignee_id: Option<Id>,
    pub(crate) due_date: Option<String>,
    priority: String,
    server_assigned_id: String,
    tags: Stored<Vec<String>>,
    signature_quality: String,
    member_count: i64,
    created_at: String,
    updated_at: String,
}

/// Issues as the API shows them; `$members` is the count, which a change answers as none.
macro_rules! issue_rows {
    ($members:literal, $tail:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.signature_hash, s.status, s.first_seen_run_id, s.last_seen_run_id, ",
            "s.resolved_run_id, s.missing_run_count, s.assignee_id, s.due_date::text AS due_date, s.priority, ",
            "s.server_assigned_id, s.tags::text AS tags, s.signature_quality, ",
            $members,
            " AS member_count, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_clash_issue s WHERE ",
            $tail
        )
    };
}
pub(crate) use issue_rows;

/// The members are counted with the row, where Python asks a second time.
const ISSUES: &str = issue_rows!(
    "(SELECT count(*) FROM oe_clash_result r WHERE r.issue_id = s.id)",
    "s.project_id = $1 AND ($2::text IS NULL OR s.status = $2) ORDER BY s.created_at DESC, s.id LIMIT $3 OFFSET $4"
);
const ISSUE_COUNT: &str =
    "SELECT count(*) FROM oe_clash_issue WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)";

async fn issues(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    let status = ask::one_of(&ctx, "status", &["new", "persisted", "resolved", "ignored", "archived"])?;
    let project = ctx.project()?;
    let total = sqlx::query_scalar(ISSUE_COUNT).bind(project).bind(status).fetch_one(&ctx.pool).await?;
    let items: Vec<Issue> = sqlx::query_as(ISSUES)
        .bind(project)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    // Python cannot write an issue that has a due date, and its failure is for Python to answer.
    if items.iter().any(|issue| issue.due_date.is_some()) {
        return Err(Stop::Forward("an issue with a due date"));
    }
    Reply::json(&Listed { items, total, offset, limit })
}
