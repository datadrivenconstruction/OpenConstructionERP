//! Approval workflows and the requests that run through them.

mod generated;
mod write;
mod write_more;

use generated::{
    ApprovalRequestListResponse, ApprovalRequestResponse, ListApprovalRequests, WorkflowResponse,
    approval_request_response, workflow_response,
};
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects, stored::failed};
use serde::Serialize;
use sqlx::{Postgres, QueryBuilder};

#[must_use]
pub fn module() -> Module {
    let permission = Some("enterprise_workflows.read");
    let listed = Access::NoProject { permission, reason: "the handler narrows the list to the projects of the user" };
    write_more::routes(write::declare(generated::declare(Module::new("enterprise_workflows"))))
        .shipped(
            "list_entity_types",
            "/api/v1/enterprise-workflows/entity-types/",
            Access::Permission("enterprise_workflows.read"),
        )
        .get("list_workflows", "/api/v1/enterprise-workflows/", listed, State::On, list_workflows)
        .reading(|ctx| Filter::read(ctx).map(drop))
}

#[derive(Serialize)]
struct Workflows {
    items: Vec<WorkflowResponse>,
    total: i64,
    offset: i64,
    limit: i64,
}

struct Filter<'a> {
    project: Option<&'a str>,
    entity_type: Option<&'a str>,
    active: Option<bool>,
    offset: i64,
    limit: i64,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            project: ask::id(ctx, "project_id")?,
            entity_type: ask::text(ctx, "entity_type", 0, usize::MAX)?,
            active: ask::flag(ctx, "is_active")?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

/// `column IS NULL` or a project the user owns or is a member of, directly or through its company.
fn of_the_user(sql: &mut QueryBuilder<Postgres>, column: &str, user: &str) {
    sql.push("(").push(column).push(" IS NULL OR ").push(column);
    sql.push(" IN (SELECT p.id FROM oe_projects_project p WHERE p.owner_id = ").push_bind(user.to_owned());
    sql.push(" OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team g ON g.id = m.team_id");
    sql.push(" WHERE g.project_id = p.id AND m.user_id = ").push_bind(user.to_owned());
    sql.push(") OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = ").push_bind(user.to_owned());
    sql.push(" AND c.legal_entity_id = COALESCE(p.legal_entity_id, ");
    sql.push("(SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))))");
}

/// The part after `FROM` that the count and the page share.
fn workflows(select: &str, filter: &Filter<'_>, user: &Principal) -> QueryBuilder<Postgres> {
    let mut sql = QueryBuilder::new(select);
    sql.push(" FROM oe_workflows_approval t WHERE TRUE");
    if let Some(project) = filter.project {
        sql.push(" AND t.project_id = ").push_bind(project.to_owned());
    } else if !user.is_admin() {
        sql.push(" AND ");
        of_the_user(&mut sql, "t.project_id", &user.id);
    }
    if let Some(kind) = filter.entity_type {
        sql.push(" AND t.entity_type = ").push_bind(kind.to_owned());
    }
    if let Some(active) = filter.active {
        sql.push(" AND t.is_active = ").push_bind(active);
    }
    sql
}

async fn list_workflows(ctx: Ctx, user: Principal) -> Outcome {
    let filter = Filter::read(&ctx)?;
    if let Some(project) = filter.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let total: i64 = workflows("SELECT count(*)", &filter, &user).build_query_scalar().fetch_one(&ctx.pool).await?;
    let mut page = workflows(concat!("SELECT ", workflow_response!()), &filter, &user);
    page.push(" ORDER BY t.created_at DESC LIMIT ").push_bind(filter.limit).push(" OFFSET ").push_bind(filter.offset);
    let items = page.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Workflows { items, total, offset: filter.offset, limit: filter.limit })
}

/// The workflow, if its project lets the user pass. One without a project is for everybody.
async fn workflow(ctx: &Ctx, user: &Principal, id: &str) -> Result<WorkflowResponse, Stop> {
    const SQL: &str = concat!("SELECT ", workflow_response!(), "FROM oe_workflows_approval t WHERE t.id = $1");
    let found: Option<WorkflowResponse> =
        sqlx::query_as(SQL).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let found = found.ok_or(Stop::Forward("no such workflow, which Python says"))?;
    if let Some(project) = &found.project_id {
        projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    }
    Ok(found)
}

async fn get_workflow(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&workflow(&ctx, &user, ctx.id("workflow_id")?).await?)
}

/// The part after `FROM` that the count and the page share.
fn requests(select: &str, asked: &ListApprovalRequests<'_>, user: &Principal) -> QueryBuilder<Postgres> {
    let mut sql = QueryBuilder::new(select);
    sql.push(" FROM oe_workflows_request t WHERE TRUE");
    if let Some(workflow) = asked.workflow_id {
        sql.push(" AND t.workflow_id = ").push_bind(workflow.to_owned());
    } else if !user.is_admin() {
        sql.push(" AND t.workflow_id IN (SELECT w.id FROM oe_workflows_approval w WHERE ");
        of_the_user(&mut sql, "w.project_id", &user.id);
        sql.push(")");
    }
    if let Some(kind) = asked.entity_type {
        sql.push(" AND t.entity_type = ").push_bind(kind.to_owned());
    }
    if let Some(status) = asked.status {
        sql.push(" AND t.status = ").push_bind(status.to_owned());
    }
    sql
}

async fn list_approval_requests(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ListApprovalRequests::read(&ctx)?;
    if let Some(id) = asked.workflow_id {
        workflow(&ctx, &user, id).await?;
    }
    let total: i64 = requests("SELECT count(*)", &asked, &user).build_query_scalar().fetch_one(&ctx.pool).await?;
    let mut page = requests(concat!("SELECT ", approval_request_response!()), &asked, &user);
    page.push(" ORDER BY t.created_at DESC LIMIT ").push_bind(asked.limit).push(" OFFSET ").push_bind(asked.offset);
    let items = page.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&ApprovalRequestListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

async fn get_approval_request(ctx: Ctx, user: Principal) -> Outcome {
    const SQL: &str = concat!("SELECT ", approval_request_response!(), "FROM oe_workflows_request t WHERE t.id = $1");
    let found: Option<ApprovalRequestResponse> =
        sqlx::query_as(SQL).bind(ctx.id("request_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let found = found.ok_or(Stop::Forward("no such request, which Python says"))?;
    workflow(&ctx, &user, &found.workflow_id.0).await?;
    Reply::json(&found)
}
