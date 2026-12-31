//! One interface of a project and its history. A record kept for certain teams is answered here
//! only to those who may see it; everyone else is left to Python.

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

mod record;
mod write;

const READ: &str = "interface_management.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let reads = Module::new("interface_management")
        .get(
            "get_interface",
            "/api/v1/interface-management/projects/{project_id}/interfaces/{interface_id}",
            of_project,
            State::On,
            interface,
        )
        .get(
            "get_history",
            "/api/v1/interface-management/projects/{project_id}/interfaces/{interface_id}/history",
            of_project,
            State::On,
            history,
        );
    record::declare(write::declare(reads))
}

/// The interface `s` of project `$2`, when user `$3` may see it: the owner of the project, an
/// administrator, anyone while no team of the project restricts it, else a member of such a team.
macro_rules! visible {
    () => {
        "s.id = $1 AND s.project_id = $2 AND (\
         EXISTS (SELECT 1 FROM oe_projects_project p WHERE p.id = $2 AND p.owner_id = $3) \
         OR EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = $3 AND u.role = 'admin') \
         OR NOT EXISTS (SELECT 1 FROM oe_teams_visibility v JOIN oe_teams_team t ON t.id = v.team_id \
         WHERE t.project_id = $2 AND v.entity_type = 'interface' AND v.entity_id = s.id) \
         OR EXISTS (SELECT 1 FROM oe_teams_visibility v JOIN oe_teams_team t ON t.id = v.team_id \
         JOIN oe_teams_membership m ON m.team_id = v.team_id \
         WHERE t.project_id = $2 AND v.entity_type = 'interface' AND v.entity_id = s.id AND m.user_id = $3))"
    };
}

#[derive(Serialize, FromRow)]
struct Interface {
    id: Id,
    project_id: Id,
    reference: String,
    title: String,
    description: Option<String>,
    owner_party: Option<String>,
    owner_subcontractor_id: Option<Id>,
    accepter_party: Option<String>,
    accepter_subcontractor_id: Option<Id>,
    discipline_from: Option<String>,
    discipline_to: Option<String>,
    work_package_from: Option<String>,
    work_package_to: Option<String>,
    interface_type: Option<String>,
    status: String,
    priority: Option<String>,
    need_by_date: Option<String>,
    agreed_date: Option<String>,
    closed_date: Option<String>,
    rfi_id: Option<String>,
    schedule_activity_id: Option<Id>,
    location: Option<String>,
    location_anchor: Option<Stored<Record>>,
    sort_order: i32,
    notes: Option<String>,
    created_by: Option<Id>,
    created_at: String,
    updated_at: String,
}

const INTERFACE: &str = concat!(
    "SELECT s.id, s.project_id, s.reference, s.title, s.description, s.owner_party, s.owner_subcontractor_id, ",
    "s.accepter_party, s.accepter_subcontractor_id, s.discipline_from, s.discipline_to, s.work_package_from, ",
    "s.work_package_to, s.interface_type, s.status, s.priority, s.need_by_date::text AS need_by_date, ",
    "s.agreed_date::text AS agreed_date, s.closed_date::text AS closed_date, s.rfi_id, s.schedule_activity_id, ",
    "s.location, NULLIF(s.location_anchor::text, 'null') AS location_anchor, s.sort_order, s.notes, ",
    "s.created_by, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_interface_mgmt_interface s WHERE ",
    visible!()
);
const SEEN: &str = concat!("SELECT s.id FROM oe_interface_mgmt_interface s WHERE ", visible!());

async fn interface(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Interface> = sqlx::query_as(INTERFACE)
        .bind(ctx.id("interface_id")?)
        .bind(ctx.project()?)
        .bind(&user.id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("Python words this refusal"))?)
}

#[derive(FromRow)]
struct EntryRow {
    id: Id,
    interface_id: Id,
    event: String,
    from_status: Option<String>,
    to_status: Option<String>,
    actor_id: Option<Id>,
    full_name: Option<String>,
    email: Option<String>,
    comment: Option<String>,
    approval_instance_id: Option<Id>,
    changed_at: String,
}

#[derive(Serialize)]
struct Entry {
    id: Id,
    interface_id: Id,
    event: String,
    from_status: Option<String>,
    to_status: Option<String>,
    actor_id: Option<Id>,
    actor_name: Option<String>,
    comment: Option<String>,
    approval_instance_id: Option<Id>,
    changed_at: String,
}

impl From<EntryRow> for Entry {
    fn from(row: EntryRow) -> Self {
        // The name, or the address of somebody without one; nothing for a user who is gone.
        let actor_name = row.email.map(|email| match row.full_name.as_deref().map(str::trim) {
            Some(name) if !name.is_empty() => name.to_owned(),
            _ => email,
        });
        Self {
            id: row.id,
            interface_id: row.interface_id,
            event: row.event,
            from_status: row.from_status,
            to_status: row.to_status,
            actor_id: row.actor_id,
            actor_name,
            comment: row.comment,
            approval_instance_id: row.approval_instance_id,
            changed_at: row.changed_at,
        }
    }
}

const ENTRIES: &str = concat!(
    "SELECT h.id, h.interface_id, h.event, h.from_status, h.to_status, h.actor_id, u.full_name, u.email, ",
    "h.comment, h.approval_instance_id, ",
    moment!("h.changed_at"),
    " AS changed_at FROM oe_interface_mgmt_history h LEFT JOIN oe_users_user u ON u.id = h.actor_id ",
    "WHERE h.project_id = $1 AND h.interface_id = $2 ORDER BY h.changed_at, h.created_at LIMIT $3 OFFSET $4"
);
const ENTRY_COUNT: &str = "SELECT count(*) FROM oe_interface_mgmt_history WHERE project_id = $1 AND interface_id = $2";

#[derive(Serialize)]
struct History {
    items: Vec<Entry>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn history(ctx: Ctx, user: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 200, 1000)?;
    let (id, project) = (ctx.id("interface_id")?, ctx.project()?);
    let seen: Option<String> =
        sqlx::query_scalar(SEEN).bind(id).bind(project).bind(&user.id).fetch_optional(&ctx.pool).await?;
    seen.ok_or(Stop::Forward("Python words this refusal"))?;
    let rows: Vec<EntryRow> = sqlx::query_as(ENTRIES)
        .bind(project)
        .bind(id)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(ENTRY_COUNT).bind(project).bind(id).fetch_one(&ctx.pool).await?;
    Reply::json(&History { items: rows.into_iter().map(Entry::from).collect(), total, offset, limit })
}
