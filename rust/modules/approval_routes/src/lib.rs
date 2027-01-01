//! Approval routes: the templates, the running approvals, the held time of each step and the
//! caller's own hand-offs. A route with amount bands, whose findings the rules write, stays in Python.

mod analytics;
mod escalation;
mod left;
mod running;
mod timeline;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::{FromRow, PgExecutor};

/// `models.TARGET_KINDS`.
const TARGET_KINDS: [&str; 19] = [
    "markup",
    "submittal",
    "change_order",
    "rfi",
    "contract",
    "variation",
    "invoice",
    "purchase_order",
    "qms_hold_point",
    "phase_gate",
    "frame_change",
    "commitment_release",
    "permit_application",
    "plant_decision_paper",
    "design_approval_point",
    "design_release",
    "stakeholder_commitment",
    "interface",
    "goods_receipt",
];
const STEP_MODES: [&str; 3] = ["all", "any", "majority"];
const INSTANCE_STATUSES: [&str; 4] = ["pending", "approved", "rejected", "cancelled"];

#[must_use]
pub fn module() -> Module {
    let read = "approval_routes.read";
    let of_project = Access::Project { permission: Some(read), rule: Rule::Shared };
    let by_record = Access::NoProject { permission: Some(read), reason: "the handler checks the project of the route" };
    let own = Access::NoProject {
        permission: Some("approval_routes.write"),
        reason: "only the caller's own hand-offs; the handler checks a project that is named",
    };
    let writes = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the route",
    };
    Module::new("approval_routes")
        .write_body(
            "create_delegation",
            Method::POST,
            "/api/v1/approval-routes/delegations",
            own,
            State::On,
            write::create_delegation,
        )
        .write(
            "revoke_delegation",
            Method::DELETE,
            "/api/v1/approval-routes/delegations/{delegation_id}",
            own,
            State::On,
            write::revoke_delegation,
        )
        .write_body(
            "update_route",
            Method::PATCH,
            "/api/v1/approval-routes/routes/{route_id}",
            writes("approval_routes.write"),
            State::On,
            left::update_route,
        )
        .write(
            "delete_route",
            Method::DELETE,
            "/api/v1/approval-routes/routes/{route_id}",
            writes("approval_routes.manage"),
            State::On,
            left::delete_route,
        )
        .write_body(
            "start_instance",
            Method::POST,
            "/api/v1/approval-routes/instances",
            writes("approval_routes.write"),
            State::On,
            running::start,
        )
        .write_body(
            "submit_decision",
            Method::POST,
            "/api/v1/approval-routes/instances/{instance_id}/decide",
            writes("approval_routes.decide"),
            State::On,
            running::decide,
        )
        .write_body(
            "cancel_instance",
            Method::POST,
            "/api/v1/approval-routes/instances/{instance_id}/cancel",
            writes("approval_routes.manage"),
            State::On,
            running::cancel,
        )
        .write_body(
            "reassign_instance",
            Method::POST,
            "/api/v1/approval-routes/instances/{instance_id}/reassign",
            writes("approval_routes.write"),
            State::On,
            running::reassign,
        )
        .get("get_meta", "/api/v1/approval-routes/meta", Access::Permission(read), State::On, meta)
        .get("list_routes", "/api/v1/approval-routes/routes", of_project, State::On, routes)
        .get("get_route", "/api/v1/approval-routes/routes/{route_id}", by_record, State::On, route)
        .get("list_instances", "/api/v1/approval-routes/instances", of_project, State::On, instances)
        .get("get_instance", "/api/v1/approval-routes/instances/{instance_id}", by_record, State::On, instance)
        .get(
            "get_instance_timeline",
            "/api/v1/approval-routes/instances/{instance_id}/timeline",
            by_record,
            State::On,
            timeline::read,
        )
        .get("get_project_analytics", "/api/v1/approval-routes/analytics", of_project, State::On, analytics::read)
        .get(
            "get_instance_escalation",
            "/api/v1/approval-routes/instances/{instance_id}/escalation",
            by_record,
            State::On,
            escalation::read,
        )
        .get(
            "list_delegations",
            "/api/v1/approval-routes/delegations",
            Access::Permission(read),
            State::On,
            delegations,
        )
}

#[derive(Serialize)]
struct Meta {
    target_kinds: [&'static str; 19],
    step_modes: [&'static str; 3],
    instance_statuses: [&'static str; 4],
}

async fn meta(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&Meta { target_kinds: TARGET_KINDS, step_modes: STEP_MODES, instance_statuses: INSTANCE_STATUSES })
}

macro_rules! route_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, name, target_kind, is_active, created_by, system_key, ",
            moment!("created_at"),
            " AS created, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_approval_routes_route ",
            $tail
        )
    };
}

macro_rules! instance_sql {
    ($from:literal, $tail:literal) => {
        concat!(
            "SELECT id, route_id, target_kind, target_id, current_step_ordinal, status, ",
            moment!("started_at"),
            " AS started, ",
            moment!("completed_at"),
            " AS completed_at, started_by, current_assignee_user_id, amount::text AS amount, amount_currency, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at FROM ",
            $from,
            $tail
        )
    };
}
pub(crate) use instance_sql;

#[derive(FromRow, Serialize)]
struct Step {
    id: Id,
    route_id: Id,
    ordinal: i32,
    approver_role: Option<String>,
    approver_user_id: Option<Id>,
    mode: String,
    required_approver_count: Option<i32>,
    sla_hours: Option<i32>,
    amount_min: Option<String>,
    amount_max: Option<String>,
}

#[derive(FromRow, Serialize)]
struct Template {
    id: Id,
    project_id: Option<Id>,
    name: String,
    target_kind: String,
    is_active: bool,
    created_by: Option<Id>,
    system_key: Option<String>,
    #[sqlx(rename = "created")]
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    steps: Vec<Step>,
    #[sqlx(skip)]
    band_findings: [(); 0],
}

#[derive(FromRow, Serialize)]
struct StepState {
    id: Id,
    instance_id: Id,
    step_id: Id,
    approver_user_id: Option<Id>,
    decision: String,
    comment: Option<String>,
    decided_at: Option<String>,
    created_at: String,
}

#[derive(FromRow, Serialize)]
struct Approval {
    id: Id,
    route_id: Id,
    target_kind: String,
    target_id: Id,
    current_step_ordinal: i32,
    status: String,
    #[sqlx(rename = "started")]
    started_at: String,
    completed_at: Option<String>,
    started_by: Option<Id>,
    current_assignee_user_id: Option<Id>,
    amount: Option<String>,
    amount_currency: Option<String>,
    #[sqlx(skip)]
    skipped_step_ordinals: Vec<i32>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    step_states: Vec<StepState>,
}

/// The routes with their steps. A step with an amount band brings findings only Python writes.
async fn with_steps(ctx: &Ctx, mut rows: Vec<Template>) -> Result<Vec<Template>, Stop> {
    let ids: Vec<String> = rows.iter().map(|row| row.id.0.clone()).collect();
    let steps: Vec<Step> = sqlx::query_as(
        "SELECT id, route_id, ordinal, approver_role, approver_user_id, mode, required_approver_count, sla_hours, \
         amount_min::text AS amount_min, amount_max::text AS amount_max FROM oe_approval_routes_step \
         WHERE route_id = ANY($1) ORDER BY ordinal",
    )
    .bind(ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for step in steps {
        if step.amount_min.is_some() || step.amount_max.is_some() {
            return Err(Stop::Forward("the rules write the findings of amount bands"));
        }
        if let Some(row) = rows.iter_mut().find(|row| row.id.0 == step.route_id.0) {
            row.steps.push(step);
        }
    }
    Ok(rows)
}

async fn with_states(db: impl PgExecutor<'_>, mut rows: Vec<Approval>) -> Result<Vec<Approval>, Stop> {
    let ids: Vec<String> = rows.iter().map(|row| row.id.0.clone()).collect();
    let sql = concat!(
        "SELECT id, instance_id, step_id, approver_user_id, decision, comment, ",
        moment!("decided_at"),
        " AS decided_at, ",
        moment!("s.created_at"),
        " AS created_at FROM oe_approval_routes_step_state s WHERE instance_id = ANY($1) ORDER BY s.created_at"
    );
    let states: Vec<StepState> = sqlx::query_as(sql).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for state in states {
        if let Some(row) = rows.iter_mut().find(|row| row.id.0 == state.instance_id.0) {
            row.step_states.push(state);
        }
    }
    Ok(rows)
}

async fn routes(ctx: Ctx, _: Principal) -> Outcome {
    let kind = ask::one_of(&ctx, "target_kind", &TARGET_KINDS)?;
    let inactive = ask::flag(&ctx, "include_inactive")?.unwrap_or(true);
    let rows: Vec<Template> = sqlx::query_as(route_sql!(
        "WHERE (project_id = $1 OR project_id IS NULL) AND ($2::text IS NULL OR target_kind = $2) \
         AND ($3 OR is_active) ORDER BY oe_approval_routes_route.created_at DESC"
    ))
    .bind(ctx.project()?)
    .bind(kind)
    .bind(inactive)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&with_steps(&ctx, rows).await?)
}

/// The route under an id, once the caller may read its project. A template of no project is anyone's.
async fn template(ctx: &Ctx, user: &Principal, id: &str) -> Result<Template, Stop> {
    let row: Option<Template> =
        sqlx::query_as(route_sql!("WHERE id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    if let Some(project) = &row.project_id {
        projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    }
    Ok(row)
}

async fn route(ctx: Ctx, user: Principal) -> Outcome {
    let row = template(&ctx, &user, ctx.id("route_id")?).await?;
    Reply::json(&with_steps(&ctx, vec![row]).await?.pop())
}

/// The page is cut over every approval and only then narrowed to the project, as Python does.
async fn instances(ctx: Ctx, _: Principal) -> Outcome {
    let own: Vec<String> = sqlx::query_scalar("SELECT id FROM oe_approval_routes_route WHERE project_id = $1")
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    if own.is_empty() {
        return Reply::json(&[(); 0]);
    }
    let kind = ask::one_of(&ctx, "target_kind", &TARGET_KINDS)?;
    let status = ask::one_of(&ctx, "status", &INSTANCE_STATUSES)?;
    let target = ask::id(&ctx, "target_id")?;
    let route = ask::id(&ctx, "route_id")?;
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let sql = instance_sql!(
        "(SELECT * FROM oe_approval_routes_instance \
         WHERE ($1::text IS NULL OR target_kind = $1) AND ($2::text IS NULL OR target_id = $2) \
         AND ($3::text IS NULL OR route_id = $3) AND ($4::text IS NULL OR status = $4) \
         ORDER BY started_at DESC OFFSET $5 LIMIT $6) i",
        " WHERE route_id = ANY($7) ORDER BY i.started_at DESC"
    );
    let rows: Vec<Approval> = sqlx::query_as(sql)
        .bind(kind)
        .bind(target)
        .bind(route)
        .bind(status)
        .bind(offset)
        .bind(limit)
        .bind(own)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&with_states(&ctx.pool, rows).await?)
}

async fn instance(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Approval> = sqlx::query_as(instance_sql!("oe_approval_routes_instance", " WHERE id = $1"))
        .bind(ctx.id("instance_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    let route = template(&ctx, &user, &row.route_id.0).await?;
    // Which steps an amount skips is Python's to say; without bands none is.
    with_steps(&ctx, vec![route]).await?;
    Reply::json(&with_states(&ctx.pool, vec![row]).await?.pop())
}

#[derive(FromRow, Serialize)]
struct Delegation {
    id: Id,
    delegator_user_id: Id,
    delegate_user_id: Id,
    project_id: Option<Id>,
    starts_at: Option<String>,
    ends_at: Option<String>,
    is_active: bool,
    reason: Option<String>,
    created_by: Option<Id>,
    created_at: String,
    updated_at: String,
}

async fn delegations(ctx: Ctx, user: Principal) -> Outcome {
    let covering = ctx.query("role") == Some("covering");
    let inactive = ask::flag(&ctx, "include_inactive")?.unwrap_or(false);
    let sql = concat!(
        "SELECT id, delegator_user_id, delegate_user_id, project_id, ",
        moment!("starts_at"),
        " AS starts_at, ",
        moment!("ends_at"),
        " AS ends_at, is_active, reason, created_by, ",
        moment!("d.created_at"),
        " AS created_at, ",
        moment!("d.updated_at"),
        " AS updated_at FROM oe_approval_routes_delegation d \
         WHERE CASE WHEN $2 THEN delegate_user_id ELSE delegator_user_id END = $1 AND ($3 OR is_active) \
         ORDER BY d.created_at DESC"
    );
    let rows: Vec<Delegation> =
        sqlx::query_as(sql).bind(&user.id).bind(covering).bind(inactive).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
