//! Expected sheets of the design packages, their verdicts and the completeness gate (`sheets.py`).
//!
//! Python caches the verdicts on the packages when anybody reads them. A read is no write here, so a
//! read that would change a cached verdict or a computed state is left to Python.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop, Update, Written,
    body::{flag, id, list, one_of, stripped, whole},
    json::dumps,
    new_id,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    NAMED,
    completeness::{
        Candidate, Expected, NO_PLAN, Terms, Verdict, code_range, deliverable_state, evaluate, norm, seq_key,
    },
    page,
};

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");
const STALE: Stop = Stop::Forward("Python refreshes the cached verdicts and announces the change");
const FRAME_MARKER: &str = "design_frame_document";
const CHANGED: &str = "design_management.package.completeness_changed";
const SUITABILITIES: [&str; 12] = ["S0", "S1", "S2", "S3", "S4", "S6", "S7", "A1", "A2", "A3", "A4", "A5"];

pub(crate) fn routes(module: Module) -> Module {
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let read = of_project("design.read");
    let edit = of_project("design.edit");
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/design-management/projects/{project_id}/", $tail)
        };
    }
    module
        .get("dl_list", path!("deliverables"), read, State::On, deliverables)
        .get("completeness_overview", path!("completeness"), read, State::On, overview)
        .get("sheets_list", path!("deliverables/{did}/sheets"), read, State::On, sheets_list)
        .get("release_completeness", path!("releases/{rid}/completeness"), read, State::On, release_completeness)
        .write_body("dl_patch", Method::PATCH, path!("deliverables/{did}"), edit, State::On, patch_deliverable)
        .write_body("sheets_add", Method::POST, path!("deliverables/{did}/sheets"), edit, State::On, add)
        .write_body("sheets_patch", Method::PATCH, path!("sheets/{sid}"), edit, State::On, patch)
        .write("sheets_delete", Method::DELETE, path!("sheets/{sid}"), edit, State::On, delete)
        .write_body(
            "sheets_generate",
            Method::POST,
            path!("deliverables/{did}/sheets/generate"),
            edit,
            State::On,
            generate,
        )
        .write_body("completeness_gate", Method::POST, path!("completeness/gate"), edit, State::On, gate_check)
}

// The packages of a project, loaded once.

/// A deliverable as `_out` writes it.
#[derive(Serialize, FromRow)]
pub(crate) struct Package {
    pub project_id: Id,
    pub code: String,
    pub title: String,
    pub phase_code: Option<String>,
    pub role_id: Option<Id>,
    pub discipline_code: Option<String>,
    pub form_code: Option<String>,
    pub wbs_node_id: Option<Id>,
    pub planned_count: i32,
    pub planned_count_rationale: String,
    pub schedule_activity_id: Option<Id>,
    pub required: bool,
    pub required_for: Stored<Value>,
    pub target_suitability: Option<String>,
    pub waived: bool,
    pub waived_rationale: String,
    pub status: String,
    pub completeness_state: String,
    pub completeness: Stored<Value>,
    pub id: Id,
    pub created_at: String,
    pub updated_at: String,
}

macro_rules! packages {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, ",
            isoformat!("t.created_at"),
            " AS created_at, ",
            isoformat!("t.updated_at"),
            " AS updated_at, t.project_id, t.code, t.title, t.phase_code, t.role_id, t.discipline_code, \
             t.form_code, t.wbs_node_id, t.planned_count, t.planned_count_rationale, t.schedule_activity_id, \
             t.required, t.required_for::text AS required_for, t.target_suitability, t.waived, \
             t.waived_rationale, t.status, t.completeness_state, t.completeness::text AS completeness \
             FROM oe_design_deliverable t ",
            $tail
        )
    };
}

/// An expected sheet as `_out` writes it.
#[derive(Serialize, FromRow)]
struct Line {
    project_id: Id,
    deliverable_id: Id,
    code: String,
    title: String,
    required_suitability: Option<String>,
    due_date: Option<String>,
    required: bool,
    sort_order: i32,
    container_id: Option<Id>,
    note: String,
    id: Id,
    created_at: String,
    updated_at: String,
}

macro_rules! lines {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, ",
            isoformat!("t.created_at"),
            " AS created_at, ",
            isoformat!("t.updated_at"),
            " AS updated_at, t.project_id, t.deliverable_id, t.code, t.title, t.required_suitability, \
             t.due_date, t.required, t.sort_order, t.container_id, t.note FROM oe_design_expected_sheet t ",
            $tail
        )
    };
}

#[derive(FromRow)]
struct Filed {
    container_id: String,
    deliverable_id: Option<String>,
    phase_code: Option<String>,
    title: String,
    superseded: bool,
}

#[derive(FromRow)]
struct Container {
    id: String,
    container_code: String,
    sequence_number: Option<String>,
    suitability_code: Option<String>,
    cde_state: String,
    current_revision_id: Option<String>,
    title: String,
    discipline_code: Option<String>,
    form_code: Option<String>,
    originator_code: Option<String>,
    metadata: Option<String>,
    revision_date: Option<String>,
}

/// A container that may hold a sheet, with what places it in a package.
struct Fact {
    candidate: Candidate,
    deliverable_id: Option<String>,
    phase_code: Option<String>,
    discipline: String,
    form: String,
    originator: String,
}

pub(crate) struct View {
    today: String,
    targets: Map<String, Value>,
    pub packages: Vec<Package>,
    sheets: HashMap<String, Vec<Expected>>,
    facts: Vec<Fact>,
    originators: HashMap<String, String>,
}

fn upper(code: Option<&str>) -> String {
    code.unwrap_or_default().to_uppercase()
}

fn truthy(text: Option<&str>) -> Option<&str> {
    text.filter(|text| !text.is_empty())
}

pub(crate) async fn load(db: &mut PgConnection, project: &str) -> Result<View, Stop> {
    let today: String =
        sqlx::query_scalar("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')").fetch_one(&mut *db).await?;
    let targets: Option<Option<String>> =
        sqlx::query_scalar("SELECT target_suitability::text FROM oe_design_setup WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&mut *db)
            .await?;
    let targets = match targets.flatten().map(|text| serde_json::from_str(&text)) {
        Some(Ok(Value::Object(map))) => map,
        None | Some(Ok(Value::Null)) => Map::new(),
        _ => return Err(REFUSED),
    };
    let packages: Vec<Package> = sqlx::query_as(packages!("WHERE t.project_id = $1 ORDER BY t.code"))
        .bind(project)
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?;
    let lines: Vec<Line> = sqlx::query_as(lines!("WHERE t.project_id = $1 ORDER BY t.sort_order, t.code"))
        .bind(project)
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?;
    let drawings: Vec<Filed> = sqlx::query_as(
        "SELECT container_id::text AS container_id, deliverable_id::text AS deliverable_id, phase_code, title, \
                superseded_by_container_id IS NOT NULL AS superseded \
           FROM oe_design_drawing WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let containers: Vec<Container> = sqlx::query_as(
        "SELECT c.id::text AS id, c.container_code, c.sequence_number, c.suitability_code, c.cde_state, \
                c.current_revision_id::text AS current_revision_id, c.title, c.discipline_code, c.form_code, \
                c.originator_code, c.metadata::text AS metadata, \
                to_char(r.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS revision_date \
           FROM oe_cde_container c LEFT JOIN oe_cde_revision r ON r.id = c.current_revision_id \
          WHERE c.project_id = $1",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let roles: Vec<(String, Option<String>)> =
        sqlx::query_as("SELECT id::text, originator_code FROM oe_design_role WHERE project_id = $1")
            .bind(project)
            .fetch_all(db)
            .await?;

    let mut sheets: HashMap<String, Vec<Expected>> = HashMap::new();
    let (mut pinned, mut full) = (HashSet::new(), HashSet::new());
    for line in lines {
        pinned.extend(line.container_id.as_ref().map(|id| id.0.clone()));
        full.insert(line.code.trim().to_owned());
        sheets.entry(line.deliverable_id.0).or_default().push(Expected {
            code: line.code,
            id: Some(line.id.0),
            title: line.title,
            required_suitability: line.required_suitability,
            due_date: line.due_date,
            required: line.required,
            container_id: line.container_id.map(|id| id.0),
        });
    }
    let drawings: HashMap<String, Filed> = drawings.into_iter().map(|d| (d.container_id.clone(), d)).collect();
    let used = |codes: fn(&Package) -> Option<&String>| -> HashSet<String> {
        packages.iter().filter_map(codes).filter(|code| !code.is_empty()).map(|code| code.to_uppercase()).collect()
    };
    let disciplines = used(|p| p.discipline_code.as_ref());
    let forms = used(|p| p.form_code.as_ref());
    let mut facts = Vec::new();
    for c in containers {
        let discipline = upper(c.discipline_code.as_deref());
        let form = upper(c.form_code.as_deref());
        let drawing = drawings.get(&c.id);
        if !(drawing.is_some()
            || pinned.contains(&c.id)
            || full.contains(&c.container_code)
            || (c.discipline_code.is_some() && disciplines.contains(&discipline))
            || (c.form_code.is_some() && forms.contains(&form)))
        {
            continue;
        }
        let marked = match c.metadata.as_deref().map(serde_json::from_str::<Value>) {
            Some(Ok(Value::Object(map))) => map.contains_key(FRAME_MARKER),
            _ => false,
        };
        if marked || drawing.is_some_and(|d| d.superseded) {
            continue;
        }
        let title = drawing.and_then(|d| truthy(Some(&d.title))).map_or(c.title, str::to_owned);
        facts.push(Fact {
            candidate: Candidate {
                container_id: c.id,
                code: c.container_code,
                sequence: c.sequence_number,
                suitability: c.suitability_code,
                cde_state: c.cde_state,
                has_revision: c.current_revision_id.is_some(),
                linked: false,
                revision_date: c.revision_date,
                revision_id: c.current_revision_id,
                title,
            },
            deliverable_id: drawing.and_then(|d| d.deliverable_id.clone()),
            phase_code: drawing.and_then(|d| d.phase_code.clone()),
            discipline,
            form,
            originator: upper(c.originator_code.as_deref()),
        });
    }
    let originators = roles.into_iter().map(|(id, code)| (id, upper(code.as_deref()))).collect();
    Ok(View { today, targets, packages, sheets, facts, originators })
}

impl View {
    /// Containers that may hold the sheets of a package: linked to it, pinned, or in its naming scope.
    fn scoped(&self, row: &Package) -> Vec<Candidate> {
        let lines = self.sheets.get(&row.id.0).map(Vec::as_slice).unwrap_or_default();
        let pinned: HashSet<&str> = lines.iter().filter_map(|line| line.container_id.as_deref()).collect();
        let full: HashSet<String> = lines.iter().map(|line| norm(&line.code)).collect();
        let originator = row.role_id.as_ref().and_then(|role| self.originators.get(&role.0)).map_or("", String::as_str);
        let discipline = truthy(row.discipline_code.as_deref()).map(str::to_uppercase);
        let form = truthy(row.form_code.as_deref()).map(str::to_uppercase);
        let narrowed = discipline.is_some() || form.is_some() || !originator.is_empty();
        let mut out = Vec::new();
        for fact in &self.facts {
            let linked = fact.deliverable_id.as_deref() == Some(row.id.0.as_str());
            if linked || pinned.contains(fact.candidate.container_id.as_str()) {
                out.push(Candidate { linked, ..fact.candidate.clone() });
                continue;
            }
            if fact.deliverable_id.is_some() {
                continue;
            }
            let phases = (truthy(fact.phase_code.as_deref()), truthy(row.phase_code.as_deref()));
            let within = narrowed
                && discipline.as_ref().is_none_or(|code| *code == fact.discipline)
                && form.as_ref().is_none_or(|code| *code == fact.form)
                && (originator.is_empty() || fact.originator == originator)
                && phases.0.zip(phases.1).is_none_or(|(a, b)| a == b);
            if within || full.contains(&norm(&fact.candidate.code)) {
                out.push(fact.candidate.clone());
            }
        }
        out
    }

    /// The suitability a package has to reach.
    pub fn target<'a>(&'a self, row: &'a Package) -> Option<&'a str> {
        truthy(row.target_suitability.as_deref())
            .or_else(|| self.targets.get(row.phase_code.as_deref().unwrap_or_default()).and_then(Value::as_str))
    }

    pub fn verdict(&self, row: &Package) -> Verdict {
        let terms = Terms {
            default_target: self.target(row),
            today: &self.today,
            planned_count: if row.required { row.planned_count.into() } else { 0 },
            waived: row.waived,
        };
        let expected = self.sheets.get(&row.id.0).map(Vec::as_slice).unwrap_or_default();
        evaluate(expected, &self.scoped(row), &terms)
    }
}

/// What is stored on the package already, `{}` for nothing.
fn stored(row: &Package) -> Value {
    match &row.completeness.0 {
        Value::Object(map) => Value::Object(map.clone()),
        _ => json!({}),
    }
}

/// The verdicts of every package, or `STALE` where Python would write one.
pub(crate) fn current(view: &View) -> Result<Vec<Verdict>, Stop> {
    let mut out = Vec::new();
    for row in &view.packages {
        let verdict = view.verdict(row);
        if stored(row) != json!(verdict.summary) {
            return Err(STALE);
        }
        out.push(verdict);
    }
    Ok(out)
}

/// `refresh`: evaluate every package, cache what changed and say which changes are announced.
pub(crate) async fn refresh(change: &mut Change, project: &str) -> Result<(View, Vec<Verdict>, Vec<Event>), Stop> {
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))")
        .bind(format!("design_management:completeness:{project}"))
        .execute(change.db())
        .await?;
    let mut view = load(change.db(), project).await?;
    let mut verdicts = Vec::new();
    let mut events = Vec::new();
    for at in 0..view.packages.len() {
        let row = &view.packages[at];
        let verdict = view.verdict(row);
        let previous = stored(row);
        let summary = json!(verdict.summary);
        let now = &verdict.summary;
        let first_derived = previous == json!({}) && (now.derived || now.state == "no_plan");
        let before = previous.get("signature").map_or(Some(NO_PLAN), Value::as_str);
        if !first_derived && before != Some(now.signature.as_str()) {
            let previous_state = previous.get("state").and_then(Value::as_str).filter(|state| !state.is_empty());
            events.push(Event {
                name: CHANGED,
                source_module: "oe_design_management",
                object: format!("design_deliverable:{}", row.id.0),
                data: json!({
                    "project_id": project, "deliverable_id": row.id.0, "code": row.code, "state": now.state,
                    "previous_state": previous_state.unwrap_or("no_plan"), "expected": now.expected,
                    "present": now.present, "missing": now.missing, "wrong_status": now.wrong_status,
                    "extras": now.extras,
                }),
            });
        }
        if previous != summary {
            sqlx::query(
                "UPDATE oe_design_deliverable SET completeness = $2::text::json, completeness_state = $3, \
                 updated_at = clock_timestamp() WHERE id = $1",
            )
            .bind(&row.id.0)
            .bind(dumps(&summary))
            .bind(now.state)
            .execute(change.db())
            .await?;
            let row = &mut view.packages[at];
            row.completeness = Stored(summary);
            now.state.clone_into(&mut row.completeness_state);
        }
        verdicts.push(verdict);
    }
    Ok((view, verdicts, events))
}

pub(crate) fn announce(events: Vec<Event>) -> Events {
    if events.is_empty() { Events::Silent("no verdict changed") } else { Events::Send(events) }
}

fn audit(entity_type: &'static str, id: &str, action: &'static str, metadata: Value) -> History {
    let metadata = match metadata {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    History::Rows(vec![Activity { entity_type, entity_id: id.to_owned(), action, module: None, metadata }])
}

// The release gate.

/// `completeness_refusal` of a write: whether a `block` gate refuses, and the events of the refresh.
pub(crate) async fn refreshed_block(
    change: &mut Change,
    project: &str,
    revisions: &[String],
) -> Result<(bool, Vec<Event>), Stop> {
    let mode = gate_mode(change.db(), project).await?;
    if mode == "off" || revisions.is_empty() {
        return Ok((false, Vec::new()));
    }
    let containers = containers_of(change.db(), revisions).await?;
    let (view, verdicts, events) = refresh(change, project).await?;
    Ok((mode == "block" && !gate(mode, &view, &verdicts, &containers).incomplete.is_empty(), events))
}

/// The verdicts of a project, loaded when a flag of a release first needs them.
#[derive(Default)]
pub(crate) struct Judged(Option<(View, Vec<Verdict>)>);

impl Judged {
    /// Whether a `block` gate refuses these revisions. Any other gate than `off` evaluates in Python too, so a
    /// verdict that would change is left to it.
    pub async fn blocks(
        &mut self,
        db: &mut PgConnection,
        project: &str,
        mode: &'static str,
        revisions: &[String],
    ) -> Result<bool, Stop> {
        if mode == "off" || revisions.is_empty() {
            return Ok(false);
        }
        let containers = containers_of(db, revisions).await?;
        if self.0.is_none() {
            let view = load(db, project).await?;
            let verdicts = current(&view)?;
            self.0 = Some((view, verdicts));
        }
        let Some((view, verdicts)) = &self.0 else { return Err(STALE) };
        Ok(mode == "block" && !gate(mode, view, verdicts, &containers).incomplete.is_empty())
    }
}

pub(crate) async fn gate_mode(db: &mut PgConnection, project: &str) -> Result<&'static str, Stop> {
    let mode: Option<String> =
        sqlx::query_scalar("SELECT completeness_gate FROM oe_design_setup WHERE project_id = $1")
            .bind(project)
            .fetch_optional(db)
            .await?;
    Ok(match mode.as_deref() {
        None | Some("off") => "off",
        Some("block") => "block",
        Some(_) => "warn",
    })
}

/// The containers of these revisions, whatever their project.
pub(crate) async fn containers_of(db: &mut PgConnection, revisions: &[String]) -> Result<HashSet<String>, Stop> {
    let found: Vec<String> = sqlx::query_scalar("SELECT container_id::text FROM oe_cde_revision WHERE id = ANY($1)")
        .bind(revisions)
        .fetch_all(db)
        .await?;
    Ok(found.into_iter().collect())
}

#[derive(Serialize)]
struct Gate {
    mode: &'static str,
    packages: Vec<Value>,
    incomplete: Vec<Value>,
}

/// The packages with an expected list that the containers belong to.
fn gate(mode: &'static str, view: &View, verdicts: &[Verdict], containers: &HashSet<String>) -> Gate {
    let mut packages = Vec::new();
    let mut incomplete = Vec::new();
    for (row, verdict) in view.packages.iter().zip(verdicts) {
        let summary = &verdict.summary;
        if summary.derived || summary.state == "no_plan" || summary.state == "waived" {
            continue;
        }
        let mine = verdict.sheets.iter().filter_map(|sheet| sheet.container_id.clone());
        let linked = view.scoped(row).into_iter().filter(|c| c.linked).map(|c| c.container_id);
        if mine.chain(linked).any(|container| containers.contains(&container)) {
            let entry = head(row, verdict, false);
            if summary.state == "incomplete" {
                incomplete.push(entry.clone());
            }
            packages.push(entry);
        }
    }
    Gate { mode, packages, incomplete }
}

/// `{"deliverable_id", "code", "title"[, "phase_code"]} | summary`.
fn head(row: &Package, verdict: &Verdict, phase: bool) -> Value {
    let mut out = Map::new();
    out.insert("deliverable_id".to_owned(), Value::from(row.id.0.clone()));
    out.insert("code".to_owned(), Value::from(row.code.clone()));
    out.insert("title".to_owned(), Value::from(row.title.clone()));
    if phase {
        out.insert("phase_code".to_owned(), json!(row.phase_code));
    }
    if let Value::Object(summary) = json!(verdict.summary) {
        out.extend(summary);
    }
    Value::Object(out)
}

async fn revisions_of(db: &mut PgConnection, ctx: &Ctx, project: &str) -> Result<Vec<String>, Stop> {
    let stored: Option<Option<String>> =
        sqlx::query_scalar("SELECT revision_ids::text FROM oe_design_release WHERE id = $1 AND project_id = $2")
            .bind(ctx.id("rid")?)
            .bind(project)
            .fetch_optional(db)
            .await?;
    let stored = stored.ok_or_else(|| NAMED.not_found(ctx, "release_not_found"))?;
    match stored {
        Some(text) => Ok(serde_json::from_str::<Option<Vec<String>>>(&text).map_err(|_| REFUSED)?.unwrap_or_default()),
        None => Ok(Vec::new()),
    }
}

async fn release_completeness(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let revisions = revisions_of(&mut db, &ctx, project).await?;
    let mode = gate_mode(&mut db, project).await?;
    if mode == "off" || revisions.is_empty() {
        return Reply::json(&Gate { mode, packages: Vec::new(), incomplete: Vec::new() });
    }
    let containers = containers_of(&mut db, &revisions).await?;
    let view = load(&mut db, project).await?;
    let verdicts = current(&view)?;
    Reply::json(&gate(mode, &view, &verdicts, &containers))
}

/// `GateCheck`.
pub(crate) struct Revisions(Vec<String>);

impl Input for Revisions {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["revision_ids"])?;
        match fields.get("revision_ids", list(0, 2000, id))?.sent() {
            Some(None) => Err(REFUSED),
            sent => Ok(Self(sent.flatten().unwrap_or_default())),
        }
    }
}

async fn gate_check(ctx: Ctx, _: Principal, new: Revisions, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let mode = gate_mode(change.db(), project).await?;
    let (answer, events) = if mode == "off" || new.0.is_empty() {
        (Gate { mode, packages: Vec::new(), incomplete: Vec::new() }, Vec::new())
    } else {
        let containers = containers_of(change.db(), &new.0).await?;
        let (view, verdicts, events) = refresh(&mut change, project).await?;
        (gate(mode, &view, &verdicts, &containers), events)
    };
    let reply = Reply::json(&answer)?;
    Ok(change.done(reply, History::Silent("Python keeps no history of a check"), announce(events)))
}

#[derive(Serialize)]
struct Totals {
    packages: usize,
    complete: usize,
    complete_pct: Option<f64>,
    missing_sheets: i64,
    wrong_status_sheets: usize,
    late_sheets: usize,
}

async fn overview(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let view = load(&mut db, project).await?;
    let verdicts = current(&view)?;
    let planned: Vec<_> = verdicts
        .iter()
        .map(|verdict| &verdict.summary)
        .filter(|s| s.state == "complete" || s.state == "incomplete")
        .collect();
    let complete = planned.iter().filter(|s| s.state == "complete").count();
    let percent = if planned.is_empty() {
        None
    } else {
        #[allow(clippy::cast_precision_loss)]
        let share = 100.0 * complete as f64 / planned.len() as f64;
        Some(format!("{share:.1}").parse::<f64>().map_err(|_| REFUSED)?)
    };
    let totals = Totals {
        packages: planned.len(),
        complete,
        complete_pct: percent,
        missing_sheets: planned.iter().map(|s| (s.expected - s.present).max(0)).sum(),
        wrong_status_sheets: planned.iter().map(|s| s.wrong_status.len()).sum(),
        late_sheets: planned.iter().map(|s| s.late.len()).sum(),
    };
    let items: Vec<Value> = view.packages.iter().zip(&verdicts).map(|(row, v)| head(row, v, true)).collect();
    let gate = gate_mode(&mut db, project).await?;
    Reply::json(&json!({"items": items, "totals": totals, "gate": gate}))
}

// The expected list.

#[derive(Serialize)]
struct Grid<'a> {
    #[serde(flatten)]
    summary: &'a crate::completeness::Summary,
    sheets: &'a [crate::completeness::Sheet],
}

#[derive(Serialize)]
struct WithState<'a> {
    #[serde(flatten)]
    row: &'a Package,
    state: &'a str,
}

async fn sheets_list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let did = ctx.id("did")?;
    let mut db = ctx.pool.acquire().await?;
    let view = load(&mut db, project).await?;
    let at = view
        .packages
        .iter()
        .position(|row| row.id.0 == did)
        .ok_or_else(|| NAMED.not_found(&ctx, "deliverable_not_found"))?;
    let verdicts = current(&view)?;
    let (row, verdict) = (&view.packages[at], &verdicts[at]);
    let gate = gate_mode(&mut db, project).await?;
    Reply::json(&json!({
        "deliverable": WithState { row, state: &row.status },
        "verdict": Grid { summary: &verdict.summary, sheets: &verdict.sheets },
        "gate": gate,
    }))
}

/// The package of the path under a row lock, or the refusal.
async fn held_package(change: &mut Change, ctx: &Ctx, project: &str, did: &str) -> Result<Package, Stop> {
    let found: Option<Package> = sqlx::query_as(packages!("WHERE t.id = $1 AND t.project_id = $2 FOR UPDATE"))
        .bind(did)
        .bind(project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    found.ok_or_else(|| NAMED.not_found(ctx, "deliverable_not_found"))
}

async fn codes_of(db: &mut PgConnection, deliverable: &str, but: &str) -> Result<HashSet<String>, Stop> {
    let codes: Vec<String> =
        sqlx::query_scalar("SELECT code FROM oe_design_expected_sheet WHERE deliverable_id = $1 AND id <> $2")
            .bind(deliverable)
            .bind(but)
            .fetch_all(db)
            .await?;
    Ok(codes.iter().map(|code| seq_key(code)).collect())
}

async fn next_order(db: &mut PgConnection, deliverable: &str) -> Result<i32, Stop> {
    let last: Option<i32> =
        sqlx::query_scalar("SELECT max(sort_order) FROM oe_design_expected_sheet WHERE deliverable_id = $1")
            .bind(deliverable)
            .fetch_one(db)
            .await?;
    last.unwrap_or_default().checked_add(1).ok_or(REFUSED)
}

async fn own_container(db: &mut PgConnection, project: &str, container: &str) -> Result<(), Stop> {
    let found: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_cde_container WHERE id = $1 AND project_id = $2)")
            .bind(container)
            .bind(project)
            .fetch_one(db)
            .await?;
    if found { Ok(()) } else { Err(REFUSED) }
}

/// A date of the pattern `DueDate`.
fn due(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| {
        text.bytes().enumerate().all(|(at, byte)| if at == 4 || at == 7 { byte == b'-' } else { byte.is_ascii_digit() })
    })
}

/// A field that may be left out but never sent as `null`.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(REFUSED),
        sent => Ok(sent.flatten()),
    }
}

/// `SheetIn`.
pub(crate) struct SheetBody {
    code: Option<String>,
    title: Option<String>,
    suitability: Option<Option<String>>,
    due_date: Option<Option<String>>,
    required: Option<bool>,
    order: Option<i64>,
    container: Option<Option<String>>,
    note: Option<String>,
    sent: Vec<&'static str>,
}

impl Input for SheetBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const NAMES: [&str; 8] =
            ["code", "container_id", "due_date", "note", "required", "required_suitability", "sort_order", "title"];
        fields.only_known(&NAMES)?;
        let mut sent = Vec::new();
        // The names in alphabetical order, as the history lists them.
        for name in NAMES {
            if fields.get(name, |_| Some(()))?.sent().is_some() {
                sent.push(name);
            }
        }
        Ok(Self {
            code: kept(fields.get("code", stripped(1, 255))?.sent())?,
            title: kept(fields.get("title", stripped(0, 500))?.sent())?,
            suitability: fields.get("required_suitability", one_of(&SUITABILITIES))?.sent(),
            due_date: fields.get("due_date", due)?.sent(),
            required: kept(fields.get("required", flag)?.sent())?,
            order: kept(fields.get("sort_order", whole(0, i32::MAX.into()))?.sent())?,
            container: fields.get("container_id", id)?.sent(),
            note: kept(fields.get("note", stripped(0, 4000))?.sent())?,
            sent,
        })
    }
}

async fn line_reply(db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let line: Line = sqlx::query_as(lines!("WHERE t.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    Reply::json(&line)
}

struct NewLine<'a> {
    code: &'a str,
    title: &'a str,
    suitability: Option<&'a str>,
    due_date: Option<&'a str>,
    required: bool,
    order: i32,
    container: Option<&'a str>,
    note: &'a str,
}

async fn insert(db: &mut PgConnection, project: &str, deliverable: &str, line: NewLine<'_>) -> Result<String, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_expected_sheet (id, created_at, updated_at, project_id, deliverable_id, code, \
         title, required_suitability, due_date, required, sort_order, container_id, note) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(deliverable)
    .bind(line.code)
    .bind(line.title)
    .bind(line.suitability)
    .bind(line.due_date)
    .bind(line.required)
    .bind(line.order)
    .bind(line.container)
    .bind(line.note)
    .execute(db)
    .await?;
    Ok(id)
}

async fn add(ctx: Ctx, _: Principal, new: SheetBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let code = new.code.ok_or(REFUSED)?;
    let package = held_package(&mut change, &ctx, project, ctx.id("did")?).await?;
    if codes_of(change.db(), &package.id.0, "").await?.contains(&seq_key(&code)) {
        return Err(REFUSED);
    }
    let order = match new.order.filter(|order| *order != 0) {
        Some(order) => i32::try_from(order).map_err(|_| REFUSED)?,
        None => next_order(change.db(), &package.id.0).await?,
    };
    let container = new.container.flatten();
    if let Some(container) = &container {
        own_container(change.db(), project, container).await?;
    }
    let line = NewLine {
        code: &code,
        title: new.title.as_deref().unwrap_or_default(),
        suitability: new.suitability.as_ref().and_then(Option::as_deref),
        due_date: new.due_date.as_ref().and_then(Option::as_deref),
        required: new.required.unwrap_or(true),
        order,
        container: container.as_deref(),
        note: new.note.as_deref().unwrap_or_default(),
    };
    let id = insert(change.db(), project, &package.id.0, line).await?;
    let (_, _, events) = refresh(&mut change, project).await?;
    let reply = line_reply(change.db(), &id).await?.created();
    let history = audit("design_expected_sheet", &id, "created", json!({"code": code}));
    Ok(change.done(reply, history, announce(events)))
}

#[derive(FromRow)]
struct Held {
    deliverable_id: String,
    code: String,
    title: String,
    required_suitability: Option<String>,
    due_date: Option<String>,
    required: bool,
    sort_order: i32,
    container_id: Option<String>,
    note: String,
}

async fn held_line(change: &mut Change, ctx: &Ctx, project: &str) -> Result<Held, Stop> {
    let found: Option<Held> = sqlx::query_as(
        "SELECT deliverable_id::text AS deliverable_id, code, title, required_suitability, due_date, required, \
         sort_order, container_id::text AS container_id, note FROM oe_design_expected_sheet \
         WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(ctx.id("sid")?)
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    found.ok_or_else(|| NAMED.not_found(ctx, "sheet_not_found"))
}

async fn patch(ctx: Ctx, _: Principal, new: SheetBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let sid = ctx.id("sid")?;
    let line = held_line(&mut change, &ctx, project).await?;
    let mut update = Update::new("oe_design_expected_sheet");
    if let Some(code) = new.code {
        if codes_of(change.db(), &line.deliverable_id, sid).await?.contains(&seq_key(&code)) {
            return Err(REFUSED);
        }
        update.set("code", &line.code, code);
    }
    if let Some(title) = new.title {
        update.set("title", &line.title, title);
    }
    if let Some(suitability) = new.suitability {
        update.set("required_suitability", &line.required_suitability, suitability);
    }
    if let Some(date) = new.due_date {
        update.set("due_date", &line.due_date, date);
    }
    if let Some(required) = new.required {
        update.set("required", &line.required, required);
    }
    if let Some(order) = new.order {
        update.set("sort_order", &line.sort_order, i32::try_from(order).map_err(|_| REFUSED)?);
    }
    if let Some(note) = new.note {
        update.set("note", &line.note, note);
    }
    if let Some(container) = new.container {
        if let Some(container) = &container {
            own_container(change.db(), project, container).await?;
        }
        update.set("container_id", &line.container_id, container);
    }
    update.run(sid, change.db()).await?;
    let (_, _, events) = refresh(&mut change, project).await?;
    let reply = line_reply(change.db(), sid).await?;
    let history = audit("design_expected_sheet", sid, "updated", json!({"fields": new.sent}));
    Ok(change.done(reply, history, announce(events)))
}

async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let sid = ctx.id("sid")?;
    let line = held_line(&mut change, &ctx, project).await?;
    sqlx::query("DELETE FROM oe_design_expected_sheet WHERE id = $1").bind(sid).execute(change.db()).await?;
    let (_, _, events) = refresh(&mut change, project).await?;
    let history = audit("design_expected_sheet", sid, "deleted", json!({"code": line.code}));
    Ok(change.done(Reply::empty(), history, announce(events)))
}

/// `SheetGenerate`.
pub(crate) struct Range {
    start: Option<i64>,
    end: Option<i64>,
    pad: i64,
    prefix: String,
    suffix: String,
    from_planned_count: bool,
    template: String,
    suitability: Option<String>,
    due_date: Option<String>,
}

impl Input for Range {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "start",
            "end",
            "pad",
            "prefix",
            "suffix",
            "from_planned_count",
            "title_template",
            "required_suitability",
            "due_date",
        ])?;
        let range = Self {
            start: kept(fields.get("start", whole(0, 99_999))?.sent())?,
            end: fields.get("end", whole(0, 99_999))?.optional(),
            pad: kept(fields.get("pad", whole(0, 6))?.sent())?.unwrap_or(3),
            prefix: kept(fields.get("prefix", stripped(0, 60))?.sent())?.unwrap_or_default(),
            suffix: kept(fields.get("suffix", stripped(0, 30))?.sent())?.unwrap_or_default(),
            from_planned_count: kept(fields.get("from_planned_count", flag)?.sent())?.unwrap_or_default(),
            template: kept(fields.get("title_template", stripped(0, 500))?.sent())?.unwrap_or_default(),
            suitability: fields.get("required_suitability", one_of(&SUITABILITIES))?.optional(),
            due_date: fields.get("due_date", due)?.optional(),
        };
        if !range.from_planned_count && range.end.is_none() { Err(REFUSED) } else { Ok(range) }
    }
}

async fn generate(ctx: Ctx, _: Principal, new: Range, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let package = held_package(&mut change, &ctx, project, ctx.id("did")?).await?;
    let (start, end) = if new.from_planned_count {
        (1, package.planned_count.into())
    } else {
        (new.start.filter(|start| *start != 0).unwrap_or(1), new.end.unwrap_or_default())
    };
    let pad = usize::try_from(new.pad).map_err(|_| REFUSED)?;
    let codes = code_range(start, end, pad, &new.prefix, &new.suffix).ok_or(REFUSED)?;
    let known = codes_of(change.db(), &package.id.0, "").await?;
    let mut order = next_order(change.db(), &package.id.0).await?;
    let mut created = 0;
    for (number, code) in (start..=end).zip(&codes) {
        if known.contains(&seq_key(code)) {
            continue;
        }
        let title = new.template.replace("{n}", &number.to_string()).replace("{code}", code);
        let line = NewLine {
            code,
            title: &title,
            suitability: new.suitability.as_deref(),
            due_date: new.due_date.as_deref(),
            required: true,
            order,
            container: None,
            note: "",
        };
        insert(change.db(), project, &package.id.0, line).await?;
        order += 1;
        created += 1;
    }
    let (_, _, events) = refresh(&mut change, project).await?;
    let counts = json!({"created": created, "updated": 0, "removed": 0});
    let reply = Reply::json(&counts)?;
    let history = audit("design_deliverable", &package.id.0, "sheets_generated", counts);
    Ok(change.done(reply, history, announce(events)))
}

// The packages themselves.

/// The state a package has by its linked drawings.
async fn computed_state(db: &mut PgConnection, view: &View, row: &Package) -> Result<&'static str, Stop> {
    let linked: Vec<(String, Option<String>, bool)> = sqlx::query_as(
        "SELECT c.cde_state, c.suitability_code, c.current_revision_id IS NOT NULL \
           FROM oe_cde_container c JOIN oe_design_drawing d ON d.container_id = c.id \
          WHERE d.deliverable_id = $1 AND d.project_id = $2",
    )
    .bind(&row.id.0)
    .bind(&row.project_id.0)
    .fetch_all(db)
    .await?;
    let drawings = linked.iter().map(|(state, code, revision)| (state.as_str(), code.as_deref(), *revision));
    Ok(deliverable_state(drawings, row.planned_count.into(), view.target(row), row.waived))
}

#[derive(Serialize)]
struct Shown<'a> {
    #[serde(flatten)]
    row: &'a Package,
    state: &'a str,
    can: Value,
}

fn shown(row: &Package, edit: bool) -> Shown<'_> {
    let flag = |applies: bool| {
        let reason = (!edit).then_some("forbidden");
        json!({"allowed": applies && edit, "applies": applies, "reason": reason})
    };
    let can = json!({"transitions": {}, "waive": flag(!row.waived), "unwaive": flag(row.waived)});
    Shown { row, state: &row.status, can }
}

async fn deliverables(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let view = load(&mut db, project).await?;
    for row in &view.packages {
        if computed_state(&mut db, &view, row).await? != row.status {
            return Err(STALE);
        }
    }
    current(&view)?;
    let order: Vec<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_design_deliverable WHERE project_id = $1 ORDER BY phase_code, code",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let edit = ctx.holds(&user, "design.edit")?;
    let phase = ctx.query("phase_code").filter(|phase| !phase.is_empty());
    let mut items = Vec::new();
    for id in order {
        let row = view.packages.iter().find(|row| row.id.0 == id).ok_or(STALE)?;
        if phase.is_none_or(|phase| row.phase_code.as_deref() == Some(phase)) {
            items.push(shown(row, edit));
        }
    }
    page(items)
}

/// `DeliverableIn` on a change. The code may be sent and is not looked at.
pub(crate) struct Changes {
    title: Option<String>,
    phase: Option<Option<String>>,
    role: Option<Option<String>>,
    discipline: Option<Option<String>>,
    form: Option<Option<String>>,
    node: Option<Option<String>>,
    count: Option<i64>,
    rationale: Option<String>,
    activity: Option<Option<String>>,
    required: Option<bool>,
    required_for: Option<Vec<String>>,
    target: Option<Option<String>>,
    waived: Option<bool>,
    waived_rationale: Option<String>,
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "title",
            "phase_code",
            "role_id",
            "discipline_code",
            "form_code",
            "wbs_node_id",
            "planned_count",
            "planned_count_rationale",
            "schedule_activity_id",
            "required",
            "required_for",
            "target_suitability",
            "waived",
            "waived_rationale",
        ])?;
        // Python ignores a code here; a body that names one is rare enough to be left to it.
        if kept(fields.get("code", stripped(1, 40))?.sent())?.is_some() {
            return Err(REFUSED);
        }
        Ok(Self {
            title: kept(fields.get("title", stripped(0, 255))?.sent())?,
            phase: fields.get("phase_code", stripped(1, 64))?.sent(),
            role: fields.get("role_id", id)?.sent(),
            discipline: fields.get("discipline_code", stripped(0, 20))?.sent(),
            form: fields.get("form_code", stripped(0, 20))?.sent(),
            node: fields.get("wbs_node_id", id)?.sent(),
            count: kept(fields.get("planned_count", whole(0, 10_000))?.sent())?,
            rationale: kept(fields.get("planned_count_rationale", stripped(0, 4000))?.sent())?,
            activity: fields.get("schedule_activity_id", id)?.sent(),
            required: kept(fields.get("required", flag)?.sent())?,
            required_for: kept(fields.get("required_for", list(0, usize::MAX, id))?.sent())?,
            target: fields.get("target_suitability", one_of(&SUITABILITIES))?.sent(),
            waived: kept(fields.get("waived", flag)?.sent())?,
            waived_rationale: kept(fields.get("waived_rationale", stripped(0, 4000))?.sent())?,
        })
    }
}

/// `dr.rationale_error`: a reason of fewer than ten characters is none.
fn reason(text: Option<&str>) -> Result<&str, Stop> {
    text.filter(|text| text.trim().chars().count() >= 10).ok_or(REFUSED)
}

async fn patch_deliverable(ctx: Ctx, user: Principal, new: Changes, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let did = ctx.id("did")?;
    let row = held_package(&mut change, &ctx, project, did).await?;
    let mut update = Update::new("oe_design_deliverable");
    if let Some(count) = new.count {
        let count = i32::try_from(count).map_err(|_| REFUSED)?;
        if count < row.planned_count {
            let text = reason(new.rationale.as_deref())?.to_owned();
            update.set("planned_count_rationale", &row.planned_count_rationale, text);
        }
        update.set("planned_count", &row.planned_count, count);
    }
    if let Some(waived) = new.waived {
        if waived {
            reason(new.waived_rationale.as_deref())?;
        }
        update.set("waived", &row.waived, waived);
        update.set("waived_rationale", &row.waived_rationale, new.waived_rationale.unwrap_or_default());
    }
    // Without a phase model every phase goes; with one Python judges.
    let pinned: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_governance_model WHERE project_id = $1)")
        .bind(project)
        .fetch_one(change.db())
        .await?;
    if pinned && new.phase.is_some() {
        return Err(REFUSED);
    }
    if let Some(node) = new.node {
        if let Some(node) = &node {
            let open: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_projects_wbs WHERE id = $1 AND project_id = $2 \
                 AND coalesce(metadata::jsonb -> 'closed', 'false'::jsonb) IN \
                 ('false'::jsonb, 'null'::jsonb, '0'::jsonb, '\"\"'::jsonb))",
            )
            .bind(node)
            .bind(project)
            .fetch_one(change.db())
            .await?;
            if !open {
                return Err(REFUSED);
            }
        }
        update.set("wbs_node_id", &row.wbs_node_id.as_ref().map(|id| id.0.clone()), node);
    }
    if let Some(Some(role)) = &new.role {
        let found: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_design_role WHERE id = $1 AND project_id = $2)")
                .bind(role)
                .bind(project)
                .fetch_one(change.db())
                .await?;
        if !found {
            return Err(REFUSED);
        }
    }
    if let Some(title) = new.title {
        update.set("title", &row.title, title);
    }
    if let Some(phase) = new.phase {
        update.set("phase_code", &row.phase_code, phase);
    }
    if let Some(discipline) = new.discipline {
        update.set("discipline_code", &row.discipline_code, discipline);
    }
    if let Some(form) = new.form {
        update.set("form_code", &row.form_code, form);
    }
    if let Some(required) = new.required {
        update.set("required", &row.required, required);
    }
    if let Some(role) = new.role {
        update.set("role_id", &row.role_id.as_ref().map(|id| id.0.clone()), role);
    }
    if let Some(activity) = new.activity {
        update.set("schedule_activity_id", &row.schedule_activity_id.as_ref().map(|id| id.0.clone()), activity);
    }
    if let Some(target) = new.target {
        update.set("target_suitability", &row.target_suitability, target);
    }
    if let Some(required_for) = new.required_for {
        let required_for = json!(required_for);
        if required_for != row.required_for.0 {
            update.put("required_for", dumps(&required_for), "::text::json");
        }
    }
    update.run(did, change.db()).await?;
    // The state of the changed row, then the sheet sets of every package.
    let view = load(change.db(), project).await?;
    let row = view.packages.iter().find(|row| row.id.0 == did).ok_or(REFUSED)?;
    let state = computed_state(change.db(), &view, row).await?;
    if state != row.status {
        sqlx::query("UPDATE oe_design_deliverable SET status = $2, updated_at = clock_timestamp() WHERE id = $1")
            .bind(did)
            .bind(state)
            .execute(change.db())
            .await?;
    }
    let before = stored(row);
    let (view, _, events) = refresh(&mut change, project).await?;
    let row = view.packages.iter().find(|row| row.id.0 == did).ok_or(REFUSED)?;
    let mut fresh: Package =
        sqlx::query_as(packages!("WHERE t.id = $1")).bind(&row.id.0).fetch_one(change.db()).await.map_err(failed)?;
    // Python answers a verdict it has just written in the order it computed it, not in the database's.
    if before != row.completeness.0 {
        fresh.completeness = Stored(row.completeness.0.clone());
    }
    let reply = Reply::json(&shown(&fresh, ctx.holds(&user, "design.edit")?))?;
    let history = audit("design_deliverable", did, "updated", json!({}));
    Ok(change.done(reply, history, announce(events)))
}
