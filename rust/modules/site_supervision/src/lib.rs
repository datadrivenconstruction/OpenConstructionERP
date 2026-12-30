//! Design-side site supervision: visits, their entries, what the two add up to, and their changes.

mod meta;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, projects,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::types::time::OffsetDateTime;

mod generated;

use generated::*;

const READ: &str = "site_supervision.read";

#[must_use]
pub fn module() -> Module {
    let of_record =
        || Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the record" };
    let of_project = || Access::Project { permission: Some(READ), rule: Rule::Shared };
    let by_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let in_project = Access::ProjectInBody { permission: Some("site_supervision.create"), rule: Rule::Shared };
    let of_visit_body = by_record("site_supervision.create");
    let changing = by_record("site_supervision.update");
    let removing = by_record("site_supervision.delete");
    generated::declare(Module::new("site_supervision"))
        .get("get_meta", "/api/v1/site-supervision/meta", Access::Permission(READ), State::On, meta::get_meta)
        .get("export_visit", "/api/v1/site-supervision/visits/{visit_id}/export", of_record(), State::On, export_visit)
        .get("plan_vs_fact", "/api/v1/site-supervision/plan-vs-fact", of_project(), State::On, plan_vs_fact)
        .get("hidden_works", "/api/v1/site-supervision/hidden-works", of_project(), State::On, hidden_works)
        .get("change_links", "/api/v1/site-supervision/change-links", of_project(), State::On, change_links)
        .get("plan_coverage", "/api/v1/site-supervision/plan-coverage", of_project(), State::On, plan_coverage)
        .write_body(
            "create_visit",
            Method::POST,
            "/api/v1/site-supervision/visits/",
            in_project,
            State::On,
            write::create_visit,
        )
        .write_body(
            "update_visit",
            Method::PATCH,
            "/api/v1/site-supervision/visits/{visit_id}/",
            changing,
            State::On,
            write::update_visit,
        )
        .write(
            "delete_visit",
            Method::DELETE,
            "/api/v1/site-supervision/visits/{visit_id}/",
            removing,
            State::On,
            write::delete_visit,
        )
        .write(
            "conduct_visit",
            Method::POST,
            "/api/v1/site-supervision/visits/{visit_id}/conduct",
            changing,
            State::On,
            write::conduct_visit,
        )
        .write(
            "report_visit",
            Method::POST,
            "/api/v1/site-supervision/visits/{visit_id}/report",
            changing,
            State::On,
            write::report_visit,
        )
        .write_body(
            "create_entry",
            Method::POST,
            "/api/v1/site-supervision/entries/",
            of_visit_body,
            State::On,
            write::create_entry,
        )
        .write_body(
            "update_entry",
            Method::PATCH,
            "/api/v1/site-supervision/entries/{entry_id}/",
            changing,
            State::On,
            write::update_entry,
        )
        .write_body(
            "refuse_entry",
            Method::POST,
            "/api/v1/site-supervision/entries/{entry_id}/refuse",
            changing,
            State::On,
            write::refuse_entry,
        )
        .write(
            "delete_entry",
            Method::DELETE,
            "/api/v1/site-supervision/entries/{entry_id}/",
            removing,
            State::On,
            write::delete_entry,
        )
}

const VISIT: &str =
    concat!("SELECT ", supervision_visit_response!(), "FROM oe_site_supervision_visit t WHERE t.id = $1");
const VISITS: &str = concat!(
    "SELECT ",
    supervision_visit_response!(),
    "FROM oe_site_supervision_visit t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "AND ($3::text IS NULL OR t.discipline = $3) ",
    "ORDER BY t.actual_date IS NULL, t.actual_date DESC, t.planned_date DESC"
);
const ENTRY: &str =
    concat!("SELECT ", supervision_entry_response!(), "FROM oe_site_supervision_entry t WHERE t.id = $1");
const OF_VISIT: &str = concat!(
    "SELECT ",
    supervision_entry_response!(),
    "FROM oe_site_supervision_entry t WHERE t.visit_id = $1 ORDER BY t.ordinal, t.created_at"
);
const OF_PROJECT: &str = concat!(
    "SELECT ",
    supervision_entry_response!(),
    "FROM oe_site_supervision_entry t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.category = $2) ",
    "ORDER BY t.created_at"
);

/// The visit named by the path, once the user may open its project.
async fn visit(ctx: &Ctx, user: &Principal) -> Result<SupervisionVisitResponse, Stop> {
    let id = ctx.id("visit_id")?;
    let row: Option<SupervisionVisitResponse> =
        sqlx::query_as(VISIT).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such record"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

async fn entries_of_visit(ctx: &Ctx, visit: &str) -> Result<Vec<SupervisionEntryResponse>, Stop> {
    sqlx::query_as(OF_VISIT).bind(visit).fetch_all(&ctx.pool).await.map_err(failed)
}

async fn visits(
    ctx: &Ctx,
    status: Option<&str>,
    discipline: Option<&str>,
) -> Result<Vec<SupervisionVisitResponse>, Stop> {
    let project = ctx.project()?;
    let query = sqlx::query_as(VISITS).bind(project).bind(status).bind(discipline);
    query.fetch_all(&ctx.pool).await.map_err(failed)
}

async fn entries(ctx: &Ctx, category: Option<&str>) -> Result<Vec<SupervisionEntryResponse>, Stop> {
    let project = ctx.project()?;
    let query = sqlx::query_as(OF_PROJECT).bind(project).bind(category);
    query.fetch_all(&ctx.pool).await.map_err(failed)
}

async fn get_visit(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&visit(&ctx, &user).await?)
}

async fn list_visits(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListVisits::read(&ctx)?;
    Reply::json(&visits(&ctx, asked.status, asked.discipline).await?)
}

async fn list_visit_entries(ctx: Ctx, user: Principal) -> Outcome {
    let visit = visit(&ctx, &user).await?;
    Reply::json(&entries_of_visit(&ctx, &visit.id.0).await?)
}

async fn get_entry(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("entry_id")?;
    let row: Option<SupervisionEntryResponse> =
        sqlx::query_as(ENTRY).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such record"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

// What visits and entries add up to.

const HIDDEN_WORKS: &str = "hidden_works";
/// The keys a structured record is written out with; any other goes under `extra`.
const STRUCTURED: [&str; 4] = ["element", "location", "norm_ref", "required_action"];

fn accepted(status: &str) -> bool {
    matches!(status, "addressed" | "closed")
}

fn has_outcome(visit: &SupervisionVisitResponse) -> bool {
    visit.actual_date.is_some() || matches!(visit.status.as_str(), "conducted" | "reported")
}

/// Today in UTC, in the form the dates are read in, so that the two compare as text.
fn today() -> String {
    OffsetDateTime::now_utc().date().to_string()
}

#[derive(Serialize)]
struct PlanVsFact<'a> {
    total: usize,
    planned_count: usize,
    conducted_count: usize,
    reported_count: usize,
    overdue_count: usize,
    overdue_refs: Vec<&'a str>,
    completion_ratio: f64,
    defined: bool,
    formula: &'static str,
}

async fn plan_vs_fact(ctx: Ctx, _: Principal) -> Outcome {
    let visits = visits(&ctx, None, None).await?;
    let today = today();
    let planned = visits.iter().filter(|v| v.planned_date.is_some()).count();
    let done = visits.iter().filter(|v| v.planned_date.is_some() && has_outcome(v)).count();
    let overdue: Vec<&str> = visits
        .iter()
        .filter(|v| v.planned_date.as_ref().is_some_and(|day| *day < today) && !has_outcome(v))
        .map(|v| v.id.0.as_str())
        .collect();
    Reply::json(&PlanVsFact {
        total: visits.len(),
        planned_count: planned,
        conducted_count: visits.iter().filter(|v| v.actual_date.is_some()).count(),
        reported_count: visits.iter().filter(|v| v.status == "reported").count(),
        overdue_count: overdue.len(),
        overdue_refs: overdue,
        completion_ratio: ratio(done, planned)?,
        defined: planned > 0,
        formula: "conducted_of_planned / planned_count",
    })
}

/// `round(part / whole, 4)` of Python, and `0.0` of nothing.
fn ratio(part: usize, whole: usize) -> Result<f64, Stop> {
    if whole == 0 {
        return Ok(0.0);
    }
    let unsure = Stop::Forward("a share that cannot be computed alike");
    let (Ok(part), Ok(whole)) = (u32::try_from(part), u32::try_from(whole)) else { return Err(unsure) };
    format!("{:.4}", f64::from(part) / f64::from(whole)).parse().map_err(|_| unsure)
}

#[derive(Serialize)]
struct Hidden<'a> {
    r#ref: &'a str,
    visit_id: &'a str,
    ordinal: &'a str,
    observation: &'a str,
    status: &'a str,
    accepted: bool,
    structured_fields: &'a Record,
}

async fn hidden_works(ctx: Ctx, _: Principal) -> Outcome {
    let rows = entries(&ctx, Some(HIDDEN_WORKS)).await?;
    let register: Vec<Hidden> = rows
        .iter()
        .map(|entry| Hidden {
            r#ref: &entry.id.0,
            visit_id: &entry.visit_id.0,
            ordinal: &entry.ordinal,
            observation: &entry.observation,
            status: &entry.status,
            accepted: accepted(&entry.status),
            structured_fields: &entry.structured_fields.0,
        })
        .collect();
    Reply::json(&register)
}

#[derive(Serialize)]
struct Link<'a> {
    r#ref: &'a str,
    ordinal: &'a str,
    category: &'a str,
    status: &'a str,
    links_to_change_ref: &'a str,
}

async fn change_links(ctx: Ctx, _: Principal) -> Outcome {
    let rows = entries(&ctx, None).await?;
    let links: Vec<Link> = rows
        .iter()
        .filter(|entry| matches!(entry.category.as_str(), "instruction" | "deviation"))
        .filter_map(|entry| {
            let change = entry.links_to_change_ref.as_deref().filter(|value| !value.is_empty())?;
            Some(Link {
                r#ref: &entry.id.0,
                ordinal: &entry.ordinal,
                category: &entry.category,
                status: &entry.status,
                links_to_change_ref: change,
            })
        })
        .collect();
    Reply::json(&links)
}

#[derive(Serialize)]
struct Coverage<'a> {
    passed: bool,
    planned_without_outcome: Vec<&'a str>,
    hidden_works_not_accepted: Vec<&'a str>,
    issues: Vec<String>,
    checked_visits: usize,
    checked_hidden_works: usize,
}

async fn plan_coverage(ctx: Ctx, _: Principal) -> Outcome {
    let visits = visits(&ctx, None, None).await?;
    let rows = entries(&ctx, None).await?;
    let today = today();
    let due: Vec<_> = visits.iter().filter(|v| v.planned_date.as_ref().is_some_and(|day| *day <= today)).collect();
    let missing: Vec<&str> = due.iter().filter(|v| !has_outcome(v)).map(|v| v.id.0.as_str()).collect();
    let hidden: Vec<_> = rows.iter().filter(|entry| entry.category == HIDDEN_WORKS).collect();
    let open: Vec<&str> =
        hidden.iter().filter(|entry| !accepted(&entry.status)).map(|entry| entry.id.0.as_str()).collect();

    let mut issues = Vec::new();
    if !missing.is_empty() {
        let count = missing.len();
        issues.push(format!("{count} planned supervision visit(s) inside the window have no recorded outcome."));
    }
    if !open.is_empty() {
        issues.push(format!("{} hidden-works item(s) are not yet accepted.", open.len()));
    }
    Reply::json(&Coverage {
        passed: issues.is_empty(),
        checked_visits: due.len(),
        checked_hidden_works: hidden.len(),
        planned_without_outcome: missing,
        hidden_works_not_accepted: open,
        issues,
    })
}

#[derive(Serialize)]
struct Export<'a> {
    format_version: &'static str,
    record_type: &'static str,
    visit: ExportVisit<'a>,
    entries: Vec<Record>,
}

#[derive(Serialize)]
struct ExportVisit<'a> {
    id: &'a str,
    project_id: &'a str,
    discipline: &'a str,
    visitor: &'a str,
    planned_date: Option<&'a str>,
    actual_date: Option<&'a str>,
    status: &'a str,
    summary: &'a str,
    photo_refs: &'a [String],
}

/// One entry as it is written out, its keys in the order Python builds them.
fn block(entry: &SupervisionEntryResponse) -> Record {
    let mut extra = entry.structured_fields.0.clone();
    let mut block = Record::new();
    let text = |value: &str| Value::String(value.to_owned());
    block.insert("ordinal".into(), text(&entry.ordinal));
    block.insert("category".into(), text(&entry.category));
    block.insert("observation".into(), text(&entry.observation));
    block.insert("status".into(), text(&entry.status));
    let change = entry.links_to_change_ref.as_deref().map_or(Value::Null, text);
    block.insert("links_to_change_ref".into(), change);
    for key in STRUCTURED {
        block.insert(key.into(), extra.shift_remove(key).unwrap_or(Value::Null));
    }
    if !extra.is_empty() {
        block.insert("extra".into(), Value::Object(extra));
    }
    block
}

async fn export_visit(ctx: Ctx, user: Principal) -> Outcome {
    let visit = visit(&ctx, &user).await?;
    let entries = entries_of_visit(&ctx, &visit.id.0).await?;
    Reply::json(&Export {
        format_version: "1.0",
        record_type: "site_supervision_visit",
        visit: ExportVisit {
            id: &visit.id.0,
            project_id: &visit.project_id.0,
            discipline: &visit.discipline,
            visitor: &visit.visitor,
            planned_date: visit.planned_date.as_deref(),
            actual_date: visit.actual_date.as_deref(),
            status: &visit.status,
            summary: &visit.summary,
            photo_refs: &visit.photo_refs.0,
        },
        entries: entries.iter().map(block).collect(),
    })
}
