//! Risks: the register of a project and one risk.

mod change;
mod contingency;
mod escalation;
mod figures;
mod number;
mod rules;
mod simulation;
mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, moment, projects,
    rules::Finding,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

use crate::number::{Amount, Probability, score};

#[must_use]
pub fn module() -> Module {
    let permission = Some("risk.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the risk belongs to" };
    let reason = "the handler skips the risks of projects the caller may not open";
    let removal = Access::NoProject { permission: Some("risk.delete"), reason };
    let change = Access::NoProject { permission: Some("risk.update"), reason };
    let single_change = Access::NoProject { permission: Some("risk.update"), reason: "the handler checks the project" };
    let single = Access::NoProject { permission: Some("risk.delete"), reason: "the handler checks the project" };
    let within = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    Module::new("risk")
        .get("list", "/api/v1/risk/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("detail", "/api/v1/risk/{risk_id}", by_id, State::On, detail)
        .get("get_matrix", "/api/v1/risk/matrix/", of_project, State::On, figures::matrix)
        .get("get_summary", "/api/v1/risk/summary/", of_project, State::On, figures::summary)
        .get(
            "last_simulation",
            "/api/v1/risk/projects/{project_id}/simulate/last",
            of_project,
            State::On,
            figures::last_simulation,
        )
        .get(
            "get_contingency_position",
            "/api/v1/risk/projects/{project_id}/contingency",
            of_project,
            State::On,
            contingency::shown,
        )
        .write_body("update_risk", Method::PATCH, "/api/v1/risk/{risk_id}", single_change, State::On, change::update)
        .write_body(
            "escalate_project_risks",
            Method::POST,
            "/api/v1/risk/projects/{project_id}/escalate",
            within("risk.escalate"),
            State::On,
            escalation::sweep,
        )
        .write_body(
            "simulate_risks",
            Method::POST,
            "/api/v1/risk/projects/{project_id}/simulate",
            within("risk.update"),
            State::On,
            simulation::simulate,
        )
        .write_body(
            "confirm_contingency_drawdown",
            Method::POST,
            "/api/v1/risk/projects/{project_id}/contingency/drawdowns/{risk_id}",
            within("risk.contingency"),
            State::On,
            contingency::confirm,
        )
        .write(
            "reverse_contingency_drawdown",
            Method::DELETE,
            "/api/v1/risk/projects/{project_id}/contingency/drawdowns/{risk_id}",
            within("risk.contingency"),
            State::On,
            contingency::reverse,
        )
        .write_body(
            "batch_delete_risks",
            Method::POST,
            "/api/v1/risk/batch/delete/",
            removal,
            State::On,
            write::delete_many,
        )
        .write_body(
            "batch_update_risk_status",
            Method::PATCH,
            "/api/v1/risk/batch/status/",
            change,
            State::On,
            write::set_status,
        )
        .write("delete_risk", Method::DELETE, "/api/v1/risk/{risk_id}", single, State::On, write::delete_one)
}

#[derive(Serialize, sqlx::FromRow)]
struct Risk {
    id: Id,
    project_id: Id,
    code: String,
    title: String,
    description: String,
    category: String,
    #[sqlx(try_from = "String")]
    probability: Probability,
    #[sqlx(try_from = "String")]
    impact_cost: Amount,
    impact_schedule_days: i32,
    impact_severity: String,
    /// Always worked out anew: the stored column holds scores of two scales.
    #[sqlx(skip)]
    risk_score: f64,
    probability_score: Option<i32>,
    impact_score_cost: Option<i32>,
    impact_score_time: Option<i32>,
    risk_tier: Option<String>,
    status: String,
    mitigation_strategy: String,
    contingency_plan: String,
    owner_name: String,
    owner_user_id: Option<Id>,
    #[sqlx(try_from = "String")]
    response_cost: Amount,
    currency: String,
    escalated: bool,
    escalated_at: Option<String>,
    escalation_trigger: Option<String>,
    escalation_threshold: Option<i32>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    /// Filled only after a write.
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
}

macro_rules! rows {
    ($rest:expr) => {
        concat!(
            "SELECT r.id, r.project_id, r.code, r.title, r.description, r.category, r.probability, r.impact_cost, ",
            "r.impact_schedule_days, r.impact_severity, r.probability_score, r.impact_score_cost, ",
            "r.impact_score_time, r.risk_tier, r.status, r.mitigation_strategy, r.contingency_plan, r.owner_name, ",
            "r.owner_user_id, r.response_cost, r.currency, r.escalated, ",
            moment!("r.escalated_at"),
            " AS escalated_at, r.escalation_trigger, r.escalation_threshold, r.metadata::text AS metadata, ",
            moment!("r.created_at"),
            " AS created_at, ",
            moment!("r.updated_at"),
            " AS updated_at FROM oe_risk_register r WHERE ",
            $rest
        )
    };
}

macro_rules! wanted {
    () => {
        "r.project_id = $1 AND ($2::text IS NULL OR r.status = $2) AND ($3::text IS NULL OR r.category = $3) \
         AND ($4::text IS NULL OR r.impact_severity = $4)"
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_risk_register r WHERE ", wanted!());
const ROWS: &str = rows!(wanted!());
const ONE: &str = rows!("r.id = $1");

/// Columns that hold numbers as text, where an empty one counts as zero.
const NUMBERS: [&str; 4] = ["risk_score", "probability", "impact_cost", "response_cost"];
const PLAIN: [&str; 10] = [
    "created_at",
    "updated_at",
    "code",
    "title",
    "status",
    "category",
    "impact_severity",
    "impact_schedule_days",
    "probability_score",
    "risk_tier",
];

/// Only names from the two lists reach the SQL. Any other field sorts by the newest first.
fn order(field: Option<&str>, direction: &str) -> String {
    let known = |names: &[&'static str]| names.iter().copied().find(|name| field == Some(*name));
    if let Some(name) = known(&NUMBERS) {
        format!("CASE WHEN r.{name} = '' THEN 0 ELSE CAST(r.{name} AS FLOAT) END {direction}")
    } else if let Some(name) = known(&PLAIN) {
        format!("r.{name} {direction}")
    } else {
        "r.created_at DESC".to_owned()
    }
}

struct Filter<'a> {
    page: PageQuery,
    status: Option<&'a str>,
    category: Option<&'a str>,
    severity: Option<&'a str>,
    order: String,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let upwards = ask::one_of(ctx, "sort_order", &["asc", "desc"])? == Some("asc");
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            status: ctx.query("status"),
            category: ctx.query("category"),
            severity: ctx.query("severity"),
            order: order(ctx.query("sort_by"), if upwards { "ASC" } else { "DESC" }),
        })
    }
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page {
    items: Vec<Risk>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn scored(mut risk: Risk) -> Result<Risk, Stop> {
    risk.risk_score = score(risk.probability, &risk.impact_severity)?;
    Ok(risk)
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let Filter { page, status, category, severity, order } = Filter::read(&ctx)?;
    let total =
        sqlx::query_scalar(COUNT).bind(project).bind(status).bind(category).bind(severity).fetch_one(&ctx.pool).await?;
    let sorted = sqlx::AssertSqlSafe(format!("{ROWS} ORDER BY {order} LIMIT $5 OFFSET $6"));
    let rows: Vec<Risk> = sqlx::query_as(sorted)
        .bind(project)
        .bind(status)
        .bind(category)
        .bind(severity)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows.into_iter().map(scored).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Risk> =
        sqlx::query_as(ONE).bind(ctx.id("risk_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Risk item not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&scored(row)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_known_fields_reach_the_order() {
        assert_eq!(order(Some("title"), "ASC"), "r.title ASC");
        assert_eq!(
            order(Some("probability"), "DESC"),
            "CASE WHEN r.probability = '' THEN 0 ELSE CAST(r.probability AS FLOAT) END DESC"
        );
        for other in [None, Some(""), Some("id"), Some("title; DROP TABLE x")] {
            assert_eq!(order(other, "ASC"), "r.created_at DESC");
        }
    }
}
