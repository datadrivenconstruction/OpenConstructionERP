//! What the dispatcher asks of the bookings: the curve of one, the overbooked people and machines
//! of a window, and a saved levelling that was applied or taken back.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, Written,
    ask, body,
    json::dumps,
    moment, new_id, projects,
    stored::{Id, Record, Stored, failed, plain},
    text,
};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::Value;
use sqlx::{FromRow, PgConnection};

use crate::reads::moment_asked;

pub(crate) mod plan;

use plan::{Params, Plan};

const READ: &str = "resources.read";

pub(crate) fn declare(module: Module) -> Module {
    let company = Access::Permission(READ);
    let record = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the record" };
    module
        .get("get_curve", "/api/v1/resources/assignments/{assignment_id}/curve", record, State::On, curve)
        .get("board_conflicts", "/api/v1/resources/board/conflicts", company, State::On, conflicts)
        .get(
            "levelling_scenario_get",
            "/api/v1/resources/portfolio/leveling/scenarios/{scenario_id}",
            record,
            State::On,
            scenario,
        )
        .write_body(
            "levelling_preview",
            Method::POST,
            "/api/v1/resources/portfolio/leveling/preview",
            record,
            State::On,
            preview,
        )
        .write_body(
            "levelling_scenario_create",
            Method::POST,
            "/api/v1/resources/portfolio/leveling/scenarios",
            Access::NoProject {
                permission: Some("resources.update"),
                reason: "the handler checks the project that is asked for",
            },
            State::On,
            create_scenario,
        )
}

/// Stored JSON in the shape its schema promises. Python words what does not fit.
pub(crate) fn shaped<T: DeserializeOwned>(text: &str) -> Result<T, Stop> {
    serde_json::from_str(text).map_err(|_| Stop::Forward("stored planning data of another shape"))
}

pub(crate) fn numbers(values: impl IntoIterator<Item = f64>) -> Result<(), Stop> {
    if values.into_iter().all(plain) { Ok(()) } else { Err(Stop::Forward("a number Python writes its own way")) }
}

#[derive(FromRow)]
struct CurveRow {
    project_id: Option<String>,
    id: Option<Id>,
    assignment_id: Id,
    curve_type: Option<String>,
    manual_weights: Option<String>,
    created_at: Option<String>,
    updated_at: Option<String>,
}

#[derive(Serialize)]
struct Curve {
    id: Id,
    assignment_id: Id,
    curve_type: Option<String>,
    manual_weights: Vec<f64>,
    created_at: Option<String>,
    updated_at: Option<String>,
}

async fn curve(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<CurveRow> = sqlx::query_as(concat!(
        "SELECT a.project_id, c.id, a.id AS assignment_id, c.curve_type, c.manual_weights::text AS manual_weights, ",
        moment!("c.created_at"),
        " AS created_at, ",
        moment!("c.updated_at"),
        " AS updated_at FROM oe_resources_assignment a \
         LEFT JOIN oe_resources_assignment_curve c ON c.assignment_id = a.id WHERE a.id = $1"
    ))
    .bind(ctx.id("assignment_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such booking"))?;
    if let Some(project) = &row.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let id = row.id.ok_or(Stop::Forward("a booking without a curve"))?;
    let manual_weights: Vec<f64> = shaped(row.manual_weights.as_deref().unwrap_or("null"))?;
    numbers(manual_weights.iter().copied())?;
    Reply::json(&Curve {
        id,
        assignment_id: row.assignment_id,
        curve_type: row.curve_type,
        manual_weights,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

/// A booking that counts, with its ends as text and as microseconds.
#[derive(Clone, FromRow)]
struct Booking {
    id: String,
    resource_id: String,
    resource_name: Option<String>,
    percent: i64,
    start_at: String,
    end_at: String,
    begins: i64,
    ends: i64,
}

#[derive(Debug, PartialEq, Serialize)]
struct Conflict {
    resource_id: String,
    conflicting_assignment_id: Option<String>,
    reason: &'static str,
    overlap_start: String,
    overlap_end: String,
    total_allocation_percent: Option<i64>,
}

#[derive(Serialize)]
struct Overbooked {
    resource_id: String,
    resource_name: String,
    conflicts: Vec<Conflict>,
}

/// Every booking that overlaps others to more than 100 percent names those others, each once.
fn clashes(bookings: &[Booking]) -> Vec<Conflict> {
    let mut found: Vec<Conflict> = Vec::new();
    let mut named = std::collections::HashSet::new();
    for one in bookings {
        if one.ends <= one.begins {
            found.push(Conflict {
                resource_id: one.resource_id.clone(),
                conflicting_assignment_id: None,
                reason: "invalid_window",
                overlap_start: one.start_at.clone(),
                overlap_end: one.end_at.clone(),
                total_allocation_percent: None,
            });
            continue;
        }
        let beside =
            || bookings.iter().filter(|other| other.id != one.id && one.begins < other.ends && other.begins < one.ends);
        let total = one.percent + beside().map(|other| other.percent).sum::<i64>();
        if total <= 100 {
            continue;
        }
        for other in beside().filter(|other| named.insert(other.id.as_str())) {
            found.push(Conflict {
                resource_id: one.resource_id.clone(),
                conflicting_assignment_id: Some(other.id.clone()),
                reason: "overallocation",
                overlap_start: if other.begins > one.begins { &other.start_at } else { &one.start_at }.clone(),
                overlap_end: if other.ends < one.ends { &other.end_at } else { &one.end_at }.clone(),
                total_allocation_percent: Some(total),
            });
        }
    }
    found
}

async fn conflicts(ctx: Ctx, _: Principal) -> Outcome {
    let start = ask::required(moment_asked(&ctx, "start")?)?;
    let end = ask::required(moment_asked(&ctx, "end")?)?;
    // Both are in the one form that sorts like the moments it names.
    if end <= start {
        return Err(Stop::Forward("a window that ends before it starts"));
    }
    let rows: Vec<Booking> = sqlx::query_as(concat!(
        "SELECT a.id, a.resource_id, r.name AS resource_name, coalesce(a.allocation_percent, 0)::bigint AS percent, ",
        moment!("a.start_at"),
        " AS start_at, ",
        moment!("a.end_at"),
        " AS end_at, (extract(epoch FROM a.start_at) * 1000000)::bigint AS begins, \
         (extract(epoch FROM a.end_at) * 1000000)::bigint AS ends \
         FROM oe_resources_assignment a LEFT JOIN oe_resources_resource r ON r.id = a.resource_id \
         WHERE a.start_at < $2::timestamptz AND a.end_at > $1::timestamptz \
         AND a.status NOT IN ('cancelled', 'completed') ORDER BY a.start_at"
    ))
    .bind(start)
    .bind(end)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut places = std::collections::HashMap::new();
    let mut grouped: Vec<Vec<Booking>> = Vec::new();
    for row in rows {
        let at = *places.entry(row.resource_id.clone()).or_insert_with(|| {
            grouped.push(Vec::new());
            grouped.len() - 1
        });
        grouped[at].push(row);
    }
    let board: Vec<Overbooked> = grouped
        .iter()
        .filter_map(|bookings| {
            let conflicts = clashes(bookings);
            let first = bookings.first().filter(|_| !conflicts.is_empty())?;
            Some(Overbooked {
                resource_id: first.resource_id.clone(),
                resource_name: first.resource_name.clone().unwrap_or_else(|| "?".to_owned()),
                conflicts,
            })
        })
        .collect();
    Reply::json(&board)
}

#[derive(Serialize, FromRow)]
struct Saved {
    id: Id,
    name: String,
    status: String,
    params: Stored<Record>,
    base_hash: String,
    created_by: Option<String>,
    created_at: String,
    applied_by: Option<String>,
    applied_at: Option<String>,
    undone_by: Option<String>,
    undone_at: Option<String>,
    #[serde(skip)]
    result: String,
    #[serde(skip)]
    changes: Stored<Record>,
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    saved: Saved,
    stale: bool,
    can_apply: bool,
    preview: Preview,
    changed_rows: usize,
}

#[derive(Serialize, Deserialize)]
struct Preview {
    base_hash: String,
    params: Record,
    summary: serde_json::Map<String, Value>,
    moves: Vec<Move>,
    unresolved: Vec<Unresolved>,
    resources: Vec<Load>,
    affected_project_ids: Vec<String>,
    #[serde(default)]
    projects: Vec<Project>,
    #[serde(default)]
    findings: Vec<Finding>,
    #[serde(default)]
    can_apply: bool,
}

#[derive(Serialize, Deserialize)]
struct Move {
    task_id: String,
    kind: String,
    label: String,
    project_id: Option<String>,
    project_name: Option<String>,
    #[serde(default)]
    assignment_ids: Vec<String>,
    old_start: String,
    old_end: String,
    new_start: String,
    new_end: String,
    delay_days: i64,
    reason: Option<String>,
}

#[derive(Serialize, Deserialize)]
struct Unresolved {
    task_id: String,
    label: String,
    project_id: Option<String>,
    project_name: Option<String>,
    reason: String,
    resource_id: Option<String>,
    resource_name: Option<String>,
    day: Option<String>,
}

#[derive(Serialize, Deserialize)]
struct Bucket {
    start: String,
    before: f64,
    after: f64,
    capacity: Option<f64>,
}

#[derive(Serialize, Deserialize)]
struct Load {
    resource_id: String,
    name: String,
    code: String,
    capacity_known: bool,
    overload_days_before: i64,
    overload_days_after: i64,
    peak_before: f64,
    peak_after: f64,
    buckets: Vec<Bucket>,
}

#[derive(Serialize, Deserialize)]
struct Project {
    id: String,
    name: String,
    rank: Option<i64>,
}

#[derive(Serialize, Deserialize)]
struct Finding {
    rule_id: String,
    severity: String,
    message: String,
    element_ref: Option<String>,
}

impl Preview {
    fn read(stored: &str) -> Result<Self, Stop> {
        let preview: Self = shaped(stored)?;
        if !preview.summary.values().all(Value::is_i64) || !preview.params.values().all(oe_core::stored::alike) {
            return Err(Stop::Forward("a levelling summary of another shape"));
        }
        numbers(preview.resources.iter().flat_map(|load| [load.peak_before, load.peak_after]))?;
        let buckets = || preview.resources.iter().flat_map(|load| &load.buckets);
        numbers(buckets().flat_map(|bucket| [bucket.before, bucket.after]))?;
        numbers(buckets().filter_map(|bucket| bucket.capacity))?;
        Ok(preview)
    }

    /// Without the rows of projects the reader may not open. The load of each resource stays whole.
    fn narrow(&mut self, open: &[String]) {
        let may = |project: &str| open.iter().any(|id| id == project);
        let free = |project: &Option<String>| project.as_deref().is_none_or(|id| id.is_empty() || may(id));
        self.moves.retain(|row| free(&row.project_id));
        self.unresolved.retain(|row| free(&row.project_id));
        self.affected_project_ids.retain(|id| may(id));
        self.projects.retain(|project| may(&project.id));
    }
}

/// The projects among `$1` that the user `$2` may open.
pub(crate) const OPEN: &str = "SELECT p.id FROM oe_projects_project p WHERE p.id = ANY($1) AND (p.owner_id = $2 \
     OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                 WHERE t.project_id = p.id AND m.user_id = $2) \
     OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = $2 \
                 AND c.legal_entity_id = COALESCE(p.legal_entity_id, \
                     (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1))))";

/// The rows of one kind that applying the levelling changed.
pub(crate) fn changed<'a>(changes: &'a Record, kind: &str) -> Result<&'a [Value], Stop> {
    match changes.get(kind) {
        None => Ok(&[]),
        Some(Value::Array(rows)) if rows.iter().all(Value::is_object) => Ok(rows),
        Some(_) => Err(Stop::Forward("levelling changes of another shape")),
    }
}

/// A project named in stored data: none when missing or empty, else an id.
pub(crate) fn named(project: Option<&Value>) -> Result<Option<&str>, Stop> {
    match project {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(id)) if id.is_empty() => Ok(None),
        Some(Value::String(id)) if text::is_id(id) => Ok(Some(id)),
        Some(_) => Err(Stop::Forward("a project id in another form")),
    }
}

const SAVED: &str = concat!(
    "SELECT s.id, s.name, s.status, s.params::text AS params, s.base_hash, s.created_by, s.applied_by, \
         s.undone_by, s.result::text AS result, s.changes::text AS changes, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.applied_at"),
    " AS applied_at, ",
    moment!("s.undone_at"),
    " AS undone_at FROM oe_resources_levelling_scenario s WHERE s.id = $1"
);

async fn scenario(ctx: Ctx, user: Principal) -> Outcome {
    let saved: Option<Saved> =
        sqlx::query_as(SAVED).bind(ctx.id("scenario_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let saved = saved.ok_or(Stop::Forward("no such levelling scenario"))?;
    if let Some(project) = named(saved.params.0.get("project_id"))?
        && projects::check(&ctx.pool, project, &user, Rule::Shared).await.is_err()
    {
        return Err(Stop::Forward("a scenario of a project the user may not open"));
    }
    let stale = if saved.status == "preview" {
        let mut db = ctx.pool.acquire().await?;
        plan::now(&mut db, &saved.params.0).await?.hash != saved.base_hash
    } else {
        false
    };
    detail(&ctx, &user, saved, stale).await
}

/// The scenario as the change being made sees it.
pub(crate) async fn scenario_after(ctx: &Ctx, user: &Principal, db: &mut PgConnection, id: &str) -> Outcome {
    let saved: Saved = sqlx::query_as(SAVED).bind(id).fetch_one(db).await.map_err(failed)?;
    detail(ctx, user, saved, false).await
}

/// Take away the rows of projects the reader may not open, and say whether all of `affected` are open.
async fn narrowed(ctx: &Ctx, user: &Principal, preview: &mut Preview, affected: &[String]) -> Result<bool, Stop> {
    if user.is_admin() {
        return Ok(true);
    }
    let mut asked: Vec<&str> = affected.iter().map(String::as_str).collect();
    asked.extend(preview.unresolved.iter().filter_map(|row| row.project_id.as_deref()));
    asked.extend(preview.affected_project_ids.iter().map(String::as_str));
    asked.extend(preview.projects.iter().map(|project| project.id.as_str()));
    let open: Vec<String> =
        sqlx::query_scalar(OPEN).bind(&asked).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?;
    preview.narrow(&open);
    Ok(affected.iter().all(|project| open.contains(project)))
}

/// `LevellingRequest`
struct Asked(Params);

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(Params::sent(fields)?))
    }
}

/// `LevellingScenarioCreate`
struct Named {
    name: String,
    params: Params,
}

impl Input for Named {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let name = fields.get("name", body::text(1, 255))?.required()?;
        let name = match text::py_strip(&name) {
            "" => "Levelling".to_owned(),
            name => name.to_owned(),
        };
        Ok(Self { name, params: Params::sent(fields)? })
    }
}

async fn pinned(ctx: &Ctx, user: &Principal, params: &Params) -> Result<(), Stop> {
    match &params.project {
        Some(project) => projects::check(&ctx.pool, project, user, Rule::Shared).await,
        None => Ok(()),
    }
}

/// A levelled plan, of which nothing is stored.
async fn preview(ctx: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    pinned(&ctx, &user, &asked.0).await?;
    let mut preview = Plan::load(change.db(), asked.0).await?.preview(&ctx)?;
    let may_edit = ctx.holds(&user, "schedule.update")?;
    let affected = preview.affected_project_ids.clone();
    preview.can_apply = narrowed(&ctx, &user, &mut preview, &affected).await? && may_edit;
    Ok(change.done(Reply::json(&preview)?, History::Silent("nothing is stored"), Events::Silent("nothing is stored")))
}

async fn create_scenario(ctx: Ctx, user: Principal, new: Named, mut change: Change) -> Result<Written, Stop> {
    pinned(&ctx, &user, &new.params).await?;
    let preview = Plan::load(change.db(), new.params).await?.preview(&ctx)?;
    let unsure = |_| Stop::Forward("a levelling that cannot be written");
    let params = Value::Object(preview.params.clone());
    let mut result = serde_json::to_value(&preview).map_err(unsure)?;
    if let Some(fields) = result.as_object_mut() {
        // Whether the reader may apply it is not part of what is saved. It is the last field.
        fields.remove("can_apply");
    }
    let (id, now) = (new_id(), change.now().await?);
    sqlx::query(
        "INSERT INTO oe_resources_levelling_scenario (id, created_at, updated_at, name, status, params, base_hash, \
         result, changes, created_by) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, 'preview', \
         $4::text::json, $5, $6::text::json, '{}'::json, $7)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.name)
    .bind(dumps(&params))
    .bind(&preview.base_hash)
    .bind(dumps(&result))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = scenario_after(&ctx, &user, change.db(), &id).await?;
    let reply = reply.ordered_as(&params)?.ordered_as(&preview.summary)?.created();
    Ok(change.done(
        reply,
        History::Silent("the register keeps no history"),
        Events::Silent("nor does this change publish an event"),
    ))
}

/// `_detail`
async fn detail(ctx: &Ctx, user: &Principal, saved: Saved, stale: bool) -> Outcome {
    let mut preview = Preview::read(&saved.result)?;
    let rows = [changed(&saved.changes.0, "activities")?, changed(&saved.changes.0, "assignments")?];
    let changed_rows = rows[0].len() + rows[1].len();
    let mut affected: Vec<String> = Vec::new();
    for row in rows.into_iter().flatten() {
        affected.extend(named(row.get("project_id"))?.map(str::to_owned));
    }
    for id in preview.moves.iter().filter_map(|row| row.project_id.as_deref()).filter(|id| !id.is_empty()) {
        if !text::is_id(id) {
            return Err(Stop::Forward("a project id in another form"));
        }
        affected.push(id.to_owned());
    }
    let open = matches!(saved.status.as_str(), "preview" | "applied") && !stale;
    let may_edit = open && ctx.holds(user, "schedule.update")?;
    let can_apply = narrowed(ctx, user, &mut preview, &affected).await? && may_edit;
    Reply::json(&Detail { saved, stale, can_apply, preview, changed_rows })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn booking(id: &str, percent: i64, begins: i64, ends: i64) -> Booking {
        Booking {
            id: id.into(),
            resource_id: "r".into(),
            resource_name: None,
            percent,
            start_at: begins.to_string(),
            end_at: ends.to_string(),
            begins,
            ends,
        }
    }

    #[test]
    fn overbooked_together_not_in_pairs() {
        let all = [booking("a", 40, 1, 9), booking("b", 40, 2, 8), booking("c", 40, 3, 7), booking("d", 90, 9, 12)];
        let found = clashes(&all);
        let names: Vec<_> = found.iter().map(|one| one.conflicting_assignment_id.as_deref().unwrap()).collect();
        assert_eq!(names, ["b", "c", "a"]);
        assert_eq!((found[0].overlap_start.as_str(), found[0].overlap_end.as_str()), ("2", "8"));
        assert_eq!(found[0].total_allocation_percent, Some(120));
        assert!(clashes(&all[2..]).is_empty());
        assert_eq!(clashes(&[booking("x", 10, 5, 5)])[0].reason, "invalid_window");
    }

    #[test]
    fn projects_in_stored_data() {
        assert_eq!(named(None).unwrap(), None);
        assert_eq!(named(Some(&Value::from(""))).unwrap(), None);
        assert!(named(Some(&Value::from("x"))).is_err());
        assert!(named(Some(&Value::from(5))).is_err());
    }
}
