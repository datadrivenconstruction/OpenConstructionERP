//! HSE advanced: the registers of job safety analyses, permits, talks, audits and actions.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, failed, plain},
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};
use time::OffsetDateTime;

mod edit;
mod escalation;
mod events;
mod generated;
mod records;
mod write;

use generated::*;

const READ: &str = "hse_advanced.read";

#[must_use]
pub fn module() -> Module {
    let of_record =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project the record belongs to" };
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let registers = write::declare(generated::declare(Module::new("hse_advanced")));
    let root = events::declare(records::declare(edit::declare(registers)));
    root.get(
        "escalation_matrix",
        "/api/v1/hse-advanced/incident-escalation-matrix",
        Access::Permission(READ),
        State::On,
        escalation::matrix,
    )
    .get("get_jsa", "/api/v1/hse-advanced/jsa/{item_id}", of_record, State::On, get_jsa)
    .get("get_permit", "/api/v1/hse-advanced/permits/{item_id}", of_record, State::On, get_permit)
    .get(
        "permit_prereq_status",
        "/api/v1/hse-advanced/permits/{item_id}/prerequisites",
        of_record,
        State::On,
        permit_prereq_status,
    )
    .get("get_toolbox_talk", "/api/v1/hse-advanced/toolbox-talks/{item_id}", of_record, State::On, get_toolbox_talk)
    .get("get_audit", "/api/v1/hse-advanced/audits/{item_id}", of_record, State::On, get_audit)
    .get("list_findings", "/api/v1/hse-advanced/audits/{item_id}/findings", of_record, State::On, list_findings)
    .get("get_capa", "/api/v1/hse-advanced/capas/{item_id}", of_record, State::On, get_capa)
    .get("get_investigation", "/api/v1/hse-advanced/investigations/{item_id}", of_record, State::On, get_investigation)
    .get(
        "list_investigations",
        "/api/v1/hse-advanced/investigations/",
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project named by the query" },
        State::On,
        list_investigations,
    )
    .get(
        "permit_dashboard",
        "/api/v1/hse-advanced/permits/dashboard/{project_id}",
        of_project,
        State::On,
        permit_dashboard,
    )
    .get(
        "project_dashboard",
        "/api/v1/hse-advanced/dashboard/project/{project_id}",
        of_project,
        State::On,
        project_dashboard,
    )
}

/// One row of a statement whose first parameter is an id. A missing one is Python's to word.
async fn one<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("no such record"))
}

/// The record named by the path, once the user may open its project.
async fn record<T>(ctx: &Ctx, user: &Principal, sql: &'static str, project: fn(&T) -> &Id) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row: T = one(ctx, sql, ctx.id("item_id")?).await?;
    projects::check(&ctx.pool, &project(&row).0, user, Rule::Shared).await?;
    Ok(row)
}

const AUDITS: &str = concat!(
    "SELECT ",
    audit_response!(),
    "FROM oe_hse_advanced_audit t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "ORDER BY t.conducted_at DESC LIMIT $3 OFFSET $4"
);
const AUDIT: &str = concat!("SELECT ", audit_response!(), "FROM oe_hse_advanced_audit t WHERE t.id = $1");

async fn list_audits(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListAudits::read(&ctx)?;
    let rows: Vec<AuditResponse> = sqlx::query_as(AUDITS)
        .bind(ctx.project()?)
        .bind(asked.status)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_audit(ctx: Ctx, user: Principal) -> Outcome {
    let row: AuditResponse = record(&ctx, &user, AUDIT, |row: &AuditResponse| &row.project_id).await?;
    Reply::json(&row)
}

#[derive(Serialize, sqlx::FromRow)]
struct Finding {
    id: Id,
    audit_id: Id,
    item_description: String,
    category: String,
    severity: String,
    is_passed: bool,
    evidence_url: Option<String>,
    corrective_action_ref: Option<Id>,
    created_at: String,
    updated_at: String,
}

const FINDINGS: &str = concat!(
    "SELECT t.id, t.audit_id, t.item_description, t.category, t.severity, t.is_passed, t.evidence_url, ",
    "t.corrective_action_ref, ",
    oe_core::moment!("t.created_at"),
    " AS created_at, ",
    oe_core::moment!("t.updated_at"),
    " AS updated_at FROM oe_hse_advanced_audit_finding t WHERE t.audit_id = $1"
);

async fn list_findings(ctx: Ctx, user: Principal) -> Outcome {
    let audit: AuditResponse = record(&ctx, &user, AUDIT, |row: &AuditResponse| &row.project_id).await?;
    let rows: Vec<Finding> = sqlx::query_as(FINDINGS).bind(&audit.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

const CAPAS: &str = concat!(
    "SELECT ",
    caparesponse!(),
    "FROM oe_hse_advanced_capa t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "ORDER BY t.target_date LIMIT $3 OFFSET $4"
);
const CAPA: &str = concat!("SELECT ", caparesponse!(), "FROM oe_hse_advanced_capa t WHERE t.id = $1");

async fn list_capas(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListCapas::read(&ctx)?;
    let rows: Vec<CAPAResponse> = sqlx::query_as(CAPAS)
        .bind(ctx.project()?)
        .bind(asked.status)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_capa(ctx: Ctx, user: Principal) -> Outcome {
    let row: CAPAResponse = record(&ctx, &user, CAPA, |row: &CAPAResponse| &row.project_id).await?;
    Reply::json(&row)
}

const CERTIFICATIONS: &str = concat!(
    "SELECT ",
    certification_response!(),
    "FROM oe_hse_advanced_certification t WHERE ($1::text IS NULL OR t.owner_user_id = $1) ",
    "AND ($2::text IS NULL OR t.status = $2) ORDER BY t.valid_until LIMIT $3 OFFSET $4"
);
const CERTIFICATION: &str =
    concat!("SELECT ", certification_response!(), "FROM oe_hse_advanced_certification t WHERE t.id = $1");

async fn list_certifications(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListCertifications::read(&ctx)?;
    let rows: Vec<CertificationResponse> = sqlx::query_as(CERTIFICATIONS)
        .bind(asked.owner_user_id)
        .bind(asked.status)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_certification(ctx: Ctx, _: Principal) -> Outcome {
    let row: CertificationResponse = one(&ctx, CERTIFICATION, ctx.id("item_id")?).await?;
    Reply::json(&row)
}

const TEMPLATES: &str = concat!(
    "SELECT ",
    jsatemplate_response!(),
    "FROM oe_hse_advanced_jsa_template t WHERE ($1::text IS NULL OR t.trade = $1) ",
    "AND ($2::text IS NULL OR t.region = $2) AND t.is_active = $3 ORDER BY t.trade, t.name LIMIT $4 OFFSET $5"
);

async fn list_jsa_templates(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListJsaTemplates::read(&ctx)?;
    let rows: Vec<JSATemplateResponse> = sqlx::query_as(TEMPLATES)
        .bind(asked.trade)
        .bind(asked.region)
        .bind(asked.is_active)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

const ANALYSES: &str = concat!(
    "SELECT ",
    jsaresponse!(),
    "FROM oe_hse_advanced_jsa t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "ORDER BY t.created_at DESC LIMIT $3 OFFSET $4"
);
const ANALYSIS: &str = concat!("SELECT ", jsaresponse!(), "FROM oe_hse_advanced_jsa t WHERE t.id = $1");

async fn list_jsa(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListJsa::read(&ctx)?;
    let rows: Vec<JSAResponse> = sqlx::query_as(ANALYSES)
        .bind(ctx.project()?)
        .bind(asked.status)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_jsa(ctx: Ctx, user: Principal) -> Outcome {
    let row: JSAResponse = record(&ctx, &user, ANALYSIS, |row: &JSAResponse| &row.project_id).await?;
    Reply::json(&row)
}

const PERMITS: &str = concat!(
    "SELECT ",
    permit_response!(),
    "FROM oe_hse_advanced_ptw t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "AND ($3::text IS NULL OR t.permit_type = $3) ORDER BY t.work_start DESC LIMIT $4 OFFSET $5"
);
const PERMIT: &str = concat!("SELECT ", permit_response!(), "FROM oe_hse_advanced_ptw t WHERE t.id = $1");

async fn list_permits(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListPermits::read(&ctx)?;
    let rows: Vec<PermitResponse> = sqlx::query_as(PERMITS)
        .bind(ctx.project()?)
        .bind(asked.status)
        .bind(asked.r#type)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn permit(ctx: &Ctx, user: &Principal) -> Result<PermitResponse, Stop> {
    record(ctx, user, PERMIT, |row: &PermitResponse| &row.project_id).await
}

async fn get_permit(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&permit(&ctx, &user).await?)
}

#[derive(Serialize)]
struct Prerequisites<'a> {
    permit_id: &'a Id,
    permit_type: &'a str,
    prereqs_required: Vec<&'static str>,
    prereqs_met: Vec<&'static str>,
    prereqs_missing: Vec<&'static str>,
    ready_to_activate: bool,
}

/// What a permit of this type has to have before work starts.
fn required(permit_type: &str) -> &'static [&'static str] {
    const JSA: &str = "prereq_jsa_approved";
    const SUPERVISOR: &str = "prereq_supervisor_present";
    match permit_type {
        "hot_work" => &[JSA, "prereq_fire_watch_assigned", "prereq_extinguisher_present"],
        "confined_space" => &[JSA, SUPERVISOR, "prereq_atmospheric_test_passed"],
        "work_at_height" | "excavation" | "electrical" | "lifting" | "lockout_tagout" => &[JSA, SUPERVISOR],
        _ => &[JSA],
    }
}

/// What the permit has of that, and what is missing.
fn prerequisites(row: &PermitResponse) -> (Vec<&'static str>, Vec<&'static str>) {
    let holds = |flag: &str| match flag {
        "prereq_jsa_approved" => row.prereq_jsa_approved,
        "prereq_supervisor_present" => row.prereq_supervisor_present,
        "prereq_fire_watch_assigned" => row.prereq_fire_watch_assigned,
        "prereq_extinguisher_present" => row.prereq_extinguisher_present,
        _ => row.prereq_atmospheric_test_passed,
    };
    required(&row.permit_type).iter().copied().partition(|flag| holds(flag))
}

async fn permit_prereq_status(ctx: Ctx, user: Principal) -> Outcome {
    let row = permit(&ctx, &user).await?;
    let (met, missing) = prerequisites(&row);
    Reply::json(&Prerequisites {
        permit_id: &row.id,
        permit_type: &row.permit_type,
        prereqs_required: required(&row.permit_type).to_vec(),
        prereqs_met: met,
        ready_to_activate: missing.is_empty(),
        prereqs_missing: missing,
    })
}

const TALKS: &str = concat!(
    "SELECT ",
    toolbox_talk_response!(),
    "FROM oe_hse_advanced_toolbox_talk t WHERE t.project_id = $1 ",
    "ORDER BY t.conducted_at DESC LIMIT $2 OFFSET $3"
);
const TALK: &str = concat!("SELECT ", toolbox_talk_response!(), "FROM oe_hse_advanced_toolbox_talk t WHERE t.id = $1");

async fn list_toolbox_talks(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListToolboxTalks::read(&ctx)?;
    let rows: Vec<ToolboxTalkResponse> = sqlx::query_as(TALKS)
        .bind(ctx.project()?)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_toolbox_talk(ctx: Ctx, user: Principal) -> Outcome {
    let row: ToolboxTalkResponse = record(&ctx, &user, TALK, |row: &ToolboxTalkResponse| &row.project_id).await?;
    Reply::json(&row)
}

const TOPICS: &str = concat!(
    "SELECT ",
    toolbox_topic_response!(),
    "FROM oe_hse_advanced_toolbox_topic t WHERE t.is_active = $1 ",
    "AND ($2::text IS NULL OR t.language = $2) ORDER BY t.code LIMIT $3 OFFSET $4"
);

async fn list_topics(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListTopics::read(&ctx)?;
    let rows: Vec<ToolboxTopicResponse> = sqlx::query_as(TOPICS)
        .bind(asked.is_active)
        .bind(asked.language.filter(|language| !language.is_empty()))
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

const ISSUES: &str = concat!(
    "SELECT ",
    ppeissue_response!(),
    "FROM oe_hse_advanced_ppe_issue t WHERE ($1::text IS NULL OR t.recipient_user_id = $1) ",
    "AND ($2::text IS NULL OR t.status = $2) ORDER BY t.issued_at DESC LIMIT $3 OFFSET $4"
);
const ISSUE: &str = concat!("SELECT ", ppeissue_response!(), "FROM oe_hse_advanced_ppe_issue t WHERE t.id = $1");

async fn list_ppe(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListPpe::read(&ctx)?;
    let rows: Vec<PPEIssueResponse> = sqlx::query_as(ISSUES)
        .bind(asked.recipient_user_id)
        .bind(asked.status)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_ppe(ctx: Ctx, _: Principal) -> Outcome {
    let row: PPEIssueResponse = one(&ctx, ISSUE, ctx.id("item_id")?).await?;
    Reply::json(&row)
}

#[derive(Serialize, sqlx::FromRow)]
struct Investigation {
    id: Id,
    incident_ref: Id,
    investigation_lead: Option<Id>,
    started_at: String,
    completed_at: Option<String>,
    method: String,
    findings: String,
    recommendations: String,
    status: String,
    report_url: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! investigation_rows {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.incident_ref, t.investigation_lead, ",
            oe_core::moment!("t.started_at"),
            " AS started_at, ",
            oe_core::moment!("t.completed_at"),
            " AS completed_at, t.method, t.findings, t.recommendations, t.status, t.report_url, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at FROM oe_hse_advanced_incident_investigation t WHERE ",
            $rest
        )
    };
}

const INVESTIGATIONS: &str = investigation_rows!(
    "t.incident_ref IN (SELECT i.id FROM oe_safety_incident i WHERE i.project_id = $1) \
     AND ($2::text IS NULL OR t.status = $2) ORDER BY t.started_at DESC LIMIT $3 OFFSET $4"
);
const INVESTIGATION: &str = investigation_rows!("t.id = $1");
const INCIDENT_PROJECT: &str = "SELECT project_id FROM oe_safety_incident WHERE id = $1";

/// The list of a project. The list of one incident is Python's to answer.
async fn list_investigations(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let incident = ask::id(&ctx, "incident_ref")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let status = ask::text(&ctx, "status", 0, usize::MAX)?;
    let Some(project) = project else {
        if incident.is_some() {
            return Err(Stop::Forward("the list of one incident"));
        }
        return Reply::json(&Vec::<Investigation>::new());
    };
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let rows: Vec<Investigation> = sqlx::query_as(INVESTIGATIONS)
        .bind(project)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_investigation(ctx: Ctx, user: Principal) -> Outcome {
    let row: Investigation = one(&ctx, INVESTIGATION, ctx.id("item_id")?).await?;
    let project: Option<String> =
        sqlx::query_scalar(INCIDENT_PROJECT).bind(&row.incident_ref.0).fetch_optional(&ctx.pool).await?;
    let project = project.ok_or(Stop::Forward("an investigation whose incident is not on file"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    Reply::json(&row)
}

#[derive(Serialize)]
struct Entry {
    permit_id: Id,
    permit_number: String,
    permit_type: String,
    status: String,
    work_start: String,
    work_end: String,
}

#[derive(sqlx::FromRow)]
struct Card {
    id: Id,
    permit_number: String,
    permit_type: String,
    status: String,
    work_start: String,
    work_end: String,
    /// Changed today, by the calendar of UTC.
    today: bool,
}

impl Card {
    fn entry(self) -> Entry {
        Entry {
            permit_id: self.id,
            permit_number: self.permit_number,
            permit_type: self.permit_type,
            status: self.status,
            work_start: self.work_start,
            work_end: self.work_end,
        }
    }
}

macro_rules! cards {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.permit_number, t.permit_type, t.status, ",
            oe_core::moment!("t.work_start"),
            " AS work_start, ",
            oe_core::moment!("t.work_end"),
            " AS work_end, (t.updated_at AT TIME ZONE 'UTC')::date = (now() AT TIME ZONE 'UTC')::date AS today ",
            "FROM oe_hse_advanced_ptw t WHERE t.project_id = $1 AND ",
            $rest
        )
    };
}

const AT_WORK: &str = cards!("t.status = 'active' AND t.work_start <= now() AND t.work_end >= now()");
const BY_STATUS: &str = cards!("t.status = $2 ORDER BY t.work_start DESC LIMIT 100");

#[derive(Serialize)]
struct PermitBoard<'a> {
    project_id: &'a str,
    active: Vec<Entry>,
    pending: Vec<Entry>,
    closed_today: Vec<Entry>,
}

async fn by_status(ctx: &Ctx, project: &str, status: &'static str) -> Result<Vec<Card>, Stop> {
    sqlx::query_as(BY_STATUS).bind(project).bind(status).fetch_all(&ctx.pool).await.map_err(failed)
}

async fn permit_dashboard(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let active: Vec<Card> = sqlx::query_as(AT_WORK).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let pending = by_status(&ctx, project, "requested").await?;
    let closed = by_status(&ctx, project, "closed").await?;
    Reply::json(&PermitBoard {
        project_id: project,
        active: active.into_iter().map(Card::entry).collect(),
        pending: pending.into_iter().map(Card::entry).collect(),
        closed_today: closed.into_iter().filter(|card| card.today).map(Card::entry).collect(),
    })
}

/// The counts in one statement. Python counts expiring certificates over all projects.
const COUNTS: &str = "\
    SELECT (SELECT count(*) FROM oe_hse_advanced_jsa WHERE project_id = $1) AS jsa_count, \
           (SELECT count(*) FROM oe_hse_advanced_ptw WHERE project_id = $1 AND status = 'active') AS active_permits, \
           (SELECT count(*) FROM oe_hse_advanced_capa WHERE project_id = $1 AND status = 'overdue') AS overdue_capas, \
           (SELECT count(*) FROM oe_hse_advanced_capa WHERE project_id = $1 AND status = 'open') AS open_capas, \
           (SELECT count(*) FROM oe_hse_advanced_toolbox_talk WHERE project_id = $1 \
                AND conducted_at >= $2 AND conducted_at < $3) AS talks, \
           (SELECT count(*) FROM oe_hse_advanced_certification WHERE status = 'valid' \
                AND valid_until <= $4 AND valid_until >= $5) AS expiring";

#[derive(sqlx::FromRow)]
struct Counts {
    jsa_count: i64,
    active_permits: i64,
    overdue_capas: i64,
    open_capas: i64,
    talks: i64,
    expiring: i64,
}

const SCORES: &str = "\
    SELECT score_total::float8 AS total, max_score::float8 AS most FROM oe_hse_advanced_audit \
     WHERE project_id = $1 AND status = 'completed' ORDER BY conducted_at DESC LIMIT 100";

#[derive(Serialize)]
struct Board<'a> {
    project_id: &'a str,
    jsa_count: i64,
    active_permits: i64,
    overdue_capas: i64,
    open_capas: i64,
    audits_completed: usize,
    toolbox_talks_this_month: i64,
    expiring_certs_30d: i64,
    avg_audit_score: Option<f64>,
}

/// The mean of the scores in percent, as `sum()` of Python adds them and `round(x, 2)` rounds.
fn average(scores: &[(Option<f64>, Option<f64>)]) -> Result<Option<f64>, Stop> {
    let (mut sum, mut lost, mut count) = (0.0_f64, 0.0_f64, 0_u32);
    for &(total, most) in scores {
        let (Some(total), Some(most)) = (total, most) else { continue };
        if most <= 0.0 {
            continue;
        }
        let percent = total / most * 100.0;
        let next = sum + percent;
        lost += if sum.abs() >= percent.abs() { sum - next + percent } else { percent - next + sum };
        sum = next;
        count += 1;
    }
    if count == 0 {
        return Ok(None);
    }
    let mean = (sum + lost) / f64::from(count);
    let rounded: f64 = format!("{mean:.2}").parse().map_err(|_| Stop::Forward("a mean that is no number"))?;
    if plain(rounded) { Ok(Some(rounded)) } else { Err(Stop::Forward("a mean Python writes differently")) }
}

async fn project_dashboard(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let now = OffsetDateTime::now_utc();
    let today = now.date();
    let first = today.replace_day(1).map_err(|_| Stop::Forward("no first day of the month"))?;
    let next = first + time::Duration::days(i64::from(today.month().length(today.year())));
    let counts: Counts = sqlx::query_as(COUNTS)
        .bind(project)
        .bind(first.midnight().assume_utc())
        .bind(next.midnight().assume_utc())
        .bind(today + time::Duration::days(30))
        .bind(today)
        .fetch_one(&ctx.pool)
        .await?;
    let scores: Vec<(Option<f64>, Option<f64>)> = sqlx::query_as(SCORES).bind(project).fetch_all(&ctx.pool).await?;
    Reply::json(&Board {
        project_id: project,
        jsa_count: counts.jsa_count,
        active_permits: counts.active_permits,
        overdue_capas: counts.overdue_capas,
        open_capas: counts.open_capas,
        audits_completed: scores.len(),
        toolbox_talks_this_month: counts.talks,
        expiring_certs_30d: counts.expiring,
        avg_audit_score: average(&scores)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mean_of_scores() {
        assert_eq!(average(&[]).unwrap(), None);
        assert_eq!(average(&[(Some(1.0), Some(0.0)), (None, Some(5.0))]).unwrap(), None);
        assert_eq!(average(&[(Some(2.0), Some(3.0)), (Some(1.0), Some(1.0))]).unwrap(), Some(83.33));
    }
}
