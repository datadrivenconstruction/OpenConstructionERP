//! The organisations of a project and the caller's own.

use std::collections::HashMap;

use oe_core::{Ctx, Outcome, PageQuery, Principal, Reply, Stop, ask, moment, text::id};
use serde::Serialize;

use crate::register::{bypass, own_orgs, sees_all};

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    project_id: String,
    name: String,
    code: String,
    role: String,
    status: String,
    contact_id: Option<String>,
    team_id: Option<String>,
    lead_user_id: Option<String>,
    invited_by: Option<String>,
    created_at: String,
    updated_at: String,
}

#[derive(Clone, Serialize)]
struct Member {
    user_id: String,
    email: String,
    full_name: String,
    role: String,
}

#[derive(Serialize)]
struct Organisation {
    id: String,
    project_id: String,
    name: String,
    code: String,
    role: String,
    status: String,
    contact_id: Option<String>,
    team_id: Option<String>,
    lead_user_id: Option<String>,
    invited_by: Option<String>,
    members: Vec<Member>,
    container_count: i64,
    can_manage_members: bool,
    warnings: [&'static str; 0],
    created_at: String,
    updated_at: String,
}

macro_rules! orgs {
    ($rest:expr) => {
        concat!(
            "SELECT o.id, o.project_id, o.name, o.code, o.role, o.status, o.contact_id, o.team_id, o.lead_user_id, ",
            "o.invited_by, ",
            moment!("o.created_at"),
            " AS created_at, ",
            moment!("o.updated_at"),
            " AS updated_at FROM oe_cde_project_org o WHERE ",
            $rest
        )
    };
}

const LISTED: &str =
    orgs!("o.project_id = $1 AND ($2 OR o.status IN ('invited', 'active')) ORDER BY o.code LIMIT $3 OFFSET $4");
const COUNT: &str = "\
    SELECT count(*) FROM oe_cde_project_org o WHERE o.project_id = $1 AND ($2 OR o.status IN ('invited', 'active'))";
/// The caller's organisation: the lowest id, as Python sorts them.
const MINE: &str = orgs!(concat!("o.id IN (", own_orgs!(), ") ORDER BY o.id COLLATE \"C\" LIMIT 1"));
const MEMBERS: &str = "\
    SELECT m.team_id, m.user_id, m.role, u.email, u.full_name \
      FROM oe_teams_membership m JOIN oe_users_user u ON u.id = m.user_id \
     WHERE m.team_id = ANY($1) ORDER BY u.email";
const CONTAINERS: &str = "\
    SELECT owner_org_id, count(*) FROM oe_cde_container \
     WHERE project_id = $1 AND owner_org_id IS NOT NULL GROUP BY owner_org_id";
/// Admin, project owner, or the lead of an active appointing or lead appointed party.
const MANAGES: &str = concat!(
    "SELECT ",
    bypass!(),
    " OR EXISTS (SELECT 1 FROM oe_cde_project_org o WHERE o.project_id = $1 AND o.status = 'active' ",
    "AND o.role IN ('appointing_party', 'lead_appointed_party') AND (o.lead_user_id = $2 ",
    "OR EXISTS (SELECT 1 FROM oe_teams_membership m WHERE m.team_id = o.team_id AND m.user_id = $2 ",
    "AND m.role = 'lead')))"
);
/// A naming mask of the project adds warnings to the codes; Python reads the mask.
const MASKED: &str = "\
    SELECT EXISTS (SELECT 1 FROM oe_cde_naming_rule WHERE project_id = $1 AND scope_key = 'project' \
                    AND scheme IS NOT NULL AND scheme::text NOT IN ('null', '{}'))";

/// Team, user, role, address and name of a membership.
type Joined = (String, String, String, Option<String>, Option<String>);

async fn members(ctx: &Ctx, rows: &[Row]) -> Result<HashMap<String, Vec<Member>>, Stop> {
    let teams: Vec<&str> = rows.iter().filter_map(|row| row.team_id.as_deref()).collect();
    let mut found: HashMap<String, Vec<Member>> = HashMap::new();
    if teams.is_empty() {
        return Ok(found);
    }
    let listed: Vec<Joined> = sqlx::query_as(MEMBERS).bind(teams).fetch_all(&ctx.pool).await?;
    for (team, user_id, role, email, full_name) in listed {
        let member = Member {
            user_id: id(user_id)?,
            email: email.unwrap_or_default(),
            full_name: full_name.unwrap_or_default(),
            role,
        };
        found.entry(team).or_default().push(member);
    }
    Ok(found)
}

fn organisation(
    row: Row,
    members: &HashMap<String, Vec<Member>>,
    user: &Principal,
    manages: bool,
    container_count: i64,
) -> Result<Organisation, Stop> {
    let members = row.team_id.as_ref().and_then(|team| members.get(team)).cloned().unwrap_or_default();
    let leads = row.lead_user_id.as_deref() == Some(user.id.as_str())
        || members.iter().any(|m| m.user_id == user.id && m.role == "lead");
    Ok(Organisation {
        can_manage_members: manages || (row.status == "active" && leads),
        id: id(row.id)?,
        project_id: id(row.project_id)?,
        name: row.name,
        code: row.code,
        role: row.role,
        status: row.status,
        contact_id: row.contact_id.map(id).transpose()?,
        team_id: row.team_id.map(id).transpose()?,
        lead_user_id: row.lead_user_id.map(id).transpose()?,
        invited_by: row.invited_by,
        members,
        container_count,
        warnings: [],
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

pub(crate) struct Filter {
    removed: bool,
    page: PageQuery,
}

impl Filter {
    pub(crate) fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            removed: ask::flag(ctx, "include_removed")?.unwrap_or(false),
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 500, 500)?,
        })
    }
}

#[derive(Serialize)]
struct Listed {
    items: Vec<Organisation>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn manages(ctx: &Ctx, project: &str, user: &Principal) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(MANAGES).bind(project).bind(&user.id).fetch_one(&ctx.pool).await?)
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let masked: bool = sqlx::query_scalar(MASKED).bind(project).fetch_one(&ctx.pool).await?;
    if masked {
        return Err(Stop::Forward("a naming mask checks the organisation codes"));
    }
    let total: i64 = sqlx::query_scalar(COUNT).bind(project).bind(filter.removed).fetch_one(&ctx.pool).await?;
    let rows: Vec<Row> = sqlx::query_as(LISTED)
        .bind(project)
        .bind(filter.removed)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    let counts: Vec<(String, i64)> = sqlx::query_as(CONTAINERS).bind(project).fetch_all(&ctx.pool).await?;
    let counts: HashMap<String, i64> = counts.into_iter().collect();
    let members = members(&ctx, &rows).await?;
    let manages = manages(&ctx, project, &user).await?;
    let items = rows
        .into_iter()
        .map(|row| {
            let count = counts.get(&row.id).copied().unwrap_or(0);
            organisation(row, &members, &user, manages, count)
        })
        .collect::<Result<_, _>>()?;
    Reply::json(&Listed { items, total, offset: filter.page.offset, limit: filter.page.limit })
}

#[derive(Serialize)]
struct Mine {
    organisation: Option<Organisation>,
    bypass: bool,
    can_manage: bool,
}

pub(crate) async fn mine(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let row: Option<Row> = sqlx::query_as(MINE).bind(project).bind(&user.id).fetch_optional(&ctx.pool).await?;
    let bypass = sees_all(&ctx, project, &user).await?;
    let can_manage = manages(&ctx, project, &user).await?;
    let organisation = match row {
        Some(row) => {
            let members = members(&ctx, std::slice::from_ref(&row)).await?;
            Some(organisation(row, &members, &user, can_manage, 0)?)
        }
        None => None,
    };
    Reply::json(&Mine { organisation, bypass, can_manage })
}
