//! Containers, their revisions and what happened to them.

use http::StatusCode;
use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Refusal, Reply, Rule, Stop,
    json::record,
    moment, projects,
    stored::Record,
    text::{guid, id},
};
use serde::Serialize;
use serde_json::{Map, Value};

/// Who sees every organisation's work in progress: an administrator and the project's owner.
/// `$1` is the project, `$2` the caller.
macro_rules! bypass {
    () => {
        "(EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = $2 AND u.role = 'admin') \
          OR EXISTS (SELECT 1 FROM oe_projects_project p WHERE p.id = $1 AND p.owner_id = $2))"
    };
}

/// The organisations of the project the caller belongs to.
macro_rules! own_orgs {
    () => {
        "SELECT o.id FROM oe_cde_project_org o JOIN oe_teams_membership m ON m.team_id = o.team_id \
          WHERE o.project_id = $1 AND o.status IN ('invited', 'active') AND m.user_id = $2"
    };
}
pub(crate) use {bypass, own_orgs};

macro_rules! visible {
    () => {
        concat!("(c.cde_state <> 'wip' OR c.owner_org_id IS NULL OR c.owner_org_id IN (", own_orgs!(), "))")
    };
}

#[derive(sqlx::FromRow)]
pub(crate) struct ContainerRow {
    id: String,
    project_id: String,
    container_code: String,
    originator_code: Option<String>,
    functional_breakdown: Option<String>,
    spatial_breakdown: Option<String>,
    form_code: Option<String>,
    discipline_code: Option<String>,
    sequence_number: Option<String>,
    classification_system: Option<String>,
    classification_code: Option<String>,
    cde_state: String,
    suitability_code: Option<String>,
    current_revision_id: Option<String>,
    title: String,
    description: Option<String>,
    security_classification: Option<String>,
    created_by: Option<String>,
    owner_org_id: Option<String>,
    owner_org_code: Option<String>,
    owner_org_name: Option<String>,
    metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Container {
    id: String,
    project_id: String,
    container_code: String,
    originator_code: Option<String>,
    functional_breakdown: Option<String>,
    spatial_breakdown: Option<String>,
    form_code: Option<String>,
    discipline_code: Option<String>,
    sequence_number: Option<String>,
    classification_system: Option<String>,
    classification_code: Option<String>,
    cde_state: String,
    suitability_code: Option<String>,
    current_revision_id: Option<String>,
    title: String,
    description: Option<String>,
    security_classification: Option<String>,
    created_by: Option<String>,
    owner_org_id: Option<String>,
    owner_org_code: Option<String>,
    owner_org_name: Option<String>,
    metadata: Record,
    created_at: String,
    updated_at: String,
}

impl Container {
    pub(crate) fn new(row: ContainerRow) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            container_code: row.container_code,
            originator_code: row.originator_code,
            functional_breakdown: row.functional_breakdown,
            spatial_breakdown: row.spatial_breakdown,
            form_code: row.form_code,
            discipline_code: row.discipline_code,
            sequence_number: row.sequence_number,
            classification_system: row.classification_system,
            classification_code: row.classification_code,
            cde_state: row.cde_state,
            suitability_code: row.suitability_code,
            current_revision_id: row.current_revision_id.map(guid).transpose()?,
            title: row.title,
            description: row.description,
            security_classification: row.security_classification,
            created_by: row.created_by,
            owner_org_id: row.owner_org_id.map(id).transpose()?,
            owner_org_code: row.owner_org_code,
            owner_org_name: row.owner_org_name,
            metadata: record(&row.metadata)?,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

macro_rules! containers {
    ($rest:expr) => {
        concat!(
            "SELECT c.id, c.project_id, c.container_code, c.originator_code, c.functional_breakdown, ",
            "c.spatial_breakdown, c.form_code, c.discipline_code, c.sequence_number, c.classification_system, ",
            "c.classification_code, c.cde_state, c.suitability_code, c.current_revision_id, c.title, c.description, ",
            "c.security_classification, c.created_by, c.owner_org_id, o.code AS owner_org_code, ",
            "o.name AS owner_org_name, c.metadata::text AS metadata, ",
            moment!("c.created_at"),
            " AS created_at, ",
            moment!("c.updated_at"),
            " AS updated_at FROM oe_cde_container c ",
            "LEFT JOIN oe_cde_project_org o ON o.id = c.owner_org_id WHERE ",
            $rest
        )
    };
}

macro_rules! wanted {
    ($visible:expr) => {
        containers!(concat!(
            "c.project_id = $1 AND ($3::text IS NULL OR c.cde_state = $3) ",
            "AND ($4::text IS NULL OR c.discipline_code = $4) AND ",
            $visible,
            " ORDER BY c.container_code ASC LIMIT $5 OFFSET $6"
        ))
    };
}

const ALL_OF_PROJECT: &str = wanted!("$2::text IS NOT NULL");
const VISIBLE_OF_PROJECT: &str = wanted!(visible!());
pub(crate) const ONE: &str = containers!("c.id = $1");
const SEES_ALL: &str = concat!("SELECT ", bypass!());
const SEES_ORG: &str = concat!("SELECT ", bypass!(), " OR $3 IN (", own_orgs!(), ")");

pub(crate) async fn sees_all(ctx: &Ctx, project: &str, user: &Principal) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(SEES_ALL).bind(project).bind(&user.id).fetch_one(&ctx.pool).await?)
}

pub(crate) struct Filter<'a> {
    page: PageQuery,
    state: Option<&'a str>,
    discipline: Option<&'a str>,
}

impl<'a> Filter<'a> {
    pub(crate) fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let (state, discipline) = (ctx.query("state"), ctx.query("discipline"));
        if [state, discipline].into_iter().flatten().any(|text| text.contains('\0')) {
            return Err(Stop::Forward("a filter that the database refuses"));
        }
        Ok(Self { page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?, state, discipline })
    }
}

pub(crate) async fn containers(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let sql = if sees_all(&ctx, project, &user).await? { ALL_OF_PROJECT } else { VISIBLE_OF_PROJECT };
    let rows: Vec<ContainerRow> = sqlx::query_as(sql)
        .bind(project)
        .bind(&user.id)
        .bind(filter.state)
        .bind(filter.discipline)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    Reply::json(&rows.into_iter().map(Container::new).collect::<Result<Vec<_>, _>>()?)
}

fn missing(what: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

/// The container, if the caller may see it: it exists, its project is theirs, and it is not
/// another organisation's work in progress.
pub(crate) async fn visible(ctx: &Ctx, user: &Principal, container: &str) -> Result<ContainerRow, Stop> {
    let row: Option<ContainerRow> = sqlx::query_as(ONE).bind(container).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| missing("Document container not found"))?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    if let (true, Some(org)) = (row.cde_state == "wip", row.owner_org_id.as_deref()) {
        let seen: Option<bool> =
            sqlx::query_scalar(SEES_ORG).bind(&row.project_id).bind(&user.id).bind(org).fetch_one(&ctx.pool).await?;
        if seen != Some(true) {
            return Err(missing("Not found"));
        }
    }
    Ok(row)
}

pub(crate) async fn container(ctx: Ctx, user: Principal) -> Outcome {
    let row = visible(&ctx, &user, ctx.id("container_id")?).await?;
    Reply::json(&Container::new(row)?)
}

#[derive(Serialize, sqlx::FromRow)]
struct Transition {
    id: String,
    container_id: String,
    from_state: String,
    to_state: String,
    gate_code: Option<String>,
    user_id: Option<String>,
    user_role: Option<String>,
    reason: Option<String>,
    signature: Option<String>,
    transitioned_at: String,
}

const HISTORY: &str = concat!(
    "SELECT t.id, t.container_id, t.from_state, t.to_state, t.gate_code, t.user_id, t.user_role, t.reason, ",
    "t.signature, ",
    moment!("t.transitioned_at"),
    " AS transitioned_at FROM oe_cde_state_transition t WHERE t.container_id = $1 ORDER BY t.transitioned_at DESC"
);

pub(crate) async fn history(ctx: Ctx, user: Principal) -> Outcome {
    let container = ctx.id("container_id")?;
    visible(&ctx, &user, container).await?;
    let rows: Vec<Transition> = sqlx::query_as(HISTORY).bind(container).fetch_all(&ctx.pool).await?;
    for row in &rows {
        id(row.id.clone())?;
    }
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
struct Link {
    transmittal_id: String,
    transmittal_number: String,
    subject: String,
    status: String,
    issued_date: Option<String>,
    revision_id: Option<String>,
    revision_code: Option<String>,
}

const TRANSMITTALS: &str = "\
    SELECT t.id AS transmittal_id, t.transmittal_number, t.subject, t.status, t.issued_date, i.revision_id, \
           r.revision_code \
      FROM oe_transmittals_transmittal t \
      JOIN oe_transmittals_item i ON i.transmittal_id = t.id \
      JOIN oe_cde_revision r ON r.id = i.revision_id \
     WHERE r.container_id = $1 ORDER BY t.created_at DESC";

pub(crate) async fn transmittals(ctx: Ctx, user: Principal) -> Outcome {
    let container = ctx.id("container_id")?;
    visible(&ctx, &user, container).await?;
    let rows: Vec<Link> = sqlx::query_as(TRANSMITTALS).bind(container).fetch_all(&ctx.pool).await?;
    for row in &rows {
        id(row.transmittal_id.clone())?;
        row.revision_id.clone().map(id).transpose()?;
    }
    Reply::json(&rows)
}

#[derive(sqlx::FromRow)]
struct RevisionRow {
    id: String,
    container_id: String,
    revision_code: String,
    revision_number: i32,
    is_preliminary: bool,
    content_hash: Option<String>,
    file_name: String,
    file_size: Option<String>,
    mime_type: Option<String>,
    storage_key: Option<String>,
    status: String,
    approved_by: Option<String>,
    change_summary: Option<String>,
    document_id: Option<String>,
    created_by: Option<String>,
    metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Revision {
    id: String,
    container_id: String,
    revision_code: String,
    revision_number: i32,
    is_preliminary: bool,
    content_hash: Option<String>,
    file_name: String,
    file_size: Option<String>,
    mime_type: Option<String>,
    storage_key: Option<String>,
    status: String,
    approved_by: Option<String>,
    change_summary: Option<String>,
    document_id: Option<String>,
    created_by: Option<String>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

impl Revision {
    fn new(row: RevisionRow) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            container_id: id(row.container_id)?,
            revision_code: row.revision_code,
            revision_number: row.revision_number,
            is_preliminary: row.is_preliminary,
            content_hash: row.content_hash,
            file_name: row.file_name,
            file_size: row.file_size,
            mime_type: row.mime_type,
            storage_key: row.storage_key,
            status: row.status,
            approved_by: row.approved_by.map(guid).transpose()?,
            change_summary: row.change_summary,
            document_id: row.document_id,
            created_by: row.created_by,
            metadata: record(&row.metadata)?,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

macro_rules! revisions {
    ($rest:expr) => {
        concat!(
            "SELECT r.id, r.container_id, r.revision_code, r.revision_number, r.is_preliminary, r.content_hash, ",
            "r.file_name, r.file_size, r.mime_type, r.storage_key, r.status, r.approved_by, r.change_summary, ",
            "r.document_id, r.created_by, r.metadata::text AS metadata, ",
            moment!("r.created_at"),
            " AS created_at, ",
            moment!("r.updated_at"),
            " AS updated_at FROM oe_cde_revision r WHERE ",
            $rest
        )
    };
}

const REVISIONS: &str = revisions!("r.container_id = $1 ORDER BY r.revision_number DESC LIMIT $2 OFFSET $3");
const REVISION: &str = revisions!("r.id = $1");

pub(crate) async fn revisions(ctx: Ctx, user: Principal) -> Outcome {
    let container = ctx.id("container_id")?;
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    visible(&ctx, &user, container).await?;
    let rows: Vec<RevisionRow> =
        sqlx::query_as(REVISIONS).bind(container).bind(page.limit).bind(page.offset).fetch_all(&ctx.pool).await?;
    Reply::json(&rows.into_iter().map(Revision::new).collect::<Result<Vec<_>, _>>()?)
}

pub(crate) async fn revision(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<RevisionRow> =
        sqlx::query_as(REVISION).bind(ctx.id("revision_id")?).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| missing("Document revision not found"))?;
    visible(&ctx, &user, &row.container_id).await?;
    Reply::json(&Revision::new(row)?)
}

#[derive(Serialize)]
struct Stats {
    total: i64,
    by_state: Map<String, Value>,
    by_discipline: Map<String, Value>,
    latest_revisions: i64,
}

macro_rules! stats {
    ($visible:expr) => {
        [
            concat!("SELECT count(*) FROM oe_cde_container c WHERE c.project_id = $1 AND ", $visible),
            concat!(
                "SELECT c.cde_state, count(*) FROM oe_cde_container c WHERE c.project_id = $1 AND ",
                $visible,
                " GROUP BY c.cde_state"
            ),
            concat!(
                "SELECT coalesce(c.discipline_code, 'other'), count(*) FROM oe_cde_container c ",
                "WHERE c.project_id = $1 AND ",
                $visible,
                " GROUP BY c.discipline_code"
            ),
            concat!(
                "SELECT count(DISTINCT r.container_id) FROM oe_cde_revision r ",
                "JOIN oe_cde_container c ON r.container_id = c.id WHERE c.project_id = $1 AND ",
                $visible
            ),
        ]
    };
}

const STATS_ALL: [&str; 4] = stats!("$2::text IS NOT NULL");
const STATS_VISIBLE: [&str; 4] = stats!(visible!());

pub(crate) async fn stats(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let [total, states, disciplines, revised] =
        if sees_all(&ctx, project, &user).await? { STATS_ALL } else { STATS_VISIBLE };
    let count = |sql| sqlx::query_scalar::<_, i64>(sql).bind(project).bind(&user.id).fetch_one(&ctx.pool);
    let groups = |sql| sqlx::query_as::<_, (String, i64)>(sql).bind(project).bind(&user.id).fetch_all(&ctx.pool);
    let named = |rows: Vec<(String, i64)>| rows.into_iter().map(|(name, n)| (name, n.into())).collect();
    Reply::json(&Stats {
        total: count(total).await?,
        by_state: named(groups(states).await?),
        by_discipline: named(groups(disciplines).await?),
        latest_revisions: count(revised).await?,
    })
}

/// The milestones of `cde/readiness.py`: key, label, weight, hint.
const SIGNALS: [(&str, &str, u32, &str); 9] = [
    (
        "containers_created",
        "Information containers created",
        2,
        "Add your first document containers so the CDE holds real work.",
    ),
    (
        "structured_naming",
        "Structured naming in use",
        2,
        "Give containers an originator and breakdown code, not just a free-text title.",
    ),
    (
        "suitability_assigned",
        "Suitability codes assigned",
        2,
        "Tag containers with a suitability code so their status and purpose are explicit.",
    ),
    (
        "classification_used",
        "Classification applied",
        1,
        "Classify containers so information can be found and reported by system.",
    ),
    (
        "shared_reached",
        "Work shared beyond WIP",
        2,
        "Move a checked container out of WIP into the shared area (Gate A).",
    ),
    ("published_reached", "A container published", 3, "Approve a shared container into the published state (Gate B)."),
    (
        "gate_signed",
        "Gate crossings signed off",
        2,
        "Record an approver signature when promoting a container so sign-off is accountable.",
    ),
    (
        "revision_controlled",
        "Revisions versioned",
        2,
        "Issue more than one revision of a container so change history is kept.",
    ),
    (
        "lifecycle_archived",
        "Full lifecycle exercised",
        1,
        "Archive a superseded container so the whole WIP-to-archive path is proven.",
    ),
];

#[derive(Serialize)]
struct Signal {
    key: &'static str,
    label: &'static str,
    weight: u32,
    hint: &'static str,
    done: bool,
}

#[derive(Serialize)]
struct Next {
    key: &'static str,
    label: &'static str,
    hint: &'static str,
}

#[derive(Serialize)]
struct Readiness {
    score: u32,
    level: &'static str,
    total_containers: i64,
    signals: Vec<Signal>,
    next_actions: Vec<Next>,
}

fn evaluate(total: i64, met: [bool; 9]) -> Readiness {
    let signals: Vec<Signal> = SIGNALS
        .iter()
        .zip(met)
        .map(|(&(key, label, weight, hint), done)| Signal { key, label, weight, hint, done })
        .collect();
    let all: u32 = signals.iter().map(|s| s.weight).sum();
    let done: u32 = signals.iter().filter(|s| s.done).map(|s| s.weight).sum();
    // No share of 17 is exactly half way, so the rounding of Python and this one agree.
    let score = (done * 100 + all / 2) / all;
    let level = match score {
        0 => "not_started",
        1..50 => "forming",
        50..85 => "operational",
        _ => "mature",
    };
    let next_actions =
        signals.iter().filter(|s| !s.done).take(3).map(|s| Next { key: s.key, label: s.label, hint: s.hint }).collect();
    Readiness { score, level, total_containers: total, signals, next_actions }
}

#[derive(sqlx::FromRow)]
struct Facts {
    total: i64,
    named: bool,
    suited: bool,
    classified: bool,
    shared: bool,
    published: bool,
    archived: bool,
    signed: bool,
    revised: bool,
}

const FACTS: &str = "\
    SELECT count(*) AS total, count(c.originator_code) > 0 AS named, count(c.suitability_code) > 0 AS suited, \
           count(c.classification_code) > 0 AS classified, \
           coalesce(bool_or(c.cde_state IN ('shared', 'published', 'archived')), false) AS shared, \
           coalesce(bool_or(c.cde_state IN ('published', 'archived')), false) AS published, \
           coalesce(bool_or(c.cde_state = 'archived'), false) AS archived, \
           EXISTS (SELECT 1 FROM oe_cde_state_transition t JOIN oe_cde_container x ON x.id = t.container_id \
                    WHERE x.project_id = $1 AND t.signature IS NOT NULL) AS signed, \
           EXISTS (SELECT 1 FROM oe_cde_revision r JOIN oe_cde_container x ON x.id = r.container_id \
                    WHERE x.project_id = $1 GROUP BY r.container_id HAVING count(*) > 1) AS revised \
      FROM oe_cde_container c WHERE c.project_id = $1";

pub(crate) async fn readiness(ctx: Ctx, _: Principal) -> Outcome {
    let f: Facts = sqlx::query_as(FACTS).bind(ctx.project()?).fetch_one(&ctx.pool).await?;
    let met = [f.total > 0, f.named, f.suited, f.classified, f.shared, f.published, f.signed, f.revised, f.archived];
    Reply::json(&evaluate(f.total, met))
}

#[derive(Serialize)]
struct GoLive {
    project_id: String,
    gate_enabled: bool,
    allowed: bool,
    level: &'static str,
    min_readiness_level: String,
    score: u32,
    reason: String,
}

/// `level_rank`: an unknown level ranks lowest.
fn rank(level: &str) -> usize {
    ["not_started", "forming", "operational", "mature"].iter().position(|known| *known == level).unwrap_or(0)
}

fn gate(enabled: bool, level: &str, required: &str) -> (bool, String) {
    if !enabled {
        return (true, "Go-live gate is disabled for this project.".to_owned());
    }
    if rank(level) >= rank(required) {
        return (true, format!("CDE readiness is '{level}', which meets the required '{required}'."));
    }
    let reason = format!(
        "CDE readiness is '{level}', below the required '{required}'. Exercise the CDE workflow further before \
         inviting the whole team."
    );
    (false, reason)
}

/// A project without a settings row gets one from Python, which writes it on this read.
pub(crate) async fn go_live(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    const SETTINGS: &str =
        "SELECT go_live_gate_enabled, min_readiness_level FROM oe_cde_settings WHERE project_id = $1";
    let settings: Option<(bool, String)> = sqlx::query_as(SETTINGS).bind(project).fetch_optional(&ctx.pool).await?;
    let (enabled, required) = settings.ok_or(Stop::Forward("a project without CDE settings"))?;
    let f: Facts = sqlx::query_as(FACTS).bind(project).fetch_one(&ctx.pool).await?;
    let met = [f.total > 0, f.named, f.suited, f.classified, f.shared, f.published, f.signed, f.revised, f.archived];
    let readiness = evaluate(f.total, met);
    let (allowed, reason) = gate(enabled, readiness.level, &required);
    Reply::json(&GoLive {
        project_id: id(project.to_owned())?,
        gate_enabled: enabled,
        allowed,
        level: readiness.level,
        min_readiness_level: required,
        score: readiness.score,
        reason,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn readiness_scores() {
        let none = evaluate(0, [false; 9]);
        assert_eq!((none.score, none.level, none.next_actions.len()), (0, "not_started", 3));
        let all = evaluate(1, [true; 9]);
        assert_eq!((all.score, all.level, all.next_actions.len()), (100, "mature", 0));
        let first = evaluate(1, [true, false, false, false, false, false, false, false, false]);
        assert_eq!((first.score, first.level), (12, "forming"));
    }
}
