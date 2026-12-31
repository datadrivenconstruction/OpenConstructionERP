use oe_core::{
    Ctx, Money, Outcome, PageQuery, Principal, Reply, Stop,
    json::{list as stored_list, record},
    moment,
    text::id,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::PgConnection;

use crate::{not_found, opened};

#[derive(sqlx::FromRow)]
pub(crate) struct Row {
    id: String,
    project_id: String,
    tender_id: Option<String>,
    code: String,
    title: String,
    scope_description: String,
    instructions_to_bidders: String,
    submission_deadline: Option<String>,
    decision_due_by: Option<String>,
    currency: String,
    total_budget_estimate: Money,
    status: String,
    confidentiality_level: String,
    package_type: String,
    published_at: Option<String>,
    closed_at: Option<String>,
    awarded_at: Option<String>,
    created_by: Option<String>,
    metadata: String,
    legacy_source: Option<String>,
    boq_id: Option<String>,
    legal_entity_id: Option<String>,
    cost_line_ids: Option<String>,
    evaluation_method: Option<String>,
    require_full_scope: Option<bool>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Package {
    id: String,
    pub project_id: String,
    tender_id: Option<String>,
    code: String,
    title: String,
    scope_description: String,
    instructions_to_bidders: String,
    submission_deadline: Option<String>,
    decision_due_by: Option<String>,
    currency: String,
    total_budget_estimate: Money,
    status: String,
    confidentiality_level: String,
    package_type: String,
    published_at: Option<String>,
    closed_at: Option<String>,
    awarded_at: Option<String>,
    created_by: Option<String>,
    pub metadata: Map<String, Value>,
    /// The module a copy comes from. Only the tenders show copies.
    pub legacy_source: Option<String>,
    boq_id: Option<String>,
    legal_entity_id: Option<String>,
    cost_line_ids: Option<Vec<Value>>,
    evaluation_method: Option<String>,
    require_full_scope: Option<bool>,
    created_at: String,
    updated_at: String,
}

impl Package {
    pub(crate) fn new(row: Row) -> Result<Self, Stop> {
        let cost_line_ids = match row.cost_line_ids.as_deref() {
            None | Some("null") => None,
            Some(text) => Some(stored_list(text)?),
        };
        Ok(Self {
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            tender_id: row.tender_id.map(id).transpose()?,
            code: row.code,
            title: row.title,
            scope_description: row.scope_description,
            instructions_to_bidders: row.instructions_to_bidders,
            submission_deadline: row.submission_deadline,
            decision_due_by: row.decision_due_by,
            currency: row.currency,
            total_budget_estimate: row.total_budget_estimate,
            status: row.status,
            confidentiality_level: row.confidentiality_level,
            package_type: row.package_type,
            published_at: row.published_at,
            closed_at: row.closed_at,
            awarded_at: row.awarded_at,
            created_by: row.created_by,
            metadata: record(&row.metadata)?,
            legacy_source: row.legacy_source,
            boq_id: row.boq_id.map(id).transpose()?,
            legal_entity_id: row.legal_entity_id.map(id).transpose()?,
            cost_line_ids,
            evaluation_method: row.evaluation_method,
            require_full_scope: row.require_full_scope,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

macro_rules! rows {
    ($rest:literal) => {
        concat!(
            "SELECT p.id, p.project_id, p.tender_id, p.code, p.title, p.scope_description, ",
            "p.instructions_to_bidders, p.submission_deadline, p.decision_due_by, p.currency, ",
            "p.total_budget_estimate, p.status, p.confidentiality_level, p.package_type, p.published_at, ",
            "p.closed_at, p.awarded_at, p.created_by, p.metadata::text AS metadata, p.legacy_source, p.boq_id, ",
            "p.legal_entity_id, ",
            "p.cost_line_ids::text AS cost_line_ids, p.evaluation_method, p.require_full_scope, ",
            moment!("p.created_at"),
            " AS created_at, ",
            moment!("p.updated_at"),
            " AS updated_at FROM oe_bid_management_package p WHERE ",
            $rest
        )
    };
}

const OF_PROJECT: &str = rows!(
    "p.legacy_source IS NULL AND p.project_id = $1 AND ($2::text IS NULL OR p.status = $2) \
     ORDER BY p.created_at DESC LIMIT $3 OFFSET $4"
);
const ONE: &str = rows!("p.legacy_source IS NULL AND p.id = $1");
/// A copy of another module too.
pub(crate) const ANY: &str = rows!("p.id = $1");

/// The package as a value, for a change that still has to put a figure as it was sent.
pub(crate) async fn value(db: &mut PgConnection, package: &str) -> Result<serde_json::Value, Stop> {
    let row: Row = sqlx::query_as(ONE).bind(package).fetch_one(db).await?;
    serde_json::to_value(Package::new(row)?).map_err(|_| Stop::Forward("a record that cannot be written"))
}

/// The package as the transaction of a write has left it.
pub(crate) async fn reread(db: &mut PgConnection, package: &str) -> Outcome {
    let row: Row = sqlx::query_as(ONE).bind(package).fetch_one(db).await?;
    Reply::json(&Package::new(row)?)
}

pub(crate) struct Filter<'a> {
    page: PageQuery,
    status: Option<&'a str>,
}

impl<'a> Filter<'a> {
    pub(crate) fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let status = ctx.query("status");
        if status.is_some_and(|status| status.contains('\0')) {
            return Err(Stop::Forward("a filter that the database refuses"));
        }
        Ok(Self { page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?, status })
    }
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let rows: Vec<Row> = sqlx::query_as(OF_PROJECT)
        .bind(project)
        .bind(filter.status)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    Reply::json(&rows.into_iter().map(Package::new).collect::<Result<Vec<_>, _>>()?)
}

pub(crate) async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let package = ctx.id("package_id")?;
    opened(&ctx, &user, package).await?;
    let row: Option<Row> = sqlx::query_as(ONE).bind(package).fetch_optional(&ctx.pool).await?;
    Reply::json(&Package::new(row.ok_or_else(|| not_found("Bid package not found"))?)?)
}

#[derive(sqlx::FromRow)]
struct Counts {
    code: String,
    title: String,
    status: String,
    invitations: i64,
    submissions: i64,
    declined: i64,
    open_questions: i64,
    answered_questions: i64,
    leveling_computed: bool,
    awarded_bidder_id: Option<String>,
}

const COUNTS: &str = "SELECT p.code, p.title, p.status, \
    (SELECT count(*) FROM oe_bid_management_invitation i WHERE i.package_id = p.id) AS invitations, \
    (SELECT count(*) FROM oe_bid_management_submission s \
       JOIN oe_bid_management_invitation i ON i.id = s.invitation_id WHERE i.package_id = p.id) AS submissions, \
    (SELECT count(*) FROM oe_bid_management_invitation i \
       WHERE i.package_id = p.id AND i.status = 'declined') AS declined, \
    (SELECT count(*) FROM oe_bid_management_qa q \
       WHERE q.package_id = p.id AND coalesce(q.answer, '') = '') AS open_questions, \
    (SELECT count(*) FROM oe_bid_management_qa q \
       WHERE q.package_id = p.id AND coalesce(q.answer, '') <> '') AS answered_questions, \
    EXISTS (SELECT 1 FROM oe_bid_management_comparison c \
       WHERE c.package_id = p.id AND c.computed_at IS NOT NULL) AS leveling_computed, \
    (SELECT a.awarded_bidder_id FROM oe_bid_management_award a WHERE a.package_id = p.id) AS awarded_bidder_id \
    FROM oe_bid_management_package p WHERE p.id = $1";

#[derive(Serialize)]
struct Dashboard {
    package_id: String,
    code: String,
    title: String,
    status: String,
    invitations_count: i64,
    submissions_count: i64,
    declined_count: i64,
    open_questions_count: i64,
    answered_questions_count: i64,
    leveling_computed: bool,
    awarded_bidder_id: Option<String>,
}

pub(crate) async fn dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let package = ctx.id("package_id")?;
    opened(&ctx, &user, package).await?;
    let counts: Option<Counts> = sqlx::query_as(COUNTS).bind(package).fetch_optional(&ctx.pool).await?;
    let counts = counts.ok_or_else(|| not_found("Bid package not found"))?;
    Reply::json(&Dashboard {
        package_id: package.to_owned(),
        code: counts.code,
        title: counts.title,
        status: counts.status,
        invitations_count: counts.invitations,
        submissions_count: counts.submissions,
        declined_count: counts.declined,
        open_questions_count: counts.open_questions,
        answered_questions_count: counts.answered_questions,
        leveling_computed: counts.leveling_computed,
        awarded_bidder_id: counts.awarded_bidder_id.map(id).transpose()?,
    })
}
