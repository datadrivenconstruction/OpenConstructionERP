//! Stakeholders: the frameworks, the register, the communication plan, what was promised and who
//! decides. The exports and a framework of a company stay with Python.

mod checks;
mod commitments;
mod framework;
mod governance;
mod mandates;
mod organisation;
mod organise;
mod parties;
mod plan;
mod planning;
mod promises;
mod recurrence;
mod register;
mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, catalogues,
    json::record,
    text::{guid, id},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::framework::{KIND, NAMED};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("stakeholders.read"), rule: Rule::Shared };
    let reads = Module::new("stakeholders")
        .get(
            "assessments",
            "/api/v1/stakeholders/projects/{project_id}/stakeholders/{stakeholder_id}/assessments",
            of_project,
            State::On,
            assessments,
        )
        .get(
            "requirements",
            "/api/v1/stakeholders/projects/{project_id}/requirements",
            of_project,
            State::On,
            requirements,
        )
        .get(
            "release_items",
            "/api/v1/stakeholders/projects/{project_id}/release-items",
            of_project,
            State::On,
            release_items,
        )
        .get(
            "list_frameworks",
            "/api/v1/stakeholders/frameworks",
            Access::Permission("stakeholders.read"),
            State::On,
            list_frameworks,
        )
        .get(
            "get_shipped_framework",
            "/api/v1/stakeholders/frameworks/shipped/{framework_id}",
            Access::NoProject {
                permission: Some("stakeholders.read"),
                reason: "a framework that comes with the code is the same for everybody",
            },
            State::On,
            shipped_framework,
        )
        .get(
            "diff_framework",
            "/api/v1/stakeholders/frameworks/{catalogue_id}/diff",
            Access::NoProject {
                permission: Some("stakeholders.read"),
                reason: "a catalogue belongs to the user who wrote it, and only that user finds it",
            },
            State::On,
            diff_framework,
        )
        .get(
            "list_stakeholders",
            "/api/v1/stakeholders/projects/{project_id}/stakeholders",
            of_project,
            State::On,
            register::list,
        )
        .get(
            "get_stakeholder",
            "/api/v1/stakeholders/projects/{project_id}/stakeholders/{stakeholder_id}",
            of_project,
            State::On,
            register::one,
        )
        .get("grid", "/api/v1/stakeholders/projects/{project_id}/grid", of_project, State::On, register::grid)
        .get(
            "list_plan_items",
            "/api/v1/stakeholders/projects/{project_id}/plan-items",
            of_project,
            State::On,
            plan::list,
        )
        .get("due", "/api/v1/stakeholders/projects/{project_id}/plan-items/due", of_project, State::On, plan::due)
        .get("list_events", "/api/v1/stakeholders/projects/{project_id}/events", of_project, State::On, plan::events)
        .get(
            "list_commitments",
            "/api/v1/stakeholders/projects/{project_id}/commitments",
            of_project,
            State::On,
            commitments::list,
        )
        .get(
            "get_commitment",
            "/api/v1/stakeholders/projects/{project_id}/commitments/{commitment_id}",
            of_project,
            State::On,
            commitments::one,
        )
        .get(
            "readiness",
            "/api/v1/stakeholders/projects/{project_id}/readiness",
            of_project,
            State::On,
            checks::readiness,
        )
        .get(
            "validation",
            "/api/v1/stakeholders/projects/{project_id}/validation",
            of_project,
            State::On,
            checks::validation,
        )
        .get("list_gates", "/api/v1/stakeholders/projects/{project_id}/gates", of_project, State::On, governance::gates)
        .get(
            "get_settings",
            "/api/v1/stakeholders/projects/{project_id}/settings",
            of_project,
            State::On,
            governance::settings,
        )
        .get(
            "list_roles",
            "/api/v1/stakeholders/projects/{project_id}/organisation/roles",
            of_project,
            State::On,
            organisation::list_roles,
        )
        .get(
            "list_bodies",
            "/api/v1/stakeholders/projects/{project_id}/organisation/bodies",
            of_project,
            State::On,
            organisation::list_bodies,
        )
        .get(
            "get_mandates",
            "/api/v1/stakeholders/projects/{project_id}/organisation/mandates",
            of_project,
            State::On,
            organisation::list_mandates,
        )
        .get(
            "conflicts",
            "/api/v1/stakeholders/projects/{project_id}/organisation/conflicts",
            of_project,
            State::On,
            organisation::list_conflicts,
        )
        .get(
            "who_decides",
            "/api/v1/stakeholders/projects/{project_id}/organisation/who-decides",
            of_project,
            State::On,
            organisation::who_decides,
        );
    promises::declare(organise::declare(planning::declare(parties::declare(write::declare(reads)))))
}

async fn list_frameworks(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::page(&catalogues::available(&ctx, &user, KIND, None).await?)
}

async fn shipped_framework(ctx: Ctx, _: Principal) -> Outcome {
    let version = ask::whole(&ctx, "version", 0, i64::MAX)?;
    let found = catalogues::body(&ctx, KIND, ctx.word("framework_id")?, version)?;
    let body = found.ok_or_else(|| NAMED.not_found(&ctx, "unknown_catalogue"))?;
    catalogues::answer(&body)
}

async fn diff_framework(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::changes(&ctx, &user, Some(KIND), NAMED).await
}

#[derive(sqlx::FromRow)]
struct AssessmentRow {
    id: String,
    stakeholder_id: String,
    method_code: String,
    method_version: i32,
    scores: String,
    classification: Option<String>,
    engagement_current: Option<String>,
    engagement_desired: Option<String>,
    attitude: Option<i32>,
    rationale: String,
    assessed_by: Option<String>,
    assessed_at: String,
}

#[derive(Serialize)]
pub(crate) struct Assessment {
    pub(crate) id: String,
    pub(crate) stakeholder_id: String,
    pub(crate) method_code: String,
    pub(crate) method_version: i32,
    pub(crate) scores: Map<String, Value>,
    pub(crate) classification: Option<String>,
    pub(crate) engagement_current: Option<String>,
    pub(crate) engagement_desired: Option<String>,
    pub(crate) attitude: Option<i32>,
    pub(crate) rationale: String,
    pub(crate) assessed_by: Option<String>,
    pub(crate) assessed_at: String,
}

/// The whole list at once, in the envelope of a page.
#[derive(Serialize)]
struct Listed<'a, T> {
    items: &'a [T],
    total: usize,
    offset: usize,
    limit: usize,
}

fn page<T: Serialize>(items: &[T]) -> Outcome {
    let total = items.len();
    Reply::json(&Listed { items, total, offset: 0, limit: total })
}

const STAKEHOLDER: &str = "SELECT count(*) FROM oe_stakeholders_stakeholder WHERE project_id = $1 AND id = $2";
/// The time is written as `datetime.isoformat` writes it.
const ASSESSMENTS: &str = "\
    SELECT id, stakeholder_id, method_code, method_version, scores::text AS scores, classification, \
           engagement_current, engagement_desired, attitude, rationale, assessed_by, \
           replace(to_char(assessed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                   '.000000+', '+') AS assessed_at \
      FROM oe_stakeholders_assessment WHERE project_id = $1 AND stakeholder_id = $2 \
     ORDER BY assessed_at DESC, created_at DESC";

async fn assessments(ctx: Ctx, _: Principal) -> Outcome {
    let (project, stakeholder) = (ctx.project()?, ctx.id("stakeholder_id")?);
    let found: i64 = sqlx::query_scalar(STAKEHOLDER).bind(project).bind(stakeholder).fetch_one(&ctx.pool).await?;
    if found == 0 {
        return Err(NAMED.not_found(&ctx, "stakeholder_not_found"));
    }
    let rows: Vec<AssessmentRow> =
        sqlx::query_as(ASSESSMENTS).bind(project).bind(stakeholder).fetch_all(&ctx.pool).await?;
    let items = rows
        .into_iter()
        .map(|row| {
            Ok(Assessment {
                id: id(row.id)?,
                stakeholder_id: id(row.stakeholder_id)?,
                method_code: row.method_code,
                method_version: row.method_version,
                scores: record(&row.scores)?,
                classification: row.classification,
                engagement_current: row.engagement_current,
                engagement_desired: row.engagement_desired,
                attitude: row.attitude,
                rationale: row.rationale,
                assessed_by: row.assessed_by.map(guid).transpose()?,
                assessed_at: row.assessed_at,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    page(&items)
}

#[derive(Serialize, sqlx::FromRow)]
struct Requirement {
    id: String,
    set_id: String,
    set_name: String,
    entity: String,
    attribute: String,
    constraint_type: String,
    constraint_value: String,
    unit: String,
    status: String,
}

const REQUIREMENTS: &str = "\
    SELECT r.id, r.requirement_set_id AS set_id, s.name AS set_name, r.entity, r.attribute, r.constraint_type, \
           r.constraint_value, r.unit, r.status \
      FROM oe_requirements_item r JOIN oe_requirements_set s ON s.id = r.requirement_set_id \
     WHERE s.project_id = $1 ORDER BY s.name, r.entity, r.attribute";

async fn requirements(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Requirement> = sqlx::query_as(REQUIREMENTS).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    for row in &rows {
        id(row.id.clone())?;
        id(row.set_id.clone())?;
    }
    Reply::json(&json!({"items": rows}))
}

/// No module hands in release items yet (`stakeholders/authority.py`).
async fn release_items(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&json!({"items": [], "available": false, "reason": "commitment_release_not_installed"}))
}
