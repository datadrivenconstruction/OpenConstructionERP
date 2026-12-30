//! Review cycles of an authority and their remarks. Days left are counted on UTC dates.

mod meta;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const READ: &str = "review_authority.read";
const CREATE: &str = "review_authority.create";
const UPDATE: &str = "review_authority.update";
const DELETE: &str = "review_authority.delete";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let by_id = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the cycle" };
    let reads = Module::new("review_authority")
        .get("get_meta", "/api/v1/review-authority/meta", Access::Permission(READ), State::On, meta::get_meta)
        .get("list_cycles", "/api/v1/review-authority/cycles/", of_project, State::On, cycles)
        .get("get_cycle", "/api/v1/review-authority/cycles/{cycle_id}/", by_id, State::On, cycle)
        .get("list_remarks", "/api/v1/review-authority/cycles/{cycle_id}/remarks/", by_id, State::On, remarks)
        .get("stale_remarks", "/api/v1/review-authority/cycles/{cycle_id}/stale-remarks", by_id, State::On, stale);
    writes(reads)
}

fn writes(module: Module) -> Module {
    let of_body = Access::ProjectInBody { permission: Some(CREATE), rule: Rule::Shared };
    let cycle = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the cycle",
    };
    let remark = Access::NoProject { permission: Some(UPDATE), reason: "the handler checks the project of the remark" };
    let one = "/api/v1/review-authority/cycles/{cycle_id}/";
    module
        .write_body(
            "create_cycle",
            Method::POST,
            "/api/v1/review-authority/cycles/",
            of_body,
            State::On,
            write::create_cycle,
        )
        .write_body("update_cycle", Method::PATCH, one, cycle(UPDATE), State::On, write::update_cycle)
        .write("delete_cycle", Method::DELETE, one, cycle(DELETE), State::On, write::delete_cycle)
        .write_body(
            "submit_cycle",
            Method::POST,
            "/api/v1/review-authority/cycles/{cycle_id}/submit",
            cycle(UPDATE),
            State::On,
            write::submit_cycle,
        )
        .write_body(
            "transition_cycle",
            Method::POST,
            "/api/v1/review-authority/cycles/{cycle_id}/transition",
            cycle(UPDATE),
            State::On,
            write::transition_cycle,
        )
        .write_body(
            "add_remark",
            Method::POST,
            "/api/v1/review-authority/cycles/{cycle_id}/remarks",
            cycle(UPDATE),
            State::On,
            write::add_remark,
        )
        .write_body(
            "respond_remark",
            Method::POST,
            "/api/v1/review-authority/remarks/{remark_id}/respond",
            remark,
            State::On,
            write::respond_remark,
        )
        .write_body(
            "decide_remark",
            Method::POST,
            "/api/v1/review-authority/remarks/{remark_id}/decide",
            remark,
            State::On,
            write::decide_remark,
        )
}

#[derive(Serialize, FromRow)]
struct Cycle {
    id: Id,
    project_id: Id,
    authority_name: String,
    authority_kind: String,
    submission_ref: Option<String>,
    pinned_document_version: Option<String>,
    current_document_version: String,
    status: String,
    opened_at: Option<String>,
    due_at: Option<String>,
    sla_days: i32,
    jurisdiction: Option<String>,
    notes: String,
    metadata: Stored<Record>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    days_remaining: Option<i32>,
    overdue: bool,
}

impl Cycle {
    /// Whether the live document has moved past the pinned version.
    fn moved(&self) -> bool {
        self.pinned_document_version
            .as_deref()
            .is_some_and(|pinned| !pinned.is_empty() && pinned != self.current_document_version)
    }
}

macro_rules! cycle_rows {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.authority_name, s.authority_kind, s.submission_ref, ",
            "s.pinned_document_version, s.current_document_version, s.status, ",
            moment!("s.opened_at"),
            " AS opened_at, ",
            moment!("s.due_at"),
            " AS due_at, s.sla_days, s.jurisdiction, s.notes, s.metadata::text AS metadata, s.created_by, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at, d.left_days AS days_remaining, ",
            "COALESCE(d.left_days < 0 AND s.status NOT IN ('approved', 'rejected', 'withdrawn'), false) AS overdue ",
            "FROM oe_review_authority_cycle s CROSS JOIN LATERAL (SELECT COALESCE(",
            "(s.due_at AT TIME ZONE 'utc')::date, ",
            "((s.opened_at AT TIME ZONE 'utc') + make_interval(days => GREATEST(1, s.sla_days)))::date",
            ") - (now() AT TIME ZONE 'utc')::date AS left_days) d WHERE ",
            $rest
        )
    };
}

const CYCLES: &str = cycle_rows!(
    "s.project_id = $1 AND ($2::text IS NULL OR s.status = $2) \
     AND ($3::text IS NULL OR s.authority_kind = $3) ORDER BY s.created_at DESC"
);
const CYCLE: &str = cycle_rows!("s.id = $1");

#[derive(Serialize, FromRow)]
struct Remark {
    id: Id,
    cycle_id: Id,
    project_id: Id,
    ordinal: i32,
    section: Option<String>,
    text: String,
    norm_reference: Option<String>,
    classification: String,
    severity: String,
    status: String,
    response_text: Option<String>,
    responded_at: Option<String>,
    repeat_of_id: Option<Id>,
    metadata: Stored<Record>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    is_stale: bool,
}

macro_rules! remark_rows {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.cycle_id, s.project_id, s.ordinal, s.section, s.text, s.norm_reference, s.classification, ",
            "s.severity, s.status, s.response_text, ",
            moment!("s.responded_at"),
            " AS responded_at, s.repeat_of_id, s.metadata::text AS metadata, s.created_by, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_review_authority_remark s WHERE ",
            $rest
        )
    };
}

const REMARKS: &str = remark_rows!("s.cycle_id = $1 ORDER BY s.ordinal");
const REMARK: &str = remark_rows!("s.id = $1");

async fn cycles(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Cycle> = sqlx::query_as(CYCLES)
        .bind(ctx.project()?)
        .bind(ctx.query("status"))
        .bind(ctx.query("authority_kind"))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

/// The cycle, after the project it belongs to is checked.
async fn one(ctx: &Ctx, user: &Principal) -> Result<Cycle, Stop> {
    let row: Option<Cycle> =
        sqlx::query_as(CYCLE).bind(ctx.id("cycle_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

async fn marked(ctx: &Ctx, cycle: &Cycle) -> Result<Vec<Remark>, Stop> {
    let mut rows: Vec<Remark> = sqlx::query_as(REMARKS).bind(&cycle.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let moved = cycle.moved();
    for row in &mut rows {
        row.is_stale = moved;
    }
    Ok(rows)
}

async fn cycle(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&one(&ctx, &user).await?)
}

async fn remarks(ctx: Ctx, user: Principal) -> Outcome {
    let cycle = one(&ctx, &user).await?;
    Reply::json(&marked(&ctx, &cycle).await?)
}

async fn stale(ctx: Ctx, user: Principal) -> Outcome {
    let cycle = one(&ctx, &user).await?;
    let rows = if cycle.moved() { marked(&ctx, &cycle).await? } else { Vec::new() };
    Reply::json(&rows)
}
